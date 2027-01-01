"""test_28_navi_seule.py — lot 48 : Navi travaille seule (séances selon la météo, séance de la veille, garde-fous).

L'heure est fixée au mercredi 23/12/2026, 9 h ; la météo est fabriquée par le test. Rien ne sort."""
import datetime
import json
import os

import pytest

import alertes
import debrief
import meteo
import navi
import navi_agent
import navi_pause
import navi_seule
import obsidian
import plan_sport
import recap
import veille
from conftest import compter, executer, lignes_journal

MAINTENANT = datetime.datetime(2026, 12, 23, 9, 0)
MER, JEU, VEN, SAM, DIM = (datetime.date(2026, 12, d) for d in (23, 24, 25, 26, 27))


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(navi, "_aujourd_hui", lambda: MER)
    monkeypatch.setattr(navi_seule, "_maintenant", lambda: MAINTENANT)
    reprendre()


def reprendre(suspendu="non"):
    """Au départ le sport est suspendu : les tests le relancent, comme l'utilisateur avec le bouton."""
    debrief._ecrire_reglage(navi_pause.CLE_SPORT, suspendu)


@pytest.fixture
def notifs(monkeypatch):
    liste = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, *a, **k: liste.append((titre, texte)) or (True, "HTTP 200"))
    return liste


@pytest.fixture
def ciel(monkeypatch):
    """Prévision de 8 jours, douce et sèche ; ciel(jour, de, a, cle=valeur) l'abîme sur ces heures."""
    heures = [datetime.datetime.combine(MER, datetime.time()) + datetime.timedelta(hours=k) for k in range(24 * 8)]
    n = len(heures)
    h = {"time": [x.strftime("%Y-%m-%dT%H:%M") for x in heures], "temperature_2m": [12] * n, "apparent_temperature": [10] * n,
         "precipitation_probability": [5] * n, "precipitation": [0.0] * n, "weather_code": [1] * n,
         "wind_speed_10m": [10] * n, "wind_gusts_10m": [15] * n}
    jours = [MER + datetime.timedelta(days=k) for k in range(8)]
    d = {"hourly": h, "daily": {"time": [j.isoformat() for j in jours], "sunrise": [f"{j}T08:10" for j in jours],
                                "sunset": [f"{j}T17:10" for j in jours]}}
    monkeypatch.setattr(meteo, "_open_meteo", lambda lat, lon: d)

    def abimer(jour, de=0, a=24, **valeurs):
        executer("DELETE FROM meteo_cache", lire=False)
        valeurs = valeurs or {"precipitation_probability": 90, "precipitation": 2.0, "weather_code": 63}
        for i, x in enumerate(heures):
            if x.date() == jour and de <= x.hour < a:
                for cle, v in valeurs.items():
                    h[cle][i] = v
    return abimer


def calendrier(nom, type_="local"):
    r = executer("SELECT id FROM calendrier WHERE nom=%s", (nom,))
    return r[0][0] if r else executer("INSERT INTO calendrier (nom, couleur, type) VALUES (%s, '#123456', %s) RETURNING id", (nom, type_))[0][0]


