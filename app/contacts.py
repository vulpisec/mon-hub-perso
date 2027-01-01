"""contacts.py — Contacts (lot 64) : une fiche par personne, tirée des notes du dossier Contact/ du coffre.

La note reste la source : rien n'est recopié en base, la page lit et modifie la note elle-même (ancienne version
gardée dans l'historique). Une note modifiée dans Obsidian ou par Navi apparaît donc telle quelle ici.

Une seule fiche pour tout le monde (choix de l'utilisateur) : plus de type collègue, connaissance ou client.
Ce qui compte est écrit dans « relation » et dans le texte. Les fiches d'avant gardent tous leurs champs : ceux qui
n'existent plus dans la fiche unique restent affichés et modifiables tant qu'ils sont remplis.

« reserve_travail: oui » : la fiche ne sert que pour le travail. Sans ce champ, une ancienne fiche client l'est
d'office. Ce n'est pas un classement, juste une case.

Fiche légère : Navi ne reçoit jamais la note brute, mais pour_navi() : champs remplis, texte sans commentaires ni
lignes vides, derniers échanges seulement, avec une taille maximale. La page montre cette taille.

Coordonnées écrites sous une seule forme, pour que le code puisse reconnaître quelqu'un sans deviner :
  telephone "+33612345678" (entre guillemets, sinon Obsidian y lit un nombre) · email en minuscules ·
  instagram sans @ ni adresse · nom_telephone tel qu'il est écrit dans le téléphone.

Réservé à ta session : aucun jeton n'y accède (acces.py), et le domaine « contacts » de Navi reste fermé en ligne.

Routes :
  GET  /api/contacts                 liste, relances dues, champs à afficher
  GET  /api/contacts/fiche?chemin=   une fiche
  POST /api/contacts                 nouvelle fiche
  PUT  /api/contacts/fiche           champs et parties d'une fiche
  POST /api/contacts/echange         « on s'est parlé » : une ligne datée, et le dernier contact
Suppression : DELETE /api/obsidian/note (corbeille du coffre).
"""
import datetime
import re

from fastapi import APIRouter, Body, HTTPException

import contacts_photos
import navi
import obsidian

router = APIRouter()

DOSSIER = "Contact"
MODELE = "Modèles/Modèle - Contact.md"
TEXTE_MAX, PARTIE_MAX = 300, 20000
ECHANGES = "Échanges"
NAVI_MAX = 2400              # caractères d'une fiche donnée à Navi (environ 700 jetons)
NAVI_ECHANGES = 5            # échanges donnés à Navi, les plus récents
NAVI_LISTE = 40              # personnes au plus dans la liste donnée à Navi


# ---------------------------------------------------------------------------
# Champs : genre = texte, liste, choix, nombre, date, telephone, email, instagram
# ---------------------------------------------------------------------------
def _c(cle, nom, genre="texte", choix=None, aide=""):
    return {"cle": cle, "nom": nom, "genre": genre, "choix": list(choix or ()), "aide": aide}


GROUPES = [
    {"cle": "joindre", "nom": "Le joindre", "champs": [
        _c("telephone", "Numéro", "telephone", aide="06 12 34 56 78, ou +32… à l'étranger"),
        _c("email", "Mail", "email"),
        _c("instagram", "Instagram", "instagram", aide="Son nom de compte, sans @"),
        _c("nom_telephone", "Nom dans mon téléphone", aide="Exactement comme dans tes contacts"),
        _c("nom_messages", "Autres noms affichés dans les messages", "liste", aide="Si WhatsApp ou Instagram montre un autre nom, séparés par des virgules"),
        _c("canal", "On se parle par", "choix", navi.CANAUX)]},
    {"cle": "qui", "nom": "Qui c'est", "champs": [
        _c("prenom", "Prénom"), _c("nom", "Nom"),
        _c("surnom", "Surnom", aide="Comment cette personne se fait appeler"),
        _c("relation", "Lien avec moi", aide="Ami d'enfance, collègue, contact chez un client…"),
        _c("organisation", "Entreprise"), _c("poste", "Poste"),
        _c("localisation", "Où il ou elle vit"),
        _c("dates_cles", "Dates à retenir", "liste", aide="Séparées par des virgules")]},
    {"cle": "parler", "nom": "Comment on se parle", "champs": [
        _c("je_l_appelle", "Je l'appelle", "liste", aide="Les termes que tu emploies, séparés par des virgules"),
        _c("tutoiement", "On se dit", "choix", ("tu", "vous")),
        _c("langues", "Langues", "liste"),
        _c("niveau_proximite", "Proximité", "choix", navi.PROXIMITES),
        _c("navi_repond", "Navi prépare mes réponses", "choix", ("oui", "non"), aide="Oui : tu relis et tu envoies toi-même. Vide : non")]},
    {"cle": "lien", "nom": "Garder le lien", "champs": [
        _c("relance_jours", "Me relancer après", "nombre", aide="En jours. Vide : jamais"),
        _c("sujets_en_cours", "Sujets en cours", "liste", aide="Séparés par des virgules"),
        _c("dernier_contact", "Dernier échange", "date")]},
]
# Champs des trois anciens modèles : jamais proposés sur une fiche vide, gardés là où ils sont remplis.
ANCIENS = [_c("aliases", "Autres noms", "liste"), _c("adresse", "Adresse"), _c("equipe", "Équipe"), _c("relation_hierarchique", "Place"),
           _c("client", "Organisation cliente"), _c("role_projet", "Rôle dans le projet"), _c("niveau_technique", "Niveau technique"),
           _c("rencontre_contexte", "Où on s'est rencontrés"), _c("rencontre_date", "Quand"), _c("entreprise", "Entreprise")]
