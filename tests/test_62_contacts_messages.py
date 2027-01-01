"""Lot 84 — messages rangés avec les contacts, et une photo par contact (contacts_photos.py)."""
import base64
import io
import os
import re

import pytest
from PIL import Image

import contacts_photos as cp
import messages_personnes as mp
import obsidian
from conftest import compter, executer
from test_51_messages import _note, avis, ollama, telephone  # noqa: F401
from test_54_messages_import import envoyer

@pytest.fixture
def fiche(connecte):
    _note("Contact/Alex.md", "---\ntype: contact\nprenom: Alex\nnom_telephone: Alex 🎸\nnavi_repond: oui\n---\n")


APP = os.path.dirname(os.path.abspath(cp.__file__))


def image(fmt="JPEG", taille=(900, 600), couleur=(200, 30, 30), **k):
    s = io.BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", taille, couleur).save(s, fmt, **k)
    return s.getvalue()


def poser(c, chemin="Contact/Alex.md", octets=None):
    return c.post("/api/contacts/photo", params={"chemin": chemin}, files={"fichier": ("x.jpg", octets if octets is not None else image(), "image/jpeg")})


def fichiers():
    return sorted(os.listdir(cp.DOSSIER)) if os.path.isdir(cp.DOSSIER) else []


def test_photo_carree_sans_position(connecte, fiche):
    exif = Image.Exif()
    exif[0x010F] = "MonTelephone"
    exif.get_ifd(0x8825)[1] = "N"
    r = poser(connecte, octets=image(exif=exif))
    assert r.status_code == 200, r.text
    adresse = r.json()["photo"]
    rep = connecte.get(adresse)
    assert rep.status_code == 200 and rep.headers["content-type"] == "image/jpeg" and "private" in rep.headers["cache-control"]
    im = Image.open(io.BytesIO(rep.content))
    assert im.size == (480, 480) and not im.getexif() and b"MonTelephone" not in rep.content
    liste = {c["chemin"]: c for c in connecte.get("/api/contacts").json()["contacts"]}
    assert liste["Contact/Alex.md"]["photo"] == adresse


def test_photo_transparente_sur_fond_blanc():
    with Image.open(io.BytesIO(cp.reduire(image("PNG", couleur=(0, 0, 0, 0))))) as im:
        assert min(im.getpixel((10, 10))) > 250


@pytest.mark.parametrize("octets", [b"", b"bonjour", image()[:300], b"<svg onload=alert(1)>"])
def test_photo_refusee(connecte, fiche, octets):
    assert poser(connecte, octets=octets).status_code == 400
    assert compter("contact_photo") == 0 and fichiers() == []


def test_photo_trop_lourde_ou_trop_grande(connecte, fiche, monkeypatch):
    monkeypatch.setattr(cp, "OCTETS_MAX", 100)
    assert poser(connecte).status_code == 413
    monkeypatch.undo()
    monkeypatch.setattr(cp, "POINTS_MAX", 1000)
    with pytest.raises(ValueError):
        cp.reduire(image())


def test_photo_seulement_sur_une_fiche(connecte, fiche):
    _note("Notes/Idées.md", "rien")
    for chemin in ("Notes/Idées.md", "Contact/Personne.md", "../secret.md"):
        assert poser(connecte, chemin).status_code in (400, 404)
    for nom in ("x.jpg", "..%2F..%2Fmain.py", "0" * 32 + ".jpg"):
        assert connecte.get("/api/contacts/photo/" + nom).status_code == 404


def test_photo_reservee_a_la_session(connecte, client, fiche):
    adresse = poser(connecte).json()["photo"]
    assert client.get(adresse).status_code == 401


def test_retirer_puis_restaurer(connecte, fiche):
    adresse = poser(connecte).json()["photo"]
    r = connecte.delete("/api/contacts/photo", params={"chemin": "Contact/Alex.md"})
    assert r.status_code == 200 and r.json()["photo"] is None and connecte.get(adresse).status_code == 404
    assert connecte.delete("/api/contacts/photo", params={"chemin": "Contact/Alex.md"}).status_code == 404
    e = connecte.get("/api/corbeille").json()
    lot = next(x for x in (e if isinstance(e, list) else e.get("elements") or e.get("lots")) if x["libelle"] == "Photo de Alex")
    assert connecte.post(f"/api/corbeille/{lot['id']}/restaurer").status_code == 200
    assert connecte.get(adresse).status_code == 200


def test_remplacer_garde_l_ancienne(connecte, fiche):
    a = poser(connecte).json()["photo"]
    b = poser(connecte, octets=image(couleur=(0, 0, 255))).json()["photo"]
    assert a != b and len(fichiers()) == 1 and compter("contact_photo") == 1 and compter("corbeille") == 1


def test_photo_suit_la_fiche_renommee(connecte, fiche):
    adresse = poser(connecte).json()["photo"]
    r = connecte.post("/api/obsidian/deplacer", json={"chemin": "Contact/Alex.md", "nom": "Alexandre"})
    assert r.status_code == 200, r.text
    assert connecte.get("/api/contacts/fiche", params={"chemin": "Contact/Alexandre.md"}).json()["photo"] == adresse


def test_fiche_effacee_puis_menage(connecte, fiche):
    poser(connecte)
    _note("Contact/Bea.md", "---\ntype: contact\nprenom: Bea\n---\n")
    assert connecte.delete("/api/obsidian/note", params={"chemin": "Contact/Alex.md"}).status_code == 200
    cp.purger()
    assert compter("contact_photo") == 1                   # encore dans les notes supprimées : elle peut revenir
    os.remove(os.path.join(obsidian.COFFRE, obsidian.CORBEILLE, "Contact", "Alex.md"))
    cp.purger()
    assert compter("contact_photo") == 0 and compter("corbeille") == 1


