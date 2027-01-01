"""Lot 32 — revue d'usage (migration 21).

Sport (FC de repos mesuree la nuit, pieces et entretiens du materiel), cuisine (manger depuis le
stock), agenda (silence des rappels), maison (garantie et facture des objets), notes (notes rapides
copiees dans le coffre, proposition de note de Navi), Navi (date de mise a jour d'une conversation).
"""
import datetime
import json
import os

import pytest

from conftest import compter, executer

import alertes
import navi
import obsidian
import rappels
import sport_fit


def _seance(materiel_id, km, jours_avant=0, sport="velo", sha=None):
    """Seance .fit minimale (pas de fichier : le detail n'est pas ouvert)."""
    debut = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=jours_avant)
    return executer("INSERT INTO fit_seance (sha256, nom_fichier, sport, debut, resume, version_calcul, materiel_id) "
                    "VALUES (%s, 't.fit', %s, %s, %s::jsonb, %s, %s) RETURNING id",
                    (sha or os.urandom(16).hex(), sport, debut, json.dumps({"distance_m": km * 1000}),
                     sport_fit.VERSION_CALCUL, materiel_id))[0][0]


def _materiels(connecte):
    r = connecte.get("/api/sport/materiel")
    assert r.status_code == 200, r.text
    return {m["nom"]: m for m in r.json()}


# ---------------------------------------------------------------------------
# Sport : FC de repos mesuree pendant les nuits
# ---------------------------------------------------------------------------
def _nuit(jour, minimum):
    ech = [["23:00", minimum + 12], ["02:00", minimum], ["05:00", minimum + 4]]
    executer("INSERT INTO montre_sommeil (date, duree_s, fc_samples) VALUES (%s, 28000, %s::jsonb)",
             (jour, json.dumps(ech)), lire=False)


def test_fc_repos_mediane_des_nuits(connecte):
    auj = datetime.date.today()
    for i, m in enumerate([48, 50, 47, 70, 49]):          # une nuit agitee (70) ne fausse pas la mediane
        _nuit(auj - datetime.timedelta(days=i), m)
    d = connecte.get("/api/sport/records").json()
    assert d["fc_repos_nuits"]["bpm"] == 49 and d["fc_repos_nuits"]["nuits"] == 5


def test_fc_repos_pas_assez_de_nuits(connecte):
    _nuit(datetime.date.today(), 50)
    _nuit(datetime.date.today() - datetime.timedelta(days=1), 52)
    assert connecte.get("/api/sport/records").json()["fc_repos_nuits"] is None


def test_fc_repos_automatique(connecte):
    auj = datetime.date.today()
    for i, m in enumerate([50, 51, 52]):
        _nuit(auj - datetime.timedelta(days=i), m)
    p = connecte.put("/api/sport/parametres", json={"fc_max": 190, "fc_repos": 60}).json()
    assert p["fc_repos"] == 60 and p["fc_repos_auto"] is False
    assert sport_fit.maj_fc_repos_auto() is None                 # mode manuel : rien ne change
    p = connecte.put("/api/sport/parametres", json={"fc_repos_auto": True}).json()
    assert p["fc_repos_auto"] is True and p["fc_repos"] == 51     # valeur des nuits reprise tout de suite
    _nuit(auj - datetime.timedelta(days=3), 45)
    _nuit(auj - datetime.timedelta(days=4), 45)
    assert sport_fit.maj_fc_repos_auto() == 50                    # apres une synchro de la montre
    assert connecte.get("/api/sport/parametres").json()["fc_repos"] == 50


