"""Lot 61 — événements sportifs et semaines (objectifs.py), garde-fou de charge avec le ressenti (charge.py).
Les événements viennent de l'utilisateur ; le garde-fou prévient et ne change rien."""
import datetime
import json

import pytest

import alertes
import charge
import debrief
import meteo
import navi
import navi_pause
import navi_seule
import objectifs
import plan_sport
from conftest import client_jeton, compter, executer

JOUR = datetime.date(2026, 12, 23)              # mercredi
LUNDI = datetime.date(2026, 12, 21)
J = lambda n: datetime.timedelta(days=n)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(navi, "_aujourd_hui", lambda: JOUR)
    monkeypatch.setattr(meteo, "_open_meteo", lambda lat, lon: (_ for _ in ()).throw(OSError("pas de météo")))
    debrief._ecrire_reglage(navi_pause.CLE_SPORT, "non")


@pytest.fixture
def notifs(monkeypatch):
    liste = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, *a, **k: liste.append((titre, texte)) or (True, ""))
    return liste


def seance(avant, minutes=60, effort=None, forme=None, sport="course", km=9.0, type_="endurance", fc=140):
    """Séance d'il y a « avant » jours, à 7 h. À 140 bpm (FC max 190, repos 50) : zone 2, charge de 2 par minute."""
    r = {"distance_m": km * 1000, "duree_mouvement_s": minutes * 60, "duree_chrono_s": minutes * 60, "duree_totale_s": minutes * 60,
         "hist_fc": {str(fc): minutes * 60}}
    n = compter("fit_seance")
    debut = datetime.datetime.combine(JOUR - J(avant), datetime.time(7), tzinfo=navi.FUSEAU)
    executer("""INSERT INTO fit_seance (nom_fichier, sha256, sport, debut, resume, type_seance, version_calcul, ressenti_effort, ressenti_forme, ressenti_le)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s,99,%s,%s,CASE WHEN %s THEN now() END)""",
             (f"o{n}.fit", f"o{n}", sport, debut, json.dumps(r), type_, effort, forme, bool(effort or forme)), lire=False)


def note(texte, chemin="Sport/calendrier.md"):
    executer("INSERT INTO obsidian_note (chemin, titre, contenu, mtime) VALUES (%s,'t',%s,1798000000)", (chemin, texte), lire=False)


def fc_reglee(c):
    assert c.put("/api/sport/parametres", json={"fc_max": 190, "fc_repos": 50}).status_code == 200


def habitude(minutes=60, **k):
    """Une séance par semaine pendant les 4 semaines d'avant."""
    for s in range(1, 5):
        seance(7 * s + 2, minutes, **k)


# --- Événements ----------------------------------------------------------------------------------------
def test_ajouter_modifier_supprimer_restaurer(connecte):
    assert connecte.get("/api/objectifs").json()["evenements"] == [], "aucun événement écrit dans le code"
    r = connecte.post("/api/objectifs", json={"nom": " Trail  inventé ", "type": "competition", "jour": "2027-03-20", "principal": True,
                                              "prepa_debut": "2026-11-30", "details": "21 km"})
    eid = r.json()["id"]
    connecte.post("/api/objectifs", json={"nom": "Voyage", "type": "voyage", "jour": "2026-12-20", "jour_fin": "2026-12-27"})
    connecte.post("/api/objectifs", json={"nom": "Vieux test", "type": "test", "jour": "2026-12-08"})
    e = {x["nom"]: x for x in connecte.get("/api/objectifs").json()["evenements"]}
    t = e["Trail inventé"]
    assert (t["jours"], t["etat"], t["preparation"]) == (87, "a_venir", {"semaine": 4, "semaines": 16, "pct": 21})
    assert (e["Voyage"]["etat"], e["Vieux test"]["etat"]) == ("en_cours", "passe")
    assert connecte.patch(f"/api/objectifs/{eid}", json={"jour": "2027-03-27"}).status_code == 200
    t = next(x for x in connecte.get("/api/objectifs").json()["evenements"] if x["id"] == eid)
    assert (t["jour"], t["principal"], t["details"]) == ("2027-03-27", True, "21 km"), "le reste est gardé"
    assert connecte.delete(f"/api/objectifs/{eid}").status_code == 200
    assert compter("objectif_sport") == 2
    c = executer("SELECT id FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{c}/restaurer").status_code == 200
    assert compter("objectif_sport", "nom = 'Trail inventé' AND principal") == 1


