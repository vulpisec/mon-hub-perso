"""Lot 60 — ressenti après chaque séance (ressenti.py) : effort 1 à 10, forme juste après 1 à 5.
Les notes viennent de l'utilisateur ; les repères sont calculés par le hub ; la charge et la forme ne changent pas."""
import datetime
import json

import pytest

import alertes
import debrief
import navi
import navi_pause
import rappels
import ressenti
import sport_fit
from conftest import client_jeton, compter, executer

MAINTENANT = datetime.datetime(2026, 12, 23, 19, 0, tzinfo=navi.FUSEAU)      # mercredi
JOUR = MAINTENANT.date()
H = lambda n: datetime.timedelta(hours=n)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(navi, "_aujourd_hui", lambda: JOUR)
    monkeypatch.setattr(ressenti, "_maintenant", lambda: MAINTENANT)


@pytest.fixture
def notifs(monkeypatch):
    liste = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, *a, **k: liste.append((titre, texte, k.get("tags"))) or (True, ""))
    return liste


def seance(debut=MAINTENANT - H(2), sport="course", minutes=50, km=8.2, type_="endurance", fc=130, effort=None, forme=None, total_min=None):
    r = {"distance_m": km * 1000, "duree_mouvement_s": minutes * 60, "duree_chrono_s": minutes * 60,
         "duree_totale_s": (total_min or minutes) * 60, "hist_fc": {str(fc): minutes * 60}}
    n = compter("fit_seance")
    return executer("""INSERT INTO fit_seance (nom_fichier, sha256, sport, debut, resume, type_seance, version_calcul,
                                               ressenti_effort, ressenti_forme, ressenti_le)
                       VALUES (%s,%s,%s,%s,%s::jsonb,%s,99,%s,%s,CASE WHEN %s THEN now() END) RETURNING id""",
                    (f"r{n}.fit", f"r{n}", sport, debut, json.dumps(r), type_, effort, forme, bool(effort or forme)))[0][0]


def fc_reglee(c):
    assert c.put("/api/sport/parametres", json={"fc_max": 190, "fc_repos": 50}).status_code == 200


# --- Enregistrer ---------------------------------------------------------------------------------------
def test_noter_modifier_effacer(connecte):
    sid = seance()
    url = f"/api/sport/seances/{sid}"
    assert connecte.patch(url, json={"effort": 7}).json()["charge_ressentie"] == 350
    r = connecte.patch(url, json={"forme": 2}).json()
    assert (r["effort"], r["forme"]) == (7, 2), "noter la forme garde l'effort"
    d = connecte.get(url).json()
    assert (d["effort"], d["forme"], d["charge_ressentie"]) == (7, 2, 350) and len(d["efforts"]) == 10 and len(d["formes"]) == 5
    assert [(s["effort"], s["forme"]) for s in connecte.get("/api/sport/seances").json()["seances"]] == [(7, 2)]
    connecte.patch(url, json={"effort": None})
    connecte.patch(url, json={"forme": ""})
    assert executer("SELECT ressenti_effort, ressenti_forme, ressenti_le FROM fit_seance") == [(None, None, None)]
    assert [s["id"] for s in connecte.get("/api/ressenti/a-noter").json()["a_noter"]] == [sid], "effacée : la question revient"


@pytest.mark.parametrize("corps", [{"effort": 0}, {"effort": 11}, {"effort": 5.5}, {"effort": True}, {"effort": "dur"}, {"forme": 6}, {"forme": -1}])
def test_note_hors_echelle_refusee(connecte, corps):
    sid = seance(effort=4, forme=3)
    assert connecte.patch(f"/api/sport/seances/{sid}", json=corps).status_code == 400
    assert executer("SELECT ressenti_effort, ressenti_forme FROM fit_seance") == [(4, 3)]


def test_changer_le_type_ne_touche_pas_au_ressenti(connecte):
    sid = seance(effort=4, forme=3)
    connecte.patch(f"/api/sport/seances/{sid}", json={"type_seance": "fractionné"})
    connecte.patch(f"/api/sport/seances/{sid}", json={"ressenti_passe": True})
    assert executer("SELECT ressenti_effort, ressenti_forme, type_seance FROM fit_seance") == [(4, 3, "fractionné")]


def test_ressenti_garde_par_la_corbeille(connecte):
    sid = seance(effort=8, forme=2)
    connecte.delete(f"/api/sport/seances/{sid}")
    c = executer("SELECT id FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{c}/restaurer").status_code == 200
    assert executer("SELECT ressenti_effort, ressenti_forme, ressenti_le IS NOT NULL FROM fit_seance") == [(8, 2, True)]


