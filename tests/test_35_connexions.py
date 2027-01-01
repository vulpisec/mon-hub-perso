"""Lot 59 — mot de passe, appareils connectés, code de la tablette, fiches approuvées depuis la tablette,
présences réservées à la tablette et à la session. Aucun appel réel."""
import threading

import pytest

import acces
import alertes
import auth
import notifications
import reseau
from conftest import CODE, MDP, choisir_code, client_jeton, compter, executer, lignes_journal, nouveau_client
from test_31_visiteurs import AMI, INTRUS, NADIA, PC, T0, TEL, maison, minutes, note  # noqa: F401

NOUVEAU = "une autre phrase de passe 2027"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
APPLI = "Mozilla/5.0 (Linux; Android 16; SM-TEST01 Build/BP2A.250605; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/143.0 Mobile Safari/537.36"


@pytest.fixture(autouse=True)
def sans_attente(monkeypatch):
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)


@pytest.fixture
def envois(monkeypatch):
    liste = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, niveau="attention", **k: (liste.append((niveau, titre, texte)) or (True, "ok")))
    return liste


def ouvrir(mdp=MDP, ua=CHROME, ip="10.0.0.1"):
    c = nouveau_client(**{"User-Agent": ua, "X-Forwarded-For": ip})
    assert c.post("/api/auth/login", json={"mot_de_passe": mdp}).status_code == 200
    return c


# --- Mot de passe -------------------------------------------------------------------------------
def test_changer_le_mot_de_passe_ferme_les_autres_sessions(mdp):
    ici, ailleurs = ouvrir(), ouvrir(ua=APPLI)
    assert ailleurs.get("/api/objets").status_code == 200                  # aussi dans le cache des sessions
    r = ici.post("/api/auth/mot-de-passe", json={"actuel": MDP, "nouveau": NOUVEAU})
    assert r.status_code == 200 and r.json()["sessions"] == 1
    assert ici.get("/api/objets").status_code == 200
    assert ailleurs.get("/api/objets").status_code == 401, "coupé tout de suite, sans attendre le cache"
    assert nouveau_client().post("/api/auth/login", json={"mot_de_passe": MDP}).status_code == 401
    ouvrir(NOUVEAU)
    assert MDP not in str(lignes_journal()) and NOUVEAU not in str(lignes_journal())


@pytest.mark.parametrize("corps, statut", [
    ({"actuel": "faux", "nouveau": NOUVEAU}, 401), ({"nouveau": NOUVEAU}, 401), ({"actuel": MDP, "nouveau": "court"}, 400),
    ({"actuel": MDP}, 400), ({"actuel": MDP, "nouveau": 123456789012}, 400), ({"actuel": MDP, "nouveau": MDP}, 400),
    ({"actuel": MDP, "nouveau": NOUVEAU + " "}, 400), ({"actuel": MDP, "nouveau": "274093274093"}, 400),
    ({"actuel": MDP, "nouveau": "x" * 1025}, 400)])
def test_changement_refuse(mdp, corps, statut):
    ici, ailleurs = ouvrir(), ouvrir()
    assert ici.post("/api/auth/mot-de-passe", json=corps).status_code == statut
    assert ailleurs.get("/api/objets").status_code == 200
    ouvrir()


def test_essais_du_mot_de_passe_actuel_comptes_avec_la_connexion(mdp):
    ici = ouvrir()
    for _ in range(auth.ESSAIS_MAX_IP):
        assert ici.post("/api/auth/mot-de-passe", json={"actuel": "faux", "nouveau": NOUVEAU}).status_code == 401
    assert ici.post("/api/auth/mot-de-passe", json={"actuel": MDP, "nouveau": NOUVEAU}).status_code == 429


# --- Appareils connectés ------------------------------------------------------------------------
def test_liste_puis_fermeture_d_un_appareil(mdp):
    ici, ailleurs = ouvrir(), ouvrir(ua=APPLI, ip="10.0.0.9")
    d = ici.get("/api/auth/connexions").json()
    assert [(s["appareil"], s["ip"], s["ici"]) for s in d["sessions"]] == [
        ("Chrome, Windows", "10.0.0.1", True), ("Appli, Android, SM-TEST01", "10.0.0.9", False)]
    assert d["sessions"][0]["vue_le"] and ailleurs.cookies[auth.AUTH_COOKIE] not in str(d)
    assert executer("SELECT count(*) FROM session s WHERE position(s.token in %s) > 0", (str(d),))[0][0] == 0, "pas l'empreinte non plus"
    assert ailleurs.get("/api/objets").status_code == 200
    a, b = d["sessions"][1]["id"], d["sessions"][0]["id"]
    assert ici.delete(f"/api/auth/connexions/{a}").status_code == 200
    assert ailleurs.get("/api/objets").status_code == 401
    assert ici.delete(f"/api/auth/connexions/{a}").status_code == 404
    assert ici.delete(f"/api/auth/connexions/{b}").status_code == 404, "pas la sienne : c'est le bouton Déconnexion"
    assert ici.get("/api/objets").status_code == 200


