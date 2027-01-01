"""Lot 41 — la prise MCP de Navi (navi_prise.py) : qui y accede, et ce qui peut en sortir.

Chaque domaine recoit une donnee « temoin » reconnaissable. Le test central appelle TOUS les outils
offerts et verifie qu'aucun temoin d'un domaine ferme n'apparait dans les reponses.
"""
import datetime
import json

import pytest

import acces
import migrations
import navi
import navi_prise
import resume
from conftest import client_jeton, compter, executer, lignes_journal, nouveau_client
from test_11_navi import FICHE_NADIA, ecrire_note, notes_du_coffre

AUJ = datetime.date.today()
TEMOINS_FERMES = {
    "agenda_travail": ["Audit Zorglub", "Salle Quantique", "Comite Bidule"],
    "finance": ["Virement Tartempion", "4321"],
    "contacts": ["Nadia", "0611223344"],
    "notes": ["Procedure Pare-feu", "secret-du-client"],
    "maison": ["Montre Oméga"],
}
TOUS_FERMES = [t for l in TEMOINS_FERMES.values() for t in l]


@pytest.fixture(autouse=True)
def sans_marque():
    navi_prise._marques.clear()


@pytest.fixture
def prise(connecte):
    """Prise active, reglages de depart -> fonction appel(methode, params)."""
    assert connecte.put("/api/navi/prise", json={"active": True}).status_code == 200
    c = client_jeton(connecte.post("/api/navi/prise/jeton").json()["jeton"])

    def appel(methode, params=None, ident=1):
        r = c.post("/api/mcp", json={"jsonrpc": "2.0", "id": ident, "method": methode, "params": params or {}},
                   headers={"Accept": "application/json, text/event-stream"})
        assert r.status_code == 200, r.text
        return r.json()
    appel.client = c
    return appel


def outil(prise, nom, /, **args):
    r = prise("tools/call", {"name": nom, "arguments": args})["result"]
    return r["content"][0]["text"], r["isError"]


def noms(prise):
    return {o["name"] for o in prise("tools/list")["result"]["tools"]}


@pytest.fixture
def donnees():
    """Une donnee temoin par domaine."""
    ics = executer("INSERT INTO calendrier (nom, type, url_ics) VALUES ('Outlook', 'ics', 'https://exemple.invalid/a.ics') RETURNING id")[0][0]
    pro = executer("INSERT INTO calendrier (nom) VALUES ('Mon travail') RETURNING id")[0][0]
    executer("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour, heure, lieu) VALUES (%s,'k1','Audit Zorglub',%s,'10:00','Salle Quantique')",
             (ics, AUJ + datetime.timedelta(days=1)), lire=False)
    executer("INSERT INTO evenement (titre, jour, heure, calendrier_id) VALUES ('Comite Bidule',%s,'11:00',%s)",
             (AUJ + datetime.timedelta(days=1), pro), lire=False)
    executer("INSERT INTO evenement (titre, jour, heure, lieu) VALUES ('Dentiste perso',%s,'15:00','Centre-ville')",
             (AUJ + datetime.timedelta(days=1),), lire=False)
    executer("INSERT INTO finance_mouvement (type, montant, libelle, date_op) VALUES ('depense', 4321, 'Virement Tartempion', %s)", (AUJ,), lire=False)
    executer("INSERT INTO objet (nom, quantite, prix) VALUES ('Montre Oméga', 1, 4321)", lire=False)
    executer("INSERT INTO stock (nom, quantite, unite, date_peremption) VALUES ('Skyr nature', 1, 'unité', %s)", (AUJ,), lire=False)
    executer("INSERT INTO alerte (cle, niveau, module, titre) VALUES ('x:1','info','objets','Garantie : Montre Oméga'), "
             "('x:2','info','frigo','Skyr nature périme'), ('x:3','info','inconnu','Virement Tartempion')", lire=False)
    ecrire_note("Contact/Connaissance/Nadia Test.md", FICHE_NADIA.replace("canal: SMS", "canal: SMS\ntelephone: 0611223344"))
    ecrire_note("Travail/Procedure Pare-feu.md", "# Procedure Pare-feu\n\nmot de passe : secret-du-client\n")
    ecrire_note("Perso/Moi - Entraînement.md", "# Moi - Entraînement\n\nPlafond course 150 bpm, objectif Trail du lac.\n")


