"""appli_wahoo.py — connecteur Wahoo pour appli_sport.py, par l'API officielle Wahoo Cloud (lecture seule).

Application « sandbox » (sans validation) : 25 requetes / 5 min, 100 / h, 250 / jour. Une synchro =
1 requete de liste + 1 par nouvelle seance ; le telechargement des .fit n'est pas compte.
Doc : https://cloud-api.wahooligan.com/
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

CLE, NOM = "wahoo", "Wahoo"
AIDE = "Renseigne WAHOO_CLIENT_ID et WAHOO_CLIENT_SECRET dans .env (application créée sur developers.wahooligan.com)."
API = "https://api.wahooligan.com"
DROITS = "user_read workouts_read offline_data"
SEANCES_PAR_PAGE = 10


class LimiteAtteinte(Exception):
    pass


def _config():
    return os.environ.get("WAHOO_CLIENT_ID", "").strip(), os.environ.get("WAHOO_CLIENT_SECRET", "").strip()


def configure():
    return all(_config())


def _http(methode, url, donnees=None, jeton=None, timeout=30):
    entetes = {"Accept": "application/json", "User-Agent": "MonHubPerso/1.0"}
    corps = None
    if donnees is not None:
        corps = urllib.parse.urlencode(donnees).encode()
        entetes["Content-Type"] = "application/x-www-form-urlencoded"
    if jeton:
        entetes["Authorization"] = "Bearer " + jeton
    req = urllib.request.Request(url, data=corps, headers=entetes, method=methode)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise LimiteAtteinte("limite de requêtes atteinte, nouvel essai à la prochaine synchro")
        raise RuntimeError(f"{NOM} HTTP {e.code} : " + e.read()[:300].decode("utf-8", "replace"))


def autorisation(retour, state):
    return API + "/oauth/authorize?" + urllib.parse.urlencode(
        {"response_type": "code", "client_id": _config()[0], "redirect_uri": retour, "scope": DROITS, "state": state})


def _jetons(**donnees):
    cid, csec = _config()
    return _http("POST", API + "/oauth/token", {"client_id": cid, "client_secret": csec, **donnees})


def echanger(code, retour):
    return _jetons(grant_type="authorization_code", code=code, redirect_uri=retour)


def rafraichir(jeton):
    return _jetons(grant_type="refresh_token", refresh_token=jeton)


def seances(jeton):
    """Dernieres seances : [{id, nom, debut}]."""
    liste = _http("GET", f"{API}/v1/workouts?page=1&per_page={SEANCES_PAR_PAGE}", jeton=jeton)
    return [{"id": w["id"], "nom": w.get("name"), "debut": w.get("starts")} for w in liste.get("workouts") or []]


def fichier(jeton, ident):
    """(adresse du .fit ou None, seance saisie a la main ?)."""
    resume = _http("GET", f"{API}/v1/workouts/{ident}", jeton=jeton).get("workout_summary") or {}
    return (resume.get("file") or {}).get("url"), bool(resume.get("manual"))
