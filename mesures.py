"""Photos à t+1/5/15/60 min et valeurs brutes pour les labels, calculées depuis les trades.

Holders, top 10 et part du créateur sont APPROCHÉS à partir des trades (achats − ventes de
chaque portefeuille) : les simples transferts de tokens entre portefeuilles ne sont pas vus.
"""

import requests

import config
import pumpfun

MINUTES_PHOTOS = [1, 5, 15, 60]
_cache_sol_usd = {}


def photos(tok, trades):
    lignes = []
    for m in MINUTES_PHOTOS:
        limite = tok["t0"] + m * 60
        avant = [t for t in trades if t["ts"] < limite]
        if not avant:
            continue
        soldes, acheteurs = {}, set()
        cree_achete = cree_vendu = 0.0
        for t in avant:
            signe = 1 if t["achat"] else -1
            soldes[t["wallet"]] = soldes.get(t["wallet"], 0) + signe * t["tokens"]
            if t["achat"]:
                acheteurs.add(t["wallet"])
            if t["wallet"] == tok["createur"]:
                if t["achat"]:
                    cree_achete += t["tokens"]
                else:
                    cree_vendu += t["tokens"]
        positifs = sorted((s for s in soldes.values() if s > 1), reverse=True)
        dernier = avant[-1]
        lignes.append({
            "mint": tok["mint"], "minute": m, "prix": dernier["prix_sol"],
            "mcap_sol": dernier["prix_sol"] * pumpfun.OFFRE_TOTALE if dernier["prix_sol"] else None,
            "reel_sol": dernier["reel_sol"], "nb_acheteurs": len(acheteurs),
            "nb_achats": sum(t["achat"] for t in avant), "nb_ventes": sum(not t["achat"] for t in avant),
            "volume_sol": sum(t["sol"] for t in avant), "nb_holders": len(positifs),
            "part_top10": sum(positifs[:10]) / pumpfun.OFFRE_TOTALE,
            "part_createur": max(soldes.get(tok["createur"], 0), 0) / pumpfun.OFFRE_TOTALE,
            "createur_a_vendu": int(cree_vendu > 0),
            "createur_vendu_pct": cree_vendu / cree_achete if cree_achete else None})
    return lignes


def sol_usd(ts):
    """Prix du SOL en dollars à l'instant ts (API publique Binance, sans clé). None si indisponible."""
    minute = ts - ts % 60
    if minute not in _cache_sol_usd:
        try:
            r = requests.get("https://api.binance.com/api/v3/klines",
                             params={"symbol": "SOLUSDT", "interval": "1m", "startTime": minute * 1000, "limit": 1},
                             timeout=10)
            _cache_sol_usd[minute] = float(r.json()[0][4]) if r.status_code == 200 and r.json() else None
        except (requests.RequestException, ValueError, IndexError):
            _cache_sol_usd[minute] = None
    return _cache_sol_usd[minute]


def valeurs_brutes(tok, trades, couverture, etat_24h):
    t24 = tok["t0"] + config.HORIZON_LABEL_HEURES * 3600
    avec_prix = [t for t in trades if t["prix_sol"] and t["ts"] < t24]
    if not avec_prix:
        return None
    premier = avec_prix[0]
    pic = max(avec_prix, key=lambda t: t["prix_sol"])
    apres5 = [t["prix_sol"] for t in avec_prix if t["ts"] >= tok["t0"] + 300]
    fin = etat_24h or avec_prix[-1]
    return {
        "mint": tok["mint"], "prix_lancement": premier["prix_sol"],
        "mcap_lancement_sol": premier["prix_sol"] * pumpfun.OFFRE_TOTALE,
        "prix_max": pic["prix_sol"], "t_max": pic["ts"], "prix_max_apres_5min": max(apres5) if apres5 else None,
        "prix_24h": fin["prix_sol"], "mcap_24h_sol": fin["prix_sol"] * pumpfun.OFFRE_TOTALE,
        "reel_sol_24h": fin["reel_sol"], "lieu_24h": fin["lieu"], "t_dernier_trade_avant_24h": fin["ts"],
        "migre_avant_24h": int(bool(couverture["t_migration"] and couverture["t_migration"] < t24)),
        # Pour un token coté dans une autre monnaie, les montants ne sont pas en SOL : pas de conversion en $
        "sol_usd_24h": sol_usd(t24) if tok["cote_sol"] else None}
