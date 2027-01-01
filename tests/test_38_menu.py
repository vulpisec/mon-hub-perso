"""Lot 62 — menu de la semaine (menu.py) et note nutrition du coffre (nutrition_notes.py).
Le code compose et calcule tout ; Navi choisit seulement parmi les recettes permises ; l'utilisateur a le dernier mot."""
import datetime
import io
import json
import os

import pytest

import alertes
import debrief
import menu
import navi
import navi_agent
import navi_pause
import navi_prise
import nutrition
import nutrition_notes
import obsidian
import recap
import resume
from conftest import compter, executer

AUJ = datetime.date.today()
LUNDI = AUJ - datetime.timedelta(days=AUJ.weekday()) + datetime.timedelta(days=7)       # semaine prochaine : entiere
J = lambda n: LUNDI + datetime.timedelta(days=n)


@pytest.fixture(autouse=True)
def memoire(monkeypatch):
    menu._navi.update(lundi=None, etat=None, message=None)
    menu._idees.update(etat=None, message=None, idees=[])


def recette(nom, *ings, portions=1, repas=None):
    """ings : (nom, grammes, kcal, proteines, glucides, lipides pour 100 g)."""
    rid = executer("INSERT INTO recette (nom, portions, menu_repas) VALUES (%s,%s,%s) RETURNING id", (nom, portions, repas))[0][0]
    for i in ings or [("Riz", 100, 350, 7, 78, 1), ("Poulet", 150, 120, 23, 0, 3)]:
        i = tuple(i) + (None,) * (6 - len(i))
        executer("INSERT INTO recette_ingredient (recette_id, nom, grammes, kcal, proteines, glucides, lipides) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                 (rid, *i), lire=False)
    return rid


def frigo(nom, q, unite="g", perime=None, poids=None, kcal=None):
    return executer("INSERT INTO stock (nom, quantite, unite, date_peremption, poids_unite_g, kcal) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                    (nom, q, unite, perime, poids, kcal))[0][0]


def note(texte):
    d = os.path.join(obsidian.COFFRE, "Nutrition")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "Nutrition - Préférences.md"), "w", encoding="utf-8") as f:
        f.write(texte)


def sept(prefixe="Plat"):
    return [recette(f"{prefixe} {k}", (f"Ingrédient {k}", 200, 200, 15, 20, 5)) for k in range(7)]


def composer(c, lundi=LUNDI, navi_=False):
    r = c.post("/api/menu/composer", json={"lundi": lundi.isoformat(), "navi": navi_})
    assert r.status_code == 200, r.text
    return r.json()


def cases(e):
    return {(j["jour"], r["repas"]): r for j in e["jours"] for r in j["repas"]}


def poser(c, jour, repas, **k):
    return c.put("/api/menu/repas", json={"jour": jour.isoformat(), "repas": repas, **k})


def courses():
    return {n: (float(q), s) for n, q, s in executer("SELECT nom, quantite, source FROM courses_article WHERE quantite IS NOT NULL")}


# --- Composer ------------------------------------------------------------------------------------------
def test_menu_complet_varie_avec_des_restes(connecte):
    sept()
    e = composer(connecte)
    c = cases(e)
    assert len(c) == 14 and all(x["nom"] for x in c.values())
    for j in e["jours"]:
        assert len({r["nom"] for r in j["repas"]}) == 2, "jamais deux fois le même plat le même jour"
    par_plat = {}
    for (jour, _), x in c.items():
        par_plat.setdefault(x["nom"], []).append(datetime.date.fromisoformat(jour))
    assert max(len(v) for v in par_plat.values()) <= 4
    restes = [(datetime.date.fromisoformat(j), x) for (j, _), x in c.items() if any(r.startswith("restes de") for r in x["raisons"])]
    assert len(restes) >= 5, "un plat cuisiné sert à deux repas"


def test_sans_recette_ou_trop_peu_les_cases_restent_vides(connecte):
    assert not any(x["nom"] for x in cases(composer(connecte)).values())
    recette("Seul plat")
    assert sum(1 for x in cases(composer(connecte)).values() if x["nom"]) == 4, "pas quatorze fois le même plat"


