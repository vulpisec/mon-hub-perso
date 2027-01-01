"""Lot 79 — bouton « Claude gère tout Navi » (navi_tout.py), avec le faux Hermes et le faux fournisseur du lot 43.

Éteint, rien ne change. Allumé, tout passe par l'API de Claude, dans le plafond ; éteint de nouveau, les réglages
d'avant reviennent. Un autre agent, avec son propre jeton, garde le tri normal."""
import json
import urllib.error

import pytest

import mails
import menu
import messages
import messages_import
import navi
import navi_agent
import navi_argent
import navi_prise
import navi_seule
import navi_tout
import recap
import veille
from conftest import client_jeton, compter, executer, lignes_journal
from test_21_navi_prise import TOUS_FERMES, donnees  # noqa: F401
from test_23_navi_agent import Reponse, demander, flux_claude, genre, monde, ollama_repond  # noqa: F401

SCHEMA = {"type": "object", "required": ["a"], "properties": {"a": {"type": "array", "maxItems": 3, "items": {
    "type": "object", "properties": {"maximum": {"type": "integer", "minimum": 1}}}}}}


def reponse_api(texte="OK", fin="end_turn", entree=1000, sortie=100):
    return Reponse(json.dumps({"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": texte}], "stop_reason": fin,
                               "usage": {"input_tokens": entree, "output_tokens": sortie}}).encode(), "application/json")


@pytest.fixture(autouse=True)
def sans_panne(monkeypatch):
    navi_tout._panne.update(fin=0.0, cause="")
    monkeypatch.setattr(navi_tout.time, "sleep", lambda s: None)
    yield
    navi_tout._panne.update(fin=0.0, cause="")


@pytest.fixture
def api(monde):  # noqa: F811
    """Bouton allumé. api.dit : ce que répond le modèle aux tâches de fond ; la conversation passe par le faux Hermes."""
    monde.dit = "OK"
    monde.fournisseur = lambda req: Reponse(flux_claude()) if json.loads(req.data).get("stream") else reponse_api(monde.dit)
    r = monde.page.put("/api/navi/tout", json={"actif": True})
    assert r.status_code == 200 and r.json()["actif"] is True, r.text
    monde.essai = monde.envoyes.pop()
    return monde


# ---------------------------------------------------------------------------
# Le bouton
# ---------------------------------------------------------------------------
def test_eteint_au_depart(connecte):
    d = connecte.get("/api/navi/tout").json()
    assert d["actif"] is False and d["modele"] == "claude-haiku-5-5"
    assert navi_agent.reglages()["moteur"] == "local"


def test_allumer_essaie_la_cle_sans_rien_de_personnel(api):
    url, entetes, corps = api.essai
    assert url == "https://api.anthropic.com/v1/messages" and entetes["x-api-key"] == "cle-anthropic"
    assert corps["messages"] == [{"role": "user", "content": "Reply with the word OK."}] and corps["system"] == ""
    assert compter("navi_usage") == 1
    assert "/navi/tout/allume" in json.dumps(lignes_journal(), default=str)


def test_cle_refusee_rien_ne_change(monde):  # noqa: F811
    def refus(req):
        raise urllib.error.HTTPError(req.full_url, 401, "x", {}, Reponse(b'{"error":{"message":"invalid"}}'))
    monde.fournisseur = refus
    r = monde.page.put("/api/navi/tout", json={"actif": True})
    assert r.status_code == 502 and "clé d'API" in r.json()["detail"]
    assert navi_tout.actif() is False


def test_sans_cle_ou_plafond_atteint(monde, monkeypatch):  # noqa: F811
    monkeypatch.delenv("NAVI_CLE_ANTHROPIC")
    r = monde.page.put("/api/navi/tout", json={"actif": True})
    assert r.status_code == 502 and "Aucune clé" in r.json()["detail"]
    monkeypatch.setenv("NAVI_CLE_ANTHROPIC", "cle-anthropic")
    monde.page.put("/api/navi/agent", json={"plafond": 0})
    r = monde.page.put("/api/navi/tout", json={"actif": True})
    assert "Plafond" in r.json()["detail"] and monde.envoyes == []


def test_reserve_a_la_session(client, jeton, monde):  # noqa: F811
    assert client.put("/api/navi/tout", json={"actif": True}).status_code == 401
    assert client_jeton(jeton("ecriture")[0]).put("/api/navi/tout", json={"actif": True}).status_code == 403
    assert monde.client.put("/api/navi/tout", json={"actif": True}).status_code == 403
    assert monde.page.put("/api/navi/tout", json={"actif": "oui"}).status_code == 400


