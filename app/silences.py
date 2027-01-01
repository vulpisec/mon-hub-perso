"""silences.py — Silence des rappels d'agenda (lot 32).

Les evenements restent affiches partout (agenda, recap, Navi) : seules les notifications
de l'agenda (rappels.py) sont coupees. Trois manieres, par calendrier :
  - les jours de la semaine ou ses rappels partent (ex. du lundi au vendredi pour le travail) ;
  - « silence pendant mes conges » : un jour couvert par un evenement de ce calendrier dont le
    titre parle de conges, d'absence, de RTT ou de vacances, ses rappels ne partent pas ;
  - des periodes de silence (du ... au ...), pour un calendrier ou pour tous.

Module a part (et non dans calendriers.py) : le reglage des calendriers n'est pas modifie.
"""
import datetime
import re

from fastapi import APIRouter, Body, HTTPException, Request

import corbeille
from db import connexion

router = APIRouter()

JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
# Titres reconnus comme des conges (accents et casse ignores par PostgreSQL : on cherche sans accents).
MOTIF_CONGES = r"(cong|absen|vacanc|\mrtt\M|holiday|out of office|\mooo\M|\moff\M|repos|ferie)"


def _calendriers(cur):
    cur.execute("""SELECT id, nom, couleur, type, rappels, rappels_jours, rappels_conges
                   FROM calendrier ORDER BY ordre, id""")
    return [{"id": r[0], "nom": r[1], "couleur": r[2], "type": r[3], "rappels": r[4],
             "rappels_jours": sorted(r[5] or []), "rappels_conges": r[6]} for r in cur.fetchall()]


def _periodes(cur, depuis=None):
    cur.execute("""SELECT s.id, s.calendrier_id, c.nom, s.debut, s.fin, s.motif
                   FROM calendrier_silence s LEFT JOIN calendrier c ON c.id = s.calendrier_id
                   WHERE %s::date IS NULL OR s.fin >= %s::date
                   ORDER BY s.debut, s.id""", (depuis, depuis))
    return [{"id": r[0], "calendrier_id": r[1], "calendrier": r[2] if r[1] else "Tous les calendriers",
             "debut": r[3].isoformat(), "fin": r[4].isoformat(), "motif": r[5]} for r in cur.fetchall()]


def en_conges(cur, calendrier_id, jour):
    """Titre de l'evenement « conges » de ce calendrier qui couvre ce jour, ou None."""
    plat = "translate(lower(titre), 'éèêëàâäîïôöûüùç', 'eeeeaaaiioouuuc')"
    cur.execute(f"""SELECT titre FROM evenement_externe
                    WHERE calendrier_id=%s AND jour <= %s AND COALESCE(jour_fin, jour) >= %s
                      AND {plat} ~ %s LIMIT 1""", (calendrier_id, jour, jour, MOTIF_CONGES))
    r = cur.fetchone()
    if r:
        return r[0]
    cur.execute(f"""SELECT titre FROM evenement
                    WHERE calendrier_id=%s AND recurrence IS NULL AND jour <= %s AND COALESCE(jour_fin, jour) >= %s
                      AND {plat} ~ %s LIMIT 1""", (calendrier_id, jour, jour, MOTIF_CONGES))
    r = cur.fetchone()
    return r[0] if r else None


def raison_silence(cur, calendrier_id, jour, cache=None):
    """Pourquoi les rappels de ce calendrier sont coupes ce jour-la (texte), ou None s'ils partent."""
    cache = cache if cache is not None else {}
    cle = (calendrier_id, jour)
    if cle in cache:
        return cache[cle]
    raison = None
    cur.execute("""SELECT motif FROM calendrier_silence
                   WHERE (calendrier_id IS NULL OR calendrier_id=%s) AND debut <= %s AND fin >= %s
                   ORDER BY id LIMIT 1""", (calendrier_id, jour, jour))
    r = cur.fetchone()
    if r:
        raison = "période de silence" + (f" « {r[0]} »" if r[0] else "")
    elif calendrier_id:
        cur.execute("SELECT rappels_jours, rappels_conges FROM calendrier WHERE id=%s", (calendrier_id,))
        c = cur.fetchone()
        if c:
            if c[0] is not None and jour.isoweekday() not in c[0]:
                raison = f"pas de rappels le {JOURS[jour.isoweekday() - 1]}"
            elif c[1]:
                titre = en_conges(cur, calendrier_id, jour)
                if titre:
                    raison = f"congés (« {titre} »)"
    cache[cle] = raison
    return raison


def _date(v, quoi):
    try:
        return datetime.date.fromisoformat(str(v or "")[:10])
    except ValueError:
        raise HTTPException(400, f"Date {quoi} invalide (AAAA-MM-JJ).")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/agenda/silences")
def silences_etat():
    auj = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        cals = _calendriers(cur)
        cache = {}
        for c in cals:
            c["aujourd_hui"] = raison_silence(cur, c["id"], auj, cache)
        return {"calendriers": cals, "periodes": _periodes(cur, auj)}


@router.patch("/api/agenda/silences/calendriers/{cid}")
def silences_calendrier(cid: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "rappels_jours" in payload:
        j = payload.get("rappels_jours")
        if not isinstance(j, list) or any(not isinstance(x, int) or not 1 <= x <= 7 for x in j):
            raise HTTPException(400, "Jours : liste de nombres de 1 (lundi) à 7 (dimanche).")
        champs.append("rappels_jours=%s"); valeurs.append(sorted(set(j)))
    if "rappels_conges" in payload:
        champs.append("rappels_conges=%s"); valeurs.append(bool(payload["rappels_conges"]))
    if not champs:
        raise HTTPException(400, "Rien à modifier.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE calendrier SET {', '.join(champs)} WHERE id=%s RETURNING id", valeurs + [cid])
        if not cur.fetchone():
            raise HTTPException(404, "Calendrier introuvable.")
        conn.commit()
    return silences_etat()


@router.post("/api/agenda/silences/periodes")
def silences_ajouter(payload: dict = Body(...)):
    debut, fin = _date(payload.get("debut"), "de début"), _date(payload.get("fin") or payload.get("debut"), "de fin")
    if fin < debut:
        raise HTTPException(400, "La fin est avant le début.")
    if (fin - debut).days > 366:
        raise HTTPException(400, "Une période de silence dure au plus un an.")
    cid = payload.get("calendrier_id")
    motif = " ".join(str(payload.get("motif") or "").split())[:80]
    with connexion() as conn, conn.cursor() as cur:
        if cid not in (None, ""):
            cur.execute("SELECT 1 FROM calendrier WHERE id=%s", (cid,))
            if not cur.fetchone():
                raise HTTPException(404, "Calendrier introuvable.")
        else:
            cid = None
        cur.execute("INSERT INTO calendrier_silence (calendrier_id, debut, fin, motif) VALUES (%s,%s,%s,%s) RETURNING id",
                    (cid, debut, fin, motif))
        pid = cur.fetchone()[0]
        conn.commit()
    return {"id": pid, **silences_etat()}


@router.delete("/api/agenda/silences/periodes/{pid}")
def silences_supprimer(pid: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT debut, fin, motif FROM calendrier_silence WHERE id=%s", (pid,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Période introuvable.")
        corbeille.mettre(cur, "agenda", f"Silence des rappels du {r[0].strftime('%d/%m/%Y')} au {r[1].strftime('%d/%m/%Y')}"
                         + (f" ({r[2]})" if r[2] else ""), [("calendrier_silence", [pid])],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM calendrier_silence WHERE id=%s", (pid,))
        conn.commit()
    return silences_etat()
