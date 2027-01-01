"""navi_prise.py — La « prise » de Navi : ses outils offerts a un agent, en MCP (lot 41).

Un agent (Hermes) peut faire tourner Navi avec le modele choisi par l'utilisateur, en ligne ou local.
Il ne recoit ni la base ni l'API du hub : seulement les outils de Navi (navi.py), par le
protocole MCP, sur POST /api/mcp. Les calculs, les regles d'ecriture et le journal restent ici.

Ce qui peut sortir de la machine
--------------------------------
Avec un modele en ligne, tout resultat d'outil part chez le fournisseur du modele. Le tri est
donc fait par CE fichier, pas par les consignes du modele :
  - la prise est coupee tant que l'utilisateur ne l'active pas (carte Navi, ⚙) ;
  - chaque domaine a un interrupteur (DOMAINES). Domaine ferme : ses outils ne sont pas offerts,
    et un appel direct est refuse et note au journal ;
  - les outils qui melangent les domaines (resume du jour, recherche, agenda, meteo) sont filtres
    rubrique par rubrique. Une rubrique inconnue n'est PAS transmise ;
  - agenda du travail ferme : ses evenements deviennent « occupé », sans titre ni lieu ;
  - notes fermees : seules les notes choisies par l'utilisateur (titre exact) peuvent etre lues ;
  - les photos et les mots de passe ne passent jamais par la prise, meme en local.
Le hub ne sait pas quel modele l'agent utilise : il suppose toujours « en ligne ». Seul le reglage
« ou » = « local », change par l'utilisateur, ouvre tous les domaines.

Contenu venu de l'exterieur
---------------------------
Navi.py transforme une ecriture directe en proposition quand la meme reponse a lu un texte venu
d'ailleurs (protection contre les ordres caches). Ici, le hub ne voit pas ou commence et finit une
reponse, et l'agent garde les anciens resultats dans sa conversation : la marque dure donc
DUREE_EXTERIEUR_S apres la derniere lecture exterieure. Si l'agent a d'autres prises (mail, web...),
que le hub ne voit pas, le reglage « prises_exterieures » met TOUTES les ecritures en propositions.

Protocole : JSON-RPC 2.0 sur HTTP (« Streamable HTTP »), sans session ni flux : une requete, une
reponse JSON. Versions a poignee de main (« initialize »), que les clients plus recents savent
encore parler. Acces : jeton aux droits « navi » (acces.py), qui n'ouvre rien d'autre.

Routes :
  POST   /api/mcp                 la prise (jeton « navi » seulement)
  GET    /api/navi/prise          reglages, domaines, etat du jeton (session)
  PUT    /api/navi/prise          changer les reglages (session)
  GET    /api/navi/prise/apercu   ce que recevrait le modele pour un outil de lecture (session)
  POST   /api/navi/prise/jeton    nouveau jeton, l'ancien est revoque (session)
  DELETE /api/navi/prise/jeton    revoquer le jeton (session)
"""
import datetime
import json
import re
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from db import connexion
import acces
import navi
import navi_notes
import navi_tout

router = APIRouter()

CLE_REGLAGE = "navi_prise"
NOM_JETON = "Navi (agent)"
ACTEUR = "navi (agent)"
CORPS_MAX = 256 * 1024
DUREE_EXTERIEUR_S = 2 * 3600
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")      # la premiere est proposee a un client inconnu
OCCUPE = "occupé"

