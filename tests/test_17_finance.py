"""Lot 33 — refonte Finance (migration 22).

Comptes reels (solde calcule depuis des releves et les mouvements), virements, modification
et filtres des mouvements, import du releve bancaire (CSV, OFX, QIF) avec doublons et
rapprochements, regles de categorie, budgets, abonnements, patrimoine, projets lies a un compte.
"""
import datetime

import pytest

from conftest import compter, executer

import alertes
import finance_import
import finance_suivi
import navi

AUJ = datetime.date.today()


def _j(n):
    return (AUJ - datetime.timedelta(days=n)).isoformat()


def _defaut():
    return executer("SELECT id FROM compte WHERE defaut")[0][0]


def _compte(c, nom="Livret A", solde=0, type_="epargne", le=None):
    r = c.post("/api/finance/comptes", json={"nom": nom, "solde": solde, "type": type_, "solde_le": le})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _mvt(c, montant, type_="depense", **k):
    r = c.post("/api/finance/mouvements", json=dict({"type": type_, "montant": montant}, **k))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _soldes(c):
    return {x["id"]: x["solde"] for x in c.get("/api/finance/comptes").json()}


def _restaurer_dernier(c):
    cid = executer("SELECT id FROM corbeille ORDER BY id DESC LIMIT 1")[0][0]
    assert c.post(f"/api/corbeille/{cid}/restaurer").status_code == 200


# ---------------------------------------------------------------------------
# Comptes et soldes
# ---------------------------------------------------------------------------
def test_compte_courant_par_defaut_et_mouvement_sans_compte(connecte):
    d = executer("SELECT id, nom, type FROM compte WHERE defaut")
    assert len(d) == 1 and d[0][1] == "Compte courant" and d[0][2] == "courant"
    i = _mvt(connecte, 12)
    assert executer("SELECT compte_id FROM finance_mouvement WHERE id=%s", (i,))[0][0] == d[0][0]
    # Une insertion sans compte (operations recurrentes, anciennes versions) prend aussi le compte par defaut.
    executer("INSERT INTO finance_mouvement (type, montant, date_op) VALUES ('depense', 5, current_date)", lire=False)
    assert compter("finance_mouvement", "compte_id IS NULL") == 0


def test_solde_calcule_depuis_le_releve_et_les_mouvements(connecte):
    cc = _defaut()
    connecte.patch(f"/api/finance/comptes/{cc}", json={"solde": 1000, "solde_le": _j(10)})
    _mvt(connecte, 100, date_op=_j(5))
    _mvt(connecte, 50, "revenu", date_op=_j(3))
    _mvt(connecte, 30, date_op=_j(20))          # avant le releve : ne change pas le solde d'aujourd'hui
    assert _soldes(connecte)[cc] == 950
    p = connecte.get("/api/finance/patrimoine", params={"mois": 3}).json()
    assert p["total"] == 950


def test_releve_plus_ancien_que_tout_et_solde_d_avant(connecte):
    import finance
    from db import connexion
    cc = _defaut()
    connecte.patch(f"/api/finance/comptes/{cc}", json={"solde": 500, "solde_le": _j(2)})
    _mvt(connecte, 200, "revenu", date_op=_j(5))
    with connexion() as conn, conn.cursor() as cur:
        s = finance.soldes(cur, [AUJ - datetime.timedelta(days=6), AUJ], [cc])[cc]
    assert s == [300, 500]           # avant le releve : on remonte les mouvements a l'envers


def test_virement_entre_comptes_ne_change_pas_le_total(connecte):
    cc = _defaut()
    connecte.patch(f"/api/finance/comptes/{cc}", json={"solde": 1000})
    la = _compte(connecte, "Livret A", 200)
    r = connecte.post("/api/finance/virements", json={"de_compte_id": cc, "vers_compte_id": la, "montant": 300})
    assert r.status_code == 200
    s = _soldes(connecte)
    assert s[cc] == 700 and s[la] == 500
    m = connecte.get("/api/finance/mois", params={"annee": AUJ.year, "mois": AUJ.month}).json()
    assert m["depenses_total"] == 0 and m["revenus_total"] == 0
    assert connecte.post("/api/finance/virements", json={"de_compte_id": cc, "vers_compte_id": cc,
                                                         "montant": 1}).status_code == 400
    vid = r.json()["id"]
    connecte.delete(f"/api/finance/virements/{vid}")
    assert compter("finance_virement") == 0
    _restaurer_dernier(connecte)
    assert compter("finance_virement") == 1


