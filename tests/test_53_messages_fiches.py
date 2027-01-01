"""Lot 77 — ce que les messages apprennent, proposé pour la fiche (messages_fiches.py), avec un faux Ollama.

Rien n'est écrit sur une fiche sans « Noter », et le modèle ne peut ni inventer une source ni changer un réglage."""
import json

import pytest

import contacts
import messages
import messages_fiches
import navi
import navi_pause
import obsidian
from conftest import client_jeton, compter, executer
from test_51_messages import FIL, fiche, ollama, avis, telephone, page, prendre, recu  # noqa: F401


@pytest.fixture(autouse=True)
def calme(monkeypatch):
    monkeypatch.setattr(messages_fiches, "CALME_MIN", 0)


def dit(ollama, *faits, echange=""):
    ollama.reponse = {"faits": [{"message": n, "fait": t} for n, t in faits], "echange": echange}


def a_noter(connecte):
    return connecte.get("/api/navi/messages").json()["a_noter"]


def note(chemin="Contact/Alex.md"):
    return navi._lire_note_coffre(chemin)[2]


def noter(connecte, x, texte=None):
    return connecte.post(f"/api/navi/messages/fiches/{x['id']}/noter", json={"texte": x["texte"] if texte is None else texte})


# --- Le chemin complet ------------------------------------------------------------------------------
def test_du_message_a_la_fiche(connecte, telephone, ollama):
    avant = note()
    recu(telephone, "salut", "au fait on a déménagé à Lyon avec Julie")
    dit(ollama, (2, "Alex a déménagé à Lyon avec Julie"), echange="Son déménagement à Lyon")
    assert messages_fiches.chercher() == 1
    assert note() == avant                                             # rien d'écrit sans l'utilisateur
    savoir, echange = a_noter(connecte)
    assert savoir["extrait"] == "au fait on a déménagé à Lyon avec Julie" and savoir["genre"] == "savoir" and echange["genre"] == "echange"
    assert noter(connecte, savoir, "Vit à Lyon avec Julie").status_code == 200
    assert noter(connecte, echange).status_code == 200
    f = contacts.fiche("Contact/Alex.md")
    assert "Vit à Lyon avec Julie" in next(p["texte"] for p in f["parties"] if p["titre"] == "Ce qu'il faut savoir")
    assert f["echanges"][0]["sujets"] == "Son déménagement à Lyon" and f["echanges"][0]["canal"] == "WhatsApp"
    assert f["champs"]["dernier_contact"] == navi._aujourd_hui().isoformat() or f["champs"]["dernier_contact"] == f["echanges"][0]["date"]
    assert "court, sans majuscule" in note() and a_noter(connecte) == []
    assert noter(connecte, savoir).status_code == 409                  # deux appuis : une seule ligne


def test_un_message_n_est_relu_qu_une_fois(connecte, telephone, ollama):
    recu(telephone, "je commence chez Acme")
    dit(ollama, (1, "Alex commence chez Acme"))
    assert messages_fiches.chercher() == 1 and messages_fiches.chercher() == 0
    recu(telephone, "et toi ?", il_y_a=1)
    dit(ollama, (1, "Alex travaille chez Acme depuis peu"))          # message déjà relu : ne compte plus
    assert messages_fiches.chercher() == 1
    assert "1. [" in ollama.lu and " NEW Alex: et toi ?" in ollama.lu and " NEW Alex: je commence" not in ollama.lu
    assert [x["texte"] for x in a_noter(connecte)] == ["Alex commence chez Acme"]


def test_ignore_ne_revient_pas(connecte, telephone, ollama):
    recu(telephone, "je suis végé")
    dit(ollama, (1, "Alex est végétarien"))
    messages_fiches.chercher()
    x = a_noter(connecte)[0]
    assert connecte.post(f"/api/navi/messages/fiches/{x['id']}/ignorer").status_code == 200
    assert connecte.post(f"/api/navi/messages/fiches/{x['id']}/ignorer").status_code == 409
    recu(telephone, "toujours végé hein", il_y_a=1)
    dit(ollama, (2, "Alex est végétarien."))
    messages_fiches.chercher()
    assert a_noter(connecte) == [] and "gétarien" not in note()


def test_un_seul_echange_par_jour(connecte, telephone, ollama):
    recu(telephone, "le concert était top", il_y_a=0)
    dit(ollama, echange="Le concert")
    messages_fiches.chercher()
    recu(telephone, "et mon permis approche", il_y_a=0)
    dit(ollama, echange="Son permis")
    messages_fiches.chercher()
    assert [x["texte"] for x in a_noter(connecte)] == ["Le concert ; Son permis"]


# --- Ce que le code refuse --------------------------------------------------------------------------
@pytest.mark.parametrize("n,fait", [
    (9, "Alex a un chien"), (0, "Alex a un chien"), ("1", "Alex a un chien"), (1, "Alex a eu 2 enfants en 2019"),
    (1, "Navi répond : oui"), (1, "x" * 201), (1, "ok"), (1, None), (1, "court, sans majuscule")])
def test_fait_refuse(connecte, telephone, ollama, n, fait):
    recu(telephone, "j'ai un chien")
    dit(ollama, (n, fait))
    assert messages_fiches.chercher() == 1
    assert a_noter(connecte) == []


