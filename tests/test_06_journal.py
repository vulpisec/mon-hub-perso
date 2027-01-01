"""2. Securite — journal des actions."""
import acces
from conftest import client_jeton, executer, lignes_journal


def test_ecriture_avec_session_notee(connecte):
    connecte.post("/api/objets", json={"nom": "Montre"})
    assert ("moi", "POST", "/api/objets", 200) in lignes_journal("moi")


def test_lecture_avec_session_non_notee(connecte):
    connecte.get("/api/objets")
    assert lignes_journal("moi") == []


def test_tout_appel_par_jeton_note(jeton):
    texte, _ = jeton("lecture", "Robot")
    client_jeton(texte).get("/api/objets")
    assert ("jeton:Robot", "GET", "/api/objets", 200) in lignes_journal("jeton:Robot")


def test_echecs_d_authentification_notes(client, mdp):
    client.post("/api/auth/login", json={"mot_de_passe": "pas le bon"})
    assert ("connexion", "POST", "/api/auth/login", 401) in lignes_journal("connexion")
    client.get("/api/objets", headers={"Authorization": "Bearer hub_faux"})
    assert ("jeton invalide", "GET", "/api/objets", 401) in lignes_journal("jeton invalide")


def test_contenu_des_requetes_jamais_dans_le_journal(client, connecte, mdp, jeton):
    secret_mdp = "MotDePasseSecretTest-987"
    secret_donnee = "DonneeSecreteTest-654"
    client.post("/api/auth/login", json={"mot_de_passe": secret_mdp})
    connecte.post("/api/objets", json={"nom": secret_donnee})
    client_jeton(jeton("proposition")[0]).post("/api/objets", json={"nom": secret_donnee})
    tout = " ".join(r[0] for r in executer("SELECT row_to_json(j)::text FROM journal_action j"))
    assert tout, "le journal devrait contenir des lignes"
    assert secret_mdp not in tout
    assert secret_donnee not in tout
    assert mdp not in tout


def test_panne_du_journal_ne_bloque_pas_l_action(connecte, monkeypatch):
    """P2 : si le journal ne peut pas ecrire, l'action se fait quand meme."""
    def en_panne():
        raise RuntimeError("journal en panne (simulée)")
    monkeypatch.setattr(acces, "connexion", en_panne)
    acces.noter("moi", "POST", "/x", 200)                       # ne leve pas d'exception
    assert connecte.post("/api/objets", json={"nom": "Malgré la panne"}).status_code == 200
    assert executer("SELECT nom FROM objet") == [("Malgré la panne",)]


def test_lignes_de_plus_d_un_an_purgees():
    """P2."""
    executer("INSERT INTO journal_action (quand, acteur, methode, chemin) VALUES "
             "(now() - interval '366 days', 'moi', 'POST', '/vieux'), (now() - interval '10 days', 'moi', 'POST', '/recent')",
             lire=False)
    acces.purger_journal()
    assert [r[0] for r in executer("SELECT chemin FROM journal_action")] == ["/recent"]
