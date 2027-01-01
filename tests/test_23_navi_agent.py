"""Lot 43 — Navi portee par Hermes : ce qui part chez un fournisseur, la depense, le secours.

Hermes et le fournisseur sont remplaces par deux faux programmes : le faux Hermes passe, comme le vrai,
par le relais (/api/relais) et la prise (/api/mcp) avec son jeton. Rien ne sort du conteneur de test.
"""
import io
import json
import queue
import threading
import urllib.error

import pytest

import navi
import navi_agent
from conftest import client_jeton, compter, executer, lignes_journal
from test_21_navi_prise import TOUS_FERMES, donnees  # noqa: F401  (une donnee temoin par sujet)

JETON = "hub_jeton-de-l-agent-pour-les-tests-0123456789"
VUS = ("mcp__navi__sante", "mcp__navi__sport", "mcp__navi__cuisine", "mcp__navi__agenda", "mcp__navi__ajouter_courses")


class Reponse(io.BytesIO):
    status = 200

    def __init__(self, corps, typ="text/event-stream"):
        super().__init__(corps)
        self.headers = {"content-type": typ}


def flux_claude(texte="Bonjour", entree=1000, sortie=200, cache=4000):
    evs = [{"type": "message_start", "message": {"usage": {"input_tokens": entree, "cache_read_input_tokens": cache, "output_tokens": 1}}},
           {"type": "content_block_delta", "delta": {"type": "text_delta", "text": texte}},
           {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": sortie}}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in evs).encode()


class Monde:
    """Faux Hermes + faux fournisseur. « scenario » : ce que fait Hermes pendant un message."""

    def __init__(self):
        self.envoyes, self.demandes, self.arrets = [], [], 0
        self.fournisseur = lambda req: Reponse(flux_claude())
        self.scenario = lambda h: h.finir(h.modele())
        self.client = client_jeton(JETON)
        self.file = queue.Queue()

    # --- cote fournisseur
    def ouvrir(self, req, delai):
        self.envoyes.append((req.full_url, {k.lower(): v for k, v in req.header_items()}, json.loads(req.data) if req.data else None))
        return self.fournisseur(req)

    # --- cote Hermes
    def hermes(self, methode, chemin, corps=None, delai=0):
        if chemin == "/v1/runs":
            self.demandes.append(corps)
            self.file = queue.Queue()
            threading.Thread(target=self._jouer, daemon=True).start()
            return Reponse(json.dumps({"run_id": "r1"}).encode())
        if chemin.endswith("/events"):
            return Lignes(self.file)
        if chemin.endswith("/stop"):
            self.arrets += 1
            self.file.put({"event": "run.cancelled"})
            self.file.put(None)
        return Reponse(b"{}")

    def _jouer(self):
        try:
            self.scenario(self)
        except Exception as e:
            self.dire(event="run.failed", error=str(e))
        self.file.put(None)

    def dire(self, **ev):
        self.file.put(ev)

    def finir(self, texte):
        self.dire(event="run.completed", output=texte)

    def modele(self, outils=VUS + ("terminal", "mcp__navi__finance"), chemin="anthropic/v1/messages", **corps):
        r = self.client.post("/api/relais/" + chemin, json={
            "model": "claude-fable-5-2", "max_tokens": 128000, "stream": True, "messages": [{"role": "user", "content": "x"}],
            "tools": [{"name": n, "description": "faux", "input_schema": {}} for n in outils], **corps})
        self.dernier = r
        if r.status_code != 200:
            raise RuntimeError(r.text)
        self.dire(event="message.delta", delta="Bonjour")
        return "Bonjour"

    def outil(self, nom, /, **args):
        r = self.client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nom, "arguments": args}})
        return r.json()["result"]


class Lignes:
    def __init__(self, file):
        self.file = file

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        while (ev := self.file.get(timeout=20)) is not None:
            yield b"data: " + json.dumps(ev).encode() + b"\n"


