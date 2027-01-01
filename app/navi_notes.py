"""navi_notes.py — les notes de Navi (lot 71) : ouvrir ses fiches courtes, lire une partie d'une note longue,
ranger sa memoire et proposer un changement de regle. Outils appeles par navi.py et navi_prise.py.

Tout ce qui depend de l'utilisateur est dans ses notes, rien n'est recopie ici :
  - une FICHE est une note de « Navi/Préceptes/<Domaine>/ ». Ajouter une note ou un dossier suffit pour que Navi
    puisse l'ouvrir ; sa ligne « Quand : » aide le hub a classer les titres ;
  - ses choix du moment sont dans « Navi/Mémoire/Mémoire - Choix <domaine> » : ils arrivent avec la fiche.

Ce que le code impose, quoi que fasse le modele :
  - deux fiches au plus par appel ; les titres proposes sont les vrais titres du coffre ;
  - un fait deja note n'est pas ecrit deux fois ; une note de memoire pleine est refusee ;
  - sante, famille, argent, humeur : retenus seulement si l'utilisateur demande clairement de retenir ;
  - effacer un fait, changer une regle, une fiche ou une note de Perso/ : PROPOSITION, jamais une ecriture directe ;
  - avec un modele en ligne : jamais une fiche marquee « prive: oui » (voir navi_prise.py).
"""
import datetime
import json
import re

import navi

DOSSIER_FICHES = "Navi/Préceptes/"
FICHES_PAR_APPEL = 2
TITRES_MAX = 60                    # titres donnes au modele dans la definition de l'outil
FAITS_MAX = 20                     # faits par note de memoire
MEMOIRE_MAX = 4000                 # caracteres d'une note de memoire
FICHE_MAX = 1600                   # caracteres d'une fiche, sans son en-tete (environ 450 jetons)
PARTIES_MONTREES = 60              # titres de parties donnes pour une note longue
JOURS_SANS_LECTURE = 30            # avant de dire qu'une fiche n'est jamais ouverte
# Outils offerts pour un sujet -> dossier de fiches de ce sujet. Un dossier absent d'ici est reconnu par son nom.
DOMAINE_FICHES = {"sante": "Sport", "sport": "Sport", "noter_seance": "Sport", "cuisine": "Nutrition", "menu": "Nutrition",
                  "agenda": "Agenda", "finance": "Finance", "contacts": "Contacts", "maison": "Maison", "veille": "Maison",
                  "noter_demande": "Mémoire"}
DOSSIERS_REGLES = ("Navi/Consignes/", "Navi/Préceptes/", "Perso/")      # modifiables par proposition

# Question de methode (comment, pourquoi, combien, que faire) : c'est la que les fiches servent.
_RE_METHODE = re.compile(
    r"\bhow\b|\bwhy\b|should|advi[cs]e|recommend|suggest|\bcan i\b|could i|\bis it (?:ok|good|bad|worth|safe|too)|\bworth\b|"
    r"\bbest\b|\bbetter\b|what (?:do|to|if|can)\b|prepar|\btips?\b|method|improv|too (?:much|many|little)|\benough\b|explain|"
    r"\bhelp\b|\bideas?\b|\bcomment\b|pourquoi|conseil|faut[- ]il|il faut|dois[- ]je|je dois|puis[- ]je|je peux|"
    r"meilleur|\baide|combien|ameliorer|trop de|\bassez\b|\bidees?\b|que faire|quoi faire")
_RE_MESSAGE = re.compile(r"\bmessages?\b|\breply\b|\brepond|\brepons|\bdraft|brouillon|write (?:back )?to\b|\btexted?\b|ecrire a\b|"
                         r"ecris a\b|\bsms\b|whatsapp|instagram")
# L'utilisateur demande clairement de retenir. « Do you remember... ? » est une question sur la memoire, pas un ordre.
_RE_RETIENS = re.compile(r"remember|\bretien|\bretenir|souviens[- ]toi|n'oublie pas|don't forget|do not forget|keep in mind|"
                         r"\bmemoris|\bnote (?:that|que)\b|garde en (?:tete|memoire)")
_RE_SOUVENIR = re.compile(r"\b(?:do|did|don't|didn't) you (?:still |even )?remember|\btu te souviens|\bte souviens[- ]tu|remember when|"
                          r"what (?:do|did) you remember|i (?:don't|do not|can't|cannot) remember")
