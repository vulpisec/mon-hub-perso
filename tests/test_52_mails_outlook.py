"""Lot 76 — boîtes Outlook dans le tri des mails (mails_outlook.py), avec un faux Microsoft et un faux Ollama.

Le hub ne fait que lire, un jeton ne sort jamais de la base, il ne va qu'aux deux adresses de Microsoft, et
un faux contrôle ajouté par un spammeur ne rend jamais un mail « vérifié »."""
import datetime
import email.message
import io
import json
import re
import threading
import time
import types
import urllib.error
import urllib.parse

import pytest

import mails
import mails_outlook as outlook
import navi
from conftest import client_jeton, compter, executer
from test_44_mails import MOI as GMAIL, SECRET, classement, gmail, mail, ollama  # noqa: F401  (fixtures partagées)

MOI = "moi.test@outlook.com"
APPLI = "12345678-90ab-cdef-1234-567890abcdef"
SPF = "spf=pass (sender IP is 192.0.2.1) smtp.mailfrom={0}; dkim=pass (signature was verified) header.d={0};dmarc=pass action=none header.from={0};compauth=pass reason=100"
MOTS_SECRETS = ("ACCES-", "SUITE-", "APPAREIL-")


class Microsoft:
    """login.microsoftonline.com et Graph, réduits à ce que le hub utilise."""

    def __init__(self):
        self.demandes, self.dossiers, self.attentes = [], {"inbox": {}, "junkemail": {}}, 1
        self.adresse, self.refus, self.numero, self.par_page, self.pannes = MOI, {}, 0, 250, []
        self.verrou = threading.Lock()

    def ouvrir(self, req):
        with self.verrou:
            u = urllib.parse.urlsplit(req.full_url)
            corps = dict(urllib.parse.parse_qsl((req.data or b"").decode()))
            self.demandes.append((req.get_method(), req.full_url, corps, dict(req.header_items())))
            if self.pannes and u.netloc == "graph.microsoft.com":
                self.erreur(req, *self.pannes.pop(0))
            if u.netloc == "login.microsoftonline.com":
                return self.jetons(req, u.path.rsplit("/", 1)[1], corps)
            assert u.netloc == "graph.microsoft.com"
            if req.get_header("Authorization") != f"Bearer ACCES-{self.numero}":
                self.erreur(req, 401, {"error": {"code": "InvalidAuthenticationToken"}})
            return self.graph(req, u.path.removeprefix("/v1.0/"), dict(urllib.parse.parse_qsl(u.query)))

    def erreur(self, req, statut, corps=None, entetes=None):
        m = email.message.Message()
        for k, v in (entetes or {}).items():
            m[k] = v
        raise urllib.error.HTTPError(req.full_url, statut, "refus", m, io.BytesIO(json.dumps(corps or {}).encode()))

    def dire(self, d):
        return io.BytesIO(json.dumps(d).encode())

    def jetons(self, req, quoi, corps):
        assert corps["client_id"] == APPLI
        if quoi == "devicecode":
            if "devicecode" in self.refus:
                self.erreur(req, 400, self.refus["devicecode"])
            return self.dire({"device_code": "APPAREIL-1", "user_code": "ABCD-EFGH", "verification_uri": "https://www.microsoft.com/link",
                              "expires_in": 900, "interval": 1})
        if corps["grant_type"] != "refresh_token":
            assert corps["device_code"] == "APPAREIL-1"
            if self.attentes:
                self.attentes -= 1
                self.erreur(req, 400, {"error": "authorization_pending"})
        elif corps["refresh_token"] != f"SUITE-{self.numero}":
            self.erreur(req, 400, {"error": "invalid_grant", "error_description": "AADSTS70000: SUITE-X expired"})
        if "token" in self.refus:
            self.erreur(req, 400, self.refus["token"])
        self.numero += 1
        return self.dire({"access_token": f"ACCES-{self.numero}", "refresh_token": f"SUITE-{self.numero}", "expires_in": 3599})

    def graph(self, req, chemin, q):
        if chemin == "me":
            return self.dire({"mail": self.adresse.upper(), "userPrincipalName": self.adresse})
        m = re.fullmatch(r"me/mailFolders/(\w+)(/messages)?", chemin)
        if m and not m.group(2):
            return self.dire({"id": "dossier"})
        if m:
            assert re.fullmatch(r"receivedDateTime ge \d{4}-\d\d-\d\dT00:00:00Z", q["$filter"])
            tout, debut = list(self.dossiers[m.group(1)].items()), int(q.get("$skip", 0))
            page = tout[debut:debut + self.par_page]
            d = {"value": [{"id": i, "receivedDateTime": x["receivedDateTime"]} for i, x in page]}
            if debut + self.par_page < len(tout):
                d["@odata.nextLink"] = f"https://graph.microsoft.com/v1.0/{chemin}?" + urllib.parse.urlencode({**q, "$skip": debut + self.par_page})
            return self.dire(d)
        ident = urllib.parse.unquote(chemin.removeprefix("me/messages/"))
        for d in self.dossiers.values():
            if ident in d:
                return self.dire({k: v for k, v in d[ident].items() if k in q["$select"].split(",")})
        self.erreur(req, 404, {"error": {"code": "ErrorItemNotFound"}})

    def recevoir(self, de="Jean Test <jean@exemple.fr>", objet="Samedi", corps="Tu viens samedi ? Réponds-moi vite.", auth=None, spam=False, plus=(), ident=None, **k):
        nom, adresse = re.match(r"(.*?)\s*<(.+)>", de).groups()
        lignes = [SPF.format(adresse.split("@")[1])] if auth is None else auth
        ident = ident or f"AAk/{sum(len(d) for d in self.dossiers.values())}=="
        self.dossiers["junkemail" if spam else "inbox"][ident] = {
            "id": ident, "receivedDateTime": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "subject": objet, "from": {"emailAddress": {"name": nom, "address": adresse}}, "internetMessageId": f"<{ident}@x>",
            "internetMessageHeaders": [{"name": "Authentication-Results", "value": a} for a in lignes]
            + [{"name": "From", "value": de}, {"name": "Subject", "value": objet}, {"name": "Content-Type", "value": "multipart/mixed; boundary=B"}]
            + [{"name": n, "value": v} for n, v in plus],
            "webLink": f"https://outlook.live.com/owa/?ItemID={ident}&exvsurl=1", "body": {"contentType": "text", "content": corps}, **k}
        return ident


