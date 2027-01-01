"""notifications.py — Le hub envoie lui-meme ses notifications a l'appli du telephone (lot 58).

Chaque notification est d'abord gardee en base (table « notification »), puis transmise aussitot aux
telephones a l'ecoute. Un telephone eteint, sans reseau ou sans VPN ne perd rien : quand il revient, il
donne le numero de la derniere notification recue et le hub lui envoie toutes les suivantes, dans l'ordre.
Garde : 30 jours.

  - Le telephone garde une seule liaison ouverte avec le hub, en HTTPS, comme les pages. Ni Google, ni
    aucun autre service.
  - Il s'identifie avec un jeton « notifications » (acces.py), cree par l'appli quand tu les actives. Ce
    jeton ne sait faire que deux choses : lire les notifications et se supprimer. Il reste valable quand
    la session de l'appli expire (30 jours) ; le revoquer dans Reglages coupe la liaison tout de suite.
  - alertes.notifier() est le seul point de depart : tout le hub passe par la.
"""
import asyncio
import json
import threading

import psycopg
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool

import acces
from db import connexion

router = APIRouter()

GARDE_JOURS = 30
SIGNE_DE_VIE_S = 45              # le telephone considere la liaison coupee apres 110 s de silence
PAR_ENVOI = 100
PREFIXE_NOM = "Notifications : "

_ecriture = threading.Lock()     # un seul enregistrement a la fois : les numeros deviennent visibles dans l'ordre
_ecoutes = {}                    # Event -> (boucle asyncio, id du jeton)
_verrou = threading.Lock()
_messages = [0]                  # lot 74 : change quand le telephone doit relire /api/messages/telephone/


# ---------------------------------------------------------------------------
# Garder et transmettre
# ---------------------------------------------------------------------------
def telephone_relie():
    """Vrai si au moins un telephone a active les notifications du hub."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT EXISTS (SELECT 1 FROM jeton_api WHERE droits='notifications' AND revoque_le IS NULL)")
        return cur.fetchone()[0]


def garder(titre, message, priorite, tags, sujet):
    """Garde la notification et previent les telephones a l'ecoute. Renvoie son numero, ou None si aucun
    telephone n'est relie ou si la base ne repond pas (ne leve jamais d'exception)."""
    try:
        with _ecriture, connexion() as conn, conn.cursor() as cur:
            cur.execute("""
                INSERT INTO notification (sujet, titre, message, priorite, tags)
                SELECT %s, %s, %s, %s, %s::jsonb
                WHERE EXISTS (SELECT 1 FROM jeton_api WHERE droits='notifications' AND revoque_le IS NULL)
                RETURNING id
            """, (sujet[:64], titre[:200], message[:4000], priorite, json.dumps(list(tags or []))))
            r = cur.fetchone()
            conn.commit()
    except Exception as e:
        print("Notifications : enregistrement impossible :", e)
        return None
    if r:
        reveiller()
    return r[0] if r else None


def reveiller():
    """Fait relire la base aux liaisons ouvertes (nouvelle notification, ou jeton revoque)."""
    with _verrou:
        ouvertes = [(ev, boucle) for ev, (boucle, _) in _ecoutes.items()]
    for ev, boucle in ouvertes:
        try:
            boucle.call_soon_threadsafe(ev.set)
        except RuntimeError:                 # boucle deja fermee (arret du hub)
            pass


def signaler_messages():
    """Lot 74 : une reponse a envoyer, ou la liste des personnes a changé. La ligne ne dit que « va voir »."""
    with _verrou:
        _messages[0] += 1
    reveiller()


def _lire(jeton_id, depuis):
    """(notifications suivantes, dernier numero) ou (None, 0) si le jeton a ete revoque."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE jeton_api SET derniere_utilisation = now() WHERE id=%s AND revoque_le IS NULL RETURNING id",
                    (jeton_id,))
        if not cur.fetchone():
            return None, 0
        conn.commit()
        cur.execute("SELECT coalesce(max(id), 0) FROM notification")
        dernier = cur.fetchone()[0]
        if depuis is None:
            return [], dernier
        cur.execute("""SELECT id, extract(epoch FROM creee_le)::bigint, titre, message, priorite, tags, sujet
                       FROM notification WHERE id > %s ORDER BY id LIMIT %s""", (depuis, PAR_ENVOI))
        return [{"type": "notification", "id": r[0], "temps": r[1], "titre": r[2], "texte": r[3], "priorite": r[4],
                 "tags": r[5], "sujet": r[6]} for r in cur.fetchall()], dernier


