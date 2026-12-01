"""Chronologie du token et gain théorique d'un suiveur.

Chronologie : cluster détectable → première vente du cluster → pic de prix → effondrement
(premier moment après le pic où le prix tombe à 10 % du pic ou moins).
Fenêtre = temps entre « détectable » et « première vente du cluster ».

Suiveur (estimation PRUDENTE, ce n'est pas encore le backtest de la phase 3) :
- il entre `latence` secondes après la détection, APRÈS tous les trades du bloc où il arrive ;
- il sort `latence` secondes après avoir VU la première vente du cluster, donc au prix
  APRÈS cette vente (et après tout le bloc) — jamais au prix de vente des insiders ;
- frais réels du trade (lus dans les données) + frais fixes par transaction ;
- si le cluster a déjà vendu avant que le suiveur puisse entrer : pas d'entrée (gain 0).
"""

import config
import pumpfun
from clusters import slots_de_latence


def chronologie(tok, trades, membres, detection, ventes):
    t24 = tok["t0"] + config.HORIZON_LABEL_HEURES * 3600
    avec_prix = [t for t in trades if t["prix_sol"] and t["ts"] < t24]
    pic = max(avec_prix, key=lambda t: t["prix_sol"]) if avec_prix else None
    effondrement = None
    if pic:
        for t in avec_prix:
            if t["ordre"] > pic["ordre"] and t["prix_sol"] <= 0.1 * pic["prix_sol"]:
                effondrement = t
                break
    premiere_vente = ventes[0] if ventes else None
    # Statut de la fenêtre. « aucune » = le cluster vendait déjà avant d'être détectable :
    # ce n'est PAS une donnée manquante, c'est une fenêtre nulle (on la compte dans les stats).
    if not membres or not detection:
        statut = "pas_de_cluster"
    elif not premiere_vente:
        statut = "pas_de_vente_24h"
    elif premiere_vente["slot"] <= detection["slot"]:
        statut = "aucune"
    else:
        statut = "ouverte"
    return {
        "fenetre_statut": statut,
        "mint": tok["mint"], "taille_cluster": len(membres),
        "t_detectable": detection["ts"] if detection else None,
        "ordre_detectable": detection["ordre"] if detection else None,
        "t_premiere_vente_cluster": premiere_vente["ts"] if premiere_vente else None,
        "ordre_premiere_vente": premiere_vente.get("ordre") if premiere_vente else None,
        "t_pic": pic["ts"] if pic else None,
        "t_effondrement": effondrement["ts"] if effondrement else None,
        "fenetre_s": (premiere_vente["ts"] - detection["ts"]) if (premiere_vente and detection) else None,
    }


def _etat_apres_slot(trades, slot):
    """Dernier trade dont le bloc est ≤ slot (= état du marché quand le suiveur agit)."""
    etat = None
    for t in trades:
        if t["slot"] > slot:
            break
        if t["prix_sol"]:
            etat = t
    return etat


def suiveur(tok, trades, detection, ventes, couverture):
    lignes = []
    if not detection or not tok["cote_sol"]:  # mise en SOL : calcul seulement pour les tokens cotés en SOL
        return lignes
    approx = bool(couverture["tronque_60min"] or couverture["echantillonne_apres"])
    for L in config.LATENCES_SUIVEUR_S:
        base = {"mint": tok["mint"], "latence_s": L, "mise_sol": config.MISE_SUIVEUR_SOL}
        slot_entree = detection["slot"] + slots_de_latence(L)
        if ventes and ventes[0]["slot"] <= slot_entree:
            # Suiveur trop tard : fenêtre nulle à cette latence. Pas de trade, donc pas de gain à moyenner,
            # mais le cas est COMPTÉ dans les stats (statut = trop_tard).
            lignes.append({**base, "statut": "trop_tard", "gain_net_pct": None,
                           "note": "le cluster a vendu avant que le suiveur puisse entrer"})
            continue
        e = _etat_apres_slot(trades, slot_entree)
        tokens = pumpfun.acheter(e["reserve_sol"], e["reserve_tokens"], config.MISE_SUIVEUR_SOL, e["frais_bps"])
        if ventes:
            s = _etat_apres_slot(trades, ventes[0]["slot"] + slots_de_latence(L))
            note = "sortie après la 1re vente du cluster"
        else:
            s = trades[-1]
            note = "pas de vente du cluster avant 24 h : sortie à t+24 h"
        recupere = pumpfun.vendre(s["reserve_sol"], s["reserve_tokens"], tokens, s["frais_bps"])
        gain = (recupere - config.MISE_SUIVEUR_SOL - 2 * config.FRAIS_FIXES_TX_SOL) / config.MISE_SUIVEUR_SOL
        lignes.append({**base, "statut": "trade", "prix_entree": e["prix_sol"], "prix_sortie": s["prix_sol"], "sol_recupere": recupere,
                       "gain_net_pct": 100 * gain, "note": note + (" (données incomplètes : approx.)" if approx else "")})
    return lignes