# ---------------------------------------------------------------------------
# Acces
# ---------------------------------------------------------------------------
def test_prise_coupee_au_depart(connecte):
    jeton = connecte.post("/api/navi/prise/jeton").json()["jeton"]
    assert client_jeton(jeton).post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 403
    assert connecte.get("/api/navi/prise").json()["reglages"]["active"] is False


@pytest.mark.parametrize("droits", ["lecture", "proposition", "ecriture", "kiosque"])
def test_autres_jetons_refuses(connecte, jeton, droits):
    connecte.put("/api/navi/prise", json={"active": True})
    c = client_jeton(jeton(droits)[0])
    assert c.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 403
    assert compter("proposition") == 0


def test_session_et_visiteur_refuses(connecte):
    connecte.put("/api/navi/prise", json={"active": True})
    assert connecte.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 403
    assert nouveau_client().post("/api/mcp", json={}).status_code == 401


@pytest.mark.parametrize("methode,chemin", [
    ("GET", "/api/resume/jour"), ("GET", "/api/finance/mois"), ("GET", "/api/obsidian/arbre"), ("GET", "/api/navi/prise"),
    ("PUT", "/api/navi/prise"), ("POST", "/api/navi/prise/jeton"), ("GET", "/api/propositions"), ("GET", "/api/jetons"),
    ("POST", "/api/propositions/1/accepter"), ("GET", "/api/mcp/autre"), ("GET", "/")])
def test_jeton_navi_n_ouvre_que_la_prise(prise, methode, chemin):
    assert prise.client.request(methode, chemin, json={} if methode != "GET" else None).status_code == 403


def test_nouveau_jeton_revoque_l_ancien(connecte, prise):
    connecte.post("/api/navi/prise/jeton")
    assert prise.client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401