@pytest.mark.parametrize("corps", [{}, {"nom": "X"}, {"nom": "  ", "jour": "2027-03-20"}, {"nom": "X", "jour": "20/03/2027"},
                                   {"nom": "X", "jour": "2027-03-20", "type": "fete"}, {"nom": "X", "jour": "2027-03-20", "type": []},
                                   {"nom": "X", "jour": "2027-03-20", "jour_fin": "2027-03-19"},
                                   {"nom": "X", "jour": "2027-03-20", "prepa_debut": "2027-03-20"},
                                   {"nom": "x" * 121, "jour": "2027-03-20"}, {"nom": "X", "jour": "0001-01-01"}])
def test_evenement_mal_saisi_refuse(connecte, corps):
    assert connecte.post("/api/objectifs", json=corps).status_code == 400 and compter("objectif_sport") == 0


def test_modifier_controle_l_ensemble(connecte):
    eid = connecte.post("/api/objectifs", json={"nom": "X", "jour": "2027-03-10", "jour_fin": "2027-03-20"}).json()["id"]
    assert connecte.patch(f"/api/objectifs/{eid}", json={"jour": "2027-03-25"}).status_code == 400
    assert connecte.patch(f"/api/objectifs/{eid}", json={"jour": "2027-03-25", "jour_fin": ""}).status_code == 200
    assert connecte.patch("/api/objectifs/999", json={"nom": "Y"}).status_code == 404
    assert connecte.delete("/api/objectifs/999").status_code == 404


def test_jeton_de_lecture_ne_modifie_rien(jeton):
    c = client_jeton(jeton("lecture")[0])
    assert c.get("/api/objectifs").status_code == 200 and c.get("/api/charge").status_code == 200
    assert c.post("/api/objectifs", json={"nom": "X", "jour": "2027-03-20"}).status_code == 403
    assert c.put(f"/api/objectifs/semaines/{LUNDI}", json={"type": "repos"}).status_code == 403
    assert client_jeton(jeton("kiosque")[0]).get("/api/objectifs").status_code == 403


# --- Échéances et semaines de la note (exemple inventé) ------------------------------------------------
PLAN = """# Calendrier

## Échéances

| Quand | Quoi |
|---|---|
| **6 au ~19 mars 2027** | **Tour inventé à vélo** : plusieurs jours |
| 28 février au 2 mars 2027 | Stage |
| **Samedi 20 mars 2027** | **Trail inventé** : 21 km |
| Mardi 2 févr. 2027 | 2e test 800 m ([fiche](natation/test.md)) |
| Mardi 8 déc. 2026 | Test passé |
| au printemps | Sans date |

## Semaine du 14 déc. au 20 déc.

| Jour | Séance prévue | Fait | Commentaire |
|---|---|---|---|
| Lundi 14 déc. | Calisthénie : Séance 1 | ☑ | SECRET |
| Mardi 15 déc. | Natation (midi) : 45 min<br>Course : retour à la maison en courant (4 km facile) | ☑ | SECRET |
| Samedi 19 déc. | Vélo : [Sortie](velo/sortie.md) | ☒ | SECRET |
| Dimanche 20 déc. | Course : footing 50 min | ☐ | |

## Semaine du 21 déc. au 27 déc. (semaine allégée)

| Jour | Séance prévue | Fait | Commentaire |
|---|---|---|---|
| Samedi 26 déc. | Vélo : fractionné | ☐ | |
| Dimanche 27 déc. | Repos | ☐ | |
"""


def test_echeances_proposees_jamais_ajoutees_seules(connecte):
    note(PLAN)
    d = connecte.get("/api/objectifs").json()
    assert [(s["nom"], s["jour"], s["jour_fin"], s["type"]) for s in d["suggestions"]] == [
        ("Tour inventé à vélo", "2027-03-06", "2027-03-19", "voyage"), ("Stage", "2027-02-28", "2027-03-02", "voyage"),
        ("Trail inventé", "2027-03-20", None, "competition"), ("2e test 800 m", "2027-02-02", None, "test")]
    assert d["evenements"] == [] and compter("objectif_sport") == 0
    assert connecte.post("/api/objectifs", json=d["suggestions"][0]).status_code == 200
    assert "2027-03-06" not in [s["jour"] for s in connecte.get("/api/objectifs").json()["suggestions"]]


