"""mails_outlook.py — boites Outlook perso (lot 76) : connexion a Microsoft et lecture par Microsoft Graph.

  - L'utilisateur cree UNE FOIS une « application » dans son compte Microsoft (guide du lot 76). Son identifiant n'est pas
    un secret : il se tape dans la page. Aucun « secret client » n'existe.
  - Relier une boite : le hub demande un code a Microsoft, l'utilisateur le tape sur la page de Microsoft et s'y connecte.
    Le hub ne voit jamais son mot de passe.
  - Droit demande : Mail.Read (lecture seule, impose par Microsoft et pas seulement par ce code), User.Read (savoir
    quelle adresse vient d'etre reliee) et offline_access (rester relie).
  - Seul le jeton de renouvellement est garde en base, comme pour la montre. Il n'est jamais renvoye a une page ni
    ecrit dans un journal. Le jeton d'acces (une heure) reste en memoire.
  - Adresses fixes : login.microsoftonline.com et graph.microsoft.com. Aucune redirection n'est suivie.

Doc : https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code
      https://learn.microsoft.com/en-us/graph/api/mailfolder-list-messages
"""
import datetime
import email.message
import email.utils
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from db import connexion

CONNEXION = "https://login.microsoftonline.com/consumers/oauth2/v2.0/"     # comptes perso seulement
GRAPH = "https://graph.microsoft.com/v1.0/"
DROITS = "offline_access User.Read Mail.Read"
PAGE_CODE = "https://www.microsoft.com/link"
LIENS = ("https://outlook.live.com/", "https://outlook.office.com/", "https://outlook.office365.com/")
CLE_APPLI = "navi_mails_outlook_app"
BOITES_MAX = 3
PAGES_MAX = 40                             # 40 pages de 250 mails : bien plus que 30 jours
OCTETS_MAX = 20_000_000
RE_APPLI = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

_acces = {}                                # id de la boite -> (jeton d'acces, fin de validite en temps monotone)
_liaison = {"etat": "rien", "code": None, "page": None, "info": None}
_tour = 0                                  # une nouvelle demande annule l'attente de la precedente
_verrou = threading.Lock()


class ErreurOutlook(Exception):
    """Message lisible pour la page, sans jeton ni contenu de mail."""


class ARelier(ErreurOutlook):
    """Microsoft ne veut plus du jeton : l'utilisateur doit relier la boite de nouveau."""


class _Refus(Exception):
    def __init__(self, statut, corps, attendre=0):
        super().__init__(f"HTTP {statut}")
        self.statut, self.corps, self.attendre = statut, corps, attendre


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                        # le jeton ne doit suivre personne ailleurs


_ouvreur = urllib.request.build_opener(_SansRedirection)


def _ouvrir(req):
    return _ouvreur.open(req, timeout=30)


def _http(url, donnees=None, jeton=None):
    if not url.startswith((CONNEXION, GRAPH)):
        raise ErreurOutlook("Adresse inattendue donnée par Microsoft : lecture arrêtée.")
    entetes = {"Accept": "application/json", "User-Agent": "hub-mails/1.0"}
    corps = None
    if donnees is not None:
        corps = urllib.parse.urlencode(donnees).encode()
        entetes["Content-Type"] = "application/x-www-form-urlencoded"
    if jeton:
        entetes["Authorization"] = "Bearer " + jeton
        # Identifiant qui reste le meme quand un mail change de dossier ; texte simple au lieu du HTML.
        entetes["Prefer"] = 'IdType="ImmutableId", outlook.body-content-type="text"'
    try:
        with _ouvrir(urllib.request.Request(url, data=corps, headers=entetes)) as r:
            lu = r.read(OCTETS_MAX + 1)
    except urllib.error.HTTPError as e:
        with e:
            try:
                rep = json.loads(e.read(20_000) or b"{}")
            except ValueError:
                rep = {}
            attendre = str((e.headers or {}).get("Retry-After") or "")
        raise _Refus(e.code, rep if isinstance(rep, dict) else {}, int(attendre) if attendre.isdigit() else 0) from None
    if len(lu) > OCTETS_MAX:
        raise ErreurOutlook("Réponse de Microsoft trop grande.")
    try:
        rep = json.loads(lu)
    except ValueError:
        rep = None
    if not isinstance(rep, dict):
        raise ErreurOutlook("Réponse de Microsoft illisible.")
    return rep


