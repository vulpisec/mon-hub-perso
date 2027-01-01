"""Lot 30 — écran réseau de la tablette (reseau.py, freebox.py, jeton « kiosque »).

Aucun appel réel : la Freebox est simulée, et le réseau reste bloqué par conftest.py
(les services de la pile apparaissent donc « ne répond pas », ce qui est attendu ici).
"""
import pytest

import acces
import freebox
import reseau
from conftest import client_jeton, compter, executer, lignes_journal

MAC = "00:00:5e:00:53:01"


@pytest.fixture(autouse=True)
def sans_box(monkeypatch):
    """Par défaut : Freebox pas autorisée, cache vide."""
    monkeypatch.delenv("FREEBOX_APP_TOKEN", raising=False)
    reseau.oublier_cache()
    yield
    reseau.oublier_cache()


class BoxSimulee:
    """Réponses d'une Freebox (résultats de l'API, sans l'enveloppe success/result)."""

    def __init__(self, hotes=None, erreur=None):
        self.hotes = hotes if hotes is not None else []
        self.erreur = erreur
        self.appels = []

    def lire(self, chemin):
        self.appels.append(chemin)
        if self.erreur:
            raise freebox.FreeboxErreur(self.erreur)
        if chemin == "connection/":
            return {"state": "up", "media": "ftth", "ipv4": "203.0.113.7", "bandwidth_down": 1_000_000_000,
                    "bandwidth_up": 700_000_000, "rate_down": 12345, "rate_up": 678}
        if chemin == "system/":
            return {"uptime_val": 86400 * 3, "firmware_version": "4.9.0", "model_info": {"pretty_name": "Freebox Pop"},
                    "sensors": [{"id": "temp_cpu", "value": 51}, {"id": "temp_t1", "value": 47}]}
        if chemin == "lan/browser/pub/":
            return self.hotes
        raise AssertionError(chemin)


def hote(mac, nom, actif=True, ip="192.168.1.50", premiere=1_000_000_000, derniere=1_700_000_000):
    return {"primary_name": nom, "vendor_name": "Fabricant", "host_type": "workstation", "active": actif,
            "first_activity": premiere, "last_activity": derniere,
            "l2ident": {"id": mac.upper(), "type": "mac_address"},
            "l3connectivities": [{"addr": ip, "af": "ipv4", "active": actif, "last_activity": derniere},
                                 {"addr": "fe80::1", "af": "ipv6", "active": actif}]}


# --- Page ---------------------------------------------------------------------------------------
def test_page_tablette_publique_et_sans_donnee(client):
    r = client.get("/tablette/")
    assert r.status_code == 200 and "tablette.js" in r.text
    for fichier in ("/tablette/tablette.js", "/tablette/tablette.css"):
        assert client.get(fichier).status_code == 200
    r = client.get("/tablette")
    assert r.status_code == 302 and r.headers["location"] == "/tablette/"


def test_donnees_du_reseau_jamais_sans_jeton_ni_session(client):
    assert client.get("/api/reseau/etat").status_code == 401
    assert client.put(f"/api/reseau/appareils/{MAC}", json={"nom": "x"}).status_code == 401
    assert client.post("/api/reseau/jeton-kiosque").status_code == 401
    assert compter("jeton_api") == 0


# --- État ---------------------------------------------------------------------------------------
def test_etat_sans_freebox_ni_reseau(connecte):
    """Box pas autorisée, services injoignables : l'écran s'affiche quand même, sans erreur."""
    e = connecte.get("/api/reseau/etat").json()
    assert e["freebox"]["configure"] is False and e["appareils"] == [] and e["internet"] is None
    etats = {s["id"]: s["ok"] for s in e["services"]}
    assert etats["hub"] is True and etats["base"] is True
    assert etats["vaultwarden"] is False and etats["navi"] is False
    assert "uptime_s" in e["serveur"]


def test_etat_avec_la_box(connecte, monkeypatch):
    executer("INSERT INTO appareil_reseau (mac, nom, lien_admin) VALUES (%s,'Tablette','')", (MAC,))
    executer("INSERT INTO appareil_reseau (mac, nom) VALUES ('aa:aa:aa:aa:aa:aa','Imprimante')")
    box = BoxSimulee([hote(MAC, "android-123", ip="192.168.1.40"),
                      hote("00:00:5e:00:53:02", "inconnu-pc", ip="192.168.1.99"),
                      hote("11:22:33:44:55:66", "vieux-telephone", actif=False)])
    monkeypatch.setattr(reseau, "_client_box", lambda: box)
    e = connecte.get("/api/reseau/etat?frais=1").json()
    noms = [a["nom"] for a in e["appareils"]]
    assert noms[0] == "inconnu-pc", "un inconnu connecté passe en tête"
    assert noms[1] == "Tablette", "le nom de la fiche remplace celui de la box"
    assert set(noms[2:]) == {"vieux-telephone", "Imprimante"}
    tablette = e["appareils"][1]
    assert tablette["connu"] and tablette["ip"] == "192.168.1.40" and tablette["nom_box"] == "android-123"
    imprimante = [a for a in e["appareils"] if a["nom"] == "Imprimante"][0]
    assert imprimante["vu_par_la_box"] is False and imprimante["actif"] is False
    assert e["compte"] == {"connectes": 2, "inconnus_connectes": 1, "total": 4}
    assert e["internet"]["etat"] == "up" and e["internet"]["box_uptime_s"] == 86400 * 3
    assert e["internet"]["box_temperature_max"] == 51
    assert {s["id"]: s["ok"] for s in e["services"]}["freebox"] is True