def test_ajuster_le_solde_et_ancien_delta(connecte):
    la = _compte(connecte, "Livret A", 100)
    connecte.patch(f"/api/finance/comptes/{la}", json={"delta": 50})
    assert _soldes(connecte)[la] == 150
    connecte.patch(f"/api/finance/comptes/{la}", json={"solde": 80})
    assert _soldes(connecte)[la] == 80
    assert compter("finance_releve", "compte_id=%s", (la,)) == 1      # meme jour : un seul releve


def test_un_seul_compte_par_defaut(connecte):
    la = _compte(connecte, "Joint", 0, "courant")
    connecte.patch(f"/api/finance/comptes/{la}", json={"defaut": True})
    assert executer("SELECT id FROM compte WHERE defaut") == [(la,)]
    assert connecte.patch(f"/api/finance/comptes/{la}", json={"archive": True}).status_code == 400


def test_supprimer_un_compte_emporte_ses_mouvements_et_revient(connecte):
    la = _compte(connecte, "Livret A", 100)
    _mvt(connecte, 10, "revenu", compte_id=la)
    connecte.post("/api/finance/virements", json={"de_compte_id": _defaut(), "vers_compte_id": la, "montant": 5})
    p = connecte.post("/api/finance/projets", json={"nom": "Vélo", "budget": 1000, "compte_id": la}).json()["id"]
    assert connecte.delete(f"/api/finance/comptes/{la}").status_code == 200
    assert compter("finance_mouvement", "compte_id=%s", (la,)) == 0 and compter("finance_virement") == 0
    assert executer("SELECT compte_id FROM projet WHERE id=%s", (p,))[0][0] is None
    _restaurer_dernier(connecte)
    assert _soldes(connecte)[la] == 115
    assert executer("SELECT compte_id FROM projet WHERE id=%s", (p,))[0][0] == la


def test_le_compte_par_defaut_ne_se_supprime_pas_s_il_en_reste(connecte):
    _compte(connecte, "Livret A")
    assert connecte.delete(f"/api/finance/comptes/{_defaut()}").status_code == 400


# ---------------------------------------------------------------------------
# Mouvements : modification, filtres, regles, conversion en virement
# ---------------------------------------------------------------------------
def test_modifier_un_mouvement_et_creer_une_regle(connecte):
    cat = connecte.post("/api/finance/categories", json={"nom": "Courses"}).json()["id"]
    m1 = _mvt(connecte, 42.5, libelle="CB CARREFOUR MARKET 12/11")
    m2 = _mvt(connecte, 17, libelle="CB CARREFOUR MARKET 20/11")
    r = connecte.patch(f"/api/finance/mouvements/{m1}", json={"categorie_id": cat, "montant": "43,10",
                                                               "note": "apéro", "regle": True}).json()
    assert r["regle"]["motif"] == "carrefour market" and r["regle"]["appliquees"] == 1
    assert executer("SELECT categorie_id FROM finance_mouvement WHERE id=%s", (m2,))[0][0] == cat
    assert executer("SELECT montant::float, note FROM finance_mouvement WHERE id=%s", (m1,))[0] == (43.1, "apéro")
    # Une nouvelle depense au meme libelle est rangee toute seule.
    m3 = connecte.post("/api/finance/mouvements", json={"type": "depense", "montant": 9,
                                                         "libelle": "Carrefour Market Paris"}).json()
    assert m3["categorie_id"] == cat
    assert connecte.patch(f"/api/finance/mouvements/{m1}", json={"montant": -3}).status_code == 400
    assert connecte.patch("/api/finance/mouvements/999999", json={"montant": 3}).status_code == 404


