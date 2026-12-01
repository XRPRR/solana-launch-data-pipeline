"""Base SQLite de l'observatoire : tokens, trades, valeurs brutes et analyses.

Règles :
- Pas de doublons : chaque table a une clé unique, et on écrit avec INSERT OR REPLACE / IGNORE.
- Reprise après plantage : chaque token a un « statut » ; on ne refait que ce qui n'est pas fini.
- Tous les horodatages sont en secondes Unix (UTC) ; les montants en SOL ou en tokens « entiers ».
"""

import sqlite3

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tokens (
    mint TEXT PRIMARY KEY,
    groupe TEXT,                -- 'aleatoire' (compte dans les stats) ou 'hors_stats'
    graine INTEGER,             -- graine du tirage (pour pouvoir le refaire à l'identique)
    signature_creation TEXT, slot INTEGER, t0 INTEGER,
    createur TEXT, nom TEXT, symbole TEXT, uri TEXT, courbe TEXT,
    quote_mint TEXT, cote_sol INTEGER,   -- cote_sol = 0 : coté dans une autre monnaie que le SOL
    token_program TEXT, variante_creation TEXT, mayhem INTEGER,
    statut TEXT DEFAULT 'a_traiter',     -- a_traiter / fait / erreur
    erreur TEXT
);

-- Tous les trades lus (courbe de liaison puis pool PumpSwap)
CREATE TABLE IF NOT EXISTS trades (
    mint TEXT, signature TEXT, n INTEGER,   -- n = rang de l'événement dans la transaction
    slot INTEGER, ts INTEGER, ordre INTEGER, -- ordre = position globale (slot, index)
    lieu TEXT,                  -- 'courbe' ou 'pool'
    wallet TEXT, achat INTEGER, sol REAL, tokens REAL,
    prix_sol REAL,              -- prix après le trade (SOL par token)
    reserve_sol REAL, reserve_tokens REAL,  -- réserves virtuelles après le trade
    reel_sol REAL,              -- SOL réellement présents (liquidité côté SOL)
    frais_bps REAL,             -- frais totaux du trade en points de base
    PRIMARY KEY (signature, n)
);
CREATE INDEX IF NOT EXISTS trades_mint ON trades(mint, ordre);

-- Ce qu'on a réussi à lire, pour savoir si un token est « tronqué »
CREATE TABLE IF NOT EXISTS couverture (
    mint TEXT PRIMARY KEY,
    nb_tx_60min INTEGER, tronque_60min INTEGER,
    nb_tx_apres INTEGER, echantillonne_apres INTEGER,  -- de 60 min à 24 h
    pool TEXT, t_migration INTEGER
);

-- Valeurs BRUTES servant aux labels (labels.py calcule mort/survivant à partir d'elles)
CREATE TABLE IF NOT EXISTS valeurs_brutes (
    mint TEXT PRIMARY KEY,
    prix_lancement REAL, mcap_lancement_sol REAL,      -- juste après la transaction de création
    prix_max REAL, t_max INTEGER, prix_max_apres_5min REAL,
    prix_24h REAL, mcap_24h_sol REAL, reel_sol_24h REAL, lieu_24h TEXT,
    t_dernier_trade_avant_24h INTEGER, migre_avant_24h INTEGER,
    sol_usd_24h REAL
);

-- Photos à t+1, 5, 15, 60 min
CREATE TABLE IF NOT EXISTS photos (
    mint TEXT, minute INTEGER,
    prix REAL, mcap_sol REAL, reel_sol REAL,
    nb_acheteurs INTEGER, nb_achats INTEGER, nb_ventes INTEGER, volume_sol REAL,
    nb_holders INTEGER, part_top10 REAL, part_createur REAL,
    createur_a_vendu INTEGER, createur_vendu_pct REAL,
    PRIMARY KEY (mint, minute)
);

-- Graphe de financement des premiers acheteurs
CREATE TABLE IF NOT EXISTS financements (
    mint TEXT, wallet TEXT, saut INTEGER,
    financeur TEXT, montant_sol REAL, ts INTEGER, avant_lancement_s INTEGER,
    type_financeur TEXT,        -- portefeuille / hub / exchange / bridge / swap_instantane / mixeur / introuvable
    opaque INTEGER,             -- 1 = bridge, swap instantané ou mixeur
    signature TEXT,
    nb_tx_avant INTEGER,        -- nb de tx du portefeuille avant le moment étudié (100 = « 100 ou plus »)
    premiere_tx INTEGER,        -- date de sa toute première tx (si on la voit)
    PRIMARY KEY (mint, wallet, saut)
);

CREATE TABLE IF NOT EXISTS premiers_acheteurs (
    mint TEXT, wallet TEXT, slot INTEGER, ts INTEGER, ordre INTEGER, sol REAL, est_createur INTEGER,
    PRIMARY KEY (mint, wallet)
);

CREATE TABLE IF NOT EXISTS clusters (
    mint TEXT, wallet TEXT, cluster INTEGER, liens TEXT, score REAL, contient_createur INTEGER,
    PRIMARY KEY (mint, wallet)
);

-- Passé d'un portefeuille, lu UNIQUEMENT avant le lancement du token étudié (pas de fuite)
CREATE TABLE IF NOT EXISTS historique_wallets (
    mint TEXT, wallet TEXT, avant_ts INTEGER,
    nb_tokens INTEGER, nb_crees INTEGER, nb_vendus INTEGER, pnl_sol REAL, taux_gain REAL,
    nb_tx_lues INTEGER, complet INTEGER, faux_smart INTEGER,
    PRIMARY KEY (mint, wallet)
);

CREATE TABLE IF NOT EXISTS tirages (
    graine INTEGER PRIMARY KEY, debut INTEGER, fin INTEGER,
    nb_tx_autorite INTEGER, nb_creations_courbe_estime REAL, part_hors_courbe REAL, part_non_sol REAL
);

CREATE TABLE IF NOT EXISTS chronologie (
    mint TEXT PRIMARY KEY,
    taille_cluster INTEGER, t_detectable INTEGER, ordre_detectable INTEGER,
    t_premiere_vente_cluster INTEGER, ordre_premiere_vente INTEGER,
    t_pic INTEGER, t_effondrement INTEGER, fenetre_s INTEGER,
    opaque_dans_cluster INTEGER, faux_smart_wallets INTEGER
);

CREATE TABLE IF NOT EXISTS suiveur (
    mint TEXT, latence_s REAL, mise_sol REAL,
    prix_entree REAL, prix_sortie REAL, sol_recupere REAL, gain_net_pct REAL, note TEXT,
    PRIMARY KEY (mint, latence_s)
);
"""


# Colonnes ajoutées après la création de la base (ajoutées si elles manquent)
COLONNES_AJOUTEES = [
    ("chronologie", "fenetre_statut", "TEXT"),  # ouverte / aucune / pas_de_vente_24h / pas_de_cluster
    ("suiveur", "statut", "TEXT"),              # trade / trop_tard
]


def ouvrir():
    config.DOSSIER_DATA.mkdir(exist_ok=True)
    base = sqlite3.connect(config.BASE_OBSERVATOIRE)
    base.row_factory = sqlite3.Row
    base.executescript(SCHEMA)
    for table, colonne, type_sql in COLONNES_AJOUTEES:
        existantes = {r[1] for r in base.execute(f"PRAGMA table_info({table})")}
        if colonne not in existantes:
            base.execute(f"ALTER TABLE {table} ADD COLUMN {colonne} {type_sql}")
    return base


def ajouter_token(base, info, groupe, graine):
    """Ajoute un token au tirage. S'il y est déjà, on ne touche à rien (pas de doublon)."""
    base.execute(
        "INSERT OR IGNORE INTO tokens (mint, groupe, graine, signature_creation, slot, t0, createur, nom, "
        "symbole, uri, courbe, quote_mint, cote_sol, token_program, variante_creation, mayhem) "
        "VALUES (:mint, :groupe, :graine, :signature_creation, :slot, :t0, :createur, :nom, :symbole, :uri, "
        ":courbe, :quote_mint, :cote_sol, :token_program, :variante_creation, :mayhem)",
        {**info, "groupe": groupe, "graine": graine},
    )
    base.commit()


def ecrire(base, table, lignes):
    """Écrit une ou plusieurs lignes (dictionnaires) en remplaçant les anciennes versions."""
    if isinstance(lignes, dict):
        lignes = [lignes]
    if not lignes:
        return
    colonnes = list(dict.fromkeys(c for l in lignes for c in l))  # toutes les colonnes vues
    lignes = [{c: l.get(c) for c in colonnes} for l in lignes]  # colonne absente = vide (NULL)
    sql = (f"INSERT OR REPLACE INTO {table} ({', '.join(colonnes)}) "
           f"VALUES ({', '.join(':' + c for c in colonnes)})")
    base.executemany(sql, lignes)
    base.commit()
