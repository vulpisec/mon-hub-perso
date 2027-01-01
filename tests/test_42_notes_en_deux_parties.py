"""Lot 67 — import et export séparés : « miennes » (les notes de l'utilisateur) et « navi » (dossiers Navi et Hub).

Un import dans une partie ne crée, ne remplace et ne supprime jamais rien dans l'autre."""
import io
import os
import zipfile

import pytest

import obsidian
from conftest import executer

MIENNES = {"Idées.md": "mes idées", "Navi.md": "une note à moi sur Navi", "Sport/Vélo.md": "sortie"}
NAVI = {"Hub/Feuille de route.md": "la suite", "Navi/Mémoire/Goûts.md": "aime le riz"}
STATIC = os.path.join(os.path.dirname(os.path.abspath(obsidian.__file__)), "static")


def coffre_lu():
    out = {}
    for racine, sous, fichiers in os.walk(obsidian.COFFRE):
        sous[:] = [d for d in sous if not d.startswith(".")]
        for f in fichiers:
            p = os.path.join(racine, f)
            with open(p, encoding="utf-8") as x:
                out[os.path.relpath(p, obsidian.COFFRE).replace(os.sep, "/")] = x.read()
    return out


def importer(c, notes, partie="", absentes="0", apercu="0", code=200):
    t = io.BytesIO()
    if isinstance(notes, bytes):
        t = io.BytesIO(notes)
    else:
        with zipfile.ZipFile(t, "w") as z:
            for rel, texte in notes.items():
                z.writestr(rel, texte)
    r = c.post("/api/obsidian/import", files={"fichier": ("coffre.zip", t.getvalue(), "application/zip")},
               data={"apercu": apercu, "supprimer_absentes": absentes, "partie": partie})
    assert r.status_code == code, r.text
    return r.json()


def exporter(c, partie="", modifiees=0):
    r = c.get("/api/obsidian/export", params={"partie": partie, "modifiees": modifiees})
    assert r.status_code == 200, r.text
    return r


def noms(r):
    return sorted(n for n in zipfile.ZipFile(io.BytesIO(r.content)).namelist() if not n.endswith("/"))


@pytest.fixture
def coffre(connecte):
    importer(connecte, {**MIENNES, **NAVI})          # tout est connu comme importé : « absentes » pourrait tout jeter
    assert coffre_lu() == {**MIENNES, **NAVI}
    return connecte


@pytest.mark.parametrize("rel,attendu", [("Navi/a.md", "navi"), ("hub/a/b.md", "navi"), ("Navi.md", "miennes"), ("Navigation/a.md", "miennes"),
                                         ("Sport/Navi/a.md", "miennes"), ("a.md", "miennes")])
def test_partie_d_une_note(rel, attendu):
    assert obsidian.partie_de(rel) == attendu


def test_memes_dossiers_que_les_onglets():
    with open(os.path.join(STATIC, "js/obsidian.js"), encoding="utf-8") as f:
        js = f.read()
    assert "FONCTIONNEMENT = [" + ", ".join(f'"{d}"' for d in obsidian.DOSSIERS_NAVI) + "]" in js
    assert all(f'["{cle}", "{nom}"]' in js for cle, nom in obsidian.PARTIES.items())


def test_export_separe(coffre):
    a, b = exporter(coffre, "miennes"), exporter(coffre, "navi")
    assert noms(a) == sorted(MIENNES) and noms(b) == sorted(NAVI)
    assert not [n for n in zipfile.ZipFile(io.BytesIO(a.content)).namelist() if n.lower().startswith(("navi/", "hub/"))], "pas même un dossier vide"
    assert "mes-notes" in a.headers["content-disposition"] and "navi-et-hub" in b.headers["content-disposition"]
    assert noms(exporter(coffre)) == sorted({**MIENNES, **NAVI})
    assert coffre.get("/api/obsidian/export", params={"partie": "tout"}).status_code == 400


def test_export_des_modifiees_separe(coffre):
    coffre.put("/api/obsidian/note", json={"chemin": "Navi/Mémoire/Goûts.md", "contenu": "aime les pâtes"})
    etat = coffre.get("/api/obsidian/arbre").json()["import"]
    assert (etat["miennes"]["modifiees_hub"], etat["navi"]["modifiees_hub"]) == (0, 1)
    assert noms(exporter(coffre, "navi", 1)) == ["Navi/Mémoire/Goûts.md"]
    assert coffre.get("/api/obsidian/export", params={"partie": "miennes", "modifiees": 1}).status_code == 404


