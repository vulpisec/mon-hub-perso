"""Lot 64 — contacts (contacts.py) : une fiche unique par personne, tirée des notes Contact/ du coffre.

La note reste la source, aucune information n'est perdue, les coordonnées n'ont qu'une forme, Navi reçoit une fiche
courte, et rien de tout cela n'est ouvert aux jetons ni aux modèles en ligne."""
import datetime
import json
import os

import pytest

import alertes
import contacts
import navi
import navi_prise
import obsidian
from conftest import client_jeton, executer

JOUR = datetime.date(2026, 12, 25)
STATIC = os.path.join(os.path.dirname(os.path.abspath(alertes.__file__)), "static")

# Une fiche écrite avec l'ancien modèle « connaissance » de l'utilisateur, à moitié remplie.
ANCIENNE = """---
type: contact
categorie: connaissance
nom: Test
prenom: Nadia
surnom:
aliases: [Nana]
je_l_appelle: []
relation: amie
niveau_proximite: proche
langues: [français]
canal: SMS
relance_jours: 30
dernier_contact: 2026-11-01
sujets_en_cours:
  - jardin
  - travaux
telephone: 06 11 22 33 44
rencontre_contexte: au club de lecture
tags: [contact, connaissance]
maj: 2026-11-01
---

%%
Champs :
## pas une partie
- canal : SMS / Signal
%%

# Nadia Test

## Identité
- **Qui c'est :** 
- **Lien avec moi :** amie du club

## Ce qu'il faut savoir
<!-- Centres d'intérêt, situation de vie -->
- Enfants :
  - Iris

## Échanges
<!-- Tenu par Navi, une ligne par échange -->
- 2026-10-02 — SMS — le jardin
- 2026-11-01 — en vrai — les travaux — et le chat

## Notes libres
"""
NADIA = "Contact/Connaissance/Nadia Test.md"


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(navi, "_aujourd_hui", lambda: JOUR)


def ecrire(rel, contenu):
    complet = os.path.join(obsidian.COFFRE, *rel.split("/"))
    os.makedirs(os.path.dirname(complet), exist_ok=True)
    with open(complet, "w", encoding="utf-8", newline="") as f:
        f.write(contenu)
    obsidian.indexer()


def note(rel=NADIA):
    with open(os.path.join(obsidian.COFFRE, *rel.split("/")), encoding="utf-8") as f:
        return f.read()


def lire(c, rel=NADIA):
    r = c.get("/api/contacts/fiche", params={"chemin": rel})
    assert r.status_code == 200, r.text
    return r.json()


def modifier(c, rel=NADIA, code=200, **corps):
    r = c.put("/api/contacts/fiche", json={"chemin": rel, "mtime": lire(c, rel)["mtime"], **corps})
    assert r.status_code == code, r.text
    return r.json()


def outil(nom, args):
    return json.loads(navi._executer(nom, args, navi._contexte_ecriture()))


# --- Lecture -------------------------------------------------------------------------------------------
def test_ancienne_fiche_lue_sans_etre_touchee(connecte):
    ecrire(NADIA, ANCIENNE)
    ecrire("Contact/Index.md", "# Mes contacts")
    d = connecte.get("/api/contacts").json()
    assert [(x["nom"], x["detail"], x["depuis"], x["a_relancer"], x["travail"]) for x in d["contacts"]] == [("Nadia Test", "amie", 54, True, False)]
    f = lire(connecte)
    assert f["champs"]["telephone"] == "+33611223344" and f["champs"]["sujets_en_cours"] == ["jardin", "travaux"]
    assert f["champs"]["rencontre_contexte"] == "au club de lecture", "un champ d'un ancien modèle reste visible"
    assert [(p["titre"], p["vue"]) for p in f["parties"]] == [("Identité", "- **Lien avec moi :** amie du club"),
                                                             ("Ce qu'il faut savoir", "- Enfants :\n  - Iris"), ("Notes libres", "")]
    assert f["echanges"] == [{"date": "2026-11-01", "canal": "en vrai", "sujets": "les travaux — et le chat"},
                             {"date": "2026-10-02", "canal": "SMS", "sujets": "le jardin"}]
    assert [p["titre"] for p in f["manquantes"]] == ["Comment je lui parle"]
    assert note() == ANCIENNE