def test_ce_qui_perime_passe_devant(connecte):
    sept()
    presse = recette("Gratin de courgettes", ("Courgette, crue", 200, 17, 1, 2, 0), ("Crème", 50, 300, 2, 3, 30))
    frigo("Courgettes", 600, perime=J(1))
    e = composer(connecte)
    premier = cases(e)[(J(0).isoformat(), "dejeuner")]
    assert premier["recette_id"] == presse and any("finit courgettes" in r for r in premier["raisons"])


def test_produit_perime_avant_le_repas_ne_compte_pas(connecte):
    rid = recette("Poisson", ("Cabillaud", 200, 80, 18, 0, 1))
    frigo("Cabillaud", 200, perime=J(1))
    poser(connecte, J(3), "diner", recette_id=rid, portions=1)
    connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    assert courses() == {"Cabillaud": (200, "menu")}


def test_portions_selon_l_objectif_du_jour_et_les_seances_prevues(connecte, monkeypatch):
    connecte.put("/api/nutrition/reglages", json={"poids": 70, "base_manuelle": 2000, "but": "prise"})
    monkeypatch.setattr(nutrition, "seances_prevues", lambda j: [{"titre": "Vélo 3h", "heure": "10:00", "sport": "velo", "minutes": 180, "duree_lue": True}]
                        if j == J(5) else [])
    for k in range(7):
        recette(f"Plat {k}", (f"Base {k}", 200, 200, 10, 25, 5))              # 400 kcal la portion
    e = composer(connecte)
    lundi, samedi = e["jours"][0], e["jours"][5]
    assert lundi["objectif_kcal"] == connecte.get("/api/nutrition/jour", params={"jour": J(0).isoformat()}).json()["objectif"]["kcal"] and samedi["objectif_kcal"] > 3500 and samedi["charge"] == "Intense"
    assert lundi["repas"][0]["portions"] == 2 and samedi["repas"][0]["portions"] == 3      # 35 % : 788 et 1365 kcal
    assert lundi["repas"][0]["kcal"] == 800 and lundi["prevu_kcal"] == 1600


def test_objectif_d_un_jour_lointain_utilise_la_depense_connue(connecte):
    for k in range(1, 11):
        executer("INSERT INTO montre_activite (date, kcal_total) VALUES (%s, 2400)", (AUJ - datetime.timedelta(days=k),), lire=False)
    e = connecte.get("/api/menu", params={"lundi": (LUNDI + datetime.timedelta(days=7)).isoformat()}).json()
    assert [j["objectif_kcal"] for j in e["jours"]] == [2400] * 7


def test_recette_sans_valeurs_reste_a_une_portion(connecte):
    connecte.put("/api/nutrition/reglages", json={"base_manuelle": 2000})
    recette("Mystère", ("Truc", 100))
    x = cases(composer(connecte))[(J(0).isoformat(), "dejeuner")]
    assert x["portions"] == 1 and x["kcal"] is None and any("calories incomplètes" in r for r in x["raisons"])


def test_repas_permis_par_recette(connecte):
    porridge, dessert = recette("Porridge", repas="petit_dej"), recette("Gâteau")
    assert connecte.put(f"/api/menu/recettes/{dessert}", json={"repas": []}).json() == {"repas": []}
    connecte.put("/api/menu/reglages", json={"repas": ["petit_dej", "diner"]})
    c = cases(composer(connecte))
    assert {x["recette_id"] for (_, r), x in c.items() if r == "petit_dej"} <= {porridge, None}
    assert all(x["recette_id"] is None for (_, r), x in c.items() if r == "diner")
    assert connecte.put(f"/api/menu/recettes/{dessert}", json={"repas": ["brunch"]}).status_code == 400
    assert connecte.put("/api/menu/recettes/999", json={"repas": []}).status_code == 404