RESERVE = "reserve_travail"
CHAMPS = {c["cle"]: c for c in [x for g in GROUPES for x in g["champs"]] + ANCIENS + [_c(RESERVE, "Réservée au travail", "choix", ("oui", "non"))]}

# Parties de la fiche unique : (titre, aide montrée dans la page). La note, elle, ne contient aucun commentaire.
PARTIES = [("Ce qu'il faut savoir", "Sa vie, ce qui compte pour cette personne, ce que vous faites ensemble, les sujets à éviter"),
           ("Comment je lui parle", "Ton, longueur, humour, emojis. Une ou deux phrases typiques aident Navi à écrire comme toi"),
           (ECHANGES, ""), ("Notes libres", "")]


# ---------------------------------------------------------------------------
# Valeurs : contrôle et écriture dans l'en-tête YAML
# ---------------------------------------------------------------------------
def telephone(v):
    """« 06 12 34 56 78 », « +33 (0)6… », « 0033… » -> « +33612345678 »."""
    n = re.sub(r"[\s.\-/()\u00a0\u202f]", "", re.sub(r"\(0\)", "", str(v)))
    n = "+" + n[2:] if n.startswith("00") else "+33" + n[1:] if re.fullmatch(r"0[1-9]\d{8}", n) else n
    n = re.sub(r"^\+330(?=\d{9}$)", "+33", n)
    if not re.fullmatch(r"\+[1-9]\d{6,14}", n) or (n.startswith("+33") and len(n) != 12):
        raise ValueError(f"Numéro « {v} » illisible : écris-le en entier, comme 06 12 34 56 78 ou +32 470 12 34 56.")
    return n


def email(v):
    v = str(v).strip().removeprefix("mailto:").lower()
    if not re.fullmatch(r"[^\s@<>,;:\"']+@[^\s@<>,;:\"']+\.[a-z0-9-]{2,}", v):
        raise ValueError(f"Adresse mail « {v} » incomplète.")
    return v


def instagram(v):
    """« @nom », « https://www.instagram.com/nom/?hl=fr » ou « nom » -> « nom »."""
    n = re.sub(r"^(?:https?://)?(?:www\.)?instagram\.com/", "", str(v).strip(), flags=re.I)
    n = re.split(r"[/?#]", n)[0].lstrip("@").lower()
    if not re.fullmatch(r"[a-z0-9._]{1,30}", n):
        raise ValueError(f"Nom Instagram « {v} » invalide : lettres, chiffres, points et tirets bas seulement.")
    return n


IDENTIFIANTS = {"telephone": telephone, "email": email, "instagram": instagram}


def yaml(v):
    """Valeur écrite dans l'en-tête, entre guillemets quand YAML y lirait autre chose que ce texte."""
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(yaml(" ".join(str(x).replace(",", " ").split())) for x in v if str(x).strip()) + "]"
    t = navi._propre(v, TEXTE_MAX).replace("\\", "/")
    piege = (re.match(r"[-?:]\s|[-?:]$|[,\[\]{}#&*!|>'\"%@`+]", t) or ": " in t or " #" in t or t.endswith(":")
             or re.search(r"[\[\]{}]", t) or re.fullmatch(r"[\d.,_:eExX]+|true|false|yes|no|on|off|null|~", t, re.I))
    return '"' + t.replace('"', "'") + '"' if t and piege else t


