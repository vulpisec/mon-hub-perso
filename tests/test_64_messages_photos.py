"""Lot 87 — photos des conversations (messages_photos.py) : reçues du téléphone, et préparées pour l'envoi."""
import io
import os
import time

import pytest
from PIL import Image

import messages
import messages_photos as mp
from conftest import compter, executer
from test_51_messages import avis, fiche, ms, ollama, page, telephone  # noqa: F401
from test_62_contacts_messages import image

A, B = "a" * 64, "b" * 64
FIL = "f" * 64


def recus(c, *lus):
    r = c.post("/api/messages/telephone/recus", json={"source": "whatsapp", "nom": "Alex 🎸", "fil": FIL, "reponse": True, "messages": list(lus)})
    assert r.status_code == 200, r.text
    return r.json()


def lu(texte, il_y_a=2, **k):
    return {"texte": texte, "heure": ms(il_y_a), "moi": False, **k}


def apporter(c, cle, octets=None):
    return c.post("/api/messages/telephone/photo", params={"image": cle}, content=octets if octets is not None else image(), headers={"Content-Type": "application/octet-stream"})


def fichiers():
    return os.listdir(mp.DOSSIER) if os.path.isdir(mp.DOSSIER) else []


def test_photo_recue(connecte, telephone, ollama):
    d = recus(telephone, lu("", image=A), lu("regarde", 1))
    assert d["photos"] == [A] and d["nouveaux"] == 2
    assert apporter(telephone, A).status_code == 200
    assert recus(telephone, lu("", image=A))["photos"] == []                       # déjà là : jamais redemandée
    assert apporter(telephone, A).status_code == 409
    m = page(connecte)["messages"][0]
    assert m["texte"] == "Photo" and len(m["photos"]) == 1
    r = connecte.get(f"/api/navi/messages/photo/{m['photos'][0]}", params={"telecharger": 1})
    assert r.content == image() and r.headers["content-disposition"].startswith("attachment") and r.headers["content-type"] == "image/jpeg"


def test_meme_message_remontre_avec_son_image(connecte, telephone, ollama):
    l = lu("📷 Photo")
    recus(telephone, l)
    assert recus(telephone, {**l, "texte": "", "image": A})["photos"] == [A]
    assert compter("message") == 1
    apporter(telephone, A)
    assert len(page(connecte)["messages"]) == 1 and page(connecte)["messages"][0]["photos"]


@pytest.mark.parametrize("cle", ["../x", "A" * 64, 12, None])
def test_image_mal_nommee_ignoree(connecte, telephone, ollama, cle):
    assert recus(telephone, lu("salut", image=cle))["photos"] == [] and compter("message_photo") == 0


def test_personne_non_suivie(telephone, ollama):
    r = telephone.post("/api/messages/telephone/recus", json={"source": "sms", "nom": "Inconnu", "fil": FIL, "reponse": True, "messages": [lu("x", image=A)]})
    assert r.json()["photos"] == [] and apporter(telephone, A).status_code == 409


def test_fausse_image_refusee(connecte, telephone, ollama):
    recus(telephone, lu("", image=A))
    assert apporter(telephone, A, b"<svg onload=alert(1)>").status_code == 400 and fichiers() == []


def test_reservees(connecte, client, telephone, ollama):
    recus(telephone, lu("", image=A))
    assert apporter(connecte, A).status_code == 403                                # la session n'apporte pas les photos du téléphone
    apporter(telephone, A)
    pid = page(connecte)["messages"][0]["photos"][0]
    assert telephone.get(f"/api/navi/messages/photo/{pid}").status_code == 403 and client.get(f"/api/navi/messages/photo/{pid}").status_code == 401
    assert telephone.get(f"/api/messages/telephone/photo/{pid}/image").status_code in (404, 410)      # il ne relit jamais une photo reçue


def envoyer(c, octets=None):
    return c.post(f"/api/navi/messages/{page(c)['id']}/photo", files={"fichier": ("x.jpg", octets or image(taille=(4000, 3000)), "image/jpeg")})


def test_photo_a_envoyer(connecte, telephone, ollama, avis):
    recus(telephone, lu("tu as la photo ?"))
    exif = Image.Exif()
    exif[0x010F] = "MonTelephone"
    r = envoyer(connecte, image(taille=(4000, 3000), exif=exif))
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert f"photo-message:{pid}" in str(avis)
    assert telephone.get(f"/api/messages/telephone/photo/{pid}").json() == {"nom": "Alex", "source": "whatsapp", "telephone": ""}
    b = telephone.get(f"/api/messages/telephone/photo/{pid}/image").content
    with Image.open(io.BytesIO(b)) as im:
        assert im.size == (2560, 1920) and not im.getexif()
    assert page(connecte)["photos"] == [{"id": pid, "etat": "ouverte"}] and not [m for m in page(connecte)["messages"] if m["moi"]]
    assert connecte.post(f"/api/navi/messages/photo/{pid}/envoyee").status_code == 200
    f = page(connecte)
    assert f["photos"] == [] and f["messages"][-1]["moi"] and f["messages"][-1]["photos"] == [pid] and f["brouillon"] is None
    assert connecte.post(f"/api/navi/messages/photo/{pid}/envoyee").status_code == 409
    assert telephone.get(f"/api/messages/telephone/photo/{pid}").status_code == 410


def test_annuler(connecte, telephone, ollama, avis):
    recus(telephone, lu("salut"))
    pid = envoyer(connecte).json()["id"]
    assert connecte.post(f"/api/navi/messages/photo/{pid}/annuler").status_code == 200
    assert fichiers() == [] and page(connecte)["photos"] == []


def test_menage(connecte, telephone, ollama):
    recus(telephone, lu("", image=A), lu("", 1, image=B))
    apporter(telephone, A)
    apporter(telephone, B)
    executer("UPDATE message SET heure = now() - interval '31 days' WHERE id = (SELECT min(id) FROM message)")
    for n in fichiers():
        os.utime(os.path.join(mp.DOSSIER, n), (time.time() - 7200,) * 2)
    messages.purger()
    assert compter("message_photo") == 1 and len(fichiers()) == 1


def test_navi_ne_recoit_pas_l_image(connecte, telephone, ollama, avis):
    recus(telephone, lu("", image=A))
    apporter(telephone, A)
    messages.preparer()
    assert "cannot see" in ollama.lu and "images" not in ollama.recus[-1]["messages"][-1]


def test_retour_a_la_liste_aussi_dans_le_hub_complet_sur_telephone():
    """Sur petit écran la liste laisse sa place à la conversation ou à la fiche : il faut toujours pouvoir y revenir."""
    racine = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")
    for nom, bouton in (("messages", "‹ Tous les messages"), ("contacts", "‹ Tous les contacts")):
        ligne = next(x for x in open(os.path.join(racine, "js", nom + ".js"), encoding="utf-8") if bouton in x)
        assert "historique" not in ligne
    assert ".ct-liste-retour{display:none}" in open(os.path.join(racine, "css", "contacts.css"), encoding="utf-8").read()
