"""acces.py — Jetons d'API et journal des actions.

Jetons d'API
------------
Pour les programmes (future IA locale, scripts) : un jeton par programme,
transmis dans l'en-tete ``Authorization: Bearer hub_...``.
  - Le jeton n'est affiche qu'une fois, a la creation. La base n'en garde
    que l'empreinte SHA-256 : une fuite de la base ne le revele pas.
  - Droits « lecture » : requetes GET uniquement. « proposition » : lecture,
    et les ecritures sont mises en attente de ta validation (propositions.py).
    « ecriture » : tout, directement, sauf les zones reservees ci-dessous.
  - Zones toujours interdites aux jetons : connexion et mot de passe, gestion
    des jetons et du journal, connexion des comptes de montre, validation des
    propositions, suppression definitive dans la corbeille, conversations
    avec Navi, bilan du mois (reserves a ta session).
  - Un jeton revoque cesse de fonctionner dans la minute (cache de 60 s).
  - Lot 30 — droits « kiosque » (ecran de la tablette) : lecture de /api/reseau/ et
    modification des fiches d'appareils (PUT /api/reseau/appareils/...), rien d'autre.
    Ses lectures ne sont pas notees au journal (une toutes les 30 s, sans interet).
    Lot 54 : il peut aussi demander un changement de reglage de la Freebox (PUT /api/reseau/freebox/...),
    que freebox_reglages.py n'execute qu'avec le code de la tablette. Aucun autre jeton n'y a acces.
    Lot 59 : qui est a la maison (etat du reseau, historique, contacts, fiches) est reserve a cet ecran
    et a ta session. Les autres jetons gardent le serveur, les services, la meteo et les courses.
    Lot 56 : il peut ajouter un article de courses et le cocher (tablette.py). Ni suppression, ni « Terminer ».
  - Lot 41 — droits « navi » (agent qui fait tourner Navi) : la prise MCP (/api/mcp), rien
    d'autre. Aucun autre jeton n'y a acces. Chaque outil appele est note au journal.
  - Lot 58 — droits « notifications » (appli du telephone) : lire les notifications du hub et supprimer
    son propre jeton, rien d'autre. Aucun autre jeton n'y a acces. Ses lectures ne sont pas notees au journal.
    Lot 69 : il voit aussi les connexions a valider (/api/connexions/). Le jeton seul peut refuser ; accepter
    demande une signature faite avec l'empreinte digitale (double_auth.py).
    Lot 74 : il remet les messages recus des personnes suivies et prend les reponses que l'utilisateur a accordees
    (/api/messages/telephone/). Il ne peut ni lire un message, ni accorder ou changer une reponse.
  - Lot 69 — la tablette (« kiosque ») voit aussi ces demandes et peut les valider, avec son code.

Journal des actions
-------------------
Trace qui a fait quoi : chaque requete qui modifie des donnees (POST, PUT,
PATCH, DELETE), chaque requete faite avec un jeton (lectures comprises),
chaque echec d'authentification, les actions automatiques (synchro de la montre)
et les outils de lecture appeles par Navi (acteur « navi »).
Le contenu des requetes n'est jamais enregistre (ni mot de passe, ni donnees).
Conservation : 365 jours.
"""
import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion

router = APIRouter()

