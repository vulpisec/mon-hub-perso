"""Socle des tests automatiques du hub (lot 27).

Ce fichier est lu par pytest avant tous les tests. Il :
  1. refuse de tourner ailleurs que sur une base de TEST (nom en « hubtest… », serveur autre que « db ») ;
  2. coupe tout acces reseau sortant : un test qui tenterait de joindre une montre, Open-Meteo,
     Ollama... recoit une erreur reseau, comme si le service etait injoignable ;
  3. recree la base de test vide, puis la remplit avec migrations.py (comme au demarrage du hub) ;
  4. fournit les « fixtures » utilisees par les tests : client web, session ouverte, jetons, SQL.

Lot 50 : les tests peuvent tourner a plusieurs en meme temps (pytest-xdist, « -n »). Chaque
processus a alors sa propre base (hubtest_gw0, hubtest_gw1...), son propre dossier de donnees et
son propre coffre de test : aucun ne voit ce que fait le voisin.

Entre deux tests, toutes les tables sont videes puis les donnees de depart des migrations
(categories, calendriers, compteurs...) sont remises : chaque test part d'un hub neuf.
"""
import functools
import hashlib
import json
import os
import shutil
import socket
import sys
import time

import psycopg
import pytest

# ---------------------------------------------------------------------------
# 1. Garde-fous : jamais la vraie base
# ---------------------------------------------------------------------------
NOM_BASE = os.environ.get("POSTGRES_DB", "")
HOTE_BASE = os.environ.get("POSTGRES_HOST", "db")
if os.environ.get("HUB_TESTS") != "1" or not NOM_BASE.startswith("hubtest") or HOTE_BASE == "db":
    raise SystemExit("Tests refusés : ils ne tournent que dans le conteneur de test (HUB_TESTS=1), sur une base "
                     "« hubtest… » qui n'est pas le serveur « db » (la vraie base du hub). Lance-les avec tests-hub.sh.")

# Lot 50 : numero du processus (« gw0 », « gw1 »...) quand les tests tournent en parallele, vide sinon.
PROCESSUS = os.environ.get("PYTEST_XDIST_WORKER", "")
DOSSIERS_PARALLELES = "/tmp/hub-tests-paralleles"
DONNEES_HUB = "/app/data"                       # dossier de donnees ecrit dans le code du hub
if PROCESSUS:
    NOM_BASE = f"{NOM_BASE}_{PROCESSUS}"
    # A poser avant l'import du hub, qui lit ces variables au chargement.
    os.environ["POSTGRES_DB"] = NOM_BASE
    os.environ["OBSIDIAN_DIR"] = f"{DOSSIERS_PARALLELES}/{PROCESSUS}/obsidian-test"