# ---------------------------------------------------------------------------
# Sport : pieces et entretiens
# ---------------------------------------------------------------------------
def test_piece_compte_les_km_du_parent_depuis_son_montage(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "Vélo route", "sport": "velo", "type": "velo"}).json()["id"]
    _seance(vid, 40, jours_avant=10)
    monte = (datetime.date.today() - datetime.timedelta(days=5)).isoformat()
    r = connecte.post("/api/sport/materiel", json={"parent_id": vid, "nom": "Pneu arrière", "alerte_km": 50, "monte_le": monte})
    assert r.status_code == 200, r.text
    _seance(vid, 30, jours_avant=2)
    _seance(vid, 25, jours_avant=1)
    m = _materiels(connecte)
    assert m["Vélo route"]["km_total"] == 95
    pneu = m["Pneu arrière"]
    assert pneu["piece"] and pneu["parent_id"] == vid and pneu["km_total"] == 55 and pneu["etat"] == "a_changer"
    assert pneu["sport"] == "velo" and not pneu["par_defaut"]
    # Usure de la piece : alerte « attention » (avant le lot 32, une piece serait restee a 0 km).
    assert any(a["cle"] == f"sport:materiel:{pneu['id']}:a_changer" for a in alertes._conditions())


def test_remplacer_une_piece(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "VTT", "sport": "velo", "type": "velo"}).json()["id"]
    pid = connecte.post("/api/sport/materiel", json={"parent_id": vid, "nom": "Chaîne", "alerte_km": 3000,
                                                     "monte_le": (datetime.date.today() - datetime.timedelta(days=30)).isoformat()}).json()["id"]
    _seance(vid, 80, jours_avant=3)
    nid = connecte.post(f"/api/sport/materiel/{pid}/remplacer").json()["id"]
    _seance(vid, 20, jours_avant=0)
    m = {x["id"]: x for x in connecte.get("/api/sport/materiel").json()}
    assert m[pid]["actif"] is False and m[pid]["retire_le"] == datetime.date.today().isoformat()
    assert m[pid]["km_total"] == 80                       # l'ancienne garde ses km
    assert m[nid]["actif"] and m[nid]["km_total"] == 20 and m[nid]["alerte_km"] == 3000
    # Un materiel principal ne se « remplace » pas.
    assert connecte.post(f"/api/sport/materiel/{vid}/remplacer").status_code == 400


def test_une_piece_n_est_jamais_attribuee_a_une_seance(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "Vélo", "sport": "velo", "type": "velo"}).json()["id"]
    pid = connecte.post("/api/sport/materiel", json={"parent_id": vid, "nom": "Pneu"}).json()["id"]
    sid = _seance(vid, 10)
    r = connecte.patch(f"/api/sport/seances/{sid}", json={"materiel_id": pid})
    assert r.status_code in (400, 404)
    assert executer("SELECT materiel_id FROM fit_seance WHERE id=%s", (sid,))[0][0] == vid
    # Une piece n'a pas de pieces.
    assert connecte.post("/api/sport/materiel", json={"parent_id": pid, "nom": "x"}).status_code == 400


def test_entretien_du_puis_fait(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "Vélo", "sport": "velo", "type": "velo"}).json()["id"]
    fait = (datetime.date.today() - datetime.timedelta(days=20)).isoformat()
    r = connecte.post(f"/api/sport/materiel/{vid}/entretiens", json={"nom": "Nettoyer la chaîne", "tous_km": 300, "fait_le": fait})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    _seance(vid, 200, jours_avant=10)
    _seance(vid, 150, jours_avant=5)
    e = _materiels(connecte)["Vélo"]["entretiens"][0]
    assert e["km_depuis"] == 350 and e["etat"] == "du"
    assert any(a["cle"] == f"sport:entretien:{eid}:{fait}" for a in alertes._conditions())
    d = connecte.post(f"/api/sport/entretiens/{eid}/fait").json()
    assert d["km"] == 350
    e = _materiels(connecte)["Vélo"]["entretiens"][0]
    assert e["etat"] == "ok" and e["km_depuis"] == 0 and e["fait_le"] == datetime.date.today().isoformat()
    assert e["historique"][0]["km"] == 350
    assert not any(a["cle"].startswith(f"sport:entretien:{eid}:") for a in alertes._conditions())


def test_entretien_en_jours_et_frequence_obligatoire(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "Vélo", "sport": "velo", "type": "velo"}).json()["id"]
    assert connecte.post(f"/api/sport/materiel/{vid}/entretiens", json={"nom": "Révision"}).status_code == 400
    fait = (datetime.date.today() - datetime.timedelta(days=330)).isoformat()
    connecte.post(f"/api/sport/materiel/{vid}/entretiens", json={"nom": "Révision", "tous_jours": 365, "fait_le": fait})
    e = _materiels(connecte)["Vélo"]["entretiens"][0]
    assert e["etat"] == "bientot" and e["jours_depuis"] == 330