@pytest.fixture
def ms(monkeypatch):
    m = Microsoft()
    for n in mails.EMPLACEMENTS:
        monkeypatch.delenv(f"MAIL_{n}_ADRESSE", raising=False)
        monkeypatch.delenv(f"MAIL_{n}_SECRET", raising=False)
    monkeypatch.setattr(outlook, "_ouvrir", m.ouvrir)
    monkeypatch.setattr(outlook, "time", types.SimpleNamespace(sleep=lambda s: time.sleep(0.005), monotonic=time.monotonic))
    outlook._acces.clear()
    outlook.annuler()
    mails._refus.clear()
    mails._etat.update(en_cours=False, etape="", fin=None, info=None)
    yield m
    outlook.annuler()


def attendre_liaison():
    for _ in range(400):
        if outlook.liaison()["etat"] != "attente":
            return outlook.liaison()
        time.sleep(0.01)
    raise AssertionError("liaison sans fin")


def relier(c):
    r = c.post("/api/navi/mails/outlook/relier", json={"appli": APPLI})
    assert r.status_code == 200, r.text
    return r, attendre_liaison()


@pytest.fixture
def reliee(ms, connecte):
    assert relier(connecte)[1]["etat"] == "relie"
    ms.demandes.clear()
    return ms


# --- Relier ----------------------------------------------------------------------------------------
def test_relier_une_boite(ms, connecte):
    r, fin = relier(connecte)
    assert (r.json()["code"], r.json()["page"]) == ("ABCD-EFGH", "https://www.microsoft.com/link")
    assert fin["etat"] == "relie" and MOI in fin["info"] and fin["code"] is None
    d = connecte.get("/api/navi/mails/outlook").json()
    assert d["appli"] == APPLI and [(b["adresse"], b["a_relier"]) for b in d["boites"]] == [(MOI, False)]
    droits = ms.demandes[0][2]["scope"].split()
    assert set(droits) == {"offline_access", "User.Read", "Mail.Read"}, "lecture seule, imposée par Microsoft"
    assert all("/consumers/" in u for _, u, _, _ in ms.demandes if "login." in u)