def seance(titre="Run", jour=SAM, heure="10:00", cal="Sport", lieu=None):
    return executer("INSERT INTO evenement (titre, jour, heure, lieu, calendrier_id) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (titre, jour, heure, lieu, calendrier(cal)))[0][0]


def place(eid):
    j, h, lieu = executer("SELECT jour, heure, lieu FROM evenement WHERE id=%s", (eid,))[0]
    return j, h.strftime("%H:%M") if h else None, lieu


def faite(sport="course", jour=MER, minutes=40, km=6.5, fc=130, type_="endurance"):
    debut = datetime.datetime.combine(jour, datetime.time(7, 0), tzinfo=navi.FUSEAU)
    r = {"distance_m": km * 1000, "duree_mouvement_s": minutes * 60, "duree_chrono_s": minutes * 60, "fc_moy": fc,
         "hist_fc": {str(fc): minutes * 60}}
    n = compter("fit_seance")
    executer("INSERT INTO fit_seance (nom_fichier, sha256, sport, debut, resume, type_seance, version_calcul) VALUES (%s,%s,%s,%s,%s::jsonb,%s,99)",
             (f"t{n}.fit", f"e{n}", sport, debut, json.dumps(r), type_), lire=False)


# ---------------------------------------------------------------------------
# Météo : changer, proposer, laisser
# ---------------------------------------------------------------------------
def test_a_plus_de_24_h_la_seance_est_deplacee_le_meme_jour_et_annoncee(ciel, notifs):
    eid = seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    faits = navi_seule.verifier_meteo()
    assert place(eid) == (SAM, "13:00", None)                       # premier créneau sec le plus proche
    assert len(faits) == 1 and faits[0]["direct"]
    titre, texte = notifs[0]
    assert "course" in titre and "26/12 à 10:00" in texte and "26/12 à 13:00" in texte and "pluie probable (90 %)" in texte
    assert ("navi", "PATCH", f"/api/agenda/{eid}", 200) in lignes_journal("navi")
    assert compter("proposition") == 0


def test_beau_temps_rien_ne_bouge(ciel, notifs):
    ciel(DIM)
    eid = seance("Run", SAM)
    assert navi_seule.verifier_meteo() == [] and place(eid)[1] == "10:00" and not notifs


@pytest.mark.parametrize("valeurs, bouge", [
    ({"weather_code": 95}, True), ({"wind_gusts_10m": 70}, True), ({"apparent_temperature": 33}, True),
    ({"apparent_temperature": -3}, True), ({"weather_code": 66}, True),
    ({"apparent_temperature": 3}, False),                                              # frais : un conseil, pas un changement
    ({"precipitation_probability": 90, "precipitation": 0.1}, False)])                 # trois gouttes
def test_ce_qui_justifie_un_changement(ciel, notifs, valeurs, bouge):
    eid = seance("Run", SAM)
    ciel(SAM, 9, 12, **valeurs)
    navi_seule.verifier_meteo()
    assert (place(eid)[1] != "10:00") is bouge


def test_a_24_h_ou_moins_seulement_une_proposition(ciel, notifs, connecte, monkeypatch):
    monkeypatch.setattr(navi_seule, "_maintenant", lambda: datetime.datetime(2026, 12, 25, 11, 0))
    eid = seance("Run", SAM, "10:00")                               # dans 23 h
    ciel(SAM, 8, 13)
    assert not navi_seule.verifier_meteo()[0]["direct"]
    assert place(eid) == (SAM, "10:00", None)
    pid = connecte.get("/api/propositions").json()["en_attente"][0]["id"]
    assert navi_seule.verifier_meteo() == []                        # pas une seconde proposition l'heure d'après
    assert connecte.post(f"/api/propositions/{pid}/accepter").json()["ok"]
    assert place(eid) == (SAM, "13:00", None)
    assert connecte.get("/api/navi/seule").json()["historique"][0]["etat"] == "acceptée"


@pytest.fixture
def vendredi(monkeypatch):
    monkeypatch.setattr(navi_seule, "_maintenant", lambda: datetime.datetime(2026, 12, 25, 11, 0))


def test_les_trajets_de_semaine_ne_bougent_pas(ciel, notifs):
    ids = [seance("Run", VEN, "18:30"), seance("Bike", VEN, "08:15")]
    ciel(VEN)
    assert navi_seule.verifier_meteo() == [] and [place(i)[1] for i in ids] == ["18:30", "08:15"] and not notifs


def test_le_code_refuse_un_changement_direct_a_moins_de_24_h(ciel):
    eid = seance("Run", JEU, "08:00")
    s = navi_seule._seances(JEU, JEU)[0]
    with pytest.raises(ValueError):
        navi_seule.deplacer(s, {"jour": SAM.isoformat(), "heure": "10:00", "lieu": None}, "pluie")
    assert place(eid)[0] == JEU


def test_seul_le_calendrier_sport_du_hub_peut_bouger(ciel, notifs):
    """Même titre, même heure, même pluie : perso et travail ne bougent pas ; ni une compétition, ni une séance répétée."""
    ciel(SAM)
    ailleurs = [seance("Run", SAM, "10:00", cal) for cal in ("Perso", "Travail")]
    course = seance("Trail de Noël", SAM, "10:00")
    repetee = seance("Run", SAM, "10:00")
    executer("UPDATE evenement SET recurrence='hebdomadaire' WHERE id=%s", (repetee,), lire=False)
    navi_seule.verifier_meteo()
    assert {place(e) for e in ailleurs + [course, repetee]} == {(SAM, "10:00", None)}
    # Même en forçant l'écriture, la requête elle-même refuse les autres calendriers.
    s = {"id": ailleurs[0], "titre": "Run", "sport": "course", "jour": SAM, "heure": "10:00", "lieu": None, "minutes": 60}
    assert navi_seule.deplacer(s, {"jour": DIM.isoformat(), "heure": "10:00", "lieu": None}, "pluie") is None
    assert place(ailleurs[0])[0] == SAM and compter("navi_action") == 0


def test_l_autre_jour_du_week_end_s_il_est_libre(ciel, notifs):
    eid = seance("Run", DIM, "10:00")
    ciel(DIM)
    navi_seule.verifier_meteo()
    assert place(eid) == (SAM, "10:00", None)


@pytest.mark.parametrize("titre, cal", [("Anniversaire", "Perso"), ("Bike", "Sport")])
def test_l_autre_jour_est_pris(ciel, notifs, titre, cal):
    eid = seance("Run", DIM, "10:00")
    ciel(DIM)
    seance(titre, SAM, None, cal)
    assert navi_seule.verifier_meteo() == [] and place(eid)[0] == DIM


def test_un_autre_evenement_bloque_le_creneau(ciel, notifs):
    eid = seance("Run", SAM, "10:00")
    seance("Café", SAM, "13:00", "Perso")
    ciel(SAM, 8, 13)
    navi_seule.verifier_meteo()
    assert place(eid) == (SAM, "15:00", None)                       # 13:00 à 14:00 pris, plus 30 min de marge ; fini avant la nuit


def test_velo_sans_bon_creneau_sur_home_trainer(ciel, notifs, monkeypatch):
    eid = seance("Bike", SAM, "10:00")
    debrief._ecrire_reglage(navi_seule.CLE_REGLAGE, '{"home_trainer": true}')
    for k in range(8):
        ciel(MER + datetime.timedelta(days=k))
    monkeypatch.setattr(meteo, "geocoder", lambda *a: pytest.fail("« Home trainer » ne doit pas être cherché sur Internet"))
    navi_seule.verifier_meteo()
    assert place(eid) == (SAM, "10:00", "Home trainer")
    assert navi_seule.verifier_meteo() == []
    assert meteo.interieur("Home trainer") and not meteo.interieur("Le Bourget-du-Lac")


def test_course_sans_bon_creneau_reste_en_place(ciel, notifs):
    eid = seance("Run", SAM, "10:00")
    for k in range(8):
        ciel(MER + datetime.timedelta(days=k))
    assert navi_seule.verifier_meteo() == [] and place(eid) == (SAM, "10:00", None) and not notifs


def test_proposition_retiree_quand_le_beau_temps_revient(ciel, notifs, connecte, vendredi):
    seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    navi_seule.verifier_meteo()
    ciel(SAM, 8, 13, precipitation_probability=5, precipitation=0.0, weather_code=1)
    navi_seule.verifier_meteo()
    assert connecte.get("/api/propositions").json()["en_attente"] == []
    assert "météo est redevenue bonne" in connecte.get("/api/navi/seule").json()["historique"][0]["raison"]


def test_proposition_refusee_navi_n_insiste_pas(ciel, notifs, connecte, vendredi):
    seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    navi_seule.verifier_meteo()
    pid = connecte.get("/api/propositions").json()["en_attente"][0]["id"]
    connecte.post(f"/api/propositions/{pid}/refuser")
    assert navi_seule.verifier_meteo() == [] and compter("proposition") == 1


def test_un_seul_changement_direct_par_seance(ciel, notifs):
    eid = seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    navi_seule.verifier_meteo()
    ciel(SAM)
    faits = navi_seule.verifier_meteo()
    assert place(eid) == (SAM, "13:00", None) and [f["direct"] for f in faits] == [False]


# ---------------------------------------------------------------------------
# Retour en arrière
# ---------------------------------------------------------------------------
def test_annuler_remet_la_seance_et_navi_n_y_touche_plus(ciel, notifs, connecte):
    eid = seance("Bike", SAM, "10:00", lieu="Annecy")
    executer("INSERT INTO meteo_lieu (texte, latitude, longitude, trouve) VALUES ('annecy', 45.9, 6.13, true)", lire=False)
    ciel(SAM, 8, 12)
    navi_seule.verifier_meteo()
    assert place(eid)[1] != "10:00" and place(eid)[2] == "Annecy"
    a = connecte.get("/api/navi/seule").json()["historique"][0]
    assert a["annulable"]
    r = connecte.post(f"/api/navi/seule/actions/{a['id']}/annuler")
    assert r.status_code == 200 and r.json()["historique"][0]["etat"] == "annulé"
    assert place(eid) == (SAM, "10:00", "Annecy")
    assert connecte.post(f"/api/navi/seule/actions/{a['id']}/annuler").status_code == 409
    assert navi_seule.verifier_meteo() == [] and place(eid) == (SAM, "10:00", "Annecy")


def test_annuler_n_ecrase_pas_ce_que_l_utilisateur_a_change_depuis(ciel, notifs, connecte):
    eid = seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    navi_seule.verifier_meteo()
    connecte.patch(f"/api/agenda/{eid}", json={"heure": "16:00"})
    aid = connecte.get("/api/navi/seule").json()["historique"][0]["id"]
    assert connecte.post(f"/api/navi/seule/actions/{aid}/annuler").status_code == 409
    assert place(eid)[1] == "16:00"


def test_le_debrief_suit_la_seance_deplacee(ciel, notifs):
    """Sans cela, le débrief du soir proposerait d'annuler la séance déplacée et de la recréer à l'ancienne date."""
    p = debrief.plan()
    for c in p["creneaux"]:
        seance(c["titre"], c["jour"], c["heure"])
    assert debrief._ecarts(debrief.plan()) == ([], [])
    c = next(c for c in p["creneaux"] if c["jour"] == DIM)
    s = next(x for x in navi_seule._seances(DIM, DIM))
    assert navi_seule.deplacer(s, {"jour": VEN.isoformat(), "heure": "18:30", "lieu": None}, "pluie")
    p = debrief.plan()
    assert debrief._ecarts(p) == ([], [])
    assert (VEN, "18:30", c["titre"]) in {(x["jour"], x["heure"], x["titre"]) for x in p["creneaux"]}


# ---------------------------------------------------------------------------
# Séance de la veille et garde-fous de charge
# ---------------------------------------------------------------------------
def test_seance_complete_tout_y_est(ciel, notifs):
    seance("Run", JEU, "18:30")
    executer("INSERT INTO reglage (cle, valeur) VALUES ('sport_fc_max', '190'), ('sport_fc_repos', '50')", lire=False)
    for k in range(1, 5):
        faite(jour=MER - datetime.timedelta(days=7 * k), minutes=50, km=8)
    r = navi_seule.envoyer_veille()
    titre, texte = notifs[0]
    assert len(notifs) == len(r) == 1 and len(texte) <= 1000
    assert titre.startswith("Demain 18:30 · Course, ") and titre.endswith(" min")
    for bout in ("📍 Paris", "°C", "Échauffement", "Séance", "Retour au calme", "Pourquoi", "plafond 145 bpm", "134 et 145 bpm"):
        assert bout in texte, bout
    with open(os.path.join(obsidian.COFFRE, "Navi", "Journal", "Journal - 2026-12-23.md"), encoding="utf-8") as f:
        journal = f.read()
    assert "## Séance de demain" in journal and "Retour au calme" in journal


def test_natation_sans_frequence_cardiaque_et_sans_meteo(notifs, monkeypatch):
    monkeypatch.setattr(meteo, "_open_meteo", lambda *a: pytest.fail("la piscine n'a pas besoin de météo"))
    seance("Swim", JEU, "12:30")
    t = navi_seule.seances_de_demain()[0]["texte"]
    assert "bpm" not in t and "la FC est fausse sous l'eau" in t and "100 m souples (total" in t


def test_seance_dure_a_velo_puis_facile_apres_une_nuit_en_rouge(ciel, monkeypatch):
    seance("Bike", JEU, "18:30")
    executer("INSERT INTO reglage (cle, valeur) VALUES ('sport_ftp', '200')", lire=False)
    s = navi_seule.seances_de_demain()[0]
    assert s["dure"] and "190 à 210 W" in s["texte"] and "DURE" in s["texte"]
    monkeypatch.setattr(recap, "voyants_nuit", lambda jour: (2, ["a", "b"]))
    s = navi_seule.seances_de_demain()[0]
    assert not s["dure"] and "112 à 150 W" in s["texte"] and "nuit en rouge" in s["texte"]


def test_pas_de_seance_dure_le_lendemain_d_une_dure(ciel):
    seance("Bike", JEU, "18:30")
    faite("velo", MER, 60, 25, type_="fractionné")
    assert not navi_seule.seances_de_demain()[0]["dure"]


def test_toutes_les_durees_tiennent_dans_une_notification(ciel):
    params = {"fc_max": 190, "fc_repos": 50, "ftp": 220}
    for sport, base in navi_seule.DUREES.items():
        for minutes in range(20, max(base) + 1, 5):
            for dure in {False, sport == "velo" and minutes >= 40}:
                blocs = navi_seule._CORPS[sport](minutes, params, dure, False)
                assert sum(len(x) + 3 for b in blocs for x in b) < 620, (sport, minutes, dure)
                assert not any("-" in x.split(" ")[0] or " 0 min" in x for b in blocs for x in b), blocs


def test_en_panne_de_modele_la_seance_part_quand_meme(ciel, notifs, monkeypatch):
    seance("Run", JEU, "18:30")
    monkeypatch.setattr(navi_agent, "ecrire_seule", lambda *a: None)
    assert navi_seule.envoyer_veille()[0]["phrase"] is False and len(notifs) == 1


@pytest.mark.parametrize("ouvert, part", [(True, True), (False, False)])
def test_modele_en_ligne_seulement_si_sante_et_agenda_peuvent_sortir(ciel, notifs, monkeypatch, ouvert, part):
    vus = []
    monkeypatch.setattr(navi_agent, "ecrire_seule", lambda texte, consigne: vus.append(texte) or "Keep it easy.")
    monkeypatch.setattr(navi_agent, "reglages", lambda: dict(navi_agent.DEFAUTS, moteur="agent", secours=False))
    prise = navi_seule.navi_prise.reglages()
    prise["domaines"] = dict(prise["domaines"], sante=ouvert, agenda=True)
    monkeypatch.setattr(navi_seule.navi_prise, "reglages", lambda: prise)
    seance("Run", JEU, "18:30")
    navi_seule.envoyer_veille()
    assert bool(vus) is part and ("✦ Navi : Keep it easy." in notifs[0][1]) is part


# ---------------------------------------------------------------------------
# Boucle, pause, réglages
# ---------------------------------------------------------------------------
def test_une_fois_par_heure_une_fois_par_soir_et_jamais_la_nuit(monkeypatch):
    fait = []
    monkeypatch.setattr(navi_seule, "verifier_meteo", lambda m: fait.append(("meteo", m.hour)) or [])
    monkeypatch.setattr(navi_seule, "envoyer_veille", lambda m: fait.append(("veille", m.hour)) or [])
    for minute in range(24 * 60):
        navi_seule.verifier(datetime.datetime.combine(MER, datetime.time()) + datetime.timedelta(minutes=minute))
    assert [h for t, h in fait if t == "meteo"] == list(range(7, 22))
    assert [h for t, h in fait if t == "veille"] == [20]


def test_la_pause_arrete_tout_ce_que_navi_fait_seule(connecte, monkeypatch):
    assert connecte.put("/api/navi/seule", json={"pause": True}).json()["pause"]
    for module in (recap, debrief, veille):
        for nom in ("envoyer", "preparer", "lancer"):
            if hasattr(module, nom):
                monkeypatch.setattr(module, nom, lambda *a, **k: pytest.fail("en pause"))
        for h in range(24):
            assert module.verifier(MAINTENANT.replace(hour=h, minute=5)) is None
    assert navi_seule.verifier(MAINTENANT.replace(hour=20, minute=45)) is None
    assert compter("rappel_envoye") == 0
    assert connecte.post("/api/navi/seule/verifier").status_code == 409
    connecte.put("/api/navi/seule", json={"pause": False})
    assert not navi_pause.en_pause()


def test_reglages(connecte, jeton):
    d = connecte.get("/api/navi/seule").json()
    assert d["reglages"] == dict(navi_seule.DEFAUTS, **{k: v[0] for k, v in navi_seule.NOMBRES.items()}) and d["pause"] is False
    d = connecte.put("/api/navi/seule", json={"meteo": False, "heure": "19:15"}).json()
    assert d["reglages"]["meteo"] is False and d["reglages"]["heure"] == "19:15" and d["reglages"]["veille"] is True
    for faux in ({"heure": "midi"}, {"pluie_pct": 5}, {"pluie_pct": "beaucoup"}, {"horizon_jours": True}):
        assert connecte.put("/api/navi/seule", json=faux).status_code == 400
    from conftest import client_jeton
    texte, _ = jeton("ecriture")
    assert client_jeton(texte).get("/api/navi/seule").status_code == 403


def test_seances_surveillees_sans_rien_ecrire(ciel, connecte, notifs):
    eid = seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    s = connecte.get("/api/navi/seule/seances").json()["seances"][0]
    assert "pluie probable" in s["probleme"] and "26/12 à 13:00" in s["etat"]
    assert place(eid)[1] == "10:00" and compter("navi_action") == 0 and not notifs


def test_les_seuils_de_l_utilisateur_sont_suivis(ciel, notifs, connecte):
    eid = seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13, precipitation_probability=50, precipitation=1.0)
    assert navi_seule.verifier_meteo() == []
    connecte.put("/api/navi/seule", json={"pluie_pct": 45})
    navi_seule.verifier_meteo()
    assert place(eid)[1] == "13:00"


