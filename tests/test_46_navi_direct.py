"""Lot 72 — ce que Navi écrit directement (navi_direct.py) : « Annuler » tout ou rien, un seul avis par jour."""
import datetime

import pytest

import alertes
import navi
import navi_direct
from conftest import compter, executer

faire, modifier, ajouter = navi_direct.faire, navi_direct.modifier, navi_direct.ajouter


@pytest.fixture
def notifs(monkeypatch):
    liste = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, *a, **k: liste.append((titre, texte)) or (True, "ok"))
    return liste


def stock(nom="Riz", q=500):
    return executer("INSERT INTO stock (nom, quantite, unite) VALUES (%s,%s,'g') RETURNING id", (nom, q))[0][0]


def quantite(sid):
    r = executer("SELECT quantite FROM stock WHERE id=%s", (sid,))
    return float(r[0][0]) if r else None


def test_modifier_et_ajouter_puis_annuler(connecte):
    a, b = stock("Riz"), stock("Lait")
    ctx = navi._contexte_ecriture()
    aid = faire("cuisine", "frigo : trois changements", [modifier("stock", a, {"quantite": 100}), modifier("stock", b, {"quantite": 5}),
                                                          ajouter("stock", {"nom": "Œufs", "quantite": 6, "unite": "unité"})], ctx=ctx)
    assert (quantite(a), quantite(b), compter("stock")) == (100, 5, 3)
    assert ctx["evenements"] == [{"type": "ecriture", "texte": "frigo : trois changements", "chemin": "", "action": aid}]
    assert connecte.post(f"/api/navi/faits/{aid}/annuler").status_code == 200
    assert (quantite(a), quantite(b), compter("stock"), compter("corbeille")) == (500, 500, 2, 1)
    assert connecte.post(f"/api/navi/faits/{aid}/annuler").status_code == 409
    assert connecte.post("/api/navi/faits/999/annuler").status_code == 404


def test_annuler_refuse_en_entier_si_une_ligne_a_change(connecte):
    a, b = stock("Riz"), stock("Lait")
    aid = faire("cuisine", "x", [modifier("stock", a, {"quantite": 1}), modifier("stock", b, {"quantite": 2})])
    executer("UPDATE stock SET quantite=9 WHERE id=%s", (a,), lire=False)
    assert connecte.post(f"/api/navi/faits/{aid}/annuler").status_code == 409
    assert (quantite(a), quantite(b)) == (9, 2)
    executer("UPDATE stock SET quantite=1, marque='Taureau' WHERE id=%s", (a,), lire=False)      # autre colonne : sans effet
    assert connecte.post(f"/api/navi/faits/{aid}/annuler").status_code == 200
    assert (quantite(a), quantite(b)) == (500, 500)
    assert executer("SELECT marque FROM stock WHERE id=%s", (a,)) == [("Taureau",)]


def test_une_erreur_ne_laisse_rien_a_moitie():
    a = stock()
    with pytest.raises(LookupError):
        faire("cuisine", "x", [modifier("stock", a, {"quantite": 1}), modifier("stock", 999, {"quantite": 1})])
    with pytest.raises(ValueError):
        faire("cuisine", "x", [modifier("session", 1, {"appareil": "x"})])
    with pytest.raises(ValueError):
        faire("cuisine", "x", [modifier("stock", a, {"quantite=0 WHERE true; --": 1})])
    assert quantite(a) == 500 and compter("navi_ecriture") == 0
    assert faire("cuisine", "rien", [modifier("stock", a, {"quantite": 500})]) is None


def test_ligne_ajoutee_puis_retiree_ou_changee_par_utilisateur():
    aid = faire("cuisine", "x", [ajouter("courses_article", {"nom": "Lait"})])
    executer("DELETE FROM courses_article", lire=False)
    navi_direct.annuler(aid)
    aid = faire("cuisine", "y", [ajouter("courses_article", {"nom": "Lait"})])
    executer("UPDATE courses_article SET coche=true", lire=False)
    with pytest.raises(navi_direct.Conflit):
        navi_direct.annuler(aid)
    assert compter("courses_article") == 1


def test_cle_autre_que_id_et_table_ajoutee_par_un_module():
    jour = datetime.date(2027, 1, 4)
    aid = faire("sport", "semaine allégée", [ajouter("semaine_sport", {"lundi": jour, "type": "allegee"})])
    navi_direct.annuler(aid)
    assert compter("semaine_sport") == 0 and compter("corbeille") == 1
    with pytest.raises(ValueError):
        navi_direct.autoriser("x; drop", "agenda")
    with pytest.raises(ValueError):
        navi_direct.autoriser("objet", "inconnu")


def test_suivre_une_fonction_du_hub_qui_efface_une_ligne():
    a = stock()

    def manger():
        executer("DELETE FROM stock WHERE id=%s", (a,), lire=False)
        return executer("INSERT INTO journal_alim (jour, nom) VALUES (current_date, 'Riz') RETURNING id")[0][0]
    res, aid = navi_direct.suivre("cuisine", lambda r: f"repas {r}", manger, [("stock", a)], lambda r: [("journal_alim", r)])
    assert executer("SELECT texte FROM navi_ecriture WHERE id=%s", (aid,)) == [(f"repas {res}",)]
    navi_direct.annuler(aid)
    assert quantite(a) == 500 and compter("journal_alim") == 0


def test_l_avis_du_jour_regroupe_et_cache_l_argent(notifs):
    quand = datetime.datetime(2026, 12, 26, 19, 0)
    assert navi_direct.verifier(quand) == 0 and not notifs                     # rien à dire : pas d'avis
    executer("DELETE FROM rappel_envoye", lire=False)
    faire("cuisine", "courses : Lait", [ajouter("courses_article", {"nom": "Lait"})], "le frigo est vide")
    defait = faire("cuisine", "courses : Sel", [ajouter("courses_article", {"nom": "Sel"})])
    navi_direct.annuler(defait)
    faire("finance", "dépense de 45,90 € chez le kiné", [ajouter("courses_article", {"nom": "z"})])
    assert navi_direct.verifier(quand - datetime.timedelta(minutes=1)) == 0
    assert navi_direct.verifier(quand) == 2 and navi_direct.verifier(quand) == 0
    (titre, texte), = notifs
    assert titre == "Navi a fait 2 choses pour toi" and "Lait (le frigo est vide)" in texte and "Sel" not in texte
    assert "45" not in texte and "kiné" not in texte and "Argent : 1 action" in texte
    assert navi_direct.verifier(quand + datetime.timedelta(days=1)) == 0       # déjà annoncé


def test_reglages_et_acces(connecte, client, jeton):
    from conftest import client_jeton
    assert connecte.put("/api/navi/faits", json={"heure": "21:15"}).json()["reglages"] == {"avis": True, "heure": "21:15"}
    assert connecte.put("/api/navi/faits", json={"avis": False}).json()["reglages"]["avis"] is False
    assert connecte.put("/api/navi/faits", json={"heure": "29:00"}).status_code == 400
    assert client.get("/api/navi/faits").status_code in (401, 303)
    assert client_jeton(jeton("ecriture")[0]).post("/api/navi/faits/1/annuler").status_code == 403
