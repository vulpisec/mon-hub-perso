"""Lot 82 — virements entre le compte courant et deux livrets, tous trois importés, avec le même libellé partout. Bug signalé
par l'utilisateur : les livrets manquaient dans la liste, car la carte mélangeait les opérations des trois comptes."""
import navi_argent
from conftest import compter, executer
from test_49_navi_argent import cat, cat_de, modele      # noqa: F401 (modele : fixture)
from test_58_argent_virements import choisir, compte, etat, lignes, op, total_mois

NOM = "VIR M PAUL EXEMPLE M PAUL EXEMPLE"


def courant():
    return executer("SELECT finance_compte_defaut()")[0][0]


def trois_comptes():
    """300 vers A, 50 vers B, 20 de A vers le courant : six lignes de relevé."""
    a, b, cc = compte("Livret A"), compte("Livret B"), courant()
    for de, vers, v in ((cc, a, 300), (cc, b, 50), (a, cc, 20)):
        op(NOM, v, 0, compte=de)
        op(NOM, v, 0, type_="revenu", compte=vers)
    return cc, a, b


def groupe(d, compte_id, cle="restes"):
    return next(r for r in d[cle] if r["compte"] == compte_id)


def test_un_groupe_par_compte_de_depart(connecte, modele):
    cc, a, b = trois_comptes()
    d = etat(connecte)
    assert {(r["compte"], r["nombre"], r["plusieurs"]) for r in d["restes"]} == {(cc, 2, True), (a, 1, True)}
    assert {o["montant"]: o["face"] for o in groupe(d, cc)["operations"]} == {300: a, 50: b}
    assert {r["compte"] for r in d["recus"]} == {cc, a, b} and d["sans_categorie"] == 3
    assert compter("finance_virement") == 0


def test_d_apres_les_releves_dans_les_deux_sens(connecte, modele):
    cc, a, b = trois_comptes()
    seule = op(NOM, 7, 0)                                                        # aucun double : reste à trier
    avant, sommes = lignes("finance_mouvement"), total_mois(connecte)
    assert sommes == (377, 370)
    r = choisir(connecte, [o["id"] for o in groupe(etat(connecte), cc)["operations"] if o["face"]], [seule], releves=True).json()
    assert set(executer("SELECT de_compte_id, vers_compte_id, montant::int FROM finance_virement")) == {(cc, a, 300), (cc, b, 50)}
    assert groupe(r, cc)["mouvements"] == [seule] and groupe(r, cc)["raison"] == "virement"
    retour = choisir(connecte, groupe(r, a)["mouvements"], releves=True).json()  # l'argent qui revient du livret
    assert retour["recus"] == [] and total_mois(connecte) == (7, 0)              # plus rien n'est compté deux fois
    for f in (retour["fait"], r["fait"]):
        assert connecte.post(f"/api/navi/faits/{f['action']}/annuler").status_code == 200
    assert lignes("finance_mouvement") == avant and total_mois(connecte) == sommes


def test_virement_recu_depuis_un_livret_non_importe(connecte, modele):
    a = compte("Livret A")
    m = op(NOM, 80, 0, type_="revenu")
    f = choisir(connecte, [m], compte_id=a).json()["fait"]
    assert f["suit"] and executer("SELECT de_compte_id, vers_compte_id FROM finance_virement") == [(a, courant())]
    op(NOM, 90, 0, type_="revenu")
    depense = op(NOM, 15, 0)                                                     # l'autre sens n'a pas été choisi
    assert navi_argent.passer()["virements"] == 1 and total_mois(connecte) == (15, 0)
    assert compter("finance_mouvement", "id=%s", (depense,)) == 1
    assert [(r["sens"], r["compte"]) for r in etat(connecte)["regles"]] == [("depuis", "Livret A")]


def test_la_regle_ne_vaut_que_pour_son_compte(connecte, modele):
    a, b = compte("Livret A"), compte("Livret B")
    choisir(connecte, [op(NOM, 10)], compte_id=a)
    choisir(connecte, [op(NOM, 11, compte=b)], compte_id=courant())
    op(NOM, 12, 0), op(NOM, 13, 0, compte=b), op(NOM, 14, 0, compte=a)
    assert navi_argent.passer()["virements"] == 2
    assert set(executer("SELECT montant::int, de_compte_id, vers_compte_id FROM finance_virement")) == {
        (10, courant(), a), (11, b, courant()), (12, courant(), a), (13, b, courant())}


def test_regle_du_lot_81_toujours_suivie(connecte, modele):
    a = compte("Livret A")
    executer("INSERT INTO finance_virement_regle (motif, compte_id) VALUES ('paul exemple paul', %s)", (a,), lire=False)
    op(NOM, 12, 0)
    assert navi_argent.passer()["virements"] == 1


def test_vrai_revenu_puis_remis(connecte, modele):
    m = op("VIR SEPA EMPLOYEUR EXEMPLE", 1500, type_="revenu")
    d = choisir(connecte, [m], revenu=True).json()
    assert d["fait"]["suit"] and d["recus"] == [] and [v["nom"] for v in d["vrais_revenus"]] == ["employeur exemple"]
    op("VIR SEPA EMPLOYEUR EXEMPLE", 1600, 0, type_="revenu")
    assert etat(connecte)["recus"] == []                                         # le salaire suivant ne revient pas à trier
    d = choisir(connecte, etat(connecte)["vrais_revenus"][0]["mouvements"], revenu=False).json()
    assert d["recus"][0]["nombre"] == 2 and d["vrais_revenus"] == []