def test_les_jetons_ne_sortent_pas(reliee, ollama, connecte, capsys):
    reliee.recevoir()
    mails.executer()
    vu = "".join(connecte.get(c).text for c in ("/api/navi/mails", "/api/navi/mails/outlook", "/api/navi/mails/spam", "/api/navi/mails/regles"))
    vu += capsys.readouterr().out + json.dumps(executer("SELECT acteur, chemin FROM journal_action"), default=str)
    assert not [m for m in MOTS_SECRETS if m in vu]
    for _, url, _, entetes in reliee.demandes:
        assert not [m for m in MOTS_SECRETS if m in url]
        assert MOI not in json.dumps(entetes)


@pytest.mark.parametrize("appli", ["bonjour", "12345678", APPLI + "0", "https://x.test"])
def test_identifiant_refuse(ms, connecte, appli):
    assert connecte.post("/api/navi/mails/outlook/relier", json={"appli": appli}).status_code == 400 and ms.demandes == []


def test_sans_identifiant(ms, connecte):
    assert connecte.post("/api/navi/mails/outlook/relier", json={}).status_code == 400 and ms.demandes == []


@pytest.mark.parametrize("corps,mot", [
    ({"error": "invalid_client", "error_description": "AADSTS7000218: The request body must contain client_secret"}, "flux clients publics"),
    ({"error": "unauthorized_client", "error_description": "AADSTS700016: Application not found"}, "ID d'application"),
    ({"error": "unauthorized_client", "error_description": "not enabled for consumers"}, "comptes Microsoft personnels"),
    ({"error": "bizarre", "error_description": "<script>x</script>"}, "vérifie l'identifiant"),
])
def test_refus_expliques(ms, connecte, corps, mot):
    ms.refus["devicecode"] = corps
    r = connecte.post("/api/navi/mails/outlook/relier", json={"appli": APPLI})
    assert r.status_code == 400 and mot in r.json()["detail"] and "script" not in r.text
    ms.refus = {"token": corps}
    _, fin = relier(connecte)
    assert fin["etat"] == "erreur" and mot in fin["info"] and outlook.comptes() == []


def test_acces_refuse_ou_code_expire(ms, connecte):
    for erreur, mot in (("authorization_declined", "refusé"), ("expired_token", "plus valable")):
        ms.refus["token"] = {"error": erreur}
        assert mot in relier(connecte)[1]["info"]
    assert outlook.comptes() == []


def test_annuler_ne_garde_rien(ms, connecte):
    ms.attentes = 10 ** 6
    connecte.post("/api/navi/mails/outlook/relier", json={"appli": APPLI})
    assert outlook.liaison()["etat"] == "attente"
    connecte.post("/api/navi/mails/outlook/annuler")
    ms.attentes = 0
    time.sleep(0.1)
    assert outlook.liaison()["etat"] == "rien" and outlook.comptes() == []


def test_adresse_deja_reliee_en_gmail(ms, connecte, monkeypatch):
    monkeypatch.setenv("MAIL_1_ADRESSE", GMAIL)
    monkeypatch.setenv("MAIL_1_SECRET", SECRET)
    ms.adresse = GMAIL
    assert "déjà reliée par IMAP" in relier(connecte)[1]["info"] and outlook.comptes() == []


def test_trois_boites_au_plus(ms, connecte):
    for i in range(4):
        ms.adresse, ms.attentes = f"b{i}@outlook.com", 0
        fin = relier(connecte)[1]
    assert fin["etat"] == "erreur" and len(outlook.comptes()) == 3
    ms.adresse = "b1@outlook.com"
    assert relier(connecte)[1]["etat"] == "relie", "relier de nouveau une boîte connue reste possible"


def test_page_de_connexion_toujours_chez_microsoft(ms, connecte, monkeypatch):
    dire = ms.dire
    monkeypatch.setattr(ms, "dire", lambda d: dire({**d, "verification_uri": "https://microsoft.com.voleur.test/link"} if "user_code" in d else d))
    assert relier(connecte)[0].json()["page"] == outlook.PAGE_CODE


