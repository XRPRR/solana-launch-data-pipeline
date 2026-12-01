"""Vérifie que la liste des créations obtenue via l'autorité de mint est COMPLÈTE.

Méthode : sur une fenêtre de 10 minutes passée, on compare deux listes obtenues
de façon indépendante :
  A) les transactions réussies de l'autorité de mint Pump.fun ;
  B) un scan du programme Pump.fun qui cherche les instructions de création
     (create et create_v2, toutes les variantes de l'IDL), y compris quand elles
     sont appelées par un autre programme (scope « transaction »).
Si B contient des créations absentes de A, notre tirage « aléatoire » serait biaisé.

Usage : uv run python verif_completude.py
"""

import sys
import time
from datetime import datetime, timezone

import config
from echantillon import lister_creations
from helius import Helius

sys.stdout.reconfigure(encoding="utf-8")
h = Helius()
h.token_courant = "verif_completude"
credits_depart = h.credits_du_jour()

fin = int(time.time()) - 30 * 3600  # fenêtre de 10 min, il y a ~30 h
debut = fin - 600
print("Fenêtre :", datetime.fromtimestamp(debut, timezone.utc), "→", datetime.fromtimestamp(fin, timezone.utc))

# A) Autorité de mint
a = {s["signature"] for s in lister_creations(h, debut, fin) if not s.get("err")}
print(f"A) autorité de mint : {len(a)} créations réussies")

# B) Scan du programme Pump.fun, instructions de création
b, jeton, pages = {}, None, 0
while True:
    corps = {
        "address": config.PUMPFUN_PROGRAMME,
        "match": {"programs": [{"programId": config.PUMPFUN_PROGRAMME,
                                "instructions": ["create", "create_v2"], "scope": "transaction"}]},
        "returnShape": "signatures", "commitment": "finalized",
        "time": {"gte": debut, "lt": fin}, "budget": {"maxScannedTransactions": 10000},
    }
    if jeton:
        corps["paginationToken"] = jeton
    rep = h.api_decodee("/v1/parsed-events/scan", corps, reutilisable=True)
    pages += 1
    for s in rep.get("data", []):
        b[s["signature"]] = s
    jeton = rep.get("paginationToken")
    infos = rep.get("scan", {})
    print(f"   page {pages} : {infos.get('scannedTransactions')} tx lues, {infos.get('matchedTransactions')} "
          f"créations, arrêt={infos.get('stoppedOn')}, {infos.get('creditsCharged')} crédits")
    if not jeton or h.credits_du_jour() - credits_depart > 600:
        break
print(f"B) scan du programme : {len(b)} créations ({'complet' if not jeton else 'INCOMPLET, plafond de test atteint'})")

manquantes = set(b) - a
en_trop = a - set(b)
print(f"\nCréations vues par le scan mais PAS par l'autorité de mint : {len(manquantes)}")
for s in list(manquantes)[:10]:
    print("   ", s)
print(f"Transactions de l'autorité de mint absentes du scan : {len(en_trop)}")
for s in list(en_trop)[:10]:
    print("   ", s)
print(f"\nCoût de la vérification : {h.credits_du_jour() - credits_depart:.0f} crédits")