PREFIXE_JETON = "hub_"
DROITS = ("lecture", "proposition", "ecriture", "kiosque", "navi", "notifications")
CHEMIN_PRISE = "/api/mcp"      # prise de Navi (navi_prise.py) : jeton « navi » seulement
CHEMIN_FREEBOX = "/api/reseau/freebox/"  # reglages de la box (freebox_reglages.py) : session ou kiosque
CHEMIN_COURSES = "/api/reseau/courses"   # courses sur la tablette (tablette.py) : ajouter et cocher
CHEMIN_RESEAU = "/api/reseau/"
# Lot 59 : la seule partie de l'ecran reseau ouverte aux jetons autres que « kiosque ».
RESEAU_OUVERT = ("/api/reseau/serveur", "/api/reseau/services/", "/api/reseau/meteo", CHEMIN_COURSES)
CHEMIN_FLUX = "/api/notifications/flux"            # notifications.py : jeton « notifications » seulement
CHEMIN_TELEPHONE = "/api/notifications/telephone"  # relier (session) ou oublier (son propre jeton) un telephone
CHEMIN_CONNEXIONS = "/api/connexions/"             # double_auth.py : jeton « notifications » seulement
CHEMIN_CONNEXIONS_TABLETTE = "/api/reseau/connexions"  # double_auth.py : jeton « kiosque » seulement
CHEMIN_MESSAGES = "/api/messages/telephone/"       # messages.py : jeton « notifications » seulement
CHEMIN_RELAIS = "/api/relais/" # relais vers le modele (navi_agent.py) : jeton « navi » seulement
# Lot 43 : jeton de l'agent Hermes, pose dans le .env par navi-agent-configurer.sh (rien a copier dans la page).
ID_JETON_AGENT = 0
JOURNAL_JOURS = 365

# Chemins jamais accessibles avec un jeton (prefixes).
INTERDITS_JETON = ("/api/auth/", "/api/jetons", "/api/journal-actions",
                   "/api/montre/connecter", "/api/montre/callback",
                   "/api/appli-sport/connecter", "/api/appli-sport/callback", "/api/navi",
                   "/api/contacts", "/api/bilan")
METHODES_LECTURE = ("GET", "HEAD")


def _empreinte(jeton):
    return hashlib.sha256(jeton.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Verification d'un jeton (avec cache court, comme les sessions)
# ---------------------------------------------------------------------------
_CACHE_S = 60
_cache = {}                   # empreinte -> (instant, id, nom, droits)
_verrou = threading.Lock()


def verifier_jeton(jeton):
    """Renvoie {"id", "nom", "droits"} si le jeton est valide, sinon None."""
    if not jeton or not jeton.startswith(PREFIXE_JETON) or len(jeton) > 200:
        return None
    agent = os.environ.get("NAVI_AGENT_JETON", "")
    if len(agent) >= 32 and hmac.compare_digest(jeton.encode("utf-8"), agent.encode("utf-8")):
        return {"id": ID_JETON_AGENT, "nom": "Navi (agent)", "droits": "navi"}
    emp = _empreinte(jeton)
    maintenant = time.monotonic()
    with _verrou:
        vu = _cache.get(emp)
    if vu and maintenant - vu[0] < _CACHE_S:
        return {"id": vu[1], "nom": vu[2], "droits": vu[3]}
    with connexion() as conn, conn.cursor() as cur:
        # Met a jour la date de derniere utilisation au passage (au plus une fois par minute).
        cur.execute("""
            UPDATE jeton_api SET derniere_utilisation = now()
            WHERE hash=%s AND revoque_le IS NULL
            RETURNING id, nom, droits
        """, (emp,))
        r = cur.fetchone()
        conn.commit()
    with _verrou:
        if r:
            if len(_cache) > 200:
                _cache.clear()
            _cache[emp] = (maintenant, r[0], r[1], r[2])
        else:
            _cache.pop(emp, None)
    return {"id": r[0], "nom": r[1], "droits": r[2]} if r else None


def jeton_autorise(infos, methode, chemin):
    """Decision pour une requete faite avec un jeton valide :
    ("ok", None), ("proposer", None) ou ("refus", message)."""
    if not chemin.startswith("/api/"):
        return "refus", "Les jetons ne servent qu'a l'API (/api/...)."
    if "//" in chemin:
        # Lot 59 : « /api/reseau//freebox/ » passerait a cote des regles ci-dessous.
        return "refus", "Adresse mal ecrite."
    if chemin.startswith(INTERDITS_JETON):
        return "refus", "Zone reservee : inaccessible avec un jeton d'API."
    if infos["droits"] == "navi":
        if chemin == CHEMIN_PRISE or chemin.startswith(CHEMIN_RELAIS):
            return "ok", None
        return "refus", "Jeton de Navi : seulement la prise MCP (/api/mcp)."
    if chemin.startswith((CHEMIN_PRISE, CHEMIN_RELAIS)):
        return "refus", "La prise de Navi demande un jeton « navi »."
    if infos["droits"] == "notifications":
        if (methode, chemin) in (("GET", CHEMIN_FLUX), ("DELETE", CHEMIN_TELEPHONE)) or chemin.startswith((CHEMIN_CONNEXIONS, CHEMIN_MESSAGES)):
            return "ok", None
        return "refus", "Jeton du telephone : seulement ses notifications."
    if chemin.startswith((CHEMIN_FLUX, CHEMIN_TELEPHONE, CHEMIN_CONNEXIONS, CHEMIN_MESSAGES)):
        return "refus", "Reserve au jeton du telephone et a ta session."
    if infos["droits"] == "kiosque":
        if methode in METHODES_LECTURE and chemin.startswith("/api/reseau/"):
            return "ok", None
        if methode == "PUT" and chemin.startswith(("/api/reseau/appareils/", CHEMIN_FREEBOX, CHEMIN_COURSES + "/",
                                                        CHEMIN_CONNEXIONS_TABLETTE + "/")):
            return "ok", None
        if methode == "POST" and chemin == CHEMIN_COURSES:
            return "ok", None
        return "refus", "Jeton kiosque : seulement l'ecran reseau (/api/reseau/)."
    if chemin.startswith(CHEMIN_RESEAU) and not chemin.startswith(RESEAU_OUVERT):
        # Une proposition garderait aussi le code de la tablette en base : refus, quels que soient les droits.
        return "refus", "Les appareils, les presences et la Freebox sont reserves a la tablette et a ta session."
    if chemin.startswith("/api/propositions"):
        # Un programme peut seulement suivre l'issue d'une de SES propositions.
        reste = chemin[len("/api/propositions/"):]
        if methode in METHODES_LECTURE and reste.isdigit():
            return "ok", None
        return "refus", "La validation des propositions est reservee a l'utilisateur."
    if chemin.startswith(("/api/corbeille", "/api/obsidian/corbeille")) and methode == "DELETE":
        return "refus", "Supprimer definitivement de la corbeille est reserve a l'utilisateur."
    if methode in METHODES_LECTURE:
        return "ok", None
    if infos["droits"] == "lecture":
        return "refus", "Jeton en lecture seule."
    if infos["droits"] == "proposition":
        return "proposer", None
    return "ok", None


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------
def noter(acteur, methode, chemin, statut=None, ip=None):
    """Ajoute une ligne au journal. Ne doit jamais faire echouer l'action elle-meme."""
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO journal_action (acteur, methode, chemin, statut, ip) "
                        "VALUES (%s,%s,%s,%s,%s)",
                        (acteur[:120], methode[:12], chemin[:300], statut, (ip or "")[:64] or None))
            conn.commit()
    except Exception as e:
        print("Journal des actions : ecriture impossible :", e)


