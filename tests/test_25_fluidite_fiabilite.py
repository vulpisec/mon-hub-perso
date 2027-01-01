"""test_25_fluidite_fiabilite.py — lot 45 : le hub ne se fige plus quand beaucoup de demandes arrivent
ensemble, une base arretee donne un message clair, les conflits Syncthing sont signales.
"""
import os
import re
import threading
import time
from contextlib import contextmanager

import psycopg
import pytest
from psycopg_pool import PoolTimeout

import alertes
import auth
import db
import obsidian
from conftest import executer

STATIQUE = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")


def lire(*chemin):
    with open(os.path.join(STATIQUE, *chemin), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- Base : demandes simultanees
def test_demandes_simultanees_jamais_bloquees():
    """Le bug : chaque demande tient une connexion et en attend une seconde ; toutes prises, plus rien n'avance."""
    n = db.PLACES * 3
    ensemble, erreurs, finies = threading.Barrier(n), [], []

    def demande():
        try:
            ensemble.wait(10)
            with db.connexion() as a:
                a.execute("SELECT 1")
                time.sleep(0.05)                      # laisse les autres prendre la leur
                with db.connexion() as b, db.connexion() as c:
                    b.execute("SELECT 1")
                    c.execute("SELECT 1")
            finies.append(1)
        except Exception as e:                        # noqa: BLE001 (compte rendu dans l'assertion)
            erreurs.append(repr(e))

    fils = [threading.Thread(target=demande) for _ in range(n)]
    debut = time.monotonic()
    [f.start() for f in fils]
    [f.join(60) for f in fils]
    assert erreurs == [] and len(finies) == n
    assert time.monotonic() - debut < 10


def test_place_rendue_apres_une_erreur():
    for _ in range(db.PLACES + 2):
        with pytest.raises(ZeroDivisionError):
            with db.connexion():
                1 / 0
    with db.connexion() as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_place_rendue_par_un_autre_fil():
    """Un flux (reponse de Navi) peut commencer dans un fil et finir dans un autre."""
    def ouvrir_puis_fermer_ailleurs():
        c = db.connexion()
        f = threading.Thread(target=c.__enter__)
        f.start()
        f.join()
        c.__exit__(None, None, None)

    for _ in range(db.PLACES + 2):
        ouvrir_puis_fermer_ailleurs()
    assert db._places._value == db.PLACES


def test_pool_assez_grand():
    assert db._pool.max_size >= db.PLACES * db.PROFONDEUR
    assert db._pool.max_size <= 60                    # PostgreSQL : 100 connexions, partagees avec Vaultwarden


@pytest.mark.parametrize("erreur", [PoolTimeout("pleine"), psycopg.OperationalError("arretee")])
def test_base_arretee_message_clair(connecte, monkeypatch, erreur):
    """503 lisible, meme quand c'est la verification de la session qui echoue."""
    @contextmanager
    def panne():
        raise erreur
        yield

    for module in (auth, __import__("courses")):
        monkeypatch.setattr(module, "connexion", panne)
    auth._sessions_cache.clear()
    r = connecte.get("/api/courses")
    assert r.status_code == 503 and r.headers["retry-after"]
    assert "base de données" in r.json()["detail"]


# ---------------------------------------------------------------- Notes : conflit Syncthing
def test_conflit_de_synchronisation_signale():
    dossier = os.path.join(obsidian.COFFRE, "Sport")
    os.makedirs(dossier, exist_ok=True)
    conflit = "Plan.sync-conflict-20261223-101530-ABCDEFG.md"
    for nom in ("Plan.md", conflit):
        with open(os.path.join(dossier, nom), "w", encoding="utf-8") as f:
            f.write("texte")
    obsidian.indexer()
    assert obsidian.conflits() == ["Sport/" + conflit]
    assert obsidian._original_de("Sport/" + conflit) == "Sport/Plan.md"
    a = [x for x in alertes._conditions() if x["cle"].startswith("obsidian:conflit:")]
    assert len(a) == 1 and "« Plan »" in a[0]["titre"]
    os.remove(os.path.join(dossier, conflit))
    obsidian.indexer()
    assert not [x for x in alertes._conditions() if x["cle"].startswith("obsidian:conflit:")]


def test_note_qui_parle_de_conflit_pas_signalee():
    with open(os.path.join(obsidian.COFFRE, "Régler un sync-conflict.md"), "w", encoding="utf-8") as f:
        f.write("texte")
    obsidian.indexer()
    assert executer("SELECT count(*) FROM obsidian_note")[0][0] == 1 and obsidian.conflits() == []


# ---------------------------------------------------------------- Page
def test_lectures_redemandees_jamais_les_ecritures():
    """Une lecture coupee est refaite une fois ; un ajout, jamais (il pourrait etre enregistre deux fois)."""
    for texte in (lire("js", "commun.js"), lire("m", "m.js")):
        assert re.search(r"if \(lecture && \(!r \|\| passagere\(r\)\)\)", texte)
        assert 'headers.has("Retry-After")' in texte
