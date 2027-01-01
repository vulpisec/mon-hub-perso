"""1. Socle — migrations.py (plan de tests, section 1).

Chaque test travaille sur une base temporaire a part (« hubtest_migr_… »), creee puis supprimee :
la base des autres tests n'est pas touchee.
"""
import contextlib
import json
import os

import psycopg_pool
import pytest

import migrations
from conftest import PROCESSUS, dsn, recreer_base, supprimer_base
import empreintes

REFERENCE = os.path.join(os.path.dirname(__file__), "reference", "empreintes_migrations.json")


@contextlib.contextmanager
def base_temporaire(nom, monkeypatch):
    """Base vide + pool dedie ; migrations.py est branche dessus le temps du test."""
    nom = f"{nom}_{PROCESSUS}" if PROCESSUS else nom      # lot 50 : une base par processus
    recreer_base(nom)
    pool = psycopg_pool.ConnectionPool(dsn(nom), min_size=1, max_size=3, open=True)
    monkeypatch.setattr(migrations, "connexion", pool.connection)
    try:
        yield pool
    finally:
        pool.close()
        supprimer_base(nom)


def photo_schema(pool):
    """Tout ce qui decrit le schema : colonnes, index, contraintes, et le nombre de lignes de chaque table."""
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT table_name, column_name, data_type, is_nullable, coalesce(column_default, '')
                       FROM information_schema.columns WHERE table_schema='public' ORDER BY 1, 2""")
        colonnes = cur.fetchall()
        cur.execute("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY 1, 2")
        index = cur.fetchall()
        cur.execute("""SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid)
                       FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
                       WHERE n.nspname='public' ORDER BY 1, 2""")
        contraintes = cur.fetchall()
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")
        lignes = {}
        for (t,) in cur.fetchall():
            cur.execute(f'SELECT count(*) FROM "{t}"')
            lignes[t] = cur.fetchone()[0]
    return {"colonnes": colonnes, "index": index, "contraintes": contraintes, "lignes": lignes}


def versions(pool):
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT version FROM schema_version ORDER BY version")
        return [r[0] for r in cur.fetchall()]


NUMEROS = [n for n, _, _ in migrations.ETAPES]


def test_numeros_des_etapes_consecutifs():
    """Les etapes vont de 1 a la derniere, sans trou ni doublon."""
    assert NUMEROS == list(range(1, len(NUMEROS) + 1)), f"Numéros d'étapes : {NUMEROS}"


def test_base_vide_passe_toutes_les_etapes(monkeypatch):
    with base_temporaire("hubtest_migr_vide", monkeypatch) as pool:
        migrations.migrer()
        assert versions(pool) == NUMEROS


def test_relancer_les_migrations_ne_change_rien(monkeypatch):
    with base_temporaire("hubtest_migr_double", monkeypatch) as pool:
        migrations.migrer()
        avant = photo_schema(pool)
        migrations.migrer()
        assert photo_schema(pool) == avant
        assert versions(pool) == NUMEROS


def test_chaque_etape_rejouee_ne_change_rien(monkeypatch):
    """Plus exigeant : chaque etape, rejouee a la main sur une base a jour, ne cree ni doublon ni changement."""
    with base_temporaire("hubtest_migr_rejeu", monkeypatch) as pool:
        migrations.migrer()
        avant = photo_schema(pool)
        with pool.connection() as conn, conn.cursor() as cur:
            for numero, description, fonction in migrations.ETAPES:
                fonction(cur)
            conn.commit()
        assert photo_schema(pool) == avant


@pytest.mark.parametrize("arret", [1, 5, 9, 13, max(1, len(NUMEROS) - 1)])
def test_base_arretee_en_cours_de_route_monte_jusqu_a_la_derniere(monkeypatch, arret):
    """Une base restee a l'etape N (vieille sauvegarde restauree) arrive au meme schema qu'une base neuve."""
    with base_temporaire("hubtest_migr_ref", monkeypatch) as pool_ref:
        migrations.migrer()
        attendu = photo_schema(pool_ref)
    with base_temporaire(f"hubtest_migr_arret{arret}", monkeypatch) as pool:
        toutes = list(migrations.ETAPES)
        monkeypatch.setattr(migrations, "ETAPES", toutes[:arret])
        migrations.migrer()
        assert versions(pool) == NUMEROS[:arret]
        monkeypatch.setattr(migrations, "ETAPES", toutes)
        migrations.migrer()
        assert versions(pool) == NUMEROS
        assert photo_schema(pool) == attendu


def test_etapes_deja_appliquees_inchangees():
    """Anti-regression : le code d'une etape deja appliquee ne doit jamais changer (regle n° 1 de migrations.py).
    Chaque etape est comparee a son empreinte enregistree dans reference/empreintes_migrations.json."""
    if not os.path.exists(REFERENCE):
        pytest.fail("Référence absente : lance une fois « tests-hub.sh references » (shell root du serveur) "
                    "pour enregistrer les empreintes des étapes actuelles.")
    with open(REFERENCE, encoding="utf-8") as f:
        ref = json.load(f)
    modifiees, nouvelles = [], []
    for numero, description, fonction in migrations.ETAPES:
        e = empreintes.empreinte_etape(fonction)
        connue = ref.get("etapes", {}).get(str(numero))
        if connue is None:
            nouvelles.append(numero)
        elif connue != e:
            modifiees.append(numero)
    message = []
    if modifiees:
        message.append(f"Étape(s) {modifiees} MODIFIÉE(S) alors qu'elles sont déjà appliquées : crée une nouvelle "
                       f"étape à la place (règle n° 1 de migrations.py).")
    if nouvelles:
        message.append(f"Étape(s) {nouvelles} sans empreinte de référence : une fois le lot validé, lance "
                       f"« tests-hub.sh references » pour l'enregistrer.")
    assert not message, " ".join(message)
