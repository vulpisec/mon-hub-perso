"""Lot 81 — virements entre les comptes de l'utilisateur comptés comme des dépenses : il les sort lui-même, par destinataire ou
opération par opération, et tout s'annule. Rien n'est décidé sur la seule base d'un nom."""
import json

import navi_argent
from conftest import compter, executer
from test_49_navi_argent import AUJ, cat, cat_de, modele      # noqa: F401 (modele : fixture)
from test_49_navi_argent import op as _op

NOM = "VIR SEPA PAUL EXEMPLE"


def compte(nom="Livret test"):
    return executer("INSERT INTO compte (nom, solde, type) VALUES (%s, 0, 'epargne') RETURNING id", (nom,))[0][0]


def op(*a, compte=None, **k):
    """Une dépense du compte courant, comme en vrai (le hub donne toujours un compte)."""
    return _op(*a, compte=compte or executer("SELECT finance_compte_defaut()")[0][0], **k)


def etat(c):
    return c.get("/api/navi/argent").json()


def choisir(c, ids, laisses=(), **ou):
    return c.post("/api/navi/argent/choisir", json=dict(mouvements=ids, laisses=list(laisses), **ou))


def lignes(table):
    return json.dumps(executer(f"SELECT to_jsonb(t) FROM {table} t ORDER BY id"), default=str)


def total_mois(c):
    d = c.get("/api/finance/mois", params={"annee": AUJ.year, "mois": AUJ.month}).json()
    return d["depenses_total"], d["revenus_total"]


def test_rien_ne_sort_sans_choix(connecte, modele):
    livret = compte()
    m = op(NOM, 100)
    op("VIR RECU", 100, type_="revenu", compte=livret)
    b = navi_argent.passer()
    assert b["virements"] == 0 and compter("finance_virement") == 0 and modele["corps"] == []
    r, = etat(connecte)["restes"]
    assert r["raison"] == "virement" and r["operations"][0]["face"] == livret      # un indice, pas une décision
    assert r["operations"][0]["id"] == m and r["operations"][0]["libelle"] == NOM


def test_tout_un_destinataire_sort_des_depenses_et_s_annule(connecte, modele):
    livret = compte()
    ids = [op(NOM, v, 0) for v in (100, 50.5, 10)]
    op("VIR RECU", 100, 0, type_="revenu", compte=livret)
    avant, sommes = lignes("finance_mouvement"), total_mois(connecte)
    assert sommes == (160.5, 100)
    f = choisir(connecte, ids, compte_id=livret).json()["fait"]
    assert f["suit"] is True and total_mois(connecte) == (0, 0)                  # la ligne en face n'est plus un revenu
    assert executer("SELECT vers_compte_id, sum(montant)::float, count(*) FROM finance_virement GROUP BY 1") == [(livret, 160.5, 3)]
    assert connecte.post(f"/api/navi/faits/{f['action']}/annuler").status_code == 200
    assert lignes("finance_mouvement") == avant and total_mois(connecte) == sommes
    assert compter("finance_virement") == 0 and compter("finance_virement_regle") == 0


def test_les_prochains_suivent_puis_oublier(connecte, modele):
    livret = compte()
    choisir(connecte, [op(NOM, 100)], compte_id=livret)
    op(NOM, 30, 0), op("VIR SEPA PAUL EXEMPLE JEANNE", 7, 0)                     # un autre nom : ne suit pas
    assert navi_argent.passer()["virements"] == 1
    d = etat(connecte)
    assert [r["nom"] for r in d["restes"]] == ["paul exemple jeanne"] and [r["compte"] for r in d["regles"]] == ["Livret test"]
    assert connecte.delete(f"/api/navi/argent/virements/{d['regles'][0]['id']}").json()["regles"] == []
    op(NOM, 40, 0)
    assert navi_argent.passer()["virements"] == 0 and compter("finance_virement") == 2


def test_virement_reconnu_puis_annule_jamais_refait(connecte, modele):
    livret = compte()
    choisir(connecte, [op(NOM, 100)], compte_id=livret)
    m = op(NOM, 30, 0)
    navi_argent.passer()
    aid = executer("SELECT max(id) FROM navi_ecriture")[0][0]
    assert connecte.post(f"/api/navi/faits/{aid}/annuler").status_code == 200
    assert navi_argent.passer()["virements"] == 0 and compter("finance_mouvement", "id=%s", (m,)) == 1


def test_une_partie_seulement_rien_ne_suit(connecte, modele):
    livret, loisirs = compte(), cat("Loisirs test")
    a, b, c = op(NOM, 100), op(NOM, 20), op(NOM, 5)
    assert choisir(connecte, [a], [b, c], compte_id=livret).json()["fait"]["suit"] is False
    assert compter("finance_virement_regle") == 0
    assert choisir(connecte, [b], [c], categorie_id=loisirs).json()["fait"]["suit"] is False
    navi_argent.passer(tout=True)
    assert cat_de(b) == loisirs and cat_de(c) is None                            # ce qu'il a laissé reste à lui
    assert [r["raison"] for r in etat(connecte)["restes"]] == ["choix"]
    # Il range la dernière : ce nom reste partagé, la prochaine opération l'attend donc aussi.
    assert choisir(connecte, [c], compte_id=livret).json()["fait"]["suit"] is False
    d = op(NOM, 9, 0)
    navi_argent.passer(tout=True)
    assert cat_de(d) is None and compter("finance_virement") == 2 and compter("finance_virement_regle") == 0


def test_categorie_choisie_s_annule_et_pas_d_avis(connecte, modele):
    loisirs = cat("Loisirs test")
    m = op(NOM, 20)
    f = choisir(connecte, [m], categorie_id=loisirs).json()["fait"]
    assert cat_de(m) == loisirs and f["suit"] is True
    assert compter("navi_ecriture", "avis_le IS NULL") == 0                      # il l'a fait lui-même
    connecte.post(f"/api/navi/faits/{f['action']}/annuler")
    assert cat_de(m) is None


def test_refus_sans_rien_changer(connecte, modele):
    livret, loisirs = compte(), cat("Loisirs test")
    a = op(NOM, 100)
    revenu = op("VIR RECU", 5, type_="revenu")
    sur_livret = op(NOM, 8, compte=livret)
    ferme = compte("Fermé")
    executer("UPDATE compte SET archive=true WHERE id=%s", (ferme,), lire=False)
    avant = lignes("finance_mouvement")
    for ids, laisses, ou in (([], [], {"compte_id": livret}), ([a], [], {}), ([a], [], {"compte_id": livret, "categorie_id": loisirs}),
                             ([a], [a], {"compte_id": livret}), ([a, revenu], [], {"compte_id": livret}), ([a], [], {"compte_id": ferme}),
                             ([a, sur_livret], [], {"compte_id": livret}), ([a], [], {"categorie_id": 99999}), ([a, 99999], [], {"compte_id": livret}),
                             (["1"], [], {"compte_id": livret})):
        assert choisir(connecte, ids, laisses, **ou).status_code in (400, 409), (ids, ou)
    assert lignes("finance_mouvement") == avant and compter("finance_virement") == 0 and compter("navi_ecriture") == 0


def test_routes_fermees_aux_jetons(client, jeton):
    from conftest import client_jeton
    assert client.post("/api/navi/argent/choisir", json={}).status_code in (401, 303)
    c = client_jeton(jeton("ecriture")[0])
    assert c.post("/api/navi/argent/choisir", json={}).status_code == 403 and c.delete("/api/navi/argent/virements/1").status_code == 403