def test_un_nom_reparti_reste_au_choix(connecte, modele):
    a = compte("Livret A")
    x, y = (op(NOM, v, type_="revenu") for v in (10, 20))
    choisir(connecte, [x], [y], revenu=True)
    assert choisir(connecte, [y], compte_id=a).json()["fait"]["suit"] is False
    op(NOM, 30, 0, type_="revenu")
    assert navi_argent.passer()["virements"] == 0 and etat(connecte)["recus"][0]["nombre"] == 1


def test_refus(connecte, modele):
    a, loisirs = compte("Livret A"), cat("Loisirs test")
    dep, rev = op(NOM, 10), op(NOM, 99, type_="revenu")
    for ids, ou in (([rev], {"categorie_id": loisirs}), ([dep], {"revenu": True}), ([dep, rev], {"compte_id": a}), ([dep], {"releves": True}),
                    ([dep], {"releves": True, "compte_id": a}), ([dep], {"releves": False}), ([rev], {"revenu": "oui"}), ([99999], {"revenu": True})):
        assert choisir(connecte, ids, **ou).status_code in (400, 409), (ids, ou)
    assert compter("finance_virement") == 0 and compter("finance_mouvement") == 2


def test_meme_nom_avant_la_date(connecte, modele):
    """Un achat du même montant, plus proche en date, ne prend pas la place du vrai virement."""
    a = compte("Livret A")
    achat, vir = op("VIR INST AMIE EXEMPLE", 50, 1), op(NOM, 50, 3)
    op(NOM, 50, 1, type_="revenu", compte=a)
    faces = {o["id"]: o["face"] for r in etat(connecte)["restes"] for o in r["operations"]}
    assert faces == {achat: None, vir: a}


# --- Rangé directement quand l'arrivée est visible (demande de l'utilisateur) ---
def test_range_seul_quand_les_releves_le_prouvent(connecte, modele):
    cc, a, b = trois_comptes()
    avant = lignes("finance_mouvement")
    assert navi_argent.passer()["virements"] == 3
    assert set(executer("SELECT de_compte_id, vers_compte_id, montant::int FROM finance_virement")) == {(cc, a, 300), (cc, b, 50), (a, cc, 20)}
    d = etat(connecte)
    assert d["restes"] == [] and d["recus"] == [] and total_mois(connecte) == (0, 0)
    for (aid,) in executer("SELECT id FROM navi_ecriture ORDER BY id DESC"):
        assert connecte.post(f"/api/navi/faits/{aid}/annuler").status_code == 200
    assert lignes("finance_mouvement") == avant
    assert navi_argent.passer(tout=True)["virements"] == 0                       # ce qu'il annule n'est jamais refait


def test_un_doute_lui_laisse_le_choix(connecte, modele):
    a, b = compte("Livret A"), compte("Livret B")
    op(NOM, 50, 0), op(NOM, 50, 0, type_="revenu", compte=a), op(NOM, 50, 0, type_="revenu", compte=b)     # A ou B ?
    op(NOM, 60, 0), op(NOM, 60, 0), op(NOM, 60, 0, type_="revenu", compte=a)                               # laquelle des deux ?
    op(NOM, 70, 0), op(NOM, 71, 9), op(NOM, 71, 1, type_="revenu", compte=a)                               # pas d'arrivée, ou trop loin
    assert navi_argent.passer()["virements"] == 0 and compter("finance_virement") == 0


def test_meme_somme_plusieurs_jours_de_suite(connecte, modele):
    """Trois fois 50 € en quatre jours, vers deux livrets : le même jour des deux côtés suffit à trancher."""
    a, b = compte("Livret A"), compte("Livret B")
    for jours, livret in ((0, a), (2, b), (3, a), (3, a)):
        op(NOM, 50, jours)
        op(NOM, 50, jours, type_="revenu", compte=livret)
    assert navi_argent.passer()["virements"] == 4
    assert sorted(executer("SELECT vers_compte_id, count(*) FROM finance_virement GROUP BY 1")) == [(a, 3), (b, 1)]


def test_un_proche_n_est_pas_un_virement_interne(connecte, modele):
    a = compte("Livret A")
    op("VIR INST AMIE EXEMPLE", 50, 1), op(NOM, 50, 1, type_="revenu", compte=a)
    m = op("CB SUPERMARCHE", 20, 1)
    op("CB SUPERMARCHE", 20, 1, type_="revenu", compte=a)
    assert navi_argent.virements_prouves() == 0 and compter("finance_mouvement", "id=%s", (m,)) == 1


def test_virement_permanent_au_nom_different_en_face(connecte, modele):
    a = compte("Livret A")
    for jours in (5, 35, 65):
        op("VIR PERM M PAUL EXEMPLE", 10, jours)
        op("VERSEMENT REGULIER", 10, jours - 1, type_="revenu", compte=a)
    assert navi_argent.passer()["virements"] == 3 and compter("finance_mouvement") == 0


def test_ce_qu_il_a_decoche_n_est_pas_range_seul(connecte, modele):
    a, loisirs = compte("Livret A"), cat("Loisirs test")
    x, y = op(NOM, 10, 0), op(NOM, 20, 0)
    op(NOM, 20, 0, type_="revenu", compte=a)
    choisir(connecte, [x], [y], categorie_id=loisirs)
    assert navi_argent.passer()["virements"] == 0
