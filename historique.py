"""Passé des insiders, et repérage des « faux smart wallets ».

Anti-fuite : on ne lit QUE l'historique antérieur au lancement du token étudié.

Pour chaque portefeuille du cluster (au plus MAX_MEMBRES_HISTORIQUE), un scan Helius retrouve
ses trades Pump.fun passés (sur la courbe de liaison) : ~10 à 30 crédits par portefeuille.
- pnl_sol : SOL récupérés en ventes − SOL dépensés en achats, sur les tokens vendus (réalisé).
- taux_gain : part des tokens vendus avec un gain.
- faux smart wallet : bilan qui a l'air gagnant (≥ 5 tokens vendus, ≥ 60 % de gains, pnl > 0)
  ET présent dans le cluster insider de ce token. Un copieur qui le suit se ferait piéger.
Limite : les trades faits après migration (PumpSwap) ne sont pas comptés.
"""

import config
import pumpfun

PAGES_MAX = 2


def lire_passe(h, wallet, avant_ts):
    txs, jeton = [], None
    for _ in range(PAGES_MAX):
        corps = {"address": wallet,
                 "match": {"programs": [{"programId": config.PUMPFUN_PROGRAMME}]},
                 "returnShape": "transactions", "limit": 100, "sortOrder": "desc", "commitment": "finalized",
                 "time": {"lt": avant_ts}, "budget": {"maxScannedTransactions": 10000}}
        if jeton:
            corps["paginationToken"] = jeton
        rep = h.api_decodee("/v1/parsed-events/scan", corps, reutilisable=True)
        txs.extend(rep.get("data", []))
        jeton = rep.get("paginationToken")
        if not jeton:
            return txs, True
    return txs, False


def bilan(wallet, txs):
    par_token, crees = {}, set()
    for tx in txs:
        p = tx.get("parsed") or {}
        if p.get("transactionStatus") != "OK":
            continue
        for ins in p.get("instructions", []):
            a = (ins.get("decoded") or {}).get("args") or {}
            if ins.get("programId") != config.PUMPFUN_PROGRAMME:
                continue
            if ins.get("instructionName") == "CreateEvent" and (a.get("creator") == wallet or a.get("user") == wallet):
                crees.add(a.get("mint"))
            if ins.get("instructionName") == "TradeEvent" and a.get("user") == wallet:
                sol = pumpfun._i(a.get("quote_amount") or a.get("sol_amount")) / pumpfun.DEC_SOL
                b = par_token.setdefault(a.get("mint"), {"achats": 0.0, "ventes": 0.0})
                b["achats" if a.get("is_buy") else "ventes"] += sol
    vendus = {m: b for m, b in par_token.items() if b["ventes"] > 0}
    gains = [b["ventes"] - b["achats"] for b in vendus.values()]
    return {"nb_tokens": len(par_token), "nb_crees": len(crees), "nb_vendus": len(vendus),
            "pnl_sol": sum(gains), "taux_gain": (sum(g > 0 for g in gains) / len(gains)) if gains else None}


def historiques(h, tok, membres):
    lignes = []
    for w in membres[:config.MAX_MEMBRES_HISTORIQUE]:
        txs, complet = lire_passe(h, w, tok["t0"])
        b = bilan(w, txs)
        faux = int(b["nb_vendus"] >= 5 and (b["taux_gain"] or 0) >= 0.6 and b["pnl_sol"] > 0)
        lignes.append({"mint": tok["mint"], "wallet": w, "avant_ts": tok["t0"], **b,
                       "nb_tx_lues": len(txs), "complet": int(complet), "faux_smart": faux})
    return lignes


def ventes_des_membres(h, tok, membres, t_fin, pool=None):
    """Ventes de CE token par les membres, lues directement sur leurs portefeuilles
    (utile quand les trades du token ont été échantillonnés)."""
    ventes = []
    for w in membres[:config.MAX_MEMBRES_HISTORIQUE]:
        rep = h.api_decodee("/v1/parsed-events/scan", {
            "address": w, "match": {"mints": [{"mint": tok["mint"]}]},
            "returnShape": "transactions", "limit": 100, "sortOrder": "asc", "commitment": "finalized",
            "time": {"gte": tok["t0"], "lt": t_fin}, "budget": {"maxScannedTransactions": 10000}},
            reutilisable=True)
        for tx in rep.get("data", []):
            for t in pumpfun.trades_de_tx(tx, tok["mint"], pool):
                if not t["achat"] and t["wallet"] == w:
                    ventes.append(t)
    return sorted(ventes, key=lambda t: (t["slot"], t["n"]))