# --- l'utilisateur garde la main ---------------------------------------------------------------------------------
def test_recomposer_ne_touche_pas_a_ses_choix(connecte):
    ids = sept()
    composer(connecte)
    assert poser(connecte, J(2), "diner", recette_id=ids[6], portions=1.5).status_code == 200
    assert poser(connecte, J(4), "diner", titre="Restaurant").status_code == 200
    avant = cases(connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json())
    garde = next(k for k, x in avant.items() if x["source"] == "hub")
    poser(connecte, datetime.date.fromisoformat(garde[0]), garde[1], verrouille=True)
    apres = cases(composer(connecte))
    assert apres[(J(2).isoformat(), "diner")]["recette_id"] == ids[6] and apres[(J(2).isoformat(), "diner")]["portions"] == 1.5
    assert apres[(J(4).isoformat(), "diner")]["nom"] == "Restaurant" and apres[(J(4).isoformat(), "diner")]["libre"]
    assert apres[garde]["nom"] == avant[garde]["nom"] and apres[garde]["verrouille"]
    assert any(avant[k]["nom"] != apres[k]["nom"] for k in avant), "recomposer propose autre chose"


def test_vider_puis_liberer(connecte):
    ids = sept()
    poser(connecte, J(0), "diner", recette_id=ids[0])
    poser(connecte, J(0), "diner", vide=True)
    assert cases(connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json())[(J(0).isoformat(), "diner")]["nom"] is None
    poser(connecte, J(0), "diner", recette_id=ids[0])
    poser(connecte, J(0), "diner", verrouille=False)
    assert cases(connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json())[(J(0).isoformat(), "diner")]["source"] == "hub"


@pytest.mark.parametrize("corps", [{"repas": "brunch", "titre": "x"}, {"repas": "diner"}, {"repas": "diner", "titre": "x", "portions": 50},
                                   {"repas": "diner", "titre": "x", "jour": "2020-01-01"}, {"repas": "diner", "titre": "x", "jour": "bla"}])
def test_changements_refuses(connecte, corps):
    assert connecte.put("/api/menu/repas", json={"jour": J(0).isoformat(), **corps}).status_code == 400
    assert compter("menu_repas") == 0


def test_choix_proposes_les_meilleurs_d_abord(connecte):
    sept()
    bon = recette("Curry", ("Lentilles", 200, 330, 24, 50, 2))
    frigo("Lentilles", 1, "kg")
    l = connecte.get("/api/menu/choix", params={"jour": J(0).isoformat(), "repas": "diner"}).json()["choix"]
    assert len(l) == 8 and l[0]["id"] == bon and "tout est au frigo" in l[0]["raisons"]


# --- Courses -----------------------------------------------------------------------------------------------
def test_valider_remplit_les_courses_moins_le_frigo_et_la_liste(connecte):
    rid = recette("Riz poulet", ("Riz blanc", 200, 350), ("Poulet, filet", 300, 120), ("Oeufs", 120, 140), ("Sel", 5, 0), portions=2)
    poser(connecte, J(0), "diner", recette_id=rid, portions=1)
    poser(connecte, J(1), "diner", recette_id=rid, portions=1)
    frigo("Riz blanc", 0.05, "kg")
    frigo("Oeuf", 1, "unité", poids=60)
    connecte.post("/api/courses", json={"nom": "Poulet", "quantite": 100, "unite": "g"})
    r = connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    assert r.status_code == 200 and r.json()["menu"]["courses"]["a_jour"] is True
    lignes = executer("SELECT nom, quantite, source FROM courses_article ORDER BY id")
    assert [(n, float(q), s) for n, q, s in lignes] == [("Poulet", 100, "manuel"), ("Riz blanc", 150, "menu"), ("Poulet", 200, "menu"),
                                                        ("Oeufs", 60, "menu")], "le sel est toujours à la maison"


def test_valider_deux_fois_ne_double_rien_et_suit_les_changements(connecte):
    a, b = recette("A", ("Riz", 100, 350)), recette("B", ("Pâtes", 100, 350))
    poser(connecte, J(0), "diner", recette_id=a, portions=1)
    poser(connecte, J(1), "diner", recette_id=b, portions=1)
    for _ in range(2):
        connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    assert courses() == {"Riz": (100, "menu"), "Pâtes": (100, "menu")} and compter("courses_article") == 2
    poser(connecte, J(1), "diner", recette_id=a, portions=2)
    assert connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json()["courses"]["a_jour"] is False
    r = connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()}).json()
    assert (r["ajoutes"], r["retires"], r["modifies"]) == (0, 1, 1) and courses() == {"Riz": (300, "menu")}
    assert compter("corbeille") == 1, "l'article retiré passe par la corbeille"


