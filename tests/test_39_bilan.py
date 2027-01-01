"""Lot 63 — bilan du mois (bilan.py) : sommeil, sport, repas, dépenses et ce qui a changé.
Tout est calculé par le code. Le bilan contient les finances : ni jeton, ni Navi, ni modèle n'y ont accès."""
import datetime
import glob
import json
import os
import re

import pytest

import alertes
import bilan
import navi
from conftest import client_jeton, compter, executer

JOUR = datetime.date(2026, 12, 25)
D = datetime.date
PARIS = navi.FUSEAU


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(navi, "_aujourd_hui", lambda: JOUR)


def nuit(jour, minutes=420, coucher="23:00", score=80, vfc=50, fc=48):
    h, m = map(int, coucher.split(":"))
    veille = jour if h < 12 else jour - datetime.timedelta(days=1)
    debut = datetime.datetime(veille.year, veille.month, veille.day, h, m, tzinfo=PARIS)
    executer("INSERT INTO montre_sommeil (date, debut, fin, duree_s, score) VALUES (%s,%s,%s,%s,%s)",
             (jour, debut, debut + datetime.timedelta(minutes=minutes), minutes * 60, score))
    executer("INSERT INTO montre_recharge (date, rmssd_ms, hr_avg) VALUES (%s,%s,%s)", (jour, vfc, fc))


def seance(jour, sport="course", km=10.0, minutes=60, type_="endurance", fc=140, d_plus=0, effort=None, forme=None, heure=18):
    r = {"distance_m": km * 1000, "duree_mouvement_s": minutes * 60, "d_plus": d_plus}
    if fc:
        r["hist_fc"] = {str(fc): minutes * 60}
    n = compter("fit_seance")
    executer("""INSERT INTO fit_seance (nom_fichier, sha256, sport, debut, resume, type_seance, version_calcul, ressenti_effort, ressenti_forme)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s,99,%s,%s)""",
             (f"b{n}.fit", f"b{n}", sport, datetime.datetime(jour.year, jour.month, jour.day, heure, tzinfo=PARIS), json.dumps(r), type_, effort, forme))


def repas(jour, kcal=2500, prot=120, depense=None):
    executer("INSERT INTO journal_alim (jour, nom, kcal, proteines, glucides, lipides) VALUES (%s,'Plat',%s,%s,300,80)", (jour, kcal, prot))
    if depense:
        executer("INSERT INTO montre_activite (date, kcal_total) VALUES (%s,%s)", (jour, depense))


def mouvement(jour, montant, categorie=None, type_="depense"):
    executer("INSERT INTO finance_mouvement (type, montant, categorie_id, libelle, date_op) VALUES (%s,%s,%s,'x',%s)", (type_, montant, categorie, jour))


def categorie(nom, budget=None):
    cid = executer("INSERT INTO finance_categorie (nom, couleur) VALUES (%s,'#123456') RETURNING id", (nom,))[0][0]
    if budget:
        executer("INSERT INTO finance_budget (categorie_id, montant) VALUES (%s,%s)", (cid, budget))
    return cid


def lire(c, mois=""):
    r = c.get("/api/bilan" + (f"?mois={mois}" if mois else ""))
    assert r.status_code == 200, r.text
    d = r.json()
    d["d"] = {x["cle"]: x for x in d["domaines"]}
    assert not [x["cle"] for x in d["domaines"] if x.get("erreur")]
    return d


def l(domaine, nom, cle="lignes"):
    return next((x for x in domaine[cle] if x["nom"] == nom), None)


# --- Périodes ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("premier,auj,attendu", [
    (D(2026, 11, 1), JOUR, (D(2026, 11, 30), D(2026, 10, 1), D(2026, 10, 31), False)),
    (D(2026, 12, 1), JOUR, (JOUR, D(2026, 11, 1), D(2026, 11, 25), True)),
    (D(2027, 3, 1), D(2027, 3, 30), (D(2027, 3, 30), D(2027, 2, 1), D(2027, 2, 28), True)),
    (D(2026, 11, 1), D(2026, 11, 30), (D(2026, 11, 30), D(2026, 10, 1), D(2026, 10, 31), True)),
    (D(2027, 1, 1), D(2027, 1, 9), (D(2027, 1, 9), D(2026, 12, 1), D(2026, 12, 9), True)),
])
def test_periodes_comparees(premier, auj, attendu):
    assert bilan.periodes(premier, auj)[1:] == attendu


