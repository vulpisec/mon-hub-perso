"""3. Protection des donnees — corbeille (corbeille.py).

Pour chaque module qui supprime : la suppression cree bien une entree dans la corbeille, les lignes
(et leurs fichiers) disparaissent, puis la restauration remet tout, avec les identifiants d'origine.
"""
import json
import os
from dataclasses import dataclass, field

import pytest

import corbeille
from commun import FICHIERS_DIR, MINIATURES_DIR, PHOTOS_DIR
from conftest import compter, executer


@dataclass
class Cas:
    module: str
    action: tuple                                   # (methode, chemin[, corps json])
    lignes: list                                    # [(table, colonne, valeur)] supprimees puis restaurees
    fichiers: list = field(default_factory=list)    # chemins deplaces dans la corbeille puis remis


def _ecrire(chemin, contenu=b"contenu de test"):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as f:
        f.write(contenu)


def _id(r):
    assert r.status_code == 200, r.text
    return r.json()["id"]


# --- Fabrication des elements a supprimer, module par module -------------------------------
def cas_objet(c):
    i = _id(c.post("/api/objets", json={"nom": "Vélo"}))
    return Cas("objets", ("DELETE", f"/api/objets/{i}"), [("objet", "id", i)])


def cas_mouvement(c):
    i = _id(c.post("/api/finance/mouvements", json={"type": "depense", "montant": 12.5, "date_op": "2026-11-01"}))
    return Cas("finance", ("DELETE", f"/api/finance/mouvements/{i}"), [("finance_mouvement", "id", i)])


def cas_categorie(c):
    i = _id(c.post("/api/finance/categories", json={"nom": "Vacances"}))
    return Cas("finance", ("DELETE", f"/api/finance/categories/{i}"), [("finance_categorie", "id", i)])


def cas_compte(c):
    i = _id(c.post("/api/finance/comptes", json={"nom": "Livret A"}))
    return Cas("finance", ("DELETE", f"/api/finance/comptes/{i}"), [("compte", "id", i)])


def cas_projet(c):
    i = _id(c.post("/api/finance/projets", json={"nom": "Montre GPS", "budget": 500}))
    return Cas("finance", ("DELETE", f"/api/finance/projets/{i}"), [("projet", "id", i)])


def cas_frigo(c):
    i = _id(c.post("/api/stock", json={"nom": "Yaourt"}))
    return Cas("frigo", ("DELETE", f"/api/stock/{i}"), [("stock", "id", i)])


def cas_recette(c):
    i = _id(c.post("/api/recettes", json={"nom": "Gratin", "ingredients": [
        {"nom": "Pomme de terre", "grammes": 400}, {"nom": "Crème", "grammes": 200}]}))
    return Cas("recettes", ("DELETE", f"/api/recettes/{i}"),
               [("recette", "id", i), ("recette_ingredient", "recette_id", i)])


def cas_repas(c):
    i = _id(c.post("/api/journal", json={"nom": "Riz"}))
    return Cas("macros", ("DELETE", f"/api/journal/{i}"), [("journal_alim", "id", i)])


def cas_evenement(c):
    i = _id(c.post("/api/agenda", json={"titre": "Piscine", "jour": "2026-12-01"}))
    return Cas("agenda", ("DELETE", f"/api/agenda/{i}"), [("evenement", "id", i)])


def cas_photo(c):
    i = executer("INSERT INTO photo (fichier, nom_origine) VALUES ('test-photo.jpg', 'IMG_0001.jpg') RETURNING id")[0][0]
    fichiers = [os.path.join(PHOTOS_DIR, "test-photo.jpg"), os.path.join(MINIATURES_DIR, "test-photo.jpg")]
    for f in fichiers:
        _ecrire(f)
    return Cas("photos", ("DELETE", f"/api/photos/{i}"), [("photo", "id", i)], fichiers)


def cas_album(c):
    i = _id(c.post("/api/albums", json={"nom": "Vacances"}))
    return Cas("photos", ("DELETE", f"/api/albums/{i}"), [("album", "id", i)])


