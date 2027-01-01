"""nutrition.py — calories et macros du jour : depense (montre), charge d'entrainement, objectifs.

Objectif du jour (mode « auto ») :
    objectif kcal = depense de base + calories des seances du jour + ecart du but
  - depense de base : moyenne, sur les 14 derniers jours connus, de (calories totales
    de la montre du jour - calories des seances de ce jour). Il faut au moins 5 jours ; avant,
    on prend la depense de base saisie a la main (reglage), sinon l'objectif fixe.
  - seances du jour : « prevu puis realise ». Les seances du calendrier « Sport »
    comptent tant qu'elles ne sont pas faites (duree lue dans le titre : « Vélo 2h »,
    « Course 1h15 », « Natation 45 min » ; 1 h sinon). Une seance faite (.fit ou
    montre) remplace la seance prevue du meme sport. Pour un jour passe, seul le
    realise compte.
  - but : prise (+250 kcal par defaut), maintien (0) ou perte (-300 par defaut ;
    pas de deficit les jours intenses et tres intenses).

Macros cibles (en g par kg de poids), d'apres la prise de position commune ACSM /
Academy of Nutrition and Dietetics / Dietitians of Canada (Thomas, Erdman & Burke,
« Nutrition and Athletic Performance », 2016) :
  - glucides selon la charge du jour (duree totale des seances) :
      repos / leger (< 45 min) : 3-5 g/kg ; modere (45-90 min) : 5-7 ;
      intense (1h30-4 h) : 6-10 ; tres intense (>= 4 h) : 8-12.
    Le hub retient une valeur dans chaque fourchette (NIVEAUX ci-dessous).
  - proteines : 1,2-2,0 g/kg (1,8 par defaut, reglable) ;
  - lipides : ~30 % de l'objectif (fourchette ACSM 20-35 %), jamais sous 1,0 g/kg (reglable) ;
  - glucides : le reste de l'objectif, donc AU MOINS la cible g/kg du jour.
Si proteines + glucides + lipides minimum depassent l'objectif kcal, l'objectif
est releve a cette somme (et la page le dit).
"""
import datetime
import re
import unicodedata
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, HTTPException

from db import connexion
from commun import _f

router = APIRouter()

FUSEAU = ZoneInfo("Europe/Paris")

# (cle, libelle, minutes de seance a partir desquelles le niveau s'applique, glucides g/kg retenus, fourchette)
NIVEAUX = [
    ("repos", "Repos", 0, 4.0, "3–5"),
    ("leger", "Léger", 1, 4.5, "3–5"),
    ("modere", "Modéré", 45, 6.0, "5–7"),
    ("intense", "Intense", 90, 8.0, "6–10"),
    ("tres_intense", "Très intense", 240, 10.0, "8–12"),
]
BUTS = ("prise", "maintien", "perte")
ECARTS_DEFAUT = {"prise": 250, "maintien": 0, "perte": -300}
REGLAGES = {          # cle de la table reglage -> (nom expose, valeur par defaut)
    "nutri_poids": ("poids", None),
    "nutri_but": ("but", "maintien"),
    "nutri_ecart": ("ecart", None),
    "nutri_base_manuelle": ("base_manuelle", None),
    "nutri_proteines_gkg": ("proteines_gkg", 1.8),
    "nutri_lipides_gkg": ("lipides_gkg", 1.0),
}
KCAL_H_DEFAUT = {"course": 650, "velo": 550, "natation": 500, "autre": 400}
DUREE_DEFAUT_MIN = 60
PART_LIPIDES = 0.30       # part des calories donnee aux lipides (ACSM : 20-35 %)
BASE_JOURS = 14
BASE_MIN_JOURS = 5
DOUBLON_S = 10 * 60
LIBELLES_SPORT = {"course": "Course", "velo": "Vélo", "natation": "Natation", "autre": "Autre"}


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------
def _sans_accents(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def famille_titre(titre):
    """Sport d'une seance prevue, d'apres son titre."""
    t = _sans_accents(titre)
    if re.search(r"velo|bike|home.?trainer|zwift|cyclis|\bride\b|\bvtt\b", t):
        return "velo"
    if re.search(r"natation|\bnage|swim|piscine|eau libre", t):
        return "natation"
    if re.search(r"course|\brun|footing|trail|fractionne|\bcap\b|jogging|\bvma\b", t):
        return "course"
    return "autre"


def duree_titre(titre):
    """Duree d'une seance prevue lue dans son titre, en minutes (None si absente).
    « 2h », « 1h30 », « 1 h 15 », « 45 min », « 90' »."""
    t = _sans_accents(titre)
    m = re.search(r"(\d{1,2})\s*h\s*(\d{1,2})?", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2) or 0)
    m = re.search(r"(\d{1,3})\s*(?:min|mn|')", t)
    if m:
        return int(m.group(1))
    return None


