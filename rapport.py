"""Rapport du prototype : coût réel par token, fenêtres, suiveur, règle « synchro », labels.
Les 20 tokens aléatoires (seuls à compter dans les statistiques) et les 5 hors statistiques
sont présentés séparément.

Usage : uv run python rapport.py
"""

import statistics
import sys

import clusters
import config
import labels
import stockage
from helius import Helius

COTATION = {config.SOL_NATIF: "SOL", config.WSOL: "SOL",
            "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
            "TTWofwAge91oFhZs7kpQdyrVRkmevgM88xijGvQFbKo": "TTWO"}
TITRES = {"aleatoire": "20 TOKENS TIRÉS AU HASARD (comptent dans les statistiques)",
          "hors_stats": "5 TOKENS HORS STATISTIQUES (ont migré ; uniquement pour vérifier la détection)"}


def _un(base, sql, *args):
    r = base.execute(sql, args).fetchone()
    return dict(r) if r else {}


def effet_synchro(base, tok):
    """(la règle synchro relie-t-elle des portefeuilles ?, le cluster principal change-t-il sans elle ?)"""
    premiers = [dict(r) for r in base.execute("SELECT * FROM premiers_acheteurs WHERE mint = ?", (tok["mint"],))]
    fin = [dict(r) for r in base.execute("SELECT * FROM financements WHERE mint = ?", (tok["mint"],))]
    if not premiers:
        return False, False
    avec = clusters.regrouper(tok, premiers, fin, avec_synchro=True)
    sans = clusters.regrouper(tok, premiers, fin, avec_synchro=False)
    declenche = any("financement_synchronise" in l["liens"] for l in avec)
    change = set(clusters.cluster_principal(tok, avec, premiers)) != set(clusters.cluster_principal(tok, sans, premiers))
    return declenche, change


