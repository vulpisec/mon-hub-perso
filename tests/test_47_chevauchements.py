"""Lot 72 — heure de fin des événements, et deux événements sur le même créneau (chevauchements.py)."""
import datetime

import pytest

import agenda
import alertes
import calendriers
import chevauchements
from conftest import compter, executer

AUJ = datetime.date.today()
J = lambda n: AUJ + datetime.timedelta(days=n)
MATIN = datetime.datetime.combine(AUJ, datetime.time(0, 1))


@pytest.fixture
def travail():
    return executer("INSERT INTO calendrier (nom, type, url_ics) VALUES ('Outlook', 'ics', 'https://x.example/a.ics') RETURNING id")[0][0]


def externe(cid, titre, jour, heure, fin=None, libre=False, jour_fin=None):
    executer("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour, heure, heure_fin, libre, jour_fin) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
             (cid, f"{titre}{jour}{heure}", titre, jour, heure, fin, libre, jour_fin), lire=False)


def ajouter(client, titre, jour, heure=None, **plus):
    r = client.post("/api/agenda", json={"titre": titre, "jour": jour.isoformat(), "heure": heure, **plus})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def paires():
    return [{c["a"]["titre"], c["b"]["titre"]} for c in chevauchements.trouver(maintenant=MATIN)]


def ics(*lignes):
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n" + "".join(
        f"BEGIN:VEVENT\r\nUID:{i}\r\nSUMMARY:E{i}\r\n{l}\r\nEND:VEVENT\r\n" for i, l in enumerate(lignes)) + "END:VCALENDAR\r\n").encode()


def test_outlook_garde_l_heure_de_fin_et_le_creneau_libre():
    j, k = J(1).strftime("%Y%m%d"), J(2).strftime("%Y%m%d")
    occ = {o["titre"]: o for o in calendriers.occurrences_ics(ics(
        f"DTSTART;TZID=Europe/Paris:{j}T090000\r\nDTEND;TZID=Europe/Paris:{j}T103000",
        f"DTSTART;TZID=Europe/Paris:{j}T220000\r\nDTEND;TZID=Europe/Paris:{k}T000000\r\nTRANSP:TRANSPARENT",
        f"DTSTART;TZID=Europe/Paris:{j}T220000\r\nDURATION:PT4H\r\nX-MICROSOFT-CDO-BUSYSTATUS:FREE",
        f"DTSTART;TZID=Europe/Paris:{j}T080000\r\nDTEND;TZID=Europe/Paris:{j}T080000",
        f"DTSTART;VALUE=DATE:{j}\r\nDTEND;VALUE=DATE:{k}",
        f"DTSTART;TZID=Europe/Paris:{j}T140000\r\nDTEND;TZID=Europe/Paris:{j}T150000\r\nTRANSP:TRANSPARENT\r\nX-MICROSOFT-CDO-BUSYSTATUS:BUSY"))}
    lu = {t: (str(o["heure_fin"])[:5] if o["heure_fin"] else None, (o["jour_fin"] or J(1)) - J(1), o["libre"]) for t, o in occ.items()}
    zero, un = datetime.timedelta(0), datetime.timedelta(days=1)
    assert lu == {"E0": ("10:30", zero, False), "E1": ("00:00", zero, True), "E2": ("02:00", un, True), "E3": (None, zero, False),
                  "E4": (None, zero, False), "E5": ("15:00", zero, False)}


def test_synchroniser_enregistre_la_fin(travail, monkeypatch):
    j = J(1).strftime("%Y%m%d")
    monkeypatch.setattr(calendriers, "_telecharger", lambda url: ics(f"DTSTART;TZID=Europe/Paris:{j}T090000\r\nDTEND;TZID=Europe/Paris:{j}T103000"))
    assert calendriers.synchroniser(travail)[0]
    e = next(e for e in agenda.agenda_prochains() if e["externe"])
    assert (e["heure"], e["heure_fin"], e["libre"], agenda.minutes(e)) == ("09:00", "10:30", False, 90)


def test_heure_de_fin_saisie_puis_deplacee(connecte):
    eid = ajouter(connecte, "Dentiste", J(1), "09:00", heure_fin="09:45")
    lire = lambda: executer("SELECT heure::text, heure_fin::text FROM evenement WHERE id=%s", (eid,))[0]
    assert lire() == ("09:00:00", "09:45:00")
    connecte.patch(f"/api/agenda/{eid}", json={"heure": "23:30"})                  # la durée suit, même après minuit
    assert lire() == ("23:30:00", "00:15:00")
    connecte.patch(f"/api/agenda/{eid}", json={"heure": "10:00", "heure_fin": "12:00"})
    assert lire() == ("10:00:00", "12:00:00")
    connecte.patch(f"/api/agenda/{eid}", json={"heure_fin": ""})
    assert lire() == ("10:00:00", None)
    connecte.patch(f"/api/agenda/{eid}", json={"heure_fin": "11:00"})
    connecte.patch(f"/api/agenda/{eid}", json={"heure": ""})
    assert lire() == (None, None)
    assert connecte.post("/api/agenda", json={"titre": "x", "jour": J(1).isoformat(), "heure": "10:00", "heure_fin": "25:00"}).status_code == 400