def cas_releve(c):
    i = _id(c.post("/api/compteurs/releves", json={"type": "electricite", "date_releve": "2026-11-01", "index_valeur": 1234}))
    return Cas("compteurs", ("DELETE", f"/api/compteurs/releves/{i}"), [("compteur_releve", "id", i)])


def cas_seance(c):
    import sport_fit
    sha = "a" * 64
    # version_calcul a jour : sinon le module relance un recalcul de fond des seances.
    i = executer("INSERT INTO fit_seance (sha256, nom_fichier, sport, debut, resume, version_calcul) "
                 "VALUES (%s, 'test.fit', 'course', now(), '{}'::jsonb, %s) RETURNING id",
                 (sha, getattr(sport_fit, "VERSION_CALCUL", 1)))[0][0]
    executer("INSERT INTO fit_serie (seance_id, donnees) VALUES (%s, '{}'::jsonb)", (i,), lire=False)
    fichier = os.path.join(sport_fit.FIT_DIR, sha + ".fit")
    _ecrire(fichier)
    return Cas("sport", ("DELETE", f"/api/sport/seances/{i}"),
               [("fit_seance", "id", i), ("fit_serie", "seance_id", i)], [fichier])


def cas_materiel(c):
    i = _id(c.post("/api/sport/materiel", json={"nom": "Chaussures"}))
    return Cas("sport", ("DELETE", f"/api/sport/materiel/{i}"), [("sport_materiel", "id", i)])


def cas_note(c):
    i = _id(c.post("/api/notes", json={"titre": "Idée", "contenu": "texte"}))
    return Cas("notes", ("DELETE", f"/api/notes/{i}"), [("note", "id", i)])


def cas_course(c):
    i = _id(c.post("/api/courses", json={"nom": "Lait"}))
    return Cas("courses", ("DELETE", f"/api/courses/{i}"), [("courses_article", "id", i)])


def cas_courses_terminees(c):
    i = _id(c.post("/api/courses", json={"nom": "Œufs"}))
    assert c.patch(f"/api/courses/{i}", json={"coche": True}).status_code == 200
    return Cas("courses", ("POST", "/api/courses/terminer", {}), [("courses_article", "id", i)])


def cas_conversation_navi(c):
    i = executer("INSERT INTO navi_conversation (titre) VALUES ('Test') RETURNING id")[0][0]
    executer("INSERT INTO navi_message (conversation_id, role, contenu) VALUES (%s,'user','bonjour'), (%s,'assistant','hello')",
             (i, i), lire=False)
    return Cas("navi", ("DELETE", f"/api/navi/conversations/{i}"),
               [("navi_conversation", "id", i), ("navi_message", "conversation_id", i)])


def _fichier_dans(c, dossier_id, nom):
    r = c.post(f"/api/dossiers/{dossier_id}/fichiers", files={"file": (nom, b"PDF de test", "application/pdf")})
    i = _id(r)
    stockage = executer("SELECT nom_stockage FROM fichier WHERE id=%s", (i,))[0][0]
    return i, os.path.join(FICHIERS_DIR, stockage)


def cas_fichier(c):
    d = _id(c.post("/api/dossiers", json={"nom": "Factures"}))
    i, chemin = _fichier_dans(c, d, "facture.pdf")
    return Cas("documents", ("DELETE", f"/api/fichiers/{i}"), [("fichier", "id", i)], [chemin])


def cas_dossier(c):
    d = _id(c.post("/api/dossiers", json={"nom": "Administratif"}))
    s = _id(c.post("/api/dossiers", json={"nom": "Impôts", "parent_id": d}))
    f1, c1 = _fichier_dans(c, d, "a.pdf")
    f2, c2 = _fichier_dans(c, s, "b.pdf")
    return Cas("documents", ("DELETE", f"/api/dossiers/{d}"),
               [("dossier", "id", d), ("dossier", "id", s), ("fichier", "id", f1), ("fichier", "id", f2)], [c1, c2])