def test_session_d_avant_le_lot_recoit_son_nom(connecte):
    executer("UPDATE session SET appareil='', ip='', vue_le=NULL", lire=False)
    connecte.headers["User-Agent"] = CHROME
    assert connecte.get("/api/auth/connexions").json()["sessions"][0]["appareil"] == "Chrome, Windows"


def test_nom_d_appareil_hostile_ou_absent(mdp):
    for ua in ("", "<script>alert(1)</script>", "Android 7; <img src=x onerror=1> Build/1", "x" * 5000):
        ouvrir(ua=ua)
    noms = [r[0] for r in executer("SELECT appareil FROM session")]
    assert len(noms) == 4 and not any("<" in n or len(n) > 80 for n in noms)


def test_tout_deconnecter(mdp, jeton, monkeypatch):
    reveils = []
    monkeypatch.setattr(notifications, "reveiller", lambda *a: reveils.append(1))
    kiosque, robot = client_jeton(jeton("kiosque")[0]), client_jeton(jeton("lecture")[0])
    telephone = client_jeton(jeton("notifications")[0])
    executer("DELETE FROM session", lire=False)
    ici, ailleurs = ouvrir(), ouvrir()
    assert ici.get("/api/auth/connexions").json()["telephones"] == 1
    assert ailleurs.get("/api/objets").status_code == 200
    assert telephone.get("/api/notifications/flux?suivre=0").status_code == 200
    assert ici.post("/api/auth/tout-deconnecter").json() == {"sessions": 1, "telephones": 1}
    assert ailleurs.get("/api/objets").status_code == 401
    assert telephone.get("/api/notifications/flux?suivre=0").status_code == 401 and reveils
    assert ici.get("/api/objets").status_code == 200
    assert kiosque.get("/api/reseau/serveur").status_code == 200 and robot.get("/api/objets").status_code == 200
    assert ici.post("/api/auth/tout-deconnecter").json() == {"sessions": 0, "telephones": 0}


def test_verification_en_cours_pendant_une_deconnexion_pas_gardee(mdp, monkeypatch):
    """Une vérification commencée juste avant « tout déconnecter » ne garde pas la session 60 s de plus."""
    c = ouvrir()
    jeton_session = c.cookies[auth.AUTH_COOKIE]
    vrai = auth._nom_appareil
    monkeypatch.setattr(auth, "_nom_appareil", lambda r: (auth._oublier_sessions(), vrai(r))[1])
    assert auth._session_valide(jeton_session) is True
    assert auth._empreinte(jeton_session) not in auth._sessions_cache


ROUTES = [("GET", "/api/auth/connexions"), ("DELETE", "/api/auth/connexions/1"), ("POST", "/api/auth/tout-deconnecter"),
          ("POST", "/api/auth/mot-de-passe"), ("POST", "/api/auth/code-tablette")]


@pytest.mark.parametrize("methode, chemin", ROUTES)
def test_reserve_a_la_session(client, jeton, connecte, methode, chemin):
    corps = {} if methode == "POST" else None
    assert client.request(methode, chemin, json=corps).status_code == 401
    for droits in acces.DROITS:
        assert client_jeton(jeton(droits)[0]).request(methode, chemin, json=corps).status_code == 403
    if methode != "GET":
        r = connecte.request(methode, chemin, json=corps, headers={"Origin": "https://site-malveillant.example"})
        assert r.status_code == 403


# --- Notification des essais ratés --------------------------------------------------------------
def test_notification_apres_plusieurs_echecs_une_par_heure(client, mdp, envois):
    essai = lambda ip: client.post("/api/auth/login", json={"mot_de_passe": "faux"}, headers={"X-Forwarded-For": ip})
    for i in range(auth.ESSAIS_PREVENIR - 1):
        essai(f"10.0.0.{i}")
    assert envois == []
    essai("10.0.0.77")
    assert len(envois) == 1 and "10.0.0.77" in envois[0][2] and envois[0][1] == "Essais de connexion ratés"
    for i in range(5):
        essai("10.0.0.78")
    assert len(envois) == 1
    auth._prevenu["connexion"] -= auth.PREVENIR_S
    essai("10.0.0.79")
    assert len(envois) == 2


