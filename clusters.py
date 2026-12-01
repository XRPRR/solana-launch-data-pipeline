"""Regroupe les premiers acheteurs en « clusters » : des portefeuilles qui semblent
contrôlés par la même personne.

Deux portefeuilles sont reliés si (poids entre parenthèses) :
- même financeur direct, et ce financeur est un portefeuille ordinaire (1) ;
- l'un a été financé par le créateur ou par un autre premier acheteur (2) ;
- même financeur au 2e saut (0,5) ;
- financés à ≤ 2 s d'intervalle dans l'heure qui précède le lancement (1) ;
- portefeuille neuf (≤ 5 tx avant, ou né < 24 h avant) qui achète dans le bloc de création,
  relié au créateur (1) : signe de « bundle ».
Les hubs (exchanges/services) et les financements opaques ne créent PAS de lien à eux seuls
(un même exchange finance des milliers d'inconnus), mais ils sont signalés.
"""

import math

import config


def premiers_acheteurs(tok, trades):
    """Premier achat de chaque portefeuille dans les NB_BLOCS_PREMIERS_ACHETEURS premiers blocs."""
    limite = tok["slot"] + config.NB_BLOCS_PREMIERS_ACHETEURS - 1
    vus = {}
    for t in trades:
        if t["slot"] > limite:
            break
        if t["achat"] and t["wallet"] not in vus:
            vus[t["wallet"]] = {"mint": tok["mint"], "wallet": t["wallet"], "slot": t["slot"], "ts": t["ts"],
                                "ordre": t["ordre"], "sol": t["sol"], "signature": t["signature"],
                                "est_createur": int(t["wallet"] == tok["createur"])}
    return list(vus.values())


def regrouper(tok, premiers, financements, avec_synchro=True):
    """avec_synchro=False : sans la règle « financement synchronisé » (pour mesurer son effet)."""
    wallets = [p["wallet"] for p in premiers]
    parent = {w: w for w in wallets}
    raisons = {w: set() for w in wallets}
    poids = {}

    def racine(w):
        while parent[w] != w:
            parent[w] = parent[parent[w]]
            w = parent[w]
        return w

    def relier(a, b, raison, p):
        if a not in parent or b not in parent or a == b:
            return
        raisons[a].add(raison)
        raisons[b].add(raison)
        ra, rb = racine(a), racine(b)
        total = poids.get(ra, 0) + poids.get(rb, 0) + p
        parent[rb] = ra
        poids[ra] = total

    saut1 = {f["wallet"]: f for f in financements if f["saut"] == 1}
    saut2 = {f["wallet"]: f for f in financements if f["saut"] == 2}

    # Même financeur direct (portefeuille ordinaire)
    par_financeur = {}
    for w in wallets:
        f = saut1.get(w)
        if f and f["financeur"]:
            if f["financeur"] in parent:  # financé par le créateur ou un autre premier acheteur
                relier(w, f["financeur"], "finance_par_premier_acheteur", 2)
            elif f["type_financeur"] == "portefeuille":
                par_financeur.setdefault(f["financeur"], []).append(w)
    for groupe in par_financeur.values():
        for w in groupe[1:]:
            relier(groupe[0], w, "meme_financeur", 1)

    # Même financeur au 2e saut
    par_f2 = {}
    for w in wallets:
        f1 = saut1.get(w)
        f2 = saut2.get(f1["financeur"]) if f1 and f1["financeur"] else None
        if f2 and f2["financeur"]:
            if f2["financeur"] in parent:
                relier(w, f2["financeur"], "finance_par_premier_acheteur_saut2", 1)
            elif f2["type_financeur"] == "portefeuille":
                par_f2.setdefault(f2["financeur"], []).append(w)
    for groupe in par_f2.values():
        for w in groupe[1:]:
            relier(groupe[0], w, "meme_financeur_saut2", 0.5)

    # Financement synchronisé : financés à ≤ 2 s d'intervalle, dans l'heure avant le lancement.
    # (Vu sur un vrai token : 4 acheteurs du bloc de création financés à la même seconde,
    # 41 s avant le lancement, par 4 intermédiaires différents.)
    recents = sorted((saut1[w]["ts"], w) for w in wallets
                     if saut1.get(w) and saut1[w]["ts"] and 0 <= tok["t0"] - saut1[w]["ts"] <= 3600)
    for i, (ts_a, a) in enumerate(recents if avec_synchro else []):
        for ts_b, b in recents[i + 1:]:
            if ts_b - ts_a > 2:
                break
            relier(a, b, "financement_synchronise", 1)

    # Bundle : portefeuille neuf qui achète dans le bloc de création
    createur = tok["createur"]
    for p in premiers:
        f = saut1.get(p["wallet"])
        if p["wallet"] == createur or p["slot"] != tok["slot"] or not f:
            continue
        neuf = f["nb_tx_avant"] <= 5 or (f["premiere_tx"] and tok["t0"] - f["premiere_tx"] < 24 * 3600)
        if neuf:
            relier(createur, p["wallet"], "bundle_bloc_creation_portefeuille_neuf", 1)

    lignes = []
    for w in wallets:
        r = racine(w)
        lignes.append({"mint": tok["mint"], "wallet": w, "cluster": wallets.index(r),
                       "liens": ",".join(sorted(raisons[w])), "score": poids.get(r, 0),
                       "contient_createur": int(racine(createur) == r) if createur in parent else 0})
    return lignes


def cluster_principal(tok, lignes, premiers):
    """Le cluster « insider » étudié : celui du créateur s'il a ≥ 2 membres, sinon le plus gros
    (en SOL achetés) parmi ceux d'au moins 2 membres. Renvoie la liste des membres (ou [])."""
    sol = {p["wallet"]: p["sol"] for p in premiers}
    groupes = {}
    for l in lignes:
        groupes.setdefault(l["cluster"], []).append(l)
    candidats = [g for g in groupes.values() if len(g) >= 2]
    if not candidats:
        return []
    avec_createur = [g for g in candidats if g[0]["contient_createur"]]
    choix = avec_createur[0] if avec_createur else max(candidats, key=lambda g: sum(sol[m["wallet"]] for m in g))
    return sorted((m["wallet"] for m in choix), key=lambda w: -sol[w])


def moment_detectable(membres, premiers):
    """Le cluster devient détectable quand son 2e membre a acheté (les financements, eux,
    sont antérieurs). Renvoie le premier achat de ce 2e membre."""
    achats = sorted((p for p in premiers if p["wallet"] in membres), key=lambda p: p["ordre"])
    return achats[1] if len(achats) >= 2 else None


def slots_de_latence(latence_s):
    return math.ceil(latence_s / config.SECONDES_PAR_SLOT)