# cle, libelle, ouvert en ligne au depart, explication, outils (choix de l'utilisateur)
DOMAINES = [
    ("sante", "Sport et santé", True, "Séances, sommeil, fréquence cardiaque, récupération.",
     ("sante", "sport", "synchroniser_montre", "noter_seance", "objectif_sport", "type_semaine")),
    ("cuisine", "Cuisine et courses", True, "Repas, menu, calories, frigo, recettes, liste de courses.",
     ("cuisine", "menu", "ajouter_courses", "cocher_courses", "modifier_frigo", "noter_repas", "noter_eau", "creer_recette", "changer_menu",
      "proposer_preference_repas")),
    ("meteo", "Météo", True, "Prévisions, avec le nom de ta ville.", ("meteo",)),
    ("veille", "Veille tech", True, "Articles publics retenus pour toi.", ("veille",)),
    ("agenda", "Agenda personnel", True, "Titres, dates et lieux de tes calendriers.",
     ("agenda", "ajouter_evenement", "modifier_evenement", "silence_rappels")),
    ("memoire", "Retenir ce que tu lui dis", True, "Écriture seule : elle ajoute à sa mémoire, sans la relire.",
     ("memoriser", "noter_demande")),
    ("agenda_travail", "Agenda du travail", False, "Fermé : elle voit seulement « occupé ».", ()),
    ("finance", "Finance", False, "Comptes, dépenses, budgets. Toujours chez toi, jamais en ligne.",
     ("finance", "noter_depense", "ranger_depense", "regler_budget", "suivre_abonnement", "creer_categorie")),
    ("contacts", "Contacts", False, "Fiches des personnes que tu connais.",
     ("contacts", "mettre_a_jour_contact", "creer_contact")),
    ("presence", "Présence à la maison", False, "Qui est chez toi, arrivées et départs, appareils inconnus.",
     ("presence",)),
    ("notes", "Notes et documents", False, "Coffre Obsidian, noms des documents et des livres.",
     ("proposer_note_rapide", "verifier_notes", "ranger_memoire", "noter_chez_moi", "proposer_regle")),
    ("fiches", "Fiches de méthode", False, "Les fiches courtes de Navi (sport, repas, agenda…), sans celles marquées privées.",
     ("ouvrir_fiches",)),
    ("maison", "Objets et compteurs", False, "Objets de valeur et leurs prix, électricité, eau.", ("maison",)),
]
# Lot 73 : jamais ouverts a un modele en ligne, quoi que disent les reglages (choix de l'utilisateur).
# Seule exception, lot 79 : le bouton « tout par l'API », voir sans_tri.
TOUJOURS_ICI = ("finance",)
DOMAINE_OUTIL = {o: cle for cle, _, _, _, outils in DOMAINES for o in outils}
LIBELLE_DOMAINE = {cle: libelle for cle, libelle, _, _, _ in DOMAINES}
# Outils offerts des que la prise est active : ils filtrent eux-memes leur contenu.
OUTILS_FILTRES = ("resume_du_jour", "rechercher", "lire_note")

# Rubriques de resume.resume_jour() -> domaine qui les ouvre (None = sans donnee personnelle sensible).
RUBRIQUES = {"genere_le": None, "date": None, "sauvegarde": None, "propositions": None,
             "sommeil": "sante", "activite": "sante", "sport": "sante",
             "frigo": "cuisine", "courses": "cuisine", "menu": "cuisine", "nutrition": "cuisine", "eau": "cuisine",
             "finance": "finance", "notes_recentes": "notes", "agenda": "agenda", "prochain_rappel": "agenda"}
MODULES_ALERTES = {"frigo": "cuisine", "montre": "sante", "sport": "sante", "finance": "finance", "objets": "maison",
                   "compteurs": "maison", "notes": "notes", "reseau": "presence", "sauvegarde": None}
# Types de recherche.SOURCES -> domaine. « album » (photos) n'y est pas : jamais transmis.
TYPES_RECHERCHE = {"obsidian": "notes", "fichier": "notes", "dossier": "notes", "livre": "notes", "objet": "maison",
                   "recette": "cuisine", "stock": "cuisine", "courses": "cuisine", "evenement": "agenda",
                   "mouvement": "finance", "contact": "contacts"}
# Un calendrier du hub au nom professionnel est traite comme celui du travail.
_RE_TRAVAIL = re.compile(r"\b(travail|boulot|taf|pro|professionnel|work|job|bureau|outlook|teams)\b")


