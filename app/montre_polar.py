"""montre_polar.py — connecteur Polar, par l'API officielle AccessLink v3 (lecture seule).

Autorisation sur flow.polar.com, echange du code sur polarremote.com, donnees sur
www.polaraccesslink.com/v3. L'utilisateur cree sa propre application sur admin.polaraccesslink.com.

Courbes de la nuit : tout arrive dans les deux appels deja faits a chaque synchro :
  - /users/sleep            -> heart_rate_samples (FC, moyennes sur 5 min, toute la nuit)
  - /users/nightly-recharge -> heart_rate_avg, hrv_samples, breathing_samples
                               (moyennes sur 5 min, ~4 premieres heures de sommeil)
"""
import base64
import datetime
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from commun import _f

CLE, NOM, PARTIES = "polar", "Polar", 5
AIDE = "Renseigne POLAR_CLIENT_ID et POLAR_CLIENT_SECRET dans .env (application créée sur admin.polaraccesslink.com)."
API = "https://www.polaraccesslink.com/v3"


def _config():
    return os.environ.get("POLAR_CLIENT_ID", "").strip(), os.environ.get("POLAR_CLIENT_SECRET", "").strip()


def configure():
    return all(_config())


def demarrer(retour, state):
    # flow.polar.com refuse les droits detailles : en v3 ils viennent de l'enregistrement de
    # l'application, le parametre scope est donc omis.
    return ("https://flow.polar.com/oauth2/authorization?" + urllib.parse.urlencode(
        {"response_type": "code", "client_id": _config()[0], "redirect_uri": retour, "state": state})), None


def _echange(donnees):
    basic = base64.b64encode(":".join(_config()).encode()).decode()
    req = urllib.request.Request(
        "https://polarremote.com/v2/oauth2/token", data=urllib.parse.urlencode(donnees).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json;charset=UTF-8",
                 "Authorization": "Basic " + basic})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def conclure(code, retour, memoire):
    return _echange({"grant_type": "authorization_code", "code": code, "redirect_uri": retour})


def rafraichir(compte):
    if not compte["refresh_token"]:
        return None
    try:
        return _echange({"grant_type": "refresh_token", "refresh_token": compte["refresh_token"]})
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            return None                       # autorisation retiree : il faut se reconnecter
        raise