# ---------------------------------------------------------------------------
# Sport suspendu
# ---------------------------------------------------------------------------
def test_sport_suspendu_des_l_installation_rien_ne_part(ciel, notifs, connecte):
    executer("DELETE FROM reglage WHERE cle=%s", (navi_pause.CLE_SPORT,), lire=False)
    assert connecte.get("/api/navi/seule").json()["suspendu"] is True
    eid = seance("Run", SAM, "10:00")
    seance("Run", JEU, "18:30")
    ciel(SAM, 8, 13)
    plan_note(CALENDRIER)
    assert navi_seule.verifier(MAINTENANT.replace(hour=20, minute=45)) == {}
    assert navi_seule.verifier_meteo() == [] == navi_seule.envoyer_veille()
    d = debrief.rediger()
    assert d["a_creer"] == d["a_annuler"] == [] and "on hold" in d["texte"] and d["plan"]["creneaux"] == []
    assert debrief.consignes_du_jour(JEU) == []
    assert connecte.post("/api/navi/seule/verifier").status_code == 409
    assert place(eid)[1] == "10:00" and not notifs and compter("proposition") == 0


def test_suspendre_retire_les_propositions_en_attente(ciel, notifs, connecte, vendredi):
    seance("Run", SAM, "10:00")
    ciel(SAM, 8, 13)
    navi_seule.verifier_meteo()
    connecte.put("/api/navi/seule", json={"suspendu": True})
    assert connecte.get("/api/propositions").json()["en_attente"] == []


