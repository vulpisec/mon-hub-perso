"""agenda.py — Agenda : evenements ponctuels, recurrents et sur plusieurs jours."""
import datetime, re
from fastapi import APIRouter, Body, HTTPException, Request
from db import connexion
import corbeille
import calendriers

router = APIRouter()


RECURRENCES = ("quotidien", "hebdomadaire", "mensuel", "annuel")


def _occ_dict(r, occ):
    # r = (id, titre, jour, heure, lieu, recurrence, recurrence_fin, jour_fin,
    #      calendrier_id, couleur, nom du calendrier, rappels, heure_fin)
    # heure_fin : heure de fin le DERNIER jour ; plus petite que l'heure de debut = le lendemain (lot 72).
    d = {
        "id": r[0], "titre": r[1],
        "jour": occ.isoformat(),
        "heure": r[3].strftime("%H:%M") if r[3] else None,
        "heure_fin": r[12].strftime("%H:%M") if r[3] and r[12] else None,
        "lieu": r[4] or "",
        "recurrence": r[5] or None,
        "calendrier_id": r[8], "couleur": r[9] or "#9D8CFF", "calendrier": r[10] or "",
        "rappels": True if r[11] is None else r[11], "externe": False,
    }
    # Evenement multi-jours : on renvoie la periode + la position du jour affiche.
    if r[7] and r[7] > r[2]:
        d["debut"] = r[2].isoformat()
        d["fin"] = r[7].isoformat()
        d["jour_index"] = (occ - r[2]).days + 1
        d["jour_total"] = (r[7] - r[2]).days + 1
    return d


def minutes(e):
    """Duree en minutes d'un evenement d'un seul jour, d'apres son heure de fin ; None si elle n'est pas connue."""
    if not e.get("heure") or not e.get("heure_fin") or e.get("fin"):
        return None
    debut, fin = (int(h[:2]) * 60 + int(h[3:]) for h in (e["heure"], e["heure_fin"]))
    return (fin - debut) % 1440


def _jours_multi(jour, jour_fin, debut, fin):
    """Chaque jour d'un evenement multi-jours dans la fenetre [debut, fin]."""
    d = max(jour, debut)
    borne = min(jour_fin, fin)
    out = []
    while d <= borne and len(out) < 800:
        out.append(d)
        d += datetime.timedelta(days=1)
    return out


def _occurrences_dates(jour, recurrence, fin_recur, debut, fin):
    """Dates auxquelles l'evenement tombe dans la fenetre [debut, fin] (incluses).

    jour = date d'ancrage (1re occurrence). La fenetre est toujours bornee
    (un mois, ou les ~6 prochains mois), donc l'expansion reste finie.
    Le garde-fou `garde` evite toute boucle infinie par securite.
    """
    borne = min(fin, fin_recur) if fin_recur else fin
    if jour > borne or borne < debut:
        return []
    rec = (recurrence or "").strip().lower()
    if rec not in RECURRENCES:
        # ponctuel
        return [jour] if debut <= jour <= fin else []
    out, garde = [], 0
    if rec == "quotidien":
        d = max(jour, debut)
        while d <= borne and garde < 800:
            out.append(d); d += datetime.timedelta(days=1); garde += 1
    elif rec == "hebdomadaire":
        d = jour
        if d < debut:
            saut = ((debut - jour).days + 6) // 7
            d = jour + datetime.timedelta(days=7 * saut)
        while d <= borne and garde < 800:
            out.append(d); d += datetime.timedelta(days=7); garde += 1
    elif rec == "mensuel":
        jd = jour.day
        y, m = jour.year, jour.month
        while garde < 800:
            garde += 1
            if datetime.date(y, m, 1) > borne:
                break
            try:
                cand = datetime.date(y, m, jd)
                if jour <= cand <= borne and cand >= debut:
                    out.append(cand)
            except ValueError:
                pass  # ce mois n'a pas ce jour (ex : 31)
            m += 1
            if m > 12:
                m = 1; y += 1
    elif rec == "annuel":
        y = jour.year
        while garde < 800:
            garde += 1
            if datetime.date(y, 1, 1) > borne:
                break
            try:
                cand = datetime.date(y, jour.month, jour.day)
                if jour <= cand <= borne and cand >= debut:
                    out.append(cand)
            except ValueError:
                pass  # 29 fevrier hors annee bissextile
            y += 1
    return out


