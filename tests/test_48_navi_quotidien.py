"""Lot 72 — outils d'écriture de Navi pour l'agenda, la cuisine et le sport (navi_quotidien.py), et débrief."""
import datetime
import json

import pytest

import debrief
import navi
import navi_direct
import navi_pause
from conftest import compter, executer

AUJ = datetime.date.today()
J = lambda n: AUJ + datetime.timedelta(days=n)


def outil(nom, ctx=None, /, **args):
    return json.loads(navi._executer(nom, args, ctx if ctx is not None else navi._contexte_ecriture()))


def fait(nom, /, **args):
    """Écrit directement ; -> identifiant de l'action."""
    ctx = navi._contexte_ecriture()
    r = outil(nom, ctx, **args)
    assert r.get("resultat", "").startswith("fait"), r
    (e,) = ctx["evenements"]
    assert e["type"] == "ecriture" and compter("proposition") == 0
    return e["action"]


def exterieur():
    return {**navi._contexte_ecriture(), "exterieur": True, "sources": ["Veille"]}


def sport_actif():
    debrief._ecrire_reglage(navi_pause.CLE_SPORT, "non")


def stock(nom, q=500, unite="g", poids=None, kcal=None):
    return executer("INSERT INTO stock (nom, quantite, unite, poids_unite_g, kcal) VALUES (%s,%s,%s,%s,%s) RETURNING id", (nom, q, unite, poids, kcal))[0][0]


def recette(nom="Chili", portions=2, grammes=400):
    rid = executer("INSERT INTO recette (nom, portions) VALUES (%s,%s) RETURNING id", (nom, portions))[0][0]
    executer("INSERT INTO recette_ingredient (recette_id, nom, grammes, kcal) VALUES (%s,'Riz',%s,100)", (rid, grammes), lire=False)
    return rid


# --- Agenda -------------------------------------------------------------------------------------------------------
def test_evenement_ajoute_puis_annule():
    a = fait("ajouter_evenement", titre="Dentiste", jour="tomorrow", heure="9h30", heure_fin="10:15", lieu="Centre")
    assert executer("SELECT titre, jour, heure::text, heure_fin::text, lieu FROM evenement") == [("Dentiste", J(1), "09:30:00", "10:15:00", "Centre")]
    assert "nothing changed" in outil("ajouter_evenement", titre="dentiste", jour="tomorrow", heure="09:30")["resultat"]
    navi_direct.annuler(a)
    assert compter("evenement") == 0 and compter("corbeille") == 1


def test_duree_dans_le_titre_donne_la_fin():
    fait("ajouter_evenement", titre="Rando 2h30", jour="tomorrow", heure="09:00")
    assert executer("SELECT heure_fin::text FROM evenement") == [("11:30:00",)]


def test_creneau_pris_signale_sans_citer_le_titre():
    cid = executer("INSERT INTO calendrier (nom, type) VALUES ('Outlook', 'ics') RETURNING id")[0][0]
    executer("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour, heure, heure_fin) VALUES (%s,'x','Client secret',%s,'09:00','10:00')",
             (cid, J(1)), lire=False)
    r = outil("ajouter_evenement", titre="Kiné", jour="tomorrow", heure="09:30")
    assert r["resultat"].startswith("fait") and "Outlook 09:00-10:00" in r["chevauchement"] and "secret" not in json.dumps(r)
    assert "erreur" in outil("ajouter_evenement", titre="Marche", jour="tomorrow", heure="09:30", raison="il fera beau")
    assert "erreur" in outil("modifier_evenement", titre="Kiné", nouvelle_heure="09:15", raison="mieux")
    assert compter("evenement") == 1
    assert "chevauchement" not in outil("modifier_evenement", titre="Kiné", nouvelle_heure="10:00")