# ---------------------------------------------------------------------------
# Le plan de l'utilisateur, lu dans ses notes (exemple inventé)
# ---------------------------------------------------------------------------
CALENDRIER = """# Calendrier

## Échéances

| Quand | Quoi |
|---|---|
| Jeudi 24 déc. 2026 | Test inventé |

## Semaine du 21 déc. au 27 déc.

| Jour | Séance prévue | Fait | Commentaire |
|---|---|---|---|
| Mercredi 23 déc. | Repos | ☐ | SECRET |
| Jeudi 24 déc. | Course : aller au travail en courant (4,2 km facile)<br>Natation (midi) : [Endurance 1](natation/endurance-1.md)<br>Retour avec le PC : à pied | ☐ | SECRET |
| Vendredi 25 déc. | ~~Course : footing~~ → **Escalade** avec des amis | ☐ | |
| Samedi 26 déc. | Vélo : [Fractionné 1](velo/fractionne-1.md) (4×2 min) | ☐ | |
| Dimanche 27 déc. | Course : [Trail long](course/trail-long-1.md) (1 h 15, ~200 m D+) | ☐ | |

**Note :** SECRET, semaine normale.

## Semaine du 28 déc. au 3 janv.

| Jour | Séance prévue | Fait | Commentaire |
|---|---|---|---|
| Lundi 28 déc. | Calisthénie : Séance 1<br>Vélo home trainer : 45 min-1 h en Z2 | ☐ | |
| Mardi 29 déc. | Natation (midi) : Technique | ☐ | |
| Mercredi 30 déc. | Yoga avec un ami | ☐ | |
| Jeudi 31 déc. | Course : footing 40 min | ☒ | |
| Vendredi 1er janv. | Course : footing annulé | ☐ | |

**Note :** SECRET : course et natation de cette semaine sont suspendues. Le vélo continue.
"""


