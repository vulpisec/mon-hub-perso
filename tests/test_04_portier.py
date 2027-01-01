"""2. Securite — portier (auth.portier)."""
import pytest

import auth
from conftest import ORIGINE, compter, executer

PUBLICS_ATTENDUS = {
    "/login", "/login.js", "/favicon.svg",
    "/api/auth/status", "/api/auth/setup", "/api/auth/login", "/api/auth/logout",
    "/api/auth/attente", "/api/auth/attente/telephone", "/api/auth/attente/papier",      # lot 69
    "/m/manifest.webmanifest", "/m/sw.js",
    "/m/icone-192.png", "/m/icone-512.png", "/m/icone-masquable-512.png", "/m/icone-apple-180.png",
    # Lot 30 : écran réseau de la tablette (page fixe, sans donnée ; les données demandent un jeton kiosque).
    "/tablette/", "/tablette/tablette.js", "/tablette/tablette.css",
    # Habillage de la connexion et de la tablette : polices, fond, personnage.
    "/fonts/ile/roboto-latin-wght-normal.woff2", "/fonts/ile/roboto-latin-ext-wght-normal.woff2",
    "/fonts/ile/jetbrains-mono-latin-wght-normal.woff2", "/fonds/courbes.webp", "/hermes.png",
}
PUBLICS_LISIBLES = sorted(p for p in PUBLICS_ATTENDUS if p == "/api/auth/status" or not p.startswith("/api/auth/"))


# --- Sans session ni jeton ------------------------------------------------------------
def test_api_sans_session_401(client):
    assert client.get("/api/objets").status_code == 401
    assert client.post("/api/objets", json={"nom": "x"}).status_code == 401
    assert compter("objet") == 0


def test_page_sans_session_renvoie_vers_login(client):
    for chemin in ("/", "/index.html"):
        r = client.get(chemin)
        assert r.status_code == 302 and r.headers["location"] == "/login", chemin


def test_appli_telephone_sans_session_revient_sur_m(client):
    r = client.get("/m/")
    assert r.status_code == 302 and r.headers["location"] == "/login?suite=/m/"
    r = client.get("/m/index.html")
    assert r.status_code == 302 and r.headers["location"] == "/login?suite=/m/"


def test_liste_des_chemins_publics_inchangee():
    """« eux seuls » : ajouter un chemin public doit etre un choix conscient (et ce test mis a jour)."""
    assert auth.CHEMINS_PUBLICS == PUBLICS_ATTENDUS


@pytest.mark.parametrize("chemin", PUBLICS_LISIBLES)
def test_chemins_publics_accessibles_sans_session(client, chemin):
    r = client.get(chemin)
    assert r.status_code == 200, f"{chemin} : {r.status_code}"


# --- Origine des ecritures -----------------------------------------------------------------
def test_ecriture_avec_origine_etrangere_refusee(connecte):
    r = connecte.post("/api/objets", json={"nom": "Piège"}, headers={"Origin": "https://site-malveillant.example"})
    assert r.status_code == 403
    assert compter("objet") == 0
    assert executer("SELECT statut FROM journal_action WHERE acteur='origine refusee'") == [(403,)]


def test_ecriture_avec_origine_null_refusee(connecte):
    r = connecte.post("/api/objets", json={"nom": "Piège"}, headers={"Origin": "null"})
    assert r.status_code == 403
    assert compter("objet") == 0


def test_ecriture_sans_origine_acceptee(connecte):
    assert connecte.post("/api/objets", json={"nom": "Programme"}).status_code == 200
    assert compter("objet") == 1


def test_ecriture_depuis_le_hub_acceptee(connecte):
    assert connecte.post("/api/objets", json={"nom": "Page du hub"}, headers={"Origin": ORIGINE}).status_code == 200


def test_connexion_depuis_un_autre_site_refusee(client, mdp):
    r = client.post("/api/auth/login", json={"mot_de_passe": mdp}, headers={"Origin": "https://site-malveillant.example"})
    assert r.status_code == 403
    assert compter("session") == 0


# --- Cle interne de rejeu --------------------------------------------------------------------
@pytest.mark.parametrize("entetes", [{"hub_rejeu": "moi"}, {"hub-rejeu": "moi"}, {"X-Hub-Rejeu": "moi"}])
def test_cle_de_rejeu_impossible_depuis_le_reseau(client, entetes):
    """« hub_rejeu » n'existe que dans le scope interne : ni un en-tete ni un parametre ne l'imitent."""
    assert client.post("/api/objets", json={"nom": "x"}, headers=entetes).status_code == 401
    assert client.post("/api/objets?hub_rejeu=moi", json={"nom": "x"}).status_code == 401
    assert compter("objet") == 0