def _liste(v):
    return [x for x in (navi._propre(p, 120) for p in (v if isinstance(v, list) else str(v or "").split(","))) if x]


def valeur_propre(cle, v, actuelle=None):
    """-> texte à écrire après « cle: ». ValueError avec une phrase claire si la valeur ne va pas."""
    c = CHAMPS[cle]
    if c["genre"] == "liste":
        return yaml(_liste(v))
    if isinstance(v, (list, dict)):
        raise ValueError(f"{c['nom']} : une seule valeur.")
    t = navi._propre(v, TEXTE_MAX)
    if not t:
        return ""
    if cle in IDENTIFIANTS:
        return yaml(IDENTIFIANTS[cle](t))
    if c["genre"] == "choix":
        if t == actuelle:                           # valeur déjà dans la note, hors de la liste : on la garde
            return yaml(t)
        bon = navi._choisir(t, c["choix"], {})
        if not bon:
            raise ValueError(f"{c['nom']} : choisis parmi {', '.join(c['choix'])}.")
        return bon
    if c["genre"] == "nombre":
        if not re.fullmatch(r"\d{1,4}", t) or int(t) < 1:
            raise ValueError(f"{c['nom']} : un nombre de jours, ou rien.")
        return str(int(t))
    if c["genre"] == "date":
        try:
            return datetime.date.fromisoformat(t).isoformat()
        except ValueError:
            raise ValueError(f"{c['nom']} : une date.")
    return yaml(t)


# ---------------------------------------------------------------------------
# Lecture d'une note
# ---------------------------------------------------------------------------
def lire_entete(contenu):
    """{cle: texte, ou liste pour les champs de genre liste}, listes sur plusieurs lignes comprises."""
    e = obsidian._entete((contenu or "").replace("\r\n", "\n"))[0]
    out = {}
    for cle, valeurs in e.items():
        out[cle] = [v for v in valeurs if v] if CHAMPS.get(cle, {}).get("genre") == "liste" or cle == "tags" else ", ".join(valeurs)
    return out


def reservee(e):
    """Fiche réservée au travail : la case, sinon les anciennes fiches client."""
    choix = navi._sans_accents(e.get(RESERVE) or "")
    return choix in ("oui", "true") if choix else navi._sans_accents(e.get("categorie") or "") in ("client", "clients") or bool(e.get("client"))


def navi_repond(entete, contenu):
    """« oui », « non » ou "" : le champ de la fiche, sinon la derniere ligne « Navi répond : … » que Navi y a notee (lot 74)."""
    lignes = re.findall(r"navi r[ée]pond\s*:\s*\**\s*(oui|non)\b", contenu or "", re.I)
    champ = navi._sans_accents(entete.get("navi_repond") or "")
    return champ if champ in ("oui", "non") else lignes[-1].lower() if lignes else ""


def nom_complet(entete, titre):
    return " ".join(x for x in (entete.get("prenom"), entete.get("nom")) if x) or titre


def lire():
    """Toutes les fiches (notes « type: contact » du dossier Contact/), avec le compte des jours sans échange."""
    auj = navi._aujourd_hui()
    out = []
    for chemin, titre, contenu in navi._requete(
            "SELECT chemin, titre, contenu FROM obsidian_note WHERE chemin ILIKE 'Contact/%%' ORDER BY chemin"):
        e = lire_entete(contenu)
        if e.get("type") != "contact":
            continue
        dernier = e.get("dernier_contact") or ""
        try:
            depuis = (auj - datetime.date.fromisoformat(dernier[:10])).days
        except ValueError:
            depuis = None
        relance = e.get("relance_jours") or ""
        relance = int(relance) if relance.isdigit() else 0
        out.append({"chemin": chemin, "titre": titre, "nom": nom_complet(e, titre), "travail": reservee(e), "navi_repond": navi_repond(e, contenu), "entete": e,
                    "dernier": dernier, "depuis": depuis, "relance": relance,
                    "a_relancer": bool(relance and (depuis is None or depuis >= relance))})
    return out