# --- Séances à noter -----------------------------------------------------------------------------------
def test_a_noter_seulement_les_seances_finies_recentes_hors_trajets(connecte):
    bonne = seance()
    seance(MAINTENANT - H(50))                                  # trop vieille
    seance(MAINTENANT - H(0.5))                                 # pas finie
    seance(MAINTENANT - H(3), km=4.5, type_=None)               # trajet deviné
    seance(MAINTENANT - H(4), type_="trajet")
    seance(MAINTENANT - H(5), effort=3)                         # déjà notée, même à moitié
    d = connecte.get("/api/ressenti/a-noter").json()
    assert [(s["id"], s["texte"]) for s in d["a_noter"]] == [(bonne, "Course · 8,2 km · 50 min")]
    connecte.patch(f"/api/sport/seances/{bonne}", json={"ressenti_passe": True})
    assert connecte.get("/api/ressenti/a-noter").json()["a_noter"] == [], "« Ne pas noter » : plus demandée"


# --- Notification --------------------------------------------------------------------------------------
def test_question_une_seule_fois_apres_le_delai(notifs):
    sid = seance(MAINTENANT - H(1), minutes=50)                  # finie depuis 10 min
    assert ressenti.verifier(MAINTENANT) == [] and notifs == []
    assert ressenti.verifier(MAINTENANT + H(0.25)) == [sid]
    assert ressenti.verifier(MAINTENANT + H(0.5)) == []
    assert len(notifs) == 1
    titre, texte, tags = notifs[0]
    assert titre == "Comment c'était ?" and "Course · 8,2 km · 50 min" in texte and tags == ["runner"], "« runner » ouvre les séances"


def test_les_pauses_comptent_dans_la_fin_de_seance(notifs):
    seance(MAINTENANT - H(2), minutes=60, total_min=115)
    assert ressenti.verifier(MAINTENANT) == [], "finie depuis 5 min seulement"


def test_deux_seances_une_seule_notification(notifs):
    seance(MAINTENANT - H(4), sport="natation", km=1.5)
    seance(MAINTENANT - H(2))
    assert len(ressenti.verifier(MAINTENANT)) == 2 and len(notifs) == 1
    assert "Natation" in notifs[0][1] and "Course" in notifs[0][1]


def test_silence_la_nuit_puis_question_le_matin(notifs):
    r = rappels.lire_reglages()
    nuit = MAINTENANT.replace(hour=23, minute=30)
    assert rappels._en_plage_sommeil(r, nuit)
    sid = seance(nuit - H(1.5), minutes=50)
    assert ressenti.verifier(nuit) == []
    matin = (nuit + H(24)).replace(hour=8, minute=30)
    assert ressenti.verifier(matin) == [sid]


def test_pas_de_question_si_coupee_en_pause_ou_import_tardif(notifs, connecte):
    seance(MAINTENANT - H(20))                                   # importée bien après
    assert ressenti.verifier(MAINTENANT) == []
    sid = seance()
    connecte.put("/api/ressenti/reglages", json={"notification": False})
    assert ressenti.verifier(MAINTENANT) == []
    connecte.put("/api/ressenti/reglages", json={"notification": True})
    debrief._ecrire_reglage(navi_pause.CLE, "oui")
    assert ressenti.verifier(MAINTENANT) == [] and notifs == []
    debrief._ecrire_reglage(navi_pause.CLE, "non")
    debrief._ecrire_reglage(navi_pause.CLE_SPORT, "oui")
    assert ressenti.verifier(MAINTENANT) == [sid], "sport suspendu : la séance a eu lieu, la question reste"


# --- Repères -------------------------------------------------------------------------------------------
def test_plus_dure_que_d_habitude_pour_une_charge_comparable(connecte):
    fc_reglee(connecte)
    for k in range(4):
        seance(MAINTENANT - H(24 * (10 + 3 * k)), effort=4, forme=3)
    seance(effort=6, forme=3)
    s = ressenti.signaux(JOUR)
    assert len(s) == 1 and not s[0]["bon"] and "50 % plus dure que d'habitude" in s[0]["fr"] and "4 séances" in s[0]["fr"]
    connecte.put("/api/ressenti/reglages", json={"ecart_pct": 60, "effort_facile_max": 6})
    assert ressenti.signaux(JOUR) == [], "les seuils se règlent"


def test_pas_de_comparaison_sans_assez_de_seances_ni_entre_sports(connecte):
    fc_reglee(connecte)
    for k in range(3):
        seance(MAINTENANT - H(24 * (10 + 3 * k)), effort=2)
    seance(MAINTENANT - H(24 * 9), sport="velo", km=30, effort=2)
    seance(effort=4)
    assert ressenti.signaux(JOUR) == []


def test_effort_plus_long_mais_pas_plus_dur_ne_signale_rien(connecte):
    fc_reglee(connecte)
    for k in range(4):
        seance(MAINTENANT - H(24 * (10 + 3 * k)), minutes=30, effort=4)
    seance(minutes=100, effort=4)
    assert ressenti.signaux(JOUR) == []


def test_seance_facile_ressentie_dure_et_seance_dure_normale():
    seance(MAINTENANT - H(26), type_="fractionné", effort=9)
    seance(type_="endurance", effort=7)
    s = ressenti.signaux(JOUR)
    assert [x["fr"] for x in s] == ["Course du mer. 23/12 : séance de type « endurance » ressentie à 7/10 (très dur)"]