_RE_SENSIBLE = re.compile(
    r"\bsante\b|malad|asthm|medic|medecin|traitement|ordonnance|allergi|douleur|bless|operation|hopital|depress|deprim|"
    r"trist|anxie|anxi|angoiss|stress|solitude|\bmoral\b|\bpsy|suicid|\bmere\b|\bpere\b|\bmaman\b|\bpapa\b|frere|soeur|"
    r"\bparents?\b|famill|cousin|\boncle|\btante|grand-|\bcouple\b|copine|\bcopain|\bex\b|rupture|divorc|"
    r"salaire|\bargent\b|\bcomptes?\b|epargn|credit|\bdettes?\b|loyer|\beuros?\b|€|banque|\binvesti|\blivret|\bpaie\b|"
    r"health|illness|\bmother|\bfather|brother|sister|\bfamily|salary|\bmoney\b|saving|\bsad\b|lonely")
_RE_JE = re.compile(r"\b(?:i|i'm|i've|my|mine|we|our|je|moi|mon|ma|mes|on|notre|nos)\b|\bj'")
_RE_QUESTION = re.compile(r"\?|^\W*(?:what|when|where|who|which|how|why|did|do|does|is|are|was|were|can|could|should|would|"
                          r"show|give|tell|list|est-ce|quel|quand|combien|comment|pourquoi|qui|ou|montre|donne|dis)\b")
_VIDES = {"les", "des", "une", "est", "sur", "par", "pour", "dans", "avec", "son", "ses", "aux", "que", "qui", "dit", "utilisateur",
          "the", "and", "for", "his", "mon", "mes", "elle", "lui", "sont", "plus"}
_RE_TITRE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_MOIS = (("janv", 1), ("fevr", 2), ("mars", 3), ("avr", 4), ("mai", 5), ("juin", 6), ("juil", 7), ("aout", 8),
         ("sept", 9), ("oct", 10), ("nov", 11), ("dec", 12))


def _plat(t):
    return navi._sans_accents(str(t or "")).replace("’", "'")


def _mots(t):
    """Mots utiles, sans accents ni pluriel : « Séances dures » -> {seance, dure}."""
    return {m.rstrip("s") if len(m) > 3 else m for m in re.findall(r"[a-z]{3,}", _plat(t))} - _VIDES


def _titre_de(chemin):
    return chemin.rsplit("/", 1)[-1][:-3]


# ---------------------------------------------------------------------------
# Fiches courtes
# ---------------------------------------------------------------------------
def est_prive(contenu):
    return _plat(navi._entete_simple((contenu or "").replace("\r\n", "\n")).get("prive")) in ("oui", "yes", "true")


def fiches(filtre=None):
    """[{chemin, titre, domaine, contenu, quand}] de toutes les fiches. filtre(fiche) -> garder ?"""
    out = []
    for chemin, contenu in navi._requete("SELECT chemin, contenu FROM obsidian_note WHERE chemin LIKE %s ORDER BY chemin",
                                         (DOSSIER_FICHES + "%/%",)):
        m = re.search(r"^Quand\s*:\s*(.+)$", contenu or "", re.M)
        f = {"chemin": chemin, "titre": _titre_de(chemin), "domaine": chemin[len(DOSSIER_FICHES):].split("/")[0],
             "contenu": contenu or "", "quand": m.group(1) if m else ""}
        if filtre is None or filtre(f):
            out.append(f)
    return out


def _domaines_voulus(noms, texte, connus):
    """Dossiers de fiches qui vont avec les outils offerts, plus ceux que le message nomme."""
    voulus = {DOMAINE_FICHES[n] for n in noms if n in DOMAINE_FICHES}
    t = _plat(texte)
    if _RE_MESSAGE.search(t):
        voulus.add("Messages")
    voulus |= {d for d in connus if re.search(r"\b" + re.escape(_plat(d)) + r"\b", t)}
    return voulus


def veut_methode(texte):
    t = _plat(texte)
    return bool(_RE_METHODE.search(t) or _RE_MESSAGE.search(t))


def titres_pour(noms, texte, filtre=None):
    """Titres a proposer au modele : ceux du sujet, les plus proches du message d'abord, sans rien cacher tant
    qu'il y a la place (les fiches sont en francais, le message souvent en anglais : c'est le modele qui choisit)."""
    toutes = fiches(filtre)
    voulus = _domaines_voulus(noms, texte, {f["domaine"] for f in toutes})
    mots, rang, notes = _mots(texte), {}, []
    for f in toutes:
        if f["domaine"] in voulus:
            rang[f["domaine"]] = rang.get(f["domaine"], 0) + 1
            notes.append((-len(mots & _mots(f["titre"] + " " + f["quand"])), rang[f["domaine"]], f["titre"]))
    return [t for _, _, t in sorted(notes)][:TITRES_MAX]


def definir(outil, titres):
    """Definition de « ouvrir_fiches » avec les vrais titres du moment."""
    o = json.loads(json.dumps(outil))
    o["function"]["parameters"]["properties"]["titres"]["items"]["enum"] = titres
    return o


