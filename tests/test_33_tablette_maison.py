"""Lot 56 — météo, courses, batterie et alertes TrueNAS sur la tablette. La tablette est à portée de tous :
son jeton n'ouvre que le strict nécessaire (tablette.py), jamais les modules entiers.
"""
import datetime
import json
import os
import re

import pytest

import acces
import meteo
import tablette
import truenas
from conftest import client_jeton, compter, executer, lignes_journal

STATIQUE = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")


@pytest.fixture
def kiosque(jeton):
    return client_jeton(jeton("kiosque", nom="Écran")[0])


# --- Droits ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("methode, chemin, attendu", [
    ("GET", "/api/reseau/meteo", "ok"), ("GET", "/api/reseau/courses", "ok"),
    ("POST", "/api/reseau/courses", "ok"), ("PUT", "/api/reseau/courses/3", "ok"),
    ("DELETE", "/api/reseau/courses/3", "refus"), ("PATCH", "/api/reseau/courses/3", "refus"),
    ("POST", "/api/reseau/courses/terminer", "refus"), ("POST", "/api/reseau/courses/", "refus"),
    ("GET", "/api/meteo", "refus"), ("PUT", "/api/meteo/reglages", "refus"),
    ("GET", "/api/courses", "refus"), ("POST", "/api/courses", "refus"), ("PATCH", "/api/courses/3", "refus"),
    ("DELETE", "/api/courses/3", "refus"), ("POST", "/api/courses/terminer", "refus"), ("GET", "/api/stock", "refus"),
])
def test_la_tablette_n_a_que_le_strict_necessaire(methode, chemin, attendu):
    assert acces.jeton_autorise({"id": 1, "nom": "k", "droits": "kiosque"}, methode, chemin)[0] == attendu


def test_rien_sans_jeton(client):
    assert client.get("/api/reseau/meteo").status_code == 401 and client.get("/api/reseau/courses").status_code == 401
    assert client.post("/api/reseau/courses", json={"nom": "Lait"}).status_code == 401


# --- Courses --------------------------------------------------------------------------------------
def test_ajouter_et_cocher_depuis_la_tablette(kiosque, connecte):
    a = kiosque.post("/api/reseau/courses", json={"nom": "  Lait   entier "}).json()
    assert a["nom"] == "Lait entier" and a["deja"] is False and a["coche"] is False
    assert kiosque.put(f"/api/reseau/courses/{a['id']}", json={"coche": True}).json()["coche"] is True
    hub = connecte.get("/api/courses").json()
    assert [(x["nom"], x["coche"]) for x in hub["articles"]] == [("Lait entier", True)] and hub["nb_restants"] == 0
    assert kiosque.put(f"/api/reseau/courses/{a['id']}", json={"coche": False}).json()["coche"] is False
    assert [l[1] for l in lignes_journal("jeton:Écran")] == ["POST", "PUT", "PUT"], "les écritures de la tablette sont notées"


def test_un_envoi_refait_ne_fait_pas_de_doublon(kiosque):
    kiosque.post("/api/reseau/courses", json={"nom": "Œufs"})
    assert kiosque.post("/api/reseau/courses", json={"nom": "œufs "}).json()["deja"] is True
    assert compter("courses_article") == 1
    executer("UPDATE courses_article SET coche=true", lire=False)          # déjà pris : on peut en redemander
    assert kiosque.post("/api/reseau/courses", json={"nom": "Œufs"}).json()["deja"] is False


def test_cocher_ne_change_rien_d_autre(kiosque):
    i = kiosque.post("/api/reseau/courses", json={"nom": "Pain", "quantite": 3, "source": "x"}).json()["id"]
    assert kiosque.put(f"/api/reseau/courses/{i}", json={"coche": True, "nom": "Autre", "quantite": 9}).status_code == 200
    assert executer("SELECT nom, quantite, coche FROM courses_article") == [("Pain", None, True)]
    for corps in ({}, {"nom": "Autre"}, {"coche": "oui"}, {"coche": 1}):
        assert kiosque.put(f"/api/reseau/courses/{i}", json=corps).status_code == 400
    assert kiosque.put("/api/reseau/courses/999999", json={"coche": True}).status_code == 404


@pytest.mark.parametrize("nom", ["", "   ", None, 12, ["a"]])
def test_article_sans_nom_refuse(kiosque, nom):
    assert kiosque.post("/api/reseau/courses", json={"nom": nom}).status_code == 400
    assert compter("courses_article") == 0


def test_liste_bornee_et_sans_detail(kiosque, monkeypatch):
    executer("INSERT INTO courses_article (nom, note, source) VALUES ('Riz', 'pour : Risotto', 'recette:1')", lire=False)
    assert set(kiosque.get("/api/reseau/courses").json()["articles"][0]) == {"id", "nom", "quantite", "unite", "coche"}
    monkeypatch.setattr(tablette, "ARTICLES_MAX", 1)
    assert kiosque.post("/api/reseau/courses", json={"nom": "Sel"}).status_code == 409