def test_supprimer_un_velo_emporte_pieces_et_entretiens_puis_restaure(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "Vélo", "sport": "velo", "type": "velo"}).json()["id"]
    pid = connecte.post("/api/sport/materiel", json={"parent_id": vid, "nom": "Pneu"}).json()["id"]
    eid = connecte.post(f"/api/sport/materiel/{vid}/entretiens", json={"nom": "Chaîne", "tous_km": 300}).json()["id"]
    connecte.post(f"/api/sport/entretiens/{eid}/fait")
    sid = _seance(vid, 10)
    assert connecte.delete(f"/api/sport/materiel/{vid}").status_code == 200
    assert compter("sport_materiel") == 0 and compter("sport_entretien") == 0 and compter("sport_entretien_fait") == 0
    cid = executer("SELECT id FROM corbeille ORDER BY id DESC LIMIT 1")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert compter("sport_materiel") == 2 and compter("sport_entretien") == 1 and compter("sport_entretien_fait") == 1
    assert executer("SELECT parent_id FROM sport_materiel WHERE id=%s", (pid,))[0][0] == vid
    assert executer("SELECT materiel_id FROM fit_seance WHERE id=%s", (sid,))[0][0] == vid


def test_supprimer_un_entretien_passe_par_la_corbeille(connecte):
    vid = connecte.post("/api/sport/materiel", json={"nom": "Vélo", "sport": "velo", "type": "velo"}).json()["id"]
    eid = connecte.post(f"/api/sport/materiel/{vid}/entretiens", json={"nom": "Chaîne", "tous_km": 300}).json()["id"]
    assert connecte.delete(f"/api/sport/entretiens/{eid}").status_code == 200
    assert compter("sport_entretien") == 0 and compter("corbeille", "module='sport'") == 1


# ---------------------------------------------------------------------------
# Cuisine : manger depuis le stock
# ---------------------------------------------------------------------------
def _stock(connecte, **champs):
    corps = {"nom": "Skyr", "quantite": 500, "unite": "g", "kcal": 60, "proteines": 10, "glucides": 4, "lipides": 0.2}
    corps.update(champs)
    return connecte.post("/api/stock", json=corps).json()["id"]


def test_manger_en_grammes(connecte):
    sid = _stock(connecte)
    d = connecte.post(f"/api/stock/{sid}/manger", json={"grammes": 150}).json()
    assert d["reste"] == 350 and d["kcal"] == 90
    j = connecte.get("/api/journal").json()
    assert j["totaux"]["kcal"] == 90 and j["totaux"]["proteines"] == 15
    assert "150 g" in j["entrees"][0]["detail"]


def test_manger_tout_envoie_le_produit_a_la_corbeille(connecte):
    sid = _stock(connecte, quantite=0.2, unite="kg")
    d = connecte.post(f"/api/stock/{sid}/manger", json={"grammes": 200}).json()
    assert d["reste"] == 0
    assert compter("stock") == 0 and compter("corbeille", "module='frigo'") == 1
    assert connecte.get("/api/journal").json()["totaux"]["kcal"] == 120


def test_manger_en_unites_demande_le_poids_une_fois(connecte):
    sid = _stock(connecte, nom="Yaourt", quantite=4, unite="unité")
    r = connecte.post(f"/api/stock/{sid}/manger", json={"quantite": 1})
    assert r.status_code == 400 and "Poids" in r.json()["detail"]
    assert compter("journal_alim") == 0 and executer("SELECT quantite FROM stock")[0][0] == 4
    d = connecte.post(f"/api/stock/{sid}/manger", json={"quantite": 1, "poids_unite_g": 125}).json()
    assert d["grammes"] == 125 and d["reste"] == 3
    d = connecte.post(f"/api/stock/{sid}/manger", json={"quantite": 2}).json()       # poids retenu
    assert d["grammes"] == 250 and d["reste"] == 1
    assert connecte.get("/api/stock").json()[0]["poids_unite_g"] == 125


