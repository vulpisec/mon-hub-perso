"""Lot 65 — les fiches de contact sont cachées des notes et jamais dans un téléchargement du coffre.

Elles restent lisibles et modifiables depuis la page Contacts, Navi les lit toujours, un import ne les écrase ni ne
les supprime, et rien ne devient introuvable : une note de Contact/ qui n'est pas une fiche reste une note."""
import io
import os
import zipfile

import pytest

import navi
import navi_prise
import obsidian
from conftest import executer

FICHE = "Contact/Nadia Test.md"
TEXTE = "---\ntype: contact\nprenom: Nadia\nnom: Test\nrelation: amie d'enfance\ntags: [secretcontact]\n---\n\n## Ce qu'il faut savoir\n- habite Annecy, voir [[Vélo]]\n"
VELO = "# Vélo\nAvec [[Nadia Test]] près d'Annecy #sortie\n"
STATIC = os.path.join(os.path.dirname(os.path.abspath(obsidian.__file__)), "static")


def ecrire(rel, contenu):
    complet = os.path.join(obsidian.COFFRE, *rel.split("/"))
    os.makedirs(os.path.dirname(complet), exist_ok=True)
    with open(complet, "w", encoding="utf-8", newline="") as f:
        f.write(contenu)
    obsidian.indexer()


def lire(rel):
    with open(os.path.join(obsidian.COFFRE, *rel.split("/")), encoding="utf-8") as f:
        return f.read()


@pytest.fixture
def coffre(connecte):
    ecrire(FICHE, TEXTE)
    ecrire("Sport/Vélo.md", VELO)
    ecrire("Navi/Mémoire/Goûts.md", "# Goûts")
    return connecte


def zipper(notes):
    t = io.BytesIO()
    with zipfile.ZipFile(t, "w") as z:
        for rel, texte in notes.items():
            z.writestr(rel, texte)
    return t.getvalue()


def importer(c, notes, apercu="0", absentes="0"):
    r = c.post("/api/obsidian/import", files={"fichier": ("coffre.zip", zipper(notes), "application/zip")},
               data={"apercu": apercu, "supprimer_absentes": absentes})
    assert r.status_code == 200, r.text
    return r.json()


def exporter(c, modifiees=0):
    r = c.get("/api/obsidian/export", params={"modifiees": modifiees})
    return zipfile.ZipFile(io.BytesIO(r.content)).namelist() if r.status_code == 200 else r.status_code


@pytest.mark.parametrize("chemin,contenu,attendu", [
    (FICHE, TEXTE, True), ("contact/x.md", TEXTE, True), ("Contact/a/b.md", '---\r\ntype: "contact"\r\n---\r\n', True),
    ("Contact/Index.md", "# Index", False), ("Modèles/Modèle - Contact.md", TEXTE, False), ("Contacts/x.md", TEXTE, False),
    ("Contact/x.md", "", False)])
def test_ce_qui_est_une_fiche(chemin, contenu, attendu):
    assert obsidian.est_fiche(chemin, contenu) is attendu


def test_cachees_de_la_carte_notes(coffre):
    a = coffre.get("/api/obsidian/arbre").json()
    assert sorted(n["chemin"] for n in a["notes"]) == ["Navi/Mémoire/Goûts.md", "Sport/Vélo.md"]
    assert "Contact" not in a["dossiers"] and a["fiches"] == [FICHE]
    r = coffre.get("/api/obsidian/recherche", params={"q": "Annecy"}).json()
    assert [n["chemin"] for n in r["notes"]] == ["Sport/Vélo.md"] and [e["nom"] for e in r["etiquettes"]] == ["sortie"]
    assert coffre.get("/api/obsidian/recherche", params={"etiquette": "secretcontact"}).json()["notes"] == []
    assert FICHE not in str(coffre.get("/api/resume/jour").json().get("notes_recentes"))
    velo = coffre.get("/api/obsidian/note", params={"chemin": "Sport/Vélo.md"}).json()
    assert velo["retroliens"] == [] and velo["liens"] == [{"cible": "Nadia Test", "chemin": FICHE}], "le lien vers la personne marche toujours"


def test_note_du_dossier_contact_qui_n_est_pas_une_fiche(coffre):
    ecrire("Contact/Index.md", "# Index")
    a = coffre.get("/api/obsidian/arbre").json()
    assert "Contact/Index.md" in [n["chemin"] for n in a["notes"]] and "Contact" in a["dossiers"]
    assert "Contact/Index.md" in exporter(coffre)


def test_jamais_dans_un_telechargement(coffre):
    for modifiees in (0, 1):
        noms = exporter(coffre, modifiees)
        assert "Sport/Vélo.md" in noms and not [n for n in noms if n.lower().startswith("contact")]
    importer(coffre, {"Sport/Vélo.md": VELO, "Navi/Mémoire/Goûts.md": "# Goûts"})
    assert [p["modifiees_hub"] for p in coffre.get("/api/obsidian/arbre").json()["import"].values()] == [0, 0], "une fiche ne compte pas comme note à exporter"
    assert exporter(coffre, 1) == 404