def cas_calendrier(c):
    r = c.post("/api/agenda/calendriers", json={"nom": "Asso", "couleur": "#112233"})
    assert r.status_code == 200, r.text
    i = executer("SELECT id FROM calendrier WHERE nom='Asso'")[0][0]
    executer("INSERT INTO calendrier_silence (calendrier_id, debut, fin, motif) "
             "VALUES (%s, '2026-12-24', '2026-12-26', 'Noël')", (i,), lire=False)
    return Cas("agenda", ("DELETE", f"/api/agenda/calendriers/{i}"),
               [("calendrier", "id", i), ("calendrier_silence", "calendrier_id", i)])


def cas_calendrier_ics(c):
    """Le lien ICS secret, les jours de rappel et les occurrences reviennent aussi."""
    i = executer("INSERT INTO calendrier (nom, type, url_ics, rappels_jours, nb_evenements) VALUES "
                 "('Boulot', 'ics', 'https://exemple.test/secret.ics', '{1,2,3}', 1) RETURNING id")[0][0]
    executer("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour, heure) "
             "VALUES (%s, 'k1', 'Réunion', '2026-12-28', '09:30')", (i,), lire=False)
    return Cas("agenda", ("DELETE", f"/api/agenda/calendriers/{i}"),
               [("calendrier", "id", i), ("evenement_externe", "calendrier_id", i)])


def cas_essentiel(c):
    i = _id(c.post("/api/essentiels", json={"nom": "Café", "seuil": 1}))
    return Cas("courses", ("DELETE", f"/api/essentiels/{i}"), [("essentiel", "id", i)])


def cas_recurrence(c):
    i = executer("INSERT INTO finance_recurrence (type, montant, libelle, jour_du_mois) "
                 "VALUES ('depense', 650, 'Loyer', 5) RETURNING id")[0][0]
    return Cas("finance", ("DELETE", f"/api/finance/recurrences/{i}"), [("finance_recurrence", "id", i)])


def cas_regle_documents(c):
    i = _id(c.post("/api/documents/regles", json={"nom": "Impôts", "mots_cles": ["avis d'impôt", "dgfip"],
                                                  "dossier": "Impôts", "nom_fichier": "{annee} avis"}))
    return Cas("documents", ("DELETE", f"/api/documents/regles/{i}"), [("doc_regle", "id", i)])


CAS = [cas_objet, cas_mouvement, cas_categorie, cas_compte, cas_projet, cas_frigo, cas_recette, cas_repas,
       cas_evenement, cas_photo, cas_album, cas_releve, cas_seance, cas_materiel, cas_note, cas_course,
       cas_courses_terminees, cas_conversation_navi, cas_fichier, cas_dossier,
       cas_calendrier, cas_calendrier_ics, cas_essentiel, cas_recurrence, cas_regle_documents]


def _compte(table, colonne, valeur):
    return compter(table, f"{colonne}=%s", (valeur,))


@pytest.mark.parametrize("fabrique", CAS, ids=[f.__name__[4:] for f in CAS])
def test_suppression_par_la_corbeille_puis_restauration(connecte, fabrique):
    cas = fabrique(connecte)
    avant = {(t, col, v): _compte(t, col, v) for t, col, v in cas.lignes}
    assert all(avant.values()), f"élément de départ absent : {avant}"
    contenus = {(t, col, v): executer(f"SELECT row_to_json(x)::text FROM {t} x WHERE {col}=%s ORDER BY 1", (v,))
                for t, col, v in cas.lignes}

    methode, chemin, *corps = cas.action
    r = connecte.request(methode, chemin, json=corps[0] if corps else None)
    assert r.status_code == 200, r.text
    for t, col, v in cas.lignes:
        assert _compte(t, col, v) == 0, f"{t} {col}={v} toujours là après suppression"
    entrees = executer("SELECT id, module FROM corbeille")
    assert len(entrees) == 1 and entrees[0][1] == cas.module, entrees
    for f in cas.fichiers:
        assert not os.path.exists(f), f"{f} devrait être dans la corbeille"

    r = connecte.post(f"/api/corbeille/{entrees[0][0]}/restaurer")
    assert r.status_code == 200, r.text
    for t, col, v in cas.lignes:
        assert _compte(t, col, v) == avant[(t, col, v)], f"{t} {col}={v} non restauré"
        apres = executer(f"SELECT row_to_json(x)::text FROM {t} x WHERE {col}=%s ORDER BY 1", (v,))
        assert apres == contenus[(t, col, v)], f"{t} : contenu restauré différent"
    for f in cas.fichiers:
        assert os.path.exists(f), f"{f} non remis en place"
    assert compter("corbeille") == 0


