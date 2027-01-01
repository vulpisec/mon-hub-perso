"""notes.py — Notes multiples : titre, etiquettes, epingle, recherche, historique.

Chaque note garde un historique : quand son contenu change, l'ancienne version
est conservee (au plus une version toutes les 5 minutes pendant que tu tapes,
50 versions par note). On peut restaurer n'importe quelle version ; la version
en cours est alors elle-meme gardee dans l'historique.
Supprimer une note l'envoie a la corbeille (avec son historique).
"""
import datetime

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import corbeille

router = APIRouter()

VERSION_INTERVALLE_MIN = 5
VERSIONS_MAX = 50


def _etiquettes(valeur):
    """Liste d'etiquettes propre : minuscules, sans doublon, sans « # »."""
    if isinstance(valeur, str):
        valeur = valeur.split(",")
    out = []
    for e in valeur or []:
        e = " ".join(str(e).strip().lstrip("#").lower().split())[:40]
        if e and e not in out:
            out.append(e)
    return out[:20]


def _ligne(r, complet=False):
    d = {"id": r[0], "titre": r[1], "etiquettes": r[3], "epinglee": r[4],
         "cree_le": r[5].isoformat(), "maj_le": r[6].isoformat()}
    if complet:
        d["contenu"] = r[2]
    else:
        extrait = " ".join((r[2] or "").split())
        d["extrait"] = extrait[:160] + ("…" if len(extrait) > 160 else "")
    return d


_COLS = "id, titre, contenu, etiquettes, epinglee, cree_le, maj_le"


@router.get("/api/notes")
def notes_liste(q: str = "", etiquette: str = ""):
    """Liste des notes (epinglees d'abord, puis les plus recentes), avec recherche."""
    cond, params = [], []
    if q.strip():
        for mot in q.split():
            cond.append("(titre ILIKE %s OR contenu ILIKE %s)")
            params += ["%" + mot + "%"] * 2
    if etiquette.strip():
        cond.append("%s = ANY(etiquettes)")
        params.append(etiquette.strip().lower())
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM note {where} ORDER BY epinglee DESC, maj_le DESC", params)
        notes = [_ligne(r) for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT unnest(etiquettes) AS e FROM note ORDER BY e")
        toutes = [r[0] for r in cur.fetchall()]
    return {"notes": notes, "etiquettes": toutes}


@router.post("/api/notes")
def notes_creer(payload: dict = Body(default={})):
    titre = (payload.get("titre") or "").strip()[:200]
    contenu = payload.get("contenu") or ""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO note (titre, contenu, etiquettes, epinglee) VALUES (%s,%s,%s,%s) RETURNING {_COLS}",
                    (titre, contenu, _etiquettes(payload.get("etiquettes")), bool(payload.get("epinglee"))))
        r = cur.fetchone()
        conn.commit()
    return _ligne(r, complet=True)


@router.get("/api/notes/{note_id}")
def notes_lire(note_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM note WHERE id=%s", (note_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Note introuvable")
        cur.execute("SELECT count(*) FROM note_version WHERE note_id=%s", (note_id,))
        nb = cur.fetchone()[0]
    d = _ligne(r, complet=True)
    d["nb_versions"] = nb
    return d


def _garder_version(cur, note_id, titre, contenu, forcer=False):
    """Archive l'etat actuel si le dernier archivage date de plus de 5 min (ou si forcer).
    Une note encore vide (nouvelle note) n'est pas archivee : rien a restaurer."""
    if not (contenu or "").strip():
        return
    if not forcer:
        cur.execute("SELECT max(enregistre_le) FROM note_version WHERE note_id=%s", (note_id,))
        der = cur.fetchone()[0]
        if der and der > datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=VERSION_INTERVALLE_MIN):
            return
    cur.execute("INSERT INTO note_version (note_id, titre, contenu) VALUES (%s,%s,%s)", (note_id, titre, contenu))
    cur.execute("""DELETE FROM note_version WHERE note_id=%s AND id NOT IN (
                     SELECT id FROM note_version WHERE note_id=%s ORDER BY enregistre_le DESC LIMIT %s)""",
                (note_id, note_id, VERSIONS_MAX))


@router.put("/api/notes/{note_id}")
def notes_enregistrer(note_id: int, payload: dict = Body(...)):
    """Mise a jour (sauvegarde automatique). Seuls les champs fournis changent."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT titre, contenu FROM note WHERE id=%s FOR UPDATE", (note_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Note introuvable")
        titre = (payload["titre"] or "").strip()[:200] if "titre" in payload else r[0]
        contenu = (payload["contenu"] or "") if "contenu" in payload else r[1]
        if (titre, contenu) != (r[0], r[1]) and (r[1] or r[0]):
            _garder_version(cur, note_id, r[0], r[1])
        champs, valeurs = ["titre=%s", "contenu=%s", "maj_le=now()"], [titre, contenu]
        if "etiquettes" in payload:
            champs.append("etiquettes=%s"); valeurs.append(_etiquettes(payload["etiquettes"]))
        if "epinglee" in payload:
            champs.append("epinglee=%s"); valeurs.append(bool(payload["epinglee"]))
        cur.execute(f"UPDATE note SET {', '.join(champs)} WHERE id=%s RETURNING {_COLS}", valeurs + [note_id])
        r = cur.fetchone()
        conn.commit()
    return _ligne(r, complet=True)


@router.delete("/api/notes/{note_id}")
def notes_supprimer(note_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT titre FROM note WHERE id=%s", (note_id,))
        r = cur.fetchone()
        if r:
            cur.execute("SELECT id FROM note_version WHERE note_id=%s ORDER BY id", (note_id,))
            versions = [x[0] for x in cur.fetchall()]
            corbeille.mettre(cur, "notes", f"Note « {r[0] or 'sans titre'} »" +
                             (f" ({len(versions)} version(s) dans l'historique)" if versions else ""),
                             [("note", [note_id]), ("note_version", versions)],
                             acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM note WHERE id=%s", (note_id,))
        conn.commit()
    return {"ok": True}


@router.get("/api/notes/{note_id}/versions")
def notes_versions(note_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, titre, contenu, enregistre_le FROM note_version WHERE note_id=%s "
                    "ORDER BY enregistre_le DESC", (note_id,))
        rows = cur.fetchall()
    return [{"id": r[0], "titre": r[1], "enregistre_le": r[3].isoformat(), "taille": len(r[2] or ""),
             "contenu": r[2]} for r in rows]


@router.post("/api/notes/{note_id}/versions/{version_id}/restaurer")
def notes_restaurer_version(note_id: int, version_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT titre, contenu FROM note_version WHERE id=%s AND note_id=%s", (version_id, note_id))
        v = cur.fetchone()
        cur.execute("SELECT titre, contenu FROM note WHERE id=%s FOR UPDATE", (note_id,))
        n = cur.fetchone()
        if not v or not n:
            raise HTTPException(404, "Version introuvable")
        _garder_version(cur, note_id, n[0], n[1], forcer=True)   # la version actuelle n'est pas perdue
        cur.execute(f"UPDATE note SET titre=%s, contenu=%s, maj_le=now() WHERE id=%s RETURNING {_COLS}",
                    (v[0], v[1], note_id))
        r = cur.fetchone()
        conn.commit()
    return _ligne(r, complet=True)
