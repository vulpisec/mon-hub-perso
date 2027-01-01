"""Lot 80 — « Ranger maintenant » ne rangeait plus rien : une dépense non reconnue une fois était laissée pour toujours,
comme une dépense annulée par l'utilisateur, et la page ne le disait pas."""
import json

import pytest

import migrations
import navi_argent
import navi_tout
from db import connexion
from conftest import executer
from test_49_navi_argent import cat, cat_de, derniere_action, modele, op      # noqa: F401 (modele : fixture)


def raisons(c):
    return {r["nom"]: r["raison"] for r in c.get("/api/navi/argent").json()["restes"]}


def test_non_reconnue_redemandee_par_le_bouton(connecte, modele):
    loisirs = cat("Loisirs test")
    m = op("CB ZORGLUB", 12)
    assert navi_argent.passer()["sans_reponse"] == 1 and raisons(connecte) == {"zorglub": "inconnu"}
    modele["reponses"] = {"zorglub": "Loisirs test"}
    navi_argent.passer()                                              # seule : pas la même question toutes les heures
    assert cat_de(m) is None and len(modele["corps"]) == 1
    b = connecte.post("/api/navi/argent/ranger").json()
    assert b["bilan"]["rangees"] == 1 and cat_de(m) == loisirs and b["restes"] == []


def test_non_reconnue_redemandee_seule_si_categorie_ou_modele_change(modele, monkeypatch):
    cat("Loisirs test")
    op("CB ZORGLUB", 12)
    navi_argent.passer(), navi_argent.passer()
    assert len(modele["corps"]) == 1
    cat("Restaurants test")
    navi_argent.passer(), navi_argent.passer()
    assert len(modele["corps"]) == 2
    monkeypatch.setattr(navi_tout, "lire", lambda: {"actif": True, "modele": "claude-haiku-5-5", "depuis": None})
    monkeypatch.setattr(navi_tout, "pret", lambda: {"api": True, "modele": "x"})
    vues = []
    monkeypatch.setattr(navi_tout, "demander", lambda reg, corps, delai: vues.append(1) or '{"reponses": [{"n": 1, "categorie": "?"}]}')
    navi_argent.passer(), navi_argent.passer()
    assert len(vues) == 1


def test_annulee_jamais_redemandee_meme_par_le_bouton(connecte, modele):
    cat("Loisirs test")
    m = op("CB ZORGLUB", 12)
    modele["reponses"] = {"zorglub": "Loisirs test"}
    navi_argent.passer()
    connecte.post(f"/api/navi/faits/{derniere_action()[0]}/annuler")
    connecte.post("/api/navi/argent/ranger")
    assert cat_de(m) is None and len(modele["corps"]) == 1 and raisons(connecte) == {"zorglub": "annule"}


def test_bouton_traite_plus_d_un_lot(connecte, modele, monkeypatch):
    monkeypatch.setattr(navi_argent, "MARCHANDS_PAR_PASSAGE", 2)
    loisirs = cat("Loisirs test")
    noms = ["alpha", "bravo", "charlie", "delta", "echo"]
    ids = [op(f"CB {n}", 10) for n in noms]
    modele["reponses"] = {n: "Loisirs test" for n in noms}
    b = navi_argent.passer()
    assert (b["rangees"], b["attente"]) == (2, 3)                     # seule : un lot par heure
    b = connecte.post("/api/navi/argent/ranger").json()["bilan"]
    assert (b["rangees"], b["attente"]) == (3, 0) and {cat_de(i) for i in ids} == {loisirs}


def test_bouton_s_arrete_apres_le_temps_prevu(modele, monkeypatch):
    monkeypatch.setattr(navi_argent, "MARCHANDS_PAR_PASSAGE", 1)
    monkeypatch.setattr(navi_argent, "TEMPS_MAX_S", -1)
    cat("Loisirs test")
    op("CB alpha"), op("CB bravo"), op("CB charlie")
    b = navi_argent.passer(tout=True)
    assert (b["sans_reponse"], b["attente"], len(modele["corps"])) == (1, 2, 1)


@pytest.mark.parametrize("reponse,modele_ok,cause", [
    ('{"reponses": []}', False, "réponse vide"), ("", False, "réponse illisible"), ("[]", False, "réponse illisible"),
    ('{"reponses": [{"n": 1, "categorie": "Loisirs test"}]}', True, "")])
def test_reponse_vide_ou_partielle_jamais_prise_pour_un_non(modele, monkeypatch, reponse, modele_ok, cause):
    cat("Loisirs test")
    op("CB alpha", jours=1), op("CB bravo", jours=2)
    monkeypatch.setattr(navi_tout, "demander", lambda *a: reponse)
    b = navi_argent.passer()
    assert (b["modele"], b["cause"]) == (modele_ok, cause) and b["attente"] == (1 if modele_ok else 2)
    assert executer("SELECT count(*) FROM navi_depense_vue WHERE raison='inconnu'") == [(0,)]


def test_panne_de_l_api_expliquee(connecte, modele, monkeypatch):
    cat("Loisirs test")
    op("CB ZORGLUB")

    def panne():
        raise navi_tout.PasDApi("Plafond du mois atteint.")
    monkeypatch.setattr(navi_tout, "pret", panne)
    b = connecte.post("/api/navi/argent/ranger").json()["bilan"]
    assert b["modele"] is False and b["cause"] == "Plafond du mois atteint." and b["attente"] == 1
    assert raisons(connecte) == {"zorglub": "attente"}


def test_la_carte_dit_pourquoi_chaque_depense_reste(connecte, modele):
    cat("Loisirs test")
    op("VIR INST DUPONT", 50), op("PAYPAL", 12), op("PAYPAL", 8), op(None, 5), op("CB ZORGLUB", 3)
    navi_argent.passer()
    d = connecte.get("/api/navi/argent").json()
    par = {r["raison"]: r for r in d["restes"]}
    assert set(par) == {"virement", "intermediaire", "sans_libelle", "inconnu"}
    assert d["sans_categorie"] == 5 == sum(r["nombre"] for r in d["restes"]) and par["intermediaire"]["total"] == 20
    assert d["choix"] is True and "Loisirs test" in [c["nom"] for c in d["categories"]]


def test_choisir_dans_la_carte_range_aussi_les_suivantes(connecte, modele):
    maison = cat("Maison test")
    op("VIR INST DUPONT", 50)
    r, = connecte.get("/api/navi/argent").json()["restes"]
    assert connecte.post("/api/finance/mouvements/ranger", json={"mouvements": r["mouvements"], "categorie_id": maison}).json() == {"rangees": 1}
    suivant = op("VIR INST DUPONT", 60, 0)
    navi_argent.passer()
    assert cat_de(suivant) == maison and connecte.get("/api/navi/argent").json()["sans_categorie"] == 0


def test_etape_43_separe_les_annulees_des_non_reconnues():
    etape = next(f for n, _, f in migrations.ETAPES if n == 43)
    annulee, inconnue = op("CB ANNULEE"), op("CB INCONNUE")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO navi_depense_vue (mouvement_id) VALUES (%s), (%s)", (annulee, inconnue))
        cur.execute("INSERT INTO navi_ecriture (domaine, texte, lignes, etat) VALUES ('finance', 'x', %s, 'annulee')",
                    (json.dumps([{"table": "finance_mouvement", "id": annulee, "avant": {}, "apres": {}}]),))
        etape(cur)
        cur.execute("SELECT mouvement_id, raison FROM navi_depense_vue ORDER BY 1")
        assert cur.fetchall() == [(annulee, "rangee"), (inconnue, "inconnu")]
        conn.commit()
