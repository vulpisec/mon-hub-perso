"""2. Securite — authentification (auth.py)."""
import datetime
import secrets
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import auth
from conftest import MDP, compter, empreinte, executer, nouveau_client


def _connexion(client, mdp, ip="10.0.0.1"):
    return client.post("/api/auth/login", json={"mot_de_passe": mdp}, headers={"X-Forwarded-For": ip})


@pytest.fixture
def sans_attente(monkeypatch):
    """Le freinage attend jusqu'a 30 s par essai : on note les attentes au lieu de dormir."""
    attentes = []
    monkeypatch.setattr(auth.time, "sleep", lambda s: attentes.append(s))
    return attentes


# --- Premier lancement --------------------------------------------------------
def test_premier_mot_de_passe_une_seule_fois(client):
    r = client.post("/api/auth/setup", json={"mot_de_passe": MDP})
    assert r.status_code == 200
    assert auth.AUTH_COOKIE in r.cookies
    r2 = nouveau_client().post("/api/auth/setup", json={"mot_de_passe": "un autre mot de passe long"})
    assert r2.status_code == 400
    assert compter("auth") == 1
    # Le mot de passe d'origine est toujours le bon.
    assert _connexion(nouveau_client(), MDP).status_code == 200


def test_mot_de_passe_trop_court_refuse(client):
    r = client.post("/api/auth/setup", json={"mot_de_passe": "court12345"})
    assert r.status_code == 400
    assert compter("auth") == 0
    assert compter("session") == 0


# --- Connexion --------------------------------------------------------------------
def test_bonne_connexion_cookie_protege(client, mdp):
    r = _connexion(client, mdp)
    assert r.status_code == 200
    entete = r.headers["set-cookie"].lower()
    assert entete.startswith(auth.AUTH_COOKIE + "=")
    assert "httponly" in entete
    assert "secure" in entete
    assert "samesite=lax" in entete
    assert "path=/" in entete


def test_mauvais_mot_de_passe(client, mdp, sans_attente):
    r = _connexion(client, "pas le bon mot de passe")
    assert r.status_code == 401
    assert compter("session") == 0
    assert auth.AUTH_COOKIE not in r.cookies


def test_seule_l_empreinte_de_session_est_en_base(client, mdp):
    r = _connexion(client, mdp)
    jeton = r.cookies[auth.AUTH_COOKIE]
    en_base = [x[0] for x in executer("SELECT token FROM session")]
    assert en_base == [empreinte(jeton)]
    assert jeton not in en_base


def test_empreinte_en_base_inutilisable_comme_cookie(client, mdp):
    """Lot 46 : une empreinte lue dans la base (ou une sauvegarde) n'ouvre pas le hub, et la session reste intacte."""
    r = _connexion(client, mdp)
    en_base = executer("SELECT token FROM session")[0][0]
    auth._sessions_cache.clear()
    voleur = nouveau_client()
    voleur.cookies.set(auth.AUTH_COOKIE, en_base)
    assert voleur.get("/api/objets").status_code == 401
    voleur.post("/api/auth/logout")
    assert executer("SELECT token FROM session")[0][0] == empreinte(r.cookies[auth.AUTH_COOKIE])


def test_hachage_faible_renforce_a_la_connexion(client):
    sel, h, it = auth._hacher_mdp(MDP, iterations=1000)
    executer("INSERT INTO auth (id, algo, salt, hash, iterations) VALUES (1, 'pbkdf2_sha256', %s, %s, %s)",
             (sel, h, it), lire=False)
    assert _connexion(client, MDP).status_code == 200
    assert executer("SELECT iterations FROM auth")[0][0] == auth.PBKDF2_ITER
    # Le meme mot de passe fonctionne toujours apres le renforcement.
    assert _connexion(nouveau_client(), MDP).status_code == 200


def test_deconnexion_immediate(client, mdp):
    r = _connexion(client, mdp)
    assert client.get("/api/objets").status_code == 200      # la session est aussi en cache
    assert client.post("/api/auth/logout").status_code == 200
    assert compter("session") == 0
    autre = nouveau_client()
    autre.cookies.set(auth.AUTH_COOKIE, r.cookies[auth.AUTH_COOKIE])
    assert autre.get("/api/objets").status_code == 401


def test_session_expiree_refusee(client):
    jeton = secrets.token_urlsafe(32)
    executer("INSERT INTO session (token, expire) VALUES (%s, now() - interval '1 minute')",
             (empreinte(jeton),), lire=False)
    client.cookies.set(auth.AUTH_COOKIE, jeton)
    assert client.get("/api/objets").status_code == 401


def test_cookie_absurde_refuse(client):
    client.cookies.set(auth.AUTH_COOKIE, "x" * 500)
    assert client.get("/api/objets").status_code == 401