def test_restes_d_un_plat_cuisine_avant_la_peremption(connecte):
    """Cuisine lundi en une fois : les courgettes qui periment lundi servent aussi aux restes de mardi."""
    rid = recette("Gratin", ("Courgette", 200, 17))
    frigo("Courgettes", 400, perime=J(0))
    poser(connecte, J(0), "diner", recette_id=rid, portions=1)
    poser(connecte, J(1), "dejeuner", recette_id=rid, portions=1)
    e = connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json()
    assert e["courses"]["articles"] == [] and e["a_finir"] == []
    assert "restes de lundi" in cases(e)[(J(1).isoformat(), "dejeuner")]["raisons"]


def test_article_deja_pris_au_magasin_n_est_pas_redemande(connecte):
    poser(connecte, J(0), "diner", recette_id=recette("A", ("Riz", 100, 350)), portions=1)
    connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    connecte.patch(f"/api/courses/{executer('SELECT id FROM courses_article')[0][0]}", json={"coche": True})
    connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    assert compter("courses_article") == 1


def test_deux_semaines_validees_partagent_le_frigo(connecte):
    rid = recette("A", ("Riz", 100, 350))
    frigo("Riz", 100)
    suivante = LUNDI + datetime.timedelta(days=7)
    poser(connecte, J(0), "diner", recette_id=rid, portions=1)
    poser(connecte, suivante, "diner", recette_id=rid, portions=1)
    connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    assert courses() == {}
    connecte.post("/api/menu/valider", json={"lundi": suivante.isoformat()})
    assert courses() == {"Riz": (100, "menu")}
    connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()})
    assert courses() == {"Riz": (100, "menu")}, "revalider la première semaine garde les courses de la seconde"


def test_menu_vide_non_valide(connecte):
    assert connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()}).status_code == 400
    assert connecte.post("/api/menu/composer", json={"lundi": "2020-01-06"}).status_code == 400


# --- C'est mangé --------------------------------------------------------------------------------------------
def test_mange_retire_du_frigo_et_note_au_bon_jour_une_seule_fois(connecte):
    rid = recette("Omelette", ("Oeufs", 120, 140, 12, 1, 10))
    frigo("Oeufs", 6, "unité", poids=60)
    poser(connecte, AUJ, "diner", recette_id=rid, portions=1.5)
    corps = {"jour": AUJ.isoformat(), "repas": "diner"}
    assert connecte.post("/api/menu/mange", json=corps).status_code == 200
    assert connecte.post("/api/menu/mange", json=corps).status_code == 409
    assert float(executer("SELECT quantite FROM stock")[0][0]) == 3, "180 g = 3 œufs de 60 g"
    assert [(j, float(k)) for j, k in executer("SELECT jour, kcal FROM journal_alim")] == [(AUJ, 252.0)]
    assert poser(connecte, AUJ, "diner", vide=True).status_code == 409
    assert connecte.post("/api/menu/mange", json={"jour": J(0).isoformat(), "repas": "diner"}).status_code == 400


def test_mange_hier_va_au_journal_d_hier(connecte):
    hier = AUJ - datetime.timedelta(days=1)
    executer("INSERT INTO menu_repas (jour, repas, recette_id) VALUES (%s,'diner',%s)", (hier, recette("A")), lire=False)
    assert connecte.post("/api/menu/mange", json={"jour": hier.isoformat(), "repas": "diner"}).status_code == 200
    assert executer("SELECT jour FROM journal_alim") == [(hier,)]


def test_echec_en_cuisinant_ne_marque_pas_le_repas(connecte, monkeypatch):
    poser(connecte, AUJ, "diner", recette_id=recette("A"))

    def casse(*a, **k):
        raise menu.HTTPException(400, "non")
    monkeypatch.setattr(menu.cuisine_auto, "recette_cuisinee", casse)
    assert connecte.post("/api/menu/mange", json={"jour": AUJ.isoformat(), "repas": "diner"}).status_code == 400
    assert executer("SELECT mange_le FROM menu_repas") == [(None,)]


def test_recette_supprimee_vide_la_case(connecte):
    rid = recette("A")
    poser(connecte, J(0), "diner", recette_id=rid)
    connecte.delete(f"/api/recettes/{rid}")
    assert cases(connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json())[(J(0).isoformat(), "diner")]["nom"] is None