# ---------------------------------------------------------------------------
# Protocole
# ---------------------------------------------------------------------------
def test_poignee_de_main(prise):
    r = prise("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
    assert r["protocolVersion"] == "2025-06-18" and "tools" in r["capabilities"]
    assert "You are Navi" in r["instructions"] and "Finance" in r["instructions"]
    assert prise("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == navi_prise.VERSIONS[0]


def test_messages_invalides(prise):
    c = prise.client
    assert c.post("/api/mcp", content=b"{pas du json").status_code == 400
    assert c.post("/api/mcp", json=[1, 2]).status_code == 400
    assert c.post("/api/mcp", content=b"[" * 100000).status_code == 400
    assert c.post("/api/mcp", content=b'"' + b"x" * (navi_prise.CORPS_MAX + 10) + b'"').status_code == 413
    assert c.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    assert prise("inconnue")["error"]["code"] == -32601
    assert outil(prise, "rm_rf")[1] is True


# ---------------------------------------------------------------------------
# Ce qui peut sortir
# ---------------------------------------------------------------------------
def test_chaque_outil_de_navi_a_un_domaine():
    """Un outil ajoute a Navi sans domaine ne serait jamais offert : a classer dans DOMAINES."""
    tous = {o["function"]["name"] for o in navi.OUTILS}
    assert tous == set(navi_prise.DOMAINE_OUTIL) | set(navi_prise.OUTILS_FILTRES)


def test_rubriques_du_resume_toutes_classees():
    assert set(resume.resume_jour()) - {"alertes"} == set(navi_prise.RUBRIQUES)


def test_types_de_recherche_tous_classes():
    import recherche
    # « contact » (lot 65) est tiré des notes : il n'a pas de ligne à lui dans SOURCES.
    assert {s[0] for s in recherche.SOURCES} - {"album"} | {"contact"} == set(navi_prise.TYPES_RECHERCHE)


def test_outils_fermes_ni_offerts_ni_executes(prise, donnees):
    offerts = noms(prise)
    for nom in ("finance", "contacts", "maison", "lire_note", "noter_depense", "ranger_depense", "regler_budget", "creer_contact", "mettre_a_jour_contact",
                "proposer_note_rapide"):
        assert nom not in offerts
        texte, erreur = outil(prise, nom, nom="Nadia", texte="Nadia")
        assert erreur and not any(t in texte for t in TOUS_FERMES)
    assert {"sante", "sport", "cuisine", "agenda", "meteo", "veille", "resume_du_jour", "rechercher"} <= offerts
    assert ("navi (agent)", "OUTIL", "/navi/outil/finance", 403) in lignes_journal("navi (agent)")
    assert compter("proposition") == 0


def test_rien_des_domaines_fermes_ne_sort(prise, donnees):
    """Tous les outils offerts, et des recherches sur chaque temoin."""
    recus = [json.dumps(prise("initialize"), ensure_ascii=False), json.dumps(prise("tools/list"), ensure_ascii=False)]
    recus += [outil(prise, n, jours=30)[0] for n in noms(prise) if n not in navi.ECRIVAINS and n != "synchroniser_montre"]
    for mot in ("Zorglub", "Bidule", "Tartempion", "Nadia", "Parefeu", "client", "Montre"):
        t, _ = outil(prise, "rechercher", texte=mot)
        recus.append(json.dumps(json.loads(t)["groupes"], ensure_ascii=False))       # « q » repete le mot demande
        recus.append(outil(prise, "lire_note", nom=mot)[0])
    recus.append(outil(prise, "proposer_modif_evenement", titre="Zorgl", annuler=True)[0])
    recus.append(outil(prise, "modifier_evenement", titre="Bidul", annuler=True)[0])
    tout = "\n".join(recus)
    for t in TOUS_FERMES:
        assert t not in tout, f"« {t} » est sorti"
    assert "Skyr nature" in tout and "Dentiste perso" in tout, "les domaines ouverts doivent passer"
    assert compter("proposition") == 0


def test_agenda_du_travail_occupe_sans_detail(prise, donnees):
    lignes = json.loads(outil(prise, "agenda", jours=7)[0].split("\n\n[Hub:")[0])["evenements"]
    demain = (AUJ + datetime.timedelta(days=1)).isoformat()
    assert f"{demain} 10:00 · occupé" in lignes and f"{demain} 11:00 · occupé" in lignes
    assert any("Dentiste perso" in l for l in lignes)


def test_meteo_sans_titre_du_travail(monkeypatch, connecte, prise, donnees):
    """Seance d'un calendrier cache dans la meteo : titre masque ; agenda ferme : aucune seance."""
    monkeypatch.setattr(navi, "_outil_meteo", lambda args: {
        "lieu": "Paris", "seances_prevues": ["demain 10:00 « Audit Zorglub » : beau"], "contenu_externe": True})
    texte, _ = outil(prise, "meteo")
    assert "Zorglub" not in texte and "« occupé »" in texte and "Paris" in texte
    connecte.put("/api/navi/prise", json={"domaines": {"agenda": False}})
    assert "seances_prevues" not in outil(prise, "meteo")[0]


def test_temoins_visibles_en_local(connecte, prise, donnees):
    """Controle : avec « modele local », les memes temoins sortent bien (sinon le test central ne prouve rien)."""
    connecte.put("/api/navi/prise", json={"ou": "local"})
    tout = "\n".join([outil(prise, n, jours=30)[0] for n in ("agenda", "finance", "contacts", "maison", "resume_du_jour")]
                     + [outil(prise, "lire_note", nom="Procedure Pare-feu")[0], outil(prise, "lire_note", nom="Nadia Test")[0]])
    for t in TOUS_FERMES:
        assert t in tout, t


def test_note_choisie_seule_lisible(connecte, prise, donnees):
    r = connecte.put("/api/navi/prise", json={"notes_ouvertes": ["Moi - Entraînement"]})
    assert r.status_code == 200
    assert "150 bpm" in outil(prise, "lire_note", nom="moi - entrainement")[0]
    texte, erreur = outil(prise, "lire_note", nom="Procedure Pare-feu")
    assert erreur and "secret-du-client" not in texte
    assert "Entraînement" in outil(prise, "rechercher", texte="Trail du lac")[0]
    assert connecte.put("/api/navi/prise", json={"notes_ouvertes": ["Note absente"]}).status_code == 400


def test_memoire_ecrite_mais_jamais_relue(prise):
    ecrire_note("Navi/Mémoire/Mémoire - Argent.md", "# Mémoire — Argent\n\n## Faits\n- salaire 9999\n")
    texte, erreur = outil(prise, "memoriser", sujet="Argent", fait="x", remplace="introuvable")
    assert erreur and "9999" not in texte


def test_reglage_abime_ferme_tout(connecte, prise):
    executer("UPDATE reglage SET valeur='{abime' WHERE cle='navi_prise'", lire=False)
    r = navi_prise.reglages()
    assert r["active"] is False and r["ou"] == "en_ligne" and r["domaines"]["finance"] is False


def test_reglages_refuses(connecte):
    for corps in ({"ou": "ailleurs"}, {"active": "oui"}, {"domaines": {"inconnu": True}}, {"domaines": {"finance": 1}}):
        assert connecte.put("/api/navi/prise", json=corps).status_code == 400, corps


# ---------------------------------------------------------------------------
# Ecritures
# ---------------------------------------------------------------------------
def test_ecriture_directe_puis_proposition_apres_lecture_exterieure(prise, donnees):
    assert "fait" in outil(prise, "memoriser", sujet="Natation", fait="préfère nager le matin")[0]
    assert "Navi/Mémoire/Mémoire - Natation.md" in notes_du_coffre()
    outil(prise, "agenda")                                   # travail masque : aucun texte venu d'ailleurs
    assert "fait" in outil(prise, "memoriser", sujet="Natation", fait="aime la mer")[0]
    outil(prise, "cuisine")                                  # noms de produits Open Food Facts
    assert "proposé" in outil(prise, "memoriser", sujet="Vélo", fait="x")[0]
    assert "Navi/Mémoire/Mémoire - Vélo.md" not in notes_du_coffre()
    assert compter("proposition", "statut='en_attente'") == 1


def test_prises_exterieures_tout_en_propositions(connecte, prise):
    connecte.put("/api/navi/prise", json={"prises_exterieures": True})
    assert "proposé" in outil(prise, "memoriser", sujet="Natation", fait="x")[0]
    assert "Navi/Mémoire/Mémoire - Natation.md" not in notes_du_coffre()


def test_courses_directes_puis_en_proposition_apres_la_cuisine(prise):
    assert "fait" in outil(prise, "proposer_courses", articles=[{"nom": "Lait", "quantite": 1, "unite": "L"}])[0]      # ancien nom
    outil(prise, "cuisine")
    assert "proposé" in outil(prise, "ajouter_courses", articles=[{"nom": "Sel"}])[0]
    assert compter("courses_article") == 1 and compter("proposition") == 1 and compter("navi_ecriture") == 1


def test_regles_de_l_utilisateur_dans_les_instructions(prise):
    """Dans les instructions, pour les domaines ouverts seulement ; jamais collees aux donnees (Hermes les ignorerait)."""
    import navi_consignes
    import navi_prise
    r = navi_prise.reglages()
    texte = navi_prise.instructions(r)
    titre = lambda t: next(l for l in t.splitlines() if l.startswith("# "))
    assert titre(navi_consignes.NUTRITION) in texte and titre(navi_consignes.SPORT) in texte
    assert titre(navi_consignes.FINANCE) not in texte and titre(navi_consignes.CONTACTS) not in texte
    assert titre(navi_consignes.NUTRITION) not in outil(prise, "cuisine")[0]


# ---------------------------------------------------------------------------
# Apercu
# ---------------------------------------------------------------------------
def test_apercu_identique_a_ce_qui_part(connecte, prise, donnees):
    a = connecte.get("/api/navi/prise/apercu", params={"outil": "agenda"}).json()["texte"]
    assert a == outil(prise, "agenda")[0]
    assert "closed" in connecte.get("/api/navi/prise/apercu", params={"outil": "finance"}).json()["texte"]
    assert connecte.get("/api/navi/prise/apercu", params={"outil": "memoriser"}).status_code == 400
    connecte.get("/api/navi/prise/apercu", params={"outil": "cuisine"})
    assert navi_prise._marques == {}


def test_navi_locale_garde_tous_ses_outils():
    assert len(navi.OUTILS) == 44
    assert "finance" in navi.OUTILS_EXTERIEURS and "cuisine" in navi.OUTILS_EXTERIEURS