def plan_note(texte, chemin="Sport/calendrier.md"):
    executer("INSERT INTO obsidian_note (chemin, titre, contenu, mtime) VALUES (%s, 't', %s, 1798000000) "
             "ON CONFLICT (chemin) DO UPDATE SET contenu=EXCLUDED.contenu", (chemin, texte), lire=False)


@pytest.fixture
def plan():
    plan_note(CALENDRIER)
    plan_note("# E\n\n- **Durée estimée :** ~42 min\n- **Objectif :** régularité\n\n## Déroulé\n\n1. **Échauffement : 200 m**\n"
              "   - 50 m dos\n2. **2×600 m** [crawl](x.md)\n\n## Notes\n\n- SECRET\n", "Sport/natation/endurance-1.md")
    plan_note("# T\n\n- **Durée :** 1 h 30 au départ, jusqu'à 2 h 30\n\n## Déroulé\n\n1. " + "très long " * 200 + "\n", "Sport/course/trail-long-1.md")


def test_lecture_du_calendrier(plan):
    lu = plan_sport.lire(MER, datetime.date(2027, 1, 3))
    vus = {j.day: [(s["sport"], s["heure"], plan_sport.minutes(s), s["trajet"], s["dure"]) for s in l] for j, l in lu["jours"].items()}
    assert vus == {23: [], 24: [("course", "08:15", 32, True, False), ("natation", "12:30", 42, False, False)],
                   25: [("escalade", None, None, False, False)], 26: [("velo", None, None, False, True)],
                   27: [("course", None, 75, False, False)],
                   28: [("calisthenie", None, None, False, False), ("velo", "18:30", 60, False, False)],
                   29: [], 30: [], 31: [], 1: []}
    assert lu["incompris"] == {datetime.date(2026, 12, 30): ["Yoga avec un ami"]}
    assert "SECRET" not in repr(lu)