# --- Météo ----------------------------------------------------------------------------------------
def prevision():
    auj = datetime.date.today()
    jours = [(auj + datetime.timedelta(days=k)).isoformat() for k in range(2)]
    d = {"hourly": {c: [10] * 48 for c in meteo.HORAIRE.split(",")}, "daily": {c: [3, 61] for c in meteo.QUOTIDIEN.split(",")}}
    d["hourly"]["time"] = [f"{j}T{h:02d}:00" for j in jours for h in range(24)]
    d["hourly"]["weather_code"] = [2] * 48
    d["daily"].update(time=jours, sunrise=[j + "T08:10" for j in jours], sunset=[j + "T17:10" for j in jours])
    return d


def test_meteo_du_jour_sans_les_seances(kiosque, monkeypatch):
    executer("INSERT INTO meteo_cache (cle, donnees) VALUES (%s,%s::jsonb)", (meteo._cle(48.86, 2.35), json.dumps(prevision())), lire=False)
    monkeypatch.setattr(meteo, "_open_meteo", lambda lat, lon: pytest.fail("prévision déjà en mémoire"))
    monkeypatch.setattr(meteo, "seances_a_venir", lambda *a, **k: pytest.fail("l'agenda ne sort pas sur la tablette"))
    d = kiosque.get("/api/reseau/meteo").json()
    assert set(d) == {"lieu", "lu_le", "ancienne", "maintenant", "aujourd_hui", "demain"}
    assert d["lieu"] == "Paris" and d["maintenant"]["libelle"] == "Partiellement nuageux"
    assert d["aujourd_hui"]["libelle"] == "Couvert" and d["demain"]["libelle"] == "Pluie faible"


def test_meteo_injoignable_dite_sans_planter(kiosque, monkeypatch):
    def panne(lat, lon):
        raise OSError("pas de réseau")
    monkeypatch.setattr(meteo, "_open_meteo", panne)
    assert kiosque.get("/api/reseau/meteo").status_code == 502


# --- TrueNAS et batterie --------------------------------------------------------------------------
def test_texte_des_alertes_sans_balises():
    a = truenas.alertes_truenas([{"level": "CRITICAL", "formatted": "Pool boot-pool state is DEGRADED:<br>Disk <b>sdb</b> &amp; co"}])
    assert a["graves"] == ["Pool boot-pool state is DEGRADED: Disk sdb & co"]


def js_tablette():
    with open(os.path.join(STATIQUE, "tablette", "tablette.js"), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("texte, attendu", [
    ("Boot pool status is DEGRADED: One or more devices has experienced an unrecoverable error.", True),   # vrai texte de TrueNAS
    ("Pool boot-pool state is DEGRADED: x", True), ("Pool freenas-boot state is ONLINE: x", True),
    ("Pool DATA state is DEGRADED: x", False), ("Device rebooted, pool DATA scrubbed", False),
])
def test_disque_systeme_reconnu_dans_l_alerte(texte, attendu):
    """Lot 57 : « aucune alerte » en vert s'affichait juste au-dessus de l'alerte du disque système."""
    motif, options = re.search(r"POOL_SYSTEME = /(.+)/(\w*);", js_tablette()).groups()
    assert bool(re.search(motif, texte, re.I if "i" in options else 0)) is attendu


def test_aucune_alerte_seulement_s_il_n_y_en_a_aucune():
    assert 'graves.length ? "voir l\'alerte" : "aucune alerte"' in js_tablette()


# --- Nouvelle version de la page (lot 57) ---------------------------------------------------------
def test_version_de_la_page_suit_les_fichiers(kiosque, monkeypatch, tmp_path):
    import reseau
    for f in tablette.FICHIERS:
        (tmp_path / f).write_text("un")
    monkeypatch.setattr(tablette, "DOSSIER", str(tmp_path))
    v1 = tablette.version_page()
    assert tablette.version_page() == v1
    (tmp_path / "tablette.js").write_text("deux")
    v2 = tablette.version_page()
    assert v2["empreinte"] != v1["empreinte"] and v2["demarre"] == v1["demarre"]
    reseau.oublier_cache()
    assert kiosque.get("/api/reseau/etat").json()["page"] == v2
    (tmp_path / "tablette.js").unlink()                       # fichier en cours de copie : l'écran continue
    reseau.oublier_cache()
    assert kiosque.get("/api/reseau/etat").json()["page"] is None
    reseau.oublier_cache()


def test_rechargement_jamais_pendant_une_saisie():
    js = js_tablette()
    assert js.count("location.reload()") == 1
    suivre = js[js.index("function suivreVersion("):js.index("location.reload()")]
    assert "coursesEnvois || saisieEnCours()" in suivre and "versionOuverte = v; return;" in suivre


def test_batterie_lue_seulement_sur_l_ecran_associe():
    js = js_tablette()
    assert "if (!jeton || !batterie)" in js and "jeton && batterie && !batterie.charge" in js
    assert "fully." not in js, "l'interface JavaScript de Fully ouvre les fichiers de la tablette à toute page"