def test_seance_pendant_que_le_sport_est_suspendu():
    r = outil("ajouter_evenement", titre="Swim", jour="tomorrow", heure="12:30", calendrier="Sport")
    assert r["resultat"].startswith("proposé") and compter("evenement") == 0
    assert "erreur" in outil("ajouter_evenement", titre="Swim", jour="tomorrow", heure="12:30", calendrier="Sport", raison="belle forme")
    sport_actif()
    assert outil("ajouter_evenement", titre="Swim", jour="tomorrow", heure="12:30", calendrier="Sport")["resultat"].startswith("fait")


def test_deplacer_garde_la_duree_et_s_annule():
    executer("INSERT INTO evenement (titre, jour, heure, heure_fin) VALUES ('Dentiste', %s, '09:00', '09:45')", (J(2),), lire=False)
    a = fait("modifier_evenement", titre="dentiste", nouveau_jour=J(3).isoformat(), nouvelle_heure="14:00")
    lire = lambda: executer("SELECT jour, heure::text, heure_fin::text FROM evenement")
    assert lire() == [(J(3), "14:00:00", "14:45:00")]
    navi_direct.annuler(a)
    assert lire() == [(J(2), "09:00:00", "09:45:00")]


def test_evenement_ambigu_recurrent_ou_externe_refuse():
    executer("INSERT INTO evenement (titre, jour, recurrence) VALUES ('Yoga', %s, 'hebdomadaire'), ('RDV a', %s, NULL), ('RDV b', %s, NULL)",
             (J(1), J(1), J(2)), lire=False)
    assert "récurrent" in outil("modifier_evenement", titre="Yoga", nouvelle_heure="10:00")["erreur"]
    assert "plusieurs" in outil("modifier_evenement", titre="RDV", nouvelle_heure="10:00")["erreur"]
    assert outil("modifier_evenement", titre="RDV", jour_actuel=J(2).isoformat(), nouvelle_heure="10:00")["resultat"].startswith("fait")


def test_silence_des_rappels():
    a = fait("silence_rappels", debut=J(5).isoformat(), fin=J(9).isoformat(), motif="Trail du lac")
    assert executer("SELECT debut, fin, motif, calendrier_id FROM calendrier_silence") == [(J(5), J(9), "Trail du lac", None)]
    navi_direct.annuler(a)
    assert compter("calendrier_silence") == 0
    assert "erreur" in outil("silence_rappels", debut="today", calendrier="inconnu")


# --- Courses et frigo ---------------------------------------------------------------------------------------------
def test_courses_une_seule_action_sans_double():
    executer("INSERT INTO courses_article (nom) VALUES ('Œufs')", lire=False)
    a = fait("ajouter_courses", articles=[{"nom": "Lait", "quantite": "2", "unite": "litres"}, "pain", "oeufs", "Pains"], raison="menu de jeudi")
    assert executer("SELECT nom, quantite, unite FROM courses_article ORDER BY id")[1:] == [("Lait", 2, "L"), ("pain", None, None)]
    assert executer("SELECT texte, raison FROM navi_ecriture") == [("courses : Lait (2 L), pain", "menu de jeudi")]
    navi_direct.annuler(a)
    assert compter("courses_article") == 1 and compter("corbeille") == 1
    assert "nothing changed" in outil("ajouter_courses", articles="œufs")["resultat"]
    assert "erreur" in outil("ajouter_courses", articles=[])


def test_courses_achetees():
    executer("INSERT INTO courses_article (nom) VALUES ('Lait demi-écrémé'), ('Pain')", lire=False)
    a = fait("cocher_courses", articles=["lait", "chocolat"])
    assert executer("SELECT nom FROM courses_article WHERE coche AND coche_le IS NOT NULL") == [("Lait demi-écrémé",)]
    navi_direct.annuler(a)
    assert compter("courses_article", "coche") == 0
    assert "erreur" in outil("cocher_courses", articles=["chocolat"])