@pytest.fixture
def monde(connecte, monkeypatch):
    monkeypatch.setenv("NAVI_AGENT_JETON", JETON)
    monkeypatch.setenv("NAVI_CLE_ANTHROPIC", "cle-anthropic")
    monkeypatch.setattr(navi_agent, "HERMES_CLE", "cle-hermes")
    monkeypatch.setattr(navi_agent, "HERMES_JETON", JETON)
    m = Monde()
    monkeypatch.setattr(navi_agent, "_hermes", m.hermes)
    monkeypatch.setattr(navi_agent, "_ouvrir", m.ouvrir)

    def pas_d_ollama(*a, **k):
        raise urllib.error.URLError("PC de jeu éteint")
    monkeypatch.setattr(navi, "_ollama", pas_d_ollama)
    assert connecte.put("/api/navi/prise", json={"active": True}).status_code == 200
    assert connecte.put("/api/navi/agent", json={"moteur": "agent"}).status_code == 200
    m.page = connecte
    return m


def demander(monde, texte="Hello", **k):
    r = monde.page.post("/api/navi/message", json={"texte": texte, **k})
    assert r.status_code == 200, r.text
    return [json.loads(l) for l in r.text.splitlines()]


def genre(evs, t):
    return [e for e in evs if e["type"] == t]


def ollama_repond(monkeypatch, texte="Local answer."):
    def modele(url, chemin, corps=None, delai=8):
        return Reponse(json.dumps({"message": {"content": texte}, "done": True, "prompt_eval_count": 10, "eval_count": 5}).encode() + b"\n")
    monkeypatch.setattr(navi, "_ollama", modele)


# ---------------------------------------------------------------------------
# Une reponse, de bout en bout
# ---------------------------------------------------------------------------
def test_reponse_en_ligne(monde):
    evs = demander(monde)
    fin = genre(evs, "fin")[0]
    assert (fin["modele"], fin["en_ligne"]) == ("claude-haiku-5-5", True)
    assert "".join(e["t"] for e in genre(evs, "texte")) == "Bonjour"
    # 1000 jetons a 0,10 + 4000 en cache a 0,01 + 200 ecrits a 0,50, par million
    assert fin["cout"] == pytest.approx(0.00024)
    assert monde.page.get("/api/navi/agent").json()["mois"]["cout"] == pytest.approx(0.00024)
    assert executer("SELECT en_ligne, modele FROM navi_message WHERE role='assistant'") == [(True, "claude-haiku-5-5")]


def test_le_hub_impose_le_modele_la_cle_et_les_outils(monde):
    demander(monde)
    url, entetes, corps = monde.envoyes[0]
    assert url == "https://api.anthropic.com/v1/messages"
    assert entetes["x-api-key"] == "cle-anthropic" and JETON not in str(monde.envoyes)
    assert corps["model"] == "claude-haiku-5-5", "Hermes demandait un autre modele"
    assert corps["max_tokens"] == navi_agent.SORTIE_MAX
    assert [o["name"] for o in corps["tools"]] == list(VUS), "ni terminal, ni sujet ferme"
    assert all(o["description"] != "faux" for o in corps["tools"]), "la description vient du hub"


def test_hermes_recoit_les_regles_et_l_identite(monde):
    demander(monde)
    d = monde.demandes[0]
    assert d["provider"] == "navi-anthropic" and d["model"] == "claude-haiku-5-5"
    assert "CLOSED TOPICS" in d["instructions"] and "Finance" in d["instructions"]


def test_aucune_donnee_fermee_ne_sort(monde, donnees):  # noqa: F811
    """Hermes essaie TOUS les outils du hub : aucun temoin d'un sujet ferme ne revient."""
    rendus = []

    def tout_essayer(h):
        for o in navi.OUTILS:
            nom = o["function"]["name"]
            if nom not in navi.ECRIVAINS and nom not in ("synchroniser_montre", "meteo"):
                rendus.append(h.outil(nom, texte="mot de passe", nom="Procedure Pare-feu", jours=14)["content"][0]["text"])
        h.finir(h.modele())
    monde.scenario = tout_essayer
    demander(monde)
    assert len(rendus) > 8
    tout = " ".join(rendus) + json.dumps(monde.demandes, ensure_ascii=False) + json.dumps([e[2] for e in monde.envoyes], ensure_ascii=False)
    assert [t for t in TOUS_FERMES if t in tout] == []
    assert "Dentiste perso" in tout, "un sujet permis arrive bien"