def _parties(texte):
    """[(titre, première ligne du contenu, ligne après la fin)] des « ## », hors blocs de code et remarques %%."""
    lignes, out = texte.split("\n"), []
    b = navi._bornes_entete(texte)
    code = remarque = False
    for i in range(b[1] + 1 if b else 0, len(lignes)):
        l = lignes[i]
        if re.match(r"\s*(```|~~~)", l) and not remarque:
            code = not code
        elif not code:
            if l.count("%%") % 2:
                remarque = not remarque
            elif l.startswith("## ") and not remarque:
                if out:
                    out[-1][2] = i
                out.append([l[3:].strip(), i + 1, len(lignes)])
    return [tuple(p) for p in out]


_AIDE = re.compile(r"^[ \t]*<!--(.*?)-->[ \t]*$\n?", re.S | re.M)


def _texte_partie(lignes):
    """-> (texte écrit par l'utilisateur, aide du modèle)."""
    brut = "\n".join(lignes)
    return _AIDE.sub("", brut).strip("\n").rstrip(), " ".join(" ".join(_AIDE.findall(brut)).split())


def _cle(titre):
    return navi._sans_accents(titre.replace("’", "'"))


def _a_lire(texte):
    """Ce qu'il y a à lire dans une partie : sans les commentaires ni les lignes « - Poste : » laissées vides."""
    lignes = [l.rstrip() for l in re.sub(r"<!--.*?-->", "", texte, flags=re.S).split("\n")]
    garde = []
    for i, l in enumerate(lignes):
        vide = re.match(r"\s*-\s+[^:]*:(\*\*)?\s*$", l)
        retrait = lambda x: len(x) - len(x.lstrip())
        sous_liste = i + 1 < len(lignes) and lignes[i + 1].strip() and retrait(lignes[i + 1]) > retrait(l)
        if vide and not sous_liste:
            continue
        garde.append(l)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(garde)).strip("\n")


_RE_ECHANGE = re.compile(r"^\s*-\s+(\d{4}-\d{2}-\d{2})\s*(?:[—–:-]\s*(.*))?$")


def _echanges(texte):
    out = []
    for l in texte.split("\n"):
        m = _RE_ECHANGE.match(l)
        if m:
            morceaux = re.split(r"\s+[—–]\s+", (m.group(2) or "").strip(), maxsplit=1)
            canal, sujets = morceaux if len(morceaux) == 2 else ("", morceaux[0])
            out.append({"date": m.group(1), "canal": "" if canal == "?" else canal, "sujets": sujets})
        elif l.strip():
            out.append({"date": "", "canal": "", "sujets": l.strip().removeprefix("- ")})
    return sorted(out, key=lambda x: x["date"], reverse=True)


def _note(chemin):
    """(chemin relatif, texte, date du fichier) d'une fiche de contact, et rien d'autre du coffre."""
    _, rel, texte, mtime = navi._lire_note_coffre(str(chemin or ""))
    if texte is None or not rel.lower().startswith("contact/") or lire_entete(texte).get("type") != "contact":
        raise HTTPException(404, "Cette fiche n'existe pas (ou plus). Recharge la liste.")
    return rel, texte.replace("\r\n", "\n"), mtime


def _appareils(chemin):
    return [{"nom": n, "present": bool(p)} for n, p in navi._requete(
        """SELECT f.nom, bool_or(COALESCE(p.actif, false)) FROM appareil_reseau f
           LEFT JOIN reseau_presence p ON p.mac = f.mac WHERE f.contact=%s GROUP BY f.mac, f.nom ORDER BY f.nom""", (chemin,))]


def _decouper(texte):
    """-> (parties [{i, titre, texte, aide, vue}], échanges du plus récent au plus ancien)."""
    lignes, parties, echanges = texte.split("\n"), [], []
    aides = {_cle(t): a for t, a in PARTIES}
    for i, (t, a, b) in enumerate(_parties(texte)):
        contenu, aide = _texte_partie(lignes[a:b])
        if _cle(t) == _cle(ECHANGES):
            echanges += _echanges(contenu)
        else:
            parties.append({"i": i, "titre": t, "texte": contenu, "aide": aides.get(_cle(t)) or aide, "vue": _a_lire(contenu)})
    return parties, sorted(echanges, key=lambda x: x["date"], reverse=True)