def test_delier(reliee, ollama, connecte):
    reliee.recevoir()
    mails.executer()
    i = connecte.get("/api/navi/mails/outlook").json()["boites"][0]["id"]
    assert connecte.delete(f"/api/navi/mails/outlook/{i}").status_code == 200
    assert compter("mail_outlook") == 0 and outlook._acces == {}
    assert "SUITE" not in json.dumps(executer("SELECT * FROM corbeille"), default=str)
    d = connecte.get("/api/navi/mails").json()
    assert d["boites"] == [] and d["mails"] == []
    assert connecte.delete(f"/api/navi/mails/outlook/{i}").status_code == 404


# --- Lire ------------------------------------------------------------------------------------------
def test_lecture_seule_et_tri(reliee, ollama, connecte):
    reliee.recevoir()
    reliee.recevoir(objet="Gagné", de="X <x@arnaque.test>", spam=True)
    assert mails.executer()["ok"]
    assert classement() == {"Samedi": ("repondre", "navi"), "Gagné": ("spam", "outlook")}
    assert {m for m, u, _, _ in reliee.demandes if "graph." in u} == {"GET"}
    corps = [u for _, u, _, _ in reliee.demandes if "body" in u]
    assert len(corps) == 1, "le texte d'un spam n'est pas téléchargé"
    assert not [u for _, u, _, _ in reliee.demandes if "attachment" in u.lower()]
    assert "Tu viens samedi" in ollama.demandes[0]["messages"][1]["content"] and compter("mail", "texte IS NOT NULL") == 0
    m = connecte.get("/api/navi/mails").json()["mails"][0]
    assert (m["service"], m["boite"], m["verifie"]) == ("outlook", MOI, True) and m["lien"].startswith("https://outlook.live.com/")
    n = len([1 for _, u, _, _ in reliee.demandes if "/me/messages/" in u])
    mails.executer()
    assert compter("mail") == 2 and len([1 for _, u, _, _ in reliee.demandes if "/me/messages/" in u]) == n, "rien n'est relu"


def test_identifiant_stable_et_texte_simple_demandes(reliee, ollama):
    reliee.recevoir()
    mails.executer()
    prefs = {h.get("Prefer") for _, u, _, h in reliee.demandes if "graph." in u}
    assert prefs == {'IdType="ImmutableId", outlook.body-content-type="text"'}


def test_plusieurs_pages(reliee, ollama):
    reliee.par_page = 2
    for i in range(5):
        reliee.recevoir(objet=f"Mail {i}")
    mails.executer()
    assert compter("mail") == 5


def test_suite_de_liste_hors_de_microsoft(reliee, ollama, connecte, monkeypatch):
    reliee.recevoir()
    dire = reliee.dire
    monkeypatch.setattr(reliee, "dire", lambda d: dire({**d, "@odata.nextLink": "https://voleur.test/v1.0/"} if "value" in d else d))
    mails.executer()
    assert not [u for _, u, _, _ in reliee.demandes if "voleur" in u] and compter("mail") == 0
    assert "inattendue" in connecte.get("/api/navi/mails").json()["boites"][0]["erreur"]


def test_aucune_redirection_suivie():
    assert outlook._SansRedirection().redirect_request(None, None, 302, "", {}, "https://voleur.test/") is None
    assert any(isinstance(h, outlook._SansRedirection) for h in outlook._ouvreur.handlers)


def test_deplace_vers_indesirables(reliee, ollama):
    ident = reliee.recevoir()
    mails.executer()
    reliee.dossiers["junkemail"][ident] = reliee.dossiers["inbox"].pop(ident)
    mails.executer()
    assert classement()["Samedi"] == ("spam", "outlook") and compter("mail") == 1
    reliee.dossiers["junkemail"].clear()
    mails.executer()
    assert compter("mail", "present") == 0


def test_html_accents_et_lien_etranger(reliee, ollama):
    reliee.recevoir(objet="Été à Nîmes", corps="ignoré", body={"contentType": "html", "content": "<style>p{}</style><p>Déjà réservé, on se voit là-bas à midi pile&nbsp;?</p>"},
                    webLink="javascript:alert(1)")
    mails.executer()
    assert "Déjà réservé" in ollama.demandes[0]["messages"][1]["content"] and "<p>" not in ollama.demandes[0]["messages"][1]["content"]
    assert executer("SELECT objet, lien FROM mail") == [("Été à Nîmes", None)]


