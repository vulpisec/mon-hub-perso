"""recherche.py — Recherche globale (barre du haut du hub).

GET /api/recherche?q=... cherche dans les notes (Obsidian et notes rapides), les documents (fichiers et
dossiers), les livres, les objets de valeur, les recettes, le frigo, la liste de courses,
l'agenda, les mouvements financiers et les albums photo.
Insensible a la casse et aux accents ; tous les mots doivent etre presents.
Chaque resultat indique le secteur de la page ou l'ouvrir.
"""
import threading

from fastapi import APIRouter

import documents
import obsidian
from db import connexion

router = APIRouter()

PAR_TYPE = 6
_ACCENTS = ("àâäáãåéèêëíìîïóòôöõúùûüçñœæÿ", "aaaaaaeeeeiiiiooooouuuucnoay")


def _norm_sql(expr):
    """Expression SQL : texte en minuscules, sans accents."""
    return f"translate(lower(coalesce({expr}, '')), '{_ACCENTS[0]}', '{_ACCENTS[1]}')"


def _norm(texte):
    t = (texte or "").lower()
    return t.translate(str.maketrans(_ACCENTS[0], _ACCENTS[1]))


def _condition(colonnes, mots):
    """Chaque mot doit apparaitre dans au moins une des colonnes."""
    blocs, params = [], []
    for m in mots:
        blocs.append("(" + " OR ".join(f"{_norm_sql(c)} LIKE %s" for c in colonnes) + ")")
        params += ["%" + m.replace("%", "").replace("_", "") + "%"] * len(colonnes)
    return " AND ".join(blocs), params


def _extrait(texte, mot, largeur=70):
    """Morceau de texte autour du premier mot trouve (pour les notes)."""
    t = " ".join((texte or "").split())
    i = _norm(t).find(mot)
    if i < 0:
        return t[:largeur * 2] + ("…" if len(t) > largeur * 2 else "")
    d = max(0, i - largeur)
    return ("…" if d else "") + t[d:i + largeur] + ("…" if i + largeur < len(t) else "")