def test_eteindre_retrouve_les_reglages_d_avant(monde):  # noqa: F811
    monde.fournisseur = lambda req: reponse_api()
    monde.page.put("/api/navi/agent", json={"moteur": "local", "fournisseur": "mistral", "modele": "mistral-x"})
    monde.page.put("/api/navi/prise", json={"active": False, "domaines": {"cuisine": False}})
    avant = (navi_agent.reglages(), navi_prise.reglages())
    assert monde.page.put("/api/navi/tout", json={"actif": True}).json()["modele"] == "claude-haiku-5-5"
    r = navi_agent.reglages()
    assert (r["moteur"], r["fournisseur"], r["modele"]) == ("agent", "anthropic", "claude-haiku-5-5")
    monde.page.put("/api/navi/agent", json={"fournisseur": "anthropic", "modele": "claude-sonnet-5-6", "plafond": 10.0})
    assert navi_agent.reglages()["modele"] == "claude-sonnet-5-6"
    for corps in ({"moteur": "local"}, {"fournisseur": "openrouter"}):
        assert monde.page.put("/api/navi/agent", json=corps).status_code == 409
    monde.page.put("/api/navi/tout", json={"actif": False})
    assert (navi_agent.reglages(), navi_prise.reglages()) == avant


# ---------------------------------------------------------------------------
# Conversation
# ---------------------------------------------------------------------------
def test_tous_les_sujets_sont_ouverts(api, donnees):  # noqa: F811
    executer("UPDATE obsidian_note SET contenu = replace(contenu, E'---\\n', E'---\\nprive: oui\\n') WHERE titre='Procedure Pare-feu'", lire=False)
    rendus = []

    def scenario(h):
        for nom, args in (("agenda", {"jours": 14}), ("finance", {}), ("contacts", {"nom": "Nadia Test"}), ("maison", {}), ("lire_note", {"nom": "Procedure Pare-feu"})):
            rendus.append(h.outil(nom, **args)["content"][0]["text"])
        h.finir(h.modele())
    api.scenario = scenario
    fin = genre(demander(api, "tell me everything"), "fin")[0]
    assert fin["en_ligne"] is True
    tout = " ".join(rendus)
    assert [t for t in TOUS_FERMES if t not in tout and t != "0611223344"] == []
    assert "CLOSED TOPICS" not in api.demandes[0]["instructions"]
    assert "mcp__navi__finance" in [o["name"] for o in api.envoyes[-1][2]["tools"]]


def test_question_d_argent_et_page_restee_sur_la_navi_locale(api):
    evs = demander(api, "How much money did I spend this month?", moteur="local")
    assert genre(evs, "fin")[0]["en_ligne"] is True and not genre(evs, "avertissement")


def test_la_conversation_d_avant_part_aussi(api, monkeypatch):
    conv = executer("INSERT INTO navi_conversation (titre) VALUES ('Test') RETURNING id")[0][0]
    executer("INSERT INTO navi_message (conversation_id, role, contenu) VALUES (%s,'user','Combien ?'), (%s,'assistant','4321 euros')", (conv, conv), lire=False)
    demander(api, "And before?", conversation_id=conv)
    assert "4321" in json.dumps(api.demandes[0]) and "handled by the local Navi" not in api.demandes[0]["instructions"]


def test_echec_des_deux_dit_les_deux_causes(api, monkeypatch):
    monkeypatch.setattr(navi_agent, "HERMES_CLE", "")
    message = genre(demander(api), "erreur")[0]["message"]
    assert "Hermes n'est pas configuré" in message and "Ollama injoignable" in message


def test_un_autre_agent_garde_le_tri(api, donnees):  # noqa: F811
    c = client_jeton(api.page.post("/api/navi/prise/jeton").json()["jeton"])

    def appel(methode, **p):
        return c.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": methode, "params": p}).json()["result"]
    assert "finance" not in {o["name"] for o in appel("tools/list")["tools"]}
    assert appel("tools/call", name="finance", arguments={})["isError"] is True
    assert "Zorglub" not in appel("tools/call", name="agenda", arguments={"jours": 14})["content"][0]["text"]