os.environ["HUB_SERVICE_EXTERNE"] = "monbot:8080"      # service hors de la pile surveillé par l'écran réseau (reseau.py)
APP_DIR = os.environ.get("HUB_APP_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = f"{DOSSIERS_PARALLELES}/{PROCESSUS}/data" if PROCESSUS else DONNEES_HUB
COFFRE_TEST = os.environ.get("OBSIDIAN_DIR", "")      # /tmp/obsidian-test dans le conteneur de test
MDP = "phrase de passe de test 2026"            # mot de passe utilise par les tests (12 caracteres et plus)

# ---------------------------------------------------------------------------
# 2. Rien ne sort de la machine
# ---------------------------------------------------------------------------
_connect_origine = socket.socket.connect
_connect_ex_origine = socket.socket.connect_ex
_AUTORISES = {"127.0.0.1", "::1", "localhost"}
try:
    _AUTORISES |= {a[4][0] for a in socket.getaddrinfo(HOTE_BASE, None)}
except OSError:
    pass


class ReseauInterdit(OSError):
    """Levee quand le code du hub essaie de sortir pendant les tests."""


APPELS_BLOQUES = []


def _autorise(sock, adresse):
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    hote = adresse[0] if isinstance(adresse, tuple) else adresse
    return hote in _AUTORISES


def _connect(self, adresse):
    if not _autorise(self, adresse):
        APPELS_BLOQUES.append(adresse)
        raise ReseauInterdit(f"Tests : connexion réseau bloquée vers {adresse}")
    return _connect_origine(self, adresse)


def _connect_ex(self, adresse):
    if not _autorise(self, adresse):
        APPELS_BLOQUES.append(adresse)
        raise ReseauInterdit(f"Tests : connexion réseau bloquée vers {adresse}")
    return _connect_ex_origine(self, adresse)


socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex

# Lot 50 : le hachage du mot de passe est lent expres (600 000 tours). Le vrai calcul est fait une fois ;
# redemande avec exactement les memes entrees (essais repetes d'un test), son resultat est repris.
hashlib.pbkdf2_hmac = functools.lru_cache(maxsize=512)(hashlib.pbkdf2_hmac)

# ---------------------------------------------------------------------------
# 3. Base de test neuve, remplie par migrations.py
# ---------------------------------------------------------------------------
DSN_BASE = (f"host={HOTE_BASE} port={os.environ.get('POSTGRES_PORT', '5432')} "
            f"user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']}")


def dsn(nom_base):
    return f"{DSN_BASE} dbname={nom_base}"


def recreer_base(nom):
    """Supprime puis recree une base de test (uniquement « hubtest… »)."""
    assert nom.startswith("hubtest")
    for essai in range(30):
        try:
            with psycopg.connect(dsn("postgres"), autocommit=True) as c:
                c.execute(f'DROP DATABASE IF EXISTS "{nom}" WITH (FORCE)')
                c.execute(f'CREATE DATABASE "{nom}"')
            return
        except psycopg.OperationalError:
            if essai == 29:
                raise
            time.sleep(1)


def supprimer_base(nom):
    assert nom.startswith("hubtest")
    with psycopg.connect(dsn("postgres"), autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{nom}" WITH (FORCE)')


def _vider_donnees():
    """Dossier de donnees temporaire du conteneur de test : vide au debut de chaque test."""
    if os.path.isdir(DATA_DIR):
        for nom in os.listdir(DATA_DIR):
            p = os.path.join(DATA_DIR, nom)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    for d in ("fichiers", "photos/miniatures", "sport_fit", "corbeille"):
        os.makedirs(os.path.join(DATA_DIR, d), exist_ok=True)
    # Coffre Obsidian de test (lot 28) : vide au debut de chaque test, jamais le vrai coffre.
    if COFFRE_TEST.startswith("/tmp/"):
        shutil.rmtree(COFFRE_TEST, ignore_errors=True)
        os.makedirs(COFFRE_TEST, exist_ok=True)


recreer_base(NOM_BASE)
os.chdir(APP_DIR)
sys.path.insert(0, APP_DIR)
_vider_donnees()

import db            # noqa: E402  (apres les garde-fous, volontairement)
import migrations    # noqa: E402

db.ouvrir_pool()
migrations.migrer()

import main          # noqa: E402
import auth          # noqa: E402
import acces         # noqa: E402
import reseau        # noqa: E402


def _deplacer_dossiers_du_hub():
    """En parallele, les chemins « /app/data/... » des modules du hub pointent vers le dossier du processus."""
    for module in list(sys.modules.values()):
        fichier = getattr(module, "__file__", None) or ""
        if os.path.dirname(os.path.abspath(fichier)) != os.path.abspath(APP_DIR):
            continue
        for nom, valeur in list(vars(module).items()):
            if isinstance(valeur, str) and (valeur + "/").startswith(DONNEES_HUB + "/"):
                setattr(module, nom, DATA_DIR + valeur[len(DONNEES_HUB):])


def _contenu_donnees_hub():
    return sorted(os.path.join(racine, n) for racine, d, f in os.walk(DONNEES_HUB) for n in d + f)


if PROCESSUS:
    _deplacer_dossiers_du_hub()
_DONNEES_HUB_AU_DEPART = _contenu_donnees_hub()

from fastapi.testclient import TestClient    # noqa: E402

HOTE = "testserver"
ORIGINE = "https://" + HOTE


# ---------------------------------------------------------------------------
# 4. Fixtures
# ---------------------------------------------------------------------------
def executer(sql, params=(), lire=True):
    """SQL direct sur la base de test (valide aussitot)."""
    with db.connexion() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        r = cur.fetchall() if lire and cur.description else None
        conn.commit()
    return r


def compter(table, condition="TRUE", params=()):
    return executer(f"SELECT count(*) FROM {table} WHERE {condition}", params)[0][0]


def empreinte(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _tables_a_vider(cur):
    """Tables qui ont servi : au moins une ligne, ou un compteur d'identifiants deja avance (lot 50).
    Les autres sont deja comme neuves : les vider aussi prenait l'essentiel du temps entre deux tests."""
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'schema_version'")
    tables = [t for (t,) in cur.fetchall()]
    cur.execute(" UNION ALL ".join(f"SELECT '{t}' WHERE EXISTS (SELECT 1 FROM \"{t}\")" for t in tables))
    servies = {t for (t,) in cur.fetchall()}
    cur.execute("""SELECT t.relname FROM pg_sequences s
                   JOIN pg_class q ON q.relname = s.sequencename AND q.relnamespace = 'public'::regnamespace
                   JOIN pg_depend d ON d.objid = q.oid AND d.classid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
                   JOIN pg_class t ON t.oid = d.refobjid
                   WHERE s.schemaname = 'public' AND s.last_value IS NOT NULL""")
    servies |= {t for (t,) in cur.fetchall()}
    return [t for t in tables if t in servies]


@pytest.fixture(autouse=True)
def hub_neuf():
    """Avant chaque test : tables videes, donnees de depart remises, caches et fichiers effaces."""
    with db.connexion() as conn, conn.cursor() as cur:
        tables = _tables_a_vider(cur)
        if tables:
            cur.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE")
        for _, _, fonction in migrations.ETAPES:
            fonction(cur)
        conn.commit()
    auth._sessions_cache.clear()
    auth._echecs.clear()
    auth._prevenu.clear()
    reseau._recherches.clear()
    acces._cache.clear()
    _vider_donnees()
    APPELS_BLOQUES.clear()
    yield
    if PROCESSUS:
        # Un chemin qui echapperait a _deplacer_dossiers_du_hub serait partage entre les processus.
        assert _contenu_donnees_hub() == _DONNEES_HUB_AU_DEPART, \
            f"écriture dans {DONNEES_HUB}, partagé entre les tests en parallèle : voir _deplacer_dossiers_du_hub"


@pytest.fixture
def app():
    return main.app


def nouveau_client(**entetes):
    return TestClient(main.app, base_url=ORIGINE, follow_redirects=False, headers=entetes or None)


@pytest.fixture
def client():
    """Navigateur sans session."""
    return nouveau_client()


@pytest.fixture
def connecte():
    """Navigateur avec une session ouverte (comme toi, connecte dans le hub)."""
    c = nouveau_client()
    c.cookies.set(auth.AUTH_COOKIE, auth._creer_session())
    return c


@pytest.fixture
def mdp():
    """Mot de passe du hub defini (premier lancement deja fait)."""
    auth._definir_mdp(MDP)
    return MDP


@pytest.fixture
def jeton():
    """Fabrique de jetons d'API : jeton("lecture", "Robot") -> (texte du jeton, id)."""
    session = nouveau_client()
    session.cookies.set(auth.AUTH_COOKIE, auth._creer_session())

    def fabriquer(droits="lecture", nom=None):
        r = session.post("/api/jetons", json={"nom": nom or f"Test {droits} {time.monotonic_ns()}", "droits": droits})
        assert r.status_code == 200, r.text
        return r.json()["jeton"], r.json()["id"]
    return fabriquer


CODE = "274093"


def choisir_code(code=CODE):
    """Code de la tablette (lot 59), pose directement en base ; hachage leger pour aller vite."""
    sel, hache, n = auth._hacher_mdp(code, iterations=1000)
    executer("INSERT INTO code_tablette (id, salt, hash, iterations) VALUES (1,%s,%s,%s) "
             "ON CONFLICT (id) DO UPDATE SET salt=EXCLUDED.salt, hash=EXCLUDED.hash, essais=0", (sel, hache, n), lire=False)


def client_jeton(texte):
    return nouveau_client(Authorization="Bearer " + texte)


def lignes_journal(acteur=None):
    if acteur:
        return executer("SELECT acteur, methode, chemin, statut FROM journal_action WHERE acteur=%s ORDER BY id", (acteur,))
    return executer("SELECT acteur, methode, chemin, statut FROM journal_action ORDER BY id")


def json_ou_texte(r):
    try:
        return r.json()
    except (ValueError, json.JSONDecodeError):
        return r.text
