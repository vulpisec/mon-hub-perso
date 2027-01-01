"""bilan.py — Bilan du mois (lot 63) : sommeil, sport, repas et depenses sur une page, avec ce qui a change.

Tout est calcule ici, par le code, a partir de ce que le hub a deja : aucune table, aucun reglage, aucun appel a
Navi ni a un modele. Le bilan contient les finances : il est reserve a ta session (acces.py le ferme aux jetons).

Periode comparee
  - mois termine : compare au mois d'avant, en entier ;
  - mois en cours : du 1er a aujourd'hui, compare aux memes jours du mois d'avant (sinon un total a mi-mois
    paraitrait toujours en baisse). Les repas s'arretent a hier : la journee en cours n'est pas finie.
Une comparaison n'est donnee que si elle a un sens : assez de nuits ou de jours notes des deux cotes, et des
donnees qui existaient deja au debut de la periode comparee. Sinon la page dit pourquoi.

Memes regles que le reste du hub : un trajet n'est pas une seance, la frequence cardiaque en natation n'est
jamais lue (charge au forfait), un score de sommeil a 0 n'est pas un score, un virement n'est ni une depense
ni un revenu.

Graphiques (lot 66) : chaque domaine donne aussi « graphes », prets a dessiner (js/bilan.js) :
  - parts    : un tout reparti (camembert) : phases de la nuit, sports, macros, categories de depenses ;
  - colonnes : une valeur par jour ou par semaine, avec la moyenne du mois quand elle a un sens ;
  - cumul    : depenses additionnees jour apres jour, a cote du mois compare.

Route :
  GET /api/bilan?mois=AAAA-MM   (sans mois : le mois en cours, ou le precedent pendant les 7 premiers jours)
"""
import calendar
import datetime
import re
import statistics

from fastapi import APIRouter, HTTPException

from db import connexion
import debrief
import finance
import navi
import nutrition
import sport_fit

router = APIRouter()

JOURS_DEBUT = 7              # au debut d'un mois, la page s'ouvre sur le mois qui vient de finir
MIN_JOURS = 5                # nuits ou jours notes au moins, des deux cotes, pour comparer des moyennes
MIN_NOTES = 3                # seances notees au moins, des deux cotes, pour comparer effort et forme
MAX_CHANGEMENTS, MAX_PAR_DOMAINE = 6, 2
INSECABLE = "\u202f"
MAX_PARTS = 6                # au-dela, un camembert ne se lit plus : les plus petites parts sont reunies


