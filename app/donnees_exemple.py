"""donnees_exemple.py — Remplit un hub NEUF avec des données entièrement inventées, pour l'essayer.

  docker compose exec app python donnees_exemple.py

À lancer une seule fois, sur une base vide : le script refuse dès qu'il trouve une séance, une opération, un événement,
un aliment ou une note, et ne supprime jamais rien. Pour repartir de zéro ensuite, il faut effacer les volumes du projet
d'essai (docker compose down -v), jamais ceux d'un vrai hub.
Le tirage est fixe (random.Random(7)) : deux lancements le même jour donnent les mêmes données.
"""
import datetime
import json
import math
import random
import sys
from zoneinfo import ZoneInfo

from garmin_fit_sdk import Encoder, Profile

import obsidian
import sport_fit
from db import connexion, fermer_pool, ouvrir_pool

NUM = Profile["mesg_num"]
FUSEAU = ZoneInfo("Europe/Paris")
H = random.Random(7)
AUJ = datetime.datetime.now(FUSEAU).date()


def jour(n):
    return AUJ + datetime.timedelta(days=n)


def instant(j, heure, minute=0):
    return datetime.datetime.combine(j, datetime.time(heure, minute), tzinfo=FUSEAU)


def base_vide(cur):
    for table in ("fit_seance", "finance_mouvement", "evenement", "stock", "recette", "objet", "obsidian_note", "montre_sommeil"):
        cur.execute(f"SELECT EXISTS (SELECT 1 FROM {table})")
        if cur.fetchone()[0]:
            return False, table
    return True, None


# ---------------------------------------------------------------------------
# Sport : de vrais fichiers .fit, fabriqués avec le SDK officiel puis importés comme ceux d'un compteur
# ---------------------------------------------------------------------------
def fit(sport, debut, minutes, vitesse, fc, puissance=None):
    """Séance en continu : échauffement, corps un peu ondulé, retour au calme. Une mesure toutes les 5 s."""
    e = Encoder()
    t0 = debut.astimezone(datetime.timezone.utc)
    e.on_mesg(NUM["FILE_ID"], {"type": "activity", "manufacturer": "development", "product": 0, "time_created": t0,
                               "serial_number": int(t0.timestamp()) % 100000 + 1})
    total, distance, pas = minutes * 60, 0.0, 5
    for s in range(0, total + 1, pas):
        forme = min(1.0, 0.72 + s / 2100, 0.78 + (total - s) / 1500)
        onde = 1 + 0.05 * math.sin(s / 170) + H.uniform(-0.02, 0.02)
        v = vitesse * forme * onde
        distance += v * pas
        m = {"timestamp": t0 + datetime.timedelta(seconds=s), "distance": distance, "enhanced_speed": v,
             "heart_rate": int(fc * (0.72 + 0.28 * forme) * (1 + 0.025 * math.sin(s / 230))),
             "enhanced_altitude": 120 + 35 * math.sin(distance / 1900)}
        if puissance:
            m.update(power=max(0, int(puissance * forme * onde * H.uniform(0.85, 1.15))), cadence=int(86 + H.uniform(-5, 5)))
        elif sport == "running":
            m["cadence"] = int(84 + H.uniform(-2, 2))
        e.on_mesg(NUM["RECORD"], m)
    e.on_mesg(NUM["SESSION"], {"timestamp": t0 + datetime.timedelta(seconds=total), "start_time": t0, "sport": sport,
                               "sub_sport": "road" if sport == "cycling" else "generic", "total_timer_time": float(total),
                               "total_elapsed_time": float(total), "total_distance": distance})
    return bytes(e.close())


def sport(cur):
    n = 0
    for semaine in range(9, -1, -1):
        montee = 1 + (9 - semaine) % 4 * 0.08 if (9 - semaine) % 4 < 3 else 0.75      # trois semaines de montée, une plus légère
        for j, sorte, h, minutes, vitesse, fc, watts, type_ in (
                (-6, "running", 18, 42, 2.75, 141, None, "endurance"), (-4, "cycling", 18, 55, 7.6, 138, 172, "endurance"),
                (-2, "running", 12, 48, 2.95, 148, None, "fractionné"), (0, "cycling", 10, 95, 7.9, 143, 181, "sortie longue")):
            quand = jour(-7 * semaine + j - 1)
            r = sport_fit.importer_octets(f"{quand}-{sorte}.fit", fit(sorte, instant(quand, h, 10), int(minutes * montee),
                                          vitesse * H.uniform(0.97, 1.04), fc + H.randint(-3, 3), watts))
            if r["statut"] != "ajoutee":
                print("Séance non importée :", r.get("message"))
                continue
            cur.execute("UPDATE fit_seance SET type_seance=%s, ressenti_effort=%s, ressenti_forme=%s, ressenti_le=now() WHERE id=%s",
                        (type_, H.randint(3, 7), H.randint(3, 5), r["id"]))
            n += 1
    cur.execute("INSERT INTO sport_materiel (nom, type, sport, km_initial, alerte_km) VALUES "
                "('Chaussures de route', 'chaussures', 'course', 180, 700), ('Vélo de route', 'velo', 'velo', 2400, NULL)")
    cur.execute("INSERT INTO objectif_sport (nom, type, jour, principal, prepa_debut, lieu, details) VALUES "
                "('Semi-marathon des Coteaux', 'competition', %s, true, %s, 'Annecy', '21 km, 250 m de dénivelé')", (jour(74), jour(-10)))
    return n


