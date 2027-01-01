"""nutrition_notes.py — L'espace nutrition du coffre (lot 62) : ce que l'utilisateur mange, aime et refuse.

Une seule note, « Nutrition/Nutrition - Préférences », a lui : il l'ecrit dans Obsidian ou dans le hub. Le code la
lit pour le menu de la semaine ; Navi la lit pour en parler. Elle n'y ecrit jamais seule : elle propose une ligne,
L'utilisateur accepte (POST /api/menu/preference, rejoue par propositions.py).

La note est reconnue par ses titres de parties, et chaque ligne « - … » compte. Une partie absente est vide. La note
manquante est creee avec le modele ci-dessous ; une note presente n'est jamais remplacee. Deplacee dans un autre
dossier, elle est retrouvee par son titre.
"""
import re

import cuisine
import navi
import obsidian

DOSSIER = "Nutrition"
TITRE = "Nutrition - Préférences"
# cle -> titre de la partie dans la note
PARTIES = {"refuse": "Je ne mange pas", "aime": "J'aime", "maison": "Toujours à la maison", "regle": "Mes règles"}
LIGNES_MAX, LIGNE_MAX = 80, 160

MODELE = """---
type: nutrition
tags: [nutrition]
---

# Nutrition - Préférences

Le menu de la semaine suit cette note. Écris une ligne par idée, avec un tiret devant.

## Je ne mange pas

<!-- Refus et allergies. Une recette qui contient un de ces aliments n'est jamais proposée. Exemple : - céleri -->

## J'aime

<!-- Ces aliments et ces plats passent devant les autres. Exemple : - saumon -->

## Toujours à la maison

<!-- Ces produits ne vont jamais sur la liste de courses par le menu. -->
- sel
- poivre
- huile d'olive

## Mes règles

<!-- En phrases, pour Navi : elle en tient compte quand elle choisit. Exemple : - pas de plat long en semaine -->
"""


def _mots(texte):
    """Mots comparables : sans accents, sans ponctuation, sans pluriel."""
    return [m[:-1] if len(m) > 3 and m.endswith(("s", "x")) else m
            for m in re.findall(r"[a-z0-9]+", cuisine._normaliser(texte))]


_VIDES = {"pa", "pas", "de", "d", "du", "des", "le", "la", "les", "l", "un", "une", "aucun", "aucune", "sans", "jamais", "tout", "tous", "toute"}


def aliments(lignes):
    """Aliments cites par des lignes ecrites a la main : « pas de porc, ni céleri (allergie) » -> [porc, céleri]."""
    out = []
    for ligne in lignes:
        for x in re.split(r"[,;/]|\b(?:et|ni|ou)\b", re.sub(r"\(.*?\)|:.*$", "", ligne)):
            mots = re.findall(r"[\w-]+", x)
            while mots and cuisine._normaliser(mots[0]) in _VIDES:
                mots.pop(0)
            if mots:
                out.append(" ".join(mots))
    return list(dict.fromkeys(out))


def contient(texte, aliment):
    """« Céleri-rave, cru » contient « céleri » ; « Ailes de poulet » ne contient pas « ail »."""
    t, a = _mots(texte), _mots(aliment)
    return bool(a) and any(t[i:i + len(a)] == a for i in range(len(t) - len(a) + 1))


def _chemin():
    r = navi._requete("SELECT chemin FROM obsidian_note WHERE lower(titre)=lower(%s) ORDER BY length(chemin) LIMIT 1", (TITRE,))
    return r[0][0] if r else f"{DOSSIER}/{TITRE}.md"


def _contenu():
    """-> (chemin, texte) ; cree la note si elle manque. (None, None) sans coffre."""
    if not obsidian.actif():
        return None, None
    for rel in dict.fromkeys((_chemin(), f"{DOSSIER}/{TITRE}.md")):      # l'index peut citer une note deplacee
        _, rel, texte, _ = navi._lire_note_coffre(rel)
        if texte is not None:
            return rel, texte
    navi._ecrire_note_directe(rel, MODELE)
    return rel, MODELE


def _partie_de(titre):
    t = _mots(titre)
    return next((cle for cle, nom in PARTIES.items() if _mots(nom) == t), None)


def lire():
    """{refuse, aime, maison, regle : [lignes], chemin}. Coffre illisible : « erreur » est rempli, et le menu le dit
    (un refus alimentaire ignore sans le dire serait dangereux)."""
    out = {cle: [] for cle in PARTIES}
    out.update(chemin=None, erreur=None)
    try:
        out["chemin"], texte = _contenu()
    except Exception as e:
        print("Nutrition : note illisible :", e)
        texte = None
    if texte is None:
        out["erreur"] = f"La note « {TITRE} » est illisible : tes refus ne sont pas pris en compte."
        return out
    cle = None
    for ligne in re.sub(r"<!--.*?-->", "", texte, flags=re.S).splitlines():
        if ligne.startswith("#"):
            cle = _partie_de(ligne.lstrip("#"))
            continue
        m = re.match(r"\s*[-*+]\s+(?:\[.\]\s+)?(.+)", ligne)
        if cle and m and len(out[cle]) < LIGNES_MAX:
            out[cle].append(" ".join(m.group(1).split())[:LIGNE_MAX])
    return out


def ajouter(cle, ligne):
    """Ajoute une ligne a une partie (proposition de Navi acceptee par l'utilisateur). -> False si elle y est deja."""
    rel, texte = _contenu()
    if texte is None:
        raise RuntimeError("coffre Obsidian indisponible")
    ligne = " ".join(str(ligne).split())[:LIGNE_MAX]
    if any(_mots(x) == _mots(ligne) for x in lire()[cle]):
        return False
    titre = next((l.lstrip("#").strip() for l in texte.splitlines() if l.startswith("## ") and _partie_de(l.lstrip("#")) == cle),
                 PARTIES[cle])
    navi._ecrire_note_directe(rel, navi._ajouter_dans_section(texte, titre, "- " + ligne))
    return True