# --- Note nutrition ---------------------------------------------------------------------------------------
def test_note_creee_une_fois_jamais_remplacee(connecte):
    connecte.get("/api/menu")
    chemin = os.path.join(obsidian.COFFRE, "Nutrition", "Nutrition - Préférences.md")
    with open(chemin, encoding="utf-8") as f:
        assert f.read() == nutrition_notes.MODELE
    note("## Je ne mange pas\n- céleri\n")
    p = connecte.get("/api/menu").json()["preferences"]
    assert p["refuse"] == ["céleri"] and p["maison"] == [] and p["erreur"] is None


def test_exemples_en_commentaire_ignores():
    p = nutrition_notes.lire()
    assert p["refuse"] == [] and p["aime"] == [] and p["maison"] == ["sel", "poivre", "huile d'olive"]


@pytest.mark.parametrize("lignes,attendu", [
    (["pas de porc, ni céleri (allergie)"], ["porc", "céleri"]), (["Arachides : allergie"], ["Arachides"]),
    (["les fruits de mer"], ["fruits de mer"]), (["aucun lait de vache"], ["lait de vache"])])
def test_refus_ecrits_librement(lignes, attendu):
    assert nutrition_notes.aliments(lignes) == attendu


def test_mot_entier_seulement():
    assert nutrition_notes.contient("Ail, cru", "ail") and nutrition_notes.contient("Céleris-raves", "céleri")
    assert not nutrition_notes.contient("Ailes de poulet", "ail") and not nutrition_notes.contient("Portion", "porc")


def test_refus_jamais_propose_ni_dans_les_ingredients(connecte):
    note("## Je ne mange pas\n- pas de porc\n## J’aime\n- saumon\n")
    sept()
    porc, saumon = recette("Rôti du dimanche", ("Porc, échine, crue", 200, 200)), recette("Pavé", ("Saumon, cru", 150, 200, 20, 0, 13))
    c = cases(composer(connecte))
    assert porc not in {x["recette_id"] for x in c.values()} and saumon in {x["recette_id"] for x in c.values()}
    assert porc not in {x["id"] for x in connecte.get("/api/menu/choix", params={"jour": J(0).isoformat(), "repas": "diner"}).json()["choix"]}


def test_note_illisible_c_est_dit(connecte, monkeypatch):
    monkeypatch.setattr(nutrition_notes, "_contenu", lambda: (_ for _ in ()).throw(OSError("disque")))
    assert "ne sont pas pris en compte" in connecte.get("/api/menu").json()["preferences"]["erreur"]


# --- Navi compose ------------------------------------------------------------------------------------------
class Ollama:
    """Faux Ollama : garde la question, rend une reponse fixee."""

    def __init__(self, monkeypatch, reponse):
        self.reponse, self.corps = reponse, None
        monkeypatch.setattr(navi, "_ollama", self.appel)

    def appel(self, base, chemin, corps=None, delai=0):
        if chemin == "/api/version":
            return io.BytesIO(b"{}")
        self.corps = corps
        t = self.reponse(corps) if callable(self.reponse) else self.reponse
        return io.BytesIO(json.dumps({"message": {"content": t if isinstance(t, str) else json.dumps(t)}}).encode())


def passage(monkeypatch, reponse, lundi=LUNDI):
    o = Ollama(monkeypatch, reponse)
    choix = menu.composer(lundi)
    menu._navi.update(lundi=lundi, etat="en_cours")
    menu.faire_composer_navi(lundi, choix)
    return o, choix


def test_navi_change_un_repas_et_le_code_calcule_les_portions(connecte, monkeypatch):
    connecte.put("/api/nutrition/reglages", json={"base_manuelle": 2000})
    ids = sept()
    o, choix = passage(monkeypatch, lambda c: {"choix": [{"case": "C1", "recette": ids[6], "portions": 99}], "mot": "Fresh food first."})
    e = connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json()
    x = cases(e)[(J(0).isoformat(), "dejeuner")]
    assert choix[(J(0), "dejeuner")] != ids[6] and x["recette_id"] == ids[6] and x["source"] == "navi" and x["portions"] == 2
    assert e["mot"] == "Fresh food first." and e["navi"] == {"etat": "fait", "message": "Navi a changé 1 repas."}
    assert o.corps["format"]["properties"]["choix"]["items"]["properties"]["recette"]["enum"] == sorted(ids)
    assert len(o.corps["messages"][1]["content"]) < 6000, "la question tient dans le contexte du 8B"