def _compter(chemins):
    """Lectures des fiches : sert seulement a dire lesquelles ne servent jamais (verifier_notes)."""
    try:
        with navi.connexion() as conn, conn.cursor() as cur:
            for c in chemins:
                cur.execute("""INSERT INTO navi_fiche (chemin, lectures) VALUES (%s, 1) ON CONFLICT (chemin)
                               DO UPDATE SET lectures = navi_fiche.lectures + 1, derniere = now()""", (c,))
            conn.commit()
    except Exception as e:
        print("Navi : lecture de fiche non comptee :", e)


def note_lue(chemin):
    if chemin.startswith(DOSSIER_FICHES) and chemin.count("/") >= 3:
        _compter([chemin])


def _texte_fiche(contenu):
    t = navi._RE_COMMENTAIRE.sub("", navi._RE_ENTETE_YAML.sub("", (contenu or "").replace("\r\n", "\n"), count=1))
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def ouvrir(args, filtre=None, avec_choix=True):
    """Outil « ouvrir_fiches » : 1 ou 2 fiches, plus les choix notes de l'utilisateur pour ce domaine."""
    dits = args.get("titres") or args.get("titre") or []
    dits = [dits] if isinstance(dits, str) else dits if isinstance(dits, list) else []
    dits = [navi._propre(d, 120) for d in dits if navi._propre(d, 120)]
    if not dits:
        return {"erreur": "titres is empty: give 1 or 2 exact titles from the list of this tool"}
    toutes, lues, inconnus = fiches(filtre), [], []
    for d in dits:
        nom = _plat(d[:-3] if d.lower().endswith(".md") else d)
        f = next((x for x in toutes if _plat(x["titre"]) == nom), None) \
            or next((x for x in toutes if _plat(x["titre"].split(" - ", 1)[-1]) == nom.split(" - ", 1)[-1]), None)
        if not f:
            proches = sorted(((len(_mots(d) & _mots(x["titre"].split(" - ", 1)[-1])), x["titre"]) for x in toutes), key=lambda x: (-x[0], x[1]))
            inconnus.append({"titre": d, "proches": [t for n, t in proches if n][:4]})
        elif f not in lues:
            lues.append(f)
    if not lues:
        return {"erreur": "no method note has this title", "inconnus": inconnus,
                "a_faire": "Call again with an exact title. No title fits: answer without a method note and say so."}
    en_trop, lues = lues[FICHES_PAR_APPEL:], lues[:FICHES_PAR_APPEL]
    _compter([f["chemin"] for f in lues])
    out = {"fiches": [{"titre": f["titre"], "texte": _texte_fiche(f["contenu"])[:FICHE_MAX * 2]} for f in lues]}
    if avec_choix:
        choix = {}
        for d in dict.fromkeys(f["domaine"] for f in lues):
            nom = "Choix messages" if _plat(d) == "contacts" else "Choix " + d.lower()
            note = _note_memoire(nom)
            if note:
                choix[f"Mémoire - {note['sujet']}"] = [l[2:] for l in _faits(note["contenu"])][:FAITS_MAX]
        if choix:
            out["choix_notes"] = choix
    if inconnus:
        out["inconnus"] = inconnus
    if en_trop:
        out["non_ouvertes"] = f"{FICHES_PAR_APPEL} notes at most per call: " + ", ".join(f["titre"] for f in en_trop) + " not opened"
    out["remarque"] = "The hub's numbers, his calendar and what the user says win over a method note. Name the note you used."
    return out


# ---------------------------------------------------------------------------
# Notes longues : une partie a la fois
# ---------------------------------------------------------------------------
def _parties(texte):
    """[(niveau, titre, debut, fin)] : une partie va jusqu'au prochain titre de meme niveau ou plus haut."""
    lignes, trouvees, code = texte.split("\n"), [], False
    for i, l in enumerate(lignes):
        if l.lstrip().startswith(("```", "~~~")):
            code = not code
        m = None if code else _RE_TITRE.match(l)
        if m:
            trouvees.append((len(m.group(1)), m.group(2), i))
    return [(n, t, d, next((d2 for n2, _, d2 in trouvees[k + 1:] if n2 <= n), len(lignes)))
            for k, (n, t, d) in enumerate(trouvees)]


def _jour_de(numero, mois, auj):
    n = next((v for nom, v in _MOIS if mois.startswith(nom)), None)
    dates = []
    for annee in (auj.year - 1, auj.year, auj.year + 1):
        try:
            dates.append(datetime.date(annee, n, int(numero)))
        except (TypeError, ValueError):
            pass
    return min(dates, key=lambda d: abs((d - auj).days), default=None)