def pour_navi(texte, titre):
    """La fiche telle que Navi la lit : courte, sans rien de vide, l'essentiel d'abord (coupé par la fin si besoin)."""
    e = lire_entete(texte)
    parties, echanges = _decouper(texte)
    dit = lambda v: ", ".join(v) if isinstance(v, list) else v
    out = [nom_complet(e, titre)] + (["WORK ONLY: use this card for work, never in a personal message."] if reservee(e) else [])
    out += [f"{c}: {dit(e[c])}" for c in CHAMPS if e.get(c) and c not in ("prenom", "nom", RESERVE)]
    ordre = [_cle(t) for t, _ in PARTIES if t not in (ECHANGES, "Notes libres")]
    rang = lambda p: ordre.index(_cle(p["titre"])) if _cle(p["titre"]) in ordre else len(ordre) + (_cle(p["titre"]) == _cle("Notes libres"))
    blocs = [f"## {p['titre']}\n{p['vue']}" for p in sorted(parties, key=rang) if p["vue"]]
    if echanges:
        lignes = [" — ".join(x for x in (x["date"], x["canal"], x["sujets"][:200]) if x) for x in echanges[:NAVI_ECHANGES]]
        reste = len(echanges) - len(lignes)
        blocs.insert(min(2, len(blocs)), "## Derniers échanges\n" + "\n".join(lignes) + (f"\n({reste} plus anciens non montrés)" if reste else ""))
    t = "\n".join(out + blocs)
    return t if len(t) <= NAVI_MAX else t[:NAVI_MAX].rstrip() + "\n…(fiche coupée : trop longue)"


def fiche(chemin):
    rel, texte, mtime = _note(chemin)
    e, titre = lire_entete(texte), obsidian._titre(rel)
    parties, echanges = _decouper(texte)
    vues = {_cle(p["titre"]) for p in parties} | {_cle(ECHANGES)}
    champs = {c: e[c] for c in CHAMPS if e.get(c) and c != RESERVE}
    for c, lire_ in IDENTIFIANTS.items():             # fiche écrite avant le lot 64 : montrée au propre, note intacte
        try:
            champs[c] = lire_(champs[c])
        except (KeyError, ValueError):
            pass
    resume = next((r for r in lire() if r["chemin"] == rel), {})
    lue = pour_navi(texte, titre)
    return {"chemin": rel, "mtime": mtime, "titre": titre, "nom": nom_complet(e, titre), "travail": reservee(e), "champs": champs,
            "parties": parties, "manquantes": [{"titre": t, "aide": a} for t, a in PARTIES if _cle(t) not in vues],
            "echanges": echanges, "appareils": _appareils(rel), "photo": contacts_photos.adresses().get(rel),
            "conversation": bool(navi._requete("SELECT 1 FROM message_fil WHERE contact=%s LIMIT 1", (rel,))), "depuis": resume.get("depuis"),
            "a_relancer": resume.get("a_relancer", False), "jetons": max(10, int(round(len(lue) / 3.5, -1))), "coupee": len(lue) > NAVI_MAX}


# ---------------------------------------------------------------------------
# Écriture dans une note (texte -> texte), partagée avec Navi
# ---------------------------------------------------------------------------
def _ajouter_partie(texte, titre, contenu):
    """Nouvelle partie, avant « Échanges » s'il existe, sinon à la fin."""
    lignes = texte.rstrip("\n").split("\n")
    ou = next((a - 1 for t, a, _ in _parties(texte) if _cle(t) == _cle(ECHANGES)), None)
    bloc = [f"## {titre}", contenu, ""]
    if ou is None:
        ou, bloc = len(lignes), [""] + bloc
    lignes[ou:ou] = bloc
    return "\n".join(lignes).rstrip("\n") + "\n"


def ajouter_echange(texte, date, canal, sujets):
    """Une ligne dans « Échanges », et « dernier_contact » si cet échange est le plus récent."""
    texte = navi._ajouter_dans_section(texte, ECHANGES, f"- {date} — {canal or '?'} — {sujets}")
    actuel = lire_entete(texte).get("dernier_contact") or ""
    return navi._yaml_maj(texte, "dernier_contact", date) if not actuel or actuel[:10] < date else texte


