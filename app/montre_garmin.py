"""montre_garmin.py — connecteur Garmin, par l'API officielle « Personal API » (lecture seule, usage personnel).

Ouverte aux particuliers, sans dossier a deposer : l'utilisateur cree une cle dans son compte Garmin
Connect (connect.garmin.com/app/settings/personalApiToken) et la pose dans le .env (GARMIN_CLE_API).
La cle dure de 30 jours a un an, au choix. Le hub l'echange contre un jeton de 24 h, qu'il redemande seul.

Adresses et echange de la cle : d'apres le client officiel github.com/garmin/connect-personal-api-python.
Les reponses n'y sont pas decrites : les champs lus ici sont cherches avec prudence, et un champ absent
laisse une case vide. Pas essaye avec un vrai compte (voir docs/INSTALLATION.md).
Connu : l'API ne donne pas le detail des phases de la nuit, seulement leurs durees (pas d'hypnogramme).
"""
import base64
import datetime
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from commun import _f

CLE, NOM, PARTIES = "garmin", "Garmin", 3
AIDE = "Renseigne GARMIN_CLE_API dans .env (clé créée dans les réglages de ton compte Garmin Connect, page Personal API)."
API = "https://personal.connectapi.garmin.com"
TAILLE_MAX = 50 * 1024 * 1024
NUITS_PREMIERE_FOIS = 14             # une requete par nuit : ensuite, seulement les deux dernieres
JOURS = 30


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    """La cle et le jeton ne suivent jamais une redirection vers une autre adresse."""
    def redirect_request(self, *a, **k):
        return None


_ouvrir = urllib.request.build_opener(_SansRedirection).open


def configure():
    return bool(os.environ.get("GARMIN_CLE_API", "").strip())


def demarrer(retour, state):
    return None, None                         # pas de page d'autorisation : la cle suffit


def _nouveau_jeton():
    req = urllib.request.Request(API + "/personalapitoken-service/personal-api/personal-api-key/token", data=b"", method="POST",
                                 headers={"Accept": "*/*", "Authorization": "ApiKey " + os.environ.get("GARMIN_CLE_API", "").strip()})
    with _ouvrir(req, timeout=30) as r:
        jeton = r.read(20000).decode().strip().strip('"')
    corps = jeton.split(".")[1]               # jeton JWT : sa date de fin est dans « exp »
    fin = json.loads(base64.urlsafe_b64decode(corps + "=" * (-len(corps) % 4)))["exp"]
    return {"access_token": jeton, "expires_in": max(60, int(fin - datetime.datetime.now(datetime.timezone.utc).timestamp()))}


def conclure(code, retour, memoire):
    return _nouveau_jeton()


def rafraichir(compte):
    try:
        return _nouveau_jeton() if configure() else None
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            return None                       # cle expiree ou revoquee
        raise


def _brut(jeton, path, accepte="application/json", **params):
    req = urllib.request.Request(API + path + ("?" + urllib.parse.urlencode(params) if params else ""),
                                 headers={"Authorization": "Bearer " + jeton, "Accept": accepte})
    with _ouvrir(req, timeout=30) as r:
        return r.read(TAILLE_MAX + 1)


def _lire(jeton, path, **params):
    """Objet JSON, ou None quand le compte n'a rien pour ce jour."""
    try:
        brut = _brut(jeton, path, **params)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return json.loads(brut) if brut else None


def _liste(obj, *cles):
    if isinstance(obj, dict):
        obj = next((obj[c] for c in cles if isinstance(obj.get(c), list)), [])
    return [x for x in obj or [] if isinstance(x, dict)]


def _instant(v):
    """Millisecondes depuis 1970, ou texte « 2026-10-01T07:00:00.0 » sans fuseau : tout est en UTC."""
    utc = datetime.timezone.utc
    try:
        if isinstance(v, (int, float)):
            return datetime.datetime.fromtimestamp(v / 1000, utc)
        d = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _echantillons(liste, cles_heure, cle_valeur):
    import montre
    sortie = []
    for e in _liste(liste):
        t, v = next((_instant(e[c]) for c in cles_heure if e.get(c) is not None), None), _f(e.get(cle_valeur))
        if t and v and v > 0:
            sortie.append([t.astimezone(montre.FUSEAU).strftime("%H:%M"), v])
    return sortie


