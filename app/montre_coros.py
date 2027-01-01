"""montre_coros.py — connecteur Coros, par son serveur MCP officiel (lecture seule).

C'est la voie que Coros ouvre aux particuliers ; son « Open API » est reservee aux entreprises
partenaires. Le hub s'enregistre seul comme client public (OAuth, PKCE), l'utilisateur autorise dans
son navigateur, rien n'est a creer a l'avance. COROS_REGION dans le .env : eu (par defaut), us ou cn.

Deux limites a connaitre, ecrites par Coros :
  - l'autorisation donne aussi acces a des outils d'ECRITURE, il n'existe pas de droit « lecture ».
    Le hub n'appelle donc que les outils de OUTILS_PERMIS ; tout autre nom est refuse avant l'envoi ;
  - les reponses sont du TEXTE destine a une IA, dont la forme peut changer. Les nuits et les seances
    sont lues avec les exemples publies ; une reponse illisible est signalee, jamais devinee.
Coros demande au moins une heure entre deux passages (le hub : trois) et donne 50 fichiers .fit par jour.
Documentation : github.com/coroslab/coros-mcp. Pas essaye avec un vrai compte.
"""
import base64
import datetime
import hashlib
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request

CLE, NOM, PARTIES = "coros", "Coros", 4
AIDE = "COROS_REGION doit valoir eu, us ou cn dans .env."
SERVEURS = {"eu": "https://mcpeu.coros.com", "us": "https://mcpus.coros.com", "cn": "https://mcpcn.coros.com"}
OUTILS_PERMIS = ("querySportRecords", "querySleepOverview", "querySleepHrv", "queryDailyHealthData", "queryActivityFitFileDownloadUrls")
DROITS = "openid offline_access mcp.tools"
TAILLE_MAX = 50 * 1024 * 1024
JOURS = 7


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    """Ni le jeton ni un telechargement ne suivent une redirection."""
    def redirect_request(self, *a, **k):
        return None


_ouvrir = urllib.request.build_opener(_SansRedirection).open


def _serveur():
    return SERVEURS.get(os.environ.get("COROS_REGION", "").strip().lower() or "eu")


def configure():
    return _serveur() is not None


def _poster(path, formulaire=None, objet=None, jeton=None):
    entetes = {"Accept": "application/json, text/event-stream" if jeton else "application/json", "User-Agent": "MonHubPerso/1.0",
               "Content-Type": "application/json" if objet is not None else "application/x-www-form-urlencoded"}
    if jeton:
        entetes["Authorization"] = "Bearer " + jeton
    corps = json.dumps(objet) if objet is not None else urllib.parse.urlencode(formulaire)
    with _ouvrir(urllib.request.Request(_serveur() + path, data=corps.encode(), headers=entetes, method="POST"), timeout=40) as r:
        brut, genre = r.read(TAILLE_MAX).decode("utf-8", "replace"), r.headers.get("Content-Type") or ""
    if "text/event-stream" in genre:          # la reponse est le dernier evenement du flux
        brut = [b for b in re.split(r"\r?\n\r?\n", brut) if "data:" in b][-1]
        brut = "\n".join(l[5:].lstrip() for l in brut.splitlines() if l.startswith("data:"))
    return json.loads(brut)


# ----- Autorisation -----
def demarrer(retour, state):
    client = _poster("/connect/register", objet={
        "client_name": "Mon Hub Perso", "redirect_uris": [retour], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "scope": DROITS, "token_endpoint_auth_method": "none"})["client_id"]
    secret = secrets.token_urlsafe(48)
    defi = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()).rstrip(b"=").decode()
    return (_serveur() + "/oauth2/authorize?" + urllib.parse.urlencode(
        {"response_type": "code", "client_id": client, "redirect_uri": retour, "scope": DROITS, "state": state,
         "code_challenge": defi, "code_challenge_method": "S256", "resource": _serveur() + "/mcp"})), (client, secret)


def conclure(code, retour, memoire):
    client, secret = memoire
    return {**_poster("/oauth2/token", {"grant_type": "authorization_code", "client_id": client, "code": code,
                                        "redirect_uri": retour, "code_verifier": secret}), "client_id": client}


def rafraichir(compte):
    if not compte["refresh_token"]:
        return None
    try:
        return _poster("/oauth2/token", {"grant_type": "refresh_token", "client_id": compte["client_id"],
                                         "refresh_token": compte["refresh_token"]})
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            return None
        raise


# ----- Outils -----
def _outil(jeton, nom, **arguments):
    """Texte rendu par un outil de LECTURE."""
    if nom not in OUTILS_PERMIS:
        raise PermissionError("outil non permis : " + nom)
    r = _poster("/mcp", objet={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nom, "arguments": arguments}}, jeton=jeton)
    res = r.get("result")
    if r.get("error") or not isinstance(res, dict) or res.get("isError"):
        raise RuntimeError("l'outil a répondu par une erreur")
    return "\n".join(c.get("text") or "" for c in res.get("content") or [] if c.get("type") == "text")


def _par_jour(texte):
    """Blocs qui commencent par une ligne « 2026-10-15 » : [(date, bloc)]."""
    m = re.split(r"(?m)^\W*(\d{4}-\d{2}-\d{2})\b[^\d\n]*$", texte)
    return list(zip(m[1::2], m[2::2]))


def _nombre(motif, bloc):
    m = re.search(motif + r"[^\d\n]{0,12}([\d][\d, ]*(?:\.\d+)?)", bloc, re.I)
    return float(re.sub("[, ]", "", m[1])) if m else None


