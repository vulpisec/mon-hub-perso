"""Lot 92 — expiration du nom de domaine : date saisie, paliers d'alerte, bandeau."""
import datetime
import os

import pytest

import alertes
import domaine
from conftest import APP_DIR

FIN = datetime.date(2027, 12, 31)


@pytest.fixture
def jour(monkeypatch):
    """Place l'horloge a N jours de l'expiration."""
    def poser(reste, heure=12):
        monkeypatch.setattr(domaine, "_maintenant",
                            lambda: datetime.datetime.combine(FIN - datetime.timedelta(days=reste), datetime.time(heure)))
    poser(300)
    return poser


@pytest.fixture
def envois(monkeypatch):
    l = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, message, niveau="attention", **k: (l.append((niveau, titre)), (True, ""))[1])
    return l


def poser(client, nom="example.com", expire=FIN.isoformat()):
    return client.put("/api/domaine", json={"nom": nom, "expire": expire})


def test_rien_de_saisi(connecte):
    e = connecte.get("/api/domaine").json()
    assert (e["nom"], e["bandeau"]) == ("", False) and domaine.conditions_alertes() == []


def test_adresse_collee_nettoyee(connecte, jour):
    e = poser(connecte, " https://www.Example.com/accueil ").json()
    assert (e["nom"], e["expire"], e["jours"], e["bandeau"]) == ("example.com", "2027-12-31", 300, False)
    assert domaine.conditions_alertes() == []


@pytest.mark.parametrize("nom, expire", [("exemple", "2027-12-31"), ("a b.ch", "2027-12-31"), ("<b>.ch", "2027-12-31"),
                                         ("-a.ch", "2027-12-31"), ("example.com", ""), ("example.com", "31/12/2027"), ("example.com", "0202-12-31")])
def test_saisie_refusee(connecte, jour, nom, expire):
    assert poser(connecte, nom, expire).status_code == 400
    assert domaine.lire() is None


@pytest.mark.parametrize("reste, niveau, bandeau, report", [(61, None, False, True), (60, "attention", False, True), (31, "attention", False, True),
                                                            (30, "urgent", True, True), (8, "urgent", True, True), (7, "urgent", True, False),
                                                            (0, "urgent", True, False), (-3, "urgent", True, False)])
def test_niveaux(connecte, jour, reste, niveau, bandeau, report):
    poser(connecte)
    jour(reste)
    e = connecte.get("/api/domaine").json()
    assert (e["niveau"], e["bandeau"], e["report"], e["jours"]) == (niveau, bandeau, report, reste)
    assert [a["niveau"] for a in domaine.conditions_alertes()] == ([niveau] if niveau else [])


def test_notifications_de_plus_en_plus_serrees(connecte, jour, envois):
    poser(connecte)
    avec = []
    for reste in range(65, -4, -1):
        jour(reste)
        for _ in range(2):                                  # deux passages le meme jour : une seule notification
            n = len(envois)
            alertes.verifier()
            if len(envois) > n:
                avec.append(reste)
    assert avec == [60, 30, 14, 7, 6, 5, 4, 3, 2, 1, 0, -1, -2, -3]
    assert envois[-1] == ("urgent", "example.com a expiré depuis 3 jours")


def test_pas_de_notification_la_nuit(connecte, jour, envois):
    poser(connecte)
    jour(6)
    alertes.verifier()
    envois.clear()
    jour(5, heure=0)
    alertes.verifier()
    assert envois == []
    jour(5, heure=9)
    alertes.verifier()
    assert envois == [("urgent", "example.com expire dans 5 jours")]


def test_renouvele_l_alerte_disparait(connecte, jour, envois):
    poser(connecte)
    jour(3)
    alertes.verifier()
    assert [a for a in connecte.get("/api/alertes").json()["alertes"] if a["cle"].startswith("domaine:")]
    assert poser(connecte, expire="2028-12-31").json()["bandeau"] is False
    assert not [a for a in connecte.get("/api/alertes").json()["alertes"] if a["cle"].startswith("domaine:")]


def test_nom_vide_arrete_le_suivi(connecte, jour):
    poser(connecte)
    jour(3)
    assert poser(connecte, "", "").json()["nom"] == "" and domaine.conditions_alertes() == []


def test_sans_session(client):
    assert client.get("/api/domaine").status_code == 401


@pytest.mark.parametrize("page", ["index.html", "m/index.html"])
def test_bandeau_charge_sur_les_deux_pages(page):
    html = open(os.path.join(APP_DIR, "static", page), encoding="utf-8").read()
    assert '<script src="/js/domaine.js" defer>' in html and '<link href="/css/domaine.css"' in html
