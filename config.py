"""Tous les réglages du projet, au même endroit, pour pouvoir les changer facilement."""

from pathlib import Path

# --- Dossiers et fichiers ---------------------------------------------------
DOSSIER = Path(__file__).parent
DOSSIER_DATA = DOSSIER / "data"
BASE_OBSERVATOIRE = DOSSIER_DATA / "observatoire.sqlite"  # features, tokens, labels
BASE_BRUT = DOSSIER_DATA / "brut.sqlite"  # réponses brutes des API (JSON compressé) + compteur de crédits
FICHIER_ERREURS = DOSSIER_DATA / "erreurs.log"

# --- Adresses publiques Solana (source : github.com/pump-fun/pump-public-docs) ---
PUMPFUN_PROGRAMME = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP_PROGRAMME = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
PUMPFUN_GLOBAL = "4wTV1YmiEkRvAtNtsSGPtUrqRYQMe5SKy2uB4Jjaxnjf"
# Autorité de mint Pump.fun (PDA des graines ["mint-authority"]). Elle ne sert qu'à la
# création des tokens : la liste de ses transactions = la liste des créations.
# Vérifié : 357/357 créations sur 10 min (verif_completude.py, 21/11/2026), aucune manquante.
# Elle apparaît aussi dans ~0,6 % de transactions qui NE sont PAS des créations sur courbe
# (tokens lancés directement dans un pool PumpSwap) : on les compte, puis on les écarte.
PUMPFUN_AUTORITE_MINT = "TSLvdd1pWpHVjahSpsvCXUbgwsL3JAcvokwaKt1eokM"
# « withdraw_authority » Pump.fun : présente dans chaque migration (migrate / migrate_v2).
PUMPFUN_AUTORITE_RETRAIT = "39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg"
SOL_NATIF = "11111111111111111111111111111111"  # quote_mint d'un token coté en SOL
WSOL = "So11111111111111111111111111111111111111112"
# Décimales des monnaies de cotation vues (getAsset Helius, 21/11/2026). Par défaut : 9 (SOL).
DECIMALES_COTATION = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": 6,  # USDC (≈ 1 $)
    "TTWofwAge91oFhZs7kpQdyrVRkmevgM88xijGvQFbKo": 6,  # TTWO : action Take-Two tokenisée (Backpack Securities)
}

# --- Fenêtres de collecte -----------------------------------------------------
MINUTES_TX_COMPLETES = 60  # on lit TOUTES les transactions des 60 premières minutes
PLAFOND_SECURITE_TX = 20_000  # au-delà : le token est marqué « tronqué »
NB_BLOCS_PREMIERS_ACHETEURS = 3  # acheteurs des 3 premiers blocs = candidats insiders
SAUTS_FINANCEMENT = 2  # on remonte 2 sauts en arrière dans le financement
PLAFOND_TX_APRES = 3_000  # de 60 min à 24 h : au-delà, on passe à 1 page (100 tx) par heure
HORIZON_LABEL_HEURES = 24
MAX_MEMBRES_HISTORIQUE = 6  # nb max de portefeuilles du cluster dont on lit le passé
FINANCEMENT_MIN_SOL = 0.01  # en dessous, un virement n'est pas considéré comme un financement
HUB_NB_TX = 1000  # un financeur avec 1 000 tx en moins de HUB_HEURES = « hub » (exchange/service)
HUB_HEURES = 6

# --- Suiveur (estimation prudente, ce n'est PAS un backtest complet) -----------
LATENCES_SUIVEUR_S = [1, 3, 10, 30]  # latences testées
SECONDES_PAR_SLOT = 0.4  # un bloc Solana ≈ 0,4 s
MISE_SUIVEUR_SOL = 0.1  # petite mise : peu de slippage, comme une phase 5 « minuscule »
FRAIS_FIXES_TX_SOL = 0.0005  # frais de priorité + pourboire Jito par transaction (hypothèse prudente)

# --- Débit (rate limits) de l'offre gratuite Helius, avec une marge ------------
RPC_REQUETES_PAR_SECONDE = 8  # limite officielle : 10
API_DECODEE_REQUETES_PAR_SECONDE = 1.5  # limite supposée : 2 (non documentée)
RPC_PUBLIC_REQUETES_PAR_SECONDE = 4  # RPC public Solana (tests sans clé) : ~10/s max

# --- Coût en crédits Helius (doc « billing/credits », novembre 2026) ----------
COUT_PAR_DEFAUT = 1  # la plupart des appels RPC, y compris l'archive
COUTS_RPC = {
    "getProgramAccounts": 10,
    "getAsset": 10,
    "getAssetBatch": 10,
    "getAssetsByOwner": 10,
    "getTokenAccounts": 10,
    "searchAssets": 10,
}
COUT_API_DECODEE = 10  # « Parsed Events » : 10 crédits par requête (scan : 10 + 1 par page)

# Options de lecture d'une transaction (Solana accepte désormais des transactions « version 1 »)
OPTIONS_TX = {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1, "commitment": "finalized"}

# Réponses qui ne changent plus jamais (passé finalisé) : on peut les relire depuis
# le disque au lieu de repayer. Les autres sont quand même enregistrées.
METHODES_REUTILISABLES = {"getTransaction", "getBlock", "getBlockTime"}