def test_manger_en_grammes_un_produit_en_unites_sans_poids(connecte):
    """Journal rempli, stock inchange (on ne devine pas combien d'unites cela represente)."""
    sid = _stock(connecte, nom="Pain", quantite=1, unite="unité", kcal=250)
    d = connecte.post(f"/api/stock/{sid}/manger", json={"grammes": 80}).json()
    assert d["stock_inchange"] and d["kcal"] == 200
    assert executer("SELECT quantite FROM stock")[0][0] == 1


def test_manger_refuse_sans_quantite(connecte):
    sid = _stock(connecte)
    assert connecte.post(f"/api/stock/{sid}/manger", json={}).status_code == 400
    assert connecte.post("/api/stock/999999/manger", json={"grammes": 10}).status_code == 404


# ---------------------------------------------------------------------------
# Agenda : silence des rappels
# ---------------------------------------------------------------------------
def _calendrier(nom="Travail"):
    return executer("SELECT id FROM calendrier WHERE nom=%s", (nom,))[0][0]


def _rappels_agenda(maintenant):
    executer("INSERT INTO reglage (cle, valeur) VALUES ('rappels', %s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
             (json.dumps({"agenda_actif": True, "eau_actif": False, "coucher_actif": False}),), lire=False)
    import db
    with db.connexion() as conn, conn.cursor() as cur:
        prevus, _ = rappels.rappels_du_jour(cur, maintenant)
    return [p for p in prevus if p["type"] == "agenda"]


def test_jours_sans_rappels(connecte):
    cal = _calendrier()
    auj = datetime.date.today()
    executer("INSERT INTO evenement (titre, jour, heure, calendrier_id) VALUES ('Réunion', %s, '23:50', %s)", (auj, cal), lire=False)
    maintenant = datetime.datetime.combine(auj, datetime.time(8, 0))
    assert not _rappels_agenda(maintenant)[0].get("saute")
    autres = [j for j in range(1, 8) if j != auj.isoweekday()]
    r = connecte.patch(f"/api/agenda/silences/calendriers/{cal}", json={"rappels_jours": autres})
    assert r.status_code == 200, r.text
    p = _rappels_agenda(maintenant)[0]
    assert p["saute"] and "pas de rappels le" in p["silence"]
    # Le rappel coupe reste affiche dans le hub (etat « coupé »), il ne part pas.
    assert any(x["etat"].startswith("coupé") for x in connecte.get("/api/rappels").json()["aujourd_hui"])


def test_periode_de_silence_pour_tous_les_calendriers(connecte):
    auj = datetime.date.today()
    executer("INSERT INTO evenement (titre, jour, heure, calendrier_id) VALUES ('Dentiste', %s, '23:50', %s)",
             (auj, _calendrier("Perso")), lire=False)
    r = connecte.post("/api/agenda/silences/periodes", json={"debut": auj.isoformat(), "fin": (auj + datetime.timedelta(days=3)).isoformat(),
                                                             "motif": "Congés"})
    assert r.status_code == 200, r.text
    p = _rappels_agenda(datetime.datetime.combine(auj, datetime.time(8, 0)))[0]
    assert p["saute"] and "Congés" in p["silence"]
    pid = r.json()["id"]
    assert connecte.delete(f"/api/agenda/silences/periodes/{pid}").status_code == 200
    assert compter("calendrier_silence") == 0 and compter("corbeille", "module='agenda'") == 1
    assert not _rappels_agenda(datetime.datetime.combine(auj, datetime.time(8, 0)))[0].get("saute")