# ---------------------------------------------------------------------------
# Reglages
# ---------------------------------------------------------------------------
def reglages():
    """Reglages enregistres. Valeur absente ou illisible : celle de depart (prise coupee, domaines fermes)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
        r = cur.fetchone()
    try:
        lu = json.loads(r[0]) if r else {}
    except (TypeError, ValueError):
        lu = {}
    if not isinstance(lu, dict):
        lu = {}
    domaines = lu.get("domaines") if isinstance(lu.get("domaines"), dict) else {}
    notes = lu.get("notes_ouvertes") if isinstance(lu.get("notes_ouvertes"), list) else []
    return {"active": lu.get("active") is True,
            "ou": "local" if lu.get("ou") == "local" else "en_ligne",
            "prises_exterieures": lu.get("prises_exterieures") is True,
            "domaines": {cle: (domaines[cle] is True) if cle in domaines else depart
                         for cle, _, depart, _, _ in DOMAINES},
            "notes_ouvertes": [str(n) for n in notes if str(n).strip()]}


def sans_tri(r):
    """Modele chez l'utilisateur, ou bouton « tout par l'API » allume (lot 79, navi_agent.prise) : tous les sujets sont ouverts."""
    return r["ou"] == "local" or r.get("tout") is True


def ouvert(r, domaine):
    return domaine is None or sans_tri(r) or (r["domaines"].get(domaine) is True and domaine not in TOUJOURS_ICI)


def outil_permis(r, nom):
    if nom in OUTILS_FILTRES:
        # Notes fermees et aucune note choisie : rien a lire, l'outil n'est pas offert.
        return nom != "lire_note" or ouvert(r, "notes") or bool(r["notes_ouvertes"])
    return nom in DOMAINE_OUTIL and ouvert(r, DOMAINE_OUTIL[nom])


# ---------------------------------------------------------------------------
# Calendriers caches (travail)
# ---------------------------------------------------------------------------
def _calendriers_caches(r):
    """-> (ids, noms) des calendriers dont seul « occupé » peut sortir."""
    if ouvert(r, "agenda_travail"):
        return set(), []
    ids, noms = set(), []
    for cid, nom, typ in navi._requete("SELECT id, nom, type FROM calendrier ORDER BY ordre, id"):
        if typ != "local" or _RE_TRAVAIL.search(navi._sans_accents(nom or "")):
            ids.add(cid)
            noms.append(nom)
    return ids, noms


def _textes_caches(ids):
    """Titres des evenements caches : retires de tout resultat, meme arrives par un autre chemin (rappel,
    meteo d'une seance, message d'erreur). Pas les lieux : une ville serait effacee de la meteo."""
    if not ids:
        return []
    l = list(ids)
    lignes = navi._requete("SELECT titre FROM evenement WHERE calendrier_id = ANY(%s) UNION "
                           "SELECT titre FROM evenement_externe WHERE calendrier_id = ANY(%s)", (l, l))
    textes = {t.strip() for (t,) in lignes if t and len(t.strip()) >= 4}
    return sorted(textes, key=len, reverse=True)           # les plus longs d'abord : un titre peut en contenir un autre


def _masquer(texte, caches):
    for c in caches:
        for forme in {c, json.dumps(c, ensure_ascii=False)[1:-1]}:      # tel quel, et comme ecrit dans du JSON
            texte = texte.replace(forme, OCCUPE)
    return texte


# ---------------------------------------------------------------------------
# Outils filtres. Chacun renvoie (resultat, contenu exterieur ?)
# ---------------------------------------------------------------------------
def _agenda(r, args):
    import agenda
    caches, _ = _calendriers_caches(r)
    jours = navi._parametre_jours(args, 7, 60)
    limite = (datetime.date.today() + datetime.timedelta(days=jours)).isoformat()
    lignes, externe = [], False
    for e in agenda.agenda_prochains(limite=100):
        if e["jour"] > limite:
            continue
        if e.get("calendrier_id") in caches:
            if not e.get("libre"):
                lignes.append(navi.ligne_evenement({**e, "titre": OCCUPE, "lieu": "", "calendrier": ""}))
            continue
        externe = externe or bool(e.get("externe"))
        lignes.append(navi.ligne_evenement(e))
    out = {"jusqu_au": limite, "evenements": lignes or ["aucun événement"]}
    if caches:
        out["a_savoir"] = (f"« {OCCUPE} » = an event of the user's work calendar: its content is not available online. "
                           "Treat the slot as taken, never guess what it is.")
    return out, externe


def _resume(r, args):
    import resume
    caches, _ = _calendriers_caches(r)
    brut = resume.resume_jour()
    out = {}
    for cle, valeur in brut.items():
        if cle in RUBRIQUES and ouvert(r, RUBRIQUES[cle]):
            out[cle] = valeur
    if isinstance(out.get("agenda"), dict):
        def tri(liste):
            return [{"jour": e["jour"], "heure": e.get("heure"), "titre": OCCUPE}
                    if e.get("calendrier_id") in caches else e for e in liste]
        out["agenda"] = {k: tri(v) if isinstance(v, list) else v for k, v in out["agenda"].items()}
    if isinstance(brut.get("alertes"), list):
        out["alertes"] = [a for a in brut["alertes"]
                          if a.get("module") in MODULES_ALERTES and ouvert(r, MODULES_ALERTES[a["module"]])]
    return out, True


def _rechercher(r, args):
    import recherche
    texte = str(args.get("texte") or "").strip()
    if not texte:
        return {"erreur": "texte vide"}, False
    caches, _ = _calendriers_caches(r)
    ev_caches = ({i for (i,) in navi._requete("SELECT id FROM evenement WHERE calendrier_id = ANY(%s)", (list(caches),))}
                 if caches else set())
    permises = {navi._sans_accents(n) for n in r["notes_ouvertes"]}
    groupes = []
    for g in recherche.rechercher(texte[:200]).get("groupes", []):
        typ = g.get("type")
        if typ not in TYPES_RECHERCHE:
            continue
        lignes = g["resultats"]
        if not ouvert(r, TYPES_RECHERCHE[typ]):
            if typ != "obsidian":
                continue
            lignes = [x for x in lignes if navi._sans_accents(x.get("titre") or "") in permises]
        if typ == "obsidian" and not ouvert(r, "contacts") and ouvert(r, "notes"):
            lignes = [x for x in lignes if not str(x.get("id") or "").lower().startswith("contact/")]
        if typ == "obsidian" and ouvert(r, "notes"):
            privees = _notes_privees(r)
            lignes = [x for x in lignes if x.get("id") not in privees]
        if typ == "evenement":
            lignes = [x for x in lignes if x.get("id") not in ev_caches]
        if lignes:
            groupes.append({"module": g["libelle"],
                            "resultats": [{k: v for k, v in x.items() if k in ("titre", "detail", "jour", "id")}
                                          for x in lignes]})
    out = {"q": texte, "total": sum(len(g["resultats"]) for g in groupes), "groupes": groupes}
    fermes = _fermes(r)
    if fermes:
        out["non_cherche"] = "closed online, not searched: " + ", ".join(fermes)
    return out, True


def _fiche_permise(r):
    """Filtre des fiches de methode (lot 71) : en ligne, jamais une fiche privee, ni celles d'un sujet ferme."""
    if sans_tri(r):
        return None
    sujets = {"sport": "sante", "nutrition": "cuisine", "agenda": "agenda", "finance": "finance", "contacts": "contacts",
              "messages": "contacts", "maison": "maison"}
    # Les autres dossiers (memoire, ou un dossier ajoute par l'utilisateur) suivent « Notes et documents ».
    return lambda f: (not navi_notes.est_prive(f["contenu"])
                      and ouvert(r, sujets.get(navi._sans_accents(f["domaine"]), "notes")))