# --- Code de la tablette ------------------------------------------------------------------------
@pytest.mark.parametrize("code", ["12345", "1234567890123", "123456", "987654", "111111", "121212", "27409a", " 274093", "", None, 274093, "٢٧٤٠٩٣"])
def test_code_refuse(mdp, code):
    c = ouvrir()
    assert c.post("/api/auth/code-tablette", json={"mot_de_passe": MDP, "code": code}).status_code == 400
    assert compter("code_tablette") == 0


def test_choisir_le_code(mdp):
    c = ouvrir()
    assert c.post("/api/auth/code-tablette", json={"mot_de_passe": "faux", "code": CODE}).status_code == 401
    assert compter("code_tablette") == 0
    r = c.post("/api/auth/code-tablette", json={"mot_de_passe": MDP, "code": CODE})
    assert r.status_code == 200 and r.json()["code"]["defini"] and CODE not in r.text
    assert CODE not in str(executer("SELECT * FROM code_tablette")) + str(lignes_journal())
    assert c.get("/api/auth/connexions").json()["code"]["bloque"] is False
    # Il n'ouvre pas le hub.
    assert nouveau_client().post("/api/auth/login", json={"mot_de_passe": CODE}).status_code == 401


def _essai_code(k, code):
    return k.put(f"/api/reseau/appareils/{PC}", json={"nom": "PC", "moi": True, "code": code}).status_code


def test_code_bloque_apres_vingt_essais_meme_etales(mdp, jeton, envois):
    choisir_code()
    k = client_jeton(jeton("kiosque")[0])
    for _ in range(auth.CODE_ESSAIS_MAX):
        auth._echecs.clear()                     # comme après 15 minutes, ou un redémarrage
        assert _essai_code(k, "000000") == 401
    auth._echecs.clear()
    assert _essai_code(k, CODE) == 409 and compter("appareil_reseau") == 0
    assert "Code de la tablette bloqué" in [e[1] for e in envois]
    c = ouvrir()
    assert c.get("/api/auth/connexions").json()["code"]["bloque"] is True
    assert c.post("/api/auth/code-tablette", json={"mot_de_passe": MDP, "code": "805316"}).status_code == 200
    assert _essai_code(k, "805316") == 200


def test_une_reussite_remet_les_essais_a_zero(jeton, envois):
    choisir_code()
    k = client_jeton(jeton("kiosque")[0])
    _essai_code(k, "000000")
    assert executer("SELECT essais FROM code_tablette") == [(1,)]
    assert _essai_code(k, CODE) == 200 and executer("SELECT essais FROM code_tablette") == [(0,)]


def test_essais_du_code_envoyes_en_meme_temps(jeton, envois):
    choisir_code()
    k_texte, statuts = jeton("kiosque")[0], []
    fils = [threading.Thread(target=lambda i=i: statuts.append(_essai_code(client_jeton(k_texte), f"0000{i:02d}"))) for i in range(24)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    assert statuts.count(401) <= auth.ESSAIS_MAX_IP and 200 not in statuts and len(statuts) == 24


# --- Fiches depuis la tablette ------------------------------------------------------------------
def test_inconnu_nomme_depuis_la_tablette_toujours_signale(maison, jeton):  # noqa: F811
    k = client_jeton(jeton("kiosque")[0])
    maison.passage(T0, PC)
    executer("INSERT INTO reseau_presence (mac, actif, depuis) VALUES (%s,false,%s)", (TEL, T0), lire=False)
    maison.passage(minutes(1), PC, INTRUS)
    maison.envois.clear()
    assert k.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "Imprimante"}).status_code == 200
    (niveau, titre, texte), = maison.envois
    assert niveau == "urgent" and "absence" in titre and "Imprimante" in texte and INTRUS in texte
    # Le renommer ensuite ne prévient plus.
    k.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "Imprimante 2"})
    assert len(maison.envois) == 1


def test_appareil_nomme_avant_sa_premiere_connexion_signale(maison, jeton):  # noqa: F811
    maison.passage(T0, TEL, PC)
    client_jeton(jeton("kiosque")[0]).put("/api/reseau/appareils/02:00:00:00:00:77", json={"nom": "Discret"})
    (niveau, _, texte), = maison.envois
    assert niveau == "attention" and "jamais vu sur le réseau" in texte


def test_pas_de_notification_depuis_ta_session(maison, connecte):  # noqa: F811
    connecte.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "Imprimante", "moi": True, "lien_admin": "http://192.168.1.9/"})
    assert maison.envois == [] and reseau.lire_fiches()[INTRUS]["moi"] is True