# Evenements des hub + occurrences des calendriers externes (lecture seule).
_SELECT_EV = ("SELECT e.id, e.titre, e.jour, e.heure, e.lieu, e.recurrence, e.recurrence_fin, e.jour_fin, "
              "e.calendrier_id, c.couleur, c.nom, c.rappels, e.heure_fin FROM evenement e "
              "LEFT JOIN calendrier c ON c.id = e.calendrier_id")


def _externes(cur, debut, fin):
    """Occurrences externes qui touchent la fenetre : [(dict, [jours])]."""
    cur.execute("""
        SELECT x.cle, x.titre, x.jour, x.heure, x.jour_fin, x.lieu, c.id, c.couleur, c.nom, c.rappels, x.heure_fin, x.libre
        FROM evenement_externe x JOIN calendrier c ON c.id = x.calendrier_id
        WHERE x.jour <= %s AND COALESCE(x.jour_fin, x.jour) >= %s
    """, (fin, debut))
    out = []
    for cle, titre, jour, heure, jour_fin, lieu, cid, couleur, nom, rappels, heure_fin, libre in cur.fetchall():
        r = (None, titre, jour, heure, lieu, None, None, jour_fin, cid, couleur, nom, rappels, heure_fin, libre)
        jours = _jours_multi(jour, jour_fin, debut, fin) if jour_fin and jour_fin > jour else [jour]
        out.append((r, "ics-" + cle, jours))
    return out


def _externe_dict(r, ident, occ):
    d = _occ_dict(r, occ)
    d["id"], d["externe"], d["libre"] = ident, True, bool(r[13])     # libre : le creneau n'est pas pris (Outlook)
    return d


def _dernier_jour_mois(annee, mois):
    if mois == 12:
        suivant = datetime.date(annee + 1, 1, 1)
    else:
        suivant = datetime.date(annee, mois + 1, 1)
    return suivant - datetime.timedelta(days=1)


@router.get("/api/agenda/mois")
def agenda_mois(annee: int, mois: int):
    debut = datetime.date(annee, mois, 1)
    fin = _dernier_jour_mois(annee, mois)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(_SELECT_EV)
        rows = cur.fetchall()
        externes = _externes(cur, debut, fin)
    occ = []
    for r, ident, jours in externes:
        for d in jours:
            occ.append(_externe_dict(r, ident, d))
    for r in rows:
        if r[7] and r[7] > r[2]:
            # Multi-jours : present sur CHAQUE jour de la periode (pastille au calendrier).
            for d in _jours_multi(r[2], r[7], debut, fin):
                occ.append(_occ_dict(r, d))
        else:
            for d in _occurrences_dates(r[2], r[5], r[6], debut, fin):
                occ.append(_occ_dict(r, d))
    occ.sort(key=lambda e: (e["jour"], e["heure"] or "", str(e["id"])))
    return occ


@router.get("/api/agenda/prochains")
def agenda_prochains(limite: int = 12):
    if limite < 1 or limite > 100:
        limite = 12
    debut = datetime.date.today()
    fin = debut + datetime.timedelta(days=180)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(_SELECT_EV)
        rows = cur.fetchall()
        externes = _externes(cur, debut, fin)
    occ = []
    for r, ident, jours in externes:
        if jours:
            occ.append(_externe_dict(r, ident, jours[0]))
    for r in rows:
        if r[7] and r[7] > r[2]:
            # Multi-jours : UNE seule ligne dans « A venir » (le 1er jour visible),
            # sinon des vacances de 2 semaines rempliraient toute la liste.
            jours = _jours_multi(r[2], r[7], debut, fin)
            if jours:
                occ.append(_occ_dict(r, jours[0]))
        else:
            for d in _occurrences_dates(r[2], r[5], r[6], debut, fin):
                occ.append(_occ_dict(r, d))
    occ.sort(key=lambda e: (e["jour"], e["heure"] or "", str(e["id"])))
    return occ[:limite]