def test_semaines_prevu_et_realise(connecte):
    fc_reglee(connecte)
    note(PLAN)
    note("# S\n\n- **Durée :** 2 h\n", "Sport/velo/sortie.md")
    seance(8, 40, sport="natation", km=1.5)             # mardi 15
    seance(3, 55)                                       # dimanche 20
    seance(8, 28, km=4.2, type_="trajet")
    d = connecte.get("/api/objectifs").json()
    s = {x["lundi"]: x for x in d["semaines"]}
    avant, cette = s["2026-12-14"], s["2026-12-21"]
    assert avant["prevu"] == {"seances": 3, "minutes": 45 + 120 + 50, "sans_duree": 0, "autres": 1, "autres_cochees": 1}, "sautée et cochées comptent dans le prévu"
    assert (avant["fait"]["seances"], avant["fait"]["minutes"]) == (2, 95) and avant["fait"]["charge"] > 0
    assert (cette["en_cours"], cette["type"], cette["type_choisi"], cette["prevu"]["sans_duree"]) == (True, "allegee", None, 1)
    assert s["2026-11-23"]["prevu"] is None and s["2027-01-04"]["fait"] is None
    assert "SECRET" not in json.dumps(d)


def test_le_plan_du_soir_ignore_toujours_les_seances_cochees():
    note(PLAN)
    lu = plan_sport.lire(datetime.date(2026, 12, 14), datetime.date(2026, 12, 20))
    assert [len(l) for l in lu["jours"].values()] == [0, 0, 0, 1]


def test_semaines_jusqu_au_dernier_evenement_et_decompte_vers_le_principal(connecte):
    connecte.post("/api/objectifs", json={"nom": "Trail", "jour": "2027-03-20", "principal": True})
    tour = connecte.post("/api/objectifs", json={"nom": "Tour", "type": "voyage", "jour": "2027-03-06", "jour_fin": "2027-03-19"}).json()["id"]
    l = connecte.get("/api/objectifs").json()["semaines"]
    assert (l[0]["lundi"], l[4]["lundi"], l[4]["avant"], l[-1]["lundi"], l[-1]["avant"]) == ("2026-11-23", "2026-12-21", 12, "2027-03-15", 0)
    assert [x["lundi"] for x in l if tour in x["evenements"]] == ["2027-03-01", "2027-03-08", "2027-03-15"]
    connecte.post("/api/objectifs", json={"nom": "Loin", "jour": "2030-01-01"})
    assert len(connecte.get("/api/objectifs").json()["semaines"]) == 4 + 1 + objectifs.SEMAINES_MAX


def test_type_de_semaine_choisi_passe_avant_la_note_et_le_cycle(connecte):
    note(PLAN)
    url = f"/api/objectifs/semaines/{LUNDI}"
    assert debrief.etat_semaine(JOUR)["decharge"] is False
    assert connecte.put(url, json={"type": "repos"}).status_code == 200
    semaine = lambda: next(x for x in connecte.get("/api/objectifs").json()["semaines"] if x["en_cours"])
    assert (semaine()["type"], semaine()["type_note"]) == ("repos", "allegee") and debrief.etat_semaine(JOUR)["decharge"] is True
    connecte.put(url, json={"type": ""})
    assert semaine()["type"] == "allegee" and debrief.etat_semaine(JOUR)["decharge"] is False
    assert connecte.put(url, json={"type": "fete"}).status_code == 400
    assert connecte.put("/api/objectifs/semaines/2026-12-22", json={"type": "repos"}).status_code == 400


# --- Garde-fou de charge -------------------------------------------------------------------------------
def test_sans_recul_il_le_dit(connecte):
    fc_reglee(connecte)
    seance(1, 200)
    seance(10)
    e = connecte.get("/api/charge").json()
    assert e["alerte"] is False and all(c["manque"] and c["pct"] is None for c in e["comparaisons"])


def test_charge_stable_puis_hausse(connecte):
    fc_reglee(connecte)
    habitude()
    seance(1, 60)
    e = connecte.get("/api/charge").json()
    assert (e["alerte"], e["comparaisons"][0]["pct"], e["seuil"]) == (False, 0, 30)
    assert e["comparaisons"][1]["manque"], "aucune note : la charge ressentie n'est pas comparée"
    seance(0, 30)
    e = charge.etat(JOUR)
    assert e["alerte"] and e["comparaisons"][0]["pct"] == 50 and "50 %" in e["titre"]


def test_un_mauvais_ressenti_abaisse_le_seuil(connecte):
    fc_reglee(connecte)
    habitude()
    seance(1, 72)                                       # +20 % : sous le seuil ordinaire
    assert charge.etat(JOUR)["alerte"] is False
    executer("UPDATE fit_seance SET ressenti_effort=8, ressenti_le=now() WHERE debut > %s", (JOUR - J(3),), lire=False)
    e = charge.etat(JOUR)                               # séance facile ressentie très dure
    assert (e["alerte"], e["seuil"], e["abaisse"], len(e["signes"])) == (True, 15, True, 1)