SENSIBLES = [(PC, {"moi": True}), (TEL, {"moi": False}), (PC, {"prevenir": "jamais"}), (PC, {"lien_admin": "https://ailleurs.example/"}),
             (AMI, {"contact": ""}), (INTRUS, {"moi": True}), (INTRUS, {"prevenir": "jamais"})]


@pytest.mark.parametrize("mac, corps", SENSIBLES)
def test_changement_sensible_demande_le_code(maison, jeton, mac, corps):  # noqa: F811
    choisir_code()
    k, avant = client_jeton(jeton("kiosque")[0]), reseau.lire_fiches()
    corps = {"nom": "X", **corps}
    assert k.put(f"/api/reseau/appareils/{mac}", json=corps).status_code == 401
    assert k.put(f"/api/reseau/appareils/{mac}", json={**corps, "code": "000000"}).status_code == 401
    assert reseau.lire_fiches() == avant and maison.envois == []
    r = k.put(f"/api/reseau/appareils/{mac}", json={**corps, "code": CODE})
    assert r.status_code == 200 and CODE not in r.text
    assert CODE not in str(lignes_journal())


def test_changement_sensible_sans_code_choisi(maison, jeton):  # noqa: F811
    r = client_jeton(jeton("kiosque")[0]).put(f"/api/reseau/appareils/{PC}", json={"nom": "PC", "moi": True})
    assert r.status_code == 409 and "Réglages, page Accès" in r.json()["detail"]


def test_fiche_ordinaire_sans_code(maison, jeton):  # noqa: F811
    """Ce que l'écran envoie pour un simple changement de nom : tout le reste, inchangé."""
    k = client_jeton(jeton("kiosque")[0])
    executer("UPDATE appareil_reseau SET lien_admin='http://192.168.1.20/', prevenir='jamais' WHERE mac=%s", (AMI,), lire=False)
    r = k.put(f"/api/reseau/appareils/{AMI}", json={"nom": "iPhone 15", "lien_admin": "http://192.168.1.20/", "note": "bleu",
                                                    "moi": False, "contact": NADIA, "prevenir": "jamais"})
    assert r.status_code == 200 and r.json()["nom"] == "iPhone 15"
    assert k.put(f"/api/reseau/appareils/{AMI}", json={"nom": "iPhone 15", "lien_admin": ""}).status_code == 200


# --- Présences et contacts ----------------------------------------------------------------------
FERMES = ["etat", "contacts?q=nad", "historique", "presence", "freebox"]


@pytest.mark.parametrize("droits", ["lecture", "proposition", "ecriture"])
def test_presences_fermees_aux_autres_jetons(jeton, droits):
    c = client_jeton(jeton(droits)[0])
    for chemin in FERMES:
        assert c.get("/api/reseau/" + chemin).status_code == 403, chemin
    assert c.get("/api/reseau/serveur").status_code == 200 and c.get("/api/reseau/courses").status_code == 200
    for chemin in (f"/api/reseau/appareils/{PC}", "/api/reseau//freebox/dns", "/api//reseau/freebox/dns"):
        assert c.put(chemin, json={"nom": "x", "code": CODE}).status_code == 403, chemin
    assert compter("proposition") == 0, "un code ne reste pas dans une proposition"


def test_historique_de_la_tablette_limite_a_trente_jours(jeton, connecte):
    executer("INSERT INTO reseau_evenement (mac, type, quand, nom) VALUES (%s,'arrivee',now() - interval '40 days','x'), "
             "(%s,'arrivee',now() - interval '5 days','x')", (PC, PC), lire=False)
    lire = lambda c: len(c.get("/api/reseau/historique?jours=365").json()["evenements"])
    assert lire(client_jeton(jeton("kiosque")[0])) == 1 and lire(connecte) == 2


def test_recherches_de_contacts_comptees_pour_la_tablette(maison, jeton, connecte):  # noqa: F811
    k = client_jeton(jeton("kiosque")[0])
    par_heure, par_jour = (n for _, n in reseau.RECHERCHES_PERMISES)
    lire = lambda c, q="nad": c.get(f"/api/reseau/contacts?q={q}").status_code
    assert {lire(k, "m") for _ in range(par_heure)} == {200}, "une seule lettre : rien n'est cherché, rien n'est compté"
    assert {lire(k) for _ in range(par_heure)} == {200} and lire(k) == 429 and lire(connecte) == 200
    reseau._recherches[:] = [t - 3600 for t in reseau._recherches]
    assert {lire(k) for _ in range(par_jour - par_heure)} == {200} and lire(k) == 429