# --- Freinage des essais -----------------------------------------------------------
def test_freinage_par_adresse(client, mdp, sans_attente):
    for _ in range(auth.ESSAIS_MAX_IP):
        assert _connexion(client, "mauvais mot de passe", ip="10.0.0.1").status_code == 401
    # 11e essai, meme avec le bon mot de passe : refuse.
    assert _connexion(client, mdp, ip="10.0.0.1").status_code == 429
    # Une autre adresse n'est pas bloquee.
    assert _connexion(nouveau_client(), mdp, ip="10.0.0.2").status_code == 200


def test_freinage_global(client, mdp, sans_attente):
    for i in range(auth.ESSAIS_MAX_TOTAL):
        ip = f"10.0.1.{i // auth.ESSAIS_MAX_IP}"
        assert _connexion(client, "mauvais mot de passe", ip=ip).status_code == 401
    assert _connexion(nouveau_client(), mdp, ip="10.0.9.9").status_code == 429


def test_blocage_general_laisse_entrer_une_adresse_connue(client, mdp, sans_attente):
    """Lot 46 : 30 echecs venus d'ailleurs ne ferment pas la porte a une adresse deja connectee avec succes."""
    assert _connexion(nouveau_client(), mdp, ip="10.0.8.8").status_code == 200
    for i in range(auth.ESSAIS_MAX_TOTAL):
        assert _connexion(client, "mauvais mot de passe", ip=f"10.0.1.{i // auth.ESSAIS_MAX_IP}").status_code == 401
    assert _connexion(nouveau_client(), mdp, ip="10.0.9.9").status_code == 429      # inconnue : refusee
    assert _connexion(nouveau_client(), mdp, ip="10.0.8.8").status_code == 200      # connue : entre
    # Elle garde sa propre limite.
    for _ in range(auth.ESSAIS_MAX_IP):
        assert _connexion(client, "mauvais mot de passe", ip="10.0.8.8").status_code == 401
    assert _connexion(nouveau_client(), mdp, ip="10.0.8.8").status_code == 429


def test_essais_simultanes_comptes_avant_verification(mdp, sans_attente, monkeypatch):
    """Lot 46 : 30 essais envoyes en meme temps par une adresse -> 10 mots de passe examines, pas plus."""
    examines, refus, fin = [], [], threading.Event()

    def verifier(_):
        examines.append(1)
        fin.wait(5)               # tous les essais sont en cours en meme temps
        return False

    def essai():
        try:
            auth.auth_login(SimpleNamespace(headers={"x-forwarded-for": "10.0.4.1"}, client=None), {"mot_de_passe": "faux"})
        except HTTPException as e:
            if e.status_code == 429:
                refus.append(1)
                if len(refus) == 30 - auth.ESSAIS_MAX_IP:
                    fin.set()

    monkeypatch.setattr(auth, "_verifier_mdp", verifier)
    fils = [threading.Thread(target=essai) for _ in range(30)]
    [f.start() for f in fils]
    [f.join(20) for f in fils]
    assert len(examines) == auth.ESSAIS_MAX_IP and len(refus) == 30 - auth.ESSAIS_MAX_IP


def test_panne_de_base_pas_comptee_comme_echec(mdp, monkeypatch):
    def panne(_):
        raise RuntimeError("base injoignable")
    monkeypatch.setattr(auth, "_verifier_mdp", panne)
    with pytest.raises(RuntimeError):
        auth.auth_login(SimpleNamespace(headers={"x-forwarded-for": "10.0.4.2"}, client=None), {"mot_de_passe": "x"})
    assert not auth._echecs.get("10.0.4.2") and not auth._echecs.get("*")


def test_connexion_reussie_remet_le_compteur_de_l_adresse_a_zero(client, mdp, sans_attente):
    for _ in range(5):
        _connexion(client, "mauvais mot de passe", ip="10.0.2.1")
    assert _connexion(client, mdp, ip="10.0.2.1").status_code == 200
    for _ in range(auth.ESSAIS_MAX_IP - 1):
        assert _connexion(client, "mauvais mot de passe", ip="10.0.2.1").status_code == 401
    # Sans remise a zero, on aurait 14 echecs et un refus (429).
    assert _connexion(client, mdp, ip="10.0.2.1").status_code == 200


def test_echecs_au_dela_du_quatrieme_retardes(client, mdp, sans_attente):
    """P2 : 2 s, 4 s, 8 s, 16 s puis 30 s au plus."""
    for _ in range(8):
        _connexion(client, "mauvais mot de passe", ip="10.0.3.1")
    assert sans_attente == [2, 4, 8, 16]
    _connexion(client, "mauvais mot de passe", ip="10.0.3.2")      # 9e echec au total
    assert sans_attente[-1] == 30