def _lire_heure(valeur):
    """« 14:30 » -> time ; vide -> None (toute la journee) ; invalide -> erreur 400."""
    heure_str = (valeur or "").strip()
    if not heure_str:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", heure_str)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return datetime.time(hour=hh, minute=mm)
    raise HTTPException(400, "Heure invalide (HH:MM)")


def _decaler_fin(heure, fin, nouvelle):
    """Heure de fin quand l'heure de debut change : la duree reste la meme."""
    jour = datetime.date(2000, 1, 1)
    duree = datetime.datetime.combine(jour, fin) - datetime.datetime.combine(jour, heure)
    return (datetime.datetime.combine(jour, nouvelle) + duree).time()


@router.post("/api/agenda")
def create_evenement(payload: dict = Body(...)):
    titre = (payload.get("titre") or "").strip()
    if not titre:
        raise HTTPException(400, "Le titre de l'événement est vide")
    try:
        jour = datetime.date.fromisoformat(str(payload.get("jour"))[:10])
    except (TypeError, ValueError):
        raise HTTPException(400, "Date invalide")
    heure = None
    heure_str = (payload.get("heure") or "").strip()
    if heure_str:
        m = re.match(r"^(\d{1,2}):(\d{2})$", heure_str)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                heure = datetime.time(hour=hh, minute=mm)
    heure_fin = _lire_heure(payload.get("heure_fin")) if heure else None
    lieu = (payload.get("lieu") or "").strip() or None
    # Evenement sur plusieurs jours (facultatif). Doit etre APRES le jour de debut.
    jour_fin = None
    jf_str = payload.get("jour_fin")
    if jf_str:
        try:
            jour_fin = datetime.date.fromisoformat(str(jf_str)[:10])
        except ValueError:
            jour_fin = None
        if jour_fin and jour_fin <= jour:
            jour_fin = None  # meme jour ou avant : evenement d'un seul jour
    rec = (payload.get("recurrence") or "").strip().lower()
    recurrence = rec if rec in RECURRENCES else None
    # Multi-jours et recurrence sont exclusifs : le multi-jours l'emporte.
    if jour_fin:
        recurrence = None
    fin_recur = None
    fin_str = payload.get("recurrence_fin")
    if recurrence and fin_str:
        try:
            fin_recur = datetime.date.fromisoformat(str(fin_str)[:10])
        except ValueError:
            fin_recur = None
        # Une fin anterieure a la 1re occurrence n'a pas de sens : on l'ignore.
        if fin_recur and fin_recur < jour:
            fin_recur = None
    if heure_fin == heure and not jour_fin:
        heure_fin = None                     # duree nulle : heure de fin inconnue
    with connexion() as conn, conn.cursor() as cur:
        cal = _calendrier_local(cur, payload.get("calendrier_id"))
        cur.execute(
            "INSERT INTO evenement (titre, jour, heure, lieu, recurrence, recurrence_fin, jour_fin, calendrier_id, heure_fin) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (titre, jour, heure, lieu, recurrence, fin_recur, jour_fin, cal, heure_fin))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id}


def _calendrier_local(cur, valeur):
    """Calendrier du hub demande, ou celui par defaut. Un calendrier externe est refuse."""
    if valeur in (None, ""):
        return calendriers.calendrier_par_defaut(cur)
    try:
        cid = int(valeur)
    except (TypeError, ValueError):
        raise HTTPException(400, "Calendrier invalide.")
    cur.execute("SELECT type FROM calendrier WHERE id=%s", (cid,))
    r = cur.fetchone()
    if not r:
        raise HTTPException(400, "Calendrier introuvable.")
    if r[0] != "local":
        raise HTTPException(400, "Un calendrier externe est en lecture seule.")
    return cid


@router.patch("/api/agenda/{evenement_id}")
def modifier_evenement(evenement_id: int, payload: dict = Body(...)):
    """Modifie un evenement du hub. Seuls les champs fournis changent :
    calendrier_id (couleur), titre, jour, heure (vide = toute la journee), heure_fin, lieu,
    jour_fin (vide = un seul jour). Deplacer le jour d'un evenement sur plusieurs
    jours garde sa duree, sauf si jour_fin est fourni ; de meme pour l'heure et heure_fin."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT jour, jour_fin, heure, heure_fin FROM evenement WHERE id=%s FOR UPDATE", (evenement_id,))
        ev = cur.fetchone()
        if not ev:
            raise HTTPException(404, "Événement introuvable.")
        champs, valeurs = [], []
        if "calendrier_id" in payload:
            champs.append("calendrier_id=%s"); valeurs.append(_calendrier_local(cur, payload.get("calendrier_id")))
        if "titre" in payload:
            titre = (payload.get("titre") or "").strip()
            if not titre:
                raise HTTPException(400, "Le titre de l'événement est vide")
            champs.append("titre=%s"); valeurs.append(titre)
        jour, jour_fin, heure, heure_fin = ev
        if "jour" in payload:
            try:
                nouveau = datetime.date.fromisoformat(str(payload.get("jour"))[:10])
            except (TypeError, ValueError):
                raise HTTPException(400, "Date invalide")
            if jour_fin and "jour_fin" not in payload:
                jour_fin = jour_fin + (nouveau - jour)          # meme duree
                champs.append("jour_fin=%s"); valeurs.append(jour_fin)
            jour = nouveau
            champs.append("jour=%s"); valeurs.append(jour)
        if "heure" in payload:
            nouvelle = _lire_heure(payload.get("heure"))
            if heure and heure_fin and nouvelle and "heure_fin" not in payload:
                heure_fin = _decaler_fin(heure, heure_fin, nouvelle)
            heure = nouvelle
            champs.append("heure=%s"); valeurs.append(heure)
        if "heure_fin" in payload:
            heure_fin = _lire_heure(payload.get("heure_fin"))
        if "heure" in payload or "heure_fin" in payload:
            if not heure or (heure_fin == heure and not jour_fin):
                heure_fin = None
            champs.append("heure_fin=%s"); valeurs.append(heure_fin)
        if "lieu" in payload:
            champs.append("lieu=%s"); valeurs.append((payload.get("lieu") or "").strip() or None)
        if "jour_fin" in payload:
            jf = None
            if payload.get("jour_fin"):
                try:
                    jf = datetime.date.fromisoformat(str(payload.get("jour_fin"))[:10])
                except ValueError:
                    raise HTTPException(400, "Date de fin invalide")
                if jf <= jour:
                    jf = None
            champs.append("jour_fin=%s"); valeurs.append(jf)
            if jf:
                champs.append("recurrence=NULL")              # multi-jours et recurrence sont exclusifs
        if not champs:
            raise HTTPException(400, "Rien à modifier.")
        cur.execute(f"UPDATE evenement SET {', '.join(champs)} WHERE id=%s RETURNING id", valeurs + [evenement_id])
        conn.commit()
    return {"ok": True}


@router.delete("/api/agenda/{evenement_id}")
def delete_evenement(evenement_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT titre, jour FROM evenement WHERE id=%s", (evenement_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "agenda", f"Événement « {r[0]} » du {r[1].strftime('%d/%m/%Y')}",
                             [("evenement", [evenement_id])], acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM evenement WHERE id=%s", (evenement_id,))
        conn.commit()
    return {"ok": True}