def test_mois_ouvert_et_navigation(connecte, monkeypatch):
    mouvement(D(2026, 10, 20), 10)
    d = lire(connecte)
    assert (d["mois"], d["en_cours"], d["precedent"], d["suivant"]) == ("2026-12", True, "2026-11", None)
    assert d["periode"] == "Du 1er au 25 décembre" and d["compare"] == "aux mêmes jours de novembre"
    d = lire(connecte, "2026-10")
    assert (d["titre"], d["periode"], d["compare"], d["precedent"], d["suivant"]) == ("Octobre 2026", "Mois complet", "à septembre 2026", None, "2026-11")
    monkeypatch.setattr(navi, "_aujourd_hui", lambda: D(2027, 1, 3))
    assert lire(connecte)["mois"] == "2026-12", "les premiers jours : le mois qui vient de finir"


@pytest.mark.parametrize("mois", ["2027-01", "2026-13", "2026-1", "decembre", "2026-12-01"])
def test_mois_refuse(connecte, mois):
    assert connecte.get("/api/bilan", params={"mois": mois}).status_code == 400


def test_hub_vide(connecte):
    d = lire(connecte)
    assert d["changements"] == [] and d["precedent"] is None
    assert [x["resume"] for x in d["domaines"]] == ["Aucune nuit enregistrée", "Aucune séance", "Aucun repas noté", "Aucun mouvement"]


# --- Sommeil -------------------------------------------------------------------------------------------
def test_sommeil_moyennes_et_ecarts(connecte):
    for i in range(1, 11):
        nuit(D(2026, 12, i), 450, "22:30", score=0 if i == 1 else 85, vfc=60, fc=46)
        nuit(D(2026, 11, i), 420, "00:30", score=80, vfc=50, fc=48)
    nuit(D(2026, 11, 28), 100)                                    # après le 25 : hors de la période comparée
    nuit(D(2026, 12, 12), 450, "14:00", score=85, vfc=60, fc=46)  # sieste : hors des heures de coucher
    d = lire(connecte)
    s = d["d"]["sommeil"]
    assert s["resume"] == "11 nuits sur 25"
    x = l(s, "Durée moyenne")
    assert (x["valeur"], x["avant"], x["ecart"], x["change"]) == ("7h30", "7h00", "+30 min", True)
    assert l(s, "Score moyen")["valeur"] == "85/100", "un score à 0 n'est pas un score"
    x = l(s, "Coucher moyen")
    assert (x["valeur"], x["avant"], x["ecart"]) == ("22:30", "00:30", "2h00 plus tôt"), "de part et d'autre de minuit"
    assert l(s, "FC de la nuit")["ecart"] == "−2 bpm" and not l(s, "FC de la nuit")["change"], "sous le seuil"
    assert l(s, "VFC de la nuit")["ecart"] == "+10 ms"
    assert len([c for c in d["changements"] if c["domaine"] == "sommeil"]) == 2, "deux par domaine au plus"


def test_pas_de_comparaison_avec_trop_peu_de_nuits(connecte):
    for i in range(1, 11):
        nuit(D(2026, 12, i))
    nuit(D(2026, 11, 3), 200)
    s = lire(connecte)["d"]["sommeil"]
    assert l(s, "Durée moyenne")["avant"] is None and "au moins 5 nuits" in s["notes"][0]


# --- Sport ---------------------------------------------------------------------------------------------
def test_sport_trajets_a_part_et_natation_sans_fc(connecte):
    connecte.put("/api/sport/parametres", json={"fc_max": 190, "fc_repos": 50})
    seance(D(2026, 11, 1), km=8, minutes=50)
    seance(D(2026, 11, 30), km=30, minutes=180)                   # hors période comparée
    for i in (3, 10, 17, 24):
        seance(D(2026, 12, i), km=12, minutes=70, d_plus=100)
    seance(D(2026, 12, 5), "natation", 2, 45, "technique", fc=185)
    seance(D(2026, 12, 6), "velo", 4, 12, None)                   # trajet deviné
    seance(D(2026, 12, 31), km=5)                                 # dans le futur : pas comptée
    s = lire(connecte)["d"]["sport"]
    assert s["resume"] == "5 séances"
    assert (l(s, "Temps")["valeur"], l(s, "Temps")["avant"]) == ("5h25", "50 min")
    assert l(s, "Dénivelé")["valeur"] == "400 m"
    x = l(s, "Course", "sports")
    assert (x["valeur"], x["avant"], x["detail"], x["change"]) == ("48,0 km", "8,0 km", "4 séances, 4h40", True)
    assert l(s, "Natation", "sports")["valeur"] == "2,0 km" and not l(s, "Vélo", "sports")
    assert any(n.startswith("1 trajet à part : 4,0 km") for n in s["notes"])
    assert "course, 12,0 km, 1h10, le 3 décembre" in " ".join(s["notes"])
    charge = l(s, "Charge, trajets compris")["valeur"]
    executer("""UPDATE fit_seance SET resume = resume || '{"hist_fc": {"60": 2700}}' WHERE sport='natation'""")
    assert l(lire(connecte)["d"]["sport"], "Charge, trajets compris")["valeur"] == charge, "la FC de natation ne compte jamais"