def test_frigo_ajoute_et_corrige():
    a = fait("modifier_frigo", produit="Skyr", quantite=4, unite="unité", peremption=J(10).isoformat())
    b = fait("modifier_frigo", produit="skyr", action="corriger", quantite=2)
    assert executer("SELECT nom, quantite, unite, date_peremption FROM stock") == [("Skyr", 2, "unité", J(10))]
    with pytest.raises(navi_direct.Conflit):                    # il faut annuler la correction d'abord
        navi_direct.annuler(a)
    navi_direct.annuler(b), navi_direct.annuler(a)
    assert compter("stock") == 0
    for args in ({"produit": "Skyr"}, {"produit": "Skyr", "action": "corriger", "quantite": 1}, {"produit": "Riz", "quantite": 2, "unite": "sac"}):
        assert "erreur" in outil("modifier_frigo", **args), args


# --- Repas, eau, recettes, menu -----------------------------------------------------------------------------------
def test_repas_pris_au_frigo_jusqu_au_bout_puis_annule():
    sid = stock("Riz basmati", 150, kcal=130)
    a = fait("noter_repas", aliments=[{"nom": "riz", "grammes": 150}])
    assert executer("SELECT nom, kcal FROM journal_alim") == [("Riz basmati", 195)] and compter("stock") == 0
    navi_direct.annuler(a)
    assert executer("SELECT id, quantite FROM stock") == [(sid, 150)] and compter("journal_alim") == 0


def test_repas_recette_retire_les_ingredients():
    rid = recette()
    stock("Riz", 500)
    a = fait("noter_repas", aliments=[{"nom": "chili", "portions": 1}], jour="yesterday")
    assert executer("SELECT jour, nom, kcal FROM journal_alim") == [(J(-1), "Chili", 200)]
    assert executer("SELECT quantite FROM stock") == [(300,)]
    navi_direct.annuler(a)
    assert executer("SELECT quantite FROM stock") == [(500,)] and compter("recette", f"id={rid}") == 1


def test_repas_aliment_pese_ou_quantite_manquante():
    executer("INSERT INTO ciqual (alim_code, nom, nom_normalise, kcal, proteines, glucides, lipides) VALUES (1,'Banane, pulpe, crue','banane, pulpe, crue',90,1,20,0)", lire=False)
    stock("Œuf", 6, "unité")
    r = outil("noter_repas", aliments=[{"nom": "banane", "grammes": 120}, {"nom": "œufs", "quantite": 2}, {"nom": "pizza"}])
    assert r["resultat"].startswith("fait") and len(r["pas_note"]) == 2
    assert executer("SELECT nom, kcal FROM journal_alim") == [("banane", 108)]
    executer("UPDATE stock SET poids_unite_g=60", lire=False)
    fait("noter_repas", aliments=[{"nom": "œufs", "quantite": 2}])
    assert executer("SELECT quantite FROM stock") == [(4,)]
    assert "a_savoir" in outil("noter_repas", aliments=[{"nom": "zorglub", "grammes": 50}])
    assert "erreur" in outil("noter_repas", aliments=[{"nom": "banane", "grammes": 100}], jour="tomorrow")


def test_eau():
    a = fait("noter_eau")
    b = fait("noter_eau", verres=2)
    assert executer("SELECT verres FROM eau_jour") == [(3,)]
    navi_direct.annuler(b)
    assert executer("SELECT verres FROM eau_jour") == [(1,)]
    with pytest.raises(navi_direct.Conflit):                    # l'heure de mise à jour a changé, mais pas les verres
        executer("UPDATE eau_jour SET verres=4", lire=False)
        navi_direct.annuler(a)