def test_choix_impossibles_de_navi_ignores(connecte, monkeypatch):
    note("## Je ne mange pas\n- porc\n")
    ids = sept()
    porc = recette("Rôti", ("Porc", 200, 200))
    soir = {}

    def reponse(corps):
        soir["id"] = {(x["jour"], x["repas"]): x["recette_id"] for x in [dict(zip(("jour", "repas", "recette_id"), l)) for l in
                      executer("SELECT jour, repas, recette_id FROM menu_repas")]}[(J(0), "diner")]
        return {"choix": [{"case": "C1", "recette": porc}, {"case": "C99", "recette": ids[0]}, {"case": "C3", "recette": 12345}, "bla",
                          {"case": "C1", "recette": soir["id"]}], "mot": "Eat 3000 kcal."}
    _, choix = passage(monkeypatch, reponse)
    lus = {(j, r): i for j, r, i in executer("SELECT jour, repas, recette_id FROM menu_repas WHERE recette_id IS NOT NULL")}
    assert lus == choix and executer("SELECT mot FROM menu_semaine") == [(None,)], "aucun nombre écrit par le modèle"


def test_navi_ne_repete_pas_un_plat_au_dela_du_plafond(connecte, monkeypatch):
    ids = sept()
    passage(monkeypatch, {"choix": [{"case": f"C{k}", "recette": ids[0]} for k in range(1, 15)], "mot": ""})
    assert compter("menu_repas", "recette_id=%s", (ids[0],)) <= 4
    assert executer("SELECT max(n) FROM (SELECT count(*) n FROM menu_repas GROUP BY jour, recette_id) x") == [(1,)]


def test_choix_notes_fait_pendant_que_navi_reflechit(connecte, monkeypatch):
    ids = sept()

    def reponse(_):
        poser(connecte, J(0), "dejeuner", titre="Restaurant")
        return {"choix": [{"case": "C1", "recette": ids[6]}], "mot": ""}
    passage(monkeypatch, reponse)
    assert cases(connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json())[(J(0).isoformat(), "dejeuner")]["nom"] == "Restaurant"


@pytest.mark.parametrize("reponse", ["pas du json", "[1, 2]", '{"choix": 3}', "{"])
def test_reponse_illisible_le_menu_du_hub_reste(connecte, monkeypatch, reponse):
    sept()
    _, choix = passage(monkeypatch, reponse)
    assert {(j, r): i for j, r, i in executer("SELECT jour, repas, recette_id FROM menu_repas WHERE recette_id IS NOT NULL")} == choix
    assert menu._navi["etat"] in ("absente", "fait") and menu._navi["message"]


def test_pc_eteint_le_menu_est_la_tout_de_suite(connecte, monkeypatch):
    sept()
    fils = []
    monkeypatch.setattr(menu.threading, "Thread", lambda target, args, daemon: fils.append((target, args)) or type("T", (), {"start": lambda s: None})())
    e = composer(connecte, navi_=True)
    assert e["navi"]["etat"] == "en_cours" and all(x["nom"] for x in cases(e).values())
    assert connecte.post("/api/menu/composer", json={"lundi": LUNDI.isoformat()}).status_code == 409
    assert connecte.post("/api/menu/valider", json={"lundi": LUNDI.isoformat()}).status_code == 409
    fils[0][0](*fils[0][1])                                       # Ollama est injoignable dans les tests
    e = connecte.get("/api/menu", params={"lundi": LUNDI.isoformat()}).json()
    assert e["navi"]["etat"] == "absente" and "en place" in e["navi"]["message"] and all(x["nom"] for x in cases(e).values())