def _periode(titre, auj):
    """« Semaine du 21 déc. au 27 déc. » -> (21/12, 27/12), ou None. L'annee n'est pas ecrite : la plus proche."""
    m = re.search(r"\bdu (\d{1,2})(?:er)?(?: ([a-z]+))?\.? au (\d{1,2})(?:er)? ([a-z]+)", _plat(titre))
    if not m:
        return None
    fin = _jour_de(m.group(3), m.group(4), auj)
    debut = _jour_de(m.group(1), m.group(2) or m.group(4), fin or auj)
    return (debut, fin) if debut and fin and debut <= fin else None


def _contient(titre, jour, auj):
    p = _periode(titre, auj)
    return bool(p) and p[0] <= jour <= p[1]


def _trouver_partie(parties, dite, auj):
    """Partie demandee par le modele : numero, date (« today », « next week »...) ou mots du titre."""
    t = " ".join(_plat(dite).split())
    if re.fullmatch(r"\d{1,2}", t) and 1 <= int(t) <= len(parties):
        return parties[int(t) - 1]
    exacte = next((p for p in parties if _plat(p[1]) == t), None)
    if exacte:
        return exacte
    jour = auj + datetime.timedelta(days=7) if re.search(r"next week|semaine prochaine", t) else \
        auj if re.search(r"this week|cette semaine|current|en cours", t) else navi._date_dite(t)
    if jour:
        for p in parties:
            if _contient(p[1], jour, auj):
                return p
    mots = _mots(t) | set(re.findall(r"\d+", t))
    scores = [(len(mots & (_mots(p[1]) | set(re.findall(r"\d+", _plat(p[1]))))), p) for p in parties]
    mieux = max((s for s, _ in scores), default=0)
    return next(p for s, p in scores if s == mieux) if mieux else None