@pytest.mark.parametrize("texte, minutes", [("45 min-1 h", 60), ("1 h 15", 75), ("6×1 min", None), ("40-45 min", 45),
                                            ("2 h 30, ~500 m D+", 150), ("50 min + 4 accélérations de 20 s", 50), ("~1 h", 60), ("facile", None)])
def test_durees_ecrites(texte, minutes):
    assert plan_sport.duree(texte) == minutes


def test_la_seance_envoyee_est_celle_de_la_note(ciel, notifs, plan):
    navi_seule.envoyer_veille()
    assert len(notifs) == 1                                         # le trajet est cité, sans notification à part
    titre, texte = notifs[0]
    assert titre == "Demain 12:30 · Natation, 42 min"
    for bout in ("Au plan : Natation (midi) : Endurance 1", "1. Échauffement : 200 m\n  • 50 m dos\n2. 2×600 m crawl", "Objectif : régularité",
                 "Aussi demain : 08:15 Course : aller au travail"):
        assert bout in texte, bout
    assert "SECRET" not in texte


def test_la_note_change_navi_suit(ciel, notifs, plan):
    plan_note(CALENDRIER.replace("Natation (midi) : [Endurance 1](natation/endurance-1.md)", "Natation (midi) : 30 min souple"))
    navi_seule.envoyer_veille()
    assert notifs[0][0] == "Demain 12:30 · Natation, 30 min" and "30 min souple" in notifs[0][1]


