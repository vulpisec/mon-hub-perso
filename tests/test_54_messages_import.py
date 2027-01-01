"""Lot 77 — anciens messages importés (messages_import.py) : formats, qui est qui, relecture reprise, texte effacé."""
import datetime
import io
import json
import time
import zipfile

import pytest

import contacts
import messages
import messages_fiches
import messages_import as mi
import navi
from conftest import compter, executer
from test_51_messages import _note, fiche, ollama, avis, telephone  # noqa: F401

HIER = datetime.date.today() - datetime.timedelta(days=30)


@pytest.fixture(autouse=True)
def vide():
    executer("DELETE FROM message_import")


def wa(*lignes, d=f"{HIER:%d/%m/%Y}"):
    return "\n".join(f"{d}, {10 + i // 60}:{i % 60:02} - {l}" for i, l in enumerate(lignes))


def bavarder(n=8, qui="Alex 🎸", moi="L'utilisateur"):
    return [f"{qui if i % 2 else moi}: phrase numéro {i}" for i in range(n * 2)]


def envoyer(c, contenu, nom="Discussion WhatsApp avec Alex 🎸.txt"):
    return c.post("/api/navi/messages/import", files={"fichier": (nom, contenu if isinstance(contenu, bytes) else contenu.encode())})


def zipper(**membres):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in membres.items():
            z.writestr(n.replace("__", "/").replace("_p_", "."), t)
    return b.getvalue()


def ligne(sql):
    return navi._requete(sql)


def derouler():
    for _ in range(200):
        if not mi.avancer():
            return
    raise AssertionError("ne finit pas")


# --- Le chemin complet ------------------------------------------------------------------------------
def test_du_fichier_a_la_fiche(connecte, telephone, ollama, monkeypatch):
    r = envoyer(connecte, wa("Les messages et les appels sont chiffrés de bout en bout.", *bavarder(), "Alex 🎸: j'ai adopté un chien\nil s'appelle Pixel", "Alex 🎸: <Médias omis>"))
    assert r.status_code == 200, r.text
    c = r.json()["conversations"][0]
    assert (c["contact"], c["etat"], c["total"], c["source"]) == ("Contact/Alex.md", "choix", 17, "WhatsApp")
    assert mi.avancer() is False and ollama.recus == []                # rien avant « Relire »
    assert connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(c["id"]): "Contact/Alex.md"}}).status_code == 200

    def repondre(base, chemin, corps=None, delai=5):
        if chemin == "/api/version":
            return io.BytesIO(b"{}")
        s = corps["messages"][0]["content"]
        ollama.recus.append(corps)
        d = {"ton": "Tutoiement, phrases courtes", "exemples": [1, 99]} if s == mi.CONSIGNE_TON else {"faits": [{"message": 17, "fait": "Alex a un chien, Pixel"}], "echange": "Bavardage"}
        return io.BytesIO(json.dumps({"message": {"content": json.dumps(d)}}).encode())
    monkeypatch.setattr(navi, "_ollama", repondre)
    derouler()
    p = {x["genre"]: x for x in connecte.get("/api/navi/messages").json()["a_noter"]}
    assert p["savoir"]["texte"] == "Alex a un chien, Pixel" and p["savoir"]["extrait"].endswith("il s'appelle Pixel") and "echange" not in p
    assert p["savoir"]["heure"][:10] == HIER.isoformat()
    assert ligne("SELECT etat, messages, faits FROM message_import") == [("fini", [], [])]                 # le texte importé est effacé
    avant = navi._lire_note_coffre("Contact/Alex.md")[2]
    assert "Pixel" not in avant
    for x in p.values():
        assert connecte.post(f"/api/navi/messages/fiches/{x['id']}/noter", json={"texte": x["texte"]}).status_code == 200
    parties = {q["titre"]: q["texte"] for q in contacts.fiche("Contact/Alex.md")["parties"]}
    assert f"- {HIER.isoformat()} — Alex a un chien, Pixel" in parties["Ce qu'il faut savoir"]


def test_ton_a_partir_de_ses_propres_messages(connecte, telephone, ollama):
    lus = [[True, f"yo ça va {i} ?", 0] for i in range(12)] + [[False, "secret d'Alex", 0]]
    ollama.reponse = {"ton": "Tutoiement, sans majuscule", "exemples": [2, 50, "x"]}
    assert mi._ton(navi_reg(), lus) == "Tutoiement, sans majuscule « yo ça va 1 ? »" and "secret" not in ollama.lu
    assert mi._ton(navi_reg(), lus[:5]) is None


def navi_reg():
    return {"modele": "x", "contexte": 8192, "ollama_url": "http://x"}