def _ouvrir_fiches(r, args):
    # Ses choix (Navi/Mémoire) ne partent pas avec la fiche : la memoire n'est jamais relue en ligne.
    return navi_notes.ouvrir(args, _fiche_permise(r), avec_choix=sans_tri(r)), False


def _notes_privees(r):
    """Notes « prive: oui » : fermees en ligne meme si « Notes et documents » est ouvert -> {chemin: titre}."""
    if sans_tri(r):
        return {}
    return {c: t or "" for c, t, contenu in navi._requete(
        "SELECT chemin, titre, contenu FROM obsidian_note WHERE contenu ~* '\nprive[ \t]*:'") if navi_notes.est_prive(contenu)}


def _lire_note(r, args):
    if ouvert(r, "notes"):
        res = navi._outil_lire_note(args)
        privees = _notes_privees(r)
        if res.get("chemin") in privees:
            return {"erreur": "this note is not available online",
                    "a_faire": "Tell the user this note is marked private and stays on his machine; the local Navi can read it."}, False
        if res.get("notes_proches"):
            res["notes_proches"] = [n for n in res["notes_proches"] if n.rsplit(" (dossier ", 1)[0] not in privees.values()]
        if not ouvert(r, "contacts"):          # lot 64 : ouvrir les notes n'ouvre pas les fiches des contacts
            if str(res.get("chemin") or "").lower().startswith("contact/"):
                return {"erreur": "this note is not available online",
                        "a_faire": "Tell the user contact cards stay on his machine; the local Navi can read them."}, False
            if res.get("notes_proches"):
                res["notes_proches"] = [n for n in res["notes_proches"] if "(dossier contact" not in n.lower()]
        return res, not str(res.get("chemin") or "").startswith(navi.DOSSIERS_SURS)
    nom = str(args.get("nom") or "").strip()
    nom = nom[:-3] if nom.lower().endswith(".md") else nom
    # Jamais de recherche « la plus proche » ici : elle pourrait lire ou citer une note fermee.
    titre = next((n for n in r["notes_ouvertes"] if navi._sans_accents(n) == navi._sans_accents(nom)), None)
    lignes = navi._requete("SELECT chemin, contenu FROM obsidian_note WHERE lower(titre)=lower(%s) "
                           "ORDER BY length(chemin) LIMIT 1", (titre,)) if titre else []
    if not lignes:
        return {"erreur": "this note is not available online",
                "notes_disponibles": r["notes_ouvertes"],
                "a_faire": "Tell the user this note stays on his machine; the local Navi can read it."}, False
    chemin, contenu = lignes[0]
    navi_notes.note_lue(chemin)
    return ({"chemin": chemin, **navi_notes.extrait(contenu, args.get("partie"), navi._tour.get("message"))},
            not chemin.startswith(navi.DOSSIERS_SURS))


