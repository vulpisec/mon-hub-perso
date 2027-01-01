"""5. Navi — recap du matin (recap.py) et veille (veille.py), plan de tests section 5."""
import datetime
import os

import pytest

import navi
import obsidian
import recap
import veille
from conftest import compter, executer

JOUR = datetime.date(2026, 11, 17)


def test_le_recap_part_meme_si_ollama_est_injoignable():
    """Le PC de jeu est eteint (reseau bloque) : le recap est redige, ecrit au journal, sans commentaire."""
    executer("INSERT INTO stock (nom, date_peremption) VALUES ('Yaourt', current_date)", lire=False)
    r = recap.envoyer()
    assert r["commentaire"] is None
    assert r["titre"].startswith("Récap du ")
    assert "Yaourt" in r["texte"]
    with open(os.path.join(obsidian.COFFRE, *r["journal"].split("/")), encoding="utf-8") as f:
        journal = f.read()
    assert "## Récap du matin" in journal and "Yaourt" in journal
    assert executer("SELECT methode FROM journal_action WHERE acteur='navi' AND chemin='/navi/recap'") == [("RECAP",)]
    assert not navi._generation.locked()


def test_le_recap_ne_depend_pas_d_une_partie_en_panne(monkeypatch):
    """Une partie qui plante (ici l'agenda) n'empeche pas les autres."""
    def en_panne(jour):
        raise RuntimeError("panne simulée")
    monkeypatch.setattr(recap, "_agenda", en_panne)
    titre, texte = recap.rediger(JOUR)
    assert "indisponible" in texte and "Nuit" in texte


@pytest.fixture
def envois(monkeypatch):
    liste = []
    monkeypatch.setattr(recap, "envoyer", lambda forcer=False: liste.append(forcer) or {"ok": True})
    return liste


def _a(jour, h, m):
    return datetime.datetime.combine(jour, datetime.time(h, m))


def test_un_seul_recap_par_jour_meme_apres_un_redemarrage(envois):
    assert recap.verifier(_a(JOUR, 7, 44)) is None            # avant l'heure (07:45 par défaut)
    assert recap.verifier(_a(JOUR, 7, 46)) is not None
    assert recap.verifier(_a(JOUR, 7, 47)) is None
    # « Redemarrage » : rien n'est garde en memoire, tout est en base.
    import importlib
    importlib.reload(recap)
    recap.envoyer = lambda forcer=False: envois.append(forcer) or {"ok": True}
    assert recap.verifier(_a(JOUR, 8, 30)) is None
    assert len(envois) == 1
    assert compter("rappel_envoye", "cle=%s", (f"recap:{JOUR.isoformat()}",)) == 1


def test_au_plus_trois_heures_de_retard(envois):
    lendemain, surlendemain = JOUR + datetime.timedelta(days=1), JOUR + datetime.timedelta(days=2)
    assert recap.verifier(_a(lendemain, 10, 44)) is not None   # 2 h 59 de retard : il part
    assert recap.verifier(_a(surlendemain, 10, 46)) is None    # 3 h 01 de retard : trop tard
    assert len(envois) == 1


def test_recap_desactive(envois):
    executer("INSERT INTO reglage (cle, valeur) VALUES ('navi_recap', '{\"actif\": false}')", lire=False)
    assert recap.verifier(_a(JOUR, 7, 50)) is None
    assert envois == []


def test_navi_occupee_le_recap_n_attend_pas_plus_de_60_s(monkeypatch):
    """P2 : Ollama joignable mais Navi occupee : le recap part sans commentaire, apres 60 s au plus."""
    class Joignable:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(navi, "_ollama", lambda *a, **k: Joignable())
    attentes = []

    class Verrou:
        def acquire(self, timeout=None, blocking=True):
            attentes.append(timeout)
            return False

        def release(self):
            raise AssertionError("ne doit pas être libéré : jamais pris")
    monkeypatch.setattr(navi, "_generation", Verrou())
    assert recap.commentaire("texte") is None
    assert attentes == [60]


@pytest.mark.parametrize("brut,attendu", [
    ("Here is a summary of the article: Fortinet patched a flaw.", "Fortinet patched a flaw."),
    ("Summary: Fortinet patched a flaw.", "Fortinet patched a flaw."),
    ("Fortinet patched a flaw.", "Fortinet patched a flaw."),
])
def test_veille_preambules_retires(brut, attendu):
    """P2."""
    assert veille.nettoyer_resume(brut) == attendu