def test_repos_ou_suspendu_dans_la_note_rien_ne_part(notifs, plan):
    assert navi_seule.envoyer_veille(datetime.datetime(2026, 12, 22, 20, 30)) == []       # repos
    for jour in (28, 30, 31):                                                              # natation suspendue, sautée, annulée
        assert navi_seule.envoyer_veille(datetime.datetime(2026, 12, jour, 20, 30)) == []
    assert not notifs


def test_ligne_non_comprise_citee_sans_rien_inventer(notifs, plan):
    navi_seule.envoyer_veille(datetime.datetime(2026, 12, 29, 20, 30))
    titre, texte = notifs[0]
    assert "non comprise" in titre and "Yoga avec un ami" in texte and "min" not in texte.split("Je n'ai")[0]


def test_garde_fou_signale_sans_changer_la_seance_et_texte_borne(ciel, notifs, plan):
    s = navi_seule.seances_de_demain(datetime.datetime(2026, 12, 26, 20, 30))[0]
    assert s["minutes"] == 75 and "⚠ Garde-fou du hub : 30 min au plus" in s["texte"]
    assert len(s["texte"]) <= 1000 and "la suite est dans la fiche" in s["texte"]


def test_seance_deplacee_par_navi_envoyee_la_veille_du_bon_jour(ciel, notifs, plan):
    plan_note(CALENDRIER.replace("Vélo : [Fractionné 1](velo/fractionne-1.md) (4×2 min)", "Repos"))
    seance("Run", DIM, "10:00")
    ciel(DIM)
    navi_seule.verifier_meteo()
    assert "Trail long" in navi_seule.seances_de_demain(datetime.datetime(2026, 12, 25, 20, 30))[0]["texte"]
    assert navi_seule.seances_de_demain(datetime.datetime(2026, 12, 26, 20, 30)) == []
    assert debrief._ecarts(debrief.plan())[1] == []