# --- Formats ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("l,attendu", [
    ("26/12/2025, 21:04 - Alex: salut", (2025, 12, 26, 21, 4)), ("26/12/2025 à 21:04 - Alex: salut", (2025, 12, 26, 21, 4)),
    ("[26/12/2025 21:04:33] Alex: salut", (2025, 12, 26, 21, 4)), ("\u200e[26/12/25, 21:04:33] Alex: salut", (2025, 12, 26, 21, 4)),
    ("12/26/25, 9:04\u202fPM - Alex: salut", (2025, 12, 26, 21, 4)), ("26.12.25, 21:04 - Alex: salut", (2025, 12, 26, 21, 4)),
    ("2025-12-26, 21:04 - Alex: salut", (2025, 12, 26, 21, 4)), ("12/26/25, 12:04 AM - Alex: salut", (2025, 12, 26, 0, 4))])
def test_dates_whatsapp(l, attendu):
    (c,) = mi._whatsapp([l], "x.txt").values()
    (ms, texte), = c["auteurs"]["Alex"]
    d = datetime.datetime.fromtimestamp(ms / 1000, navi.FUSEAU)
    assert (d.year, d.month, d.day, d.hour, d.minute) == attendu and texte == "salut"


def test_whatsapp_en_zip_et_nom_d_iphone(connecte, telephone):
    z = zipper(_chat_p_txt=wa(*bavarder()))
    r = envoyer(connecte, z, "WhatsApp Chat - Alex 🎸.zip").json()
    assert r["conversations"][0]["nom"] == "Alex 🎸" and r["conversations"][0]["contact"] == "Contact/Alex.md"


def test_instagram(connecte, telephone):
    meta = lambda t: t.encode().decode("latin-1")
    ms = int(time.time() * 1000) - 86400_000

    def fil(*noms, n=8):
        return json.dumps({"participants": [{"name": meta(x)} for x in noms], "title": meta(noms[0]),
                           "messages": [{"sender_name": meta(noms[i % len(noms)]), "timestamp_ms": ms + i, "content": meta(f"été {i}")} for i in range(n * len(noms))]
                           + [{"sender_name": meta(noms[0]), "timestamp_ms": ms, "photos": []}]})
    z = zipper(your_instagram_activity__messages__inbox__alexgtr_123__message_1_p_json=fil("Alex G. 🌊", "Moi"),
               your_instagram_activity__messages__inbox__alexgtr_123__message_2_p_json=fil("Alex G. 🌊", "Moi", n=2),
               your_instagram_activity__messages__inbox__groupe_9__message_1_p_json=fil("Léa", "Tom", "Moi"), photo_p_jpg="x")
    _note("Contact/Alex.md", "---\ntype: contact\nprenom: Alex\nnavi_repond: oui\ninstagram: alexgtr\n---\n")
    r = envoyer(connecte, z, "instagram.zip").json()
    assert [(c["nom"], c["contact"], c["total"]) for c in r["conversations"]] == [("Alex G. 🌊", "Contact/Alex.md", 20)] and r["ecartees"] == 1
    lus = ligne("SELECT messages FROM message_import")[0][0]
    assert lus[0][1].startswith("été") and sum(m[0] for m in lus) == 10


def test_sms(connecte, telephone):
    fiche("Sam", repond=None, telephone='"+33612345678"')
    ms = int(time.time() * 1000) - 86400_000
    s = lambda a, t, b, n="Sam": f'  <sms protocol="0" address="{a}" date="{ms}" type="{t}" subject="null" body="{b}" contact_name="{n}" />'
    x = "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n<smses count=\"9\">\n" + "\n".join(
        [s("06 12 34 56 78", 1, f"&#55357;&#56832; l&apos;&#233;t&#233; {i}&#10;suite") for i in range(7)] + [s("+33612345678", 2, "ok"), s("+33612345678", 3, "brouillon")]
        + [s("36180", 1, "ta banque", "(Unknown)")] * 9 + ['  <mms address="+33612345678" date="1"><parts><part data="' + "A" * 250_000 + '" /></parts></mms>', s("+33612345678", 1, "après la photo")]) + "\n</smses>"
    r = envoyer(connecte, x, "sms-2026.xml").json()
    assert [(c["nom"], c["contact"], c["total"], c["source"]) for c in r["conversations"]] == [("Sam", "Contact/Sam.md", 9, "SMS")]
    lus = ligne("SELECT messages FROM message_import")[0][0]
    assert {"😀 l'été 0\nsuite", "après la photo", "ok"} < {m[1] for m in lus}


@pytest.mark.parametrize("contenu,nom,mot", [
    (b"bonjour", "x.txt", "Aucun message"), (b"PK\x03\x04abime", "x.zip", "abîmé"), (b"{pas du json", "x.json", "Aucun message"), (b"", "x.txt", "Aucun message"),
    (b'{"messages": [1, {}], "participants": [null]}', "message_1.json", "qui est qui")])
def test_fichier_illisible(connecte, telephone, contenu, nom, mot):
    r = envoyer(connecte, contenu, nom)
    assert r.status_code == 400 and mot in r.json()["detail"]


# --- Qui est qui ------------------------------------------------------------------------------------
def test_groupe_ou_inconnu_refuse(connecte, telephone):
    r = envoyer(connecte, wa(*bavarder(), *bavarder(qui="Léa")))
    assert r.status_code == 400 and "groupe" in r.json()["detail"]
    r = envoyer(connecte, wa(*bavarder(qui="Zoé")), "export.txt")
    assert r.status_code == 400 and compter("message_import") == 0