def test_categorie_restauree_recupere_ses_depenses(connecte):
    cat = _id(connecte.post("/api/finance/categories", json={"nom": "Vélo"}))
    m1 = _id(connecte.post("/api/finance/mouvements", json={"type": "depense", "montant": 30, "categorie_id": cat}))
    m2 = _id(connecte.post("/api/finance/mouvements", json={"type": "depense", "montant": 45, "categorie_id": cat}))
    connecte.delete(f"/api/finance/categories/{cat}")
    assert executer("SELECT categorie_id FROM finance_mouvement ORDER BY id") == [(None,), (None,)]
    cid = executer("SELECT id FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert executer("SELECT id, categorie_id FROM finance_mouvement ORDER BY id") == [(m1, cat), (m2, cat)]


def test_recurrence_restauree_retrouve_ses_mouvements(connecte):
    """Lot 38 : les mouvements restent a la suppression, et sont relies de nouveau a la restauration."""
    rid = executer("INSERT INTO finance_recurrence (type, montant, libelle, jour_du_mois) "
                   "VALUES ('depense', 650, 'Loyer', 5) RETURNING id")[0][0]
    m = _id(connecte.post("/api/finance/mouvements", json={"type": "depense", "montant": 650}))
    executer("UPDATE finance_mouvement SET recurrence_id=%s WHERE id=%s", (rid, m), lire=False)
    assert connecte.delete(f"/api/finance/recurrences/{rid}").status_code == 200
    assert executer("SELECT id, recurrence_id FROM finance_mouvement") == [(m, None)]
    cid = executer("SELECT id FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert executer("SELECT id, recurrence_id FROM finance_mouvement") == [(m, rid)]


def test_lien_ics_jamais_montre_par_la_corbeille(connecte):
    """Le lien ICS est un secret : la liste de la corbeille ne le renvoie pas."""
    cas = cas_calendrier_ics(connecte)
    assert connecte.delete(cas.action[1]).status_code == 200
    assert "secret.ics" not in connecte.get("/api/corbeille").text


@pytest.mark.parametrize("chemin", ["/api/agenda/calendriers/99999", "/api/essentiels/99999",
                                    "/api/finance/recurrences/99999", "/api/documents/regles/99999"])
def test_supprimer_un_element_absent_ne_met_rien_a_la_corbeille(connecte, chemin):
    assert connecte.delete(chemin).status_code == 404
    assert compter("corbeille") == 0


def test_calendrier_avec_evenements_toujours_refuse(connecte):
    connecte.post("/api/agenda/calendriers", json={"nom": "Asso"})
    i = executer("SELECT id FROM calendrier WHERE nom='Asso'")[0][0]
    executer("INSERT INTO evenement (titre, jour, calendrier_id) VALUES ('AG', '2026-12-28', %s)", (i,), lire=False)
    assert connecte.delete(f"/api/agenda/calendriers/{i}").status_code == 409
    assert compter("corbeille") == 0 and compter("calendrier", "id=%s", (i,)) == 1


def test_restauration_qui_echoue_au_milieu_n_ecrit_rien(connecte):
    """Deuxieme ligne invalide : la premiere ne doit pas rester en base, les fichiers restent dans la corbeille."""
    lignes = [{"table": "objet", "lignes": [{"id": 900, "nom": "Valide", "quantite": 1, "utile": True,
                                             "created_at": "2026-11-01T10:00:00+00:00"}]},
              {"table": "objet", "lignes": [{"id": 901, "nom": None, "quantite": 1, "utile": True,
                                             "created_at": "2026-11-01T10:00:00+00:00"}]}]
    cid = executer("INSERT INTO corbeille (module, libelle, lignes, expire_le) VALUES ('objets', 'Test', %s::jsonb, "
                   "now() + interval '30 days') RETURNING id", (json.dumps(lignes),))[0][0]
    dans_corbeille = os.path.join(corbeille.CORBEILLE_DIR, str(cid), "0000_test.txt")
    origine = os.path.join(FICHIERS_DIR, "test.txt")
    _ecrire(dans_corbeille)
    executer("UPDATE corbeille SET fichiers=%s::jsonb WHERE id=%s",
             (json.dumps([{"origine": origine, "corbeille": dans_corbeille}]), cid), lire=False)
    r = connecte.post(f"/api/corbeille/{cid}/restaurer")
    assert r.status_code >= 400
    assert compter("objet") == 0
    assert compter("corbeille") == 1
    assert os.path.exists(dans_corbeille) and not os.path.exists(origine)


def test_restauration_refusee_si_un_fichier_a_ete_recree(connecte):
    cas = cas_fichier(connecte)
    connecte.delete(cas.action[1])
    _ecrire(cas.fichiers[0], b"nouveau fichier au meme endroit")
    cid = executer("SELECT id FROM corbeille")[0][0]
    r = connecte.post(f"/api/corbeille/{cid}/restaurer")
    assert r.status_code == 409
    assert "existe déjà" in r.json()["detail"]
    assert compter("fichier") == 0 and compter("corbeille") == 1


def test_restauration_refusee_si_le_parent_n_existe_plus(connecte):
    d = _id(connecte.post("/api/dossiers", json={"nom": "Factures"}))
    f, _ = _fichier_dans(connecte, d, "facture.pdf")
    connecte.delete(f"/api/fichiers/{f}")
    connecte.delete(f"/api/dossiers/{d}")
    cid_fichier = executer("SELECT min(id) FROM corbeille")[0][0]          # le fichier, supprime en premier
    r = connecte.post(f"/api/corbeille/{cid_fichier}/restaurer")
    assert r.status_code == 409
    assert "parent" in r.json()["detail"]
    assert compter("fichier") == 0 and compter("corbeille") == 2


def test_compteur_d_identifiants_jamais_sous_le_plus_grand(connecte):
    """Apres une restauration, une nouvelle ligne ne reprend pas un identifiant existant."""
    i = _id(connecte.post("/api/objets", json={"nom": "Ancien"}))
    connecte.delete(f"/api/objets/{i}")
    executer("ALTER SEQUENCE objet_id_seq RESTART WITH 1", lire=False)       # comme apres une restauration de base
    cid = executer("SELECT id FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    r = connecte.post("/api/objets", json={"nom": "Nouveau"})
    assert r.status_code == 200, r.text
    assert r.json()["id"] > i


def test_elements_de_plus_de_30_jours_purges():
    """P2 : base et fichiers."""
    cid = executer("INSERT INTO corbeille (module, libelle, lignes, expire_le) VALUES "
                   "('objets', 'Vieux', '[]'::jsonb, now() - interval '1 day') RETURNING id")[0][0]
    garde = executer("INSERT INTO corbeille (module, libelle, lignes, expire_le) VALUES "
                     "('objets', 'Récent', '[]'::jsonb, now() + interval '1 day') RETURNING id")[0][0]
    _ecrire(os.path.join(corbeille.CORBEILLE_DIR, str(cid), "0000_x"))
    corbeille.purger()
    assert [r[0] for r in executer("SELECT id FROM corbeille")] == [garde]
    assert not os.path.exists(os.path.join(corbeille.CORBEILLE_DIR, str(cid)))


def test_vider_la_corbeille_efface_les_fichiers(connecte):
    """P2."""
    cas = cas_fichier(connecte)
    connecte.delete(cas.action[1])
    cid = executer("SELECT id FROM corbeille")[0][0]
    assert os.path.isdir(os.path.join(corbeille.CORBEILLE_DIR, str(cid)))
    assert connecte.delete("/api/corbeille").status_code == 200
    assert compter("corbeille") == 0
    assert not os.path.exists(os.path.join(corbeille.CORBEILLE_DIR, str(cid)))