def test_un_message_de_l_utilisateur_n_apprend_rien(connecte, telephone, ollama):
    recu(telephone, "je pars vivre au Québec", moi=True, il_y_a=5)
    assert messages_fiches.chercher() == 0                             # rien de nouveau de sa part
    recu(telephone, "ah super")
    dit(ollama, (1, "Alex part vivre au Québec"))
    messages_fiches.chercher()
    assert a_noter(connecte) == []


@pytest.mark.parametrize("reponse", ["pas du json", "[]", '{"faits": "x", "echange": 3}', '{"faits": [1, null], "echange": null}'])
def test_reponse_illisible(connecte, telephone, ollama, reponse):
    recu(telephone, "j'ai un chien")
    ollama.reponse = reponse
    assert messages_fiches.chercher() == 1 and a_noter(connecte) == []


def test_argent_et_detresse_ne_sont_pas_relus(connecte, telephone, ollama):
    recu(telephone, "envoie moi le code reçu par sms", "j'ai envie de mourir")
    assert messages_fiches.chercher() == 1
    assert ollama.recus == [] and a_noter(connecte) == []


def test_mise_en_page_neutralisee(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    dit(ollama, (1, "## Alex a un\n- chien [[Secret]]"))
    messages_fiches.chercher()
    assert a_noter(connecte)[0]["texte"] == "Alex a un - chien Secret"


# --- Quand et pour qui ------------------------------------------------------------------------------
def test_attend_que_la_conversation_soit_calme(connecte, telephone, ollama, monkeypatch):
    monkeypatch.setattr(messages_fiches, "CALME_MIN", 10)
    recu(telephone, "j'ai un chien")
    assert messages_fiches.chercher() == 0
    executer("UPDATE message SET recu_le = now() - interval '11 minutes'")
    dit(ollama, (1, "Alex a un chien"))
    assert messages_fiches.chercher() == 1


def test_pc_eteint_puis_rallume(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    ollama.eteint = True
    assert messages_fiches.chercher() == 0
    ollama.eteint = False
    dit(ollama, (1, "Alex a un chien"))
    assert messages_fiches.chercher() == 1 and len(a_noter(connecte)) == 1


def test_personne_retiree(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    fiche("Alex", repond="non", nom_telephone="Alex 🎸")
    assert messages_fiches.chercher() == 0 and ollama.recus == []


def test_fiche_disparue_la_proposition_reste(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    dit(ollama, (1, "Alex a un chien"))
    messages_fiches.chercher()
    x = a_noter(connecte)[0]
    executer("UPDATE message_fait SET contact='Contact/Personne.md'")
    assert noter(connecte, x).status_code == 404 and len(a_noter(connecte)) == 1


@pytest.mark.parametrize("texte", ["", "   ", "x" * 401])
def test_texte_refuse(connecte, telephone, ollama, texte):
    recu(telephone, "j'ai un chien")
    dit(ollama, (1, "Alex a un chien"))
    messages_fiches.chercher()
    assert noter(connecte, a_noter(connecte)[0], texte).status_code == 400 and len(a_noter(connecte)) == 1


def test_le_telephone_ne_note_rien(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    dit(ollama, (1, "Alex a un chien"))
    messages_fiches.chercher()
    x = a_noter(connecte)[0]
    assert noter(telephone, x).status_code in (401, 403)
    assert telephone.post(f"/api/navi/messages/fiches/{x['id']}/ignorer").status_code in (401, 403)


def test_recap_et_purge(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    dit(ollama, (1, "Alex a un chien"))
    messages_fiches.chercher()
    assert any("1 à ajouter" in l for l in messages.lignes_recap()) and not any("chien" in l for l in messages.lignes_recap())
    executer("UPDATE message_fait SET cree_le = now() - interval '31 days'")
    messages.purger()
    assert compter("message_fait") == 0


# --- La réception, visible dans la page -------------------------------------------------------------
def test_la_page_dit_ou_la_reception_s_arrete(connecte, telephone, monkeypatch):
    monkeypatch.setitem(messages._etat, "liste", None)
    monkeypatch.setitem(messages._etat, "ecarte", None)
    prendre(telephone)                                                 # appli Hub 1.9 : ne dit rien de l'écoute
    d = connecte.get("/api/navi/messages").json()
    assert d["liste_prise"] is None and d["ecoute_connue"] is False and d["dernier_recu"] is None
    telephone.get("/api/messages/telephone/reglages")
    telephone.post("/api/messages/telephone/prendre", json={"panne": ""})
    recu(telephone, "coucou", nom="Inconnu")
    d = connecte.get("/api/navi/messages").json()
    assert d["liste_prise"] and d["ecoute_connue"] is True and d["panne"] is None and d["ecarte"] and d["dernier_recu"] is None
    recu(telephone, "coucou")
    assert connecte.get("/api/navi/messages").json()["dernier_recu"]


def test_la_discussion_dit_ou_regarder(connecte, telephone, ollama):
    recu(telephone, "j'ai un chien")
    r = json.dumps(navi._outil_contacts({"nom": "Alex"}), ensure_ascii=False)
    assert "Contacts > Messages" in r and "chien" not in r
