"""Test de connexion : vérifie le client, le cache des réponses brutes, l'adresse
de l'autorité de mint Pump.fun et (si la clé est là) l'API « historique décodé ».

Usage :  uv run python test_connexion.py
Sans clé Helius dans .env, le test passe par le RPC public de Solana (0 crédit).
"""

import os
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

import config
from helius import Helius

sys.stdout.reconfigure(encoding="utf-8")
load_dotenv(config.DOSSIER / ".env")
avec_cle = bool(os.getenv("HELIUS_API_KEY", "").strip())
h = Helius(public=not avec_cle)
h.token_courant = "test_connexion"
print(f"Mode : {'Helius (avec clé)' if avec_cle else 'RPC public Solana (sans clé, 0 crédit)'}\n")


def heure(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if ts else "?"


# 1. Connexion simple
print("1) Dernier slot :", h.rpc("getSlot"))

# 2. Les dernières transactions de l'autorité de mint = des créations de tokens ?
sigs = h.rpc("getSignaturesForAddress", [config.PUMPFUN_AUTORITE_MINT, {"limit": 5}])
print(f"\n2) {len(sigs)} dernières transactions de l'autorité de mint Pump.fun :")
options_tx = config.OPTIONS_TX
creations = 0
for s in sigs:
    if s.get("err"):
        print("   - transaction échouée, ignorée")
        continue
    tx = h.rpc("getTransaction", [s["signature"], options_tx])
    if tx is None:  # pas encore finalisée
        print("   - pas encore finalisée, ignorée")
        continue
    logs = tx["meta"]["logMessages"] or []
    est_creation = any("Instruction: Create" in l for l in logs)
    creations += est_creation
    # Le mint créé = le token dont le solde apparaît sans solde « avant »
    avant = {b["mint"] for b in tx["meta"].get("preTokenBalances", [])}
    nouveaux = {b["mint"] for b in tx["meta"].get("postTokenBalances", [])} - avant
    nb_program_data = sum(l.startswith("Program data:") for l in logs)
    print(f"   - {heure(tx['blockTime'])}  création={est_creation}  "
          f"mint={', '.join(nouveaux) or '?'}  lignes 'Program data'={nb_program_data}")
print(f"   => {creations} créations sur {len(sigs)} transactions")

# 3. Le cache : relire la même transaction ne doit rien coûter
if sigs:
    h.rpc("getTransaction", [sigs[0]["signature"], options_tx])
    print("\n3) 2e lecture de la même transaction : relue depuis le disque (0 crédit)")

# 4. API « historique décodé » (Parsed Events), seulement avec une clé
if avec_cle and sigs:
    print("\n4) API historique décodé :")
    rep = h.api_decodee(
        "/v1/parsed-events/transaction-history",
        {"address": config.PUMPFUN_AUTORITE_MINT, "limit": 3, "commitment": "finalized"},
    )
    for t in rep.get("data", []):
        p = t.get("parsed") or {}
        resume = (p.get("summary") or {}).get("description") or (p.get("summary") or {}).get("type")
        noms = sorted({i.get("instructionName") for i in p.get("instructions", []) if i.get("instructionName")})
        print(f"   - {heure(p.get('blockTime'))}  statut={t.get('parserStatus')}  résumé={resume}")
        print(f"     instructions décodées : {', '.join(noms)}")
else:
    print("\n4) API historique décodé : test sauté (pas encore de clé dans .env)")

# 5. Coût
print(f"\n5) Crédits Helius payés aujourd'hui : {h.credits_du_jour():.0f} / plafond {h.plafond_jour}")
for token, credits, payes, caches in h.rapport_par_token():
    print(f"   {token} : {credits:.0f} crédits, {payes} appels payés, {caches} relus du disque")