def test_recette_creee_puis_annulee_en_un_seul_element(connecte):
    stock("Riz", 500, kcal=350)
    a = fait("creer_recette", nom="Riz sauté", portions=2, ingredients=[{"nom": "riz", "grammes": 200}], preparation="Cuire.")
    assert executer("SELECT nom, grammes, kcal FROM recette_ingredient") == [("riz", 200, 350)]
    rid = executer("SELECT id FROM recette")[0][0]
    executer("INSERT INTO menu_repas (jour, repas, recette_id) VALUES (%s,'diner',%s)", (J(1), rid), lire=False)
    assert "menu" in connecte.post(f"/api/navi/faits/{a}/annuler").json()["detail"] and compter("recette") == 1
    executer("DELETE FROM menu_repas", lire=False)
    navi_direct.annuler(a)
    assert (compter("recette"), compter("recette_ingredient"), compter("corbeille")) == (0, 0, 1)
    cid = executer("SELECT id FROM corbeille")[0][0]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert (compter("recette"), compter("recette_ingredient")) == (1, 1)
    assert "already exists" in outil("creer_recette", nom="riz saute", ingredients=[{"nom": "riz", "grammes": 1}])["erreur"]
    assert "erreur" in outil("creer_recette", nom="Autre", ingredients=[{"nom": "riz"}])


def test_menu_change_deux_fois_puis_annule():
    a, b = recette("Chili"), recette("Dahl")
    fait("changer_menu", jour="tomorrow", repas="dinner", recette="Chili")
    action = fait("changer_menu", jour="tomorrow", repas="dinner", recette="Dahl")
    navi_direct.annuler(action)
    assert executer("SELECT recette_id FROM menu_repas") == [(a,)] and b


# --- Sport --------------------------------------------------------------------------------------------------------
def test_objectif_ajoute_puis_corrige():
    fait("objectif_sport", nom="Course du port", jour=J(60).isoformat(), type="competition", principal=True)
    a = fait("objectif_sport", nom="course du port", lieu="Trail du lac")
    assert executer("SELECT nom, jour, principal, lieu FROM objectif_sport") == [("course du port", J(60), True, "Trail du lac")]
    navi_direct.annuler(a)
    assert executer("SELECT nom, lieu FROM objectif_sport")[0][1] in ("", None)
    assert "erreur" in outil("objectif_sport", nom="Autre") and "erreur" in outil("objectif_sport", nom="Autre", jour="today", type="zut")


def test_type_de_semaine():
    lundi = AUJ - datetime.timedelta(days=AUJ.weekday())
    a = fait("type_semaine", type="easy")
    b = fait("type_semaine", type="repos")
    assert executer("SELECT lundi, type FROM semaine_sport") == [(lundi, "repos")]
    navi_direct.annuler(b), navi_direct.annuler(a)
    assert compter("semaine_sport") == 0
    assert "erreur" in outil("type_semaine", type="zut")


def test_seance_notee_puis_annulee():
    sid = executer("INSERT INTO fit_seance (sha256, nom_fichier, sport, debut, resume, version_calcul) VALUES ('a','a.fit','course',now(),'{}',1) RETURNING id")[0][0]
    a = fait("noter_seance", seance=str(sid), type="endurance", effort=6)
    assert executer("SELECT type_seance, ressenti_effort FROM fit_seance") == [("endurance", 6)]
    navi_direct.annuler(a)
    assert executer("SELECT type_seance, ressenti_effort, ressenti_le FROM fit_seance") == [(None, None, None)]


# --- Garde-fous ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("nom,args,table", [
    ("ajouter_evenement", {"titre": "x", "jour": "tomorrow"}, "evenement"), ("silence_rappels", {"debut": "today"}, "calendrier_silence"),
    ("ajouter_courses", {"articles": ["Lait", "Pain"]}, "courses_article"), ("modifier_frigo", {"produit": "Lait", "quantite": 1}, "stock"),
    ("noter_repas", {"aliments": [{"nom": "riz", "grammes": 100}]}, "journal_alim"), ("noter_eau", {}, "eau_jour"),
    ("creer_recette", {"nom": "x", "ingredients": [{"nom": "riz", "grammes": 100}]}, "recette"),
    ("changer_menu", {"jour": "tomorrow", "repas": "dinner", "recette": "Restaurant", "libre": True}, "menu_repas"),
    ("objectif_sport", {"nom": "x", "jour": "tomorrow"}, "objectif_sport"), ("type_semaine", {"type": "repos"}, "semaine_sport")])