# ---------------------------------------------------------------------------
# Sommeil et récupération, à la forme des données de la montre
# ---------------------------------------------------------------------------
def nuits(cur):
    for n in range(44, -1, -1):
        j = jour(-n)
        fatigue = math.sin(n / 5.5)
        coucher = instant(j - datetime.timedelta(days=1), 22, 50) + datetime.timedelta(minutes=H.randint(-25, 45))
        lit = int((7.7 - 0.5 * fatigue + H.uniform(-0.5, 0.5)) * 3600)
        hyp, offset, parts = [], 0, {"WAKE": 0, "REM": 0, "NON_REM2": 0, "NON_REM3": 0}
        cycle = 0
        while offset < lit:
            for etat, mn in (("NON_REM2", 24), ("NON_REM3", max(4, 34 - 8 * cycle)), ("NON_REM2", 18), ("REM", 10 + 6 * cycle), ("WAKE", 3)):
                duree = min(int(mn * H.uniform(0.8, 1.2)) * 60, lit - offset)
                if duree <= 0:
                    break
                hyp.append({"offset": offset, "etat": "SLEEP_STATE_" + etat})
                parts[etat] += duree
                offset += duree
            cycle += 1
        repos = 49 + 2.5 * fatigue + H.uniform(-1, 1)
        vfc = 62 - 7 * fatigue + H.uniform(-4, 4)
        pas = [coucher + datetime.timedelta(minutes=5 * k) for k in range(lit // 300)]
        fc = [[t.strftime("%H:%M"), round(repos + 7 * math.exp(-k / 25) + 1.6 * math.sin(k / 6) + H.uniform(-1, 1))] for k, t in enumerate(pas)]
        hrv = [[t.strftime("%H:%M"), round(vfc + 8 * math.sin(k / 9) + H.uniform(-5, 5))] for k, t in enumerate(pas)]
        respi = [[t.strftime("%H:%M"), round(14.2 + 0.5 * math.sin(k / 8) + H.uniform(-0.3, 0.3), 1)] for k, t in enumerate(pas)]
        dormi = lit - parts["WAKE"]
        cur.execute("""INSERT INTO montre_sommeil (date, debut, fin, duree_s, score, deep_s, light_s, rem_s, wake_s, efficiency, hypnogram, fc_samples)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)""",
                    (j, coucher, coucher + datetime.timedelta(seconds=lit), dormi, round(80 - 6 * fatigue + H.uniform(-4, 4)), parts["NON_REM3"],
                     parts["NON_REM2"], parts["REM"], parts["WAKE"], round(dormi / lit * 100, 1), json.dumps(hyp), json.dumps(fc)))
        cur.execute("""INSERT INTO montre_recharge (date, ans_status, recovery_indicator, rri_ms, rmssd_ms, resp_interval_ms, hr_avg, hrv_samples, resp_samples)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)""",
                    (j, round(-3 * fatigue + H.uniform(-1, 1), 1), max(1, min(6, round(4 - 1.6 * fatigue))), round(60000 / repos), round(vfc),
                     round(60000 / 14.2), round(repos), json.dumps(hrv), json.dumps(respi)))
        cur.execute("INSERT INTO montre_activite (date, pas, kcal_total, kcal_actives) VALUES (%s,%s,%s,%s)",
                    (j, H.randint(5200, 12800), H.randint(2350, 3100), H.randint(450, 1150)))


# ---------------------------------------------------------------------------
# Le reste du quotidien
# ---------------------------------------------------------------------------
def finance(cur):
    cur.execute("SELECT nom, id FROM finance_categorie")
    cat = dict(cur.fetchall())
    cur.execute("SELECT id FROM compte WHERE defaut ORDER BY id LIMIT 1")
    courant = cur.fetchone()[0]
    cur.execute("INSERT INTO compte (nom, type, banque, ordre) VALUES ('Livret', 'epargne', 'Banque Exemple', 1) RETURNING id")
    livret = cur.fetchone()[0]
    debut = (AUJ.replace(day=1) - datetime.timedelta(days=150)).replace(day=1)
    cur.execute("INSERT INTO finance_releve (compte_id, le, solde) VALUES (%s,%s,1850), (%s,%s,4200)", (courant, debut, livret, debut))

    def op(type_, montant, libelle, j, categorie=None):
        if debut < j <= AUJ:
            cur.execute("INSERT INTO finance_mouvement (type, montant, libelle, date_op, categorie_id, compte_id) VALUES (%s,%s,%s,%s,%s,%s)",
                        (type_, round(montant, 2), libelle, j, cat.get(categorie), courant))
    mois = debut
    while mois <= AUJ:
        op("revenu", 2380, "Salaire Entreprise Exemple", mois + datetime.timedelta(days=1))
        op("depense", 745, "Loyer", mois + datetime.timedelta(days=4), "Logement")
        op("depense", 63.4, "Électricité", mois + datetime.timedelta(days=8), "Logement")
        op("depense", 29.99, "Fibre", mois + datetime.timedelta(days=9), "Abonnements")
        op("depense", 12.99, "Musique", mois + datetime.timedelta(days=12), "Abonnements")
        for k in range(1, 28, 4):
            op("depense", H.uniform(18, 74), H.choice(["Supermarché", "Marché", "Primeur"]), mois + datetime.timedelta(days=k), "Courses")
        for _ in range(4):
            op("depense", H.uniform(9, 46), H.choice(["Cinéma", "Restaurant", "Librairie"]), mois + datetime.timedelta(days=H.randint(1, 27)), "Loisirs")
        op("depense", 41.2, "Train", mois + datetime.timedelta(days=15), "Transport")
        vers = mois + datetime.timedelta(days=5)
        if debut < vers <= AUJ:
            cur.execute("INSERT INTO finance_virement (de_compte_id, vers_compte_id, montant, date_op, libelle) VALUES (%s,%s,300,%s,'Épargne')",
                        (courant, livret, vers))
        mois = (mois + datetime.timedelta(days=32)).replace(day=1)
    for nom, montant in (("Courses", 360), ("Loisirs", 130), ("Transport", 80)):
        if nom in cat:
            cur.execute("INSERT INTO finance_budget (categorie_id, montant) VALUES (%s,%s)", (cat[nom], montant))
    cur.execute("INSERT INTO finance_abonnement (nom, montant, frequence_mois, echeance, compte_id) VALUES ('Fibre', 29.99, 1, %s, %s), ('Musique', 12.99, 1, %s, %s)",
                (jour(9), courant, jour(12), courant))


def agenda(cur):
    cur.execute("SELECT nom, id FROM calendrier")
    cal = dict(cur.fetchall())
    for titre, j, h1, h2, lieu, nom in (
            ("Point d'équipe", 0, "09:30", "10:00", "Visio", "Travail"), ("Dentiste", 2, "17:30", "18:00", "Centre-ville", "Santé"),
            ("Run", 1, "18:15", "19:00", None, "Sport"), ("Bike", 3, "18:15", "19:15", None, "Sport"),
            ("Dîner avec Alex", 4, "20:00", "22:30", "Chez Alex", "Famille & amis"), ("Revue de configuration", 3, "14:00", "15:30", "Salle 2", "Travail"),
            ("Randonnée", 5, "09:00", "16:00", "Lac d'Annecy", "Famille & amis"), ("Contrôle technique", 8, "08:30", "09:15", "Garage", "Perso")):
        cur.execute("INSERT INTO evenement (titre, jour, heure, heure_fin, lieu, calendrier_id) VALUES (%s,%s,%s,%s,%s,%s)",
                    (titre, jour(j), h1, h2, lieu, cal.get(nom)))


def cuisine(cur):
    aliments = (("Œufs", 8, "unité", 9, 143, 12.6, 0.7, 9.5), ("Poulet", 450, "g", 2, 121, 22, 0, 3.5), ("Riz basmati", 900, "g", 210, 349, 7.9, 77, 0.8),
                ("Courgettes", 620, "g", 3, 17, 1.3, 2.1, 0.3), ("Yaourt nature", 6, "unité", 1, 62, 4.2, 5.3, 2.7), ("Lentilles", 500, "g", 300, 336, 25, 49, 1.8),
                ("Saumon", 260, "g", 1, 195, 20, 0, 12.5), ("Flocons d'avoine", 700, "g", 120, 368, 11.7, 58.7, 7))
    for nom, q, u, peremption, kcal, p, g, l in aliments:
        cur.execute("INSERT INTO stock (nom, quantite, unite, date_peremption, kcal, proteines, glucides, lipides, poids_unite_g) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (nom, q, u, jour(peremption), kcal, p, g, l, 60 if nom == "Œufs" else 125 if u == "unité" else None))
    for nom, portions, etapes, ingredients in (
            ("Poulet, riz et courgettes", 3, "Cuire le riz.\nSaisir le poulet, ajouter les courgettes, 12 min.", (("Poulet", 400, 121, 22, 0, 3.5), ("Riz basmati", 210, 349, 7.9, 77, 0.8), ("Courgettes", 450, 17, 1.3, 2.1, 0.3))),
            ("Dahl de lentilles", 4, "Faire revenir l'oignon et les épices.\nAjouter lentilles, tomates et lait de coco, 25 min.", (("Lentilles", 300, 336, 25, 49, 1.8), ("Tomates concassées", 400, 24, 1.2, 3.8, 0.2), ("Lait de coco", 200, 188, 1.8, 3, 18.5))),
            ("Saumon au four", 2, "Four à 180 °C, 14 min.", (("Saumon", 260, 195, 20, 0, 12.5), ("Brocoli", 400, 32, 2.8, 2.5, 0.5))),
            ("Porridge du matin", 1, "5 min à feu doux.", (("Flocons d'avoine", 70, 368, 11.7, 58.7, 7), ("Lait", 200, 46, 3.3, 4.8, 1.5)))):
        cur.execute("INSERT INTO recette (nom, portions, preparation) VALUES (%s,%s,%s) RETURNING id", (nom, portions, etapes))
        rid = cur.fetchone()[0]
        for i, grammes, kcal, p, g, l in ingredients:
            cur.execute("INSERT INTO recette_ingredient (recette_id, nom, grammes, kcal, proteines, glucides, lipides) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (rid, i, grammes, kcal, p, g, l))
    for nom, q, u in (("Lait", 1, "l"), ("Brocoli", 400, "g"), ("Café", 1, None), ("Tomates", 6, None)):
        cur.execute("INSERT INTO courses_article (nom, quantite, unite) VALUES (%s,%s,%s)", (nom, q, u))
    for nom, detail, kcal, p, g, l in (("Porridge du matin", "1 portion", 350, 15, 51, 8), ("Poulet, riz et courgettes", "1 portion", 437, 37, 57, 6)):
        cur.execute("INSERT INTO journal_alim (jour, nom, detail, kcal, proteines, glucides, lipides) VALUES (%s,%s,%s,%s,%s,%s,%s)", (AUJ, nom, detail, kcal, p, g, l))
    cur.execute("INSERT INTO eau_jour (date, verres) VALUES (%s, 4)", (AUJ,))


def maison(cur):
    cur.execute("INSERT INTO objet (nom, prix, date_achat, magasin, garantie_mois) VALUES ('Ordinateur portable', 1190, %s, 'Magasin Exemple', 24), "
                "('Aspirateur', 249, %s, 'Magasin Exemple', 24)", (jour(-690), jour(-200)))
    for k in range(6, -1, -1):
        cur.execute("INSERT INTO compteur_releve (type, date_releve, index_valeur) VALUES ('electricite', %s, %s), ('eau', %s, %s)",
                    (jour(-30 * k - 2), 12000 + (6 - k) * 212, jour(-30 * k - 2), 340 + (6 - k) * 6.4))


def notes():
    for dossier, titre, texte in (
            ("Perso", "Idées de balades", "# Idées de balades\n\n- Tour du lac à vélo\n- [[Liste de matériel]]\n"),
            ("Perso", "Liste de matériel", "# Liste de matériel\n\n- Gourde\n- Coupe-vent\n- Lampe frontale\n"),
            ("Technique", "Segmenter un réseau Docker", "# Segmenter un réseau Docker\n\n```yaml\nnetworks:\n  interne:\n    internal: true\n```\n\nUn réseau « internal » n'a aucune sortie.\n")):
        obsidian.obsidian_creer({"dossier": dossier, "titre": titre, "contenu": texte})


def remplir():
    with connexion() as conn, conn.cursor() as cur:
        vide, table = base_vide(cur)
        if not vide:
            print(f"Ce hub contient déjà des données (table {table}) : rien n'a été fait.")
            return 1
        finance(cur)
        agenda(cur)
        cuisine(cur)
        maison(cur)
        nuits(cur)
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES ('sport_fc_max', '188'), ('sport_fc_repos', '49'), ('sport_ftp', '235') ON CONFLICT (cle) DO NOTHING")
        conn.commit()
    with connexion() as conn, conn.cursor() as cur:
        n = sport(cur)
        conn.commit()
    notes()
    print(f"Données d'exemple en place : {n} séances, 45 nuits, 6 mois de dépenses, agenda, cuisine, notes.")
    return 0


if __name__ == "__main__":
    ouvrir_pool()
    try:
        code = remplir()
    finally:
        fermer_pool()
    sys.exit(code)