@pytest.mark.parametrize("partie,ici,ailleurs", [("miennes", MIENNES, NAVI), ("navi", NAVI, MIENNES)])
def test_supprimer_les_absentes_ne_touche_que_sa_partie(coffre, partie, ici, ailleurs):
    garde = list(ici)[0]
    a = importer(coffre, {garde: "v2"}, partie, absentes="1", apercu="1")
    assert a["resume"]["absentes"] == len(ici) - 1 and not set(ailleurs) & {x for l in a["details"].values() for x in l}
    d = importer(coffre, {garde: "v2"}, partie, absentes="1")
    assert d["supprimees"] == len(ici) - 1
    assert coffre_lu() == {garde: "v2", **ailleurs}


@pytest.mark.parametrize("partie,ici", [("miennes", MIENNES), ("navi", NAVI)])
def test_zip_de_tout_le_coffre(coffre, partie, ici):
    """Un zip complet : seules les notes de l'onglet sont prises, même différentes ou nouvelles dans l'autre."""
    zip_ = {**{c: t + " (zip)" for c, t in {**MIENNES, **NAVI}.items()}, "Neuve.md": "n", "Navi/Neuve.md": "n"}
    d = importer(coffre, zip_, partie, absentes="1")
    assert d["autre_partie"] == len(zip_) - len(ici) - 1 and d["nb_notes_zip"] == len(ici) + 1
    attendu = {**MIENNES, **NAVI, **{c: t for c, t in zip_.items() if obsidian.partie_de(c) == partie}}
    assert coffre_lu() == attendu
    assert executer("SELECT count(*) FROM obsidian_import WHERE chemin LIKE '%%Neuve.md'")[0][0] == 1


@pytest.mark.parametrize("partie,zip_", [("navi", MIENNES), ("miennes", NAVI)])
def test_zip_du_mauvais_onglet_refuse(coffre, partie, zip_):
    d = importer(coffre, zip_, partie, absentes="1", code=400)
    assert obsidian.PARTIES["navi" if partie == "miennes" else "miennes"] in d["detail"]
    assert coffre_lu() == {**MIENNES, **NAVI}
    importer(coffre, zip_, "autre", code=400)


@pytest.mark.parametrize("partie", ["miennes", "navi"])
def test_aller_retour(coffre, partie):
    z = exporter(coffre, partie).content
    assert importer(coffre, z, partie, absentes="1")["resume"] | {"identiques": 0} == dict.fromkeys(
        ("nouvelles", "modifiees", "modifiees_aussi_hub", "identiques", "absentes", "creees_hub", "contacts"), 0)
    assert coffre_lu() == {**MIENNES, **NAVI}


def test_zip_d_un_seul_dossier_du_coffre(coffre):
    """« Navi/… » seul dans le zip : c'est le dossier Navi, pas un coffre qui s'appellerait Navi."""
    d = importer(coffre, {"Navi/Mémoire/Goûts.md": "v2", "Navi/Neuve.md": "n"}, "navi")
    assert d["racine_retiree"] is None and coffre_lu()["Navi/Mémoire/Goûts.md"] == "v2" and "Navi/Neuve.md" in coffre_lu()
    assert importer(coffre, {"Sport/Course.md": "c"}, "miennes")["racine_retiree"] is None and "Sport/Course.md" in coffre_lu()
    # Le dossier du coffre lui-même, même s'il porte le nom d'un de ses dossiers.
    assert importer(coffre, {"MonCoffre/" + c: t for c, t in MIENNES.items()}, "miennes")["racine_retiree"] == "MonCoffre"
    assert importer(coffre, {"Sport/" + c: t for c, t in MIENNES.items()}, "miennes")["racine_retiree"] == "Sport"
    assert not [c for c in coffre_lu() if c.startswith(("MonCoffre", "Sport/Sport"))]


def test_dernier_import_par_partie(coffre):
    lu = lambda: coffre.get("/api/obsidian/arbre").json()["import"]
    avant = lu()
    assert avant["miennes"]["date"] == avant["navi"]["date"], "un import de tout le coffre compte pour les deux"
    importer(coffre, NAVI, "navi")
    exporter(coffre, "miennes")
    apres = lu()
    assert apres["miennes"]["date"] == avant["miennes"]["date"] and apres["navi"]["date"] > avant["navi"]["date"]
    assert apres["miennes"]["dernier_export"] and not apres["navi"]["dernier_export"]


def test_page():
    with open(os.path.join(STATIC, "js/obsidian.js"), encoding="utf-8") as f:
        js = f.read()
    assert 'fd.append("partie", partieImport)' in js and '"/api/obsidian/export?partie=" + p' in js