def test_effort_compare_seulement_avec_assez_de_notes(connecte):
    for i in (2, 4, 6):
        seance(D(2026, 12, i), effort=7, forme=3)
        seance(D(2026, 11, i), effort=5 if i > 2 else None, forme=4)
    s = lire(connecte)["d"]["sport"]
    assert (l(s, "Effort ressenti")["valeur"], l(s, "Effort ressenti")["avant"]) == ("7,0/10", None)
    assert (l(s, "Forme après séance")["avant"], l(s, "Forme après séance")["ecart"]) == ("4,0/5", "−1,0")


def test_un_sport_arrete_reste_visible(connecte):
    for i in (1, 8, 15):
        seance(D(2026, 11, i), "velo", 40, 90)
    s = lire(connecte)["d"]["sport"]
    x = l(s, "Vélo", "sports")
    assert s["resume"] == "0 séance" and (x["valeur"], x["avant"], x["ecart"]) == ("0,0 km", "120,0 km", "−120,0 km")


def test_pas_de_total_compare_si_les_donnees_commencent_en_route(connecte):
    seance(D(2026, 11, 20))
    seance(D(2026, 12, 2))
    mouvement(D(2026, 11, 20), 100)
    mouvement(D(2026, 12, 2), 300)
    d = lire(connecte)
    assert l(d["d"]["sport"], "Séances")["avant"] is None and "commencent le 20 novembre 2026" in d["d"]["sport"]["notes"][0]
    assert l(d["d"]["finance"], "Dépenses")["avant"] is None and "commencent le 20 novembre 2026" in d["d"]["finance"]["notes"][0]
    assert d["changements"] == []


# --- Repas ---------------------------------------------------------------------------------------------
def test_repas_moyennes_des_jours_notes_sans_aujourd_hui(connecte):
    connecte.put("/api/nutrition/reglages", json={"poids": 70, "proteines_gkg": 1.8})
    for i in range(1, 7):
        repas(D(2026, 12, i), 2800, 130 if i < 5 else 100, depense=2600)
        repas(D(2026, 11, i), 2400, 120, depense=2600)
    repas(JOUR, 300, 10)                                          # journée en cours
    repas(D(2026, 11, 25), 9000)                                  # le même jour, le mois d'avant
    r = lire(connecte)["d"]["repas"]
    assert r["resume"] == "6 jours notés sur 24"
    x = l(r, "Calories par jour")
    assert (x["valeur"], x["avant"], x["ecart"]) == ("2\u202f800 kcal", "2\u202f400 kcal", "+400 kcal")
    x = l(r, "Mangé moins dépensé, par jour")
    assert (x["valeur"], x["avant"], x["ecart"]) == ("+200 kcal", "−200 kcal", "+400 kcal")
    assert any("126 g de protéines : atteinte 4 jours sur 6" in n for n in r["notes"])


