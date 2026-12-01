"""Client Helius en LECTURE SEULE.

Trois rôles :
1. Compter les crédits dépensés et refuser tout appel qui dépasserait le plafond du jour.
2. Enregistrer chaque réponse brute (JSON compressé) pour pouvoir tout recalculer
   plus tard sans repayer, et relire depuis le disque ce qui ne change plus.
3. Respecter les limites de débit (rate limits) et réessayer poliment en cas d'erreur.

Aucune méthode d'envoi de transaction n'existe ici, et on bloque explicitement
celles qui en enverraient une.
"""

import gzip
import hashlib
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

import config

URL_RPC_HELIUS = "https://mainnet.helius-rpc.com/?api-key={cle}"
URL_REST_HELIUS = "https://mainnet.helius-rpc.com{chemin}?api-key={cle}"
URL_RPC_PUBLIC = "https://api.mainnet-beta.solana.com"

# Garde-fou : ces méthodes écrivent sur la blockchain. Interdites dans ce projet.
METHODES_INTERDITES = {"sendTransaction", "sendRawTransaction", "requestAirdrop", "simulateTransaction"}

config.DOSSIER_DATA.mkdir(exist_ok=True)
logging.basicConfig(
    filename=config.FICHIER_ERREURS,
    level=logging.WARNING,
    format="%(asctime)s %(levelname)s %(message)s",
    encoding="utf-8",
)
log = logging.getLogger("helius")


class PlafondAtteint(Exception):
    """Le plafond de crédits du jour serait dépassé : on arrête proprement."""


