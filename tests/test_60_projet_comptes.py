"""Lot 83 — un projet d'épargne suit plusieurs comptes : il vaut la somme de leurs soldes (demande de l'utilisateur)."""
import finance
from conftest import executer
from test_11_navi import executer_outil

API = "/api/finance/projets"


def compte(c, nom, solde, le=None):
    return c.post("/api/finance/comptes", json={"nom": nom, "solde": solde, "solde_le": le}).json()["id"]


def projet(c, comptes, **plus):
    return c.post(API, json=dict({"nom": "Voyage", "budget": 1000, "comptes": comptes}, **plus)).json()["id"]


def lu(c):
    return c.get(API).json()[0]


def test_somme_de_plusieurs_comptes(connecte):
    a, b = compte(connecte, "Livret A", 300), compte(connecte, "Livret B", 150)
    p = projet(connecte, [a, b, a])                                              # un doublon ne compte pas deux fois
    d = lu(connecte)
    assert d["montant"] == 450 and d["reste"] == 550 and d["compte_nom"] == "Livret A + Livret B"
    assert [(x["id"], x["solde"]) for x in d["comptes"]] == [(a, 300), (b, 150)]
    texte = executer_outil("finance", {})["projets"][0]
    assert "450.00 €" in texte and "« Livret A » + « Livret B »" in texte
    connecte.patch(f"{API}/{p}", json={"comptes": [b]})
    assert lu(connecte)["montant"] == 150
    connecte.patch(f"{API}/{p}", json={"budget": 2000})                          # changer autre chose garde les comptes
    assert lu(connecte)["compte_id"] == b
    connecte.patch(f"{API}/{p}", json={"comptes": []})
    assert lu(connecte)["comptes"] == [] and lu(connecte)["montant"] == 0


def test_epargne_par_mois_additionnee(connecte):
    import datetime
    le = (datetime.date.today() - datetime.timedelta(days=150)).isoformat()
    ids = [compte(connecte, n, 100, le) for n in ("Livret A", "Livret B")]
    for i in ids:
        connecte.post("/api/finance/mouvements", json={"type": "revenu", "montant": 60, "libelle": "Dépôt", "compte_id": i})
    projet(connecte, ids)
    d = lu(connecte)
    assert d["montant"] == 320 and d["epargne_par_mois"] == 20


def test_compte_supprime_puis_restaure(connecte):
    a, b = compte(connecte, "Livret A", 300), compte(connecte, "Livret B", 150)
    projet(connecte, [a, b])
    connecte.delete(f"/api/finance/comptes/{a}")
    assert lu(connecte)["montant"] == 150 and lu(connecte)["compte_id"] == b
    cid = executer("SELECT max(id) FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert lu(connecte)["montant"] == 450


def test_projet_supprime_puis_restaure_garde_ses_comptes(connecte):
    ids = [compte(connecte, "Livret A", 300), compte(connecte, "Livret B", 150)]
    p = projet(connecte, ids)
    connecte.delete(f"{API}/{p}")
    cid = executer("SELECT max(id) FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert [x["id"] for x in lu(connecte)["comptes"]] == ids


def test_ancien_projet_a_un_seul_compte(connecte):
    """Avant la migration, ou restauré d'une corbeille plus ancienne : seul compte_id est rempli."""
    a = compte(connecte, "Livret A", 300)
    executer("INSERT INTO projet (nom, budget, compte_id) VALUES ('Vélo', 500, %s)", (a,), lire=False)
    assert lu(connecte)["montant"] == 300 and [x["id"] for x in finance.list_projets()[0]["comptes"]] == [a]


def test_comptes_refuses(connecte):
    a = compte(connecte, "Livret A", 300)
    for faux in ([a, 99999], "1", ["x"]):
        r = connecte.post(API, json={"nom": "Voyage", "budget": 10, "comptes": faux})
        assert r.status_code in (400, 404), faux
    assert connecte.get(API).json() == []


def test_le_detail_d_un_budget_egale_sa_barre(connecte):
    """Budgets : la catégorie dépliée montre les dépenses du mois, tous comptes confondus, et leur total est celui de la barre."""
    cat = connecte.post("/api/finance/categories", json={"nom": "Logement test"}).json()["id"]
    b = compte(connecte, "Livret B", 0)
    for jour, montant, ou in (("2026-02-01", 600, None), ("2026-02-28", 88.65, b), ("2026-01-31", 5, None), ("2026-03-01", 7, None)):
        connecte.post("/api/finance/mouvements", json={"type": "depense", "montant": montant, "libelle": "Loyer", "date_op": jour,
                                                       "categorie_id": cat, "compte_id": ou})
    barre = next(x for x in connecte.get("/api/finance/budgets?annee=2026&mois=2").json()["budgets"] if x["categorie_id"] == cat)
    d = connecte.get(f"/api/finance/mouvements?type=depense&limit=500&categorie_id={cat}&du=2026-02-01&au=2026-02-28").json()
    assert barre["depense"] == d["somme_depenses"] == 688.65 and d["total"] == len(d["mouvements"]) == 2