def test_regles_de_la_note_jamais_en_ligne_si_notes_ferme(connecte, monkeypatch):
    note("## Mes règles\n- SECRET rien de long en semaine\n## Je ne mange pas\n- porc\n")
    sept()
    choix = menu.composer(LUNDI)
    assert "SECRET" in menu._question(LUNDI, choix)[0]
    monkeypatch.setattr(navi_agent, "reglages", lambda: {"moteur": "agent", "fournisseur": "anthropic", "secours": True})
    assert "SECRET" not in menu._question(LUNDI, choix)[0]
    monkeypatch.setattr(navi_prise, "ouvert", lambda r, d: d != "cuisine")
    envoyes = []
    monkeypatch.setattr(navi_agent, "ecrire_seule", lambda *a: envoyes.append(a))
    with pytest.raises(menu.PasDeNavi):
        menu._demander("x", "y", {})
    assert envoyes == [], "cuisine fermée : rien ne part"


# --- Idees -----------------------------------------------------------------------------------------------------
@pytest.fixture
def ciqual():
    for code, nom, kcal in ((1, "Riz blanc, cuit", 130), (2, "Riz blanc, cru", 350), (3, "Courgette, pulpe et peau, crue", 17),
                            (4, "Courgette, cuite", 20), (5, "Porc, échine, crue", 200), (6, "Lentille verte, sèche", 330)):
        executer("INSERT INTO ciqual (alim_code, nom, nom_normalise, kcal, proteines, glucides, lipides) VALUES (%s,%s,%s,%s,10,20,5)",
                 (code, nom, menu.cuisine._normaliser(nom), kcal), lire=False)


def idee(nom, *ings, portions=2):
    return {"nom": nom, "portions": portions, "preparation": "Cuire.", "ingredients": [{"nom": n, "grammes": g} for n, g in ings]}


def test_idees_valeurs_du_hub_et_mauvaises_ecartees(connecte, monkeypatch, ciqual):
    note("## Je ne mange pas\n- porc\n")
    o = Ollama(monkeypatch, {"recettes": [
        idee("Riz aux courgettes", ("riz blanc cru", 200), ("courgettes", 300)),
        idee("Riz au porc", ("riz", 200), ("porc", 200)),
        idee("Riz géant", ("riz", 9000), ("courgette", 10)),
        idee("Riz mystère", ("riz", 200), ("xylobate", 10), ("zorglub", 10))]})
    menu.chercher_idees("un truc chaud")
    d = connecte.get("/api/menu/idees").json()
    assert [i["nom"] for i in d["idees"]] == ["Riz aux courgettes"] and "3 idée(s) écartée(s)" in d["message"]
    i = d["idees"][0]
    assert [x["nom"] for x in i["ingredients"]] == ["Riz blanc, cru", "Courgette, pulpe et peau, crue"] and i["par_portion"]["kcal"] == 376
    assert "un truc chaud" in o.corps["messages"][1]["content"] and "porc" in o.corps["messages"][1]["content"]
    assert compter("recette") == 0, "rien n'est gardé sans l'utilisateur"
    assert connecte.post("/api/recettes", json=i).status_code == 200


def test_idees_sans_navi(connecte):
    menu.chercher_idees()
    d = connecte.get("/api/menu/idees").json()
    assert d["etat"] == "absente" and "injoignable" in d["message"]


# --- Navi en conversation -----------------------------------------------------------------------------------------
def test_outils_du_menu_proposes_au_bon_sujet():
    noms = lambda t: set(navi.outils_pour(t)[1])
    assert {"menu", "changer_menu"} <= noms("What's on the menu this week?") and "menu" not in noms("How did I sleep?")
    assert "proposer_preference_repas" in noms("I don't eat celery")


def test_navi_propose_un_plat_et_l_utilisateur_accepte(connecte):
    rid = recette("Chili sin carne")
    ctx = {**navi._contexte_ecriture(), "exterieur": True, "sources": ["x"]}
    r = json.loads(navi._executer("changer_menu", {"jour": J(1).isoformat(), "repas": "dinner", "recette": "chili"}, ctx))
    assert "proposé" in r["resultat"] and compter("menu_repas") == 0
    pid = executer("SELECT id FROM proposition")[0][0]
    assert connecte.post(f"/api/propositions/{pid}/accepter").json()["ok"] is True
    assert executer("SELECT jour, repas, recette_id, source FROM menu_repas") == [(J(1), "diner", rid, "moi")]


@pytest.mark.parametrize("args", [{"jour": "plus tard", "repas": "dinner", "recette": "A"}, {"repas": "brunch", "recette": "A"}, {"recette": "Inconnue"},
                                  {"recette": "Rôti"}, {"recette": ""}])
