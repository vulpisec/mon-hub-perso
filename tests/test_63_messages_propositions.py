"""Lot 85 — toujours une réponse à relire (messages.py), et mots de passe cachés avant tout modèle (messages_secrets.py)."""


import pytest

import messages
import messages_fiches
import messages_import
import messages_secrets as ms
from conftest import executer
from test_51_messages import avis, fiche, ollama, page, recu, telephone  # noqa: F401

C = ms.MASQUE


# --- Mots de passe ------------------------------------------------------------------------------------
@pytest.mark.parametrize("textes, secrets", [
    (["identifiant : jdoe.l mot de passe : Girafe verte"], ["jdoe.l", "Girafe", "verte"]),
    (["mdp Toto123!"], ["Toto123!"]),
    (["le mot de passe du site c'est girafe"], ["girafe"]),
    (["Ton mot de passe est Azerty"], ["Azerty"]),
    (["login = admin\nmdp = 1234"], ["admin", "1234"]),
    (["Voilà tes accès, je t'envoie le mdp", "Girafe"], ["Girafe"]),
    (["je te file l'identifiant et le mot de passe", "moi@site.fr", "soleil42"], ["moi@site.fr", "soleil42"]),
    (["kX7!pq92Lm", "c'est le mdp du serveur"], ["kX7!pq92Lm"]),
    (["tiens", "kX7!pq92Lm"], ["kX7!pq92Lm"]),
    (["https://jdoe:secret@site.fr/admin?token=abcdef&x=1"], ["secret", "abcdef"]),
    (["clé wifi : 8F3A 22B1 90CC"], ["8F3A", "22B1", "90CC"]),
    (["PASSWORD: hunter2"], ["hunter2"]),
    (["ma clé sk-ant-" + "a1B2" * 6], ["a1B2a1B2"]),
    (["ma clé sk-" + "abcdef" * 5], ["abcdef"]),
    (["passe: girafe"], ["girafe"]),
])
def test_secret_cache(textes, secrets):
    out = ms.masquer(textes)
    assert len(out) == len(textes) and C in "\n".join(out)
    assert not [s for s in secrets if s in "\n".join(out)], out


@pytest.mark.parametrize("texte", [
    "Je passe samedi vers 16h30, c'est bon ?", "On se voit 10h30-12h00 au 14 rue des Lilas", "Le vol AB-19 existait en 2021", "Je vais reprendre le dossier depuis le début.",
    "Après la panne j'ai tout sécurisé sur le serveur 🤣", "J'ai oublié mon mot de passe, tant pis", "https://www.site.fr/article-12?x=1", "Appelle-moi au 06 11 22 33 44",
    "J'ai fait 12,5km en 1h05 dimanche 31/12/2026 😂😂😂😂😂😂😂😂", "Joyeux Noël !!!!!!!!"])
def test_message_ordinaire_intact(texte):
    assert ms.masquer([texte]) == [texte]


def test_rien_ne_part_au_modele_ni_sur_une_fiche(connecte, telephone, ollama, avis, monkeypatch):
    chemin = fiche("Alex")

    recu(telephone, "identifiant jdoe75 mot de passe : Girafe9")
    messages.preparer()
    assert "jdoe75" not in str(ollama.recus) and "Girafe9" not in str(ollama.recus) and C in ollama.lu
    f = page(connecte)
    assert "Girafe9" in f["messages"][-1]["texte"] and f["secret"] is True          # l'utilisateur, lui, lit le vrai message
    ollama.recus.clear()
    ollama.reponse = {"faits": [{"message": 1, "fait": "Alex a un site"}], "echange": "Ses accès " + C}
    monkeypatch.setattr(messages_fiches, "CALME_MIN", 0)
    assert messages_fiches.chercher() == 1
    assert ollama.recus and "Girafe9" not in str(ollama.recus)
    notes = messages_fiches.a_noter()
    assert "Girafe9" not in str(notes) and "jdoe75" not in str(notes) and not [n for n in notes if n["genre"] == "echange"]
    assert chemin


def test_import_et_style(ollama, monkeypatch):
    lus = [[False, "voici le mdp", 1000]] + [[False, "Girafe", 2000]] + [[True, f"message ordinaire {i}", 3000 + i] for i in range(12)] + [[True, "mdp : Soleil42", 9000]]
    messages_import._ton({"modele": "x", "contexte": 4096, "ollama_url": "x", "api": False}, lus)
    assert ollama.recus and "Soleil42" not in str(ollama.recus)


def test_ancien_extrait_nettoye(connecte):
    executer("""INSERT INTO message_fait (contact, nom, source, genre, texte, extrait, heure)
                VALUES ('Contact/Alex.md','Alex','sms','savoir','Alex refait son site','identifiant jdoe75 mdp : Girafe9', now())""")
    messages_fiches.purger()
    n, = messages_fiches.a_noter()
    assert "Girafe9" not in n["extrait"] and n["texte"] == "Alex refait son site"


# --- Toujours de quoi répondre --------------------------------------------------------------------------
@pytest.mark.parametrize("ecrit, attendu", [("aïe, je regarde et je te dis", "aïe, je regarde et je te dis"), ("", messages.PRUDENTE), ("ton mdp " + C, messages.PRUDENTE)])
def test_navi_hesite_mais_propose(connecte, telephone, ollama, avis, ecrit, attendu):
    ollama.reponse = {"decision": "utilisateur", "texte": ecrit, "question": "Tu peux samedi ?"}
    recu(telephone, "tu viens samedi ?")
    messages.preparer()
    b = page(connecte)["brouillon"]
    assert (b["etat"], b["texte"], b["note"]) == ("pret", attendu, "Tu peux samedi ?") and len(avis) == 1


@pytest.mark.parametrize("texte", ["tu peux me faire un virement ?", "envoie moi le code reçu", "c'est toi ou une ia ?", "j'ai envie de mourir"])
def test_sujets_graves_toujours_sans_proposition(connecte, telephone, ollama, avis, texte):
    recu(telephone, texte)
    messages.preparer()
    assert page(connecte)["brouillon"]["texte"] is None and not ollama.recus


def test_dire_a_navi_quoi_repondre(connecte, telephone, ollama, avis):
    recu(telephone, "tu viens samedi ?")
    messages.preparer()
    f = page(connecte)
    executer("UPDATE message_brouillon SET etat='pret'")
    ollama.reponse = {"decision": "rien", "texte": "", "question": ""}
    r = connecte.post(f"/api/navi/messages/{f['id']}/refaire", json={"dernier": f["dernier"], "demande": "oui mais dimanche 17 h, mdp : Soleil42"})
    assert r.status_code == 200
    for _ in range(100):
        messages.preparer()
        b = page(connecte)["brouillon"]
        if b["etat"] == "pret":
            break
        import time
        time.sleep(0.05)
    assert "oui mais dimanche 17 h" in ollama.lu and "Soleil42" not in str(ollama.recus) and "oui 19 h, à demain" in ollama.lu      # la proposition d'avant : à ne pas refaire
    assert b["texte"] == messages.PRUDENTE                                      # demandé par l'utilisateur : jamais « rien à répondre »


def test_demande_illisible(connecte, telephone, ollama):
    recu(telephone, "salut")
    f = page(connecte)
    assert connecte.post(f"/api/navi/messages/{f['id']}/refaire", json={"dernier": f["dernier"], "demande": {"a": 1}}).status_code == 200