def _ligne(o):
    return json.dumps(o, ensure_ascii=False) + "\n"


async def _diffuser(jeton_id, depuis, suivre):
    """Une ligne JSON par notification. En attente, la liaison n'occupe ni connexion a la base, ni fil d'execution."""
    reveil = asyncio.Event()
    with _verrou:
        _ecoutes[reveil] = (asyncio.get_running_loop(), jeton_id)
    try:
        _, dernier = await run_in_threadpool(_lire, jeton_id, None)
        # Premiere ecoute : on part de maintenant. Numero plus grand que le dernier connu (base restauree
        # depuis une sauvegarde) : on repart du dernier, sinon le telephone n'entendrait plus rien.
        position = dernier if depuis is None else min(depuis, dernier)
        messages = _messages[0]
        yield _ligne({"type": "debut", "position": position})
        while True:
            reveil.clear()                   # avant la lecture : ce qui arrive pendant reveillera au tour suivant
            suite, _ = await run_in_threadpool(_lire, jeton_id, position)
            if suite is None:
                return
            for n in suite:
                yield _ligne(n)
                position = n["id"]
            if messages != _messages[0]:
                messages = _messages[0]
                yield _ligne({"type": "messages"})
            if len(suite) == PAR_ENVOI:
                continue
            if not suivre:
                return
            try:
                await asyncio.wait_for(reveil.wait(), SIGNE_DE_VIE_S)
            except asyncio.TimeoutError:
                yield _ligne({"type": "vie"})
    except (PoolTimeout, psycopg.OperationalError) as e:
        print("Notifications : base injoignable, liaison fermee :", type(e).__name__)
    finally:
        with _verrou:
            _ecoutes.pop(reveil, None)


# ---------------------------------------------------------------------------
# Etat et menage
# ---------------------------------------------------------------------------
def etat():
    """Telephones relies et dernieres notifications, pour la page Reglages."""
    with _verrou:
        en_ligne = {jid for _, jid in _ecoutes.values()}
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, derniere_utilisation FROM jeton_api WHERE droits='notifications' AND revoque_le IS NULL "
                    "ORDER BY cree_le")
        appareils = [{"id": i, "nom": n.removeprefix(PREFIXE_NOM), "en_ligne": i in en_ligne,
                      "derniere_ecoute": d.isoformat() if d else None} for i, n, d in cur.fetchall()]
        cur.execute("SELECT creee_le, titre, sujet FROM notification ORDER BY id DESC LIMIT 15")
        dernieres = [{"quand": q.isoformat(), "titre": t, "sujet": s} for q, t, s in cur.fetchall()]
    return {"appareils": appareils, "dernieres": dernieres}


def purger():
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM notification WHERE creee_le < now() - make_interval(days => %s)", (GARDE_JOURS,))
            conn.commit()
    except Exception as e:
        print("Notifications : purge impossible :", e)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.post("/api/notifications/telephone")
def telephone_relier(request: Request, payload: dict = Body(default={})):
    """L'appli relie ce telephone, avec ta session : elle recoit un jeton limite aux notifications.
    Relier de nouveau le meme telephone remplace son ancien jeton."""
    acces._reserve_session(request)
    nom = PREFIXE_NOM + (" ".join(str(payload.get("nom") or "").split())[:40] or "téléphone")
    acces.revoquer_par_nom(nom)
    reveiller()
    r = acces.creer_jeton(nom, "notifications")
    return {"id": r["id"], "jeton": r["jeton"]}


@router.delete("/api/notifications/telephone")
def telephone_oublier(request: Request):
    """L'appli arrete les notifications : elle revoque son propre jeton, meme sans session ouverte."""
    if getattr(request.state, "jeton_droits", None) != "notifications":
        raise HTTPException(403, "Réservé au jeton du téléphone. Sinon, révoque-le dans Réglages.")
    acces.revoquer_par_id(request.state.jeton_id)
    reveiller()
    return {"ok": True}


@router.get("/api/notifications/flux")
async def flux(request: Request, depuis: int | None = None, suivre: int = 1):
    """depuis : dernier numero recu (absent la premiere fois). suivre=0 : releve ce qui manque puis ferme."""
    if getattr(request.state, "jeton_droits", None) != "notifications":
        raise HTTPException(403, "Réservé au jeton du téléphone.")
    return StreamingResponse(_diffuser(request.state.jeton_id, depuis, bool(suivre)), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
