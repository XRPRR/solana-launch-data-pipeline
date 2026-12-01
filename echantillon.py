"""Tirage des tokens du prototype (et du backfill).

- 20 tokens tirés au hasard, uniformément, parmi TOUTES les créations d'une fenêtre de temps
  passée (assez ancienne pour que t+24 h soit déjà atteint).
- 5 tokens « hors statistiques » choisis parmi ceux qui ont migré vers PumpSwap
  (= ils ont fortement pompé), uniquement pour vérifier la détection et la chronologie.

La liste des créations vient de l'autorité de mint Pump.fun : elle participe à chaque
création sur courbe (create et create_v2), vérifié par verif_completude.py.
Quelques-unes de ses transactions ne sont pas des créations sur courbe (tokens lancés
directement dans un pool PumpSwap) : on les compte et on les écarte, en le disant.
Les tokens cotés dans une autre monnaie que le SOL restent dans le tirage, marqués cote_sol = 0.
"""

import random
import time

import config
import stockage


def lister_creations(h, debut_ts, fin_ts):
    """Toutes les transactions de l'autorité de mint entre debut_ts et fin_ts (secondes Unix).
    On remonte le temps par pages de 1 000 signatures (1 crédit par page)."""
    resultat, avant = [], None
    while True:
        options = {"limit": 1000, "commitment": "finalized"}
        if avant:
            options["before"] = avant
        page = h.rpc("getSignaturesForAddress", [config.PUMPFUN_AUTORITE_MINT, options],
                     reutilisable=avant is not None)
        if not page:
            break
        for s in page:
            if s.get("blockTime") and debut_ts <= s["blockTime"] < fin_ts:
                resultat.append(s)
        avant = page[-1]["signature"]
        if page[-1].get("blockTime") and page[-1]["blockTime"] < debut_ts:
            break
    return resultat


def decoder_lot(h, signatures):
    """Décode jusqu'à 100 transactions en une seule requête (10 crédits)."""
    rep = h.api_decodee("/v1/parsed-events/transactions",
                        {"transactions": list(signatures), "commitment": "finalized"}, reutilisable=True)
    return rep.get("data", rep) if isinstance(rep, dict) else rep


def info_creation(tx):
    """Infos du token si la transaction est une création sur courbe Pump.fun, sinon None."""
    p = tx.get("parsed") or {}
    instructions = p.get("instructions", [])
    evt = next((i for i in instructions if i.get("instructionName") == "CreateEvent"
                and i.get("programId") == config.PUMPFUN_PROGRAMME), None)
    if evt is None:
        return None
    variante = next((i["instructionName"] for i in instructions if i.get("programId") == config.PUMPFUN_PROGRAMME
                     and i.get("instructionName") in ("create", "create_v2")), None)
    a = evt["decoded"]["args"]
    quote = a.get("quote_mint") or config.SOL_NATIF
    return {
        "mint": a["mint"], "signature_creation": tx["signature"], "slot": p["slot"], "t0": p["blockTime"],
        "createur": a.get("creator") or a.get("user"), "nom": a.get("name"), "symbole": a.get("symbol"),
        "uri": a.get("uri"), "courbe": a["bonding_curve"], "quote_mint": quote,
        "cote_sol": int(quote in (config.SOL_NATIF, config.WSOL)), "token_program": a.get("token_program"),
        "variante_creation": variante, "mayhem": int(bool(a.get("is_mayhem_mode"))),
    }


def tirer(h, base, graine=None, nb_aleatoires=20, nb_hors_stats=5, heures_min=26, heures_max=50):
    """Tire l'échantillon, l'enregistre dans la base et renvoie la graine utilisée."""
    graine = graine if graine is not None else int(time.time())
    hasard = random.Random(graine)
    maintenant = int(time.time())
    debut, fin = maintenant - heures_max * 3600, maintenant - heures_min * 3600
    h.token_courant = "tirage"
    toutes = [s for s in lister_creations(h, debut, fin) if not s.get("err")]
    print(f"{len(toutes)} transactions réussies de l'autorité de mint entre -{heures_max} h et -{heures_min} h")

    # 1) Tirage uniforme. On tire dans le désordre et on garde les 20 premières vraies créations
    #    sur courbe : c'est un tirage uniforme parmi les créations sur courbe.
    ordre = hasard.sample(toutes, len(toutes))
    gardes, tires, hors_courbe, i = [], 0, 0, 0
    while len(gardes) < nb_aleatoires and i < len(ordre):
        lot = ordre[i:i + 30]
        i += len(lot)
        for tx in decoder_lot(h, [s["signature"] for s in lot]):
            if len(gardes) >= nb_aleatoires:
                break
            tires += 1
            info = info_creation(tx)
            if info is None:
                hors_courbe += 1
            else:
                gardes.append(info)
    for info in gardes:
        stockage.ajouter_token(base, info, groupe="aleatoire", graine=graine)
    part_hors_courbe = hors_courbe / tires if tires else 0
    part_non_sol = sum(1 - g["cote_sol"] for g in gardes) / len(gardes) if gardes else 0
    print(f"Tirage : {tires} transactions tirées, {hors_courbe} hors courbe (écartées), "
          f"{len(gardes)} gardées dont {sum(1 - g['cote_sol'] for g in gardes)} non cotées en SOL")
    stockage.ecrire(base, "tirages", {
        "graine": graine, "debut": debut, "fin": fin, "nb_tx_autorite": len(toutes),
        "nb_creations_courbe_estime": len(toutes) * (1 - part_hors_courbe),
        "part_hors_courbe": part_hors_courbe, "part_non_sol": part_non_sol})

    # 2) Hors statistiques : tokens nés dans la même fenêtre et qui ont migré
    for info in tokens_migres(h, debut, fin, nb_hors_stats, hasard):
        stockage.ajouter_token(base, info, groupe="hors_stats", graine=graine)
    return graine