def _meteo(r, args):
    res = navi._outil_meteo(args)
    externe = bool(res.get("contenu_externe"))
    if not ouvert(r, "agenda"):
        res.pop("seances_prevues", None)
        res.pop("remarque", None)
        externe = False
    return res, externe


def _modif_evenement_refusee(r, args):
    """Evenement a modifier trouve seulement dans un calendrier cache : refus sans le citer."""
    cherche = navi._propre(args.get("titre"), 120)
    ids = list(_calendriers_caches(r)[0])
    if not cherche or not ids:
        return None
    motif = "%" + cherche.replace("%", "").replace("_", "\\_") + "%"
    visible = navi._requete("SELECT 1 FROM evenement WHERE titre ILIKE %s AND (calendrier_id IS NULL OR NOT "
                            "calendrier_id = ANY(%s)) LIMIT 1", (motif, ids))
    if visible:
        return None
    return {"erreur": f"no event of the user's personal calendars contains « {cherche} »",
            "a_savoir": "His work calendar is read-only and its content is not available online."}


FILTRES = {"agenda": _agenda, "resume_du_jour": _resume, "rechercher": _rechercher, "lire_note": _lire_note,
           "meteo": _meteo, "ouvrir_fiches": _ouvrir_fiches}


# ---------------------------------------------------------------------------
# Marque « contenu exterieur », par jeton (en memoire : effacee au redemarrage du hub)
# ---------------------------------------------------------------------------
_marques = {}                    # id du jeton -> (instant de fin, sources)
_verrou = threading.Lock()


def _contexte(r, jeton_id):
    ctx = navi._contexte_ecriture()
    ctx["acteur"] = ACTEUR
    with _verrou:
        fin, sources = _marques.get(jeton_id, (0, []))
    if time.monotonic() < fin:
        ctx["exterieur"], ctx["sources"] = True, list(sources)
    if r["prises_exterieures"]:
        ctx["exterieur"] = True
        ctx["sources"] = ctx["sources"] + ["une prise extérieure de l'agent"]
    return ctx


def _marquer(jeton_id, source):
    with _verrou:
        fin, sources = _marques.get(jeton_id, (0, []))
        sources = [] if time.monotonic() >= fin else sources
        _marques[jeton_id] = (time.monotonic() + DUREE_EXTERIEUR_S, sources + ([] if source in sources else [source]))