# --- Dépenses ------------------------------------------------------------------------------------------
def test_depenses_categories_budget_et_virements(connecte):
    courses, loisirs, vieux = categorie("Courses bio", 300), categorie("Loisirs test"), categorie("Vieille")
    mouvement(D(2026, 11, 2), 200, courses)
    mouvement(D(2026, 11, 28), 999, courses)                      # après le 25
    mouvement(D(2026, 11, 5), 80, vieux)
    mouvement(D(2026, 11, 3), 1500, type_="revenu")
    mouvement(D(2026, 12, 2), 350.4, courses)
    mouvement(D(2026, 12, 3), 50, loisirs)
    mouvement(D(2026, 12, 4), 20)
    mouvement(D(2026, 12, 31), 700, loisirs)                      # à venir
    mouvement(D(2026, 12, 3), 1500, type_="revenu")
    a = executer("SELECT id FROM compte ORDER BY id LIMIT 1")[0][0]
    b = connecte.post("/api/finance/comptes", json={"nom": "Livret", "type": "epargne"}).json()["id"]
    connecte.post("/api/finance/virements", json={"de_compte_id": a, "vers_compte_id": b, "montant": 500, "date_op": "2026-12-05"})
    d = lire(connecte)
    f = d["d"]["finance"]
    assert (l(f, "Dépenses")["valeur"], l(f, "Dépenses")["avant"], l(f, "Dépenses")["ecart"]) == ("420 €", "280 €", "+140 €")
    assert l(f, "Reste")["valeur"] == "1\u202f080 €" and l(f, "Revenus")["ecart"] == "pareil"
    assert [c["nom"] for c in f["categories"]] == ["Courses bio", "Loisirs test", "Sans catégorie", "Vieille"]
    assert f["categories"][0]["depasse"] == "budget de 300 € dépassé" and f["categories"][1]["depasse"] is None
    assert f["categories"][3]["ecart"] == "−80 €"
    assert any("1 mouvement daté d'ici la fin du mois" in n for n in f["notes"])
    assert any(c["texte"].startswith("Dépenses « Courses bio » : 350 €, contre 200 €") for c in d["changements"])


def test_reste_negatif_et_budget_atteint_pas_depasse(connecte):
    c = categorie("Pile", 100)
    mouvement(D(2026, 11, 1), 100, c)
    mouvement(D(2026, 12, 1), 100, c)
    f = lire(connecte, "2026-11")["d"]["finance"]
    assert l(f, "Reste")["valeur"] == "−100 €" and f["categories"][0]["depasse"] is None


def test_mois_termine_tombe_comme_la_page_finance(connecte):
    for i, m in enumerate((12.34, 56.78, 90.12)):
        mouvement(D(2026, 11, 28 + i), m)
    f = lire(connecte, "2026-11")["d"]["finance"]
    total = connecte.get("/api/finance/mois?annee=2026&mois=11").json()["depenses_total"]
    assert l(f, "Dépenses")["valeur"] == f"{round(total)} €"


# --- Solidité et confidentialité -----------------------------------------------------------------------
def test_un_domaine_en_echec_ne_bloque_pas_les_autres(connecte, monkeypatch):
    mouvement(D(2026, 12, 2), 50)
    monkeypatch.setattr(bilan, "DOMAINES", (("sommeil", "Sommeil", lambda cur, p: cur.execute("SELECT * FROM absente")),) + bilan.DOMAINES[1:])
    d = connecte.get("/api/bilan").json()["domaines"]
    assert d[0]["erreur"] and d[3]["resume"] == "50 € dépensés"


@pytest.mark.parametrize("droits", ["lecture", "proposition", "ecriture", "kiosque", "navi", "notifications"])
def test_bilan_ferme_aux_jetons(jeton, droits):
    assert client_jeton(jeton(droits)[0]).get("/api/bilan").status_code == 403


def test_ni_navi_ni_un_modele_ne_lisent_le_bilan():
    dossier = os.path.dirname(os.path.abspath(bilan.__file__))
    for f in glob.glob(os.path.join(dossier, "*.py")):
        nom = os.path.basename(f)
        with open(f, encoding="utf-8") as fic:
            if nom not in ("bilan.py", "main.py"):
                assert not re.search(r"^\s*(import|from)\b.*\bbilan\b|/api/bilan(?!\"\))", fic.read(), re.M), nom


def test_la_page_ne_lit_rien_en_html():
    with open(os.path.join(os.path.dirname(os.path.abspath(alertes.__file__)), "static", "js", "bilan.js"), encoding="utf-8") as f:
        assert "innerHTML" not in f.read()


# --- Graphiques (lot 66) -------------------------------------------------------------------------------
def graphe(domaine, titre):
    return next((g for g in domaine["graphes"] if g["titre"] == titre), None)


