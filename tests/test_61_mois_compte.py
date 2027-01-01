"""Lot 83 — salaire payé entre le 28 et le 4, loyer payé quand il arrive : l'opération garde sa date mais compte dans le bon mois."""
import datetime

import bilan
import finance_mois
import pytest
from conftest import compter, executer
from test_11_navi import executer_outil

API = "/api/finance/mois-regles"
SALAIRE, LOYER = "VIR SEPA EMPLOYEUR EXEMPLE", "PRLV SEPA AGENCE EXEMPLE"


def premier(n):
    """Le 1er du mois, n mois avant celui d'aujourd'hui."""
    return finance_mois.decaler(datetime.date.today(), -n)


def op(c, jour, montant, libelle, type_="depense", **plus):
    return c.post("/api/finance/mouvements", json=dict({"type": type_, "montant": montant, "libelle": libelle, "date_op": jour.isoformat()}, **plus)).json()["id"]


@pytest.fixture
def mois_double(connecte):
    """Il y a 3 mois : payé le 2 puis le 28. Le loyer suit, le lendemain. Deux salaires et deux loyers le même mois."""
    m, cat = premier(3), connecte.post("/api/finance/categories", json={"nom": "Logement test"}).json()["id"]
    connecte.put(f"/api/finance/budgets/{cat}", json={"montant": 600})
    ids = {}
    for nom, jour in (("a", premier(4).replace(day=3)), ("b", m.replace(day=2)), ("c", m.replace(day=28)), ("d", premier(1).replace(day=4))):
        ids["s" + nom] = op(connecte, jour, 1500, SALAIRE, "revenu")
        ids["l" + nom] = op(connecte, jour + datetime.timedelta(days=1 if jour.day < 28 else 0), 600, LOYER, categorie_id=cat)
    return {"cat": cat, "m": m, "suivant": premier(2), **ids}


def mois(c, d):
    r = c.get("/api/finance/mois", params={"annee": d.year, "mois": d.month}).json()
    return r["revenus_total"], r["depenses_total"]


def test_propose_puis_un_salaire_et_un_loyer_par_mois(connecte, mois_double):
    m, suivant = mois_double["m"], mois_double["suivant"]
    assert mois(connecte, m) == (3000, 1200) and mois(connecte, suivant) == (0, 0)
    p = connecte.get(API).json()["propositions"]
    assert [(x["type"], x["motif"]) for x in p] == [("revenu", "employeur exemple"), ("depense", "agence exemple")]
    soldes = connecte.get("/api/finance/comptes").json()[0]["solde"]
    for x in p:
        d = connecte.post(API, json={"mouvement_id": x["mouvement_id"]}).json()
        assert d["changees"] == 1
    assert d["propositions"] == [] and len(d["regles"]) == 2
    assert mois(connecte, m) == (1500, 600) and mois(connecte, suivant) == (1500, 600)
    assert connecte.get("/api/finance/comptes").json()[0]["solde"] == soldes     # l'argent et la date n'ont pas bougé
    assert executer("SELECT date_op FROM finance_mouvement WHERE id=%s", (mois_double["sc"],)) == [(m.replace(day=28),)]


def test_tout_ce_qui_raisonne_par_mois_suit(connecte, mois_double):
    for i in ("sc", "lc"):
        connecte.post(API, json={"mouvement_id": mois_double[i]})
    for d in (mois_double["m"], mois_double["suivant"]):
        cle = d.strftime("%Y-%m")
        b = connecte.get("/api/finance/budgets", params={"annee": d.year, "mois": d.month}).json()["budgets"]
        detail = connecte.get("/api/finance/mouvements", params={"mois": cle, "type": "depense", "categorie_id": mois_double["cat"]}).json()
        assert [x["depense"] for x in b if x["budget"]] == [600] == [detail["somme_depenses"]]
        assert executer_outil("finance", {"mois": cle})["totaux"] == {"revenus": 1500, "depenses": 600, "solde": 900}
        from db import connexion
        with connexion() as conn, conn.cursor() as cur:
            assert bilan._mouvements(cur, d, bilan._fin_de_mois(d))[0] == {"depense": 600, "revenu": 1500}
    assert detail["mouvements"][0]["date_op"] == mois_double["m"].replace(day=28).isoformat()      # la vraie date
    assert detail["mouvements"][0]["mois_compte"] == cle
    par = {}
    for a in {mois_double["m"].year, mois_double["suivant"].year}:
        par.update({(a, x["mois"]): x["revenus"] for x in connecte.get("/api/finance/annee", params={"annee": a}).json()["par_mois"]})
    assert all(par[(d.year, d.month)] == 1500 for d in (mois_double["m"], mois_double["suivant"]))


def test_les_suivants_suivent_et_la_regle_se_retire(connecte, mois_double):
    d = connecte.post(API, json={"mouvement_id": mois_double["sa"]}).json()
    neuf = op(connecte, premier(7).replace(day=26), 1500, SALAIRE, "revenu")
    autre = op(connecte, premier(7).replace(day=26), 20, "CB RESTAURANT")
    lu = lambda i: executer("SELECT mois_compte FROM finance_mouvement WHERE id=%s", (i,))[0][0]
    assert lu(neuf) == premier(6) and lu(autre) is None
    assert connecte.delete(f"{API}/{d['regles'][0]['id']}").json()["regles"] == []
    assert compter("finance_mouvement", "mois_compte IS NOT NULL") == 0 and compter("corbeille", "libelle LIKE 'Compté%%'") == 1


def test_choix_a_la_main_jamais_ecrase(connecte, mois_double):
    i = mois_double["sc"]
    url = f"/api/finance/mouvements/{i}"
    connecte.patch(url, json={"decalage": 0})
    connecte.post(API, json={"mouvement_id": mois_double["sa"]})
    assert mois(connecte, mois_double["m"])[0] == 3000                           # il a dit : celui-ci reste dans son mois
    connecte.patch(url, json={"decalage": -1})
    assert mois(connecte, premier(4))[0] == 3000
    connecte.patch(url, json={"date_op": mois_double["suivant"].replace(day=1).isoformat()})      # date corrigée : toujours le mois d'avant
    assert mois(connecte, mois_double["m"])[0] == 3000
    assert connecte.patch(url, json={"decalage": 5}).status_code == 400


def test_toujours_depuis_une_operation(connecte, mois_double):
    connecte.patch(f"/api/finance/mouvements/{mois_double['lc']}", json={"mois_toujours": True})
    assert mois(connecte, mois_double["m"])[1] == 600 and mois(connecte, mois_double["m"])[0] == 3000


def test_pas_de_proposition_pour_un_abonnement_ou_des_achats(connecte):
    for n in (1, 2, 3, 4):
        op(connecte, premier(n).replace(day=28), 15, "PRLV MUSIQUE EXEMPLE")     # toujours en fin de mois : rien à décaler
        for j in (2, 3, 26, 27):
            op(connecte, premier(n).replace(day=j), 30, "CB SUPERMARCHE EXEMPLE")
    assert connecte.get(API).json()["propositions"] == []


def test_le_nom_du_mois_dans_le_libelle_ne_gene_pas(connecte):
    assert finance_mois.nom_de("VIR SALAIRE DÉCEMBRE ACME") == finance_mois.nom_de("VIR SALAIRE JANVIER ACME") == "salaire acme"