def completer_hors_stats(h, base, nb=5):
    """Complète le groupe hors statistiques jusqu'à `nb` tokens (même fenêtre que le tirage)."""
    tirage = base.execute("SELECT * FROM tirages ORDER BY graine DESC LIMIT 1").fetchone()
    deja = {r[0] for r in base.execute("SELECT mint FROM tokens WHERE groupe = 'hors_stats'")}
    manque = nb - len(deja)
    if not tirage or manque <= 0:
        return
    h.token_courant = "tirage"
    hasard = random.Random(tirage["graine"] + len(deja))
    for info in tokens_migres(h, tirage["debut"], tirage["fin"], manque, hasard, exclure=deja):
        stockage.ajouter_token(base, info, groupe="hors_stats", graine=tirage["graine"])


def tokens_migres(h, debut, fin, nb, hasard, max_essais=80, exclure=()):
    """Tokens nés dans [debut, fin[ et ayant migré vers PumpSwap. On lit les migrations
    via l'autorité de retrait Pump.fun (présente dans chaque migration), puis on vérifie
    la date de naissance de chaque candidat. On essaie d'abord les migrations survenues
    peu après la fenêtre de naissance (la plupart des tokens migrent dans les heures qui suivent)."""
    mints, dates, jeton = [], {}, None
    for _ in range(10):
        corps = {
            "address": config.PUMPFUN_AUTORITE_RETRAIT,
            "match": {"programs": [{"programId": config.PUMPFUN_PROGRAMME,
                                    "instructions": ["migrate", "migrate_v2"], "scope": "transaction"}]},
            # Migrations survenues pendant la fenêtre de naissance (+ 3 h) : la plupart des tokens qui
            # migrent le font dans les heures qui suivent leur création.
            "returnShape": "transactions", "limit": 100, "commitment": "finalized",
            "time": {"gte": debut, "lt": fin + 3 * 3600}, "budget": {"maxScannedTransactions": 10000},
        }
        if jeton:
            corps["paginationToken"] = jeton
        rep = h.api_decodee("/v1/parsed-events/scan", corps, reutilisable=True)
        for tx in rep.get("data", []):
            for ins in (tx.get("parsed") or {}).get("instructions", []):
                if ins.get("instructionName") in ("migrate", "migrate_v2") and ins.get("decoded"):
                    comptes = {c["name"]: c["pubkey"] for c in ins["decoded"].get("accounts", [])}
                    mint = comptes.get("mint") or comptes.get("base_mint")
                    if mint:
                        mints.append(mint)
                        dates.setdefault(mint, (tx.get("parsed") or {}).get("blockTime") or 0)
        jeton = rep.get("paginationToken")
        if not jeton or len(set(mints)) >= 1000:
            break
    candidats = [m for m in dict.fromkeys(mints) if m not in exclure]
    hasard.shuffle(candidats)
    # D'abord ceux qui ont migré dans la fenêtre de naissance (+ 3 h), puis les autres
    candidats.sort(key=lambda m: 0 if debut <= dates[m] < fin + 3 * 3600 else 1)
    print(f"{len(candidats)} tokens migrés trouvés ; on cherche {nb} nés dans la fenêtre")
    choisis = []
    for mint in candidats[:max_essais]:
        rep = h.api_decodee("/v1/parsed-events/transaction-history",
                            {"address": mint, "limit": 1, "sortOrder": "asc", "commitment": "finalized"},
                            reutilisable=True)
        if rep.get("data"):
            info = info_creation(rep["data"][0])
            # Né dans la fenêtre ET migré avant t0 + 24 h (sinon il n'a pas « pompé » dans notre horizon)
            if info and debut <= info["t0"] < fin and dates[mint] - info["t0"] < config.HORIZON_LABEL_HEURES * 3600:
                choisis.append(info)
        if len(choisis) >= nb:
            break
    return choisis
