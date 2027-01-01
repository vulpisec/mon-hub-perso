"""plan_sport.py — lit le vrai plan d'entrainement de l'utilisateur (lot 48) : la note « Sport/calendrier.md » du coffre
Obsidian et les fiches de seances qu'elle cite. Lecture seule, aucun modele.

Tout ce qui depend de l'utilisateur (seances, durees, jours, semaines legeres) est donc dans ses notes : il les change,
Navi suit. Une ligne non comprise est signalee telle quelle (« incompris »), jamais devinee.

Le tableau de chaque semaine donne le jour, la seance prevue et la case « Fait » (seance faite ou sautee : ignoree).
La colonne « Commentaire », les notes et les bilans peuvent parler de sante et ne sont ni recopies,
ni affiches, ni envoyes. Une seule exception : dans les notes d'une semaine, une phrase avec « suspendu » coupe
les sports qu'elle nomme cette semaine-la ; seul ce fait est retenu, pas la phrase.
"""
import datetime
import posixpath
import re

import navi

NOTE = "Sport/calendrier.md"
JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MOIS = (("janv", 1), ("fevr", 2), ("mars", 3), ("avr", 4), ("mai", 5), ("juin", 6), ("juil", 7), ("aout", 8),
        ("sept", 9), ("oct", 10), ("nov", 11), ("dec", 12))
SPORTS = {"natation": "natation", "course": "course", "velo": "velo", "calisthenie": "calisthenie", "escalade": "escalade"}
NOMS = {"natation": "Natation", "course": "Course", "velo": "Vélo", "calisthenie": "Calisthénie", "escalade": "Escalade"}
MIN_PAR_KM = 7.5                    # course facile, pour un trajet donne en kilometres
_LIEN = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_JOUR = re.compile(r"^\W*(" + "|".join(JOURS) + r")\s+(\d{1,2})(?:er)?\s+([a-z]+)")
_DURE = re.compile(r"fractionne|\bcotes\b|\bseuil\b|\btest\b|simulation")


# Ce qui n'est pas une seance et n'a pas a etre signale.
_NEUTRE = re.compile(r"^\W*(repos|option|aller\b|retour\b|tram|a pied|marche|mobilite|recuperation|etape|depart|trajet vers|$)")
_ANNULE = re.compile(r"\bannule|\bsuspendu|\breportee? (au|a)\b|\bpas de (seance|course|velo|natation)")


def _plat(t):
    return navi._sans_accents(t or "").lower()


def note():
    """(chemin, texte, date de modification) du calendrier dans le coffre, ou None. « Sport » peut etre dans un dossier."""
    r = navi._requete("""SELECT chemin, contenu, mtime FROM obsidian_note WHERE chemin = %s OR chemin LIKE %s
                         ORDER BY length(chemin) LIMIT 1""", (NOTE, "%/" + NOTE))
    return (r[0][0], r[0][1], datetime.datetime.fromtimestamp(r[0][2], navi.FUSEAU)) if r else None


def _date(cellule, repere):
    """« Mardi 5 janv. » -> date. L'annee n'est pas ecrite : la plus proche ou ce jour tombe bien un mardi."""
    m = _JOUR.match(_plat(cellule))
    mois = next((n for nom, n in MOIS if m and m.group(3).startswith(nom)), None)
    if not mois:
        return None
    dates = []
    for annee in (repere.year - 1, repere.year, repere.year + 1):
        try:
            d = datetime.date(annee, mois, int(m.group(2)))
        except ValueError:
            continue
        if d.weekday() == JOURS.index(m.group(1)):
            dates.append(d)
    return min(dates, key=lambda d: abs((d - repere).days), default=None)


def duree(texte):
    """Duree la plus longue ecrite (« 45 min-1 h », « 1 h 15 »), en minutes, ou None. « 6×1 min » est une repetition."""
    t, out = _plat(texte), []
    t = re.sub(r"\d+\s*[×x]\s*\d+\s*(min|s|h|km|m)\b(\s*\d+\b)?", " ", t)
    for m in re.finditer(r"(\d+)\s*h(?![a-z])\s*(\d{2})?|(\d+)\s*min\b", t):
        out.append(int(m.group(1)) * 60 + int(m.group(2) or 0) if m.group(1) else int(m.group(3)))
    return max(out, default=None)