def test_modele_chez_moi_voit_tout(monde, donnees):  # noqa: F811
    monde.page.put("/api/navi/agent", json={"fournisseur": "ollama", "modele": "qwen"})
    rendus = []

    def scenario(h):
        rendus.append(h.outil("finance")["content"][0]["text"])
        h.finir("ok")
    monde.scenario = scenario
    evs = demander(monde)
    assert "Tartempion" in rendus[0] or "4321" in rendus[0]
    assert genre(evs, "fin")[0]["en_ligne"] is False


def test_proposition_affichee_et_gardee(monde):
    monde.scenario = lambda h: (h.outil("proposer_preference_repas", genre="aime", texte="riz"), h.finir(h.modele()))
    evs = demander(monde, "add rice to my list")
    assert len(genre(evs, "proposition")) == 1 and compter("proposition") == 1
    conv = genre(evs, "conversation")[0]["id"]
    m = monde.page.get(f"/api/navi/conversations/{conv}").json()["messages"][-1]
    assert m["outils"][0]["propositions"] and m["en_ligne"] is True


# ---------------------------------------------------------------------------
# Conversation : ce que la Navi locale a dit reste ici
# ---------------------------------------------------------------------------
def test_les_reponses_locales_ne_partent_pas(monde, monkeypatch):
    ollama_repond(monkeypatch, "Your balance is 4321 euros.")
    conv = genre(demander(monde, "How much do I have?", moteur="local"), "conversation")[0]["id"]
    demander(monde, "And my sleep?", conversation_id=conv)
    demander(monde, "Thanks", conversation_id=conv)
    premiere, seconde = [json.dumps(d, ensure_ascii=False) for d in monde.demandes]
    for d in (premiere, seconde):
        assert "4321" not in d and "How much do I have" not in d
        assert "handled by the local Navi" in d
    assert "And my sleep?" in seconde and "Bonjour" in seconde, "l'echange deja en ligne est repris"


def test_debrief_du_hub_repris_en_ligne(monde):
    conv = executer("INSERT INTO navi_conversation (titre) VALUES ('Débrief sport') RETURNING id")[0][0]
    executer("INSERT INTO navi_message (conversation_id, role, contenu, modele) VALUES (%s,'assistant','Evening debrief: 42 km','hub')", (conv,), lire=False)
    demander(monde, "It was hard", conversation_id=conv)
    monde.page.put("/api/navi/prise", json={"domaines": {"sante": False}})
    demander(monde, "ok", conversation_id=conv)
    assert "42 km" in json.dumps(monde.demandes[0]) and "42 km" not in json.dumps(monde.demandes[1])


# ---------------------------------------------------------------------------
# Portes fermees
# ---------------------------------------------------------------------------
def test_rien_sans_message_de_utilisateur(monde):
    assert monde.client.post("/api/relais/anthropic/v1/messages", json={"messages": []}).status_code == 403
    assert monde.outil("sante")["isError"] is True
    assert monde.envoyes == []


def test_le_jeton_n_ouvre_que_les_deux_portes(monde, client):
    for chemin in ("/api/notes", "/api/finance/mouvements", "/api/navi/agent", "/api/stock"):
        assert monde.client.get(chemin).status_code == 403, chemin
    assert client.post("/api/relais/anthropic/v1/messages", json={}).status_code == 401
    assert monde.page.post("/api/relais/anthropic/v1/messages", json={}).status_code == 403, "meme une session"


def test_relais_vers_les_seules_adresses_prevues(monde):
    codes = []

    def scenario(h):
        for chemin in ("anthropic/v1/files", "anthropic/v1/messages/batches", "mistral/v1/chat/completions", "inconnu/v1/messages",
                       "anthropic/../../api/notes"):
            codes.append(h.client.post("/api/relais/" + chemin, json={"messages": []}).status_code)
        h.finir("ok")
    monde.scenario = scenario
    demander(monde)
    assert all(c in (403, 404) for c in codes) and monde.envoyes == []