def niveau_pour(minutes):
    choix = NIVEAUX[0]
    for n in NIVEAUX:
        if minutes >= n[2]:
            choix = n
    return choix


def _famille_montre(nom):
    n = (nom or "").upper()
    if "RUN" in n:
        return "course"
    if "BIK" in n or "CYCL" in n:
        return "velo"
    if "SWIM" in n:
        return "natation"
    return "autre"


def _fenetre(jour):
    debut = datetime.datetime.combine(jour, datetime.time(0, 0), tzinfo=FUSEAU)
    return debut, debut + datetime.timedelta(days=1)


def lire_reglages(cur):
    cur.execute("SELECT cle, valeur FROM reglage WHERE cle LIKE 'nutri\\_%' OR cle = 'kcal_objectif'")
    lus = dict(cur.fetchall())
    r = {}
    for cle, (nom, defaut) in REGLAGES.items():
        v = lus.get(cle)
        if nom == "but":
            r[nom] = v if v in BUTS else defaut
        else:
            r[nom] = _f(v) if v not in (None, "") else defaut
    if r["ecart"] is None:
        r["ecart"] = ECARTS_DEFAUT[r["but"]]
    r["kcal_objectif_fixe"] = _f(lus.get("kcal_objectif")) if lus.get("kcal_objectif") else None
    return r


# ---------------------------------------------------------------------------
# Seances du jour : faites (.fit + montre) et prevues (calendrier Sport)
# ---------------------------------------------------------------------------
def kcal_par_heure(cur):
    """Calories par heure de seance, par sport, d'apres tes seances de la montre des 90 derniers jours."""
    cur.execute("""SELECT sport, kcal, duree_s FROM montre_entrainement
                   WHERE debut >= now() - interval '90 days' AND kcal > 0 AND duree_s > 600""")
    cumul = {}
    for sport, kcal, duree in cur.fetchall():
        c = cumul.setdefault(_famille_montre(sport), [0.0, 0.0, 0])
        c[0] += float(kcal); c[1] += float(duree); c[2] += 1
    out = dict(KCAL_H_DEFAUT)
    for fam, (k, d, n) in cumul.items():
        if n >= 3 and d > 0:
            out[fam] = round(k / d * 3600)
    return out


def seances_faites(cur, jour, kcal_h):
    debut, fin = _fenetre(jour)
    cur.execute("SELECT id, sport, debut, resume FROM fit_seance WHERE debut >= %s AND debut < %s ORDER BY debut",
                (debut, fin))
    fit = cur.fetchall()
    cur.execute("SELECT id, sport, debut, duree_s, kcal FROM montre_entrainement WHERE debut >= %s AND debut < %s "
                "ORDER BY debut", (debut, fin))
    montres = cur.fetchall()
    utilises, out = set(), []
    for fid, sport, deb, resume in fit:
        resume = resume or {}
        duree = resume.get("duree_totale_s") or resume.get("duree_mouvement_s") or 0
        jumeau = next((p for p in montres if p[0] not in utilises and p[2]
                       and abs((p[2] - deb).total_seconds()) <= DOUBLON_S), None)
        if jumeau:
            utilises.add(jumeau[0])
        fam = sport if sport in KCAL_H_DEFAUT else "autre"
        if jumeau and jumeau[4]:
            kcal, source = float(jumeau[4]), "montre"
        elif resume.get("kcal_calculees"):
            kcal, source = float(resume["kcal_calculees"]), "puissance"
        else:
            kcal, source = round(duree / 3600 * kcal_h[fam]), "estimation"
        out.append({"sport": fam, "debut": deb.astimezone(FUSEAU).strftime("%H:%M"),
                    "minutes": round(duree / 60), "kcal": round(kcal), "source_kcal": source, "origine": ".fit"})
    for pid, sport, deb, duree, kcal in montres:
        if pid in utilises:
            continue
        fam = _famille_montre(sport)
        duree = duree or 0
        k = float(kcal) if kcal else round(duree / 3600 * kcal_h[fam])
        out.append({"sport": fam, "debut": deb.astimezone(FUSEAU).strftime("%H:%M") if deb else None,
                    "minutes": round(duree / 60), "kcal": round(k),
                    "source_kcal": "montre" if kcal else "estimation", "origine": "montre"})
    out.sort(key=lambda s: s["debut"] or "")
    return out