def test_le_debrief_propose_le_plan_de_la_note(plan):
    p = debrief.plan()
    assert [(c["jour"], c["titre"], c["heure"]) for c in p["creneaux"]] == [
        (JEU, "Run", "08:15"), (JEU, "Swim", "12:30"), (SAM, "Bike", "10:00"), (DIM, "Run", "10:00")]
    seance("Bike", JEU, "18:30")
    assert [x[1] for x in debrief._ecarts(p)[1]] == ["Bike"]
    # Le débrief peut partir en ligne : la durée oui, le texte de la note non.
    texte = debrief.rediger()["texte"]
    assert "42 min" in texte and "Endurance" not in texte and "Trail" not in texte
    lundi = debrief.plan(DIM)["creneaux"]
    assert [(c["titre"], c["lieu"]) for c in lundi] == [("Bike", "Home trainer")]


def test_note_du_coffre_fermee_au_modele_en_ligne(ciel, notifs, plan, monkeypatch):
    """« Notes » est fermé : le texte de la note ne part pas en ligne, même si Santé et Agenda sont ouverts."""
    monkeypatch.setattr(navi_agent, "ecrire_seule", lambda *a: pytest.fail("la note est partie en ligne"))
    monkeypatch.setattr(navi_agent, "reglages", lambda: dict(navi_agent.DEFAUTS, moteur="agent", secours=False))
    navi_seule.envoyer_veille()
    assert len(notifs) == 1 and "✦" not in notifs[0][1]


def test_navi_en_conversation_sait_que_le_sport_est_suspendu(plan):
    assert "SUSPENDU" not in " ".join(debrief.etat_semaine_texte())
    reprendre("oui")
    lignes = debrief.etat_semaine_texte()
    assert "SPORT SUSPENDU" in lignes[0] and "Sport/calendrier.md" in lignes[1]


def test_repetitions_du_plan_avant_celles_de_la_fiche(ciel, plan):
    plan_note("# F\n\n## Déroulé\n\n1. 6×1 min fort\n", "Sport/velo/fractionne-1.md")
    vendredi_soir = datetime.datetime(2026, 12, 25, 20, 30)
    assert "suis le plan" in navi_seule.seances_de_demain(vendredi_soir)[0]["texte"]
    plan_note("# F\n\n## Déroulé\n\n1. 4 x 2 min fort\n", "Sport/velo/fractionne-1.md")
    assert "suis le plan" not in navi_seule.seances_de_demain(vendredi_soir)[0]["texte"]
