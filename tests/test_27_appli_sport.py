"""test_27_appli_sport.py — lot 47 : séances de natation refusées à tort, et erreurs d'import visibles.

Les fichiers .fit sont fabriqués par le test (SDK FIT officiel) ; le service est simulé, rien ne sort.
"""
import datetime
import io

import pytest
from garmin_fit_sdk import Encoder, Profile

import sport_fit
import appli_sport
import appli_wahoo
from conftest import executer

NUM = Profile["mesg_num"]
DEBUT = datetime.datetime(2026, 12, 20, 11, 0, tzinfo=datetime.timezone.utc)


def sec(n):
    return DEBUT + datetime.timedelta(seconds=n)


def fabriquer(sous_sport="lap_swimming", resume=True, duree=1800.0, mesures=0, distance=False,
              longueurs=0, repos=False, bassin=None):
    e = Encoder()
    e.on_mesg(NUM["FILE_ID"], {"type": "activity", "manufacturer": "wahoo_fitness", "product": 0,
                               "time_created": DEBUT, "serial_number": 1})
    for i in range(mesures):
        r = {"timestamp": sec(i), "heart_rate": 120}
        if distance:
            r["distance"] = float(i)
        e.on_mesg(NUM["RECORD"], r)
    for i in range(longueurs):
        m = {"timestamp": sec(30 * i + 30), "start_time": sec(30 * i), "total_timer_time": 30.0,
             "total_elapsed_time": 30.0, "length_type": "idle" if repos else "active"}
        if not repos:
            m.update(total_strokes=18, swim_stroke="freestyle")
        e.on_mesg(NUM["LENGTH"], m)
    if resume:
        m = {"timestamp": sec(1800), "start_time": DEBUT, "sport": "swimming", "sub_sport": sous_sport}
        if duree is not None:
            m.update(total_timer_time=duree, total_elapsed_time=duree)
        if bassin:
            m["pool_length"] = bassin
        e.on_mesg(NUM["SESSION"], m)
    return bytes(e.close())


@pytest.mark.parametrize("options, duree", [
    ({"sous_sport": "generic"}, 1800),                              # « natation » sans « piscine », aucune mesure
    ({"sous_sport": "generic", "mesures": 600}, 1800),              # idem avec la FC : était importée avec 0 m
    ({"sous_sport": "open_water"}, 1800),
    ({"longueurs": 3, "repos": True, "bassin": 25.0}, 1800),        # que des longueurs de repos
    ({"duree": 0.0, "mesures": 600}, 599),                          # durée à zéro : écart entre les mesures
    ({"duree": None}, 1800),                                        # ni durée ni mesure : début et fin du résumé
])
def test_natation_sans_longueurs_importee_distance_a_saisir(options, duree):
    infos, r, _ = sport_fit.analyser_fit(fabriquer(**options))
    assert infos["sport"] == "natation" and infos["debut"] == DEBUT.isoformat()
    assert r["sans_longueurs"] and r["distance_a_saisir"] and r["duree_mouvement_s"] == duree


def test_longueurs_lues_meme_sans_la_mention_piscine():
    infos, r, _ = sport_fit.analyser_fit(fabriquer(sous_sport="generic", longueurs=40, bassin=25.0))
    assert infos["sport"] == "natation" and r["distance_m"] == 1000 and r["nb_longueurs"] == 40
    infos, r, _ = sport_fit.analyser_fit(fabriquer(resume=False, longueurs=40))
    assert infos["sport"] == "natation" and r["nb_longueurs"] == 40


def test_eau_libre_avec_distance_inchangee():
    _, r, _ = sport_fit.analyser_fit(fabriquer(sous_sport="open_water", mesures=600, distance=True))
    assert not r.get("sans_longueurs") and r["distance_m"] == 599


@pytest.fixture
def service_simule(monkeypatch):
    """Compte connecté ; « fichiers » associe chaque séance à son .fit, « liste » est ce que le service annonce."""
    faux = {"liste": [], "fichiers": {}}
    executer("INSERT INTO appli_sport_compte (id, access_token, expire_le) VALUES (1, 'x', now() + interval '1 day')",
             lire=False)

    def http(methode, url, donnees=None, jeton=None, timeout=30):
        if "/v1/workouts?" in url:
            return {"workouts": [{"id": i, "name": "Natation", "starts": DEBUT.isoformat()} for i in faux["liste"]]}
        return {"workout_summary": {"file": {"url": "https://wahoo.test/" + url.rsplit("/", 1)[1]}}}

    monkeypatch.setattr(appli_wahoo, "_http", http)
    monkeypatch.setattr(appli_sport.urllib.request, "urlopen",
                        lambda req, timeout=0: io.BytesIO(faux["fichiers"][int(req.full_url.rsplit("/", 1)[1])]))
    return faux


def test_seance_refusee_expliquee_puis_reprise(service_simule, connecte):
    service_simule.update(liste=[7], fichiers={7: b"pas un fit"})
    assert connecte.post("/api/appli-sport/sync").json()["erreurs"] == 1
    s = connecte.get("/api/appli-sport/status").json()
    assert s["en_erreur"] == 1 and "FIT valide" in s["refusees"][0]["message"] and s["refusees"][0]["nom"] == "Natation"

    # Sortie de la liste des 10 dernières : la synchro automatique la laisse, le bouton la reprend.
    service_simule.update(liste=[], fichiers={7: fabriquer(sous_sport="generic")})
    assert appli_sport.synchroniser()["importees"] == []
    assert connecte.post("/api/appli-sport/sync").json()["importees"] == ["Natation"]
    s = connecte.get("/api/appli-sport/status").json()
    assert s["en_erreur"] == 0 and s["refusees"] == [] and s["importees"] == 1