def test_jeton_trop_court_ignore(connecte, monkeypatch):
    monkeypatch.setenv("NAVI_AGENT_JETON", "hub_court")
    assert client_jeton("hub_court").post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401


def test_appels_reussis_hors_du_journal(monde):
    avant = len(lignes_journal())
    monde.scenario = lambda h: (h.outil("sante"), h.finir(h.modele()))
    demander(monde)
    assert not [l for l in lignes_journal()[:len(lignes_journal()) - avant] if "relais" in str(l) or "/api/mcp" in str(l)]


# ---------------------------------------------------------------------------
# Depense
# ---------------------------------------------------------------------------
def test_plafond_verifie_a_chaque_appel(monde):
    """Le plafond coupe aussi au milieu d'une reponse."""
    monde.page.put("/api/navi/agent", json={"plafond": 0.0003, "secours": False})
    codes = []

    def scenario(h):
        for _ in range(4):
            h.modele()
            codes.append(h.dernier.status_code)
        h.finir("Bonjour")
    monde.scenario = scenario
    evs = demander(monde)
    assert len(monde.envoyes) == 2 and codes == [200, 200]
    assert "Plafond du mois atteint" in genre(evs, "erreur")[0]["message"]
    assert "Plafond" in monde.page.get("/api/navi/agent").json()["manque"]


def test_une_boucle_est_arretee(monde):
    monde.page.put("/api/navi/agent", json={"secours": False})
    monde.scenario = lambda h: [h.modele() for _ in range(50)]
    evs = demander(monde)
    assert len(monde.envoyes) == navi_agent.APPELS_MAX
    assert "plus de" in genre(evs, "erreur")[0]["message"]


def test_tarif_inconnu_demande_avant_de_depenser(monde, monkeypatch):
    monkeypatch.setenv("NAVI_CLE_MISTRAL", "cle-mistral")
    r = monde.page.put("/api/navi/agent", json={"fournisseur": "mistral", "modele": "mistral-truc"}).json()
    assert "Tarif" in r["manque"]
    r = monde.page.put("/api/navi/agent", json={"tarif": [2, 6]}).json()
    assert r["manque"] is None and r["tarif"] == [2, 6]


@pytest.mark.parametrize("coupe,complet,attendu", [
    (b'data: {"choices":[{"delta":{"content":"' + b"a" * 300 + b'"}}]}\n', False, (100, 100)),       # Stop : estimation
    (b'data: {"choices":[],"usage":{"prompt_tokens":50,"completion_tokens":7}}\n', True, (50, 7)),   # compte du fournisseur
])
def test_compte_des_jetons(coupe, complet, attendu):
    c = navi_agent._Compteur("openai", True, 300)
    c.morceau(coupe)
    c.complet = complet
    u = c.fin()
    assert (u["entree"], u["sortie"]) == attendu


def test_haiku_plus_cher_au_dela_du_palier():
    t = navi_agent.TARIFS["claude-haiku-5-5"]
    u = {"entree": 200_000, "cache_lu": 0, "cache_ecrit": 0, "sortie": 0, "cout": None}
    assert navi_agent._cout(t, "claude-haiku-5-5", u) == pytest.approx(0.10)


def test_openrouter_sans_conservation_et_cout_reel(monde, monkeypatch):
    monkeypatch.setenv("NAVI_CLE_OPENROUTER", "cle-or")
    monde.page.put("/api/navi/agent", json={"fournisseur": "openrouter", "modele": "openai/gpt"})
    monde.fournisseur = lambda req: Reponse(b'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":2,"cost":0.05}}\n\ndata: [DONE]\n')
    monde.scenario = lambda h: h.finir(h.modele(outils=(), chemin="openrouter/v1/chat/completions", tools=[
        {"type": "function", "function": {"name": n}} for n in ("mcp__navi__sante", "terminal")]))
    assert genre(demander(monde), "fin")[0]["cout"] == pytest.approx(0.05)
    corps = monde.envoyes[0][2]
    assert corps["provider"] == {"data_collection": "deny"}
    assert [o["function"]["name"] for o in corps["tools"]] == ["mcp__navi__sante"]


