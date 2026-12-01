"""Lecture des trades Pump.fun (courbe de liaison) et PumpSwap (pool après migration),
à partir des transactions déjà décodées par Helius, et formules de prix.

Vérifié sur de vraies transactions (21/11/2026) :
- Courbe : les réserves du TradeEvent sont celles APRÈS le trade.
  Prix = réserve virtuelle SOL / réserve virtuelle tokens. Frais ≈ 0,95 % + 0,30 % créateur.
- Pool PumpSwap : les réserves du BuyEvent/SellEvent sont celles AVANT le trade, et le prix
  utilise (réserve SOL + virtual_quote_reserves) / réserve tokens. Frais ≈ 0,20 + 0,05 + 0,95 %.
"""

import config

DEC_SOL = 1e9  # 1 SOL = 10^9 lamports
DEC_TOKEN = 1e6  # les tokens Pump.fun ont 6 décimales
OFFRE_TOTALE = 1e9  # 1 milliard de tokens


def _i(x):
    return int(x) if x not in (None, "") else 0


def trades_de_tx(tx, mint, pool=None, dec_quote=DEC_SOL):
    """Liste des trades de CE token dans une transaction décodée.
    dec_quote : 10^décimales de la monnaie de cotation (SOL = 10^9, USDC = 10^6...).
    Les montants « sol » sont alors exprimés dans cette monnaie."""
    p = tx.get("parsed") or {}
    if p.get("transactionStatus") != "OK":
        return []
    sortie = []
    for n, ins in enumerate(p.get("instructions", [])):
        nom = ins.get("instructionName")
        a = (ins.get("decoded") or {}).get("args") or {}
        base = {"signature": tx["signature"], "n": n, "slot": p.get("slot")}
        if nom == "TradeEvent" and ins.get("programId") == config.PUMPFUN_PROGRAMME and a.get("mint") == mint:
            vq = _i(a.get("virtual_quote_reserves") or a.get("virtual_sol_reserves")) / dec_quote
            vt = _i(a.get("virtual_token_reserves")) / DEC_TOKEN
            sortie.append({**base, "lieu": "courbe", "ts": _i(a.get("timestamp")) or p.get("blockTime"),
                           "wallet": a.get("user"), "achat": int(bool(a.get("is_buy"))),
                           "sol": _i(a.get("quote_amount") or a.get("sol_amount")) / dec_quote,
                           "tokens": _i(a.get("token_amount")) / DEC_TOKEN,
                           "reserve_sol": vq, "reserve_tokens": vt, "prix_sol": vq / vt if vt else None,
                           "reel_sol": _i(a.get("real_quote_reserves") or a.get("real_sol_reserves")) / dec_quote,
                           "frais_bps": _i(a.get("fee_basis_points")) + _i(a.get("creator_fee_basis_points"))})
        elif (nom in ("BuyEvent", "SellEvent") and ins.get("programId") == config.PUMPSWAP_PROGRAMME
              and pool and a.get("pool") == pool):
            achat = nom == "BuyEvent"
            b_avant = _i(a.get("pool_base_token_reserves"))
            q_avant = _i(a.get("pool_quote_token_reserves")) + _i(a.get("virtual_quote_reserves"))
            # Attention : selon la variante d'instruction, quote_amount_in et user_quote_amount_in
            # échangent leur sens (montant total payé / montant net). Le total payé = le plus grand.
            if achat:
                b = _i(a.get("base_amount_out"))
                q = max(_i(a.get("quote_amount_in")), _i(a.get("user_quote_amount_in")))
                b_apres, q_apres = b_avant - b, q_avant + _i(a.get("quote_amount_in_with_lp_fee"))
            else:
                b = _i(a.get("base_amount_in"))
                recus = [v for v in (_i(a.get("quote_amount_out")), _i(a.get("user_quote_amount_out"))) if v]
                q = min(recus) if recus else 0  # SOL réellement reçus = le plus petit (net de frais)
                b_apres = b_avant + b
                q_apres = q_avant - _i(a.get("quote_amount_out_without_lp_fee") or a.get("quote_amount_out"))
            bt, qs = b_apres / DEC_TOKEN, q_apres / dec_quote
            sortie.append({**base, "lieu": "pool", "ts": _i(a.get("timestamp")) or p.get("blockTime"),
                           "wallet": a.get("user"), "achat": int(achat), "sol": q / dec_quote, "tokens": b / DEC_TOKEN,
                           "reserve_sol": qs, "reserve_tokens": bt, "prix_sol": qs / bt if bt else None,
                           "reel_sol": (q_apres - _i(a.get("virtual_quote_reserves"))) / dec_quote,
                           "frais_bps": _i(a.get("lp_fee_basis_points")) + _i(a.get("protocol_fee_basis_points"))
                           + _i(a.get("coin_creator_fee_basis_points"))})
    return sortie


def migration_de_tx(tx, courbe):
    """Si la transaction migre cette courbe vers PumpSwap : (adresse du pool, horodatage)."""
    p = tx.get("parsed") or {}
    if p.get("transactionStatus") != "OK":
        return None
    for ins in p.get("instructions", []):
        if ins.get("instructionName") in ("migrate", "migrate_v2") and ins.get("decoded"):
            comptes = {c["name"]: c["pubkey"] for c in ins["decoded"].get("accounts", [])}
            if comptes.get("bonding_curve") == courbe and comptes.get("pool"):
                return comptes["pool"], p.get("blockTime")
    return None


# ------------------------------------------------------------- formules d'échange
def acheter(reserve_sol, reserve_tokens, sol_paye, frais_bps):
    """Tokens reçus pour sol_paye SOL (produit constant ; les frais sont prélevés en plus)."""
    sol_net = sol_paye / (1 + frais_bps / 10_000)
    return reserve_tokens * sol_net / (reserve_sol + sol_net)


def vendre(reserve_sol, reserve_tokens, tokens, frais_bps):
    """SOL reçus en vendant `tokens` (produit constant, frais déduits)."""
    brut = reserve_sol * tokens / (reserve_tokens + tokens)
    return brut * (1 - frais_bps / 10_000)