# ---------------------------------------------------------------------------
# Periodes
# ---------------------------------------------------------------------------
def _fin_de_mois(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _nom_mois(d):
    return f"{navi.MOIS[d.month - 1]} {d.year}"


def _le(d):
    return f"{'1er' if d.day == 1 else d.day} {navi.MOIS[d.month - 1]}"


def periodes(premier, auj):
    """-> (debut, fin, debut d'avant, fin d'avant, en cours ?)."""
    en_cours = (premier.year, premier.month) == (auj.year, auj.month)
    fin = auj if en_cours else _fin_de_mois(premier)
    fin_avant = premier - datetime.timedelta(days=1)
    avant = fin_avant.replace(day=1)
    if en_cours and fin < _fin_de_mois(premier):
        fin_avant = avant.replace(day=min(fin.day, fin_avant.day))
    return premier, fin, avant, fin_avant, en_cours


def _jours(a, b):
    return max(0, (b - a).days + 1)


def _instant(d):
    return datetime.datetime.combine(d, datetime.time(), tzinfo=navi.FUSEAU)


# ---------------------------------------------------------------------------
# Mise en forme : l'ecart est calcule sur les valeurs AFFICHEES, pour que la page tombe toujours juste
# ---------------------------------------------------------------------------
def nombre(v, dec=0):
    return f"{v:,.{dec}f}".replace(",", INSECABLE).replace(".", ",")


def _signe(v, texte):
    return ("+" if v > 0 else "−") + texte


def _format(genre, v):
    """-> valeur arrondie comme elle s'affiche, et son texte."""
    if genre == "duree":                                    # secondes
        m = round(v / 60)
        return m, navi._hm(m * 60)
    if genre == "heure":                                    # minutes depuis 18:00
        m = round(v)
        h = (m + 18 * 60) % (24 * 60)
        return m, f"{h // 60:02d}:{h % 60:02d}"
    if genre == "regularite":
        return round(v), f"± {round(v)} min"
    dec, unite = {"euros": (0, " €"), "km": (1, " km"), "m": (0, " m"), "g": (0, " g"), "kcal": (0, " kcal"), "ms": (0, " ms"),
                  "bpm": (0, " bpm"), "score": (0, "/100"), "sur10": (1, "/10"), "sur5": (1, "/5"), "nb": (0, "")}[genre]
    r = round(v, dec) + 0.0                                  # + 0.0 : jamais « -0 »
    return r, nombre(r, dec) + unite


def _ecart(genre, d):
    if not d:
        return "pareil"
    if genre == "heure":
        return f"{navi._hm(abs(d) * 60)} plus {'tard' if d > 0 else 'tôt'}"
    if genre in ("duree", "regularite"):
        return _signe(d, navi._hm(abs(d) * 60))
    texte = _format(genre, abs(d))[1]
    return _signe(d, re.sub(r"/\d+$", "", texte))


def ligne(nom, genre, v, avant, seuil=None, relatif=0.0, phrase=None):
    """Une ligne du bilan. « seuil » : ecart a partir duquel le changement merite d'etre dit, avec « relatif »
    (part de la valeur d'avant) quand un ecart fixe ne suffit pas. « poids » classe les changements entre eux."""
    if v is None:
        return None
    x, texte = _format(genre, v)
    out = {"nom": nom, "valeur": texte, "avant": None, "ecart": None, "change": False}
    if avant is not None:
        y, texte_avant = _format(genre, avant)
        d = round(x - y, 1)
        out.update(avant=texte_avant, ecart=_ecart(genre, d))
        limite = max(seuil or 0, relatif * abs(y))
        if seuil is not None and abs(d) >= limite:
            out.update(change=True, poids=abs(d) / limite, phrase=f"{phrase or nom} : {texte}, contre {texte_avant} ({out['ecart']})")
    return out


def _trop_tard(premiere, debut_avant):
    """Des donnees commencees en cours de periode : un total d'avant serait incomplet, donc trompeur."""
    return premiere is None or premiere > debut_avant + datetime.timedelta(days=6)


def _depuis(quoi, premiere, debut_avant):
    return f"Pas de comparaison : {quoi} dans le hub commencent le {_le(premiere)} {premiere.year}." if premiere and _trop_tard(premiere, debut_avant) else None


# ---------------------------------------------------------------------------
# Graphiques : longueurs, reperes et textes tout faits
# ---------------------------------------------------------------------------
def _axe(maxi, genre, pas):
    """Reperes ronds, quatre au plus, et le haut du graphique : {"max", "axe": [[valeur, texte]]}."""
    p = next((x for x in pas if maxi <= 4 * x), None) or pas[-1] * -(-maxi // (4 * pas[-1]))
    n = max(1, -(-maxi // p))
    texte = lambda v: f"{v // 3600:.0f} h" if genre == "duree" else nombre(v) if genre == "kcal" else _format(genre, v)[1]
    return {"max": max(maxi, 1), "axe": [[p * i, texte(p * i)] for i in range(1, int(n) + 1) if p * i <= maxi]}


def _parts(titre, legende, genre, total, parts):
    """« parts » : [{nom, cle ou couleur, v, texte, ecart}], dans l'ordre d'affichage."""
    somme = sum(x["v"] for x in parts)
    if somme <= 0:
        return None
    out = [{**x, "part": round(x["v"] / somme, 4), "pourcent": f"{round(x['v'] / somme * 100)} %"} for x in parts if x["v"] > 0]
    return {"type": "parts", "titre": titre, "centre": _format(genre, total)[1], "legende": legende, "parts": out}


def _colonnes_jours(titre, genre, valeurs, debut, fin, pas, cle):
    """Une colonne par jour, du 1er a la fin de la periode ; « valeurs » = {jour: v}. Un jour sans donnee reste vide."""
    connus = [v for v in valeurs.values() if v]
    if len(connus) < 2:
        return None
    moyenne = sum(connus) / len(connus)
    colonnes = []
    for i in range(_jours(debut, fin)):
        d = debut + datetime.timedelta(days=i)
        v = valeurs.get(d) or 0
        colonnes.append({"nom": str(d.day), "titre": _le(d), "texte": _format(genre, v)[1] if v else "rien d'enregistré", "piles": [[cle, v]] if v else []})
    return {"type": "colonnes", "titre": titre, **_axe(max(connus), genre, pas), "moyenne": [moyenne, "moyenne " + _format(genre, moyenne)[1]], "colonnes": colonnes}


# ---------------------------------------------------------------------------
# Sommeil (une nuit est datee du matin du reveil)
# ---------------------------------------------------------------------------
def _nuits(cur, a, b):
    cur.execute("""SELECT s.date, s.debut, s.fin, s.duree_s, s.score, r.rmssd_ms, r.hr_avg, r.rri_ms, s.deep_s, s.light_s, s.rem_s
                   FROM montre_sommeil s LEFT JOIN montre_recharge r ON r.date = s.date
                   WHERE s.date BETWEEN %s AND %s ORDER BY s.date""", (a, b))
    l = cur.fetchall()
    # Comme Navi : un debut entre 06:00 et 18:00 (sieste, montre posee) ne compte pas dans les heures de coucher.
    vraies = [x for x in l if x[1] and not 6 <= x[1].astimezone(navi.FUSEAU).hour < 18]
    couchers = [navi._minutes_coucher(x[1]) for x in vraies]
    m = navi._moyenne
    return {"n": len(l), "duree": m(x[3] or None for x in l), "score": m(x[4] or None for x in l),
            "coucher": m(couchers), "lever": m(navi._minutes_coucher(x[2]) for x in vraies if x[2]),
            "regularite": statistics.pstdev(couchers) if len(couchers) >= MIN_JOURS else None,
            "vfc": m(x[5] for x in l), "fc": m(navi._fc_nuit(x[6], x[7]) for x in l),
            "durees": {x[0]: float(x[3]) for x in l if x[3]}, "phases": [x[8:11] for x in l if x[8] and x[9] and x[10]]}


def _sommeil(cur, p):
    debut, fin, avant, fin_avant, _ = p
    n, v = _nuits(cur, debut, fin), _nuits(cur, avant, fin_avant)
    if not n["n"]:
        return {"resume": "Aucune nuit enregistrée", "lignes": [], "notes": []}
    comparer = n["n"] >= MIN_JOURS and v["n"] >= MIN_JOURS
    g = lambda k: v[k] if comparer else None
    notes = [] if comparer else [f"Pas de comparaison : il faut au moins {MIN_JOURS} nuits de chaque côté "
                                 f"({n['n']} ce mois-ci, {v['n']} avant)."]
    phases = None
    if n["phases"]:
        moy = [sum(x[i] for x in n["phases"]) / len(n["phases"]) for i in range(3)]
        moy_avant = [sum(x[i] for x in v["phases"]) / len(v["phases"]) for i in range(3)] if comparer and len(v["phases"]) >= MIN_JOURS else [None] * 3
        phases = _parts("Phases d'une nuit moyenne", "endormi", "duree", sum(moy), [
            {"nom": nom, "cle": cle, "v": moy[i], "texte": _format("duree", moy[i])[1], "ecart": ligne(nom, "duree", moy[i], moy_avant[i])["ecart"]}
            for i, (nom, cle) in enumerate((("Profond", "profond"), ("Léger", "leger"), ("Paradoxal", "rem")))])
    graphes = [_colonnes_jours("Durée de chaque nuit", "duree", n["durees"], debut, fin, (3600, 7200, 4 * 3600), "sommeil"), phases]
    return {"resume": f"{n['n']} nuit{'s' if n['n'] > 1 else ''} sur {_jours(debut, fin)}", "notes": notes, "graphes": graphes,
            "reperes": ["Durée moyenne", "Score moyen", "Coucher moyen"], "lignes": [
        ligne("Durée moyenne", "duree", n["duree"], g("duree"), 15, phrase="Nuit moyenne"),
        ligne("Score moyen", "score", n["score"], g("score"), 4, phrase="Score de sommeil"),
        ligne("Coucher moyen", "heure", n["coucher"], g("coucher"), 20),
        ligne("Lever moyen", "heure", n["lever"], g("lever"), 20),
        ligne("Régularité du coucher", "regularite", n["regularite"], g("regularite"), 15),
        ligne("VFC de la nuit", "ms", n["vfc"], g("vfc"), 3, 0.08),
        ligne("FC de la nuit", "bpm", n["fc"], g("fc"), 3)]}


# ---------------------------------------------------------------------------
# Sport
# ---------------------------------------------------------------------------
def _seances(cur, a, b):
    bornes, _ = sport_fit._bornes_fc(sport_fit._parametres(cur))
    cur.execute("""SELECT sport, debut, type_seance, ressenti_effort, ressenti_forme,
                          jsonb_build_object('duree_mouvement_s', resume->'duree_mouvement_s', 'distance_m', resume->'distance_m',
                              'd_plus', resume->'d_plus', 'hist_fc', CASE WHEN sport <> 'natation' THEN resume->'hist_fc' END)
                   FROM fit_seance WHERE debut >= %s AND debut < %s ORDER BY debut""",
                (_instant(a), _instant(b + datetime.timedelta(days=1))))
    out = []
    for sport, debut, typ, effort, forme, r in cur.fetchall():
        s = {"sport": sport, "debut": debut.astimezone(navi.FUSEAU), "type": typ, "r": r, "effort": effort, "forme": forme,
             "duree": r.get("duree_mouvement_s") or 0, "m": r.get("distance_m") or 0, "d_plus": r.get("d_plus") or 0,
             "charge": sport_fit.charge_seance(sport, r, bornes, typ)}
        s["trajet"] = debrief.est_trajet(s)
        out.append(s)
    return out


def _sport(cur, p):
    debut, fin, avant, fin_avant, _ = p
    tout, tout_avant = _seances(cur, debut, fin), _seances(cur, avant, fin_avant)
    cur.execute("SELECT min(debut) FROM fit_seance")
    premiere = sport_fit._jour_local(cur.fetchone()[0])
    comparer = not _trop_tard(premiere, avant)
    l, v = [s for s in tout if not s["trajet"]], [s for s in tout_avant if not s["trajet"]]
    if not tout and not (comparer and tout_avant):
        return {"resume": "Aucune séance", "lignes": [], "notes": [], "sports": []}
    total = lambda liste, k: sum(s[k] or 0 for s in liste)
    g = lambda liste, k: total(liste, k) if comparer else None

    def notes_moyennes(k):
        a, b = [s[k] for s in l if s[k]], [s[k] for s in v if s[k]]
        return navi._moyenne(a), navi._moyenne(b) if comparer and min(len(a), len(b)) >= MIN_NOTES else None

    lignes = [ligne("Séances", "nb", len(l), len(v) if comparer else None, 3, 0.25),
              ligne("Temps", "duree", total(l, "duree"), g(v, "duree"), 45, 0.15, "Temps de sport"),
              ligne("Dénivelé", "m", total(l, "d_plus"), g(v, "d_plus"), 150, 0.25, "Dénivelé positif")
              if total(l, "d_plus") or total(v, "d_plus") else None]
    notes = [_depuis("tes séances", premiere, avant)]
    # Meme total que la page Tendances : trajets compris.
    sans = sum(1 for s in tout if s["charge"] is None)
    if any(s["charge"] for s in tout):
        lignes.append(ligne("Charge, trajets compris", "nb", total(tout, "charge"), g(tout_avant, "charge"), 50, 0.2, "Charge d'entraînement"))
        if sans:
            notes.append(f"Charge inconnue pour {sans} séance{'s' if sans > 1 else ''} ou trajet{'s' if sans > 1 else ''} sans fréquence cardiaque.")
    lignes.append(ligne("Effort ressenti", "sur10", *notes_moyennes("effort"), 1))
    lignes.append(ligne("Forme après séance", "sur5", *notes_moyennes("forme"), 0.7))
    trajets = [s for s in tout if s["trajet"]]
    if trajets:
        notes.append(f"{len(trajets)} trajet{'s' if len(trajets) > 1 else ''} à part : {nombre(total(trajets, 'm') / 1000, 1)} km.")
    if l:
        s = max(l, key=lambda s: s["duree"])
        km = f"{nombre(s['m'] / 1000, 1)} km, " if s["m"] else ""
        notes.append(f"Plus longue séance : {sport_fit.LIBELLES_SPORT.get(s['sport'], s['sport']).lower()}, {km}{navi._hm(s['duree'])}, le {_le(s['debut'].date())}.")
    sports = []
    for cle in SPORTS:
        a, b = [s for s in l if s["sport"] == cle], [s for s in v if s["sport"] == cle] if comparer else []
        if not a and not b:
            continue
        nom = sport_fit.LIBELLES_SPORT.get(cle, cle)
        metres = total(a, "m") or total(b, "m")
        x = (ligne(nom, "km", total(a, "m") / 1000, g(b, "m") / 1000 if comparer else None, 2 if cle == "natation" else 10, 0.25) if metres
             else ligne(nom, "duree", total(a, "duree"), g(b, "duree"), 45, 0.25))
        x["detail"] = f"{len(a)} séance{'s' if len(a) > 1 else ''}" + (f", {navi._hm(total(a, 'duree'))}" if a else "")
        sports.append(x)
    return {"resume": f"{len(l)} séance{'s' if len(l) > 1 else ''}", "lignes": lignes, "notes": notes, "sports": sports,
            "reperes": ["Séances", "Temps", "Dénivelé"], "graphes": [_semaines_sport(l, debut, fin), _repartition_sport(l, v if comparer else None)]}


SPORTS = ("course", "velo", "natation", "autre")


def _par_sport(liste):
    return {c: sum(s["duree"] for s in liste if (s["sport"] if s["sport"] in SPORTS else "autre") == c) for c in SPORTS}


def _repartition_sport(l, v):
    ici, la = _par_sport(l), _par_sport(v) if v is not None else {}
    return _parts("Temps par sport", "de sport", "duree", sum(ici.values()), [
        {"nom": sport_fit.LIBELLES_SPORT[c], "cle": c, "v": ici[c], "texte": _format("duree", ici[c])[1],
         "ecart": ligne(c, "duree", ici[c], la.get(c))["ecart"]} for c in SPORTS])


def _semaines_sport(l, debut, fin):
    """Temps de sport de chaque semaine (du lundi au dimanche), coupee aux bords du mois."""
    colonnes, a = [], debut
    while a <= fin:
        b = min(a + datetime.timedelta(days=6 - a.weekday()), fin)
        t = _par_sport([s for s in l if a <= s["debut"].date() <= b])
        colonnes.append({"nom": f"{a.day}–{b.day}" if b > a else str(a.day), "titre": f"Du {_le(a)} au {_le(b)}" if b > a else _le(a).capitalize(),
                         "texte": navi._hm(sum(t.values())) + (" : " + ", ".join(f"{sport_fit.LIBELLES_SPORT[c].lower()} {navi._hm(t[c])}" for c in SPORTS if t[c]) if any(t.values()) else ""),
                         "piles": [[c, t[c]] for c in SPORTS if t[c]]})
        a = b + datetime.timedelta(days=1)
    maxi = max(sum(x[1] for x in c["piles"]) for c in colonnes)
    return {"type": "colonnes", "titre": "Temps par semaine", **_axe(maxi, "duree", (3600, 7200, 4 * 3600, 6 * 3600)), "moyenne": None, "colonnes": colonnes} if maxi else None


# ---------------------------------------------------------------------------
# Repas : moyennes sur les jours ou des repas sont notes
# ---------------------------------------------------------------------------
def _journees(cur, a, b):
    if b < a:
        return []
    cur.execute("""SELECT j.jour, sum(j.kcal), sum(j.proteines), sum(j.glucides), sum(j.lipides),
                          (SELECT kcal_total FROM montre_activite p WHERE p.date = j.jour)
                   FROM journal_alim j WHERE j.jour BETWEEN %s AND %s GROUP BY j.jour
                   HAVING sum(j.kcal) > 0 ORDER BY j.jour""", (a, b))
    return cur.fetchall()


KCAL_G = ((2, 4), (3, 4), (4, 9))        # colonne de _journees, calories par gramme


def _repas(cur, p):
    debut, fin, avant, fin_avant, en_cours = p
    if en_cours:
        fin -= datetime.timedelta(days=1)
        if fin_avant < debut - datetime.timedelta(days=1):       # memes jours des deux cotes
            fin_avant -= datetime.timedelta(days=1)
    l, v = _journees(cur, debut, fin), _journees(cur, avant, fin_avant)
    if not l:
        return {"resume": "Aucun repas noté", "lignes": [], "notes": []}
    comparer = len(l) >= MIN_JOURS and len(v) >= MIN_JOURS
    m = lambda liste, i: navi._moyenne(x[i] for x in liste)
    g = lambda i: m(v, i) if comparer else None
    solde = lambda liste: navi._moyenne(float(x[1]) - float(x[5]) for x in liste if x[5])
    mesures = sum(1 for x in l if x[5])
    notes = [] if comparer else [f"Pas de comparaison : il faut au moins {MIN_JOURS} jours notés de chaque côté ({len(l)} ce mois-ci, {len(v)} avant)."]
    s, s_avant = solde(l), solde(v) if comparer and min(mesures, sum(1 for x in v if x[5])) >= MIN_JOURS else None
    lignes = [ligne("Calories par jour", "kcal", m(l, 1), g(1), 100, 0.05), ligne("Protéines par jour", "g", m(l, 2), g(2), 10),
              ligne("Glucides par jour", "g", m(l, 3), g(3), 30), ligne("Lipides par jour", "g", m(l, 4), g(4), 10)]
    if s is not None:
        # Un solde peut etre negatif : le signe fait partie de la valeur.
        x = ligne("Mangé moins dépensé, par jour", "kcal", s, s_avant)
        for k, val in (("valeur", s), ("avant", s_avant)):
            if val is not None and round(val):
                x[k] = _signe(val, nombre(abs(val)) + " kcal")
        lignes.append(x)
        notes.append(f"Mangé moins dépensé : sur les {mesures} jours où la montre donne ta dépense.")
    reg = nutrition.lire_reglages(cur)
    if reg["poids"] and reg["proteines_gkg"]:
        cible = round(reg["proteines_gkg"] * reg["poids"])
        atteints = sum(1 for x in l if (x[2] or 0) >= cible)
        notes.append(f"Ta cible actuelle de {cible} g de protéines : atteinte {atteints} jour{'s' if atteints > 1 else ''} sur {len(l)}.")
    return {"resume": f"{len(l)} jour{'s' if len(l) > 1 else ''} noté{'s' if len(l) > 1 else ''} sur {_jours(debut, fin)}", "lignes": lignes, "notes": notes,
            "reperes": ["Calories par jour", "Protéines par jour", "Mangé moins dépensé, par jour"],
            "graphes": [_colonnes_jours("Calories de chaque jour", "kcal", {x[0]: float(x[1]) for x in l}, debut, fin, (500, 1000, 2000), "repas"),
                        _parts("D'où viennent tes calories", "calculées sur les macros", "kcal", sum(float(m(l, i) or 0) * k for i, k in KCAL_G), [
                            {"nom": nom, "cle": cle, "v": float(m(l, i) or 0) * k, "texte": _format("g", m(l, i) or 0)[1] + " par jour",
                             "ecart": ligne(nom, "g", m(l, i) or 0, g(i))["ecart"]}
                            for (i, k), nom, cle in zip(KCAL_G, ("Protéines", "Glucides", "Lipides"), ("mac-p", "mac-g", "mac-l"))])]}


# ---------------------------------------------------------------------------
# Depenses (tous les comptes, virements exclus, comme la page Finance)
# ---------------------------------------------------------------------------
def _mouvements(cur, a, b):
    cur.execute(f"""SELECT m.type, m.categorie_id, c.nom, c.couleur, sum(m.montant), b.montant
                   FROM finance_mouvement m LEFT JOIN finance_categorie c ON c.id = m.categorie_id
                   LEFT JOIN finance_budget b ON b.categorie_id = m.categorie_id
                   WHERE {finance.MOIS} BETWEEN %s AND %s GROUP BY 1, 2, 3, 4, 6""", (a, b))
    total, cats = {"depense": 0.0, "revenu": 0.0}, {}
    for typ, cid, nom, couleur, montant, budget in cur.fetchall():
        total[typ] += float(montant)
        if typ == "depense":
            cats[cid] = {"nom": nom if cid is not None else "Sans catégorie", "couleur": (couleur if cid is not None else None) or finance.SANS_CATEGORIE,
                         "montant": float(montant), "budget": float(budget) if budget is not None else None}
    return total, cats


def _finance(cur, p):
    debut, fin, avant, fin_avant, en_cours = p
    cur.execute(f"SELECT min(m.date_op), count(*) FILTER (WHERE {finance.MOIS} > %s AND {finance.MOIS} <= %s) FROM finance_mouvement m", (fin, _fin_de_mois(debut)))
    premiere, a_venir = cur.fetchone()
    comparer = not _trop_tard(premiere, avant)
    (t, cats), (t_avant, cats_avant) = _mouvements(cur, debut, fin), _mouvements(cur, avant, fin_avant)
    if not any(t.values()) and not (comparer and any(t_avant.values())):
        return {"resume": "Aucun mouvement", "lignes": [], "notes": [], "categories": []}
    g = lambda k: t_avant[k] if comparer else None
    reste, reste_avant = t["revenu"] - t["depense"], t_avant["revenu"] - t_avant["depense"]
    x = ligne("Reste", "euros", reste, reste_avant if comparer else None)
    lignes = [ligne("Dépenses", "euros", t["depense"], g("depense"), 50, 0.1), ligne("Revenus", "euros", t["revenu"], g("revenu"), 50, 0.1), x]
    for k, val in (("valeur", reste), ("avant", reste_avant if comparer else None)):
        if val is not None and round(val) < 0:
            x[k] = "−" + nombre(abs(val)) + " €"
    vide = {"montant": 0.0, "budget": None}
    toutes = dict(cats) if not comparer else {**cats_avant, **cats}
    categories = []
    for cid, c in toutes.items():
        ici, la = cats.get(cid, vide)["montant"], cats_avant.get(cid, vide)["montant"]
        y = ligne(c["nom"], "euros", ici, la if comparer else None, 40, 0.25, f"Dépenses « {c['nom']} »")
        budget = c["budget"]
        y.update(montant=round(ici, 2), montant_avant=round(la, 2) if comparer else None, couleur=c["couleur"],
                 depasse=f"budget de {nombre(budget)} € dépassé" if budget and ici > budget + 0.005 else None)
        categories.append(y)
    categories.sort(key=lambda c: (-c["montant"], -(c["montant_avant"] or 0), c["nom"]))
    notes = [_depuis("tes mouvements", premiere, avant)]
    if any(c["depasse"] for c in categories):
        notes.append("Les budgets sont ceux réglés aujourd'hui.")
    if en_cours and a_venir:
        notes.append(f"{a_venir} mouvement{'s' if a_venir > 1 else ''} daté{'s' if a_venir > 1 else ''} d'ici la fin du mois : pas encore compté{'s' if a_venir > 1 else ''}.")
    return {"resume": f"{nombre(t['depense'])} € dépensés", "lignes": lignes, "notes": notes, "categories": categories,
            "reperes": ["Dépenses", "Revenus", "Reste"],
            "graphes": [_cumul(cur, p, comparer), _repartition_depenses(categories, t["depense"])]}


def _repartition_depenses(categories, total):
    l = [{"nom": c["nom"], "couleur": c["couleur"], "v": c["montant"], "texte": c["valeur"], "ecart": c["ecart"]} for c in categories if c["montant"] > 0]
    if len(l) > MAX_PARTS:
        autres = l[MAX_PARTS - 1:]
        somme = sum(x["v"] for x in autres)
        l = l[:MAX_PARTS - 1] + [{"nom": f"{len(autres)} autres catégories", "cle": "divers", "v": somme, "texte": _format("euros", somme)[1], "ecart": None}]
    return _parts("Dépenses par catégorie", "dépensés", "euros", total, l)


def _cumul(cur, p, comparer):
    """Depenses additionnees jour apres jour. Le mois compare est trace en entier, pour voir comment il a fini."""
    debut, fin, avant, _, _ = p

    def courbe(a, b):
        cur.execute(f"SELECT {finance.MOIS}, sum(montant) FROM finance_mouvement m WHERE type='depense' AND {finance.MOIS} BETWEEN %s AND %s GROUP BY 1", (a, b))
        jours, total, out = dict(cur.fetchall()), 0.0, []
        for i in range(_jours(a, b)):
            total += float(jours.get(a + datetime.timedelta(days=i), 0))
            out.append([round(total, 2), _format("euros", total)[1]])
        return out

    ici, la = courbe(debut, fin), courbe(avant, _fin_de_mois(avant)) if comparer else None
    maxi = max(ici[-1][0], la[-1][0] if la else 0)
    if not maxi:
        return None
    return {"type": "cumul", "titre": "Dépenses au fil du mois", **_axe(maxi, "euros", (50, 100, 250, 500, 1000, 2500, 5000)),
            "jours": max(_fin_de_mois(debut).day, len(la or [])), "ici": ici, "avant": la,
            "nom": navi.MOIS[debut.month - 1].capitalize(), "nom_avant": navi.MOIS[avant.month - 1].capitalize()}


# ---------------------------------------------------------------------------
# Le bilan
# ---------------------------------------------------------------------------
DOMAINES = (("sommeil", "Sommeil", _sommeil), ("sport", "Sport", _sport), ("repas", "Repas", _repas), ("finance", "Dépenses", _finance))


def _premier_mois(cur):
    cur.execute("""SELECT least((SELECT min(date) FROM montre_sommeil), (SELECT min(debut)::date FROM fit_seance),
                                (SELECT min(jour) FROM journal_alim), (SELECT min(date_op) FROM finance_mouvement))""")
    return cur.fetchone()[0]


def changements(domaines):
    """Les ecarts les plus nets, classes par rapport a leur seuil ; pas plus de deux par domaine. Des faits, sans avis."""
    out = []
    for d in domaines:
        l = [x for k in ("lignes", "sports", "categories") for x in d.get(k, []) if x["change"]]
        l.sort(key=lambda x: -x["poids"])
        out += [{"domaine": d["cle"], "texte": x["phrase"], "poids": x["poids"]} for x in l[:MAX_PAR_DOMAINE]]
    out.sort(key=lambda x: -x["poids"])
    return [{"domaine": x["domaine"], "texte": x["texte"]} for x in out[:MAX_CHANGEMENTS]]


def calculer(premier, auj):
    p = periodes(premier, auj)
    debut, fin, avant, fin_avant, en_cours = p
    domaines = []
    for cle, nom, fonction in DOMAINES:
        # Une connexion par domaine : si l'un echoue, les autres restent justes.
        try:
            with connexion() as conn, conn.cursor() as cur:
                d = fonction(cur, p)
        except Exception as e:
            print("Bilan :", cle, "en échec :", e)
            d = {"resume": "Indisponible pour l'instant", "lignes": [], "notes": [], "erreur": True}
        d["lignes"] = [x for x in d["lignes"] if x]
        d["notes"] = [x for x in d["notes"] if x]
        d["graphes"] = [x for x in d.get("graphes", []) if x]
        domaines.append({"cle": cle, "nom": nom, "reperes": [], **d})
    ch = changements(domaines)
    for d in domaines:
        for x in d["lignes"] + d.get("sports", []) + d.get("categories", []):
            x.pop("poids", None), x.pop("phrase", None)
    nom_avant = navi.MOIS[avant.month - 1]
    compare = (f"à {_nom_mois(avant)}" if fin_avant == _fin_de_mois(avant)
               else "aux mêmes jours " + ("d'" if nom_avant[0] in "ao" else "de ") + nom_avant)
    periode = "Mois complet" if not en_cours else f"Du 1er au {_le(fin)}" if fin.day > 1 else f"Le {_le(fin)}"
    return {"mois": f"{debut:%Y-%m}", "titre": _nom_mois(debut).capitalize(), "en_cours": en_cours,
            "periode": periode, "compare": compare,
            "changements": ch, "domaines": domaines}


@router.get("/api/bilan")
def bilan(mois: str = ""):
    auj = navi._aujourd_hui()
    ce_mois = auj.replace(day=1)
    if mois:
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", mois):
            raise HTTPException(400, "Mois invalide (AAAA-MM).")
        premier = datetime.date(int(mois[:4]), int(mois[5:]), 1)
        if premier > ce_mois:
            raise HTTPException(400, "Ce mois n'a pas commencé.")
    else:
        premier = ce_mois if auj.day > JOURS_DEBUT else (ce_mois - datetime.timedelta(days=1)).replace(day=1)
    out = calculer(premier, auj)
    with connexion() as conn, conn.cursor() as cur:
        plus_ancien = _premier_mois(cur)
    precedent, suivant = (premier - datetime.timedelta(days=1)).replace(day=1), _fin_de_mois(premier) + datetime.timedelta(days=1)
    out["precedent"] = f"{precedent:%Y-%m}" if plus_ancien and _fin_de_mois(precedent) >= plus_ancien else None
    out["suivant"] = f"{suivant:%Y-%m}" if suivant <= ce_mois else None
    return out