def test_texte_exterieur_lu_tout_devient_proposition_acceptable(connecte, nom, args, table):
    r = outil(nom, exterieur(), **args)
    assert r["resultat"].startswith("proposé") and compter(table) == 0 and compter("navi_ecriture") == 0
    for (pid,) in executer("SELECT id FROM proposition ORDER BY id"):
        assert connecte.post(f"/api/propositions/{pid}/accepter").json()["statut"] == "acceptee"
    assert compter(table) >= 1                                  # la route rejouée est la bonne


def test_chaque_outil_direct_est_declare_partout():
    import navi_prise
    import navi_quotidien
    for o in navi_quotidien.OUTILS:
        nom = o["function"]["name"]
        assert nom in navi.ECRIVAINS and nom in navi.LIBELLES and nom in navi_prise.DOMAINE_OUTIL, nom
        assert any(nom in noms for _, noms in navi.SUJETS), f"{nom} n'est jamais offert"


@pytest.mark.parametrize("phrase,nom", [
    ("I ate 200 g of rice", "noter_repas"), ("I drank two glasses of water", "noter_eau"), ("move my dentist to Friday", "modifier_evenement"),
    ("j'ai acheté du lait", "cocher_courses"), ("create a recipe with lentils", "creer_recette"), ("no reminders during my holidays", "silence_rappels"),
    ("my next race is in June", "objectif_sport"), ("make it an easy week", "type_semaine"), ("il reste 200 g de riz au frigo", "modifier_frigo")])
def test_outil_offert_au_bon_sujet(phrase, nom):
    assert nom in navi.outils_pour(phrase)[1]


def test_navi_sait_ce_que_l_utilisateur_a_annule():
    a = fait("noter_eau")
    outils = [{"nom": "noter_eau", "ecritures": [{"texte": "x", "action": a}]}]
    from db import connexion
    with connexion() as conn, conn.cursor() as cur:
        assert "WRITTEN" in navi._releve(cur, outils) and "UNDONE" not in navi._releve(cur, outils)
        navi_direct.annuler(a)
        assert "UNDONE" in navi._releve(cur, outils)


# --- Débrief du soir ----------------------------------------------------------------------------------------------
def plan(*creneaux):
    return {"debut": J(0), "fin": J(6), "note": True, "suspendu": False,
            "creneaux": [{"titre": t, "jour": j, "heure": h, "lieu": None, "consigne": "x", "sport": "natation"} for t, j, h in creneaux]}


def test_debrief_ajoute_puis_n_insiste_pas():
    r = debrief._agenda_a_jour(plan(("Swim", J(1), "12:30")))
    assert len(r["ecritures"]) == 1 and not r["propositions"] and compter("evenement") == 1
    navi_direct.annuler(r["ecritures"][0]["action"])
    assert debrief._agenda_a_jour(plan(("Swim", J(1), "12:30"))) == {"ecritures": [], "propositions": []}
    assert compter("evenement") == 0


def test_debrief_propose_si_creneau_pris_ou_seance_en_trop():
    executer("INSERT INTO evenement (titre, jour, heure, heure_fin) VALUES ('Déjeuner', %s, '12:00', '13:00')", (J(1),), lire=False)
    sport = executer("SELECT id FROM calendrier WHERE nom='Sport'")[0][0]
    executer("INSERT INTO evenement (titre, jour, heure, calendrier_id) VALUES ('Run', %s, '18:30', %s)", (J(2), sport), lire=False)
    r = debrief._agenda_a_jour(plan(("Swim", J(1), "12:30")))
    assert not r["ecritures"] and len(r["propositions"]) == 2 and compter("evenement") == 2
    assert debrief._agenda_a_jour(plan(("Swim", J(1), "12:30")))["propositions"] == []
