"""Lot 78 — fiches créées ou complétées d'un coup (messages_personnes.py) : carnet d'adresses, liste oui / non, conversations importées."""
import json

import pytest

import contacts
import messages
import messages_personnes as mp
import navi
from conftest import compter, executer
from test_51_messages import _note, fiche, ollama, avis, telephone  # noqa: F401
from test_54_messages_import import bavarder, envoyer, wa

CARNET = """BEGIN:VCARD
VERSION:2.1
N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=C3=89meraude;Zo=C3=A9;;;
FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=5A=6F=C3=A9=20=
=C3=89meraude=20=F0=9F=8C=8A
TEL;HOME:01 02 03 04 05
TEL;CELL;PREF:06 11 22 33 44
EMAIL;HOME:Zoe@Exemple.fr
BDAY:1994-03-14
ORG:Mairie;Service
PHOTO;ENCODING=BASE64;JPEG:/9j/4AAQSkZJRgABAQAAAQABAAD
 AAAAAAAAAAAAAAAAAAAAAAAAAAAAA

END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:Alex 🎸
item1.TEL;type=CELL:+33 6 55 66 77 88
BDAY:--0705
END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:Messagerie
TEL:888
END:VCARD
""".replace("\n", "\r\n")


@pytest.fixture(autouse=True)
def vide():
    executer("DELETE FROM message_import")


def donner(c, texte=CARNET):
    r = envoyer(c, texte, "contacts.vcf")
    assert r.status_code == 200, r.text
    return r.json()


def personnes(c):
    return {p["nom"]: p for p in c.get("/api/navi/messages/personnes").json()["personnes"]}


def regler(c, **k):
    return c.put("/api/navi/messages/personnes", json=k)


def entete(chemin):
    return contacts.lire_entete(navi._lire_note_coffre(chemin)[2])


# --- Carnet -----------------------------------------------------------------------------------------
def test_lecture_du_carnet():
    zoe, alex = mp.lire_carnet(CARNET.splitlines())
    assert zoe == {"nom": "Zoé Émeraude 🌊", "prenom": "Zoé", "famille": "Émeraude", "telephone": "+33611223344", "email": "zoe@exemple.fr",
                   "organisation": "Mairie", "anniversaire": "anniversaire 14/03/1994"}
    assert alex == {"nom": "Alex 🎸", "telephone": "+33655667788", "anniversaire": "anniversaire 05/07"}


@pytest.mark.parametrize("texte", ["", "bonjour", "BEGIN:VCARD\nFN:Seul\nEND:VCARD", "BEGIN:VCARD\nTEL:0611223344\nEND:VCARD", "BEGIN:VCARD\nFN:X\nTEL:0611223344"])
def test_carnet_sans_rien_d_utile(connecte, telephone, texte):
    assert envoyer(connecte, texte, "x.vcf").status_code == 400


def test_du_carnet_aux_fiches(connecte, telephone):
    avant = compter("obsidian_note")
    assert donner(connecte)["carnet"] == 2 and compter("obsidian_note") == avant          # rien n'est créé sans choix
    p = personnes(connecte)
    assert p["Alex"]["fiche"] and "Alex 🎸" not in p and not p["Zoé Émeraude 🌊"]["fiche"]    # Alex a déjà une fiche, sous ce nom
    r = regler(connecte, oui=[p["Zoé Émeraude 🌊"]["cle"]]).json()
    assert r["creees"] == 1
    e = entete("Contact/Zoé Émeraude.md")
    assert (e["prenom"], e["nom"], e["telephone"], e["email"], e["nom_telephone"], e["navi_repond"]) == \
        ("Zoé", "Émeraude", "+33611223344", "zoe@exemple.fr", "Zoé Émeraude 🌊", "oui")
    assert e["dates_cles"] == ["anniversaire 14/03/1994"]
    assert "Zoé Émeraude 🌊" in telephone.get("/api/messages/telephone/reglages").json()["noms"]       # le nom exact de la notification
    assert [n for n in personnes(connecte) if n.startswith("Zoé")] == ["Zoé Émeraude"]


def test_completer_ne_remplace_rien(connecte, telephone):
    _note("Contact/Alex.md", "---\ntype: contact\nprenom: Alex\nnavi_repond: oui\nnom_telephone: Alex 🎸\nemail: a@b.fr\ndates_cles: [mariage 12/06]\n---\n\n## Ce qu'il faut savoir\n- à moi\n")
    donner(connecte)
    assert connecte.get("/api/navi/messages/personnes").json()["completables"] == 1
    assert connecte.post("/api/navi/messages/personnes/completer").json()["completees"] == 1
    e = entete("Contact/Alex.md")
    assert (e["telephone"], e["email"], e["nom_telephone"], e["dates_cles"]) == ("+33655667788", "a@b.fr", "Alex 🎸", ["mariage 12/06", "anniversaire 05/07"])
    assert "- à moi" in navi._lire_note_coffre("Contact/Alex.md")[2]
    assert connecte.post("/api/navi/messages/personnes/completer").json()["completees"] == 0


