"""Lot 75 : les factures jointes aux objets (Maison) ne sont plus montrées dans Documents, sans jamais rien perdre."""
import os

import pytest

from commun import FICHIERS_DIR
from conftest import compter, executer


def objet(c, nom, achat="2024-05-02"):
    return c.post("/api/objets", json={"nom": nom, "date_achat": achat}).json()["id"]


def joindre(c, oid, contenu=b"%PDF-1.4 facture"):
    r = c.post(f"/api/objets/{oid}/facture", files={"file": ("ticket.pdf", contenu, "application/pdf")})
    assert r.status_code == 200, r.text
    return r.json()["facture"]["id"]


def dossier_de(fid):
    return executer("SELECT d.id, d.parent_id FROM fichier f JOIN dossier d ON d.id=f.dossier_id WHERE f.id=%s", (fid,))[0]


def racine(c):
    return {d["nom"]: d for d in c.get("/api/dossiers").json()}


def deposer(c, did, nom):
    r = c.post(f"/api/dossiers/{did}/fichiers", files={"file": (nom, nom.encode(), "application/pdf")})
    assert r.status_code == 200
    return r.json()["id"]


def trouves(c, q):
    return {(g["type"], r["titre"]) for g in c.get("/api/recherche", params={"q": q}).json()["groupes"] for r in g["resultats"]}


def test_dossier_factures_absent_mais_facture_ouverte_depuis_l_objet(connecte):
    oid = objet(connecte, "Vélo-route")
    fid = joindre(connecte, oid)
    assert racine(connecte) == {}
    facture = connecte.get("/api/objets").json()[0]["facture"]
    assert facture["id"] == fid
    assert connecte.get(f"/api/fichiers/{fid}/apercu").content == b"%PDF-1.4 facture"
    assert connecte.get(f"/api/fichiers/{fid}/download").status_code == 200


def test_facture_rangee_a_la_main_reste_visible(connecte):
    fid = joindre(connecte, objet(connecte, "Vélo-route"))
    joindre(connecte, objet(connecte, "Casque", "2023-01-10"), b"%PDF autre")
    annee, factures = dossier_de(fid)
    deposer(connecte, annee, "edf.pdf")
    # 2024 montre la facture EDF seule ; 2023 (que des factures d'objets) reste caché, et n'est pas compté.
    assert racine(connecte)["Factures"]["nb_sous"] == 1
    d = connecte.get(f"/api/dossiers/{factures}/contenu").json()
    assert [(s["nom"], s["nb_fichiers"]) for s in d["sous_dossiers"]] == [("2024", 1)]
    assert [f["nom"] for f in connecte.get(f"/api/dossiers/{annee}/contenu").json()["fichiers"]] == ["edf.pdf"]


@pytest.mark.parametrize("geste", ["detacher", "supprimer", "remplacer"])
def test_facture_sans_objet_reapparait(connecte, geste):
    oid = objet(connecte, "Vélo-route")
    fid = joindre(connecte, oid)
    if geste == "detacher":
        connecte.post(f"/api/objets/{oid}/facture/detacher")
    elif geste == "supprimer":
        connecte.delete(f"/api/objets/{oid}")
    else:
        joindre(connecte, oid, b"%PDF nouvelle")
    assert "Factures" in racine(connecte)
    assert [f["id"] for f in connecte.get(f"/api/dossiers/{dossier_de(fid)[0]}/contenu").json()["fichiers"]] == [fid]


def test_les_autres_dossiers_ne_changent_pas(connecte):
    vide = connecte.post("/api/dossiers", json={"nom": "Vide"}).json()["id"]
    admin = connecte.post("/api/dossiers", json={"nom": "Administratif"}).json()["id"]
    connecte.post("/api/dossiers", json={"nom": "Impôts", "parent_id": admin})
    deposer(connecte, admin, "avis.pdf")
    avant = racine(connecte)
    assert avant["Administratif"]["nb_sous"] == avant["Administratif"]["nb_fichiers"] == 1
    joindre(connecte, objet(connecte, "Vélo-route"))
    assert racine(connecte) == avant and avant["Vide"]["id"] == vide


def test_supprimer_un_dossier_n_emporte_pas_une_facture_cachee(connecte):
    fid = joindre(connecte, objet(connecte, "Vélo-route"))
    annee, factures = dossier_de(fid)
    edf = deposer(connecte, annee, "edf.pdf")
    for d in (annee, factures):
        r = connecte.delete(f"/api/dossiers/{d}")
        assert r.status_code == 409 and "Vélo-route" in r.json()["detail"]
    assert compter("fichier") == 2 and compter("corbeille") == 0
    nom = executer("SELECT nom_stockage FROM fichier WHERE id=%s", (fid,))[0][0]
    assert os.path.exists(os.path.join(FICHIERS_DIR, nom))
    # Le fichier visible supprimé, le dossier disparaît de lui-même.
    assert connecte.delete(f"/api/fichiers/{edf}").status_code == 200
    assert racine(connecte) == {}


def test_recherche_par_l_objet_et_non_par_documents(connecte):
    fid = joindre(connecte, objet(connecte, "Vélo-route"))
    assert trouves(connecte, "velo") == {("objet", "Vélo-route")}
    assert trouves(connecte, "factures") == set()
    deposer(connecte, dossier_de(fid)[0], "velo-assurance.pdf")
    assert trouves(connecte, "velo") == {("objet", "Vélo-route"), ("fichier", "velo-assurance.pdf")}
    assert ("dossier", "Factures") in trouves(connecte, "factures")