def test_nom_du_fichier_suffit_sans_fiche_devinee(connecte, telephone):
    c = envoyer(connecte, wa(*bavarder(qui="Zoé")), "Discussion WhatsApp avec Zoé.txt").json()["conversations"][0]
    assert c["nom"] == "Zoé" and c["contact"] is None


def test_fiche_de_travail_jamais_proposee(connecte, telephone):
    _note("Contact/Paul.md", "---\ntype: contact\nprenom: Paul\nreserve_travail: oui\n---\n")
    r = envoyer(connecte, wa(*bavarder(qui="Paul")), "Discussion WhatsApp avec Paul.txt").json()
    assert r["conversations"][0]["contact"] is None and "Contact/Paul.md" not in [f["chemin"] for f in r["fiches"]]
    assert connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(r["conversations"][0]["id"]): "Contact/Paul.md"}}).status_code == 400


def test_argent_et_vieux_messages_laisses(connecte, telephone):
    vieux = wa(*bavarder(), d="01/02/2015")
    r = envoyer(connecte, vieux + "\n" + wa(*bavarder(), "Alex 🎸: envoie moi ton RIB")).json()
    assert r["conversations"][0]["total"] == 16 and "RIB" not in json.dumps(ligne("SELECT messages FROM message_import")[0][0])


# --- Relecture --------------------------------------------------------------------------------------
def lancer(c, n=8):
    x = envoyer(c, wa(*bavarder(n))).json()["conversations"][0]
    c.post("/api/navi/messages/import/lancer", json={"choix": {str(x["id"]): x["contact"]}})
    return x


def test_pc_eteint_reprend_au_meme_endroit(connecte, telephone, ollama, monkeypatch):
    monkeypatch.setattr(mi, "PAQUET", 5)
    lancer(connecte)
    ollama.reponse = {"faits": [], "echange": ""}
    assert mi.avancer() and ligne("SELECT position FROM message_import") == [(5,)]
    ollama.eteint = True
    with pytest.raises(OSError):
        mi.avancer()
    assert ligne("SELECT position, etat FROM message_import") == [(5, "attente")]
    ollama.eteint = False
    derouler()
    assert ligne("SELECT position, etat, note FROM message_import") == [(16, "fini", "Rien d'utile trouvé.")]


def test_reponse_illisible_n_arrete_pas_tout(connecte, telephone, ollama):
    lancer(connecte)
    ollama.reponse = "pas du json"
    derouler()
    assert ligne("SELECT etat FROM message_import") == [("fini",)] and len(ollama.recus) <= mi.ESSAIS_MAX + 1


def test_arreter_efface_meme_pendant_la_relecture(connecte, telephone, ollama):
    lancer(connecte)
    ollama.reponse = {"faits": [{"message": 2, "fait": "Alex a un chat noir"}], "echange": ""}
    ollama.pendant = lambda: connecte.post("/api/navi/messages/import/arreter")
    derouler()
    assert compter("message_import") == 0 and connecte.get("/api/navi/messages").json()["a_noter"] == []


def test_l_essentiel_seulement(ollama):
    faits = [[f"fait {i}", "x", i * 86400_000] for i in range(100)]
    ollama.reponse = {"garder": [60, 1, 999, "a"]}
    assert [f[0] for f in mi._trier(navi_reg(), faits)] == ["fait 0", "fait 59", "fait 60"]
    ollama.reponse = "illisible"
    assert len(mi._trier(navi_reg(), faits)) == mi.ESSENTIEL
    assert mi._trier(navi_reg(), faits[:3]) == faits[:3]


def test_les_non_choisis_sont_effaces(connecte, telephone):
    lancer(connecte)
    envoyer(connecte, wa(*bavarder(qui="Zoé")), "Discussion WhatsApp avec Zoé.txt")
    envoyer(connecte, wa(*bavarder(qui="Léo")), "Discussion WhatsApp avec Léo.txt")
    r = {c["nom"]: c for c in connecte.get("/api/navi/messages/import").json()["conversations"]}
    assert set(r) == {"Alex 🎸", "Zoé", "Léo"}
    connecte.post("/api/navi/messages/import/lancer", json={"choix": {str(r["Zoé"]["id"]): "Contact/Alex.md"}})
    assert {n for (n,) in ligne("SELECT nom FROM message_import")} == {"Alex 🎸", "Zoé"}
    assert connecte.post("/api/navi/messages/import/lancer", json={"choix": {}}).status_code == 400


def test_oublie_apres_un_jour(connecte, telephone):
    envoyer(connecte, wa(*bavarder()))
    executer("UPDATE message_import SET cree_le = now() - interval '25 hours'")
    mi.purger()
    assert compter("message_import") == 0


def test_reserve_a_la_session(telephone):
    assert telephone.get("/api/navi/messages/import").status_code in (401, 403)
    assert envoyer(telephone, wa(*bavarder())).status_code in (401, 403)
