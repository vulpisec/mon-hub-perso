"""propositions.py — Ecritures de l'IA soumises a validation.

Un jeton aux droits « proposition » peut tout LIRE, mais ses ecritures
(POST, PUT, PATCH, DELETE) ne sont pas executees : elles sont enregistrees
telles quelles (methode, chemin, contenu) et le programme recoit une reponse
202 avec le numero de la proposition.

Dans le hub (Reglages & acces), tu vois exactement ce qui est demande et tu
acceptes ou refuses. Accepter rejoue la requete a l'identique, en interne, au
nom du jeton (journal : « jeton:MonScript (validé) »). Le programme peut suivre
l'issue avec GET /api/propositions/{id} (seulement ses propres propositions).

Protection contre l'injection de consignes : meme si un texte lu par l'IA
(note, document, mail) la pousse a supprimer ou modifier quelque chose, rien
ne se passe sans ton accord.
"""
import json

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from db import connexion

router = APIRouter()

TAILLE_MAX = 1024 * 1024          # contenu maximal d'une proposition : 1 Mo
EXPIRATION_JOURS = 7
VERBES = {"POST": "Ajouter / lancer", "PUT": "Remplacer", "PATCH": "Modifier", "DELETE": "Supprimer"}


# Pour rendre une proposition lisible : quel element est vise par le chemin.
CIBLES = {
    "/api/agenda/calendriers/": ("calendrier", "nom", "calendrier"),
    "/api/objets/": ("objet", "nom", "objet"), "/api/stock/": ("stock", "nom", "aliment du frigo"),
    "/api/recettes/": ("recette", "nom", "recette"), "/api/agenda/": ("evenement", "titre", "événement"),
    "/api/dossiers/": ("dossier", "nom", "dossier"), "/api/fichiers/": ("fichier", "nom_original", "fichier"),
    "/api/photos/": ("photo", "nom_origine", "photo"), "/api/albums/": ("album", "nom", "album"),
    "/api/finance/categories/": ("finance_categorie", "nom", "catégorie"),
    "/api/finance/comptes/": ("compte", "nom", "compte"), "/api/finance/projets/": ("projet", "nom", "projet"),
    "/api/finance/mouvements/": ("finance_mouvement", "coalesce(libelle, montant::text || ' €')", "mouvement"),
    "/api/journal/": ("journal_alim", "nom", "repas"), "/api/sport/materiel/": ("sport_materiel", "nom", "matériel"),
    "/api/sport/seances/": ("fit_seance", "sport || ' du ' || to_char(debut, 'DD/MM/YYYY')", "séance"),
    "/api/compteurs/releves/": ("compteur_releve", "type || ' du ' || to_char(date_releve, 'DD/MM/YYYY')", "relevé"),
    "/api/corbeille/": ("corbeille", "libelle", "élément de la corbeille"),
    "/api/notes/": ("note", "coalesce(nullif(titre, ''), 'sans titre')", "note"),
    "/api/courses/": ("courses_article", "nom", "article de courses"),
}


def _cible(chemin):
    """« objet « Vélo » » pour /api/objets/12 (ou None si le chemin ne vise pas un element)."""
    for prefixe, (table, expr, nom) in CIBLES.items():
        if chemin.startswith(prefixe):
            ident = chemin[len(prefixe):].split("/")[0]
            if not ident.isdigit():
                return None
            try:
                with connexion() as conn, conn.cursor() as cur:
                    cur.execute(f"SELECT {expr} FROM {table} WHERE id=%s", (int(ident),))
                    r = cur.fetchone()
            except Exception:
                return None
            return f"{nom} « {r[0]} »" if r and r[0] is not None else f"{nom} n°{ident} (introuvable)"
    return None


def _resume(methode, chemin, content_type, corps):
    texte = f"{VERBES.get(methode, methode)} · {chemin}"
    cible = _cible(chemin)
    if cible:
        texte += f" — {cible}"
    apercu = None
    if corps:
        if content_type.startswith("application/json"):
            try:
                apercu = json.dumps(json.loads(corps), ensure_ascii=False, indent=2)[:2000]
            except ValueError:
                apercu = corps[:500].decode("utf-8", "replace")
        elif content_type.startswith("multipart/"):
            taille = f"{len(corps)} octets" if len(corps) < 1024 else f"{len(corps) // 1024} Ko"
            apercu = f"(fichier(s) envoyé(s) : {taille})"
        else:
            apercu = corps[:500].decode("utf-8", "replace")
    return texte, apercu


def creer(jeton, methode, chemin, query, content_type, corps):
    """Enregistre une proposition. Renvoie (id, resume)."""
    if len(corps) > TAILLE_MAX:
        raise ValueError("Contenu trop volumineux pour une proposition (1 Mo maximum).")
    texte, apercu = _resume(methode, chemin, content_type or "", corps)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO proposition (jeton_id, jeton_nom, methode, chemin, query, content_type, corps, resume, apercu)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (jeton["id"], jeton["nom"], methode, chemin, query, content_type, corps, texte, apercu))
        pid = cur.fetchone()[0]
        conn.commit()
    return pid, texte