def _seance(morceau):
    """Un bout de cellule -> seance, None (repos, tram, option, annulee...) ou texte non compris."""
    morceau = re.sub(r"~~.*?~~\s*→?", "", morceau).strip()
    lien = _LIEN.search(morceau)
    texte = " ".join(_LIEN.sub(r"\1", morceau).replace("**", "").split())
    p = re.sub(r"[;,.] option\b.*", "", _plat(texte))
    m = re.match(r"([a-z]+)", p)
    sport = SPORTS.get(m.group(1)) if m else None
    if _NEUTRE.match(p) or _ANNULE.search(p):
        return None
    if not sport:
        return texte
    trajet = sport in ("course", "velo") and bool(re.search(r"\b(aller|retour|trajets?)\b", p)) and not lien
    minutes = duree(texte)
    if minutes is None and trajet:
        km = re.search(r"(\d+(?:[.,]\d+)?)\s*km", re.sub(r"\d+\s*[×x]\s*", "", p))
        minutes = round(float(km.group(1).replace(",", ".")) * MIN_PAR_KM) if km else None
    interieur = "home trainer" in p or "home-trainer" in p
    return {"sport": sport, "texte": texte, "lien": lien.group(2) if lien else None, "minutes": minutes, "trajet": trajet,
            "interieur": interieur, "dure": bool(_DURE.search(_plat(lien.group(1)) if lien else re.sub(r"\bau lieu\b.*|\bsans\b.*", "", p))),
            "heure": ("18:30" if interieur or "retour a la maison" in p else "08:15" if trajet
                      else "12:30" if "midi" in p or sport == "natation" else None)}


def _suspendus(bloc):
    """Sports qu'une phrase des notes de la semaine dit suspendus ; aucun sport nomme : tous."""
    out = set()
    for ligne in bloc:
        if ligne.lstrip().startswith("|"):
            continue
        for phrase in re.split(r"(?<=[.!?])\s+", _plat(ligne)):
            if "suspendu" in phrase and not re.search(r"plus suspendu|n'est pas suspendu|ne sont pas suspendu", phrase):
                out |= {s for s in SPORTS if s in phrase} or set(SPORTS)
    return out


_TYPES_SEMAINE = (("allegee", re.compile(r"alleg|\brecup|decharge")), ("affutage", re.compile(r"affutage")), ("repos", re.compile(r"\brepos\b")))


def _type_semaine(titre):
    """« Semaine du 25 janv. au 31 janv. (semaine allégée) » -> « allegee » ; None si le titre n'en dit rien."""
    return next((t for t, mots in _TYPES_SEMAINE if mots.search(_plat(titre))), None)


def lire(debut, fin, tout=False):
    """-> {"note": chemin, "modifiee": date, "jours": {date: [seances]}, "incompris": {date: [textes]}, "types": {lundi: type}} ou None
    si la note n'est pas dans le coffre. Un jour absent du plan n'est pas dans « jours » ; un jour de repos y est, avec une liste vide.
    « tout » : garde aussi les seances deja cochees, avec leur case dans « case » (☑ faite, ☒ sautee, vide sinon)."""
    n = note()
    if not n:
        return None
    chemin, texte, modifiee = n
    jours, incompris, types, base = {}, {}, {}, posixpath.dirname(chemin)
    for bloc in re.split(r"(?m)^## ", texte)[1:]:
        lignes = bloc.split("\n")
        coupes, tableau = None, False
        for ligne in lignes:
            tableau = tableau or "seance prevue" in _plat(ligne)       # pas le tableau des echeances
            cellules = [c.strip() for c in ligne.strip().strip("|").split("|")] if ligne.lstrip().startswith("|") else []
            jour = _date(cellules[0], debut) if tableau and len(cellules) >= 2 else None
            if not jour or not debut <= jour <= fin:
                continue
            if coupes is None:
                coupes = _suspendus(lignes)
                if _type_semaine(lignes[0]):
                    types[jour - datetime.timedelta(days=jour.weekday())] = _type_semaine(lignes[0])
            case = cellules[2][:1] if len(cellules) > 2 and cellules[2][:1] in ("☑", "☒") else ""
            lus = [] if case and not tout else [s for s in map(_seance, re.split(r"<br\s*/?>", cellules[1])) if s]
            seances = [s for s in lus if isinstance(s, dict) and s["sport"] not in coupes]
            if any(isinstance(s, str) for s in lus):
                incompris[jour] = [s for s in lus if isinstance(s, str)]
            for s in seances:
                s["fiche"] = posixpath.normpath(posixpath.join(base, s.pop("lien"))) if s["lien"] else s.pop("lien")
                s["case"] = case
            jours[jour] = seances
    return {"note": chemin, "modifiee": modifiee, "jours": jours, "incompris": incompris, "types": types}