@pytest.mark.parametrize("entete,attendu", [
    ("categorie: client", True), ("categorie: collegue\nclient: ACME", True), ("categorie: client\nreserve_travail: non", False),
    ("categorie: collegue", False), ("reserve_travail: oui", True), ("prenom: X", False)])
def test_fiche_reservee_au_travail(entete, attendu):
    assert contacts.reservee(contacts.lire_entete(f"---\ntype: contact\n{entete}\n---\n")) is attendu


@pytest.mark.parametrize("chemin", ["Perso/Secret.md", "Contact/Index.md", "Contact/Absent.md", "Contact/../Perso/Secret.md", ""])
def test_rien_d_autre_que_les_fiches(connecte, chemin):
    ecrire("Perso/Secret.md", "---\ntype: contact\n---\nsecret")
    ecrire("Contact/Index.md", "# Index")
    for r in (connecte.get("/api/contacts/fiche", params={"chemin": chemin}),
              connecte.put("/api/contacts/fiche", json={"chemin": chemin, "mtime": 1, "champs": {"nom": "x"}}),
              connecte.post("/api/contacts/echange", json={"chemin": chemin, "date": "2026-12-01", "sujets": "x"})):
        assert r.status_code in (400, 404), r.text
    assert note("Perso/Secret.md").endswith("secret")


# --- Coordonnées ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("f,v,attendu", [
    (contacts.telephone, "06 12 34 56 78", "+33612345678"), (contacts.telephone, "+33 (0)6.12.34.56.78", "+33612345678"),
    (contacts.telephone, "0033 6 12 34 56 78", "+33612345678"), (contacts.telephone, "+330612345678", "+33612345678"),
    (contacts.telephone, "+32 470 12 34 56", "+32470123456"), (contacts.telephone, "06 12 34", None), (contacts.telephone, "Paul", None),
    (contacts.telephone, "+33 6 12 34", None),
    (contacts.email, " Paul@Exemple.FR ", "paul@exemple.fr"), (contacts.email, "paul@exemple", None),
    (contacts.instagram, "@Paul.Du_33", "paul.du_33"), (contacts.instagram, "https://www.instagram.com/paul/?hl=fr", "paul"),
    (contacts.instagram, "Paul Dupont", None)])
def test_une_seule_forme(f, v, attendu):
    if attendu is None:
        with pytest.raises(ValueError):
            f(v)
    else:
        assert f(v) == attendu and f(attendu) == attendu


def test_en_tete_relu_a_l_identique_par_un_vrai_yaml():
    yaml = pytest.importorskip("yaml")
    for v in ("+33612345678", "12345", "a: b", "#tag", "[x]", "oui", "yes", "null", "@paul", "c'est lui", "- tiret", "fin:", "{a}", "2 # 3", "%x", "simple"):
        ecrit = contacts.yaml(v)
        assert yaml.safe_load(f"k: {ecrit}") == {"k": v}, ecrit
        assert contacts.lire_entete(f"---\nk: {ecrit}\n---\n")["k"] == v
    assert yaml.safe_load("k: " + contacts.yaml(["a, b", "c: d", ""])) == {"k": ["a b", "c: d"]}