def _appel(jeton, path, methode="GET"):
    """Appel a l'API ; renvoie (code_http, objet|None)."""
    if path.startswith("http") and not path.startswith(API + "/"):
        raise ValueError("adresse inattendue dans la reponse")      # le jeton ne part jamais ailleurs
    req = urllib.request.Request(path if path.startswith("http") else API + path, method=methode,
                                 headers={"Authorization": "Bearer " + jeton, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            brut = r.read().decode("utf-8", errors="replace")
            try:
                return r.status, json.loads(brut)
            except ValueError:
                return r.status, None
    except urllib.error.HTTPError as e:
        return e.code, None


def _lire(jeton, path):
    code, obj = _appel(jeton, path)
    if code == 204:
        return {}
    if code != 200 or obj is None:
        raise RuntimeError(f"HTTP {code}")
    return obj


def _hypno_v3(hyp, debut_iso):
    """Convertit l'hypnogramme v3 ({"HH:MM": code}) au format de la page.

    Codes v3 (verifies en recoupant avec les durees officielles) :
      0 = eveille, 1 = paradoxal (REM), 2/3 = leger, 4 = profond
    La page attend une liste [{"offset": secondes_depuis_le_debut,
    "etat": "SLEEP_STATE_..."}].
    """
    if not hyp or not debut_iso:
        return []
    etats = {0: "SLEEP_STATE_WAKE", 1: "SLEEP_STATE_REM", 2: "SLEEP_STATE_NON_REM2",
             3: "SLEEP_STATE_NON_REM2", 4: "SLEEP_STATE_NON_REM3"}
    try:
        debut = datetime.datetime.fromisoformat(debut_iso)
    except (TypeError, ValueError):
        return []
    sortie = []
    precedent = None
    jours = 0
    for heure, code in hyp.items():
        try:
            h, m = (int(x) for x in str(heure).split(":")[:2])
        except (TypeError, ValueError):
            continue
        t = debut.replace(hour=h, minute=m, second=0, microsecond=0) + datetime.timedelta(days=jours)
        if precedent is not None and t < precedent:
            jours += 1
            t += datetime.timedelta(days=1)
        precedent = t
        sortie.append({"offset": int((t - debut).total_seconds()),
                       "etat": etats.get(code, "SLEEP_STATE_NON_REM2")})
    return sortie


# ----- Courbes de la nuit (FC, VFC, respiration) -----
_CLES_VALEUR = ("heart_rate", "value", "hrv", "breathing_rate", "rate")


def _echantillons(brut):
    """Echantillons Polar -> [["HH:MM", valeur], ...] dans l'ordre recu.

    Formats acceptes : objet {"HH:MM": valeur} (forme documentee pour la v3) ou
    liste [{"sample_time": "HH:MM:SS", "heart_rate": 52}, ...]. Valeurs nulles,
    negatives ou illisibles ecartees. Liste (et non objet) : jsonb trierait les cles.
    """
    paires = []
    if isinstance(brut, dict):
        paires = list(brut.items())
    elif isinstance(brut, list):
        for e in brut:
            if isinstance(e, dict):
                h = e.get("sample_time") or e.get("time")
                v = next((e[k] for k in _CLES_VALEUR if k in e), None)
                paires.append((h, v))
            elif isinstance(e, (list, tuple)) and len(e) == 2:
                paires.append((e[0], e[1]))
    sortie = []
    for h, v in paires:
        v = _f(v)
        if h and v is not None and v > 0:
            sortie.append([str(h), v])
    return sortie


def _sommeil(d):
    import montre
    nuits = d if isinstance(d, list) else d.get("nights") or ([d] if d.get("date") else [])
    for n in nuits:
        if not n.get("date"):
            continue
        light, deep, rem = (n.get(k) or 0 for k in ("light_sleep", "deep_sleep", "rem_sleep"))
        inconnu = n.get("unrecognized_sleep_stage") or 0
        debut, fin = n.get("sleep_start_time"), n.get("sleep_end_time")
        montre.enregistrer_nuit(n["date"], debut, fin, light + deep + rem + inconnu, n.get("sleep_score"), deep,
                                light + inconnu, rem, n.get("total_interruption_duration"),
                                hypnogram=_hypno_v3(n.get("hypnogram"), debut), fc=_echantillons(n.get("heart_rate_samples")))


def _recuperation(d):
    import montre
    for r in d if isinstance(d, list) else d.get("recharges") or ([d] if d.get("date") else []):
        if r.get("date"):
            montre.enregistrer_recuperation(
                r["date"], _f(r.get("nightly_recharge_status")), _f(r.get("ans_charge")), _f(r.get("beat_to_beat_avg")),
                _f(r.get("heart_rate_variability_avg")), _f(r.get("breathing_rate_avg")), _f(r.get("heart_rate_avg")),
                _echantillons(r.get("hrv_samples")), _echantillons(r.get("breathing_samples")))


def _duree_iso(txt):
    """Convertit une duree ISO 8601 (« PT7H2M30S ») en secondes."""
    if not txt or not isinstance(txt, str):
        return None
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?$", txt.strip())
    if not m:
        return None
    j, h, mi, s = m.groups()
    try:
        return int((int(j or 0) * 86400) + (int(h or 0) * 3600) + (int(mi or 0) * 60) + float(s or 0))
    except ValueError:
        return None


def _transaction(jeton, uid, genre, cle, enregistrer):
    """Mecanisme de transactions : ouvrir, lire, ranger, PUIS valider. Si le rangement echoue, on ne
    valide pas : les memes donnees seront reproposees au prochain passage."""
    base = f"/users/{uid}/{genre}-transactions"
    code, obj = _appel(jeton, base, "POST")
    if code == 204:
        return                                # rien de nouveau : cas normal
    if code not in (200, 201) or not isinstance(obj, dict):
        raise RuntimeError(f"ouverture HTTP {code}")
    tid = obj.get("transaction-id")
    for uri in _lire(jeton, f"{base}/{tid}").get(cle) or []:
        enregistrer(_lire(jeton, uri))
    _appel(jeton, f"{base}/{tid}", "PUT")


def _jour(j):
    import montre
    if j.get("date"):
        # « calories » = total, metabolisme de base compris ; « active-calories » = sans lui.
        montre.enregistrer_activite(j["date"], j.get("active-steps") or 0, _f(j.get("calories")) or None,
                                    _f(j.get("active-calories")))


def _seance(ex):
    import montre
    fc = ex.get("heart-rate") or {}
    montre.enregistrer_entrainement(ex.get("id"), ex.get("start-time"), ex.get("detailed-sport-info") or ex.get("sport"),
                                    _duree_iso(ex.get("duration")), _f(ex.get("calories")), _f(ex.get("distance")),
                                    fc.get("average"), fc.get("maximum"))


def _charge(liste):
    import montre
    for e in liste or []:
        if e.get("date"):
            montre.enregistrer_charge(e["date"], statut=e.get("cardio_load_status"), ratio=e.get("cardio_load_ratio"),
                                      charge=e.get("cardio_load"), strain=e.get("strain"), tolerance=e.get("tolerance"))


def _identifiant(nuits):
    """Le champ polar_user de n'importe quelle nuit contient l'adresse, donc l'identifiant, de l'utilisateur."""
    for n in (nuits.get("nights") if isinstance(nuits, dict) else None) or []:
        uid = (n.get("polar_user") or "").rstrip("/").split("/")[-1]
        if uid:
            return urllib.parse.quote(uid, safe="")
    raise RuntimeError("identifiant introuvable (aucune nuit dans le compte)")


def collecter(jeton):
    """Sommeil, recuperation et charge renvoient tout l'historique utile en un appel chacun."""
    echecs, nuits = [], {}

    def sommeil():
        nuits.update(_lire(jeton, "/users/sleep"))
        _sommeil(nuits)

    for nom, f in (("sommeil", sommeil), ("récupération", lambda: _recuperation(_lire(jeton, "/users/nightly-recharge"))),
                   ("activité", lambda: _transaction(jeton, _identifiant(nuits), "activity", "activity-log", _jour)),
                   ("séances", lambda: _transaction(jeton, _identifiant(nuits), "exercise", "exercises", _seance)),
                   ("charge", lambda: _charge(_lire(jeton, "/users/cardio-load")))):
        try:
            f()
        except Exception as e:
            print(f"Montre (Polar), {nom} :", type(e).__name__, str(e)[:120])
            echecs.append(nom)
    return echecs