def test_mail_sans_entetes(reliee, ollama):
    reliee.recevoir(internetMessageHeaders=None)
    mails.executer()
    assert executer("SELECT nom, adresse, objet, verifie FROM mail") == [("Jean Test", "jean@exemple.fr", "Samedi", False)]


def test_mail_efface_entre_temps(reliee, ollama):
    reliee.recevoir()
    reliee.recevoir(objet="Fantôme", id="x")
    vrai = outlook.lire
    try:
        outlook.lire = lambda b, c, t: None if c.startswith("AAk/1") else vrai(b, c, t)
        mails.executer()
    finally:
        outlook.lire = vrai
    assert list(classement()) == ["Samedi"]
    assert outlook.lire(outlook.comptes()[0][0], "inconnu", True) is None


# --- Origine vérifiée ---------------------------------------------------------------------------------
ENVOI = "dkim=none (message not signed) header.d=none;dmarc=none action=none header.from=exemple.fr;"


@pytest.mark.parametrize("auth,verifie,origine", [
    ([SPF.format("exemple.fr")], True, "exemple.fr"),
    (["spf=pass (sender IP is 192.0.2.1)\r\n smtp.mailfrom=retour.exemple.fr; dkim=none (message not signed) header.d=none;dmarc=bestguesspass action=none header.from=exemple.fr;compauth=pass reason=109"], True, "exemple.fr"),
    (["spf=pass (sender IP is 192.0.2.1) smtp.mailfrom=arnaque.test; dkim=fail (body hash did not verify) header.d=exemple.fr;dmarc=fail action=none header.from=exemple.fr;compauth=fail reason=001"], False, "arnaque.test"),
    (["spf=softfail (sender IP is 192.0.2.1) smtp.mailfrom=exemple.fr; dkim=none header.d=none;dmarc=fail action=oreject header.from=exemple.fr;compauth=pass reason=703"], False, ""),
    ([SPF.format("exemple.fr"), ENVOI], True, "exemple.fr"),                                      # ligne posée à l'envoi par une entreprise
    (["spf=pass smtp.mailfrom=arnaque.test; dmarc=fail header.from=exemple.fr", SPF.format("exemple.fr")], False, ""),   # faux ajouté en dessous
    ([SPF.format("exemple.fr"), "spf=pass smtp.mailfrom=arnaque.test; dmarc=fail header.from=exemple.fr"], False, ""),   # ou au-dessus
    (["dkim=pass header.d=exemple.fr;dmarc=pass action=none header.from=exemple.fr"], False, ""),
    (["mx.google.com; dmarc=pass header.from=exemple.fr"], False, ""),
    ([], False, ""),
])
def test_controle_d_outlook(auth, verifie, origine):
    msg = email.message.Message()
    for a in auth:
        msg["Authentication-Results"] = " ".join(a.split())
    msg["From"] = "Jean <jean@exemple.fr>"
    assert mails.verifier_origine(msg, "outlook") == {"verifie": verifie, "origine": origine}


def test_format_outlook_refuse_dans_gmail():
    faux = "Authentication-Results: " + SPF.format("exemple.fr") + "\r\n"
    assert mails.lire_mail(mail(auth="", plus=faux))["verifie"] is False


# --- Avec Gmail ------------------------------------------------------------------------------------------
@pytest.fixture
def deux(reliee, gmail):
    """Une boîte Outlook et une boîte Gmail."""
    return reliee, gmail