def test_propositions_de_menu_refusees(args):
    note("## Je ne mange pas\n- porc\n")
    recette("A")
    recette("Rôti", ("Porc", 200, 200))
    r = json.loads(navi._executer("changer_menu", {"jour": J(1).isoformat(), "repas": "dinner", **args}, navi._contexte_ecriture()))
    assert r.get("erreur") and compter("proposition") == 0


def test_preference_toujours_proposee_puis_ajoutee_sans_double(connecte):
    note("# Ma note\nMon texte à moi.\n\n## Je ne mange pas\n- porc\n\n## J'aime\n- riz\n")
    ctx = navi._contexte_ecriture()
    for texte in ("céleri", "Porcs"):
        navi._executer("proposer_preference_repas", {"genre": "refuse", "texte": texte}, ctx)
    assert nutrition_notes.lire()["refuse"] == ["porc"], "rien d'écrit avant l'accord de l'utilisateur"
    for (pid,) in executer("SELECT id FROM proposition ORDER BY id"):
        assert connecte.post(f"/api/propositions/{pid}/accepter").json()["ok"] is True
    p = nutrition_notes.lire()
    assert p["refuse"] == ["porc", "céleri"] and p["aime"] == ["riz"]
    with open(os.path.join(obsidian.COFFRE, p["chemin"]), encoding="utf-8") as f:
        assert "Mon texte à moi." in f.read()


def test_outil_menu_sans_le_texte_de_la_note(connecte):
    note("## Mes règles\n- SECRET\n")
    sept()
    composer(connecte)
    t = navi._executer("menu", {"semaine": "next"})
    d = json.loads(t)
    assert len(d["menu"]) == 7 and "brouillon" in d["etat"] and "SECRET" not in t and len(t) < navi.RESULTAT_OUTIL_MAX
    assert "menu" in navi.OUTILS_EXTERIEURS


# --- Accueil, recap, preparation automatique -----------------------------------------------------------------------
def test_menu_du_jour_dans_le_resume_et_le_recap(connecte):
    poser(connecte, AUJ, "diner", recette_id=recette("Dahl"))
    assert [(x["libelle"], x["nom"]) for x in resume.resume_jour()["menu"]] == [("Dîner", "Dahl")]
    assert "🍽 Menu\n- Dîner : Dahl" in recap.rediger(AUJ)[1]


def test_preparation_automatique_une_fois_et_seulement_si_voulue(connecte, monkeypatch):
    envois = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, *a, **k: envois.append(titre) or (True, ""))
    sept()
    samedi = datetime.datetime.combine(LUNDI - datetime.timedelta(days=2), datetime.time(10, 30), tzinfo=navi.FUSEAU)
    assert menu.verifier(samedi) is None
    connecte.put("/api/menu/reglages", json={"auto": True})
    assert menu.verifier(samedi - datetime.timedelta(hours=1)) is None
    debrief._ecrire_reglage(navi_pause.CLE, "oui")
    assert menu.verifier(samedi) is None
    debrief._ecrire_reglage(navi_pause.CLE, "non")
    assert menu.verifier(samedi) == LUNDI and menu.verifier(samedi) is None
    assert envois == ["Menu de la semaine prêt"] and compter("courses_article") == 0, "les courses attendent la validation"


@pytest.mark.parametrize("corps", [{"cuisiner_pour": 9}, {"part_diner": "x"}, {"repas": []}, {"heure_auto": "25:00"}])
def test_reglages_refuses(connecte, corps):
    avant = menu.lire_reglages()
    assert connecte.put("/api/menu/reglages", json=corps).status_code == 400 and menu.lire_reglages() == avant


# --- Pages -------------------------------------------------------------------------------------------------------------
def test_pages_et_separation_des_notes():
    d = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")
    lire = lambda f: open(os.path.join(d, f), encoding="utf-8").read()
    for page in ("index.html", "m/index.html"):
        assert "/js/menu.js" in lire(page) and "/css/menu.css" in lire(page)
    assert "/js/menu.js" in lire("m/sw.js") and "innerHTML" not in lire("js/menu.js")
    assert 'FONCTIONNEMENT = ["navi", "hub"]' in lire("js/obsidian.js")