def test_box_injoignable_sans_erreur(connecte, monkeypatch):
    monkeypatch.setattr(reseau, "_client_box", lambda: BoxSimulee(erreur="box injoignable (timeout)"))
    r = connecte.get("/api/reseau/etat?frais=1")
    assert r.status_code == 200
    e = r.json()
    assert e["freebox"]["ok"] is False and e["freebox"]["erreurs"]
    assert {s["id"]: s["ok"] for s in e["services"]}["freebox"] is False


def test_etat_garde_en_cache(connecte, monkeypatch):
    box = BoxSimulee([])
    monkeypatch.setattr(reseau, "_client_box", lambda: box)
    connecte.get("/api/reseau/etat")
    connecte.get("/api/reseau/etat")
    assert box.appels.count("lan/browser/pub/") == 1
    connecte.get("/api/reseau/etat?frais=1")
    assert box.appels.count("lan/browser/pub/") == 2


# --- Fiches des appareils -----------------------------------------------------------------------
def test_fiche_creee_puis_modifiee(connecte):
    r = connecte.put("/api/reseau/appareils/00-00-5E-00-53-01", json={"nom": "  Tablette   kiosque ",
                                                                      "lien_admin": "http://192.168.1.40:2323/"})
    assert r.status_code == 200 and r.json()["mac"] == MAC and r.json()["nom"] == "Tablette kiosque"
    r = connecte.put(f"/api/reseau/appareils/{MAC}", json={"nom": "Tablette", "lien_admin": "", "note": "salon"})
    assert r.status_code == 200
    assert executer("SELECT nom, lien_admin, note FROM appareil_reseau") == [("Tablette", "", "salon")]


@pytest.mark.parametrize("mac, corps", [
    ("pas-une-mac", {"nom": "x"}),
    (MAC, {"nom": "   "}),
    (MAC, {"nom": "x", "lien_admin": "javascript:alert(1)"}),
    (MAC, {"nom": "x", "lien_admin": "ftp://192.168.1.2/"}),
    (MAC, {"nom": "x", "lien_admin": "http://exemple/\"><script>"}),
])
def test_fiche_refusee_si_invalide(connecte, mac, corps):
    assert connecte.put(f"/api/reseau/appareils/{mac}", json=corps).status_code == 400
    assert compter("appareil_reseau") == 0


# --- Jeton kiosque --------------------------------------------------------------------------------
def test_jeton_kiosque_limite_a_l_ecran_reseau(jeton):
    texte, _ = jeton("kiosque")
    k = client_jeton(texte)
    assert k.get("/api/reseau/etat").status_code == 200
    assert k.put(f"/api/reseau/appareils/{MAC}", json={"nom": "Tablette"}).status_code == 200
    assert k.get("/api/objets").status_code == 403
    assert k.get("/api/finance/comptes").status_code == 403
    assert k.post("/api/objets", json={"nom": "x"}).status_code == 403
    assert k.post("/api/reseau/jeton-kiosque").status_code == 403
    assert k.get("/api/propositions/1").status_code == 403
    assert k.delete("/api/corbeille/1").status_code == 403
    assert compter("objet") == 0


@pytest.mark.parametrize("methode, chemin, attendu", [
    ("GET", "/api/reseau/etat", "ok"),
    ("HEAD", "/api/reseau/etat", "ok"),
    ("PUT", "/api/reseau/appareils/aa:bb:cc:dd:ee:ff", "ok"),
    ("POST", "/api/reseau/appareils/aa:bb:cc:dd:ee:ff", "refus"),
    ("DELETE", "/api/reseau/appareils/aa:bb:cc:dd:ee:ff", "refus"),
    ("POST", "/api/reseau/jeton-kiosque", "refus"),
    ("GET", "/api/resume", "refus"),
    ("GET", "/api/navi/conversations", "refus"),
    ("GET", "/api/jetons", "refus"),
])
def test_droits_kiosque_dans_le_portier(methode, chemin, attendu):
    decision, _ = acces.jeton_autorise({"id": 1, "nom": "k", "droits": "kiosque"}, methode, chemin)
    assert decision == attendu