# ---------------------------------------------------------------------------
# Appel d'un outil
# ---------------------------------------------------------------------------
def _fermes(r):
    return [libelle for cle, libelle, _, _, _ in DOMAINES if not ouvert(r, cle)]


def executer(nom, args, r, jeton_id=None, apercu=False, ctx=None):
    """-> (texte pour le modele, erreur ?). Le controle d'acces est refait ici, quoi qu'ait affiche la liste.
    ctx : etat de la reponse en cours (navi_agent.py) ; sans lui, le contenu exterieur est retenu par jeton."""
    args, nom = args if isinstance(args, dict) else {}, navi.ANCIENS_NOMS.get(nom, nom)
    if not outil_permis(r, nom):
        connu = nom in DOMAINE_OUTIL or nom in OUTILS_FILTRES
        if not apercu:
            acces.noter(ACTEUR, "OUTIL", "/navi/outil/" + str(nom)[:60], 403 if connu else 404, None)
        if not connu:
            return json.dumps({"erreur": "unknown tool"}), True
        domaine = LIBELLE_DOMAINE[DOMAINE_OUTIL.get(nom, "notes")]
        return json.dumps({"erreur": f"« {domaine} » is closed for the online model.",
                           "a_faire": "Tell the user this topic stays on his machine: the local Navi can answer. "
                                      "Do not try another tool for it."}, ensure_ascii=False), True
    tour = ctx is not None
    ctx = ctx if tour else _contexte(r, jeton_id)
    refus = _modif_evenement_refusee(r, args) if nom == "modifier_evenement" else None
    if refus:
        acces.noter(ACTEUR, "OUTIL", "/navi/outil/" + nom, 200, None)
        texte, externe = json.dumps(refus, ensure_ascii=False), False
    elif nom in FILTRES:
        try:
            res, externe = FILTRES[nom](r, args)
        except Exception as e:
            print("Prise de Navi : outil", nom, "en echec :", e)
            res, externe = {"erreur": "the tool failed on the hub side"}, False
        texte = json.dumps(res, ensure_ascii=False, default=str)
        limite = navi.NOTE_LUE_MAX + 1200 if nom == "lire_note" else navi.RESULTAT_OUTIL_MAX
        if len(texte) > limite:
            texte = texte[:limite] + "…(résultat tronqué)"
        if not apercu:
            acces.noter(ACTEUR, "OUTIL", "/navi/outil/" + nom, 200, None)
    else:
        if apercu:
            ctx["acteur"] = "moi"
        texte = navi._executer(nom, args, ctx)
        externe = nom in navi.OUTILS_EXTERIEURS
    if externe and tour:
        ctx["exterieur"] = True
        ctx["sources"].append(navi.LIBELLES.get(nom, nom))
    elif externe and not apercu:
        _marquer(jeton_id, navi.LIBELLES.get(nom, nom))
    try:
        d = json.loads(texte)
    except ValueError:                       # resultat tronque
        d = {}
    erreur = isinstance(d, dict) and bool(d.get("erreur"))
    caches = {"contenu_actuel", "lignes_proches", "a_verifier"} & set(d) if isinstance(d, dict) else set()
    if caches and not ouvert(r, "notes"):
        for cle in caches:                   # memoriser : la note de memoire ne ressort pas
            d.pop(cle)
        texte = json.dumps(d, ensure_ascii=False)
    texte = _masquer(texte, _textes_caches(_calendriers_caches(r)[0]))
    return texte, erreur


def outils(r, tous=False):
    """Definitions MCP des outils permis. tous : ceux de tous les domaines (sans rien de personnel dedans)."""
    defs = [o for o in navi.OUTILS if tous or outil_permis(r, o["function"]["name"])]
    out = []
    for o in (defs if tous else navi._outils_du_tour(defs, _fiche_permise(r))):
        f = o["function"]
        ecrit = f["name"] in navi.ECRIVAINS
        out.append({"name": f["name"], "title": navi.LIBELLES.get(f["name"], f["name"]), "description": f["description"],
                    "inputSchema": f["parameters"],
                    "annotations": {"readOnlyHint": not ecrit, "destructiveHint": False, "openWorldHint": False}})
    return out


