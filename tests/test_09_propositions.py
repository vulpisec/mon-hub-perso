"""3. Protection des donnees — propositions (propositions.py)."""
import propositions
from conftest import client_jeton, compter, executer, lignes_journal


def _proposer(jeton, nom="Robot", corps=None):
    c = client_jeton(jeton("proposition", nom)[0])
    r = c.post("/api/objets?source=test", json=corps or {"nom": "Vélo de route"})
    assert r.status_code == 202, r.text
    return r.json()["proposition_id"]


def test_proposition_enregistree_sans_etre_executee(jeton):
    pid = _proposer(jeton)
    methode, chemin, query, ctype, corps, statut = executer(
        "SELECT methode, chemin, query, content_type, corps, statut FROM proposition WHERE id=%s", (pid,))[0]
    assert (methode, chemin, query, statut) == ("POST", "/api/objets", "source=test", "en_attente")
    assert ctype.startswith("application/json")
    assert b"V\xc3\xa9lo de route" in bytes(corps)
    assert compter("objet") == 0


def test_accepter_rejoue_la_requete_au_nom_du_jeton(connecte, jeton):
    pid = _proposer(jeton, "Robot")
    r = connecte.post(f"/api/propositions/{pid}/accepter")
    assert r.status_code == 200 and r.json()["statut"] == "acceptee", r.text
    assert executer("SELECT nom FROM objet") == [("Vélo de route",)]
    assert ("jeton:Robot (validé)", "POST", "/api/objets", 200) in lignes_journal("jeton:Robot (validé)")
    statut, corps = executer("SELECT statut, corps FROM proposition WHERE id=%s", (pid,))[0]
    assert statut == "acceptee" and corps is None


def test_refuser_ne_modifie_rien(connecte, jeton):
    pid = _proposer(jeton)
    assert connecte.post(f"/api/propositions/{pid}/refuser").status_code == 200
    assert compter("objet") == 0
    assert executer("SELECT statut FROM proposition WHERE id=%s", (pid,)) == [("refusee",)]


def test_une_proposition_ne_s_accepte_qu_une_fois(connecte, jeton):
    pid = _proposer(jeton)
    assert connecte.post(f"/api/propositions/{pid}/accepter").status_code == 200
    assert connecte.post(f"/api/propositions/{pid}/accepter").status_code == 404
    assert connecte.post(f"/api/propositions/{pid}/refuser").status_code == 404
    assert compter("objet") == 1


def test_corps_trop_gros_refuse(jeton):
    c = client_jeton(jeton("proposition")[0])
    r = c.post("/api/objets", content=b"x" * (propositions.TAILLE_MAX + 1),
               headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 413
    assert compter("proposition") == 0


def test_propositions_de_plus_de_7_jours_expirent(jeton):
    """P2."""
    vieille = _proposer(jeton, "Robot A")
    recente = _proposer(jeton, "Robot B")
    executer("UPDATE proposition SET cree_le = now() - interval '8 days' WHERE id=%s", (vieille,), lire=False)
    propositions.expirer()
    assert executer("SELECT id, statut FROM proposition ORDER BY id") == [(vieille, "expiree"), (recente, "en_attente")]


def test_nouvelle_proposition_alerte(jeton):
    """P2 : la cloche s'allume tout de suite (alerte « attention »)."""
    _proposer(jeton)
    assert executer("SELECT niveau, module FROM alerte WHERE resolue_le IS NULL AND cle LIKE 'ia:propositions:%%'") \
        == [("attention", "ia")]
