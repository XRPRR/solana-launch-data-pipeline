"""Lecture de tous les trades d'un token, de t0 à t0 + 24 h.

- 0 → 60 min : TOUTES les transactions (limite en temps). Si le plafond de sécurité est
  atteint, le token est marqué « tronqué ».
- 60 min → 24 h : toutes les transactions jusqu'à PLAFOND_TX_APRES, puis 1 page (100 tx)
  au début de chaque heure restante (marqué « échantillonné »).
- Si le token a migré, on lit aussi le pool PumpSwap aux mêmes conditions.
- L'état exact à t0 + 24 h vient de la dernière transaction avant t0 + 24 h.
"""

import config
import pumpfun

HISTO = "/v1/parsed-events/transaction-history"


def lire_periode(h, adresse, debut, fin, plafond):
    """Toutes les tx de `adresse` dans [debut, fin[ (ordre chronologique), au plus `plafond`.
    Renvoie (transactions, tronque)."""
    if fin <= debut:
        return [], False
    txs, jeton = [], None
    while True:
        corps = {"address": adresse, "limit": 100, "sortOrder": "asc", "commitment": "finalized",
                 "time": {"gte": debut, "lt": fin}}
        if jeton:
            corps["paginationToken"] = jeton
        rep = h.api_decodee(HISTO, corps, reutilisable=True)  # passé figé : relisible sans repayer
        txs.extend(rep.get("data", []))
        jeton = rep.get("paginationToken")
        if not jeton:
            return txs, False
        if len(txs) >= plafond:
            return txs, True


def lire_echantillon_horaire(h, adresse, debut, fin):
    """1 page de 100 tx au début de chaque heure de [debut, fin[."""
    txs = []
    for heure in range(debut, fin, 3600):
        rep = h.api_decodee(HISTO, {"address": adresse, "limit": 100, "sortOrder": "asc", "commitment": "finalized",
                                    "time": {"gte": heure, "lt": min(heure + 3600, fin)}}, reutilisable=True)
        txs.extend(rep.get("data", []))
    return txs


def derniere_tx_avant(h, adresse, debut, fin):
    """La dernière transaction de `adresse` dans [debut, fin[ (état exact à `fin`)."""
    rep = h.api_decodee(HISTO, {"address": adresse, "limit": 10, "sortOrder": "desc", "commitment": "finalized",
                                "time": {"gte": debut, "lt": fin}}, reutilisable=True)
    return rep.get("data", [])


def chercher_migration(h, courbe, debut, fin):
    """Cherche la migration de la courbe vers PumpSwap (scan : 10 crédits + 1 par 1 000 tx)."""
    jeton = None
    while True:
        corps = {"address": courbe,
                 "match": {"programs": [{"programId": config.PUMPFUN_PROGRAMME,
                                         "instructions": ["migrate", "migrate_v2"], "scope": "transaction"}]},
                 "returnShape": "transactions", "limit": 10, "commitment": "finalized",
                 "time": {"gte": debut, "lt": fin}, "budget": {"maxScannedTransactions": 10000}}
        if jeton:
            corps["paginationToken"] = jeton
        rep = h.api_decodee("/v1/parsed-events/scan", corps, reutilisable=True)
        for tx in rep.get("data", []):
            trouve = pumpfun.migration_de_tx(tx, courbe)
            if trouve:
                return trouve
        jeton = rep.get("paginationToken")
        if not jeton:
            return None


def _lire_lieu(h, adresse, t0, debut, fin):
    """Lit un lieu (courbe ou pool) entre debut et fin, avec les règles 60 min / 24 h."""
    limite_60 = t0 + config.MINUTES_TX_COMPLETES * 60
    a, tronque = lire_periode(h, adresse, debut, min(fin, limite_60), config.PLAFOND_SECURITE_TX)
    b, trop = lire_periode(h, adresse, max(debut, limite_60), fin, config.PLAFOND_TX_APRES)
    echantillonne = False
    if trop:  # on complète par 1 page par heure, à partir de l'heure suivante
        reprise = (b[-1].get("parsed") or {}).get("blockTime") or limite_60
        prochaine_heure = limite_60 + ((reprise - limite_60) // 3600 + 1) * 3600
        b += lire_echantillon_horaire(h, adresse, prochaine_heure, fin)
        echantillonne = True
    return a, b, tronque, echantillonne


def lire_token(h, tok):
    """Lit tous les trades d'un token. Renvoie (trades, couverture, etat_24h)."""
    mint, courbe, t0 = tok["mint"], tok["courbe"], tok["t0"]
    dec = 10 ** config.DECIMALES_COTATION.get(tok.get("quote_mint"), 9)
    t24 = t0 + config.HORIZON_LABEL_HEURES * 3600
    migration = chercher_migration(h, courbe, t0, t24)
    pool, t_mig = migration if migration else (None, None)

    fin_courbe = (t_mig + 1) if t_mig else t24
    c60, capres, tronque, echant = _lire_lieu(h, courbe, t0, t0, fin_courbe)
    p60, papres = [], []
    if pool:
        p60, papres, tronque_p, echant_p = _lire_lieu(h, pool, t0, t_mig, t24)
        tronque, echant = tronque or tronque_p, echant or echant_p

    trades, vus = [], set()
    for tx in c60 + capres + p60 + papres:
        for t in pumpfun.trades_de_tx(tx, mint, pool, dec):
            cle = (t["signature"], t["n"])
            if cle not in vus:
                vus.add(cle)
                trades.append({**t, "mint": mint})
    # L'API renvoie les tx dans l'ordre réel (bloc, puis position dans le bloc) : on garde cet ordre.
    for k, t in enumerate(trades):
        t["ordre"] = k

    # État exact à t0 + 24 h : dernière transaction du lieu actif avant t24
    lieu = pool if (pool and t_mig and t_mig < t24) else courbe
    etat = None
    for tx in derniere_tx_avant(h, lieu, t0, t24):
        tr = pumpfun.trades_de_tx(tx, mint, pool, dec)
        if tr:
            etat = tr[-1]
            break

    couverture = {"mint": mint, "nb_tx_60min": len(c60) + len(p60), "tronque_60min": int(tronque),
                  "nb_tx_apres": len(capres) + len(papres), "echantillonne_apres": int(echant),
                  "pool": pool, "t_migration": t_mig}
    return trades, couverture, etat
