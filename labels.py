"""Labels « mort / survivant » calculés à partir des valeurs brutes (rien n'est figé).

Trois définitions à comparer (toutes regardent l'état à t0 + 24 h) :
- D1 « liquidité ou chute » : mort si liquidité < 1 000 $ OU prix ≤ 10 % du plus haut.
  (liquidité = 2 × SOL réellement présents dans la courbe ou le pool, convertis en $)
- D2 « abandon » : mort si plus aucun trade pendant les 6 dernières heures OU prix ≤ 10 % du plus haut.
- D3 « perdant pour qui entre à t+5 min » : mort si prix à 24 h < prix à t+5 min.
  C'est la plus proche de la question de trading.

Usage : uv run python labels.py
"""

import sys

import config
import stockage

DEFINITIONS = {
    "D1_liquidite_ou_chute": "liquidité < 1 000 $ ou prix ≤ 10 % du plus haut",
    "D2_abandon": "aucun trade dans les 6 dernières heures ou prix ≤ 10 % du plus haut",
    "D3_perdant_depuis_5min": "prix à 24 h < prix à t+5 min",
}


def labels(vb, prix_5min, t0):
    """Renvoie {definition: 1 (mort) / 0 (survivant) / None (impossible à calculer)}."""
    t24 = t0 + config.HORIZON_LABEL_HEURES * 3600
    chute = vb["prix_24h"] <= 0.1 * vb["prix_max"]
    liq_usd = 2 * vb["reel_sol_24h"] * vb["sol_usd_24h"] if vb["sol_usd_24h"] else None
    return {
        "D1_liquidite_ou_chute": int(chute or liq_usd < 1000) if liq_usd is not None else None,
        "D2_abandon": int(chute or vb["t_dernier_trade_avant_24h"] < t24 - 6 * 3600),
        "D3_perdant_depuis_5min": int(vb["prix_24h"] < prix_5min) if prix_5min else None,
    }


def multiplicateur_max_apres_5min(vb, prix_5min):
    if not prix_5min or not vb["prix_max_apres_5min"]:
        return None
    return vb["prix_max_apres_5min"] / prix_5min


def tableau(base, groupe="aleatoire"):
    lignes = base.execute(
        "SELECT v.*, t.t0, p.prix AS prix_5min FROM valeurs_brutes v JOIN tokens t USING (mint) "
        "LEFT JOIN photos p ON p.mint = v.mint AND p.minute = 5 WHERE t.groupe = ?", (groupe,)).fetchall()
    resultats = []
    for l in lignes:
        vb = dict(l)
        resultats.append({"mint": vb["mint"], **labels(vb, vb["prix_5min"], vb["t0"]),
                          "mult_max_apres_5min": multiplicateur_max_apres_5min(vb, vb["prix_5min"])})
    return resultats


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    res = tableau(stockage.ouvrir())
    print(f"{len(res)} tokens (groupe aléatoire)")
    for d, texte in DEFINITIONS.items():
        valeurs = [r[d] for r in res if r[d] is not None]
        if valeurs:
            print(f"{d:26s} morts : {sum(valeurs)}/{len(valeurs)} ({100 * sum(valeurs) / len(valeurs):.0f} %)  — {texte}")