def section(base, couts, groupe):
    toks = [dict(r) for r in base.execute("SELECT * FROM tokens WHERE groupe = ? ORDER BY t0", (groupe,))]
    if not toks:
        return
    print("\n" + "=" * 132)
    print(TITRES[groupe])
    print("=" * 132)
    print(f"{'token':12s} {'cote':4s} {'crédits':>7s} {'tx60':>6s} {'tronq':>5s} {'éch.':>4s} {'migré':>5s} "
          f"{'cluster':>7s} {'synchro':>7s} {'fenêtre':>16s} {'opaq':>4s} {'fauxSW':>6s}   suiveur 1 s | 3 s | 10 s | 30 s")
    print("-" * 132)
    faits, nb_synchro, nb_change = [], 0, 0
    for tok in toks:
        cout = couts.get(tok["mint"], 0)
        nom = (tok["symbole"] or "?")[:12]
        cote = COTATION.get(tok["quote_mint"], tok["quote_mint"][:4])
        if tok["statut"] != "fait":
            print(f"{nom:12s} {cote:4s} {cout:7.0f}   statut = {tok['statut']} {tok['erreur'] or ''}"[:132])
            continue
        faits.append((tok, cout))
        c = _un(base, "SELECT * FROM couverture WHERE mint = ?", tok["mint"])
        ch = _un(base, "SELECT * FROM chronologie WHERE mint = ?", tok["mint"])
        declenche, change = effet_synchro(base, tok)
        nb_synchro += declenche
        nb_change += change
        statut = ch.get("fenetre_statut") or "?"
        fenetre = f"{ch['fenetre_s']} s" if statut == "ouverte" else statut.replace("_", " ")
        suiv = []
        for r in base.execute("SELECT * FROM suiveur WHERE mint = ? ORDER BY latence_s", (tok["mint"],)):
            suiv.append("trop tard" if r["statut"] == "trop_tard" else f"{r['gain_net_pct']:+.0f} %")
        if not suiv:
            suiv = ["-"] if tok["cote_sol"] else ["(non coté SOL)"]
        print(f"{nom:12s} {cote:4s} {cout:7.0f} {c['nb_tx_60min']:6d} {c['tronque_60min']:5d} "
              f"{c['echantillonne_apres']:4d} {int(bool(c['t_migration'])):5d} {ch['taille_cluster']:7d} "
              f"{'oui' if declenche else 'non':>7s} {fenetre:>16s} {ch['opaque_dans_cluster']:4d} "
              f"{ch['faux_smart_wallets']:6d}   {' | '.join(suiv)}")
    print("-" * 132)
    if not faits:
        return
    liste = [c for _, c in faits]
    print(f"COÛT : {len(liste)} tokens, total {sum(liste):.0f} crédits, moyenne {statistics.mean(liste):.0f}, "
          f"médiane {statistics.median(liste):.0f}, min {min(liste):.0f}, max {max(liste):.0f}")
    if groupe == "aleatoire":
        moy = statistics.mean(liste)
        print(f"      au plafond de {config_plafond()} crédits/jour : ≈ {config_plafond() / moy:.0f} tokens/jour "
              f"avec l'analyse complète")

    # Fenêtres : on compte TOUS les cas, y compris « aucune »
    mints = [t["mint"] for t, _ in faits]
    marques = ",".join("?" * len(mints))
    statuts = {}
    for r in base.execute(f"SELECT fenetre_statut, fenetre_s FROM chronologie WHERE mint IN ({marques})", mints):
        statuts.setdefault(r["fenetre_statut"], []).append(r["fenetre_s"])
    avec_cluster = sum(len(v) for k, v in statuts.items() if k != "pas_de_cluster")
    print(f"CLUSTERS : {avec_cluster}/{len(faits)} tokens ont un cluster d'au moins 2 portefeuilles")
    if avec_cluster:
        ouvertes = sorted(v for v in statuts.get("ouverte", []) if v is not None)
        print(f"FENÊTRES (sur {avec_cluster} clusters) : aucune = {len(statuts.get('aucune', []))}, "
              f"ouverte = {len(ouvertes)}, pas de vente du cluster en 24 h = {len(statuts.get('pas_de_vente_24h', []))}"
              + (f" ; fenêtres ouvertes : médiane {statistics.median(ouvertes):.0f} s, "
                 f"min {min(ouvertes)} s, max {max(ouvertes)} s" if ouvertes else ""))
        for L in config.LATENCES_SUIVEUR_S:
            rs = [dict(r) for r in base.execute(
                f"SELECT * FROM suiveur WHERE latence_s = ? AND mint IN ({marques})", [L] + mints)]
            trades = [r["gain_net_pct"] for r in rs if r["statut"] == "trade"]
            trop_tard = sum(r["statut"] == "trop_tard" for r in rs)
            texte = (f"médiane {statistics.median(trades):+.0f} %, gagnants {sum(g > 0 for g in trades)}/{len(trades)}"
                     if trades else "aucun trade")
            print(f"   suiveur à {L:>2d} s : {len(rs)} cas = {len(trades)} trades + {trop_tard} trop tard ; {texte}")
    print(f"RÈGLE « financement synchronisé » : déclenche sur {nb_synchro}/{len(faits)} tokens ; "
          f"change le cluster principal sur {nb_change}/{len(faits)}")
    non_sol = [(t["symbole"], COTATION.get(t["quote_mint"], t["quote_mint"])) for t, _ in faits if not t["cote_sol"]]
    if non_sol:
        print("NON COTÉS EN SOL :", ", ".join(f"{s} ({q})" for s, q in non_sol))
    if groupe == "aleatoire":
        res = labels.tableau(base, "aleatoire")
        for d, texte in labels.DEFINITIONS.items():
            v = [r[d] for r in res if r[d] is not None]
            if v:
                print(f"LABEL {d:24s} morts {sum(v):2d}/{len(v):2d} ({100 * sum(v) / len(v):3.0f} %)  — {texte}")


_PLAFOND = [30000]


def config_plafond():
    return _PLAFOND[0]


def afficher(h, base):
    _PLAFOND[0] = h.plafond_jour
    couts = {t: c for t, c, _, _ in h.rapport_par_token()}
    for groupe in ("aleatoire", "hors_stats"):
        section(base, couts, groupe)
    mints = {r[0] for r in base.execute("SELECT mint FROM tokens")}
    autres = sum(c for t, c in couts.items() if t not in mints)
    print(f"\nAutres coûts (tirage, tests, vérifications) : {autres:.0f} crédits")
    print(f"Crédits payés aujourd'hui (UTC) : {h.credits_du_jour():.0f} / {h.plafond_jour}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    afficher(Helius(), stockage.ouvrir())