def test_liste_filtree_des_mouvements(connecte):
    cat = connecte.post("/api/finance/categories", json={"nom": "Sport"}).json()["id"]
    la = _compte(connecte, "Livret A")
    _mvt(connecte, 60, libelle="Decathlon", categorie_id=cat, date_op=_j(1))
    _mvt(connecte, 8, libelle="Boulangerie", date_op=_j(2))
    _mvt(connecte, 2000, "revenu", libelle="Salaire", date_op=_j(3))
    connecte.post("/api/finance/virements", json={"de_compte_id": _defaut(), "vers_compte_id": la, "montant": 100,
                                                  "libelle": "Épargne"})
    tout = connecte.get("/api/finance/mouvements").json()
    assert tout["total"] == 4 and tout["somme_depenses"] == 68 and tout["somme_revenus"] == 2000
    assert {m["type"] for m in tout["mouvements"]} == {"depense", "revenu", "virement"}
    assert [m["libelle"] for m in connecte.get("/api/finance/mouvements", params={"q": "deca"}).json()["mouvements"]] == ["Decathlon"]
    assert [m["libelle"] for m in connecte.get("/api/finance/mouvements",
                                               params={"categorie_id": "sans"}).json()["mouvements"]] == ["Boulangerie"]
    assert connecte.get("/api/finance/mouvements", params={"compte_id": la}).json()["total"] == 1
    assert connecte.get("/api/finance/mouvements", params={"du": _j(2), "au": _j(1)}).json()["total"] == 2


def test_mouvement_converti_en_virement_absorbe_son_miroir(connecte):
    cc = _defaut()
    la = _compte(connecte, "Livret A")
    m = _mvt(connecte, 150, libelle="VIR VERS LIVRET A", date_op=_j(3))
    _mvt(connecte, 150, "revenu", compte_id=la, libelle="VIR DE COMPTE COURANT", date_op=_j(2))
    r = connecte.post(f"/api/finance/mouvements/{m}/virement", json={"compte_id": la}).json()
    assert r["miroir_absorbe"] is True
    assert compter("finance_mouvement") == 0
    assert executer("SELECT de_compte_id, vers_compte_id, montant::float FROM finance_virement") == [(cc, la, 150.0)]


def test_vue_du_mois_par_compte(connecte):
    la = _compte(connecte, "Livret A")
    _mvt(connecte, 10)
    _mvt(connecte, 4, "revenu", compte_id=la)
    m = connecte.get("/api/finance/mois", params={"annee": AUJ.year, "mois": AUJ.month, "compte_id": la}).json()
    assert m["depenses_total"] == 0 and m["revenus_total"] == 4
    assert m["revenus"][0]["compte_nom"] == "Livret A"


# ---------------------------------------------------------------------------
# Import du releve
# ---------------------------------------------------------------------------
CSV_BANQUE = (
    "Compte courant n° 12345\n"
    "Solde au 10/12/2026;1 234,56\n"
    "\n"
    "Date opération;Date valeur;Libellé;Débit;Crédit\n"
    "01/12/2026;01/12/2026;PRLV SEPA FREE MOBILE;19,99;\n"
    "03/12/2026;03/12/2026;CB CARREFOUR 02/12;45,30;\n"
    "05/12/2026;05/12/2026;VIR SALAIRE ACME;;2 100,00\n"
    "05/12/2026;05/12/2026;CB BOULANGERIE;2,40;\n"
    "05/12/2026;05/12/2026;CB BOULANGERIE;2,40;\n"
    "Total;;;69,09;2100,00\n"
).encode("cp1252")