# ---------------------------------------------------------------------------
# Pannes et secours
# ---------------------------------------------------------------------------
def refuse(code, message="non"):
    def f(req):
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(json.dumps({"error": {"message": message}}).encode()))
    return f


@pytest.mark.parametrize("code,mot", [(401, "refuse la clé"), (404, "ne connaît pas le modèle"), (429, "limite"), (529, "en panne")])
def test_secours_par_la_navi_locale(monde, monkeypatch, code, mot):
    ollama_repond(monkeypatch)
    monde.fournisseur = refuse(code)
    evs = demander(monde)
    assert mot in genre(evs, "avertissement")[0]["message"]
    fin = genre(evs, "fin")[0]
    assert fin["en_ligne"] is False and fin["modele"] != "claude-haiku-5-5"
    assert "cle-anthropic" not in json.dumps(evs)


def test_pas_de_secours_apres_une_ecriture(monde, monkeypatch):
    """La Navi locale ne refait pas ce que l'agent a deja ecrit."""
    ollama_repond(monkeypatch)

    def scenario(h):
        h.outil("ajouter_courses", articles=["riz"])
        h.modele()
    monde.fournisseur, monde.scenario = refuse(500), scenario
    evs = demander(monde, "add rice")
    assert "a bien été fait" in genre(evs, "erreur")[0]["message"] and compter("courses_article") == 1


def test_hermes_arrete(monde, monkeypatch):
    ollama_repond(monkeypatch)

    def absent(*a, **k):
        raise urllib.error.URLError("nom inconnu")
    monkeypatch.setattr(navi_agent, "_hermes", absent)
    evs = demander(monde)
    assert "hub-hermes" in genre(evs, "avertissement")[0]["message"] and genre(evs, "fin")


def test_pas_configure(connecte, monkeypatch):
    monkeypatch.setattr(navi_agent, "HERMES_CLE", "")
    d = connecte.get("/api/navi/agent").json()
    assert d["configure"] is False and "navi-agent-configurer.sh" in d["manque"] and d["reglages"]["moteur"] == "local"


def test_stop_arrete_hermes(monde):
    def scenario(h):
        h.dire(event="message.delta", delta="Debut ")
        threading.Timer(0.3, lambda: monde.page.post("/api/navi/stop")).start()
        threading.Event().wait(1.5)
    monde.scenario = scenario
    evs = demander(monde)
    assert monde.arrets == 1 and genre(evs, "interrompu")
    assert navi_agent.tour_courant() is None


def test_un_appel_coupe_est_quand_meme_compte(monde):
    """Stop pendant que le modele ecrit : le fournisseur facture, le hub compte."""
    debut = flux_claude("a" * 300).split(b"event: message_delta")[0]

    class SansFin(Reponse):
        def read1(self, n=-1):
            return super().read1(n) or (threading.Event().wait(0.2), b": attente\n")[1]
    monde.fournisseur = lambda req: SansFin(debut)
    threading.Timer(0.8, lambda: monde.page.post("/api/navi/stop")).start()
    evs = demander(monde)
    assert genre(evs, "interrompu")
    assert executer("SELECT entree, cache_lu, sortie FROM navi_usage") == [(1000, 4000, 100)]


# ---------------------------------------------------------------------------
# Reglages
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("corps", [{"moteur": "x"}, {"fournisseur": "x"}, {"modele": "a b"}, {"modele": ""}, {"plafond": -1}, {"plafond": True},
                                   {"secours": "oui"}, {"tarif": [1]}, {"tarif": [1, -2]}])
def test_reglages_refuses(monde, corps):
    assert monde.page.put("/api/navi/agent", json=corps).status_code == 400


def test_les_cles_ne_sont_jamais_affichees(monde):
    texte = monde.page.get("/api/navi/agent").text + monde.page.get("/api/navi/prise").text
    assert "cle-anthropic" not in texte and JETON not in texte and "cle-hermes" not in texte