def purger_journal():
    """Supprime les lignes de plus d'un an (appele au demarrage)."""
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM journal_action WHERE quand < now() - make_interval(days => %s)",
                        (JOURNAL_JOURS,))
            n = cur.rowcount
            conn.commit()
        if n:
            print(f"Journal des actions : {n} ligne(s) de plus de {JOURNAL_JOURS} jours supprimee(s)")
    except Exception as e:
        print("Journal des actions : purge impossible :", e)


def _reserve_session(request):
    # Double securite (le portier bloque deja les jetons sur ces chemins).
    if getattr(request.state, "acteur", None) != "moi":
        raise HTTPException(403, "Reserve a la session de l'utilisateur.")


# ---------------------------------------------------------------------------
# Endpoints : gestion des jetons
# ---------------------------------------------------------------------------
@router.get("/api/jetons")
def jetons_liste(request: Request):
    _reserve_session(request)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, nom, prefixe, droits, cree_le, derniere_utilisation, revoque_le
            FROM jeton_api ORDER BY revoque_le IS NOT NULL, cree_le DESC
        """)
        rows = cur.fetchall()
    iso = lambda d: d.isoformat() if d else None
    return [{"id": r[0], "nom": r[1], "prefixe": r[2], "droits": r[3], "cree_le": iso(r[4]),
             "derniere_utilisation": iso(r[5]), "revoque_le": iso(r[6])} for r in rows]


@router.post("/api/jetons")
def jetons_creer(request: Request, payload: dict = Body(...)):
    _reserve_session(request)
    nom = " ".join((payload.get("nom") or "").split())[:60]
    if not nom:
        raise HTTPException(400, "Donne un nom au jeton (ex. : MonScript).")
    droits = payload.get("droits") or "lecture"
    if droits not in DROITS:
        raise HTTPException(400, "Droits inconnus (lecture, proposition, ecriture, kiosque, navi ou notifications).")
    return creer_jeton(nom, droits)


def creer_jeton(nom, droits):
    """Cree un jeton (renvoye une seule fois en clair). Utilise aussi par reseau.py (jeton kiosque)."""
    jeton = PREFIXE_JETON + secrets.token_urlsafe(32)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM jeton_api WHERE lower(nom)=lower(%s) AND revoque_le IS NULL", (nom,))
        if cur.fetchone():
            raise HTTPException(400, "Un jeton actif porte deja ce nom.")
        cur.execute("INSERT INTO jeton_api (nom, prefixe, hash, droits) VALUES (%s,%s,%s,%s) RETURNING id",
                    (nom, jeton[:12], _empreinte(jeton), droits))
        jid = cur.fetchone()[0]
        conn.commit()
    return {"id": jid, "nom": nom, "droits": droits, "jeton": jeton,
            "avertissement": "Copie ce jeton maintenant : il ne sera plus jamais affiche."}


def revoquer_par_nom(nom):
    """Revoque les jetons actifs portant ce nom (sans effacer). Renvoie leur nombre."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE jeton_api SET revoque_le = now() WHERE lower(nom)=lower(%s) AND revoque_le IS NULL "
                    "RETURNING hash", (nom,))
        empreintes = [r[0] for r in cur.fetchall()]
        conn.commit()
    with _verrou:
        for e in empreintes:
            _cache.pop(e, None)
    return len(empreintes)