def _apercu(c, contenu, compte, nom="releve.csv", colonnes=None):
    data = {"compte_id": str(compte)}
    if colonnes:
        import json
        data["colonnes"] = json.dumps(colonnes)
    r = c.post("/api/finance/import/apercu", data=data, files={"fichier": (nom, contenu, "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def _importer(c, ap, **k):
    r = c.post("/api/finance/import", json=dict({"compte_id": ap["compte_id"], "nom_fichier": ap["nom_fichier"],
                                                 "format": ap["format"], "lignes": ap["lignes"],
                                                 "solde": ap["solde"]}, **k))
    assert r.status_code == 200, r.text
    return r.json()


def test_import_csv_debit_credit_avec_doublons_et_rapprochement(connecte):
    cc = _defaut()
    cat = connecte.post("/api/finance/categories", json={"nom": "Téléphone"}).json()["id"]
    connecte.post("/api/finance/regles", json={"motif": "free mobile", "categorie_id": cat})
    saisie = _mvt(connecte, 45.30, libelle="Courses", date_op="2026-12-04")      # saisie a la main avant l'import
    ap = _apercu(connecte, CSV_BANQUE, cc)
    assert ap["format"] == "csv" and len(ap["lignes"]) == 5 and ap["ignorees"] >= 1
    assert ap["solde"] == {"le": "2026-12-10", "solde": 1234.56}
    l = {x["libelle"]: x for x in ap["lignes"]}
    assert l["PRLV SEPA FREE MOBILE"]["montant"] == -19.99 and l["PRLV SEPA FREE MOBILE"]["categorie_id"] == cat
    assert l["VIR SALAIRE ACME"]["montant"] == 2100 and l["VIR SALAIRE ACME"]["type"] == "revenu"
    assert l["CB CARREFOUR 02/12"]["statut"] == "rapproche" and l["CB CARREFOUR 02/12"]["rapprocher_id"] == saisie
    boulangeries = [x for x in ap["lignes"] if x["libelle"] == "CB BOULANGERIE"]
    assert len({x["cle"] for x in boulangeries}) == 2          # deux achats identiques le meme jour : deux lignes
    assert compter("finance_mouvement") == 1                     # l'apercu n'ecrit rien
    r = _importer(connecte, ap)
    assert (r["ajoutees"], r["rapprochees"], r["doublons"]) == (4, 1, 0)
    assert compter("finance_mouvement") == 5
    assert executer("SELECT libelle FROM finance_mouvement WHERE id=%s", (saisie,))[0][0] == "Courses"
    assert executer("SELECT solde::float, source FROM finance_releve WHERE compte_id=%s AND le='2026-12-10'",
                    (cc,)) == [(1234.56, "import")]
    # Meme fichier une seconde fois : tout est reconnu.
    ap2 = _apercu(connecte, CSV_BANQUE, cc)
    assert {x["statut"] for x in ap2["lignes"]} == {"doublon"}
    r2 = _importer(connecte, ap2, lignes=[dict(x, importer=True) for x in ap2["lignes"]])
    assert r2["ajoutees"] == 0 and compter("finance_mouvement") == 5


def test_annuler_un_import_puis_le_restaurer(connecte):
    cc = _defaut()
    saisie = _mvt(connecte, 45.30, libelle="Courses", date_op="2026-12-04")
    r = _importer(connecte, _apercu(connecte, CSV_BANQUE, cc))
    hist = connecte.get("/api/finance/imports").json()
    assert hist[0]["ajoutees"] == 4 and hist[0]["restantes"] == 4 and hist[0]["compte_nom"] == "Compte courant"
    assert connecte.delete(f"/api/finance/imports/{r['id']}").json()["mouvements"] == 4
    assert compter("finance_mouvement") == 1 and compter("finance_mouvement", "id=%s", (saisie,)) == 1
    _restaurer_dernier(connecte)
    assert compter("finance_mouvement") == 5 and compter("finance_import") == 1


OFX = b"""OFXHEADER:100
DATA:OFXSGML
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR
<BANKTRANLIST><DTSTART>20261201<DTEND>20261210
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261202<TRNAMT>-12,50<FITID>A1<NAME>NETFLIX.COM<MEMO>Abonnement
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261205120000<TRNAMT>30.00<FITID>A2<NAME>REMBOURSEMENT
</BANKTRANLIST><LEDGERBAL><BALAMT>842.10<DTASOF>20261210</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""


def test_import_ofx_avec_fitid_et_solde(connecte):
    cc = _defaut()
    ap = _apercu(connecte, OFX, cc, "releve.ofx")
    assert ap["format"] == "ofx" and [x["cle"] for x in ap["lignes"]] == ["ofx:A1", "ofx:A2"]
    assert ap["lignes"][0]["libelle"] == "NETFLIX.COM Abonnement" and ap["lignes"][0]["montant"] == -12.5
    assert ap["solde"] == {"le": "2026-12-10", "solde": 842.1}
    _importer(connecte, ap)
    assert _apercu(connecte, OFX, cc, "releve.ofx")["resume"]["doublon"] == 2


def test_import_qif(connecte):
    qif = b"!Type:Bank\nD03/12/2026\nT-8,90\nPSPOTIFY\n^\nD04/12/2026\nT1500.00\nPSALAIRE\n^\n"
    ap = _apercu(connecte, qif, _defaut(), "export.qif")
    assert ap["format"] == "qif" and [(x["libelle"], x["montant"]) for x in ap["lignes"]] == \
        [("SPOTIFY", -8.9), ("SALAIRE", 1500.0)]


def test_csv_sans_titres_et_colonnes_choisies(connecte):
    csv_brut = b"2026-12-01,Abonnement salle,-29.90\n2026-12-02,Pharmacie du centre,-6.50\n2026-12-03,Remboursement,12.00\n"
    ap = _apercu(connecte, csv_brut, _defaut())
    assert [x["montant"] for x in ap["lignes"]] == [-29.9, -6.5, 12.0]
    assert ap["lignes"][1]["libelle"] == "Pharmacie du centre"
    # Banque qui note les depenses en positif : on inverse le signe.
    ap2 = _apercu(connecte, csv_brut, _defaut(), colonnes={"date": 0, "libelle": [1], "montant": 2, "inverser": True})
    assert [x["montant"] for x in ap2["lignes"]] == [29.9, 6.5, -12.0]


@pytest.mark.parametrize("texte,attendu", [("-1 234,56 €", -1234.56), ("12.30", 12.3), ("(45,00)", -45.0),
                                           ("+3,2", 3.2), ("1.234,50", 1234.5), ("1,234.50", 1234.5),
                                           ("45,00-", -45.0), ("abc", None), ("", None), ("12/11/2026", None)])
def test_lecture_des_montants(texte, attendu):
    assert finance_import.lire_montant(texte) == attendu


def test_lecture_des_dates_et_motifs():
    assert finance_import.lire_date("05/12/26") == datetime.date(2026, 12, 5)
    assert finance_import.lire_date("2026-12-05T10:00:00") == datetime.date(2026, 12, 5)
    assert finance_import.lire_date("Total") is None
    assert finance_import.motif_de("PRLV SEPA FREE MOBILE 12/11 REF 99887") == "free mobile"
    assert finance_import.motif_de("CB AMAZON PAYMENTS X1234 05/12") == "amazon payments"


def test_fichier_trop_gros_ou_vide(connecte):
    r = connecte.post("/api/finance/import/apercu", data={"compte_id": str(_defaut())},
                      files={"fichier": ("v.csv", b"  ", "text/csv")})
    assert r.status_code == 400


def test_regle_supprimee_passe_par_la_corbeille(connecte):
    cat = connecte.post("/api/finance/categories", json={"nom": "Loisirs"}).json()["id"]
    rid = connecte.post("/api/finance/regles", json={"motif": "Cinéma", "categorie_id": cat}).json()["id"]
    assert connecte.get("/api/finance/regles").json()[0]["motif"] == "cinema"
    connecte.delete(f"/api/finance/regles/{rid}")
    assert compter("finance_regle") == 0 and compter("corbeille", "module='finance'") == 1
    _restaurer_dernier(connecte)
    assert compter("finance_regle") == 1


# ---------------------------------------------------------------------------
# Budgets, abonnements, patrimoine, projets
# ---------------------------------------------------------------------------
def test_budget_jauge_et_alertes(connecte):
    cat = connecte.post("/api/finance/categories", json={"nom": "Restaurants"}).json()["id"]
    assert connecte.put(f"/api/finance/budgets/{cat}", json={"montant": 100}).status_code == 200
    _mvt(connecte, 85, categorie_id=cat)
    b = next(x for x in connecte.get("/api/finance/budgets").json()["budgets"] if x["categorie_id"] == cat)
    assert (b["pourcentage"], b["etat"], b["reste"]) == (85, "attention", 15)
    cles = {a["cle"] for a in alertes._conditions()}
    assert f"finance:budget:{cat}:{AUJ:%Y-%m}:80" in cles
    # Bug : un budget tout juste a 100 % etait dit « depasse ».
    _mvt(connecte, 15, categorie_id=cat)
    b = next(x for x in connecte.get("/api/finance/budgets").json()["budgets"] if x["categorie_id"] == cat)
    assert (b["pourcentage"], b["etat"], b["reste"]) == (100, "atteint", 0)
    al = [a for a in alertes._conditions() if a["cle"] == f"finance:budget:{cat}:{AUJ:%Y-%m}:100"]
    assert al and al[0]["titre"].endswith("atteint")
    m = connecte.get("/api/finance/mois", params={"annee": AUJ.year, "mois": AUJ.month}).json()
    assert m["categories"][0]["budget_depasse"] is False
    _mvt(connecte, 5, categorie_id=cat)
    b = next(x for x in connecte.get("/api/finance/budgets").json()["budgets"] if x["categorie_id"] == cat)
    assert b["etat"] == "depasse"
    al = [a for a in alertes._conditions() if a["cle"] == f"finance:budget:{cat}:{AUJ:%Y-%m}:depasse"]
    assert al and al[0]["titre"].endswith("dépassé")
    m = connecte.get("/api/finance/mois", params={"annee": AUJ.year, "mois": AUJ.month}).json()
    assert m["categories"][0]["budget"] == 100 and m["categories"][0]["budget_pourcent"] == 105
    assert m["categories"][0]["budget_depasse"] is True
    connecte.put(f"/api/finance/budgets/{cat}", json={"montant": None})
    assert compter("finance_budget") == 0
    _restaurer_dernier(connecte)
    assert compter("finance_budget") == 1


def test_abonnement_prochaine_echeance_cout_et_rappel(connecte):
    r = connecte.post("/api/finance/abonnements", json={"nom": "Assurance vélo", "montant": 120, "frequence_mois": 12,
                                                         "echeance": (AUJ.replace(year=AUJ.year - 2) + datetime.timedelta(days=5)).isoformat(),
                                                         "rappel_jours": 10})
    assert r.status_code == 200, r.text
    connecte.post("/api/finance/abonnements", json={"nom": "Musique", "montant": 10.99, "frequence_mois": 1,
                                                    "echeance": _j(40), "rappel_jours": 0})
    d = connecte.get("/api/finance/abonnements").json()
    a = next(x for x in d["abonnements"] if x["nom"] == "Assurance vélo")
    assert a["dans_jours"] == 5 and a["cout_annuel"] == 120 and a["cout_mensuel"] == 10
    assert d["total_annuel"] == round(120 + 10.99 * 12, 2)
    cles = [x["cle"] for x in alertes._conditions() if x["cle"].startswith("finance:abonnement:")]
    assert cles == [f"finance:abonnement:{r.json()['id']}:{a['prochaine']}"]
    assert connecte.post("/api/finance/abonnements", json={"nom": "X", "montant": 5,
                                                           "frequence_mois": 5}).status_code == 400


def test_prochaine_echeance_fin_de_mois():
    assert finance_suivi.prochaine_echeance(datetime.date(2026, 1, 31), 1, datetime.date(2026, 2, 10)) == \
        datetime.date(2026, 2, 28)
    assert finance_suivi.prochaine_echeance(datetime.date(2026, 1, 31), 1, datetime.date(2026, 3, 1)) == \
        datetime.date(2026, 3, 31)


def test_abonnements_suggeres_depuis_les_prelevements(connecte):
    for n in range(4):
        _mvt(connecte, 19.99 if n != 2 else 20.49, libelle=f"PRLV SEPA FREE MOBILE {n}", date_op=_j(5 + 30 * n))
    for n in range(4):                               # courses : montants differents, pas un abonnement
        _mvt(connecte, 20 + n * 15, libelle="CB CARREFOUR", date_op=_j(3 + 30 * n))
    s = connecte.get("/api/finance/abonnements/suggestions").json()
    assert [(x["motif"], x["frequence_mois"], x["occurrences"]) for x in s] == [("free mobile", 1, 4)]
    connecte.post("/api/finance/abonnements", json={"nom": "Free mobile", "montant": 19.99})
    assert connecte.get("/api/finance/abonnements/suggestions").json() == []


def test_patrimoine_mois_par_mois_avec_credit(connecte):
    cc = _defaut()
    connecte.patch(f"/api/finance/comptes/{cc}", json={"solde": 1000})
    _compte(connecte, "Prêt auto", -5000, "credit")
    _compte(connecte, "PEA", 3000, "investissement")
    p = connecte.get("/api/finance/patrimoine", params={"mois": 12}).json()
    assert len(p["points"]) == 12 and p["total"] == -1000
    assert p["points"][-1]["par_type"] == {"courant": 1000, "credit": -5000, "investissement": 3000}


def test_projet_lie_a_un_compte(connecte):
    la = _compte(connecte, "Livret vacances", 300, le=_j(150))
    connecte.post("/api/finance/virements", json={"de_compte_id": _defaut(), "vers_compte_id": la, "montant": 300,
                                                  "date_op": _j(60)})
    connecte.post("/api/finance/projets", json={"nom": "Japon", "budget": 1200, "compte_id": la,
                                                "echeance": (AUJ + datetime.timedelta(days=365)).isoformat()})
    p = connecte.get("/api/finance/projets").json()[0]
    assert p["montant"] == 600 and p["compte_nom"] == "Livret vacances" and p["reste"] == 600
    assert p["epargne_par_mois"] == 50 and p["date_estimee"] is not None
    assert 45 <= p["par_mois_necessaire"] <= 55


def test_navi_voit_les_soldes_calcules_budgets_et_abonnements(connecte):
    cc = _defaut()
    connecte.patch(f"/api/finance/comptes/{cc}", json={"solde": 400})
    _mvt(connecte, 25)
    connecte.post("/api/finance/abonnements", json={"nom": "Musique", "montant": 10.99})
    out = navi._outil_finance({})
    assert out["comptes"]["total"] == 375
    assert out["abonnements"]["liste"][0].startswith("Musique")
    assert out["budgets"] == "aucun budget réglé"


DETAIL_ENTETE = ('"datetime","date","account_type","category","type","asset_class","name","symbol","shares","price","amount",'
                 '"fee","tax","currency","original_amount","original_currency","fx_rate","description","transaction_id",'
                 '"counterparty_name","counterparty_iban","payment_reference","mcc_code"\n')


def _detail(date, type_, nom, montant, frais="", impot="", desc="", tid="x"):
    return (f'"{date}T10:00:00Z","{date}","DEFAULT","CASH","{type_}","","{nom}","","","","{montant}","{frais}","{impot}",'
            f'"EUR","","","","{desc}","{tid}","","","",""\n')


DETAIL = (DETAIL_ENTETE
      + _detail("2026-11-02", "TRANSFER_INSTANT_INBOUND", "", "150.000000", desc="Incoming transfer from M TEST (FR76...)", tid="t1")
      + _detail("2026-11-04", "CARD_TRANSACTION", "MAGASIN 0042", "-84.500000", desc="MAGASIN 0042null", tid="t2")
      + _detail("2026-11-05", "BUY", "ACTION TEST", "-20.00", frais="-1.00", desc="Buy trade ACTION TEST", tid="t3")
      + _detail("2026-11-06", "CARD_TRANSACTION", "MARCHE", "3.500000", desc="MARCHEnull", tid="t4")
      + _detail("2026-12-01", "INTEREST_PAYMENT", "", "0.220000", impot="-0.07", desc="Interest payment", tid="t5"))


def test_import_operations_detaillees(connecte):
    compte = _compte(connecte, "Courtier", 0, "investissement")
    ap = _apercu(connecte, DETAIL.encode(), compte, "Exportation de transactions.csv")
    assert ap["profil"] == "opérations détaillées"
    l = [(x["libelle"], x["montant"], x["nature"], x["importer"], x["cle"]) for x in ap["lignes"]]
    assert l == [
        ("Incoming transfer from M TEST (FR76...)", 150.0, "virement", True, "op:t1"),
        ("MAGASIN 0042", -84.5, "carte", True, "op:t2"),
        ("Achat de titres ACTION TEST", -20.0, "titres", False, "op:t3"),
        ("Frais (ACTION TEST)", -1.0, "frais", True, "op:t3:fee"),
        ("MARCHE", 3.5, "carte", True, "op:t4"),
        ("Interest payment", 0.22, "interets", True, "op:t5"),
        ("Impôt", -0.07, "frais", True, "op:t5:tax"),
    ]
    r = _importer(connecte, ap)
    assert r["ajoutees"] == 6                     # l'achat de titres reste decoche


def test_ligne_transformee_en_virement_reste_reconnue_au_prochain_import(connecte):
    compte = _compte(connecte, "Courtier", 0, "investissement")
    _importer(connecte, _apercu(connecte, DETAIL.encode(), compte, "operations.csv"))
    mid = executer("SELECT id FROM finance_mouvement WHERE cle_import='op:t1'")[0][0]
    connecte.post(f"/api/finance/mouvements/{mid}/virement", json={"compte_id": _defaut()})
    ap = _apercu(connecte, DETAIL.encode(), compte, "operations.csv")
    assert next(x for x in ap["lignes"] if x["cle"] == "op:t1")["statut"] == "doublon"
    assert _importer(connecte, ap, lignes=[dict(x, importer=True) for x in ap["lignes"]])["ajoutees"] == 1   # seul l'achat de titres
