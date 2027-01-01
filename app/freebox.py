"""freebox.py — Client minimal de l'API de la Freebox (Freebox OS) (lot 30).

Sert l'écran réseau de la tablette (reseau.py) : liste des appareils du réseau local,
état de la connexion Internet, temps de fonctionnement de la box. Bibliothèque standard
uniquement (aucune dépendance).

Écritures (lot 54, freebox_reglages.py) : seulement celles d'ECRITURES_PERMISES, c'est-à-dire les
serveurs DNS donnés aux appareils et l'adresse IP fixe d'un appareil. La box les refuse tant que
le droit « Modification des réglages de la Freebox » n'est pas donné au hub dans Freebox OS.

Autorisation (une seule fois, depuis le réseau local)
----------------------------------------------------
La Freebox ne donne un « jeton d'application » qu'après validation sur la box elle-même :

    docker exec hub-app python freebox.py autoriser

Les explications s'affichent sur la sortie d'erreur, le jeton seul sur la sortie standard :
le script root freebox-autoriser.sh le range dans le .env (FREEBOX_APP_TOKEN), sans qu'il
s'affiche à l'écran. Le hub ne le stocke nulle part ailleurs.

Connexion
---------
À chaque session : GET login/ donne un « challenge », le mot de passe de session vaut
hmac-sha1(jeton, challenge) ; POST login/session/ renvoie un jeton de session, envoyé
ensuite dans l'en-tête X-Fbx-App-Auth. Le jeton d'application ne circule donc jamais.
La box est jointe en HTTP sur le réseau local (192.168.1.254) : le jeton de session y
passe en clair, sur le réseau de la maison seulement.
"""
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

URL_DEFAUT = "http://192.168.1.254"
APP_ID = "fr.monhub.reseau"
APP_NOM = "Mon Hub Perso - ecran reseau"
APP_VERSION = "1.0"
APPAREIL = "Serveur"
DELAI_S = 3                    # attente maximale d'une réponse de la box
TAILLE_MAX = 4_000_000         # octets lus au plus par réponse
ERREURS_SESSION = ("auth_required", "invalid_session")
DROIT_REGLAGES = "settings"     # nom, dans l'API, du droit de modifier les réglages
DROITS_AGE_S = 60               # droit absent : on rouvre une session au plus une fois par minute pour le revoir

# Lot 54 : (méthode, chemin, champs acceptés). Tout le reste est refusé ici, avant d'atteindre la box.
_BAIL = r"dhcp/static_lease/[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}"
ECRITURES_PERMISES = (
    ("PUT", r"dhcp/config/", {"dns"}),
    ("POST", r"dhcp/static_lease/", {"mac", "ip"}),
    ("PUT", _BAIL, {"ip"}),
    ("DELETE", _BAIL, set()),
)