def nouvelle(titre, champs):
    """-> (chemin, texte) d'une nouvelle fiche. champs : {cle: texte YAML}.
    Les parties viennent de la note modèle si elle existe. Ni champ vide ni commentaire : la note reste courte."""
    auj = navi._aujourd_hui().isoformat()
    _, _, base, _ = navi._lire_note_coffre(MODELE)
    base = (base or "---\ntype: contact\ntags: [contact]\n---\n\n# {{title}}\n\n" + "\n\n".join(f"## {t}" for t, _ in PARTIES) + "\n")
    base = re.sub(r"<!--.*?-->|%%.*?%%", "", base.replace("\r\n", "\n"), flags=re.S)
    texte = base.replace("{{date:YYYY-MM-DD}}", auj).replace("{{title}}", titre)
    b = navi._bornes_entete(texte)
    if b:
        lignes = texte.split("\n")
        pleine = lambda i: not re.match(r"[\w-]+\s*:\s*(\[\s*\])?\s*$", lignes[i]) or re.match(r"\s*- ", lignes[i + 1])
        texte = "\n".join([lignes[0]] + [lignes[i] for i in range(*b) if pleine(i)] + lignes[b[1]:])
    texte = navi._yaml_maj(re.sub(r"\n{3,}", "\n\n", texte), "type", "contact")
    for cle, v in champs.items():
        texte = navi._yaml_maj(texte, cle, v)
    return f"{DOSSIER}/{titre}.md", navi._yaml_maj(texte, "maj", auj).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _champs_demandes(champs, actuels):
    if not isinstance(champs, dict) or any(c not in CHAMPS for c in champs):
        raise HTTPException(400, "Champ inconnu.")
    try:
        return {c: valeur_propre(c, v, actuels.get(c)) for c, v in champs.items()}
    except ValueError as e:
        raise HTTPException(400, str(e))


def _enregistrer(rel, texte, mtime):
    try:
        obsidian.obsidian_enregistrer({"chemin": rel, "contenu": texte, "mtime": mtime})
    except HTTPException as e:
        if e.status_code == 409:
            raise HTTPException(409, "Cette fiche a changé ailleurs (Obsidian, Navi ou un autre onglet) pendant que tu "
                                     "l'écrivais. Ta version est gardée dans l'historique de la note. Rouvre la fiche.")
        raise


def _doublons(chemin, cles):
    """Même numéro, mail ou compte Instagram sur deux fiches : on ne saurait plus qui écrit."""
    fiches, out = lire(), []

    def identifiant(f, cle):
        try:
            return IDENTIFIANTS[cle](f["entete"].get(cle) or "")
        except ValueError:
            return None
    moi = next((f for f in fiches if f["chemin"] == chemin), None)
    for cle in cles:
        v = moi and identifiant(moi, cle)
        autres = [f["nom"] for f in fiches if v and f["chemin"] != chemin and identifiant(f, cle) == v]
        if autres:
            out.append(f"{CHAMPS[cle]['nom']} : aussi sur la fiche de {', '.join(autres)}.")
    return out


@router.get("/api/contacts")
def contacts_liste():
    if not obsidian.actif():
        raise HTTPException(503, "Coffre Obsidian absent : le volume hub-obsidian n'est pas monté.")
    obsidian.indexer()
    photos = contacts_photos.adresses()

    def ligne(f):
        e = f["entete"]
        textes = [x for x in (e.get("relation"), e.get("poste"), e.get("client") or e.get("organisation") or e.get("entreprise")) if x]
        cherche = [f["nom"], f["titre"], *textes, *(e.get("aliases") or []), *(e.get("je_l_appelle") or []),
                   *(e.get(c) or "" for c in ("surnom", "nom_telephone", "instagram", "email", "telephone", "organisation", "localisation"))]
        return {**{c: f[c] for c in ("chemin", "nom", "travail", "dernier", "depuis", "relance", "a_relancer")},
                "photo": photos.get(f["chemin"]), "detail": " · ".join(dict.fromkeys(textes)), "cherche": navi._sans_accents(" | ".join(x for x in cherche if x))}
    return {"contacts": sorted((ligne(f) for f in lire()), key=lambda f: navi._sans_accents(f["nom"])),
            "groupes": GROUPES, "anciens": ANCIENS, "canaux": ["en vrai", *navi.CANAUX], "aujourd_hui": navi._aujourd_hui().isoformat()}


@router.get("/api/contacts/fiche")
def contacts_fiche(chemin: str):
    return fiche(chemin)