def test_meme_nom_autre_numero_autre_fiche(connecte, telephone):
    _note("Contact/Zoé Émeraude.md", '---\ntype: contact\nprenom: Zoé\nnom: Émeraude\ntelephone: "+33699999999"\n---\n')
    donner(connecte)
    regler(connecte, fiche=[personnes(connecte)["Zoé Émeraude 🌊"]["cle"]])
    assert entete("Contact/Zoé Émeraude.md")["telephone"] == "+33699999999"
    assert entete("Contact/Zoé Émeraude 2.md")["telephone"] == "+33611223344" and "navi_repond" not in entete("Contact/Zoé Émeraude 2.md")


def test_oui_et_non_sur_les_fiches(connecte, telephone):
    fiche("Sam", repond=None)
    p = personnes(connecte)
    assert p["Alex"]["oui"] and not p["Sam"]["oui"]
    assert regler(connecte, oui=[p["Sam"]["cle"]], non=[p["Alex"]["cle"]]).status_code == 200
    p = personnes(connecte)
    assert p["Sam"]["oui"] and not p["Alex"]["oui"] and entete("Contact/Alex.md")["navi_repond"] == "non"


@pytest.mark.parametrize("corps", [{"oui": ["f:Contact/Rien.md"]}, {"oui": ["f:Perso/Journal.md"]}, {"oui": ["c:0:0"]}, {"oui": ["c:1:-1"]}, {"oui": "x"}, {"oui": [1]}])
def test_liste_perimee_ou_illisible(connecte, telephone, corps):
    assert regler(connecte, **corps).status_code in (400, 409)


def test_fiche_de_travail_intouchable(connecte, telephone):
    _note("Contact/Zoé Émeraude.md", '---\ntype: contact\nprenom: Zoé\nnom: Émeraude\nreserve_travail: oui\ntelephone: "+33611223344"\n---\n')
    donner(connecte)
    p = personnes(connecte)
    assert "Zoé Émeraude" not in p and regler(connecte, oui=["f:Contact/Zoé Émeraude.md"]).status_code == 409
    regler(connecte, oui=[p["Zoé Émeraude 🌊"]["cle"]])
    assert "navi_repond" not in entete("Contact/Zoé Émeraude.md") and entete("Contact/Zoé Émeraude 2.md")["navi_repond"] == "oui"


def test_le_carnet_ne_part_pas_a_la_relecture(connecte, telephone, ollama):
    import messages_import as mi
    donner(connecte)
    assert connecte.get("/api/navi/messages/import").json()["conversations"] == [] and mi.avancer() is False
    x = envoyer(connecte, wa(*bavarder())).json()["conversations"][0]
    connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(x["id"]): x["contact"]}})
    connecte.post("/api/navi/messages/import/arreter")
    assert connecte.get("/api/navi/messages/personnes").json()["carnet"] == 2
    assert connecte.post("/api/navi/messages/personnes/oublier").json()["carnet"] == 0 and compter("message_import") == 0


# --- Fiche créée depuis une conversation ------------------------------------------------------------
def test_creer_depuis_une_conversation(connecte, telephone):
    c = envoyer(connecte, wa(*bavarder(qui="Léo Petit 🚲")), "Discussion WhatsApp avec Léo Petit 🚲.txt").json()["conversations"][0]
    assert c["creable"] and c["contact"] is None
    r = connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(c["id"]): "nouvelle"}, "oui": [c["id"]]}).json()
    assert r["conversations"][0]["contact"] == "Contact/Léo Petit.md" and r["conversations"][0]["etat"] == "attente"
    e = entete("Contact/Léo Petit.md")
    assert (e["prenom"], e["nom"], e["nom_telephone"], e["navi_repond"]) == ("Léo", "Petit", "Léo Petit 🚲", "oui")
    assert messages.qui("Léo Petit 🚲")["chemin"] == "Contact/Léo Petit.md"


def test_nom_de_la_conversation_ajoute_a_une_fiche(connecte, telephone):
    _note("Contact/Alex.md", "---\ntype: contact\nprenom: Alex\nnavi_repond: non\nnom_telephone: Alexandre\n---\n")
    c = envoyer(connecte, wa(*bavarder(qui="Voisin"))  , "Discussion WhatsApp avec Voisin.txt").json()["conversations"][0]
    connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(c["id"]): "Contact/Alex.md"}})
    e = entete("Contact/Alex.md")
    assert e["nom_messages"] == ["Voisin"] and e["nom_telephone"] == "Alexandre" and e["navi_repond"] == "non"


def test_un_numero_seul_ne_fait_pas_une_fiche(connecte, telephone):
    c = envoyer(connecte, wa(*bavarder(qui="+33 6 11 22 33 44")), "Discussion WhatsApp avec +33 6 11 22 33 44.txt").json()["conversations"][0]
    assert not c["creable"]
    assert connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(c["id"]): "nouvelle"}}).status_code == 400


def test_reserve_a_la_session(telephone):
    assert telephone.get("/api/navi/messages/personnes").status_code in (401, 403)
    assert regler(telephone, oui=[]).status_code in (401, 403)
