"""3. Protection des donnees — suivi des sauvegardes (alertes.etat_sauvegarde).

Le script de sauvegarde (root, sur le serveur) ecrit deux fichiers d'etat ; le hub les lit.
Ici, on ecrit ces fichiers dans un dossier temporaire pour simuler chaque situation.
"""
import datetime
import json

import pytest

import alertes
from conftest import executer


@pytest.fixture
def etat(tmp_path, monkeypatch):
    monkeypatch.setattr(alertes, "SAUVEGARDE_DIR", str(tmp_path))

    def ecrire(reussie_il_y_a_h=None, statut=None, tentative_il_y_a_h=None, message=None):
        maintenant = datetime.datetime.now(datetime.timezone.utc)
        if reussie_il_y_a_h is not None:
            fin = maintenant - datetime.timedelta(hours=reussie_il_y_a_h)
            (tmp_path / "derniere-reussie.json").write_text(json.dumps({"fin": fin.isoformat()}))
        if statut is not None:
            debut = maintenant - datetime.timedelta(hours=tentative_il_y_a_h or 0)
            t = {"statut": statut, "debut": debut.isoformat()}
            if message:
                t["message"] = message
            (tmp_path / "derniere-tentative.json").write_text(json.dumps(t))
    return ecrire


def _alerte_sauvegarde():
    return executer("SELECT niveau FROM alerte WHERE module='sauvegarde' AND resolue_le IS NULL")


def test_sauvegarde_recente_pas_d_alerte(etat):
    etat(reussie_il_y_a_h=3, statut="ok", tentative_il_y_a_h=3)
    e = alertes.etat_sauvegarde()
    assert e["suivi"] is True and e["probleme"] is None
    alertes.verifier()
    assert _alerte_sauvegarde() == []


def test_echec_alerte_urgente(etat):
    etat(reussie_il_y_a_h=27, statut="echec", tentative_il_y_a_h=1, message="disque plein")
    e = alertes.etat_sauvegarde()
    assert "échoué" in e["probleme"] and "disque plein" in e["probleme"]
    alertes.verifier()
    assert _alerte_sauvegarde() == [("urgent",)]


def test_echec_alerte_meme_si_la_precedente_est_recente(etat):
    etat(reussie_il_y_a_h=2, statut="echec", tentative_il_y_a_h=1)
    assert alertes.etat_sauvegarde()["probleme"]


def test_aucune_sauvegarde_depuis_plus_de_26_h(etat):
    etat(reussie_il_y_a_h=27, statut="ok", tentative_il_y_a_h=27)
    e = alertes.etat_sauvegarde()
    assert e["probleme"] and "27 h" in e["probleme"]
    alertes.verifier()
    assert _alerte_sauvegarde() == [("urgent",)]


def test_en_cours_depuis_plus_de_4_h_interrompue(etat):
    etat(reussie_il_y_a_h=30, statut="en_cours", tentative_il_y_a_h=5)
    assert "interrompue" in alertes.etat_sauvegarde()["probleme"]


def test_en_cours_depuis_peu_on_attend(etat):
    """Sauvegarde lancee il y a 1 h : on attend son resultat, meme si la precedente a plus de 26 h."""
    etat(reussie_il_y_a_h=30, statut="en_cours", tentative_il_y_a_h=1)
    assert alertes.etat_sauvegarde()["probleme"] is None


def test_dossier_d_etat_absent(monkeypatch, tmp_path):
    monkeypatch.setattr(alertes, "SAUVEGARDE_DIR", str(tmp_path / "absent"))
    assert alertes.etat_sauvegarde() == {"suivi": False, "probleme": None}
    alertes.verifier()
    assert _alerte_sauvegarde() == []


def test_fichiers_d_etat_illisibles(monkeypatch, tmp_path):
    monkeypatch.setattr(alertes, "SAUVEGARDE_DIR", str(tmp_path))
    (tmp_path / "derniere-reussie.json").write_text("{pas du json")
    (tmp_path / "derniere-tentative.json").write_bytes(b"\xff\xfe\x00")
    assert alertes.etat_sauvegarde() == {"suivi": False, "probleme": None}
    alertes.verifier()