def _nuit(jeton, jour):
    import montre
    d = _lire(jeton, "/sleep-service/sleep/dailySleep", date=jour) or {}
    n = d.get("dailySleepDTO") or d
    duree = _f(n.get("sleepTimeSeconds"))
    if duree:
        entier = lambda c: int(_f(n.get(c))) if _f(n.get(c)) is not None else None
        debut, fin = _instant(n.get("sleepStartTimestampGMT")), _instant(n.get("sleepEndTimestampGMT"))
        scores = n.get("sleepScores") or {}
        montre.enregistrer_nuit(n.get("calendarDate") or jour, debut, fin, int(duree), _f((scores.get("overall") or {}).get("value")),
                                entier("deepSleepSeconds"), entier("lightSleepSeconds"), entier("remSleepSeconds"),
                                entier("awakeSleepSeconds"), fc=_echantillons(d.get("sleepHeartRate"), ("startGMT",), "value"))
    v = _lire(jeton, "/hrv-service/hrv/" + jour) or {}
    vfc = _f((v.get("hrvSummary") or {}).get("lastNightAvg"))
    if duree or vfc:
        montre.enregistrer_recuperation(n.get("calendarDate") or jour, rmssd_ms=vfc, respiration=_f(n.get("averageRespirationValue")),
                                        fc=_f(n.get("avgHeartRate")), hrv=_echantillons(v.get("hrvReadings"), ("readingTimeGMT",), "hrvValue"))


def _nuits(jeton, auj):
    import montre
    with montre.connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT date FROM montre_sommeil WHERE date > %s", (auj - datetime.timedelta(days=NUITS_PREMIERE_FOIS),))
        connues = {r[0] for r in cur.fetchall()}
    for i in range(2 if connues else NUITS_PREMIERE_FOIS):
        _nuit(jeton, (auj - datetime.timedelta(days=i)).isoformat())


def _jours(jeton, auj):
    import montre
    debut = (auj - datetime.timedelta(days=6)).isoformat()
    for j in _liste(_lire(jeton, "/usersummary-service/v2/dailysummaries", startDate=debut, endDate=auj.isoformat()), "data"):
        if j.get("calendarDate"):
            montre.enregistrer_activite(j["calendarDate"], int(_f(j.get("totalSteps")) or 0), _f(j.get("totalKilocalories")) or None,
                                        _f(j.get("activeKilocalories")))


def _seances(jeton, auj):
    import montre
    debut = (auj - datetime.timedelta(days=JOURS)).isoformat()
    for a in _liste(_lire(jeton, "/activitylist-service/activities/search/activities", start=0, limit=50, startDate=debut,
                          endDate=auj.isoformat()), "activities", "activityList"):
        t, entier = _instant(a.get("startTimeGMT")), lambda c: int(_f(a.get(c))) if _f(a.get(c)) else None
        if a.get("activityId") and t:
            montre.enregistrer_entrainement(f"garmin:{a['activityId']}", t, str((a.get("activityType") or {}).get("typeKey") or "").upper(),
                                            entier("duration"), _f(a.get("calories")), _f(a.get("distance")), entier("averageHR"), entier("maxHR"))


def _fichier(jeton, ident):
    """Le fichier d'origine arrive dans un zip ; seul un .fit de taille raisonnable en est sorti."""
    if not ident.isdigit():
        return None
    with zipfile.ZipFile(io.BytesIO(_brut(jeton, "/download-service/files/activity/" + ident, "application/zip, application/octet-stream"))) as z:
        for i in z.infolist():
            if i.filename.lower().endswith(".fit") and i.file_size <= TAILLE_MAX:
                return z.read(i)
    return None


def _fichiers(jeton):
    import montre
    if montre.importer_fichiers_fit("garmin", lambda i: _fichier(jeton, i)):
        raise RuntimeError("au moins un fichier refusé")


def collecter(jeton):
    import montre
    auj, echecs = datetime.datetime.now(montre.FUSEAU).date(), []
    for nom, f in (("nuits", lambda: _nuits(jeton, auj)), ("activité", lambda: _jours(jeton, auj)),
                   ("séances", lambda: _seances(jeton, auj)), ("fichiers des séances", lambda: _fichiers(jeton))):
        try:
            f()
        except Exception as e:
            print(f"Montre (Garmin), {nom} :", type(e).__name__, str(e)[:120])
            echecs.append(nom)
    return echecs