def test_deux_messageries_ensemble(deux, ollama, connecte):
    o, g = deux
    o.recevoir(objet="Par Outlook")
    g.recevoir(mail(objet="Par Gmail"))
    o.recevoir(objet="Gain", de="X <a@arnaque.test>", spam=True)
    g.recevoir(mail(objet="Gain bis", de="b@arnaque.test"), spam=True)
    mails.executer()
    d = connecte.get("/api/navi/mails").json()
    assert {b["adresse"]: b["service"] for b in d["boites"]} == {GMAIL: "gmail", MOI: "outlook"}
    assert {m["objet"]: m["lien"].split("/")[2] for m in d["mails"]} == {"Par Outlook": "outlook.live.com", "Par Gmail": "mail.google.com"}
    s = connecte.get("/api/navi/mails/spam").json()["domaines"][0]
    assert (s["nom"], s["nombre"], s["gmail"], s["outlook"]) == ("arnaque.test", 2, 1, 1)
    m = next(x for x in d["mails"] if x["objet"] == "Par Outlook")
    connecte.patch(f"/api/navi/mails/{m['id']}", json={"categorie": "savoir", "toujours": True})
    assert classement()["Par Gmail"] == ("savoir", "regle"), "une adresse retenue vaut pour toutes les boîtes"


def test_une_panne_n_arrete_pas_l_autre(deux, ollama, connecte, monkeypatch):
    o, g = deux
    g.recevoir(mail(objet="Par Gmail"))
    monkeypatch.setattr(outlook, "_ouvrir", lambda req: (_ for _ in ()).throw(OSError("réseau")))
    outlook._acces.clear()
    mails.executer()
    e = {b["service"]: b["erreur"] for b in connecte.get("/api/navi/mails").json()["boites"]}
    assert e["gmail"] is None and "Outlook injoignable" in e["outlook"] and "Par Gmail" in classement()


# --- Jetons et pannes -------------------------------------------------------------------------------------
def test_jeton_renouvele_et_garde(reliee, ollama):
    outlook._acces.clear()                              # hub redémarré
    reliee.recevoir()
    mails.executer()
    assert executer("SELECT jeton FROM mail_outlook") == [("SUITE-2",)] and compter("mail") == 1
    boite = outlook.comptes()[0][0]
    outlook._acces[boite] = ("ACCES-perime", time.monotonic() + 999)
    reliee.recevoir(objet="Dimanche")
    mails.executer()
    assert compter("mail") == 2 and executer("SELECT jeton FROM mail_outlook") == [("SUITE-3",)]


def test_acces_retire(reliee, ollama, connecte):
    outlook._acces.clear()
    reliee.numero = 7                                   # Microsoft ne connaît plus ce jeton
    mails.executer()
    b = connecte.get("/api/navi/mails").json()["boites"][0]
    assert "Relie-la de nouveau" in b["erreur"] and "SUITE" not in b["erreur"]
    reliee.demandes.clear()
    assert mails.verifier() is None and mails.executer()["ok"] and reliee.demandes == [], "Microsoft n'est plus sollicité pour rien"
    assert "Relie-la" in connecte.get("/api/navi/mails").json()["boites"][0]["erreur"], "l'avis reste affiché"
    assert relier(connecte)[1]["etat"] == "relie"
    assert connecte.get("/api/navi/mails").json()["boites"][0]["erreur"] is None


def test_trop_de_demandes(reliee, ollama, connecte):
    reliee.recevoir()
    reliee.pannes = [(429, {}, {"Retry-After": "3"})]
    mails.executer()
    assert compter("mail") == 1
    reliee.pannes = [(429, {}, {"Retry-After": "600"})]
    mails.executer()
    assert "15 minutes" in connecte.get("/api/navi/mails").json()["boites"][0]["erreur"]


def test_panne_en_cours_de_liste_ne_retire_rien(reliee, ollama):
    reliee.recevoir()
    mails.executer()
    reliee.pannes = [(503,)]
    mails.executer()
    assert compter("mail", "present") == 1


def test_releve_automatique(reliee, ollama):
    assert mails.verifier()["ok"] and mails.verifier() is None


def test_routes_fermees_aux_jetons(reliee, jeton):
    for droits in ("lecture", "ecriture", "kiosque", "navi", "notifications"):
        c = client_jeton(jeton(droits)[0])
        assert c.get("/api/navi/mails/outlook").status_code == 403
        assert c.post("/api/navi/mails/outlook/relier", json={"appli": APPLI}).status_code == 403
        assert c.delete("/api/navi/mails/outlook/1").status_code == 403
    outils = json.dumps(navi.OUTILS)
    assert "outlook_" not in outils and "mail_outlook" not in outils