def test_chevauchement_entre_deux_calendriers(connecte, travail):
    externe(travail, "Réunion", J(1), "09:00", "10:00")
    ajouter(connecte, "Kiné", J(1), "10:00", heure_fin="11:00")                     # se touchent sans se chevaucher
    assert paires() == []
    externe(travail, "Point", J(1), "10:30", "11:30")
    assert paires() == [{"Kiné", "Point"}]


def test_ce_qui_ne_compte_pas(connecte, travail):
    ajouter(connecte, "Kiné", J(1), "10:00", heure_fin="11:00")
    externe(travail, "Libre", J(1), "10:00", "11:00", libre=True)
    externe(travail, "Annulé : Point", J(1), "10:00", "11:00")
    externe(travail, "Kiné", J(1), "10:00", "11:00")                                # le même, recopié
    externe(travail, "Congés", J(1), None)
    externe(travail, "Astreinte", J(0), "18:00", "08:00", jour_fin=J(3))
    ajouter(connecte, "Loin", J(30), "10:00")
    ajouter(connecte, "Loin aussi", J(30), "10:00")
    assert paires() == []


def test_seance_d_entrainement_seulement_si_le_sport_est_actif(connecte, travail):
    sport = executer("SELECT id FROM calendrier WHERE nom='Sport'")[0][0]
    ajouter(connecte, "Swim", J(1), "12:00", calendrier_id=sport)
    externe(travail, "Déjeuner client", J(1), "12:30", "13:30")
    assert paires() == []
    executer("INSERT INTO reglage (cle, valeur) VALUES ('navi_sport_suspendu','non') ON CONFLICT (cle) DO UPDATE SET valeur='non'", lire=False)
    assert paires() == [{"Swim", "Déjeuner client"}]


def test_fin_inconnue_supposee_et_apres_minuit(connecte):
    ajouter(connecte, "Concert 3h", J(1), "22:00")
    ajouter(connecte, "Train", J(2), "00:30")
    (c,) = chevauchements.trouver(maintenant=MATIN)
    assert (c["jour"], c["a"]["fin"], c["a"]["fin_supposee"]) == (J(2).isoformat(), "01:00", True)


def test_alerte_une_fois_par_jour_puis_c_est_normal(connecte, travail, monkeypatch):
    envoyes = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, *a, **k: envoyes.append(texte) or (True, "ok"))
    ajouter(connecte, "Kiné", J(1), "10:00", heure_fin="11:00")
    externe(travail, "Point", J(1), "10:30", "11:30")
    externe(travail, "Atelier", J(1), "10:45", "11:15")
    alertes.verifier(), alertes.verifier()
    assert len(envoyes) == 1 and "Kiné" in envoyes[0] and "Atelier" in envoyes[0]
    conflits = connecte.get("/api/agenda/conflits").json()["conflits"]
    assert len(conflits) == 3
    for c in conflits[:2]:                                                             # une paire en moins : pas de nouvel avis
        assert connecte.post("/api/agenda/conflits/normal", json={"cle": c["cle"]}).status_code == 200
    assert len(envoyes) == 1 and len(connecte.get("/api/agenda/conflits").json()["conflits"]) == 1
    r = connecte.post("/api/agenda/conflits/normal", json={"cle": conflits[2]["cle"], "toujours": True}).json()
    assert r == {"conflits": [], "normaux": 3}
    assert not [a for a in connecte.get("/api/alertes").json()["alertes"] if a["module"] == "agenda"]
    assert connecte.post("/api/agenda/conflits/normal", json={"cle": "x"}).status_code == 404
    assert len(connecte.delete("/api/agenda/conflits/normal").json()["conflits"]) == 3
    assert compter("corbeille") == 1


def test_toujours_normal_vaut_pour_les_semaines_suivantes(connecte, travail):
    ajouter(connecte, "Kiné", J(1), "10:00", heure_fin="11:00", recurrence="quotidien")
    for n in (1, 2, 3):
        externe(travail, "Point", J(n), "10:30", "11:00")
    l = connecte.get("/api/agenda/conflits").json()["conflits"]
    assert len(l) == 3
    assert connecte.post("/api/agenda/conflits/normal", json={"cle": l[0]["cle"], "toujours": True}).json()["conflits"] == []


def test_le_creneau_pour_navi_ne_cite_aucun_titre(connecte, travail):
    externe(travail, "Client secret", J(1), "10:30", "11:30")
    debut = datetime.datetime.combine(J(1), datetime.time(10, 0))
    assert chevauchements.sur_le_creneau(debut, debut + datetime.timedelta(hours=1)) == ["Outlook 10:30-11:30"]
    assert chevauchements.sur_le_creneau(debut, debut + datetime.timedelta(minutes=30)) == []