def _aujourdhui():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Helius:
    def __init__(self, cle=None, plafond_jour=None, public=False):
        """public=True : utilise le RPC public de Solana (sans clé, 0 crédit), pour les tests."""
        load_dotenv(config.DOSSIER / ".env")
        self.public = public
        self.cle = None if public else (cle or os.getenv("HELIUS_API_KEY", "").strip())
        if not public and not self.cle:
            raise ValueError("Clé Helius absente : colle-la dans le fichier .env (HELIUS_API_KEY=...)")
        self.plafond_jour = int(plafond_jour or os.getenv("PLAFOND_CREDITS_JOUR", "30000"))
        self.session = requests.Session()
        self._dernier_appel = {"rpc": 0.0, "rest": 0.0}
        self.token_courant = None  # sert à attribuer le coût à un token précis
        self._base = sqlite3.connect(config.BASE_BRUT)
        self._base.executescript(
            """
            CREATE TABLE IF NOT EXISTS brut (
                cle TEXT PRIMARY KEY,      -- empreinte de la requête
                service TEXT, methode TEXT, params TEXT,
                reponse BLOB,              -- JSON compressé (gzip)
                date_utc TEXT
            );
            CREATE TABLE IF NOT EXISTS appels (
                id INTEGER PRIMARY KEY,
                date_utc TEXT, jour TEXT, service TEXT, methode TEXT,
                credits REAL, token TEXT, depuis_cache INTEGER
            );
            CREATE INDEX IF NOT EXISTS appels_jour ON appels(jour);
            CREATE INDEX IF NOT EXISTS appels_token ON appels(token);
            """
        )

    # ------------------------------------------------------------------ crédits
    def credits_du_jour(self):
        ligne = self._base.execute(
            "SELECT COALESCE(SUM(credits), 0) FROM appels WHERE jour = ? AND depuis_cache = 0",
            (_aujourdhui(),),
        ).fetchone()
        return ligne[0]

    def _verifier_plafond(self, cout):
        if self.public:
            return
        deja = self.credits_du_jour()
        if deja + cout > self.plafond_jour:
            raise PlafondAtteint(
                f"Plafond du jour atteint : {deja:.0f} crédits déjà utilisés, "
                f"plafond {self.plafond_jour}. Reprise possible demain (UTC)."
            )

    def _noter_appel(self, service, methode, credits, depuis_cache):
        maintenant = datetime.now(timezone.utc)
        self._base.execute(
            "INSERT INTO appels (date_utc, jour, service, methode, credits, token, depuis_cache) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (maintenant.isoformat(), maintenant.strftime("%Y-%m-%d"), service, methode,
             0 if self.public else credits, self.token_courant, int(depuis_cache)),
        )
        self._base.commit()

    # ------------------------------------------------------- réponses brutes
    @staticmethod
    def _empreinte(service, methode, params):
        texte = json.dumps([service, methode, params], sort_keys=True)
        return hashlib.sha256(texte.encode()).hexdigest()

    def _lire_brut(self, cle):
        ligne = self._base.execute("SELECT reponse FROM brut WHERE cle = ?", (cle,)).fetchone()
        return json.loads(gzip.decompress(ligne[0])) if ligne else None

    def _ecrire_brut(self, cle, service, methode, params, reponse):
        self._base.execute(
            "INSERT OR REPLACE INTO brut (cle, service, methode, params, reponse, date_utc) VALUES (?, ?, ?, ?, ?, ?)",
            (cle, service, methode, json.dumps(params), gzip.compress(json.dumps(reponse).encode()),
             datetime.now(timezone.utc).isoformat()),
        )
        self._base.commit()

    # ----------------------------------------------------------------- débit
    def _attendre(self, type_appel):
        if self.public:
            debit = config.RPC_PUBLIC_REQUETES_PAR_SECONDE
        elif type_appel == "rpc":
            debit = config.RPC_REQUETES_PAR_SECONDE
        else:
            debit = config.API_DECODEE_REQUETES_PAR_SECONDE
        attente = self._dernier_appel[type_appel] + 1.0 / debit - time.monotonic()
        if attente > 0:
            time.sleep(attente)
        self._dernier_appel[type_appel] = time.monotonic()

    def _poster(self, type_appel, url, corps, description):
        """Envoie la requête, avec 5 essais maximum en cas d'erreur temporaire."""
        for essai in range(5):
            self._attendre(type_appel)
            try:
                if corps is None:  # lecture simple (GET), par exemple l'IDL d'un programme
                    rep = self.session.get(url, timeout=60)
                else:
                    rep = self.session.post(url, json=corps, timeout=60)
            except requests.RequestException as e:
                # Le message d'erreur contient l'URL, donc la clé : on la masque avant de l'écrire.
                message = str(e).replace(self.cle, "***") if self.cle else str(e)
                log.warning("%s : erreur réseau (essai %d) : %s", description, essai + 1, message)
                time.sleep(2 ** essai)
                continue
            if rep.status_code == 429 or rep.status_code >= 500:
                pause = float(rep.headers.get("Retry-After", 2 ** essai))
                log.warning("%s : HTTP %d (essai %d), pause %.0fs", description, rep.status_code, essai + 1, pause)
                time.sleep(pause)
                continue
            if rep.status_code != 200:
                raise RuntimeError(f"{description} : HTTP {rep.status_code} : {rep.text[:300]}")
            return rep.json()
        raise RuntimeError(f"{description} : échec après 5 essais (voir data/erreurs.log)")

    # -------------------------------------------------------------- appels
    def rpc(self, methode, params=None, reutilisable=None):
        """Appel RPC Solana standard. reutilisable=True : relu depuis le disque si déjà payé."""
        if methode in METHODES_INTERDITES:
            raise PermissionError(f"{methode} est interdit : ce projet est en lecture seule.")
        params = params or []
        if reutilisable is None:
            reutilisable = methode in config.METHODES_REUTILISABLES
        cle = self._empreinte("rpc", methode, params)
        if reutilisable:
            deja = self._lire_brut(cle)
            if deja is not None:
                self._noter_appel("rpc", methode, 0, depuis_cache=True)
                return deja
        cout = config.COUTS_RPC.get(methode, config.COUT_PAR_DEFAUT)
        self._verifier_plafond(cout)
        url = URL_RPC_PUBLIC if self.public else URL_RPC_HELIUS.format(cle=self.cle)
        corps = {"jsonrpc": "2.0", "id": 1, "method": methode, "params": params}
        reponse = self._poster("rpc", url, corps, methode)
        self._noter_appel("rpc", methode, cout, depuis_cache=False)
        if "error" in reponse:
            log.warning("%s %s : erreur RPC : %s", methode, json.dumps(params)[:200], reponse["error"])
            raise RuntimeError(f"{methode} : {reponse['error']}")
        self._ecrire_brut(cle, "rpc", methode, params, reponse["result"])
        return reponse["result"]

    def api_decodee(self, chemin, corps=None, reutilisable=False):
        """API « Parsed Events » de Helius (transactions déjà décodées). 10 crédits par requête,
        le scan coûte 10 + 1 par page : on lit le coût réel dans la réponse quand il y est.
        corps=None : simple lecture (GET)."""
        if self.public:
            raise RuntimeError("L'API décodée nécessite une clé Helius.")
        cle = self._empreinte("rest", chemin, corps)
        if reutilisable:
            deja = self._lire_brut(cle)
            if deja is not None:
                self._noter_appel("rest", chemin, 0, depuis_cache=True)
                return deja
        cout_max = config.COUT_API_DECODEE + (10 if chemin.endswith("/scan") else 0)
        self._verifier_plafond(cout_max)
        url = URL_REST_HELIUS.format(chemin=chemin, cle=self.cle)
        reponse = self._poster("rest", url, corps, chemin)
        scan = reponse.get("scan") if isinstance(reponse, dict) else None
        cout = (scan or {}).get("creditsCharged", config.COUT_API_DECODEE)
        self._noter_appel("rest", chemin, cout, depuis_cache=False)
        self._ecrire_brut(cle, "rest", chemin, corps, reponse)
        return reponse

    # --------------------------------------------------------------- rapport
    def rapport_par_token(self):
        """Coût réel (crédits payés) et nombre d'appels relus du disque, par token."""
        return self._base.execute(
            "SELECT token, SUM(credits), SUM(depuis_cache = 0), SUM(depuis_cache) "
            "FROM appels GROUP BY token ORDER BY SUM(credits) DESC"
        ).fetchall()