def test_graphes_du_sommeil(connecte):
    for i in (1, 2, 4):
        nuit(D(2026, 12, i), 420 if i < 4 else 480)
        executer("UPDATE montre_sommeil SET deep_s=3600, light_s=14400, rem_s=7200 WHERE date=%s", (D(2026, 12, i),))
    nuit(D(2026, 12, 5), 440)                                     # sans phases : absente de la moyenne des phases
    s = lire(connecte)["d"]["sommeil"]
    g = graphe(s, "Durée de chaque nuit")
    assert len(g["colonnes"]) == 25 and g["colonnes"][2]["piles"] == [] and g["colonnes"][2]["texte"] == "rien d'enregistré"
    assert (g["colonnes"][0]["texte"], g["colonnes"][3]["piles"], g["moyenne"][1]) == ("7h00", [["sommeil", 480 * 60]], "moyenne 7h20")
    assert g["max"] >= 480 * 60 and g["axe"][-1] == [28800, "8 h"]
    g = graphe(s, "Phases d'une nuit moyenne")
    assert g["centre"] == "7h00"
    assert [(p["nom"], p["texte"], p["pourcent"]) for p in g["parts"]] == [("Profond", "1h00", "14 %"), ("Léger", "4h00", "57 %"), ("Paradoxal", "2h00", "29 %")]


def test_graphes_du_sport(connecte):
    seance(D(2026, 12, 3), minutes=60)
    seance(D(2026, 12, 6), "natation", 2, 60)
    seance(D(2026, 12, 7), "velo", 40, 120, "endurance")
    s = lire(connecte)["d"]["sport"]
    g = graphe(s, "Temps par sport")
    assert g["centre"] == "4h00" and {p["cle"]: p["pourcent"] for p in g["parts"]} == {"course": "25 %", "velo": "50 %", "natation": "25 %"}
    g = graphe(s, "Temps par semaine")
    assert [c["nom"] for c in g["colonnes"]] == ["1–6", "7–13", "14–20", "21–25"], "du lundi au dimanche, dans le mois"
    assert g["colonnes"][0]["piles"] == [["course", 3600], ["natation", 3600]] and g["colonnes"][2]["piles"] == []
    assert g["colonnes"][0]["titre"] == "Du 1er décembre au 6 décembre"


def test_graphes_des_repas(connecte):
    for i in range(1, 5):
        repas(D(2026, 12, i), 2000 + i * 100, prot=120)           # 300 g de glucides, 80 g de lipides
    r = lire(connecte)["d"]["repas"]
    g = graphe(r, "D'où viennent tes calories")
    assert g["parts"][0]["texte"] == "120 g par jour"
    assert [p["pourcent"] for p in g["parts"]] == ["20 %", "50 %", "30 %"], "4, 4 et 9 calories par gramme"
    g = graphe(r, "Calories de chaque jour")
    assert (len(g["colonnes"]), g["moyenne"][0]) == (24, 2250), "arrêté à hier"


def test_graphes_des_depenses(connecte):
    for i in range(1, 9):
        mouvement(D(2026, 12, i), i * 10, categorie(f"Cat {i}"))
    mouvement(D(2026, 11, 2), 100)
    mouvement(D(2026, 11, 28), 500)
    f = lire(connecte)["d"]["finance"]
    g = graphe(f, "Dépenses par catégorie")
    assert len(g["parts"]) == bilan.MAX_PARTS and sum(p["v"] for p in g["parts"]) == 360
    assert g["parts"][0]["couleur"] == "#123456" and g["parts"][-1]["nom"] == "3 autres catégories" and g["parts"][-1]["v"] == 60
    assert round(sum(p["part"] for p in g["parts"]), 2) == 1
    g = graphe(f, "Dépenses au fil du mois")
    assert len(g["ici"]) == 25 and g["ici"][-1][0] == 360 and g["jours"] == 31
    assert len(g["avant"]) == 30 and (g["avant"][24][0], g["avant"][-1][0]) == (100, 600), "le mois d'avant en entier"


def test_pas_de_graphe_sans_donnees(connecte):
    assert [d.get("graphes", []) for d in lire(connecte)["domaines"]] == [[]] * 4
    nuit(D(2026, 12, 1))
    assert lire(connecte)["d"]["sommeil"]["graphes"] == [], "une seule nuit ne fait pas un graphique"


@pytest.mark.parametrize("maxi", [1, 90, 3600, 30000, 40000, 10 ** 6])
def test_reperes_du_graphe(maxi):
    a = bilan._axe(maxi, "nb", (100, 1000, 5000))
    assert a["max"] == maxi and len(a["axe"]) <= 4 and all(0 < v <= maxi for v, _ in a["axe"])


def test_chaque_couleur_du_serveur_existe_dans_le_style():
    dossier = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")
    css = open(os.path.join(dossier, "css", "bilan.css"), encoding="utf-8").read()
    for cle in ("sommeil", "profond", "leger", "rem", "repas", "mac-p", "mac-g", "mac-l", "divers") + bilan.SPORTS:
        assert f"--bl-{cle}:" in css, cle