def test_charge_ressentie_seule(connecte):
    """Même temps, même cœur, effort bien plus haut : seule la charge ressentie monte."""
    fc_reglee(connecte)
    habitude(effort=4, type_="fractionné")
    seance(1, 60, effort=7, type_="fractionné")
    e = charge.etat(JOUR)
    assert [c["pct"] for c in e["comparaisons"]] == [0, 75] and e["titre"].startswith("Charge ressentie")
    seance(2, 60)                                       # la moitié du temps récent n'est plus notée
    assert charge.etat(JOUR)["comparaisons"][1]["manque"]


def test_petite_reprise_ne_declenche_rien(connecte):
    fc_reglee(connecte)
    habitude(10)
    seance(1, 20)                                       # +100 %, mais 20 minutes
    e = charge.etat(JOUR)
    assert e["comparaisons"][0]["pct"] == 100 and e["alerte"] is False


def test_une_notification_par_semaine(connecte, notifs):
    fc_reglee(connecte)
    habitude()
    seance(1, 120)
    actives = lambda: [a for a in alertes._actives()["alertes"] if (a["cle"] or "").startswith("sport:charge:")]
    alertes.verifier()
    alertes.verifier()
    assert len(notifs) == 1 and "Ton plan ne change pas" in notifs[0][1] and len(actives()) == 1
    executer("UPDATE fit_seance SET resume = jsonb_set(resume, '{hist_fc}', '{\"130\": 60}') WHERE debut > %s", (JOUR - J(3),), lire=False)
    alertes.verifier()
    assert actives() == []
    seance(0, 120)
    alertes.verifier()
    assert len(actives()) == 1 and len(notifs) == 1, "remontée la même semaine : montrée, pas renotifiée"


@pytest.mark.parametrize("cle, valeur", [(navi_pause.CLE_SPORT, "oui"), (navi_pause.CLE, "oui"), (charge.CLE_REGLAGE, '{"alerte": false}')])
def test_silence_quand_l_utilisateur_l_a_dit(connecte, cle, valeur):
    fc_reglee(connecte)
    habitude()
    seance(1, 120)
    assert len(charge.conditions_alertes()) == 1
    debrief._ecrire_reglage(cle, valeur)
    assert charge.conditions_alertes() == [] and connecte.get("/api/charge").json()["alerte"] is True


def test_reglages_controles(connecte):
    for mauvais in ({"hausse_pct": 5}, {"hausse_pct": "30"}, {"hausse_ressenti_pct": None}, {"hausse_pct": True}):
        assert connecte.put("/api/charge/reglages", json=mauvais).status_code == 400
    assert connecte.put("/api/charge/reglages", json={"hausse_pct": 40, "alerte": False}).json()["reglages"] == {
        "alerte": False, "hausse_pct": 40, "hausse_ressenti_pct": 15}
    executer("UPDATE reglage SET valeur='abîmé' WHERE cle=%s", (charge.CLE_REGLAGE,), lire=False)
    assert connecte.get("/api/charge").json()["reglages"]["hausse_pct"] == 30


def test_la_seance_de_la_veille_previent_sans_changer(connecte, monkeypatch):
    fc_reglee(connecte)
    note(PLAN.replace("Samedi 26 déc. | Vélo : fractionné", "Jeudi 24 déc. | Course : footing 50 min<br>Calisthénie : Séance 1"))
    monkeypatch.setattr(navi_seule, "_maintenant", lambda: datetime.datetime(2026, 12, 23, 20, 30))
    habitude()
    seance(1, 60)
    calme = navi_seule.seances_de_demain()
    assert len(calme) == 2 and not any("Charge en hausse" in s["texte"] for s in calme)
    seance(0, 40)
    s = navi_seule.seances_de_demain()
    assert "⚠ Charge en hausse de 67 % sur 7 jours" in s[0]["texte"] and "Charge en hausse" not in s[1]["texte"]
    assert s[0]["minutes"] == 50 and "Au plan : Course : footing 50 min" in s[0]["texte"]


def test_debrief_et_outil_de_navi(connecte, monkeypatch):
    fc_reglee(connecte)
    habitude()
    seance(1, 120)
    connecte.post("/api/objectifs", json={"nom": "Trail inventé", "jour": "2027-03-20", "principal": True})
    assert "training load up 100 % over 7 days" in debrief.rediger(JOUR)["texte"]
    assert objectifs.lignes_navi(JOUR) == ["Trail inventé (compétition, objectif principal) : sam. 20/03, dans 87 jours"]
    r = navi._outil_sport({})                          # horloge réelle pour ses périodes : on vérifie la présence
    assert "seuil d'alerte" in r["garde_fou_charge"] and "Trail inventé" in json.dumps(r["evenements_a_preparer"], ensure_ascii=False) \
        or r["evenements_a_preparer"] == "aucun événement saisi par l'utilisateur (page Objectifs)"