@router.post("/api/contacts")
def contacts_creer(payload: dict = Body(...)):
    """{prenom, nom, relation?} -> la fiche créée."""
    champs = _champs_demandes({c: payload[c] for c in ("prenom", "nom", "relation") if payload.get(c)}, {})
    if not champs:
        raise HTTPException(400, "Donne au moins un prénom ou un nom.")
    titre = navi._nom_fichier(" ".join(navi._propre(payload.get(c), 60) for c in ("prenom", "nom")).strip())
    if not titre:
        raise HTTPException(400, "Donne au moins un prénom ou un nom.")
    if any(navi._sans_accents(f["titre"]) == navi._sans_accents(titre) for f in lire()):
        raise HTTPException(409, f"Une fiche « {titre} » existe déjà. Si c'est quelqu'un d'autre, ajoute de quoi les distinguer.")
    rel, texte = nouvelle(titre, champs)
    contacts_photos.oublier(rel)
    obsidian.obsidian_creer({"dossier": rel.rsplit("/", 1)[0], "titre": titre, "contenu": texte})
    return fiche(rel)


@router.put("/api/contacts/fiche")
def contacts_modifier(payload: dict = Body(...)):
    """{chemin, mtime, champs?: {cle: valeur}, parties?: [{i ou titre, texte}]} : seulement ce qui change."""
    rel, avant, _ = _note(payload.get("chemin"))
    mtime = payload.get("mtime")
    if not isinstance(mtime, (int, float)):
        raise HTTPException(400, "Rouvre la fiche avant de la modifier.")
    e, texte = lire_entete(avant), avant
    champs = _champs_demandes(payload.get("champs") or {}, e)
    parties = payload.get("parties") or []
    if not isinstance(parties, list) or any(not isinstance(p, dict) or not isinstance(p.get("texte"), str) or len(p["texte"]) > PARTIE_MAX for p in parties):
        raise HTTPException(400, "Partie invalide ou trop longue.")
    propre = lambda t: re.sub(r"^#{1,2}(?=\s)", "###", t.replace("\r\n", "\n"), flags=re.M).strip("\n").rstrip()
    lues, lignes = _parties(texte), texte.split("\n")
    # De la dernière à la première : les numéros de ligne des précédentes restent justes.
    for p in sorted((p for p in parties if p.get("i") is not None), key=lambda p: -p["i"] if isinstance(p["i"], int) else 0):
        if not isinstance(p["i"], int) or not 0 <= p["i"] < len(lues) or _cle(lues[p["i"]][0]) == _cle(ECHANGES):
            raise HTTPException(400, "Partie inconnue : rouvre la fiche.")
        _, a, b = lues[p["i"]]
        lignes[a:b] = ([propre(p["texte"])] if propre(p["texte"]) else []) + [""]
    texte = "\n".join(lignes)
    for cle, v in champs.items():
        if v or cle in e:
            texte = navi._yaml_maj(texte, cle, v)
    for p in (p for p in parties if p.get("i") is None and propre(p["texte"])):
        cle, vues = _cle(str(p.get("titre") or "")), {_cle(t) for t, _, _ in _parties(texte)}
        titre = next((t for t, _ in PARTIES if _cle(t) == cle and t != ECHANGES and cle not in vues), None)
        if not titre:
            raise HTTPException(400, "Partie inconnue : rouvre la fiche.")
        texte = _ajouter_partie(texte, titre, propre(p["texte"]))
    if texte != avant:
        _enregistrer(rel, navi._yaml_maj(texte.rstrip("\n") + "\n", "maj", navi._aujourd_hui().isoformat()), mtime)
    return {**fiche(rel), "avertissements": _doublons(rel, [c for c in IDENTIFIANTS if champs.get(c)])}


@router.post("/api/contacts/echange")
def contacts_echange(payload: dict = Body(...)):
    """{chemin, date, canal, sujets}."""
    rel, texte, mtime = _note(payload.get("chemin"))
    sujets = navi._propre(payload.get("sujets"), 400)
    canal = navi._propre(payload.get("canal"), 30)
    try:
        date = datetime.date.fromisoformat(str(payload.get("date") or ""))
    except ValueError:
        raise HTTPException(400, "Donne la date de l'échange.")
    if date > navi._aujourd_hui():
        raise HTTPException(400, "Cette date n'est pas encore passée.")
    if not sujets:
        raise HTTPException(400, "Écris en quelques mots de quoi vous avez parlé.")
    texte = ajouter_echange(texte, date.isoformat(), canal, sujets)
    _enregistrer(rel, navi._yaml_maj(texte, "maj", navi._aujourd_hui().isoformat()), mtime)
    return fiche(rel)