def test_silence_pendant_les_conges_du_calendrier(connecte):
    cal = _calendrier()
    auj = datetime.date.today()
    executer("INSERT INTO evenement (titre, jour, heure, calendrier_id) VALUES ('Point équipe', %s, '23:50', %s)", (auj, cal), lire=False)
    executer("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour, jour_fin) VALUES (%s, 'c1', 'CONGÉS', %s, %s)",
             (cal, auj - datetime.timedelta(days=1), auj + datetime.timedelta(days=5)), lire=False)
    maintenant = datetime.datetime.combine(auj, datetime.time(8, 0))
    assert not _rappels_agenda(maintenant)[0].get("saute")          # option pas cochee
    connecte.patch(f"/api/agenda/silences/calendriers/{cal}", json={"rappels_conges": True})
    p = _rappels_agenda(maintenant)[0]
    assert p["saute"] and "congés" in p["silence"]
    # Les conges d'un autre calendrier ne coupent pas celui-ci.
    executer("DELETE FROM evenement_externe", lire=False)
    executer("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour) VALUES (%s, 'c2', 'Vacances', %s)",
             (_calendrier("Perso"), auj), lire=False)
    assert not _rappels_agenda(maintenant)[0].get("saute")


def test_silences_valeurs_refusees(connecte):
    cal = _calendrier()
    assert connecte.patch(f"/api/agenda/silences/calendriers/{cal}", json={"rappels_jours": [0, 8]}).status_code == 400
    assert connecte.post("/api/agenda/silences/periodes", json={"debut": "2026-12-20", "fin": "2026-12-10"}).status_code == 400
    assert connecte.get("/api/agenda/silences").json()["calendriers"][0]["rappels_jours"] == [1, 2, 3, 4, 5, 6, 7]


# ---------------------------------------------------------------------------
# Maison : garantie et facture
# ---------------------------------------------------------------------------
def test_garantie_preremplie_et_fin_calculee(connecte):
    oid = connecte.post("/api/objets", json={"nom": "Lave-linge", "prix": 499, "date_achat": "2025-01-31"}).json()["id"]
    o = connecte.get("/api/objets").json()[0]
    assert o["garantie_mois"] == 24 and o["garantie_fin"] == "2027-01-31"
    connecte.patch(f"/api/objets/{oid}", json={"garantie_mois": 13, "magasin": "Darty", "numero_serie": "SN1"})
    o = connecte.get("/api/objets").json()[0]
    assert o["garantie_fin"] == "2026-02-28" and o["garantie_etat"] == "expiree" and o["magasin"] == "Darty"
    assert connecte.patch(f"/api/objets/{oid}", json={"date_achat": "2999-01-01"}).status_code == 400


def test_alerte_fin_de_garantie(connecte):
    achat = datetime.date.today().replace(day=1) - datetime.timedelta(days=700)
    connecte.post("/api/objets", json={"nom": "Montre", "date_achat": achat.isoformat()})
    fin = connecte.get("/api/objets").json()[0]["garantie_fin"]
    attendu = 0 <= (datetime.date.fromisoformat(fin) - datetime.date.today()).days <= 30
    assert any(a["cle"].startswith("objets:garantie:") for a in alertes._conditions()) == attendu