# ---------------------------------------------------------------------------
# Tâches de fond : le PC de jeu est éteint, tout passe par l'API
# ---------------------------------------------------------------------------
MAIL = {"nom": "Jean", "adresse": "jean@exemple.fr", "objet": "Samedi", "verifie": True, "liste": False, "texte": "Tu viens ?"}
FOND = {
    "mails": ('{"categorie": "repondre", "resume": "Jean demande"}', lambda: mails._demander(mails._ollama_pret(), MAIL, True, ""), ("repondre", "Jean demande")),
    "messages": ('{"decision": "rien", "texte": "", "question": ""}', lambda: messages._demander(mails._ollama_pret(), "salut"), ("rien", "", "")),
    "anciens messages": ('{"garder": [1]}', lambda: messages._local(mails._ollama_pret(), "x", "1. y", messages_import.SCHEMA_TRI, 0.1), {"garder": [1]}),
    "argent": ('{"reponses": [{"n": 1, "categorie": "Courses"}]}', lambda: navi_argent._demander([("CARREFOUR", 12.0)], ["Courses"]), {1: "Courses"}),
    "menu": ('{"mot": "ok"}', lambda: menu._demander("x", "y", SCHEMA), {"mot": "ok"}),
    "recap": ("Quiet day.", lambda: recap.commentaire("Sommeil : 8 h"), "Quiet day."),
    "seance": ("Go easy.", lambda: navi_seule.phrase("Vélo 1 h", True), "Go easy."),
    "veille": ("Un résumé.", lambda: veille.resumer(veille._ollama_pret(), "Titre", "Texte"), "Un résumé."),
}


@pytest.mark.parametrize("tache", FOND)
def test_tache_de_fond_par_l_api(api, tache):
    api.dit, faire, attendu = FOND[tache]
    with navi._generation:                       # Navi répond à l'utilisateur pendant ce temps : personne n'attend
        assert faire() == attendu
    url, _, corps = api.envoyes[-1]
    assert url.endswith("/v1/messages") and corps["model"] == "claude-haiku-5-5" and corps["output_config"]["effort"] == "low"
    assert not {"temperature", "options", "keep_alive", "tools"} & set(corps)
    assert compter("navi_usage") == 2


def test_schema_accepte_par_l_api():
    s = navi_tout._schema(SCHEMA)
    assert s["additionalProperties"] is False and "maxItems" not in s["properties"]["a"]
    champ = s["properties"]["a"]["items"]
    assert champ["additionalProperties"] is False and champ["properties"] == {"maximum": {"type": "integer"}}


@pytest.mark.parametrize("fin", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_reponse_inutilisable_jamais_prise_pour_une_vraie(api, fin):
    api.fournisseur = lambda req: reponse_api('{"categorie": "spam", "resume": "x"}', fin)
    assert mails._demander(mails._ollama_pret(), MAIL, True, "") is None


def test_plafond_verifie_a_chaque_appel(api):
    reg = navi_tout.pret()
    api.page.put("/api/navi/agent", json={"plafond": 0.00001})
    with pytest.raises(OSError, match="Plafond"):
        navi_tout.demander(reg, {"messages": [{"role": "user", "content": "x"}]}, 5)
    assert mails._ollama_pret() is None and api.envoyes == []


def test_eteindre_arrete_un_tri_en_cours(api):
    reg = navi_tout.pret()
    api.page.put("/api/navi/tout", json={"actif": False})
    with pytest.raises(OSError, match="éteint"):
        navi_tout.demander(reg, {"messages": [{"role": "user", "content": "x"}]}, 5)
    assert api.envoyes == []


def test_api_surchargee_puis_disponible(api):
    codes = [529, 429]

    def fournisseur(req):
        if codes:
            raise urllib.error.HTTPError(req.full_url, codes.pop(), "x", {"retry-after": "1"}, Reponse(b"{}"))
        return reponse_api("Bien.")
    api.fournisseur = fournisseur
    assert recap.commentaire("x") == "Bien."


def test_api_en_panne_on_la_laisse_tranquille(api, monkeypatch):
    def panne(req):
        raise urllib.error.URLError("coupé")
    api.fournisseur = panne
    assert recap.commentaire("x") is None
    n = len(api.envoyes)
    assert recap.commentaire("x") is None and len(api.envoyes) == n
    assert "injoignable" in api.page.get("/api/navi/tout").json()["panne"]
    ollama_repond(monkeypatch, "Local.")
    assert recap.commentaire("x") == "Local.", "secours : la Navi locale"
    api.page.put("/api/navi/agent", json={"secours": False})
    assert recap.commentaire("x") is None


def test_eteint_les_taches_de_fond_restent_ici(monde, monkeypatch):  # noqa: F811
    ollama_repond(monkeypatch, "Local.")
    assert recap.commentaire("x") == "Local." and monde.envoyes == []
    assert not navi_tout.pret().get("api")


def test_les_pages_disent_la_verite(api):
    for chemin in ("/api/navi/mails", "/api/navi/messages", "/api/navi/argent", "/api/navi/prise", "/api/navi/agent"):
        assert api.page.get(chemin).json()["tout"] is True, chemin
    api.page.put("/api/navi/tout", json={"actif": False})
    assert api.page.get("/api/navi/mails").json()["tout"] is False
