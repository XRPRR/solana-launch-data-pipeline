"""Graphe de financement des premiers acheteurs : d'où viennent leurs SOL (2 sauts en arrière),
et combien de temps avant le lancement.

Pour chaque portefeuille, on lit ses 100 dernières transactions AVANT son achat (10 crédits)
et on prend le dernier virement entrant d'au moins FINANCEMENT_MIN_SOL.

Type du financeur :
- bridge / swap_instantane / mixeur / exchange : d'après etiquettes.csv ou le nom du programme
  utilisé dans la transaction de financement (bridges reconnus automatiquement par leur nom).
  bridge, swap_instantane et mixeur = « financement opaque » (signal potentiel d'insider).
- hub : financeur très actif (≥ HUB_NB_TX transactions en moins de HUB_HEURES) qui n'est pas
  étiqueté. C'est un exchange ou un service (on ne sait pas lequel) : on ne remonte pas plus loin.
- portefeuille : un portefeuille ordinaire, on peut remonter d'un saut de plus.
"""

import csv

import config

HISTO = "/v1/parsed-events/transaction-history"
MOTS_BRIDGE = ("wormhole", "debridge", "dln", "mayan", "allbridge", "cctp", "token_messenger", "portal", "relay")
MOTS_MIXEUR = ("mixer", "tornado", "privacy", "elusiv")
OPAQUES = {"bridge", "swap_instantane", "mixeur"}


def charger_etiquettes():
    etiquettes = {}
    try:
        with open(config.DOSSIER / "etiquettes.csv", encoding="utf-8") as f:
            for ligne in csv.DictReader(l for l in f if not l.startswith("#")):
                etiquettes[ligne["adresse"].strip()] = ligne["type"].strip()
    except FileNotFoundError:
        pass
    return etiquettes


def _dernier_financement(h, wallet, avant_ts, signature_a_ignorer=None):
    """Dernier virement entrant (≥ seuil) reçu par `wallet` jusqu'à `avant_ts`."""
    rep = h.api_decodee(HISTO, {"address": wallet, "limit": 100, "sortOrder": "desc", "commitment": "finalized",
                                "time": {"lte": avant_ts}}, reutilisable=True)
    txs = [t for t in rep.get("data", []) if t["signature"] != signature_a_ignorer]
    nb_avant = len(txs)
    premiere = None if rep.get("paginationToken") else ((txs[-1].get("parsed") or {}).get("blockTime") if txs else None)
    for tx in txs:  # du plus récent au plus ancien
        p = tx.get("parsed") or {}
        for v in p.get("nativeTransfers") or []:
            if v.get("toUserAccount") == wallet and v.get("fromUserAccount") not in (wallet, None) \
                    and int(v.get("amount", 0)) >= config.FINANCEMENT_MIN_SOL * 1e9:
                programmes = {(i.get("programName") or "").lower() for i in p.get("instructions", [])}
                return {"financeur": v["fromUserAccount"], "montant_sol": int(v["amount"]) / 1e9,
                        "ts": p.get("blockTime"), "signature": tx["signature"], "programmes": programmes,
                        "nb_tx_avant": nb_avant, "premiere_tx": premiere}
    return {"financeur": None, "nb_tx_avant": nb_avant, "premiere_tx": premiere}


def _type_financeur(h, f, etiquettes):
    if f["financeur"] is None:
        return "introuvable"
    if f["financeur"] in etiquettes:
        return etiquettes[f["financeur"]]
    if any(m in prog for prog in f["programmes"] for m in MOTS_BRIDGE):
        return "bridge"
    if any(m in prog for prog in f["programmes"] for m in MOTS_MIXEUR):
        return "mixeur"
    # Hub ? On regarde l'activité du financeur JUSTE AVANT ce virement (passé figé : 1 crédit)
    sigs = h.rpc("getSignaturesForAddress", [f["financeur"], {"limit": config.HUB_NB_TX, "before": f["signature"],
                                                                "commitment": "finalized"}], reutilisable=True)
    if len(sigs) >= config.HUB_NB_TX and sigs[-1].get("blockTime") and f["ts"] \
            and f["ts"] - sigs[-1]["blockTime"] < config.HUB_HEURES * 3600:
        return "hub"
    return "portefeuille"


def financer(h, tok, premiers):
    """Graphe de financement (2 sauts) des premiers acheteurs. Renvoie les lignes à stocker."""
    etiquettes = charger_etiquettes()
    lignes, a_remonter = [], [(p["wallet"], p["ts"], p.get("signature"), 1) for p in premiers]
    deja = set()
    while a_remonter:
        wallet, avant_ts, sig, saut = a_remonter.pop(0)
        if (wallet, saut) in deja:
            continue
        deja.add((wallet, saut))
        f = _dernier_financement(h, wallet, avant_ts, sig)
        type_f = _type_financeur(h, f, etiquettes)
        lignes.append({
            "mint": tok["mint"], "wallet": wallet, "saut": saut, "financeur": f["financeur"],
            "montant_sol": f.get("montant_sol"), "ts": f.get("ts"),
            "avant_lancement_s": (tok["t0"] - f["ts"]) if f.get("ts") else None,
            "type_financeur": type_f, "opaque": int(type_f in OPAQUES), "signature": f.get("signature"),
            "nb_tx_avant": f["nb_tx_avant"], "premiere_tx": f["premiere_tx"]})
        if saut < config.SAUTS_FINANCEMENT and type_f == "portefeuille":
            a_remonter.append((f["financeur"], f["ts"], f["signature"], saut + 1))
    return lignes