def test_facture_rangee_dans_le_coffre_et_liee(connecte):
    oid = connecte.post("/api/objets", json={"nom": "Vélo/route", "date_achat": "2024-06-15"}).json()["id"]
    r = connecte.post(f"/api/objets/{oid}/facture", files={"file": ("ticket.pdf", b"%PDF-1.4 test", "application/pdf")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dossier"] == "Factures/2024" and d["objet"]["facture"]["nom"] == "Vélo-route - facture.pdf"
    fid = d["facture"]["id"]
    assert executer("SELECT d.nom FROM fichier f JOIN dossier d ON d.id=f.dossier_id WHERE f.id=%s", (fid,))[0][0] == "2024"
    assert connecte.get(f"/api/fichiers/{fid}/download").content == b"%PDF-1.4 test"
    assert connecte.post(f"/api/objets/{oid}/facture/detacher").status_code == 200
    assert connecte.get("/api/objets").json()[0]["facture"] is None
    assert compter("fichier") == 1                                  # le fichier reste dans le coffre
    assert connecte.post(f"/api/objets/{oid}/facture", files={"file": ("vide.pdf", b"", "application/pdf")}).status_code == 400
    assert compter("fichier") == 1


# ---------------------------------------------------------------------------
# Notes : notes rapides copiees dans le coffre, note proposee par Navi
# ---------------------------------------------------------------------------
def test_notes_rapides_copiees_une_seule_fois(connecte):
    connecte.post("/api/notes", json={"titre": "Idée vélo", "contenu": "changer la cassette", "etiquettes": ["velo"]})
    connecte.post("/api/notes", json={"titre": "", "contenu": ""})
    assert obsidian.copier_notes_rapides() == 1
    with open(os.path.join(obsidian.COFFRE, "Notes rapides", "Idée vélo.md"), encoding="utf-8") as f:
        texte = f.read()
    assert texte.startswith("---\ntags:\n  - velo\n---\n") and "changer la cassette" in texte
    assert compter("note") == 2                                      # rien n'est efface de la base
    assert obsidian.copier_notes_rapides() is None                   # deja fait


def test_note_proposee_par_navi_va_dans_le_coffre(connecte):
    r = json.loads(navi._executer("proposer_note_rapide", {"titre": "Idée", "contenu": "texte", "etiquettes": ["perso"]},
                                  navi._contexte_ecriture()))
    assert r["resultat"].startswith("proposé")
    pid, chemin = executer("SELECT id, chemin FROM proposition")[0]
    assert chemin == "/api/obsidian/note"
    assert connecte.post(f"/api/propositions/{pid}/accepter").json()["statut"] == "acceptee"
    with open(os.path.join(obsidian.COFFRE, "Notes rapides", "Idée.md"), encoding="utf-8") as f:
        texte = f.read()
    assert "  - perso\n" in texte and "  - navi\n" in texte and texte.endswith("texte")
    assert compter("note") == 0


def test_recherche_globale_sans_notes_rapides(connecte):
    connecte.post("/api/notes", json={"titre": "Zorglub", "contenu": "x"})
    r = connecte.get("/api/recherche", params={"q": "Zorglub"}).json()
    types = {x["type"] for g in r["groupes"] for x in g["resultats"]}
    assert "note" not in types


# ---------------------------------------------------------------------------
# Navi : la conversation donne sa date de mise a jour (suivi PC / telephone)
# ---------------------------------------------------------------------------
def test_conversation_donne_sa_date_de_mise_a_jour(connecte):
    cid = executer("INSERT INTO navi_conversation (titre) VALUES ('Test') RETURNING id")[0][0]
    c = connecte.get(f"/api/navi/conversations/{cid}").json()
    liste = connecte.get("/api/navi/conversations").json()
    assert c["maj_le"] and c["maj_le"] == liste[0]["maj_le"]


def test_tuile_du_bandeau_ne_cache_pas_la_carte_visee():
    """Bug (lot 36) : un clic sur une tuile du bandeau ouvrait le secteur mais la carte visee
    restait invisible. Le repere (.hub-repere) remplacait l'animation d'apparition de .reveal (opacite 0
    au depart) : il doit rendre la carte visible lui-meme."""
    import os
    import re
    from conftest import APP_DIR
    with open(os.path.join(APP_DIR, "static", "css", "hub.css"), encoding="utf-8") as f:
        css = f.read()
    regle = re.search(r"\.hub-repere\{([^}]*)\}", css)
    assert regle and "opacity:1" in regle.group(1).replace(" ", "")
    assert css.index(".hub-repere{") > css.index(".reveal{")     # meme poids : la derniere regle gagne


def test_empreinte_des_anciennes_photos(monkeypatch):
    """Lot 58 : ce calcul vivait avec l'import par Syncthing, retiré ; les doublons restent repérés sans lui."""
    import hashlib
    import os
    import photos
    os.makedirs(photos.PHOTOS_DIR, exist_ok=True)
    with open(os.path.join(photos.PHOTOS_DIR, "a.jpg"), "wb") as f:
        f.write(b"abc")
    for fichier in ("a.jpg", "perdue.jpg"):
        executer("INSERT INTO photo (fichier) VALUES (%s)", (fichier,), lire=False)
    assert photos.empreintes_manquantes() == 2
    assert dict(executer("SELECT fichier, sha256 FROM photo")) == {
        "a.jpg": hashlib.sha256(b"abc").hexdigest(), "perdue.jpg": "absent"}
    assert photos.empreintes_manquantes() == 0