def seances_prevues(jour):
    """Evenements du jour dans un calendrier dont le nom contient « sport »."""
    import agenda
    out = []
    for e in agenda.agenda_mois(jour.year, jour.month):
        if e.get("jour") != jour.isoformat() or "sport" not in _sans_accents(e.get("calendrier")):
            continue
        duree = duree_titre(e.get("titre")) or agenda.minutes(e)
        out.append({"titre": e.get("titre"), "heure": e.get("heure"), "sport": famille_titre(e.get("titre")),
                    "minutes": duree or DUREE_DEFAUT_MIN, "duree_lue": duree is not None})
    out.sort(key=lambda s: s["heure"] or "")
    return out


def rapprocher(prevues, faites):
    """Une seance faite « remplace » une seance prevue du meme sport (ou une prevue « autre »)."""
    libres = list(range(len(faites)))
    for p in prevues:
        i = next((i for i in libres if faites[i]["sport"] == p["sport"]), None)
        if i is None and p["sport"] == "autre" and libres:
            i = libres[0]
        p["faite"] = i is not None
        if i is not None:
            libres.remove(i)
    return prevues


def charge_du_jour(cur, jour, kcal_h=None, avec_prevu=True):
    kcal_h = kcal_h or kcal_par_heure(cur)
    faites = seances_faites(cur, jour, kcal_h)
    prevues = rapprocher(seances_prevues(jour), faites) if avec_prevu else []
    restantes = [p for p in prevues if not p["faite"]] if jour >= datetime.date.today() else []
    for p in restantes:
        p["kcal"] = round(p["minutes"] / 60 * kcal_h[p["sport"]])
    minutes = sum(s["minutes"] for s in faites) + sum(p["minutes"] for p in restantes)
    kcal = sum(s["kcal"] for s in faites) + sum(p["kcal"] for p in restantes)
    cle, libelle, _, glucides, fourchette = niveau_pour(minutes)
    return {"niveau": cle, "libelle": libelle, "minutes": minutes, "kcal": kcal,
            "glucides_gkg": glucides, "fourchette_glucides": fourchette,
            "faites": faites, "prevues": prevues, "kcal_par_heure": kcal_h}


# ---------------------------------------------------------------------------
# Depense de base et objectif
# ---------------------------------------------------------------------------
def depense_de_base(cur, jour, kcal_h):
    """Moyenne (calories totales de la montre - calories des seances) sur les jours connus avant « jour »."""
    cur.execute("""SELECT date, kcal_total FROM montre_activite
                   WHERE date < %s AND date >= %s AND kcal_total > 0 ORDER BY date DESC""",
                (jour, jour - datetime.timedelta(days=BASE_JOURS)))
    valeurs = []
    for d, total in cur.fetchall():
        seances = sum(s["kcal"] for s in seances_faites(cur, d, kcal_h))
        valeurs.append(float(total) - seances)
    if len(valeurs) < BASE_MIN_JOURS:
        return None, len(valeurs)
    return round(sum(valeurs) / len(valeurs)), len(valeurs)