# --- Écriture -------------------------------------------------------------------------------------------
def test_modifier_ne_change_que_ce_qui_est_demande(connecte):
    ecrire(NADIA, ANCIENNE)
    f = modifier(connecte, champs={"instagram": "@Nana", "email": "", "nom_telephone": "Nana ❤", "telephone": "06 11 22 33 45"})
    assert f["champs"]["instagram"] == "nana" and f["avertissements"] == []
    attendu = (ANCIENNE.replace("telephone: 06 11 22 33 44", 'telephone: "+33611223345"').replace("maj: 2026-11-01", "maj: 2026-12-25\ninstagram: nana\nnom_telephone: Nana ❤"))
    assert sorted(note().split("\n")) == sorted(attendu.split("\n"))
    avant = note()
    modifier(connecte, champs={"instagram": "nana"})
    assert note() == avant, "rien de changé : la note n'est pas réécrite"
    assert executer("SELECT count(*) FROM obsidian_version WHERE chemin=%s", (NADIA,))[0][0] == 1


def test_parties_modifiees_ajoutees_et_titres_neutralises(connecte):
    ecrire(NADIA, ANCIENNE.replace("\n", "\r\n"))
    f = lire(connecte)
    i = next(p["i"] for p in f["parties"] if p["titre"] == "Ce qu'il faut savoir")
    f = modifier(connecte, parties=[{"i": i, "texte": "- Iris\n## Échanges\nx"}, {"titre": "Comment je lui parle", "texte": "Court, sans emoji."},
                                    {"i": next(p["i"] for p in f["parties"] if p["titre"] == "Notes libres"), "texte": "note"}])
    assert [p["titre"] for p in f["parties"]] == ["Identité", "Ce qu'il faut savoir", "Comment je lui parle", "Notes libres"]
    assert f["parties"][1]["texte"] == "- Iris\n### Échanges\nx" and f["parties"][3]["texte"] == "note"
    assert len(f["echanges"]) == 2 and "- **Lien avec moi :** amie du club" in note()
    for p in ({"titre": "Échanges", "texte": "x"}, {"titre": "Autre", "texte": "x"}, {"i": 99, "texte": "x"}, {"i": 3, "texte": "x"}, {"i": 0}):
        modifier(connecte, code=400, parties=[p])


@pytest.mark.parametrize("champs", [{"telephone": "06"}, {"email": "x"}, {"canal": "pigeon"}, {"relance_jours": "-3"}, {"relance_jours": "x"},
                                    {"dernier_contact": "hier"}, {"chemin": "x"}, {"type": "x"}, {"nom": ["a"]}, {"tutoiement": "toi"}])
def test_valeurs_refusees(connecte, champs):
    ecrire(NADIA, ANCIENNE)
    modifier(connecte, code=400, champs=champs)
    assert note() == ANCIENNE


def test_injection_dans_l_en_tete_impossible(connecte):
    ecrire(NADIA, ANCIENNE)
    modifier(connecte, champs={"relation": "amie\ntype: autre\n---\n# x"})
    assert contacts.lire_entete(note())["type"] == "contact"


def test_fiche_changee_ailleurs(connecte):
    ecrire(NADIA, ANCIENNE)
    m = lire(connecte)["mtime"]
    ecrire(NADIA, ANCIENNE + "\nécrit dans Obsidian\n")
    os.utime(os.path.join(obsidian.COFFRE, *NADIA.split("/")), (m + 5, m + 5))
    r = connecte.put("/api/contacts/fiche", json={"chemin": NADIA, "mtime": m, "champs": {"surnom": "Mu"}})
    assert r.status_code == 409 and isinstance(r.json()["detail"], str)
    assert "écrit dans Obsidian" in note() and "Mu\n" not in note().split("---")[1]


def test_meme_numero_sur_deux_fiches(connecte):
    ecrire(NADIA, ANCIENNE)
    connecte.post("/api/contacts", json={"prenom": "Paul", "nom": "Essai"})
    f = modifier(connecte, "Contact/Paul Essai.md", champs={"telephone": "0611223344"})
    assert f["avertissements"] == ["Numéro : aussi sur la fiche de Nadia Test."]