# ---------------------------------------------------------------------------
# Application et boites
# ---------------------------------------------------------------------------
def appli():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT valeur FROM reglage WHERE cle=%s", (CLE_APPLI,))
        r = cur.fetchone()
    return r[0] if r and RE_APPLI.fullmatch(r[0] or "") else ""


def garder_appli(valeur):
    v = str(valeur or "").strip().lower()
    if not RE_APPLI.fullmatch(v):
        raise ErreurOutlook("L'identifiant d'application a cette forme : 12345678-90ab-cdef-1234-567890abcdef.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_APPLI, v))
        conn.commit()
    return v


def comptes():
    """[(id de la boite, adresse, a relier de nouveau)]"""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT b.id, b.adresse, o.a_relier FROM mail_outlook o JOIN mail_boite b ON b.id=o.boite_id ORDER BY b.id")
        return cur.fetchall()


def oublier(boite):
    """Efface le jeton. Les mails deja tries restent en base jusqu'a leur purge, mais ne sont plus montres."""
    _acces.pop(boite, None)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM mail_outlook WHERE boite_id=%s", (boite,))
        n = cur.rowcount
        conn.commit()
    return n > 0


# ---------------------------------------------------------------------------
# Relier une boite (code a taper chez Microsoft)
# ---------------------------------------------------------------------------
def _explication(corps):
    """Refus de Microsoft -> phrase utile. Le texte de Microsoft n'est pas recopie, seul son numero l'est."""
    erreur, detail = str(corps.get("error") or ""), str(corps.get("error_description") or "")
    n = re.search(r"AADSTS\d{4,8}", detail)
    n = n.group(0) if n else ""
    if n in ("AADSTS7000218", "AADSTS70002") or erreur == "invalid_client":
        quoi = "dans l'application, page Authentification, « Autoriser les flux clients publics » doit être sur Oui"
    elif n in ("AADSTS700016", "AADSTS90013"):
        quoi = "cet identifiant est inconnu : copie « ID d'application (client) », pas « ID d'objet »"
    elif erreur == "unauthorized_client" or n in ("AADSTS50020", "AADSTS500200", "AADSTS9002331"):
        quoi = "l'application doit accepter les comptes Microsoft personnels"
    else:
        quoi = "vérifie l'identifiant et les réglages de l'application"
    code = n or (erreur if re.fullmatch(r"[a-z_]{3,40}", erreur) else "")
    return f"Microsoft refuse : {quoi}" + (f" ({code})." if code else ".")


def liaison():
    return dict(_liaison)


def _dire(tour, **k):
    with _verrou:
        if tour == _tour:
            _liaison.update({"code": None, "page": None, "info": None, **k})


def relier(adresses_prises):
    """Demande un code a Microsoft, puis attend dans un fil que l'utilisateur l'ait tape. adresses_prises() : boites IMAP."""
    global _tour
    ident = appli()
    if not ident:
        raise ErreurOutlook("Donne d'abord l'identifiant de ton application Microsoft.")
    try:
        d = _http(CONNEXION + "devicecode", {"client_id": ident, "scope": DROITS})
    except _Refus as e:
        raise ErreurOutlook(_explication(e.corps)) from None
    except OSError as e:
        raise ErreurOutlook(f"Microsoft injoignable ({type(e).__name__}).") from None
    secret, code = d.get("device_code"), str(d.get("user_code") or "")
    if not secret or not re.fullmatch(r"[A-Za-z0-9-]{4,20}", code):
        raise ErreurOutlook("Réponse de Microsoft illisible.")
    page = str(d.get("verification_uri") or "")
    if not re.match(r"https://([a-z0-9-]+\.)*(microsoft|microsoftonline|live)\.com/", page + "/"):
        page = PAGE_CODE
    with _verrou:
        _tour += 1
        tour = _tour
        _liaison.update(etat="attente", code=code, page=page, info=None)
    duree, pause = min(_entier(d.get("expires_in"), 900), 1800), max(_entier(d.get("interval"), 5), 1)
    threading.Thread(target=_attendre, args=(tour, ident, secret, duree, pause, adresses_prises), daemon=True).start()
    return liaison()


def annuler():
    global _tour
    with _verrou:
        _tour += 1
        _liaison.update(etat="rien", code=None, page=None, info=None)


def _entier(v, defaut):
    return v if isinstance(v, int) and v > 0 else defaut


def _attendre(tour, ident, secret, duree, pause, adresses_prises):
    fin = time.monotonic() + duree
    try:
        while tour == _tour:
            if time.monotonic() > fin:
                raise ErreurOutlook("Le code n'est plus valable. Demande-en un autre.")
            time.sleep(pause)
            try:
                tok = _http(CONNEXION + "token", {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                                  "client_id": ident, "device_code": secret})
            except _Refus as e:
                erreur = e.corps.get("error")
                if erreur == "slow_down":
                    pause += 5
                if erreur in ("authorization_pending", "slow_down") or e.statut >= 500 or e.statut == 429:
                    continue
                raise ErreurOutlook({"authorization_declined": "Tu as refusé l'accès chez Microsoft. Rien n'est relié.",
                                     "access_denied": "Tu as refusé l'accès chez Microsoft. Rien n'est relié.",
                                     "expired_token": "Le code n'est plus valable. Demande-en un autre."}.get(erreur)
                                    or _explication(e.corps)) from None
            except OSError:
                continue                   # coupure de reseau : on redemande
            if tour != _tour:
                return                     # annule entre-temps : ce jeton n'est pas garde
            adresse = _enregistrer(tok, adresses_prises())
            _dire(tour, etat="relie", info=f"{adresse} est reliée.")
            return
    except ErreurOutlook as e:
        _dire(tour, etat="erreur", info=str(e))
    except Exception as e:
        print("Mails : liaison Outlook en échec :", type(e).__name__)
        _dire(tour, etat="erreur", info="La liaison a échoué. Recommence.")


def _enregistrer(tok, prises):
    acces, suite = tok.get("access_token"), tok.get("refresh_token")
    if not acces or not suite:
        raise ErreurOutlook("Microsoft n'a pas donné d'accès durable. Recommence.")
    try:
        moi = _http(GRAPH + "me?$select=mail,userPrincipalName", jeton=acces)
        _http(GRAPH + "me/mailFolders/inbox?$select=id", jeton=acces)
    except _Refus as e:
        raise ErreurOutlook(f"Ce compte Microsoft n'a pas de boîte Outlook lisible (erreur {e.statut}).") from None
    except OSError as e:
        raise ErreurOutlook(f"Microsoft injoignable ({type(e).__name__}). Recommence.") from None
    adresse = str(moi.get("mail") or moi.get("userPrincipalName") or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", adresse):
        raise ErreurOutlook("Microsoft n'a pas donné l'adresse de cette boîte.")
    if adresse in prises:
        raise ErreurOutlook(f"{adresse} est déjà reliée par IMAP.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO mail_boite (adresse) VALUES (%s) ON CONFLICT (adresse) DO NOTHING", (adresse,))
        cur.execute("SELECT id FROM mail_boite WHERE adresse=%s", (adresse,))
        boite = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM mail_outlook WHERE boite_id<>%s", (boite,))
        if cur.fetchone()[0] >= BOITES_MAX:
            raise ErreurOutlook(f"{BOITES_MAX} boîtes Outlook sont déjà reliées.")
        cur.execute("""INSERT INTO mail_outlook (boite_id, jeton) VALUES (%s,%s)
                       ON CONFLICT (boite_id) DO UPDATE SET jeton=EXCLUDED.jeton, a_relier=false, relie_le=now()""", (boite, suite))
        cur.execute("UPDATE mail_boite SET erreur=NULL, essai_le=NULL WHERE id=%s", (boite,))
        conn.commit()
    _garder_acces(boite, tok)
    return adresse


def _garder_acces(boite, tok):
    _acces[boite] = (tok["access_token"], time.monotonic() + _entier(tok.get("expires_in"), 3600) - 300)


def _jeton(boite, neuf=False):
    acces, fin = _acces.get(boite, (None, 0))
    if acces and not neuf and time.monotonic() < fin:
        return acces
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT jeton, a_relier FROM mail_outlook WHERE boite_id=%s", (boite,))
        r = cur.fetchone()
    if not r or r[1]:
        raise ARelier("Microsoft ne donne plus accès à cette boîte. Relie-la de nouveau, dans « Boîtes reliées ».")
    try:
        tok = _http(CONNEXION + "token", {"grant_type": "refresh_token", "client_id": appli(), "refresh_token": r[0], "scope": DROITS})
    except _Refus as e:
        if e.corps.get("error") in ("invalid_grant", "interaction_required", "consent_required"):
            _marquer_a_relier(boite, r[0])
            raise ARelier("Microsoft ne donne plus accès à cette boîte (mot de passe changé, accès retiré ou trop ancien). "
                          "Relie-la de nouveau, dans « Boîtes reliées ».") from None
        if e.statut == 429 or e.statut >= 500:
            raise ErreurOutlook("Outlook ne répond pas pour le moment. Nouvel essai dans 15 minutes.") from None
        raise ErreurOutlook(_explication(e.corps)) from None
    if not tok.get("access_token"):
        raise ErreurOutlook("Réponse de Microsoft illisible.")
    if tok.get("refresh_token"):           # Microsoft en donne un nouveau a chaque fois : l'ancien finit par expirer
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("UPDATE mail_outlook SET jeton=%s WHERE boite_id=%s AND jeton=%s", (tok["refresh_token"], boite, r[0]))
            conn.commit()
    _garder_acces(boite, tok)
    return tok["access_token"]


def _marquer_a_relier(boite, jeton):
    _acces.pop(boite, None)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE mail_outlook SET a_relier=true WHERE boite_id=%s AND jeton=%s", (boite, jeton))
        conn.commit()


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def _lire(boite, url):
    neuf = False
    for essai in range(3):
        try:
            return _http(url, jeton=_jeton(boite, neuf))
        except _Refus as e:
            if e.statut == 401 and not neuf:
                neuf = True
                continue
            if e.statut == 429 and e.attendre <= 20 and essai < 2:
                time.sleep(e.attendre or 2)
                continue
            if e.statut == 404:
                return None                # efface entre-temps
            if e.statut == 429 or e.statut >= 500:
                raise ErreurOutlook("Outlook ne répond pas pour le moment. Nouvel essai dans 15 minutes.") from None
            raise ErreurOutlook(f"Outlook a refusé une lecture (erreur {e.statut}).") from None
    raise ErreurOutlook("Outlook a refusé une lecture.")


def lister(boite, dossier, depuis):
    """{identifiant: date de reception} des mails du dossier (« inbox » ou « junkemail »), du plus recent au plus ancien."""
    url = GRAPH + f"me/mailFolders/{dossier}/messages?" + urllib.parse.urlencode(
        {"$select": "id,receivedDateTime", "$filter": f"receivedDateTime ge {depuis.isoformat()}T00:00:00Z",
         "$orderby": "receivedDateTime desc", "$top": 250}, quote_via=urllib.parse.quote)
    vus = {}
    for _ in range(PAGES_MAX):
        page = _lire(boite, url)
        if page is None:
            raise ErreurOutlook("Dossier de la boîte introuvable.")
        for m in page.get("value") or []:
            if m.get("id"):
                vus[str(m["id"])] = _date(m.get("receivedDateTime"))
        url = page.get("@odata.nextLink")
        if not url:
            return vus
    # Liste incomplete : la suite ne doit pas croire que les mails manquants ont quitte la boite.
    raise ErreurOutlook("Trop de mails dans cette boîte pour être lus en une fois.")


def _date(v):
    try:
        d = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return datetime.datetime.now(datetime.timezone.utc)


def lire(boite, cle, avec_texte):
    """(mail au format email.message, lien vers Outlook), ou None s'il n'existe plus. Jamais les pieces jointes."""
    champs = "subject,from,internetMessageId,internetMessageHeaders,webLink" + (",body" if avec_texte else "")
    d = _lire(boite, GRAPH + f"me/messages/{urllib.parse.quote(cle, safe='')}?$select={champs}")
    if d is None:
        return None
    msg = email.message.Message()
    noms = set()
    for h in d.get("internetMessageHeaders") or []:
        nom, valeur = str(h.get("name") or ""), str(h.get("value") or "")
        if re.fullmatch(r"[!-9;-~]+", nom) and nom.lower() not in ("content-type", "content-transfer-encoding"):
            msg[nom] = _ligne(valeur)
            noms.add(nom.lower())
    de = (d.get("from") or {}).get("emailAddress") or {}
    for nom, valeur in (("Subject", d.get("subject")), ("Message-ID", d.get("internetMessageId")),
                        ("From", email.utils.formataddr((_ligne(de.get("name")), _ligne(de.get("address"))), "utf-8") if de.get("address") else "")):
        if nom.lower() not in noms and valeur:
            msg[nom] = _ligne(valeur)
    corps = d.get("body") or {}
    msg["Content-Type"] = ("text/html" if str(corps.get("contentType")).lower() == "html" else "text/plain") + "; charset=utf-8"
    msg["Content-Transfer-Encoding"] = "8bit"
    msg.set_payload(str(corps.get("content") or "").encode("utf-8", "replace").decode("ascii", "surrogateescape"))
    lien = str(d.get("webLink") or "")
    return msg, lien if lien.startswith(LIENS) and len(lien) < 2000 else None


def _ligne(v):
    return " ".join(str(v or "").split())