def calculer(cur, jour):
    reg = lire_reglages(cur)
    kcal_h = kcal_par_heure(cur)
    ch = charge_du_jour(cur, jour, kcal_h)
    # Jour a venir (menu de la semaine) : la depense de base se lit sur les derniers jours connus, donc avant aujourd'hui.
    base, nb_jours = depense_de_base(cur, min(jour, datetime.date.today()), kcal_h)
    source_base = "montre"
    if base is None and reg["base_manuelle"]:
        base, source_base = round(reg["base_manuelle"]), "manuelle"
    elif base is None:
        source_base = None

    ecart = round(reg["ecart"] or 0)
    ecart_applique = ecart
    if reg["but"] == "perte" and ch["niveau"] in ("intense", "tres_intense"):
        ecart_applique = 0

    objectif = {"mode": None, "kcal": None, "base": base, "source_base": source_base, "jours_base": nb_jours,
                "seances": ch["kcal"], "ecart": ecart_applique, "releve": False}
    if base is not None:
        objectif.update(mode="auto", kcal=base + ch["kcal"] + ecart_applique)
    elif reg["kcal_objectif_fixe"]:
        objectif.update(mode="fixe", kcal=round(reg["kcal_objectif_fixe"]))

    cibles = None
    poids = reg["poids"]
    if poids:
        p = round(reg["proteines_gkg"] * poids)
        g_min = round(ch["glucides_gkg"] * poids)
        l_min = round(reg["lipides_gkg"] * poids)
        g, lipides = g_min, l_min
        if objectif["kcal"]:
            plancher = p * 4 + g_min * 4 + l_min * 9
            if plancher > objectif["kcal"]:
                objectif.update(kcal=plancher, releve=True)
            # Lipides : ~30 % des calories (dans la fourchette 20-35 %), jamais sous le minimum ;
            # glucides : tout le reste, donc au moins la cible du jour.
            lipides = max(l_min, min(round(objectif["kcal"] * PART_LIPIDES / 9),
                                     (objectif["kcal"] - p * 4 - g_min * 4) // 9))
            g = round((objectif["kcal"] - p * 4 - lipides * 9) / 4)
        cibles = {"proteines": p, "glucides": g, "glucides_min": g_min, "lipides": lipides, "lipides_min": l_min,
                  "proteines_gkg": reg["proteines_gkg"], "glucides_gkg": ch["glucides_gkg"],
                  "lipides_gkg": reg["lipides_gkg"]}

    cur.execute("""SELECT COALESCE(sum(kcal),0), COALESCE(sum(proteines),0), COALESCE(sum(glucides),0),
                          COALESCE(sum(lipides),0), count(*) FROM journal_alim WHERE jour=%s""", (jour,))
    a = cur.fetchone()
    apport = {"kcal": round(float(a[0])), "proteines": round(float(a[1]), 1), "glucides": round(float(a[2]), 1),
              "lipides": round(float(a[3]), 1), "entrees": a[4]}
    cur.execute("SELECT kcal_total, kcal_actives, maj FROM montre_activite WHERE date=%s", (jour,))
    pa = cur.fetchone()
    depense = None
    if pa and pa[0]:
        depense = {"kcal": round(float(pa[0])), "actives": round(float(pa[1])) if pa[1] is not None else None,
                   "maj": pa[2].isoformat() if pa[2] else None, "provisoire": jour >= datetime.date.today()}
    bilan = (apport["kcal"] - depense["kcal"]) if depense else None
    return {"jour": jour.isoformat(), "reglages": reg, "charge": ch, "objectif": objectif, "cibles": cibles,
            "apport": apport, "depense": depense, "bilan": bilan,
            "reste": (objectif["kcal"] - apport["kcal"]) if objectif["kcal"] else None}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/nutrition/jour")
def nutrition_jour(jour: str = None):
    try:
        d = datetime.date.fromisoformat(jour[:10]) if jour else datetime.date.today()
    except (TypeError, ValueError):
        raise HTTPException(400, "Date invalide (AAAA-MM-JJ).")
    with connexion() as conn, conn.cursor() as cur:
        return calculer(cur, d)


LIMITES = {"poids": (30, 200), "ecart": (-1000, 1000), "base_manuelle": (1000, 5000),
           "proteines_gkg": (0.8, 3.0), "lipides_gkg": (0.5, 2.0)}


@router.put("/api/nutrition/reglages")
def nutrition_reglages(payload: dict = Body(...)):
    """Champs acceptes : poids, but, ecart, base_manuelle, proteines_gkg, lipides_gkg (vide = valeur par defaut)."""
    noms = {nom: cle for cle, (nom, _) in REGLAGES.items()}
    valeurs = {}
    for nom, v in payload.items():
        if nom not in noms:
            raise HTTPException(400, f"Réglage inconnu : {nom}")
        if v in (None, ""):
            valeurs[noms[nom]] = None
            continue
        if nom == "but":
            if v not in BUTS:
                raise HTTPException(400, "But : prise, maintien ou perte.")
            valeurs[noms[nom]] = v
            continue
        x = _f(str(v).replace(",", "."))
        lo, hi = LIMITES[nom]
        if x is None or not lo <= x <= hi:
            raise HTTPException(400, f"{nom} : valeur entre {lo:g} et {hi:g}.")
        valeurs[noms[nom]] = str(x)
    # Changer de but remet l'ecart a la valeur par defaut de ce but, sauf si un ecart est fourni.
    if "nutri_but" in valeurs and "nutri_ecart" not in valeurs:
        valeurs["nutri_ecart"] = None
    with connexion() as conn, conn.cursor() as cur:
        for cle, v in valeurs.items():
            # Vide = valeur par defaut : on garde la ligne avec une valeur NULL (comme l'objectif fixe).
            cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) "
                        "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur", (cle, v))
        conn.commit()
        return lire_reglages(cur)