def expirer():
    """Les propositions sans reponse depuis 7 jours sont marquees expirees."""
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("UPDATE proposition SET statut='expiree', decide_le=now() WHERE statut='en_attente' "
                        "AND cree_le < now() - make_interval(days => %s)", (EXPIRATION_JOURS,))
            n = cur.rowcount
            conn.commit()
        if n:
            print(f"Propositions : {n} proposition(s) expiree(s)")
    except Exception as e:
        print("Propositions : expiration impossible :", e)


def _ligne(r):
    iso = lambda d: d.isoformat() if d else None
    return {"id": r[0], "jeton": r[1], "methode": r[2], "chemin": r[3], "query": r[4],
            "resume": r[5], "apercu": r[6], "statut": r[7], "cree_le": iso(r[8]), "decide_le": iso(r[9]),
            "resultat_statut": r[10], "resultat": r[11]}


_COLONNES = ("id, jeton_nom, methode, chemin, query, resume, apercu, statut, cree_le, decide_le, "
             "resultat_statut, resultat")


async def _rejouer(app, methode, chemin, query, content_type, corps, acteur):
    """Execute la requete en interne, directement dans l'application (sans passer
    par le reseau). La cle « hub_rejeu » du scope ne peut pas venir de l'exterieur."""
    entetes = [(b"content-length", str(len(corps)).encode()), (b"host", b"hub-app")]
    if content_type:
        entetes.append((b"content-type", content_type.encode("latin-1")))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": methode,
             "scheme": "http", "path": chemin, "raw_path": chemin.encode(), "root_path": "",
             "query_string": (query or "").encode(), "headers": entetes,
             "client": ("127.0.0.1", 0), "server": ("hub-app", 8000), "hub_rejeu": acteur}
    messages = [{"type": "http.request", "body": corps, "more_body": False}]

    async def recevoir():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    resultat = {"statut": None, "corps": []}

    async def envoyer(message):
        if message["type"] == "http.response.start":
            resultat["statut"] = message["status"]
        elif message["type"] == "http.response.body":
            resultat["corps"].append(message.get("body", b""))

    await app(scope, recevoir, envoyer)
    return resultat["statut"], b"".join(resultat["corps"])


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/propositions")
def propositions_liste(request: Request, historique: int = 20):
    """Propositions en attente + les dernieres traitees (reserve a la session)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLONNES} FROM proposition WHERE statut='en_attente' ORDER BY cree_le")
        attente = [_ligne(r) for r in cur.fetchall()]
        cur.execute(f"SELECT {_COLONNES} FROM proposition WHERE statut<>'en_attente' "
                    "ORDER BY decide_le DESC NULLS LAST LIMIT %s", (max(0, min(historique, 200)),))
        traitees = [_ligne(r) for r in cur.fetchall()]
    return {"en_attente": attente, "traitees": traitees}


@router.get("/api/propositions/{pid}")
def proposition_detail(pid: int, request: Request):
    """Un jeton ne voit que ses propres propositions ; la session les voit toutes."""
    jeton_id = getattr(request.state, "jeton_id", None)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLONNES}, jeton_id FROM proposition WHERE id=%s", (pid,))
        r = cur.fetchone()
    if not r or (jeton_id is not None and r[12] != jeton_id):
        raise HTTPException(404, "Proposition introuvable")
    return _ligne(r)


def _charger_en_attente(pid):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT methode, chemin, query, content_type, corps, jeton_nom FROM proposition "
                    "WHERE id=%s AND statut='en_attente'", (pid,))
        return cur.fetchone()


def _conclure(pid, statut, code=None, texte=None):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE proposition SET statut=%s, decide_le=now(), resultat_statut=%s, resultat=%s, "
                    "corps=NULL WHERE id=%s", (statut, code, texte, pid))
        conn.commit()


@router.post("/api/propositions/{pid}/accepter")
async def proposition_accepter(pid: int, request: Request):
    r = await run_in_threadpool(_charger_en_attente, pid)
    if not r:
        raise HTTPException(404, "Proposition introuvable ou déjà traitée.")
    methode, chemin, query, content_type, corps, nom = r
    code, sortie = await _rejouer(request.app, methode, chemin, query, content_type or "",
                                  bytes(corps or b""), f"jeton:{nom} (validé)")
    texte = sortie[:2000].decode("utf-8", "replace")
    statut = "acceptee" if code is not None and code < 400 else "echec"
    await run_in_threadpool(_conclure, pid, statut, code, texte)
    return {"ok": statut == "acceptee", "statut": statut, "resultat_statut": code, "resultat": texte[:500]}


@router.post("/api/propositions/{pid}/refuser")
def proposition_refuser(pid: int):
    if not _charger_en_attente(pid):
        raise HTTPException(404, "Proposition introuvable ou déjà traitée.")
    _conclure(pid, "refusee")
    return {"ok": True}