def test_accessible_depuis_la_page_contacts(coffre):
    n = coffre.get("/api/obsidian/note", params={"chemin": FICHE}).json()
    assert n["contenu"] == TEXTE and [r["chemin"] for r in n["retroliens"]] == ["Sport/Vélo.md"]
    r = coffre.put("/api/obsidian/note", json={"chemin": FICHE, "contenu": TEXTE + "- aime le vélo\n", "mtime": n["mtime"]})
    assert r.status_code == 200 and lire(FICHE).endswith("aime le vélo\n")
    v = coffre.get("/api/obsidian/versions", params={"chemin": FICHE}).json()
    assert [x["contenu"] for x in v] == [TEXTE]


def test_import_ne_touche_pas_aux_fiches(coffre):
    executer("INSERT INTO obsidian_import (chemin, sha, importe_le) VALUES (%s, 'x', now())", (FICHE,), lire=False)
    # Zip venu d'un export : les fiches n'y sont pas. Sans protection, « supprimer les absentes » les jetterait.
    d = importer(coffre, {"Sport/Vélo.md": VELO}, absentes="1")
    assert d["resume"]["absentes"] == 0 and FICHE not in str(d) and lire(FICHE) == TEXTE
    # Zip d'un vieux coffre : la fiche d'avant n'écrase pas celle du hub, une fiche inconnue est ajoutée.
    vieux = {FICHE: TEXTE.replace("Annecy", "Lyon"), "Contact/Zoé.md": "---\ntype: contact\nprenom: Zoé\n---\n", "Sport/Vélo.md": VELO}
    assert importer(coffre, vieux, apercu="1")["resume"]["contacts"] == 1
    d = importer(coffre, vieux)
    assert (d["resume"]["contacts"], d["resume"]["nouvelles"], d["resume"]["modifiees_aussi_hub"]) == (1, 1, 0)
    assert lire(FICHE) == TEXTE and "Zoé" in lire("Contact/Zoé.md")


def test_dossier_contact_ni_supprime_ni_renomme(coffre):
    ecrire("Contact/Index.md", "# Index")
    r = [coffre.delete("/api/obsidian/note", params={"chemin": "Contact"}),
         coffre.post("/api/obsidian/deplacer", json={"chemin": "Contact", "nom": "Gens"}),
         coffre.post("/api/obsidian/deplacer", json={"chemin": "Contact", "dossier": "Sport"})]
    assert [x.status_code for x in r] == [400] * 3 and "fiches de contact" in r[0].json()["detail"]
    assert lire(FICHE) == TEXTE
    assert coffre.delete("/api/obsidian/note", params={"chemin": "Sport"}).status_code == 200, "les autres dossiers se suppriment comme avant"


def test_deux_corbeilles(coffre):
    for c in (FICHE, "Sport/Vélo.md"):
        assert coffre.delete("/api/obsidian/note", params={"chemin": c}).status_code == 200
    vue = lambda **p: [x["chemin"] for x in coffre.get("/api/obsidian/corbeille", params=p).json()]
    assert vue() == ["Sport/Vélo.md"] and vue(contacts=1) == [FICHE]
    assert coffre.delete("/api/obsidian/corbeille").json() == {"supprimes": 1}
    assert vue() == [] and vue(contacts=1) == [FICHE], "vider la corbeille des notes n'efface pas une fiche cachée"
    assert coffre.post("/api/obsidian/corbeille/restaurer", json={"chemin": FICHE}).json()["chemin"] == FICHE
    coffre.delete("/api/obsidian/note", params={"chemin": FICHE})
    assert coffre.delete("/api/obsidian/corbeille", params={"contacts": 1}).json() == {"supprimes": 1}
    assert vue(contacts=1) == [] and os.listdir(os.path.join(obsidian.COFFRE, obsidian.CORBEILLE)) == []


def test_recherche_globale(coffre):
    g = {x["type"]: x for x in coffre.get("/api/recherche", params={"q": "annecy"}).json()["groupes"]}
    assert [r["id"] for r in g["obsidian"]["resultats"]] == ["Sport/Vélo.md"]
    assert g["contact"]["resultats"] == [{"id": FICHE, "titre": "Nadia Test", "detail": "amie d'enfance", "type": "contact", "secteur": "contacts"}]


def test_navi_lit_toujours_les_fiches_et_rien_ne_part_en_ligne(coffre):
    assert "Annecy" in navi._outil_lire_note({"nom": "Nadia Test"})["contenu"]
    assert "Nadia Test" in str(navi._outil_rechercher({"texte": "annecy"}))
    assert navi_prise.TYPES_RECHERCHE["contact"] == "contacts"


def test_pages():
    page = lambda f: open(os.path.join(STATIC, f), encoding="utf-8").read()
    js, contacts = page("js/obsidian.js"), page("js/contacts.js")
    assert 'data-onglet="miennes"' in page("index.html") and 'data-onglet="navi"' in page("index.html")
    assert "arbre.fiches" in js and "window.Contacts.ouvrir(chemin)" in js
    assert "Accéder à la note" in contacts and "innerHTML" not in contacts