def _duree(motif, bloc):
    """« 7h 57min », « 5 min » -> secondes."""
    m = re.search(motif + r"[^\n:]*:\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*min)?", bloc, re.I)
    return int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 if m and (m[1] or m[2]) else None


def _periode(auj, jours=JOURS):
    return {"startDate": (auj - datetime.timedelta(days=jours - 1)).strftime("%Y%m%d"), "endDate": auj.strftime("%Y%m%d")}


def lire_nuits(texte, fuseau):
    """Reponse de querySleepOverview -> arguments de montre.enregistrer_nuit. Les phases sont en pourcentage."""
    sortie = []
    for date, b in _par_jour(texte):
        duree = _duree("Main Sleep(?! Window)", b) or _duree("Daily Sleep", b)
        if not duree:
            continue
        f = re.search(r"Main Sleep Window:\s*(\d{4}-\d\d-\d\d \d\d:\d\d)\s*-\s*(\d{4}-\d\d-\d\d \d\d:\d\d)", b)
        debut, fin = (datetime.datetime.fromisoformat(x).replace(tzinfo=fuseau) for x in f.groups()) if f else (None, None)
        part = lambda nom: (lambda v: round(duree * v / 100) if v is not None else None)(_nombre(nom + " Ratio:", b))
        sortie.append(dict(date=date, debut=debut, fin=fin, duree_s=duree, score=_nombre("Sleep Score:", b), deep_s=part("Deep Sleep"),
                           light_s=part("Light Sleep"), rem_s=part("REM"), wake_s=_duree("Awake Time", b)))
    return sortie


def lire_seances(texte):
    """Reponse de querySportRecords -> [{ident « labelId-sportType », debut, sport, duree_s, distance_m}]."""
    sortie = []
    for b in re.split(r"(?m)^(?=\s*\d+\.\s)", texte)[1:]:
        label, genre, t = (re.search(c + r"\W{1,5}(\d+)", b, re.I) for c in ("labelId", "sportType", "startTimestamp"))
        if not (label and genre):
            continue
        d = re.search(r"Duration:\s*(?:(\d+):)?(\d+):(\d\d)", b)
        km = _nombre("Distance:", b)
        nom = re.match(r"\s*\d+\.\s*([A-Za-z][A-Za-z ]+)", b)
        sortie.append(dict(ident=f"coros:{label[1]}-{genre[1]}", sport=nom[1].strip().upper().replace(" ", "_") if nom else None,
                           debut=datetime.datetime.fromtimestamp(int(t[1]), datetime.timezone.utc) if t else None,
                           duree_s=int(d[1] or 0) * 3600 + int(d[2]) * 60 + int(d[3]) if d else None,
                           distance_m=km * 1000 if km else None))
    return sortie


def _nuits(jeton, auj):
    import montre
    texte = _outil(jeton, "querySleepOverview", **_periode(auj))
    nuits = lire_nuits(texte, montre.FUSEAU)
    if not nuits and "Sleep Score" in texte:
        raise RuntimeError("réponse illisible")
    for n in nuits:
        montre.enregistrer_nuit(**n)


def _vfc(jeton, auj):
    import montre
    for date, b in _par_jour(_outil(jeton, "querySleepHrv", **_periode(auj))):
        v = _nombre(r"(?:average|avg|daily|mean)[^\n:]*:", b)
        if v:
            montre.enregistrer_recuperation(date, rmssd_ms=v)


def _pas(jeton, auj):
    import montre
    for date, b in _par_jour(_outil(jeton, "queryDailyHealthData", metrics="steps", **_periode(auj))):
        v = _nombre(r"steps[^\n:]*:", b)
        if v is not None:
            montre.enregistrer_activite(date, int(v))


def _seances(jeton, auj):
    import montre
    texte = _outil(jeton, "querySportRecords", limit=50, **_periode(auj, 30))
    seances = lire_seances(texte)
    if not seances and re.search(r"(?m)^\s*1\.\s", texte):
        raise RuntimeError("réponse illisible")
    for s in seances:
        montre.enregistrer_entrainement(**s)


def _fichier(jeton, ident):
    label, genre = ident.split("-")
    texte = _outil(jeton, "queryActivityFitFileDownloadUrls", labelId=label, sportType=int(genre), limit=1)
    lien = re.search(r"https://[^\s\"'<>)\]]+", texte)
    if not lien:
        return None
    # Lien signe : pas de jeton a envoyer, et le contenu est verifie par la lecture du .fit.
    with _ouvrir(urllib.request.Request(lien[0], headers={"User-Agent": "MonHubPerso/1.0"}), timeout=60) as r:
        return r.read(TAILLE_MAX + 1)


def _fichiers(jeton):
    import montre
    if montre.importer_fichiers_fit("coros", lambda i: _fichier(jeton, i)):
        raise RuntimeError("au moins un fichier refusé")


def collecter(jeton):
    import montre
    auj, echecs = datetime.datetime.now(montre.FUSEAU).date(), []
    for nom, f in (("nuits", lambda: _nuits(jeton, auj)), ("VFC", lambda: _vfc(jeton, auj)), ("activité", lambda: _pas(jeton, auj)),
                   ("séances", lambda: _seances(jeton, auj)), ("fichiers des séances", lambda: _fichiers(jeton))):
        try:
            f()
        except Exception as e:
            print(f"Montre (Coros), {nom} :", type(e).__name__, str(e)[:120])
            echecs.append(nom)
    return echecs
