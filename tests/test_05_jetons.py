"""2. Securite — jetons d'API (acces.py)."""
import pytest

import acces
from conftest import client_jeton, compter, empreinte, executer, lignes_journal


def test_jeton_affiche_une_seule_fois_et_seule_l_empreinte_en_base(connecte):
    r = connecte.post("/api/jetons", json={"nom": "Robot", "droits": "lecture"})
    assert r.status_code == 200
    jeton = r.json()["jeton"]
    assert jeton.startswith("hub_")
    ligne = executer("SELECT row_to_json(j)::text, hash FROM jeton_api j")[0]
    assert ligne[1] == empreinte(jeton)
    assert jeton not in ligne[0]
    assert jeton not in connecte.get("/api/jetons").text


def test_jeton_lecture(jeton):
    c = client_jeton(jeton("lecture")[0])
    assert c.get("/api/objets").status_code == 200
    assert c.post("/api/objets", json={"nom": "x"}).status_code == 403
    assert c.delete("/api/objets/1").status_code == 403
    assert compter("objet") == 0


def test_jeton_proposition_ecriture_mise_en_attente(jeton):
    c = client_jeton(jeton("proposition")[0])
    assert c.get("/api/objets").status_code == 200
    r = c.post("/api/objets", json={"nom": "Vélo"})
    assert r.status_code == 202
    assert r.json()["statut"] == "en_attente"
    assert compter("objet") == 0
    assert compter("proposition", "statut='en_attente' AND methode='POST' AND chemin='/api/objets'") == 1


def test_jeton_ecriture(jeton):
    c = client_jeton(jeton("ecriture")[0])
    assert c.post("/api/objets", json={"nom": "Vélo"}).status_code == 200
    assert compter("objet") == 1


ZONES_INTERDITES = [
    ("GET", "/api/jetons"), ("POST", "/api/jetons"), ("DELETE", "/api/jetons/1"),
    ("GET", "/api/journal-actions"),
    ("GET", "/api/montre/connecter"), ("GET", "/api/montre/callback"),
    ("GET", "/api/appli-sport/connecter"), ("GET", "/api/appli-sport/callback"),      # lot 46
    ("GET", "/api/navi/conversations"), ("POST", "/api/navi/message"), ("DELETE", "/api/navi/conversations/1"),
    ("GET", "/api/propositions"), ("POST", "/api/propositions/1/accepter"), ("POST", "/api/propositions/1/refuser"),
    ("DELETE", "/api/corbeille/1"), ("DELETE", "/api/corbeille"), ("DELETE", "/api/obsidian/corbeille"),
    ("GET", "/"), ("GET", "/index.html"),
]


@pytest.mark.parametrize("methode,chemin", ZONES_INTERDITES)
def test_zones_interdites_a_tout_jeton(jeton, methode, chemin):
    c = client_jeton(jeton("ecriture")[0])
    r = c.request(methode, chemin, json={} if methode in ("POST", "PUT") else None)
    assert r.status_code == 403, f"{methode} {chemin} : {r.status_code}"


@pytest.mark.parametrize("methode,chemin", [(m, c) for m, c in ZONES_INTERDITES if c.startswith("/api/")])
def test_portier_refuse_les_zones_interdites_lui_meme(methode, chemin):
    """Premiere barriere (acces.jeton_autorise), verifiee seule : certains modules ont une deuxieme
    barriere qui masquerait sa disparition dans le test precedent."""
    for droits in ("lecture", "proposition", "ecriture"):
        decision, _ = acces.jeton_autorise({"id": 1, "nom": "x", "droits": droits}, methode, chemin)
        assert decision == "refus", f"{droits} {methode} {chemin} : {decision}"


def test_zone_auth_interdite_aux_jetons():
    """Les chemins /api/auth/... publics ignorent le jeton ; tout autre /api/auth/... lui est refuse."""
    infos = {"id": 1, "nom": "x", "droits": "ecriture"}
    for methode in ("GET", "POST"):
        assert acces.jeton_autorise(infos, methode, "/api/auth/autre")[0] == "refus"


def test_jeton_suit_seulement_ses_propositions(jeton):
    a = client_jeton(jeton("proposition", "Robot A")[0])
    b = client_jeton(jeton("proposition", "Robot B")[0])
    pid = a.post("/api/objets", json={"nom": "x"}).json()["proposition_id"]
    r = a.get(f"/api/propositions/{pid}")
    assert r.status_code == 200 and r.json()["statut"] == "en_attente"
    assert b.get(f"/api/propositions/{pid}").status_code == 404
    assert a.get("/api/propositions").status_code == 403


def test_jeton_revoque_refuse_immediatement(connecte, jeton):
    texte, jid = jeton("ecriture")
    c = client_jeton(texte)
    assert c.get("/api/objets").status_code == 200            # le jeton est maintenant en cache
    assert connecte.delete(f"/api/jetons/{jid}").status_code == 200
    assert c.get("/api/objets").status_code == 401


def test_jeton_revoque_ailleurs_refuse_au_plus_tard_apres_60_s(jeton):
    """Revocation faite hors de ce processus : le cache peut l'ignorer, mais au plus 60 s."""
    texte, jid = jeton("ecriture")
    c = client_jeton(texte)
    assert c.get("/api/objets").status_code == 200
    executer("UPDATE jeton_api SET revoque_le=now() WHERE id=%s", (jid,), lire=False)
    emp = empreinte(texte)
    instant, *reste = acces._cache[emp]
    acces._cache[emp] = (instant - acces._CACHE_S - 1, *reste)      # 61 s plus tard
    assert c.get("/api/objets").status_code == 401


@pytest.mark.parametrize("texte", ["hub_inconnu", "hub_" + "x" * 250, "sans_prefixe", ""])
def test_jeton_invalide(client, texte):
    r = client.get("/api/objets", headers={"Authorization": "Bearer " + texte})
    assert r.status_code == 401
    if texte:
        assert ("jeton invalide", "GET", "/api/objets", 401) in lignes_journal("jeton invalide")


def test_deux_jetons_actifs_pas_le_meme_nom(connecte):
    """P2."""
    assert connecte.post("/api/jetons", json={"nom": "Robot", "droits": "lecture"}).status_code == 200
    assert connecte.post("/api/jetons", json={"nom": "robot", "droits": "lecture"}).status_code == 400