def instructions(r):
    """Mode d'emploi du hub, regles de l'utilisateur (la base et chaque domaine ouvert), puis ce qui est ferme.

    Les regles sont ici et jamais dans les resultats : Hermes presente tout resultat d'outil comme une
    donnee a ne pas suivre (protection contre l'injection), et des regles collees la seraient ignorees.
    """
    texte = navi._prompt_systeme(navi._consignes(), navi._domaines_pour([o["name"] for o in outils(r)]))
    fermes = _fermes(r)
    if fermes:
        texte += ("\n\nCLOSED TOPICS\nThese topics stay on the user's machine and have no tool here: " + ", ".join(fermes)
                  + ". If he asks about one, say so in one sentence and send him to the local Navi. Never guess.")
    return texte


# ---------------------------------------------------------------------------
# La prise : JSON-RPC
# ---------------------------------------------------------------------------
def _reponse(ident, resultat):
    return {"jsonrpc": "2.0", "id": ident, "result": resultat}


def _erreur(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def _traiter(msg, jeton_id):
    """Un message JSON-RPC -> reponse, ou None pour une notification.

    L'agent Hermes (jeton du .env) lit la liste des outils une fois, a son demarrage : il la recoit entiere,
    meme prise coupee, et le relais du hub (navi_agent.py) ne montre au modele que les outils permis. Ses
    appels d'outils ne passent que pendant une reponse demandee par l'utilisateur."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _erreur(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    if "id" not in msg:
        return None
    ident, methode = msg["id"], msg["method"]
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    r = reglages()
    agent = jeton_id == acces.ID_JETON_AGENT
    if methode == "initialize":
        version = params.get("protocolVersion")
        return _reponse(ident, {"protocolVersion": version if version in VERSIONS else VERSIONS[0],
                                "capabilities": {"tools": {"listChanged": False}},
                                "serverInfo": {"name": "hub", "title": "Hub de l'utilisateur", "version": "43"},
                                "instructions": "" if agent else instructions(r)})
    if methode == "ping":
        return _reponse(ident, {})
    if methode == "tools/list":
        return _reponse(ident, {"tools": outils(r, tous=agent)})
    if methode == "tools/call":
        nom = params.get("name")
        if not isinstance(nom, str):
            return _erreur(ident, -32602, "Missing tool name")
        if agent:
            import navi_agent
            tour = navi_agent.tour_courant()
            if tour is None:
                acces.noter(ACTEUR, "OUTIL", "/navi/outil/" + nom[:60], 403, None)
                texte, erreur = json.dumps({"erreur": "no reply in progress: the hub did not ask for this call"}), True
            else:
                texte, erreur = navi_agent.executer_outil(tour, nom, params.get("arguments"))
        else:
            texte, erreur = executer(nom, params.get("arguments"), r, jeton_id)
        return _reponse(ident, {"content": [{"type": "text", "text": texte}], "isError": erreur})
    return _erreur(ident, -32601, "Method not found")


@router.post("/api/mcp")
async def prise(request: Request):
    # Double securite : le portier n'envoie ici que le jeton « navi », mais une session y arriverait aussi.
    if getattr(request.state, "jeton_droits", None) != "navi":
        raise HTTPException(403, "La prise de Navi demande un jeton « navi ».")
    agent = request.state.jeton_id == acces.ID_JETON_AGENT
    if not agent and not (await run_in_threadpool(reglages))["active"]:
        raise HTTPException(403, "La prise de Navi est coupée (carte Navi, ⚙).")
    try:
        if int(request.headers.get("content-length") or 0) > CORPS_MAX:
            raise HTTPException(413, "Message trop long.")
    except ValueError:
        raise HTTPException(400, "Requête invalide.")
    brut = b""
    async for morceau in request.stream():
        brut += morceau
        if len(brut) > CORPS_MAX:
            raise HTTPException(413, "Message trop long.")
    try:
        msg = json.loads(brut)
    except (ValueError, RecursionError):
        return JSONResponse(_erreur(None, -32700, "Parse error"), status_code=400)
    rep = await run_in_threadpool(_traiter, msg, request.state.jeton_id)
    if rep is None:
        return Response(status_code=202)
    return JSONResponse(rep, status_code=400 if rep.get("error", {}).get("code") == -32600 else 200)


# ---------------------------------------------------------------------------
# Reglages dans la page (session seulement : /api/navi est interdit aux jetons)
# ---------------------------------------------------------------------------
def _etat():
    r = reglages()
    j = navi._requete("SELECT cree_le, derniere_utilisation FROM jeton_api WHERE lower(nom)=lower(%s) "
                      "AND revoque_le IS NULL", (NOM_JETON,))
    en_ligne = dict(r, ou="en_ligne")
    return {"reglages": r, "tout": navi_tout.actif(),
            "domaines": [{"cle": cle, "libelle": libelle, "aide": aide, "ouvert": r["domaines"][cle] and cle not in TOUJOURS_ICI, "verrouille": cle in TOUJOURS_ICI}
                         for cle, libelle, _, aide, _ in DOMAINES],
            "calendriers_travail": _calendriers_caches(dict(en_ligne, domaines=dict(r["domaines"], agenda_travail=False)))[1],
            "outils_lecture": [{"nom": o["function"]["name"], "libelle": navi.LIBELLES.get(o["function"]["name"])}
                               for o in navi.OUTILS if o["function"]["name"] not in navi.ECRIVAINS
                               and o["function"]["name"] != "synchroniser_montre"],
            "jeton": {"cree_le": j[0][0].isoformat(), "derniere_utilisation": j[0][1].isoformat() if j[0][1] else None}
            if j else None}


@router.get("/api/navi/prise")
def prise_etat(request: Request):
    navi._session(request)
    return _etat()


@router.put("/api/navi/prise")
def prise_regler(request: Request, payload: dict = Body(...)):
    navi._session(request)
    r = reglages()
    for cle in ("active", "prises_exterieures"):
        if cle in payload:
            if not isinstance(payload[cle], bool):
                raise HTTPException(400, f"{cle} : vrai ou faux.")
            r[cle] = payload[cle]
    if "ou" in payload:
        if payload["ou"] not in ("en_ligne", "local"):
            raise HTTPException(400, "Modèle : « en_ligne » ou « local ».")
        r["ou"] = payload["ou"]
    if "domaines" in payload:
        d = payload["domaines"]
        if not isinstance(d, dict) or any(k not in LIBELLE_DOMAINE or not isinstance(v, bool) for k, v in d.items()):
            raise HTTPException(400, "Domaine inconnu.")
        r["domaines"].update(d)
    if "notes_ouvertes" in payload:
        l = payload["notes_ouvertes"]
        if not isinstance(l, list) or len(l) > 30:
            raise HTTPException(400, "Notes ouvertes : 30 titres au plus.")
        titres = list(dict.fromkeys(" ".join(str(x).split())[:200] for x in l if str(x).strip()))
        connus = {t.lower() for (t,) in navi._requete("SELECT titre FROM obsidian_note WHERE titre IS NOT NULL")}
        absents = [t for t in titres if t.lower() not in connus]
        if absents:
            raise HTTPException(400, "Aucune note ne porte ce titre : " + ", ".join(absents))
        r["notes_ouvertes"] = titres
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_REGLAGE, json.dumps(r, ensure_ascii=False)))
        conn.commit()
    return _etat()


@router.get("/api/navi/prise/apercu")
def prise_apercu(request: Request, outil: str, texte: str = ""):
    """Exactement ce que recevrait le modele, avec les reglages enregistres. Rien n'est envoye."""
    navi._session(request)
    if outil in navi.ECRIVAINS or outil == "synchroniser_montre" or outil not in navi.LIBELLES:
        raise HTTPException(400, "Aperçu : outils de lecture seulement.")
    t = texte.strip()[:200]
    import navi_agent
    sortie, _ = executer(outil, {"texte": t, "nom": t, "titres": [t]} if t else {}, navi_agent.prise(), apercu=True)
    return {"outil": outil, "texte": sortie}


@router.post("/api/navi/prise/jeton")
def prise_jeton(request: Request):
    navi._session(request)
    acces.revoquer_par_nom(NOM_JETON)
    return acces.creer_jeton(NOM_JETON, "navi")


@router.delete("/api/navi/prise/jeton")
def prise_jeton_revoquer(request: Request):
    navi._session(request)
    return {"revoques": acces.revoquer_par_nom(NOM_JETON)}