SOURCES = [
    # (type, libelle, secteur, colonnes cherchees, requete sans WHERE, ORDER BY, mise en forme)
    ("obsidian", "Notes Obsidian", "notes", ["titre", "contenu", "chemin"],
     "SELECT chemin, titre, contenu FROM obsidian_note", "mtime DESC",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": (r[0].rsplit("/", 1)[0] + " · " if "/" in r[0] else "")
                   + _extrait(r[2], m[0], 50)}),
    ("fichier", "Documents", "notes", ["f.nom_original", "d.nom"],
     "SELECT f.id, f.nom_original, f.dossier_id, d.nom FROM fichier f JOIN dossier d ON d.id = f.dossier_id",
     "f.created_at DESC",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": "dans « " + r[3] + " »", "dossier_id": r[2]}),
    ("dossier", "Dossiers", "notes", ["nom"],
     "SELECT id, nom FROM dossier", "nom",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": "dossier", "dossier_id": r[0]}),
    ("livre", "Livres", "notes", ["titre", "auteur"],
     "SELECT id, titre, auteur, pourcent, termine_le FROM livre", "ajoute_le DESC",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": (r[2] + " · " if r[2] else "")
                   + ("lu" if r[4] else f"{float(r[3]):.0f} % lu")}),
    ("objet", "Objets de valeur", "maison", ["nom"],
     "SELECT id, nom, quantite, prix FROM objet", "nom",
     lambda r, m: {"id": r[0], "titre": r[1],
                   "detail": f"× {r[2]}" + (f" · {float(r[3]):.2f} €".replace(".", ",") if r[3] is not None else "")}),
    ("recette", "Recettes", "cuisine", ["nom"],
     "SELECT id, nom, portions FROM recette", "nom",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": f"{r[2] or 1} portion(s)"}),
    ("stock", "Frigo", "cuisine", ["nom"],
     "SELECT id, nom, quantite, unite, date_peremption FROM stock", "date_peremption NULLS LAST, nom",
     lambda r, m: {"id": r[0], "titre": r[1],
                   "detail": f"{float(r[2] or 0):g} {r[3] or ''}".strip()
                             + (f" · péremption {r[4].strftime('%d/%m')}" if r[4] else "")}),
    ("courses", "Liste de courses", "cuisine", ["nom"],
     "SELECT id, nom, coche FROM courses_article", "coche, cree_le",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": "déjà pris" if r[2] else "à acheter"}),
    ("evenement", "Agenda", "agenda", ["titre", "lieu"],
     "SELECT id, titre, jour, heure, lieu FROM evenement", "jour DESC",
     lambda r, m: {"id": r[0], "titre": r[1], "jour": r[2].isoformat(),
                   "detail": r[2].strftime("%d/%m/%Y") + (f" · {r[3].strftime('%H:%M')}" if r[3] else "")
                             + (f" · {r[4]}" if r[4] else "")}),
    ("mouvement", "Finance", "finance", ["m.libelle", "c.nom"],
     "SELECT m.id, m.libelle, m.montant, m.type, m.date_op, c.nom FROM finance_mouvement m "
     "LEFT JOIN finance_categorie c ON c.id = m.categorie_id", "m.date_op DESC",
     lambda r, m: {"id": r[0], "titre": r[1] or (r[5] or "Mouvement"),
                   "detail": ("+" if r[3] == "revenu" else "−") + f"{float(r[2]):.2f} €".replace(".", ",")
                             + " · " + r[4].strftime("%d/%m/%Y") + (f" · {r[5]}" if r[5] else "")}),
    ("album", "Albums photo", "photos", ["nom"],
     "SELECT id, nom FROM album", "nom",
     lambda r, m: {"id": r[0], "titre": r[1], "detail": "album"}),
]


# Notes Obsidian deja preparees pour la recherche (lot 40) : retirer les accents de tout le coffre a
# chaque recherche etait tres lent. Le texte prepare reste en memoire ; xmin et ctid (tenus par
# PostgreSQL) changent a chaque modification d'une note, qui est alors relue.
_notes_pretes = {}                # chemin -> (xmin, ctid, texte sans accents)
_notes_verrou = threading.Lock()


def _notes_trouvees(cur, mots):
    """Chemins des notes qui contiennent tous les mots (titre, contenu ou chemin)."""
    cur.execute("SELECT chemin, xmin::text, ctid::text FROM obsidian_note")
    actuelles = {c: (x, t) for c, x, t in cur.fetchall()}
    with _notes_verrou:
        for c in [c for c in _notes_pretes if c not in actuelles]:
            del _notes_pretes[c]
        a_lire = [c for c, v in actuelles.items() if c not in _notes_pretes or _notes_pretes[c][:2] != v]
        if a_lire:
            cur.execute("SELECT chemin, titre, contenu, xmin::text, ctid::text FROM obsidian_note WHERE chemin = ANY(%s)",
                        (a_lire,))
            for c, titre, contenu, x, t in cur.fetchall():
                _notes_pretes[c] = (x, t, _norm(titre) + "\n" + _norm(contenu) + "\n" + _norm(c))
        mots = [m.replace("%", "").replace("_", "") for m in mots]
        return [c for c, v in _notes_pretes.items() if all(m in v[2] for m in mots)]


def _contacts_trouves(cur, chemins, mots):
    """Fiches de contact (lot 65) : un groupe a part, qui ouvre la page Contacts. Le nom et le lien avec la personne
    seulement, jamais un extrait de la note. Ceux dont le nom correspond passent devant."""
    import contacts
    cur.execute("SELECT chemin, titre, contenu FROM obsidian_note WHERE chemin = ANY(%s)", (list(chemins),))
    out = []
    for chemin, titre, contenu in cur.fetchall():
        e = contacts.lire_entete(contenu)
        nom = contacts.nom_complet(e, titre)
        out.append((not all(m in _norm(nom) for m in mots), _norm(nom),
                    {"id": chemin, "titre": nom, "detail": e.get("relation") or "fiche de contact", "type": "contact", "secteur": "contacts"}))
    return [r for _, _, r in sorted(out, key=lambda x: x[:2])[:PAR_TYPE]]


@router.get("/api/recherche")
def rechercher(q: str = ""):
    mots = [_norm(m) for m in q.split() if m.strip()][:6]
    if not mots or sum(len(m) for m in mots) < 2:
        return {"q": q, "groupes": [], "total": 0}
    groupes = []
    with connexion() as conn, conn.cursor() as cur:
        for typ, libelle, secteur, colonnes, requete, ordre, forme in SOURCES:
            cond, params = _condition(colonnes, mots)
            try:
                fiches = []
                if typ == "obsidian":
                    trouvees, cachees = _notes_trouvees(cur, mots), obsidian.fiches(cur)
                    cond, params = "chemin = ANY(%s)", [[c for c in trouvees if c not in cachees]]
                    fiches = _contacts_trouves(cur, cachees.intersection(trouvees), mots)
                # Factures des objets et leurs dossiers (lot 75) : elles se trouvent par l'objet, dans Maison.
                if typ in ("fichier", "dossier"):
                    factures, caches = documents.masques(cur)
                    cond += " AND NOT (" + ("f.id" if typ == "fichier" else "id") + " = ANY(%s))"
                    params = params + [list(factures if typ == "fichier" else caches)]
                cur.execute(f"{requete} WHERE {cond} ORDER BY {ordre} LIMIT %s", params + [PAR_TYPE])
                lignes = cur.fetchall()
            except Exception as e:          # table absente (module jamais ouvert) : on passe
                conn.rollback()
                print("Recherche :", typ, str(e).split("\n")[0])
                continue
            if fiches:
                groupes.append({"type": "contact", "libelle": "Contacts", "secteur": "contacts", "resultats": fiches})
            if lignes:
                groupes.append({"type": typ, "libelle": libelle, "secteur": secteur,
                                "resultats": [dict(forme(r, mots), type=typ, secteur=secteur) for r in lignes]})
    return {"q": q, "groupes": groupes, "total": sum(len(g["resultats"]) for g in groupes)}