_FIN = re.compile(r"(\d{1,2})(?:er)?\s+([a-z]+)\.?\s+(\d{4})")
_DEBUT = re.compile(r"(\d{1,2})(?:er)?(?:\s+([a-z]+)\.?)?(?:\s+(\d{4}))?\s*(?:au|a|-|–)\s*(?:[a-z]+di\s+|dimanche\s+)?$")


def _jour_ecrit(j, mois, annee):
    n = next((n for nom, n in MOIS if mois.startswith(nom)), None)
    try:
        return datetime.date(int(annee), n, int(j)) if n else None
    except ValueError:
        return None


def echeances():
    """Tableau « Échéances » de la note -> [{nom, details, jour, jour_fin}]. Une date sans annee ou non comprise est
    laissee de cote : rien n'est devine. Sert a proposer des evenements (objectifs.py), jamais a en creer."""
    n, out = note(), []
    for bloc in re.split(r"(?m)^## ", n[1])[1:] if n else []:
        lignes = bloc.split("\n")
        if not _plat(lignes[0]).startswith("echeances"):
            continue
        for ligne in lignes[1:]:
            c = [x.strip() for x in ligne.strip().strip("|").split("|")] if ligne.lstrip().startswith("|") else []
            quand = _plat(re.sub(r"[*~]", "", c[0])) if len(c) >= 2 else ""
            m = _FIN.search(quand)
            jour = _jour_ecrit(*m.groups()) if m else None
            quoi = " ".join(re.sub(r"\(\s*\[[^\]]+\]\([^)]+\)\s*\)", "", c[1]).replace("**", "").split()) if jour else ""
            nom, _, details = _LIEN.sub(r"\1", quoi).partition(" : ")
            if not nom:
                continue
            d, debut = _DEBUT.search(quand[:m.start()]), None
            if d:
                debut = _jour_ecrit(d.group(1), d.group(2) or m.group(2), d.group(3) or m.group(3))
                if not debut or debut >= jour:
                    continue
            out.append({"nom": nom.strip()[:120], "details": details.strip()[:300], "jour": debut or jour, "jour_fin": jour if debut else None})
    return out


def fiche(chemin):
    """{"minutes", "lignes", "objectif"} d'une fiche de seance : sa duree, son objectif et son « Deroule » ; None si elle n'est pas dans le coffre."""
    r = navi._requete("SELECT contenu FROM obsidian_note WHERE chemin=%s", (chemin,)) if chemin else None
    if not r:
        return None
    texte = r[0][0]
    d = re.search(r"(?m)^\W*\*\*Dur[ée]e[^:*]*:\*\*(.*)$", texte)
    m = re.search(r"(?ms)^## Déroulé\s*$(.*?)(?=^## |\Z)", texte)
    lignes = []
    for l in (m.group(1) if m else "").split("\n"):
        if l.strip():
            propre = _LIEN.sub(r"\1", l).replace("**", "").rstrip()
            lignes.append(re.sub(r"^(\s*)[-*]\s+", lambda x: ("  " if x.group(1) else "") + "• ", propre))
    o = re.search(r"(?m)^\W*\*\*Objectif[^:*]*:\*\*(.*)$", texte)
    return {"minutes": duree(d.group(1)) if d else None, "lignes": lignes, "objectif": o.group(1).strip() if o else None}


def minutes(s):
    f = None if s["minutes"] else fiche(s["fiche"])
    return s["minutes"] or (f or {}).get("minutes")