def test_nouvelle_fiche_courte(connecte):
    f = connecte.post("/api/contacts", json={"prenom": "Paul", "nom": "Essai", "relation": "collègue: réseau"}).json()
    assert f["chemin"] == "Contact/Paul Essai.md" and f["champs"]["relation"] == "collègue: réseau"
    t = note(f["chemin"])
    assert "<!--" not in t and "%%" not in t and "categorie" not in t and len(t) < 300
    assert connecte.post("/api/contacts", json={"prenom": "paul", "nom": "essai"}).status_code == 409
    assert connecte.post("/api/contacts", json={"relation": "ami"}).status_code == 400
    assert connecte.post("/api/contacts", json={"prenom": "../../Perso/x"}).json()["chemin"].startswith("Contact/")


def test_nouvelle_fiche_d_apres_la_note_modele(connecte):
    ecrire("Modèles/Modèle - Contact.md", "---\ntype: contact\nprenom:\nnom:\nlangues: [français]\nsurnom:\naliases: []\ntags: [contact]\nmaj: {{date:YYYY-MM-DD}}\n---\n"
           "%%\naide\n%%\n\n# {{title}}\n\n## Ce qu'il faut savoir\n<!-- x -->\n\n## Cadeaux\n\n## Échanges\n")
    f = connecte.post("/api/contacts", json={"prenom": "Paul"}).json()
    t = note(f["chemin"])
    assert "## Cadeaux" in t and "# Paul\n" in t and "langues: [français]" in t and "maj: 2026-12-25" in t
    assert not any(x in t for x in ("surnom", "aliases", "nom:\n", "%%", "<!--", "{{")), t


def test_echange_note(connecte):
    ecrire(NADIA, ANCIENNE)
    envoi = lambda **k: connecte.post("/api/contacts/echange", json={"chemin": NADIA, "date": "2026-12-24", "canal": "SMS", "sujets": "Noël", **k})
    f = envoi().json()
    assert f["echanges"][0] == {"date": "2026-12-24", "canal": "SMS", "sujets": "Noël"} and (f["depuis"], f["a_relancer"]) == (1, False)
    f = envoi(date="2026-09-01", sujets="rentrée").json()
    assert f["champs"]["dernier_contact"] == "2026-12-24", "un échange plus ancien ne recule pas la date"
    assert [envoi(**k).status_code for k in ({"date": "2026-12-26"}, {"date": "x"}, {"sujets": " "})] == [400] * 3


# --- Navi ----------------------------------------------------------------------------------------------
def test_navi_recoit_une_fiche_courte():
    lignes = "\n".join(f"- 2026-{m:02d}-{j:02d} — SMS — sujet {m}/{j}" for m in range(1, 11) for j in range(1, 29))
    ecrire(NADIA, ANCIENNE.replace("- 2026-10-02 — SMS — le jardin", lignes))
    for r in (outil("contacts", {"nom": "Nadia"})["fiche"], outil("lire_note", {"nom": "Nadia Test"})["contenu"]):
        assert "<!--" not in r and "%%" not in r and "Qui c'est" not in r and "surnom" not in r and "[]" not in r
        assert "relation: amie" in r and "- Iris" in r and "les travaux" in r
        assert r.count("sujet ") == 4 and "(276 plus anciens non montrés)" in r
        assert len(r) < len(ANCIENNE) and len(r) < 700
    ecrire(NADIA, ANCIENNE + "blabla " * 5000)
    r = outil("contacts", {"nom": "Nadia"})["fiche"]
    assert len(r) < contacts.NAVI_MAX + 60 and "les travaux" in r and "coupée" in r, "les notes libres sont coupées en premier"


