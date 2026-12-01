"""Prototype rétrospectif : 20 tokens tirés au hasard + 5 « hors statistiques » (ont migré).
Le même code sert de backfill.

Reprise après plantage : chaque token a un statut ; relancer le script ne refait que ce qui
n'est pas fini, et les réponses déjà payées sont relues depuis data/brut.sqlite.

Usage : uv run python prototype.py
"""

import logging
import sys
import traceback
from datetime import datetime, timezone

import chronologie
import clusters
import config
import echantillon
import financement
import historique
import mesures
import rapport
import stockage
import transactions
from helius import Helius, PlafondAtteint

log = logging.getLogger("prototype")
COL_TRADES = ["mint", "signature", "n", "slot", "ts", "ordre", "lieu", "wallet", "achat", "sol", "tokens",
              "prix_sol", "reserve_sol", "reserve_tokens", "reel_sol", "frais_bps"]
COL_PREMIERS = ["mint", "wallet", "slot", "ts", "ordre", "sol", "est_createur"]


def traiter(h, base, tok):
    h.token_courant = tok["mint"]
    t24 = tok["t0"] + config.HORIZON_LABEL_HEURES * 3600

    trades, couv, etat = transactions.lire_token(h, tok)
    stockage.ecrire(base, "trades", [{k: t[k] for k in COL_TRADES} for t in trades])
    stockage.ecrire(base, "couverture", couv)
    stockage.ecrire(base, "photos", mesures.photos(tok, trades))
    vb = mesures.valeurs_brutes(tok, trades, couv, etat)
    if vb:
        stockage.ecrire(base, "valeurs_brutes", vb)

    premiers = clusters.premiers_acheteurs(tok, trades)
    stockage.ecrire(base, "premiers_acheteurs", [{k: p[k] for k in COL_PREMIERS} for p in premiers])
    fin = financement.financer(h, tok, premiers)
    stockage.ecrire(base, "financements", fin)
    lignes = clusters.regrouper(tok, premiers, fin)
    stockage.ecrire(base, "clusters", lignes)

    membres = clusters.cluster_principal(tok, lignes, premiers)
    detection = clusters.moment_detectable(membres, premiers)
    hist = historique.historiques(h, tok, membres) if membres else []
    stockage.ecrire(base, "historique_wallets", hist)

    if membres and (couv["tronque_60min"] or couv["echantillonne_apres"]):
        ventes = historique.ventes_des_membres(h, tok, membres, t24, couv["pool"])
    else:
        ventes = [t for t in trades if not t["achat"] and t["wallet"] in set(membres)]

    chrono = chronologie.chronologie(tok, trades, membres, detection, ventes)
    financeurs_membres = {f["financeur"] for f in fin if f["saut"] == 1 and f["wallet"] in membres}
    chrono["opaque_dans_cluster"] = int(any(
        f["opaque"] for f in fin if (f["saut"] == 1 and f["wallet"] in membres)
        or (f["saut"] == 2 and f["wallet"] in financeurs_membres)))
    chrono["faux_smart_wallets"] = sum(l["faux_smart"] for l in hist)
    stockage.ecrire(base, "chronologie", chrono)
    stockage.ecrire(base, "suiveur", chronologie.suiveur(tok, trades, detection, ventes, couv))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    base = stockage.ouvrir()
    h = Helius()
    if base.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 0:
        graine = echantillon.tirer(h, base)
        print(f"Tirage fait (graine {graine})")
    echantillon.completer_hors_stats(h, base)
    a_faire = base.execute("SELECT * FROM tokens WHERE statut != 'fait' ORDER BY groupe, t0").fetchall()
    if "--max" in sys.argv:  # pour un essai rapide sur quelques tokens
        a_faire = a_faire[:int(sys.argv[sys.argv.index("--max") + 1])]
    for k, tok in enumerate(a_faire, 1):
        debut = datetime.now(timezone.utc)
        print(f"[{k}/{len(a_faire)}] {tok['groupe']} {tok['symbole']} {tok['mint']} ...", flush=True)
        try:
            traiter(h, base, dict(tok))
            base.execute("UPDATE tokens SET statut = 'fait', erreur = NULL WHERE mint = ?", (tok["mint"],))
        except PlafondAtteint as e:
            print("ARRÊT :", e)
            break
        except Exception as e:  # on note l'erreur et on passe au suivant
            log.error("token %s : %s\n%s", tok["mint"], e, traceback.format_exc())
            base.execute("UPDATE tokens SET statut = 'erreur', erreur = ? WHERE mint = ?", (str(e)[:300], tok["mint"]))
            print("   ERREUR :", str(e)[:200])
        base.commit()
        print(f"   fait en {(datetime.now(timezone.utc) - debut).seconds} s, crédits du jour : {h.credits_du_jour():.0f}",
              flush=True)
    rapport.afficher(h, base)


if __name__ == "__main__":
    main()