class FreeboxErreur(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def url_box():
    return (os.environ.get("FREEBOX_URL") or URL_DEFAUT).strip().rstrip("/")


def mot_de_passe(app_token, challenge):
    """Mot de passe de session : hmac-sha1(jeton d'application, challenge), en hexadécimal."""
    return hmac.new(app_token.encode("utf-8"), challenge.encode("utf-8"), hashlib.sha1).hexdigest()


def _appel(url, methode="GET", corps=None, entetes=None):
    """Requête JSON vers la box. Renvoie le JSON décodé (même pour une erreur HTTP de l'API)."""
    donnees = json.dumps(corps).encode("utf-8") if corps is not None else None
    h = {"Accept": "application/json"}
    if donnees is not None:
        h["Content-Type"] = "application/json"
    h.update(entetes or {})
    req = urllib.request.Request(url, data=donnees, method=methode, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=DELAI_S) as r:
            brut = r.read(TAILLE_MAX)
    except urllib.error.HTTPError as e:
        # L'API répond 403 avec un JSON {"success": false, "error_code": ...} : on le lit.
        try:
            brut = e.read(200_000)
        except Exception:
            raise FreeboxErreur(f"la box répond HTTP {e.code}") from None
        if not brut:
            raise FreeboxErreur(f"la box répond HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise FreeboxErreur(f"box injoignable ({getattr(e, 'reason', e)})") from None
    try:
        return json.loads(brut)
    except ValueError:
        raise FreeboxErreur("réponse illisible de la box") from None


def _resultat(d):
    if not isinstance(d, dict):
        raise FreeboxErreur("réponse inattendue de la box")
    if d.get("success") is False:
        code = d.get("error_code") or "erreur"
        raise FreeboxErreur(f"{code} : {d.get('msg') or 'refus de la box'}", code)
    return d.get("result")


class Freebox:
    """Session sur la box. Une seule instance partagée (verrou interne)."""

    def __init__(self, app_token, url=None):
        self.app_token = app_token
        self.url = (url or url_box()).rstrip("/")
        self._base = None          # « /api/v8/ » (version majeure annoncée par la box)
        self._session = None
        self._droits = {}          # droits annoncés par la box à l'ouverture de la session
        self._ouverte = 0.0
        self._verrou = threading.Lock()

    def base(self):
        if self._base is None:
            d = _appel(self.url + "/api_version")
            if not isinstance(d, dict):
                raise FreeboxErreur("réponse inattendue de la box (api_version)")
            try:
                majeure = int(str(d.get("api_version") or "").split(".")[0])
            except ValueError:
                raise FreeboxErreur("version d'API inconnue") from None
            racine = d.get("api_base_url") or "/api/"
            if not (racine.startswith("/") and racine.endswith("/")):
                racine = "/api/"
            self._base = f"{racine}v{majeure}/"
        return self._base

    def _ouvrir_session(self):
        challenge = (_resultat(_appel(self.url + self.base() + "login/")) or {}).get("challenge")
        if not challenge:
            raise FreeboxErreur("la box n'a pas envoyé de challenge")
        r = _resultat(_appel(self.url + self.base() + "login/session/", "POST",
                             {"app_id": APP_ID, "password": mot_de_passe(self.app_token, challenge)}))
        jeton = (r or {}).get("session_token")
        if not jeton:
            raise FreeboxErreur("session refusée par la box")
        self._session = jeton
        self._droits = (r or {}).get("permissions") or {}
        self._ouverte = time.monotonic()

    def lire(self, chemin):
        """GET <base>/<chemin> avec la session (ouverte ou rouverte au besoin)."""
        return self._demander(chemin)

    def ecrire(self, methode, chemin, corps=None):
        """Modifie un réglage de la box (lot 54). Seules les écritures d'ECRITURES_PERMISES passent."""
        if not any(methode == m and re.fullmatch(c, chemin) and set(corps or {}) <= champs
                   for m, c, champs in ECRITURES_PERMISES):
            raise ValueError(f"écriture non prévue sur la Freebox : {methode} {chemin}")
        return self._demander(chemin, methode, corps, ERREURS_SESSION + ("insufficient_rights",))

    def peut_modifier(self):
        """Vrai si la box donne au hub le droit de modifier ses réglages."""
        with self._verrou:
            if not self._session or (not self._droits.get(DROIT_REGLAGES)
                                     and time.monotonic() - self._ouverte > DROITS_AGE_S):
                self._ouvrir_session()            # le droit vient peut-être d'être donné dans Freebox OS
            return bool(self._droits.get(DROIT_REGLAGES))

    def _demander(self, chemin, methode="GET", corps=None, reouvrir=ERREURS_SESSION):
        with self._verrou:
            for essai in (1, 2):
                if not self._session:
                    self._ouvrir_session()
                options = {} if methode == "GET" else {"methode": methode, "corps": corps}
                d = _appel(self.url + self.base() + chemin, entetes={"X-Fbx-App-Auth": self._session}, **options)
                if isinstance(d, dict) and d.get("success") is False and d.get("error_code") in reouvrir and essai == 1:
                    self._session = None          # refusée, donc rien n'a été fait : on rouvre une session, une fois
                    continue
                return _resultat(d)


# ---------------------------------------------------------------------------
# Autorisation (ligne de commande)
# ---------------------------------------------------------------------------
def autoriser(attente_s=180, sortie=sys.stderr):
    """Demande un jeton d'application et attend la validation sur la box. Renvoie le jeton."""
    fb = Freebox("", url_box())
    r = _resultat(_appel(fb.url + fb.base() + "login/authorize/", "POST",
                         {"app_id": APP_ID, "app_name": APP_NOM, "app_version": APP_VERSION,
                          "device_name": APPAREIL}))
    app_token, suivi = (r or {}).get("app_token"), (r or {}).get("track_id")
    if not app_token or suivi is None:
        raise FreeboxErreur("la box n'a pas renvoyé de jeton")
    print("Demande envoyée à la Freebox. Va maintenant sur la box : un message demande", file=sortie)
    print(f"d'autoriser « {APP_NOM} ». Réponds OUI avec les boutons de la box.", file=sortie)
    print(f"(attente de {attente_s // 60} minutes au plus)", file=sortie)
    fin = time.monotonic() + attente_s
    while time.monotonic() < fin:
        statut = (_resultat(_appel(fb.url + fb.base() + f"login/authorize/{int(suivi)}")) or {}).get("status")
        if statut == "granted":
            print("Autorisation accordée.", file=sortie)
            return app_token
        if statut in ("denied", "timeout", "unknown"):
            raise FreeboxErreur(f"autorisation non accordée ({statut})", statut)
        time.sleep(2)
    raise FreeboxErreur("temps écoulé sans validation sur la box", "timeout")


if __name__ == "__main__":
    if sys.argv[1:] != ["autoriser"]:
        print("Usage : python freebox.py autoriser", file=sys.stderr)
        sys.exit(2)
    try:
        jeton = autoriser()
    except FreeboxErreur as e:
        print(f"Échec : {e}", file=sys.stderr)
        sys.exit(1)
    print(jeton)