def test_lectures_du_kiosque_hors_journal_mais_ecritures_notees(jeton):
    texte, _ = jeton("kiosque", nom="Écran")
    k = client_jeton(texte)
    k.get("/api/reseau/etat")
    k.put(f"/api/reseau/appareils/{MAC}", json={"nom": "Tablette"})
    k.get("/api/objets")
    assert lignes_journal("jeton:Écran") == [
        ("jeton:Écran", "PUT", f"/api/reseau/appareils/{MAC}", 200),
        ("jeton:Écran", "GET", "/api/objets", 403),
    ]


def test_association_reservee_a_la_session_et_revoque_l_ancien(connecte, jeton):
    r1 = connecte.post("/api/reseau/jeton-kiosque")
    assert r1.status_code == 200
    premier = r1.json()["jeton"]
    assert executer("SELECT droits FROM jeton_api WHERE revoque_le IS NULL") == [("kiosque",)]
    assert client_jeton(premier).get("/api/reseau/etat").status_code == 200
    second = connecte.post("/api/reseau/jeton-kiosque").json()["jeton"]
    assert client_jeton(premier).get("/api/reseau/etat").status_code == 401, "l'ancien écran perd l'accès"
    assert client_jeton(second).get("/api/reseau/etat").status_code == 200
    assert compter("jeton_api", "revoque_le IS NULL AND droits='kiosque'") == 1
    # Même un jeton en écriture ne peut pas créer de jeton kiosque.
    ecriture, _ = jeton("ecriture")
    assert client_jeton(ecriture).post("/api/reseau/jeton-kiosque").status_code == 403


def test_association_refusee_depuis_un_autre_site(connecte):
    r = connecte.post("/api/reseau/jeton-kiosque", headers={"Origin": "https://site-malveillant.example"})
    assert r.status_code == 403
    assert compter("jeton_api") == 0


# --- Client Freebox (réponses simulées) ------------------------------------------------------------
def test_client_freebox_session_puis_reouverture(monkeypatch):
    appels = []
    etat = {"session": "S1"}

    def appel(url, methode="GET", corps=None, entetes=None):
        appels.append((methode, url.replace("http://box", ""), (entetes or {}).get("X-Fbx-App-Auth")))
        chemin = url.replace("http://box", "")
        if chemin == "/api_version":
            return {"api_version": "16.1", "api_base_url": "/api/"}
        if chemin == "/api/v16/login/":
            return {"success": True, "result": {"challenge": "defi"}}
        if chemin == "/api/v16/login/session/":
            assert corps == {"app_id": freebox.APP_ID, "password": freebox.mot_de_passe("secret", "defi")}
            return {"success": True, "result": {"session_token": etat["session"]}}
        if chemin == "/api/v16/connection/":
            if (entetes or {}).get("X-Fbx-App-Auth") == "S1":
                return {"success": False, "error_code": "auth_required", "msg": "session expirée"}
            return {"success": True, "result": {"state": "up"}}
        raise AssertionError(chemin)

    monkeypatch.setattr(freebox, "_appel", appel)
    fb = freebox.Freebox("secret", "http://box")
    etat["session"] = "S1"
    original = fb._ouvrir_session

    def ouvrir():
        original()
        etat["session"] = "S2"           # la session suivante sera valide
    monkeypatch.setattr(fb, "_ouvrir_session", ouvrir)
    assert fb.lire("connection/") == {"state": "up"}
    assert [a[1] for a in appels].count("/api/v16/login/session/") == 2, "session rouverte une fois"


def test_client_freebox_erreur_de_droits(monkeypatch):
    def appel(url, methode="GET", corps=None, entetes=None):
        if url.endswith("/api_version"):
            return {"api_version": "8.0"}
        if url.endswith("/login/"):
            return {"success": True, "result": {"challenge": "c"}}
        if url.endswith("/login/session/"):
            return {"success": True, "result": {"session_token": "S"}}
        return {"success": False, "error_code": "insufficient_rights", "msg": "non"}
    monkeypatch.setattr(freebox, "_appel", appel)
    with pytest.raises(freebox.FreeboxErreur) as e:
        freebox.Freebox("t", "http://box").lire("system/")
    assert e.value.code == "insufficient_rights"


def test_mot_de_passe_de_session():
    # hmac-sha1("key", "The quick brown fox jumps over the lazy dog") : vecteur de test connu.
    assert freebox.mot_de_passe("key", "The quick brown fox jumps over the lazy dog") == \
        "de7c9b85b8b78aa6bc8a7a36f70a90701c9db4d9"


def test_mac_normalisee():
    assert reseau.normaliser_mac("00-00-5E-00-53-01") == MAC
    assert reseau.normaliser_mac("02:00:66:77:fe") is None
    assert reseau.normaliser_mac(None) is None