def revoquer_par_id(jeton_id):
    """Revoque un jeton actif (sans effacer : la ligne reste pour l'historique du journal). Renvoie False s'il ne l'est plus."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE jeton_api SET revoque_le = now() WHERE id=%s AND revoque_le IS NULL "
                    "RETURNING hash", (jeton_id,))
        r = cur.fetchone()
        conn.commit()
    if not r:
        return False
    with _verrou:
        _cache.pop(r[0], None)
    return True


@router.delete("/api/jetons/{jeton_id}")
def jetons_revoquer(jeton_id: int, request: Request):
    _reserve_session(request)
    if not revoquer_par_id(jeton_id):
        raise HTTPException(404, "Jeton introuvable ou deja revoque.")
    import notifications
    notifications.reveiller()                # un telephone a l'ecoute est coupe tout de suite
    return {"ok": True}


# ---------------------------------------------------------------------------
# Endpoint : lecture du journal
# ---------------------------------------------------------------------------
@router.get("/api/journal-actions")
def journal_liste(request: Request, limite: int = 200, acteur: str = "", avant: int = 0):
    """Dernieres actions, de la plus recente a la plus ancienne.
    acteur : filtre (ex. « moi », « jeton:MonScript », « systeme ») ; avant : pagination par id."""
    _reserve_session(request)
    limite = max(1, min(limite, 1000))
    cond, params = [], []
    if acteur:
        cond.append("acteur LIKE %s")
        params.append(acteur.replace("%", "") + "%")
    if avant > 0:
        cond.append("id < %s")
        params.append(avant)
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, quand, acteur, methode, chemin, statut, ip FROM journal_action "
                    + where + " ORDER BY id DESC LIMIT %s", params + [limite])
        rows = cur.fetchall()
        cur.execute("SELECT DISTINCT acteur FROM journal_action ORDER BY acteur")
        acteurs = [a for (a,) in cur.fetchall()]
    return {"lignes": [{"id": r[0], "quand": r[1].isoformat(), "acteur": r[2], "methode": r[3],
                        "chemin": r[4], "statut": r[5], "ip": r[6]} for r in rows],
            "acteurs": acteurs}