def extrait(contenu, partie=None, message=""):
    """Ce que lire_note donne d'une note -> champs a ajouter au resultat. Note courte sans « partie » : tout."""
    maxi, texte = navi.NOTE_LUE_MAX, (contenu or "").replace("\r\n", "\n")
    partie = navi._propre(partie, 120)
    if not partie and len(texte) <= maxi:
        return {"contenu": contenu or ""}
    auj, parties, lignes = navi._aujourd_hui(), _parties(texte), texte.split("\n")
    if not parties:                                   # note sans titres : par pages
        pages = max(1, -(-len(texte) // maxi))
        n = min(pages, max(1, int(partie))) if partie.isdigit() else 1
        out = {"contenu": texte[(n - 1) * maxi:n * maxi], "partie": f"{n} / {pages}"}
        if n < pages:
            out["a_savoir"] = f"Long note without headings: call lire_note again with partie='{n + 1}' for the next page."
        return out
    choisie = _trouver_partie(parties, partie, auj) if partie else None
    out = {}
    if partie and not choisie:
        if len(texte) <= maxi:
            return {"contenu": contenu or "", "remarque": f"No part is called « {partie} »: here is the whole note."}
        out["remarque"] = f"No part is called « {partie} »."
    if not choisie:
        # Rien de demande : la semaine en cours si la note en a une, sinon la partie la plus proche du message.
        choisie = next((p for p in parties if _contient(p[1], auj, auj)), None)
        if not choisie:
            mots = _mots(message)
            score, _, p = max(((len(mots & _mots(p[1])), -k, p) for k, p in enumerate(parties)), key=lambda x: x[:2])
            choisie = p if score else None
    if choisie:
        bout = "\n".join(lignes[choisie[2]:choisie[3]]).strip()
        out.update(partie=choisie[1], contenu=bout[:maxi] + ("\n…(partie tronquée)" if len(bout) > maxi else ""))
    else:
        out.update(partie="(début de la note)", contenu=texte[:2000].rstrip() + "\n…")
    if len(texte) > maxi or not choisie:
        titres = [t for _, t, _, _ in parties if not choisie or t != choisie[1]]
        out["autres_parties"] = titres[:PARTIES_MONTREES]
        out["a_savoir"] = ("Only one part of this long note was read. Another part is needed: call lire_note again with the same "
                           "nom and partie = its title. Never say what an unread part contains.")
    return out


# ---------------------------------------------------------------------------
# Memoire
# ---------------------------------------------------------------------------
def _notes_memoire():
    prefixe = navi.DOSSIER_MEMOIRE + "/Mémoire - "
    return [{"chemin": c, "sujet": _titre_de(c)[len("Mémoire - "):], "contenu": t or ""} for c, t in navi._requete(
        "SELECT chemin, contenu FROM obsidian_note WHERE chemin LIKE %s ORDER BY chemin", (prefixe + "%",))]


def _note_memoire(sujet):
    """Note de memoire de ce sujet, meme ecrit sans accent ni majuscule, ou None."""
    s = re.sub(r"^memoire - ", "", _plat(sujet).strip())
    return next((n for n in _notes_memoire() if _plat(n["sujet"]) == s), None)


def _faits(contenu):
    return [l.rstrip() for l in navi._RE_ENTETE_YAML.sub("", contenu.replace("\r\n", "\n"), count=1).split("\n")
            if l.startswith("- ")]


def _nu(ligne):
    """Le fait seul : sans la date, ni « (dit par l'utilisateur) »."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", re.sub(r"^- (?:\d{4}-\d{2}-\d{2} — )?", "", ligne)).strip()


def _signature(fait):
    t = _plat(fait)
    return _mots(t), sorted(re.findall(r"\d+(?:[.,:]\d+)?", t)), bool(re.search(r"\bne\b|\bn'|\bpas\b|\bplus\b|jamais|aucun|\bnot?\b|never", t))


def _proximite(a, b):
    """0 a 1 ; 1 = meme fait. Deux nombres differents, ou « pas » d'un seul cote : jamais le meme fait."""
    if re.sub(r"\W+", " ", _plat(a)).strip() == re.sub(r"\W+", " ", _plat(b)).strip():
        return 1.0
    (ma, na, xa), (mb, nb, xb) = _signature(a), _signature(b)
    p = len(ma & mb) / len(ma | mb) if ma | mb else 0
    return p if na == nb and xa == xb else min(p, 0.8)


def demande_de_retenir(message):
    t = _plat(message)
    return bool(_RE_RETIENS.search(t)) and not _RE_SOUVENIR.search(t)


def fait_dit(texte):
    """L'utilisateur affirme quelque chose sur lui ou chez lui, sans poser de question : memoriser peut servir."""
    t = _plat(texte)
    return bool(_RE_JE.search(t)) and not _RE_QUESTION.search(t)


def _refus_sensible(ctx, *textes):
    if not _RE_SENSIBLE.search(_plat(" ".join(textes))) or demande_de_retenir(ctx.get("message")):
        return None
    return {"erreur": "health, family, money and moods are kept only when the user clearly asks for it",
            "a_faire": "Nothing was written. Do not call the tool again. If it is worth keeping, ask him in one sentence to say "
                       "'remember that...'."}


def _une_ligne(lignes, mots):
    """Indice de la seule ligne de fait qui contient « mots » -> (indice, None) ou (None, lignes trouvees)."""
    m = _plat(mots)
    trouvees = [i for i, l in enumerate(lignes) if m and l.startswith("- ") and m in _plat(l)]
    return (trouvees[0], None) if len(trouvees) == 1 else (None, [lignes[i] for i in trouvees])


def memoriser(args, ctx):
    sujet, fait = navi._nom_fichier(args.get("sujet")), navi._propre(args.get("fait"), 400)
    sujet = re.sub(r"^m[eé]moire - ", "", sujet, flags=re.I)
    if not sujet or not fait:
        return {"erreur": "sujet et fait obligatoires"}
    refus = _refus_sensible(ctx, sujet, fait)
    if refus:
        return refus
    remplace = navi._propre(args.get("remplace"), 200)
    note = _note_memoire(sujet)
    if note:
        sujet = note["sujet"]                          # « equipement » : la note « Équipement » existe deja
    rel = note["chemin"] if note else f"{navi.DOSSIER_MEMOIRE}/Mémoire - {sujet}.md"
    _, rel, actuel, _ = navi._lire_note_coffre(rel)
    auj = navi._aujourd_hui().isoformat()
    ligne, cible, proches = f"- {auj} — {fait} (dit par l'utilisateur)", None, []
    lignes = (actuel or "").replace("\r\n", "\n").split("\n")
    if remplace:
        cible, plusieurs = _une_ligne(lignes, remplace)
        if cible is None:
            ailleurs = [n["sujet"] for n in _notes_memoire() if n["sujet"] != sujet and _une_ligne(_faits(n["contenu"]), remplace)[0] is not None]
            quoi = (f"plusieurs lignes de « Mémoire - {sujet} » contiennent « {remplace} » : donne des mots d'une seule" if plusieurs
                    else f"aucune ligne de « Mémoire - {sujet} » ne contient « {remplace} »")
            return {"erreur": quoi + (f" ; cette ligne est dans le sujet « {ailleurs[0]} »" if len(ailleurs) == 1 else ""),
                    "contenu_actuel": "\n".join(plusieurs or _faits(actuel or ""))[-1500:]}
    for n in _notes_memoire():
        for l in _faits(n["contenu"]):
            if cible is not None and n["chemin"] == rel and l == lignes[cible].rstrip():
                continue
            p = _proximite(fait, _nu(l))
            if p >= 0.85:
                return {"resultat": f"nothing changed: « Mémoire - {n['sujet']} » already says it"}
            if p >= 0.5 and n["chemin"] == rel:
                proches.append(l[2:])
    if actuel is None:
        contenu = (f"---\ntype: navi\ndomaine: memoire\nsujet: {sujet}\ntags: [navi, memoire]\nmaj: {auj}\n---\n\n"
                   f"# Mémoire — {sujet}\n\n## Faits\n{ligne}\n")
    elif cible is not None:
        lignes[cible] = ligne
        contenu = navi._yaml_maj("\n".join(lignes), "maj", auj)
    else:
        if len(_faits(actuel)) >= FAITS_MAX or len(actuel) + len(ligne) > MEMOIRE_MAX:
            return {"erreur": f"« Mémoire - {sujet} » est pleine ({len(_faits(actuel))} faits) : rien n'a été écrit",
                    "a_faire": "Tell the user this note is full. Offer to tidy it: verifier_notes, then ranger_memoire."}
        contenu = navi._ajouter_dans_section(navi._yaml_maj("\n".join(lignes), "maj", auj), "Faits", ligne)
    quoi = f"mémoire « {sujet} » : {fait}" + (" (remplace l'ancien fait)" if cible is not None else "")
    r = navi._ecrire_ou_proposer(ctx, rel, contenu, quoi)
    if not ctx["exterieur"]:
        completer_index()
    if proches and cible is None:
        r["lignes_proches"] = proches[:3]
        r["a_verifier"] = ("Close to older lines of the same note. If they say the same thing, merge them with ranger_memoire; "
                           "if the new fact corrects one, tell the user.")
    return r


def _liens_manquants(index):
    # Une note creee par une proposition acceptee, ou par l'utilisateur, n'est pas dans la liste.
    return [f"- [[Mémoire - {n['sujet']}]]" for n in _notes_memoire() if f"[[Mémoire - {n['sujet']}" not in index]


def completer_index(texte=None):
    """Sans texte : ajoute a « Navi - Mémoire » les notes qui n'y sont pas. Avec : le rend complete, sans ecrire."""
    if texte is not None:
        for l in _liens_manquants(texte):
            texte = navi._ajouter_dans_section(texte, "Notes", l)
        return texte
    for l in _liens_manquants(navi._lire_note_coffre(navi.INDEX_MEMOIRE)[2] or ""):
        navi._lier_index(navi.INDEX_MEMOIRE, "Notes", l)


def ranger(args, ctx):
    """Fusionner plusieurs lignes d'une note de memoire en une (direct si aucun chiffre ne se perd), ou en effacer (proposition)."""
    note = _note_memoire(args.get("sujet"))
    if not note:
        return {"erreur": "no memory note has this subject", "sujets": [n["sujet"] for n in _notes_memoire()]}
    dites = args.get("lignes")
    dites = [dites] if isinstance(dites, str) else dites if isinstance(dites, list) else []
    dites = [navi._propre(d, 300) for d in dites if navi._propre(d, 300)]
    fait = navi._propre(args.get("fait"), 400)
    if not dites or (fait and len(dites) < 2):
        return {"erreur": "lignes: at least 2 lines to merge (with fait), or at least 1 to delete (without fait). "
                          "To correct one line, use memoriser with remplace"}
    _, rel, actuel, _ = navi._lire_note_coffre(note["chemin"])
    if actuel is None:
        return {"erreur": "this note is no longer in the vault"}
    lignes, vises = actuel.replace("\r\n", "\n").split("\n"), []
    for d in dites:
        i, plusieurs = _une_ligne(lignes, d)
        if i is None:
            return {"erreur": f"« {d} » : " + ("several lines contain these words, give words of only one" if plusieurs else "no line contains these words"),
                    "contenu_actuel": "\n".join(plusieurs or _faits(actuel))[-1500:]}
        if i not in vises:
            vises.append(i)
    if fait and len(vises) < 2:
        return {"erreur": "these words point to the same line: give words of 2 different lines"}
    vises.sort()
    anciennes, auj = [lignes[i] for i in vises], navi._aujourd_hui().isoformat()
    if fait:
        lignes[vises[0]] = f"- {auj} — {fait} (dit par l'utilisateur)"
    contenu = navi._yaml_maj("\n".join(l for i, l in enumerate(lignes) if i not in (vises[1:] if fait else vises)), "maj", auj)
    apercu = "Avant :\n" + "\n".join(anciennes) + ("\n\nAprès :\n- " + fait if fait else "\n\nCes lignes seraient effacées.")
    if fait:
        chiffres = set(re.findall(r"\d+(?:[.,:]\d+)?", " ".join(_nu(l) for l in anciennes))) - set(re.findall(r"\d+(?:[.,:]\d+)?", fait))
        if not chiffres:
            return navi._ecrire_ou_proposer(ctx, rel, contenu, f"mémoire « {note['sujet']} » : {len(vises)} lignes réunies : {fait}", apercu)
        apercu += "\n\nChiffres qui disparaissent : " + ", ".join(sorted(chiffres))
    quoi = f"mémoire « {note['sujet']} » : " + ("réunir" if fait else "effacer") + f" {len(vises)} ligne(s)"
    return _proposer_note(ctx, rel, contenu, quoi, apercu)


# ---------------------------------------------------------------------------
# Fiches et regles : la ligne « Chez moi » (directe), le reste en proposition
# ---------------------------------------------------------------------------
def _proposer_note(ctx, rel, contenu, quoi, apercu):
    """Proposition sur une note existante. Une seule a la fois par note : la deuxieme echouerait apres l'accord."""
    titre = _titre_de(rel)
    if navi._requete("SELECT 1 FROM proposition WHERE statut='en_attente' AND jeton_nom='Navi' AND methode='PUT' "
                     "AND chemin='/api/obsidian/note' AND convert_from(corps, 'UTF8')::jsonb->>'chemin' = %s LIMIT 1", (rel,)):
        return {"resultat": f"nothing changed: another proposal on « {titre} » is already waiting. The user must accept or refuse it first."}
    mtime = navi._lire_note_coffre(rel)[3]
    pid = navi._proposer(ctx, "PUT", "/api/obsidian/note", {"chemin": rel, "contenu": contenu, "mtime": mtime}, f"Navi : {quoi}", apercu)
    return {"resultat": f"proposé (n°{pid}), en attente de l'accord de l'utilisateur, PAS encore écrit : {quoi}"}


def _corps(texte):
    return navi._RE_COMMENTAIRE.sub("", navi._RE_ENTETE_YAML.sub("", texte.replace("\r\n", "\n"), count=1)).strip()


def chez_moi(args, ctx):
    """Ligne « Chez moi » d'une fiche : un fait date, a la place de l'ancien."""
    nom, fait = _plat(navi._propre(args.get("fiche"), 120)), navi._propre(args.get("fait"), 250)
    f = next((x for x in fiches() if _plat(x["titre"]) == nom), None)
    if not f or not fait:
        return {"erreur": "fiche (exact title of a method note) and fait are required"}
    fait = re.sub(r"^\W*chez moi\s*:\s*", "", fait, flags=re.I)
    refus = _refus_sensible(ctx, fait)
    if refus:
        return refus
    _, rel, actuel, _ = navi._lire_note_coffre(f["chemin"])
    if actuel is None:
        return {"erreur": "this note is no longer in the vault"}
    ligne = f"- Chez moi : {fait} (noté le {navi._aujourd_hui().strftime('%d/%m/%Y')})"
    lignes = actuel.replace("\r\n", "\n").rstrip("\n").split("\n")
    deja = [i for i, l in enumerate(lignes) if re.match(r"^\W*chez moi\s*:", _plat(l))]
    if len(deja) > 1:
        return {"erreur": "this note has several « Chez moi » lines: use proposer_regle and give the old line"}
    if deja:
        lignes[deja[0]] = ligne
    else:
        lignes.append(ligne)
    contenu = "\n".join(lignes) + "\n"
    if len(_corps(contenu)) > FICHE_MAX:
        return {"erreur": f"the note would be longer than {FICHE_MAX} characters: shorten the fact"}
    return navi._ecrire_ou_proposer(ctx, rel, contenu, f"fiche « {f['titre']} » : chez l'utilisateur, {fait}")


def proposer_regle(args, ctx):
    """Changer (ou ajouter) UNE ligne d'une regle, d'une fiche ou d'une note de Perso/ : toujours une proposition."""
    nom = _plat(navi._propre(args.get("note"), 150))
    nom = nom[:-3] if nom.endswith(".md") else nom
    ancien, nouveau, raison = (navi._propre(args.get(k), n) for k, n in (("ancien", 300), ("nouveau", 500), ("raison", 300)))
    if not nom or not nouveau or not raison:
        return {"erreur": "note, nouveau and raison are required"}
    trouvees = [c for (c,) in navi._requete("SELECT chemin FROM obsidian_note WHERE " + " OR ".join(["chemin LIKE %s"] * len(DOSSIERS_REGLES))
                                            + " ORDER BY chemin", tuple(d + "%" for d in DOSSIERS_REGLES))
                if nom in (_plat(_titre_de(c)), _plat(c[:-3]))]
    if len(trouvees) != 1:
        return {"erreur": f"no rule, method note or Perso/ note is titled « {args.get('note')} »" if not trouvees else "several notes have this title: give the path"}
    _, rel, actuel, _ = navi._lire_note_coffre(trouvees[0])
    if actuel is None:
        return {"erreur": "this note is no longer in the vault"}
    lignes = actuel.replace("\r\n", "\n").rstrip("\n").split("\n")
    debut = (navi._bornes_entete("\n".join(lignes)) or (0, -1))[1] + 1        # jamais l'en-tete (« prive », « revu »)
    if ancien:
        m = _plat(ancien)
        ou = [i for i in range(debut, len(lignes)) if m in _plat(lignes[i])]
        if len(ou) != 1:
            return {"erreur": ("several lines contain" if ou else "no line contains") + f" « {ancien} »: copy words of exactly one line",
                    "a_faire": "Read the note with lire_note, then call again."}
        avant = lignes[ou[0]]
        prefixe = re.match(r"^\s*(?:[-*] |\d+\. |#+ )?", avant).group(0)
        nouveau = nouveau if re.match(r"^(?:[-*] |\d+\. |#+ )", nouveau) else prefixe + nouveau
        lignes[ou[0]] = nouveau
    else:
        avant = "(nouvelle ligne, à la fin)"
        nouveau = nouveau if nouveau.startswith("- ") else "- " + nouveau
        lignes.append(nouveau)
    contenu, titre = "\n".join(lignes) + "\n", _titre_de(rel)
    maxi = navi.CONSIGNE_MAX if rel.startswith("Navi/Consignes/") else FICHE_MAX if rel.startswith(DOSSIER_FICHES) and rel.count("/") >= 3 else None
    taille = len(_corps(contenu))
    if maxi and taille > maxi and taille > len(_corps(actuel)):
        return {"erreur": f"« {titre} » would have {taille} characters, {maxi} at most: replace a line, or write a shorter one"}
    apercu = f"Note : {titre}\n\nAvant :\n{avant}\n\nAprès :\n{nouveau}\n\nRaison : {raison}"
    if ctx["exterieur"]:
        apercu += "\n\n⚠ Navi venait de lire un contenu extérieur : " + ", ".join(ctx["sources"])
    return _proposer_note(ctx, rel, contenu, f"changer « {titre} » : {nouveau.lstrip('- ')[:200]}", apercu)


# ---------------------------------------------------------------------------
# Controle des notes de Navi
# ---------------------------------------------------------------------------
def verifier(args):
    """Ce qu'il y a a ranger, calcule par le hub : doublons, notes pleines, points a preciser, fiches jamais ouvertes."""
    memoire, doublons, a_preciser, lignes = [], [], [], []
    for n in _notes_memoire():
        faits = _faits(n["contenu"])
        memoire.append(f"{n['sujet']} : {len(faits)} faits sur {FAITS_MAX}" + (" (presque pleine)" if len(faits) >= FAITS_MAX - 3 else ""))
        a_preciser += [f"{n['sujet']} : {l[2:]}" for l in faits if _plat(l).startswith("- a preciser")]
        lignes += [(n["sujet"], l) for l in faits]
    for i, (s1, l1) in enumerate(lignes):
        for s2, l2 in lignes[i + 1:]:
            if _proximite(_nu(l1), _nu(l2)) >= 0.6:
                doublons.append(f"« {l1[2:]} » ({s1}) / « {l2[2:]} » ({s2})")
    toutes = fiches()
    lues = {c for (c,) in navi._requete("SELECT chemin FROM navi_fiche")}
    debut = navi._requete("SELECT min(premiere) FROM navi_fiche")[0][0]
    out = {"memoire": memoire or ["aucune note de mémoire"], "doublons_possibles": doublons[:15] or ["aucun"],
           "a_preciser": a_preciser[:15] or ["rien"],
           "fiches_trop_longues": [f["titre"] for f in toutes if len(_corps(f["contenu"])) > FICHE_MAX][:15] or ["aucune"]}
    if debut and (navi._aujourd_hui() - debut.astimezone(navi.FUSEAU).date()).days >= JOURS_SANS_LECTURE:
        jamais = [f["titre"] for f in toutes if f["chemin"] not in lues]
        out["fiches_jamais_ouvertes"] = {"depuis": debut.astimezone(navi.FUSEAU).date().isoformat(), "nombre": len(jamais), "titres": jamais[:40]}
    else:
        out["fiches_jamais_ouvertes"] = f"compté seulement après {JOURS_SANS_LECTURE} jours d'usage"
    out["a_faire"] = "Same fact twice: ranger_memoire. An unused method note: only tell the user, he decides."
    return out