def test_menage_ne_conclut_rien_sans_coffre(connecte, fiche, monkeypatch):
    poser(connecte)
    monkeypatch.setattr(obsidian, "actif", lambda: False)
    cp.purger()
    assert compter("contact_photo") == 1


def test_nouvelle_fiche_n_herite_pas(connecte, fiche):
    executer("INSERT INTO contact_photo (contact, fichier) VALUES ('Contact/Zed.md', 'a.jpg')")
    r = connecte.post("/api/contacts", json={"prenom": "Zed"})
    assert r.status_code == 200, r.text
    assert compter("contact_photo") == 0


# --- Photos du carnet d'adresses ----------------------------------------------------------------------
def _carnet(entete, avant=""):
    b = base64.b64encode(image(taille=(700, 700))).decode()
    plis = "\r\n ".join([entete + avant + b[:60]] + [b[i:i + 74] for i in range(60, len(b), 74)])
    return "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex 🎸\r\nTEL;TYPE=CELL:0655667788\r\n" + plis + "\r\nBDAY:--0705\r\nEND:VCARD\r\n"


@pytest.mark.parametrize("entete, avant", [("PHOTO;ENCODING=b;TYPE=JPEG:", ""), ("PHOTO;ENCODING=BASE64;JPEG:", ""), ("PHOTO:", "data:image/jpeg;base64,")])
def test_photo_lue_dans_le_carnet(entete, avant):
    p, = mp.lire_carnet(_carnet(entete, avant).splitlines())
    with Image.open(io.BytesIO(base64.b64decode(p["photo"]))) as im:
        assert im.size == (256, 256)
    assert p["anniversaire"] == "anniversaire 05/07"


def test_photo_du_carnet_par_adresse_jamais_ouverte():
    p, = mp.lire_carnet("BEGIN:VCARD\nFN:Alex\nTEL:0655667788\nPHOTO;VALUE=uri:https://exemple.fr/a.jpg\nEND:VCARD".splitlines())
    assert "photo" not in p


def test_carnet_complete_sans_remplacer(connecte, telephone, fiche):
    assert envoyer(connecte, _carnet("PHOTO;ENCODING=b;TYPE=JPEG:"), "c.vcf").status_code == 200
    assert connecte.post("/api/navi/messages/personnes/completer").status_code == 200
    a = connecte.get("/api/contacts/fiche", params={"chemin": "Contact/Alex.md"}).json()["photo"]
    assert a
    connecte.post("/api/navi/messages/personnes/completer")
    assert connecte.get("/api/contacts/fiche", params={"chemin": "Contact/Alex.md"}).json()["photo"] == a and len(fichiers()) == 1


# --- La fiche et la conversation se retrouvent -------------------------------------------------------
def test_liens_entre_messages_et_fiche(connecte, telephone, fiche):
    executer("INSERT INTO message_fil (id, source, contact, nom, fil) VALUES (901,'sms','Contact/Alex.md','Alex','f')")
    executer("INSERT INTO message (fil_id, moi, texte, heure) VALUES (901, false, 'salut', now())")
    adresse = poser(connecte).json()["photo"]
    f, = connecte.get("/api/navi/messages").json()["fils"]
    assert f["contact"] == "Contact/Alex.md" and f["photo"] == adresse
    assert connecte.get("/api/contacts/fiche", params={"chemin": "Contact/Alex.md"}).json()["conversation"] is True
    connecte.delete("/api/obsidian/note", params={"chemin": "Contact/Alex.md"})
    assert all(f["contact"] is None for f in connecte.get("/api/navi/messages").json()["fils"])     # plus de bouton vers une fiche absente


def test_messages_ranges_dans_contacts():
    lire = lambda *p: open(os.path.join(APP, "static", *p), encoding="utf-8").read()
    nav, page, tel = lire("js", "navigation.js"), lire("index.html"), lire("m", "index.html")
    assert '"#navi/messages": "#contacts/messages"' in nav                       # anciens favoris
    assert re.search(r'data-secteur="contacts".*?id="ct-card".*?id="ms-card".*?</details>', page, re.S)
    assert 'id="v-messages"' in tel                                              # l'appli Hub ouvre /m/#messages
    for vue in ("v-contacts", "v-messages"):
        bloc = tel[tel.index(f'id="{vue}"'):].split("</section>")[0]
        assert 'data-aller="contacts"' in bloc and 'data-aller="messages"' in bloc


def test_deux_messageries_une_seule_fiche(connecte, telephone, fiche):
    """Lot 86 : la page réunit les conversations par fiche ; la réponse part par la conversation choisie."""
    for i, s in enumerate(("sms", "instagram")):
        executer(f"INSERT INTO message_fil (id, source, contact, nom, fil, reponse) VALUES ({910 + i},'{s}','Contact/Alex.md','Alex','{i}', true)")
        executer(f"INSERT INTO message (fil_id, moi, texte, heure) VALUES ({910 + i}, false, 'salut {s}', now())")
    connecte.put("/api/navi/messages/reglages", json={"actif": True})
    fils = {f["source"]: f for f in connecte.get("/api/navi/messages").json()["fils"]}
    assert {f["contact"] for f in fils.values()} == {"Contact/Alex.md"} and set(fils) == {"SMS", "Instagram"}
    r = connecte.post(f"/api/navi/messages/{fils['Instagram']['id']}/envoyer", json={"texte": "ok", "dernier": fils["Instagram"]["dernier"]})
    assert r.status_code == 200, r.text
    assert [e["source"] for e in telephone.post("/api/messages/telephone/prendre", json={}).json()["envois"]] == ["instagram"]