@pytest.mark.parametrize("formes,attendu", [((2, 1, 2), "forme basse"), ((4, 5, 4), "bonne forme"), ((2, 3, 2), None), ((2, 2), None)])
def test_forme_plusieurs_seances_de_suite(formes, attendu):
    for k, f in enumerate(formes):
        seance(MAINTENANT - H(24 * (len(formes) - k)), forme=f)
    s = ressenti.signaux(JOUR)
    assert len(s) == (1 if attendu else 0)
    if attendu:
        assert attendu in s[0]["fr"] and s[0]["bon"] is (attendu == "bonne forme")


def test_vieux_signaux_oublies():
    seance(MAINTENANT - H(24 * 8), effort=9)
    assert ressenti.signaux(JOUR) == []


def test_semaines_et_reglages(connecte):
    seance(effort=6, forme=4)
    seance(MAINTENANT - H(24), effort=4)
    seance(MAINTENANT - H(24 * 7), effort=5, forme=2)
    d = connecte.get("/api/ressenti").json()
    assert [(s["lundi"], s["notees"], s["charge_ressentie"], s["effort"], s["forme"]) for s in d["semaines"]] == [
        ("2026-12-21", 2, 500, 5.0, 4.0), ("2026-12-14", 1, 250, 5.0, 2.0)]
    assert d["reglages"]["delai_min"] == 20
    for mauvais in ({"delai_min": 500}, {"suite": None}, {"ecart_pct": "25"}, {"forme_basse": True}):
        assert connecte.put("/api/ressenti/reglages", json=mauvais).status_code == 400
    assert connecte.put("/api/ressenti/reglages", json={"delai_min": 45}).json()["reglages"]["delai_min"] == 45
    executer("UPDATE reglage SET valeur='abîmé' WHERE cle='ressenti'", lire=False)
    assert connecte.get("/api/ressenti").json()["reglages"]["delai_min"] == 20


# --- Ce qui ne doit pas changer ------------------------------------------------------------------------
def test_charge_forme_et_fatigue_inchangees(connecte):
    fc_reglee(connecte)
    sid = seance(datetime.datetime.now(navi.FUSEAU) - H(30))
    avant = connecte.get("/api/sport/tendances").json()["forme"]
    connecte.patch(f"/api/sport/seances/{sid}", json={"effort": 10, "forme": 1})
    assert avant and connecte.get("/api/sport/tendances").json()["forme"] == avant


def test_jeton_de_lecture_ne_note_pas(jeton):
    sid = seance()
    c = client_jeton(jeton("lecture")[0])
    assert c.get("/api/ressenti/a-noter").status_code == 200
    assert c.patch(f"/api/sport/seances/{sid}", json={"effort": 5}).status_code == 403
    assert c.put("/api/ressenti/reglages", json={"notification": False}).status_code == 403
    k = client_jeton(jeton("kiosque")[0])
    assert k.get("/api/ressenti").status_code == 403


# --- Débrief et Navi -----------------------------------------------------------------------------------
def test_debrief_demande_puis_cite():
    sid = seance()
    q = debrief.rediger(JOUR)["questions"]
    assert len(q) == 1 and "1 (very easy) to 10 (maximal)" in q[0]
    sport_fit.seance_maj(sid, {"effort": 7, "forme": 2})
    d = debrief.rediger(JOUR)
    assert d["questions"] == [] and "felt effort 7/10" in d["texte"] and "form after 2/5" in d["texte"]
    assert "a session of type « endurance » felt 7/10" in d["texte"]


def test_debrief_ne_demande_rien_pour_un_trajet():
    seance(km=4.5, type_="trajet")
    assert debrief.rediger(JOUR)["questions"] == []


def test_navi_note_ce_que_dit_l_utilisateur_et_le_relit():
    sid = seance()
    ctx = navi._contexte_ecriture()
    r = navi._ecr_seance({"seance": f"#{sid}", "effort": "7/10", "forme": 2}, ctx)
    assert r["resultat"].startswith("fait") and executer("SELECT ressenti_effort, ressenti_forme FROM fit_seance") == [(7, 2)]
    assert "erreur" in navi._ecr_seance({"seance": sid, "effort": 12}, ctx)
    assert executer("SELECT ressenti_effort FROM fit_seance") == [(7,)]


def test_outil_sport_donne_les_notes_et_les_reperes():
    # L'outil lit l'horloge réelle pour ses périodes : séance d'aujourd'hui moins 30 h.
    seance(datetime.datetime.now(navi.FUSEAU) - H(30), effort=7, forme=2)
    r = navi._outil_sport({"dernieres": 1})
    assert "effort ressenti 7/10 (très dur), charge ressentie 350" in r["seances"]["detail"][0]
    assert "forme juste après 2/5 (basse)" in r["seances"]["detail"][0]
    assert isinstance(r["ressenti"], (list, str))