def test_navi_liste_bornee_et_relances_d_abord():
    for i in range(60):
        ecrire(f"Contact/P{i}.md", f"---\ntype: contact\nprenom: P{i}\nrelance_jours: {30 if i == 59 else ''}\n---\n")
    ecrire("Contact/Clients/C.md", "---\ntype: contact\ncategorie: client\nprenom: Zoé\ndernier_contact: 2026-12-20\n---\n")
    r = outil("contacts", {})
    assert len(r["contacts"]) == contacts.NAVI_LISTE and r["contacts"][0].startswith("P59 · relance") and "21 autres" in r["non_montres"]
    assert "Zoé · client · work only · dernier échange 2026-12-20 (il y a 5 j)" in r["contacts"]
    assert "?" not in "".join(r["contacts"]) and r["a_relancer"] == ["P59 (jamais noté pour un seuil de 30 j)"]
    assert outil("contacts", {"nom": "Zoé"})["fiche"].split("\n")[1].startswith("WORK ONLY")


def test_navi_ecrit_au_meme_format():
    ecrire(NADIA, ANCIENNE)
    assert "fait" in outil("mettre_a_jour_contact", {"nom": "Nadia", "champs": {"telephone": "0611223345", "instagram": "@Mu", "sujets_en_cours": "jardin, chat",
                                                                                "tutoiement": "tu"}, "echange": "le chat", "canal": "SMS"})["resultat"]
    e = contacts.lire_entete(note())
    assert (e["telephone"], e["instagram"], e["sujets_en_cours"], e["tutoiement"], e["dernier_contact"]) == ("+33611223345", "mu", ["jardin", "chat"], "tu", "2026-12-25")
    avant = note()
    for champs in ({"telephone": "06"}, {"reserve_travail": "non"}, {"tutoiement": "x"}):
        assert "erreur" in outil("mettre_a_jour_contact", {"nom": "Nadia", "champs": champs})
    assert note() == avant
    ecrire("Contact/Index.md", "mon index")
    assert "erreur" in outil("creer_contact", {"nom_complet": "Index"}) and note("Contact/Index.md") == "mon index"
    assert "fait" in outil("creer_contact", {"nom_complet": "Paul Essai", "relation": "voisin", "a_savoir": "a un chien"})["resultat"]
    assert "a un chien" in note("Contact/Paul Essai.md")


# --- Rien ne sort ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("droits", ["lecture", "ecriture", "proposition", "kiosque"])
def test_ferme_a_tous_les_jetons(jeton, droits):
    ecrire(NADIA, ANCIENNE)
    c = client_jeton(jeton(droits)[0])
    for m, u in (("GET", "/api/contacts"), ("GET", "/api/contacts/fiche"), ("POST", "/api/contacts"), ("PUT", "/api/contacts/fiche"), ("POST", "/api/contacts/echange")):
        assert c.request(m, u, params={"chemin": NADIA}, json={} if m != "GET" else None).status_code == 403


def test_ouvrir_les_notes_en_ligne_n_ouvre_pas_les_contacts(monkeypatch):
    ecrire(NADIA, ANCIENNE)
    ecrire("Perso/Jardin.md", "le jardin")
    r = navi_prise.reglages()
    r["domaines"] = {**r["domaines"], "notes": True, "contacts": False}
    for args in ({"nom": "Nadia Test"}, {"nom": "Nana"}, {"nom": NADIA}):
        assert "contenu" not in navi_prise._lire_note(r, args)[0]
    assert "contenu" in navi_prise._lire_note(r, {"nom": "Jardin"})[0]
    trouve = json.dumps(navi_prise._rechercher(r, {"texte": "jardin"})[0], ensure_ascii=False)
    assert "Jardin" in trouve and "Nadia" not in trouve


def test_page():
    lu = lambda *p: open(os.path.join(STATIC, *p), encoding="utf-8").read()
    js = lu("js", "contacts.js")
    assert "innerHTML" not in js and 'rel = "noopener noreferrer"' in js
    assert 'id="ct-card"' in lu("index.html") and 'id="ct-zone-m"' in lu("m", "index.html")
