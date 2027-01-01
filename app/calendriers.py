"""calendriers.py — Calendriers de l'agenda : couleurs et calendriers externes (ICS).

Chaque evenement appartient a un calendrier qui a une couleur (Perso, Travail,
Sport...). Deux sortes de calendriers :
  - « local » : les evenements sont saisis dans le hub ;
  - « ics »   : calendrier externe en LECTURE SEULE, relu toutes les 15 minutes
                depuis un lien ICS secret (ex. calendrier Outlook du travail,
                publie depuis Outlook sur le web). Le hub ne touche jamais au
                compte d'origine et n'a aucun acces a la boite mail.

Le lien ICS donne acces au calendrier a qui le connait : il est garde en base,
n'est jamais renvoye par l'API (seul le nom du serveur est affiche) et peut etre
remplace ou supprime a tout moment (le republier cote Outlook l'invalide).

Lot 38 : un calendrier supprime passe par la corbeille (30 jours), avec ses periodes de
silence et, pour un calendrier ICS, son lien et ses occurrences.
"""
import datetime
import hashlib
import ipaddress
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import zoneinfo

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import corbeille

router = APIRouter()

TYPES = ("local", "ics")
SYNCHRO_S = 15 * 60                 # relecture des calendriers externes
FENETRE_AVANT_J = 60                # occurrences gardees : de J-60...
FENETRE_APRES_J = 400               # ...a J+400
TAILLE_MAX = 15 * 1024 * 1024       # un .ics plus gros est refuse
FUSEAU = zoneinfo.ZoneInfo("Europe/Paris")
_verrou = threading.Lock()


def _couleur(v, defaut=None):
    v = (v or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return v.upper()
    if defaut is not None:
        return defaut
    raise HTTPException(400, "Couleur invalide (format #RRVVBB).")


def _nom(v):
    v = " ".join((v or "").split())[:60]
    if not v:
        raise HTTPException(400, "Donne un nom au calendrier.")
    return v


def _url_ics(v):
    """Lien ICS : https uniquement (webcal:// est converti), jamais vers le reseau local."""
    v = (v or "").strip()
    if v.lower().startswith("webcal://"):
        v = "https://" + v[9:]
    p = urllib.parse.urlparse(v)
    if p.scheme != "https" or not p.hostname:
        raise HTTPException(400, "Le lien doit commencer par https:// (ou webcal://).")
    try:
        adresses = {ai[4][0] for ai in socket.getaddrinfo(p.hostname, 443)}
    except OSError:
        raise HTTPException(400, f"Serveur introuvable : {p.hostname}")
    for a in adresses:
        ip = ipaddress.ip_address(a)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(400, "Ce lien pointe vers le réseau local : refusé.")
    return v


def _ligne(r):
    hote = urllib.parse.urlparse(r[4]).hostname if r[4] else None
    return {"id": r[0], "nom": r[1], "couleur": r[2], "type": r[3], "lien": (hote + " …") if hote else None,
            "rappels": r[5], "ordre": r[6], "derniere_synchro": r[7].isoformat() if r[7] else None,
            "derniere_erreur": r[8], "nb_evenements": r[9], "nb_locaux": r[10]}


_COLS = """c.id, c.nom, c.couleur, c.type, c.url_ics, c.rappels, c.ordre, c.derniere_synchro, c.derniere_erreur,
           c.nb_evenements, (SELECT count(*) FROM evenement e WHERE e.calendrier_id = c.id)"""


def liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM calendrier c ORDER BY c.ordre, c.id")
        return [_ligne(r) for r in cur.fetchall()]


def calendrier_par_defaut(cur):
    cur.execute("SELECT id FROM calendrier WHERE type='local' ORDER BY ordre, id LIMIT 1")
    r = cur.fetchone()
    return r[0] if r else None


# ---------------------------------------------------------------------------
# Lecture d'un calendrier ICS
# ---------------------------------------------------------------------------
class _Redirection(urllib.request.HTTPRedirectHandler):
    """Lot 46 : l'adresse d'arrivee d'une redirection suit les memes regles que le lien lui-meme."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _adresse_permise(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_ouvreur = urllib.request.build_opener(_Redirection)


def _adresse_permise(url):
    """_url_ics, avec une erreur lisible dans « derniere erreur » du calendrier."""
    try:
        return _url_ics(url)
    except HTTPException as e:
        raise ValueError(e.detail)


def _telecharger(url):
    # Reverifie a chaque lecture : le nom peut designer une autre machine qu'au moment de l'ajout.
    _adresse_permise(url)
    req = urllib.request.Request(url, headers={"User-Agent": "MonHubPerso/1.0 (calendrier)",
                                               "Accept": "text/calendar, */*"})
    with _ouvreur.open(req, timeout=40) as r:
        data = r.read(TAILLE_MAX + 1)
    if len(data) > TAILLE_MAX:
        raise ValueError("calendrier trop volumineux")
    if b"BEGIN:VCALENDAR" not in data[:4096]:
        raise ValueError("ce lien ne renvoie pas un calendrier ICS (vérifie qu'il s'agit bien du lien .ics)")
    return data


def _local(dt):
    """datetime -> (date, heure) en heure de Paris ; date seule -> (date, None)."""
    if isinstance(dt, datetime.datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=FUSEAU)
        dt = dt.astimezone(FUSEAU)
        return dt.date(), dt.time().replace(second=0, microsecond=0)
    return dt, None


def _est_libre(ev):
    """Evenement qui ne prend pas le creneau : « Libre » ou « Travaille ailleurs » dans Outlook."""
    occupation = str(ev.get("X-MICROSOFT-CDO-BUSYSTATUS", "") or "").upper()
    return occupation in ("FREE", "WORKINGELSEWHERE") or (not occupation and str(ev.get("TRANSP", "") or "").upper() == "TRANSPARENT")


def occurrences_ics(data, aujourd_hui=None):
    """Occurrences (recurrences developpees) dans la fenetre : [dict(cle, titre, jour, heure, jour_fin, lieu, heure_fin, libre)]."""
    import icalendar
    import recurring_ical_events
    auj = aujourd_hui or datetime.date.today()
    debut = auj - datetime.timedelta(days=FENETRE_AVANT_J)
    fin = auj + datetime.timedelta(days=FENETRE_APRES_J)
    cal = icalendar.Calendar.from_ical(data)
    out = []
    for ev in recurring_ical_events.of(cal).between(debut, fin):
        if ev.name != "VEVENT" or str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        dts = ev.get("DTSTART")
        if dts is None:
            continue
        d0 = dts.dt
        dte = ev.get("DTEND")
        d1 = dte.dt if dte is not None else None
        jour, heure = _local(d0)
        if d1 is None and ev.get("DURATION") is not None:
            d1 = d0 + ev.get("DURATION").dt
        jour_fin = heure_fin = None
        if heure is None:
            # Journee entiere : DTEND est exclusif (lendemain du dernier jour).
            if isinstance(d1, datetime.date) and not isinstance(d1, datetime.datetime):
                dernier = d1 - datetime.timedelta(days=1)
                if dernier > jour:
                    jour_fin = dernier
        elif d1 is not None and _local(d1) > (jour, heure):
            j1, h1 = _local(d1)
            heure_fin = h1                    # 00:00 : fin a minuit
            if h1 == datetime.time(0, 0):
                j1 = j1 - datetime.timedelta(days=1)
            if j1 > jour:
                jour_fin = j1
        titre = " ".join(str(ev.get("SUMMARY", "") or "").split())[:200] or "(sans titre)"
        lieu = " ".join(str(ev.get("LOCATION", "") or "").split())[:200] or None
        uid = str(ev.get("UID", "") or titre)
        cle = hashlib.sha1(f"{uid}|{jour}|{heure}".encode()).hexdigest()[:16]
        out.append({"cle": cle, "titre": titre, "jour": jour, "heure": heure, "jour_fin": jour_fin, "lieu": lieu,
                    "heure_fin": heure_fin, "libre": _est_libre(ev)})
    # Une meme occurrence ne doit apparaitre qu'une fois.
    vues, uniques = set(), []
    for o in out:
        if o["cle"] not in vues:
            vues.add(o["cle"])
            uniques.append(o)
    return uniques


def synchroniser(cid):
    """Relit un calendrier ICS et remplace ses occurrences. Renvoie (ok, message)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT url_ics, nom FROM calendrier WHERE id=%s AND type='ics'", (cid,))
        r = cur.fetchone()
    if not r or not r[0]:
        return False, "Calendrier externe introuvable."
    try:
        occ = occurrences_ics(_telecharger(r[0]))
    except Exception as e:
        msg = str(e)[:300] or e.__class__.__name__
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("UPDATE calendrier SET derniere_erreur=%s WHERE id=%s", (msg, cid))
            conn.commit()
        print(f"Calendrier « {r[1]} » : synchronisation impossible :", msg)
        return False, msg
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM evenement_externe WHERE calendrier_id=%s", (cid,))
        for o in occ:
            cur.execute("INSERT INTO evenement_externe (calendrier_id, cle, titre, jour, heure, jour_fin, lieu, heure_fin, libre) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (cid, o["cle"], o["titre"], o["jour"], o["heure"], o["jour_fin"], o["lieu"], o["heure_fin"], o["libre"]))
        cur.execute("UPDATE calendrier SET derniere_synchro=now(), derniere_erreur=NULL, nb_evenements=%s "
                    "WHERE id=%s", (len(occ), cid))
        conn.commit()
    return True, f"{len(occ)} occurrence(s) importée(s)."


def synchroniser_tout():
    with _verrou:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM calendrier WHERE type='ics' AND url_ics IS NOT NULL")
            ids = [r[0] for r in cur.fetchall()]
        for cid in ids:
            synchroniser(cid)


def boucle():
    time.sleep(20)
    while True:
        try:
            synchroniser_tout()
        except Exception as e:
            print("Calendriers : erreur de synchronisation :", e)
        time.sleep(SYNCHRO_S)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/agenda/calendriers")
def calendriers_liste():
    return liste()


@router.post("/api/agenda/calendriers")
def calendriers_ajouter(payload: dict = Body(...)):
    typ = payload.get("type") if payload.get("type") in TYPES else "local"
    nom, couleur = _nom(payload.get("nom")), _couleur(payload.get("couleur"), "#9D8CFF")
    url = _url_ics(payload.get("url_ics")) if typ == "ics" else None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(max(ordre), 0) + 1 FROM calendrier")
        ordre = cur.fetchone()[0]
        cur.execute("INSERT INTO calendrier (nom, couleur, type, url_ics, ordre) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (nom, couleur, typ, url, ordre))
        cid = cur.fetchone()[0]
        conn.commit()
    info = None
    if typ == "ics":
        ok, info = synchroniser(cid)
    return {"id": cid, "synchro": info, "calendriers": liste()}


@router.patch("/api/agenda/calendriers/{cid}")
def calendriers_modifier(cid: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "nom" in payload:
        champs.append("nom=%s"); valeurs.append(_nom(payload["nom"]))
    if "couleur" in payload:
        champs.append("couleur=%s"); valeurs.append(_couleur(payload["couleur"]))
    if "rappels" in payload:
        champs.append("rappels=%s"); valeurs.append(bool(payload["rappels"]))
    nouveau_lien = None
    if payload.get("url_ics"):
        nouveau_lien = _url_ics(payload["url_ics"])
        champs.append("url_ics=%s"); valeurs.append(nouveau_lien)
    if not champs:
        raise HTTPException(400, "Rien à modifier.")
    with connexion() as conn, conn.cursor() as cur:
        if nouveau_lien:
            cur.execute("SELECT type FROM calendrier WHERE id=%s", (cid,))
            r = cur.fetchone()
            if not r or r[0] != "ics":
                raise HTTPException(400, "Seul un calendrier externe a un lien ICS.")
        cur.execute(f"UPDATE calendrier SET {', '.join(champs)} WHERE id=%s RETURNING id", valeurs + [cid])
        if not cur.fetchone():
            raise HTTPException(404, "Calendrier introuvable.")
        conn.commit()
    if nouveau_lien:
        synchroniser(cid)
    return {"calendriers": liste()}


@router.post("/api/agenda/calendriers/{cid}/synchroniser")
def calendriers_synchroniser(cid: int):
    ok, msg = synchroniser(cid)
    if not ok:
        raise HTTPException(502, "Synchronisation impossible : " + msg)
    return {"message": msg, "calendriers": liste()}


def _ids(cur, table, cid):
    cur.execute(f"SELECT id FROM {table} WHERE calendrier_id=%s ORDER BY id", (cid,))
    return [r[0] for r in cur.fetchall()]


@router.delete("/api/agenda/calendriers/{cid}")
def calendriers_supprimer(cid: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT type, nom, (SELECT count(*) FROM evenement WHERE calendrier_id=%s), "
                    "(SELECT count(*) FROM calendrier WHERE type='local') FROM calendrier WHERE id=%s", (cid, cid))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Calendrier introuvable.")
        typ, nom, n_ev, n_locaux = r
        if typ == "local" and n_ev:
            raise HTTPException(409, f"« {nom} » contient {n_ev} événement(s) : déplace-les vers un autre "
                                     "calendrier ou supprime-les d'abord.")
        if typ == "local" and n_locaux <= 1:
            raise HTTPException(409, "Il faut garder au moins un calendrier du hub.")
        # Les periodes de silence et les occurrences ICS partent avec le calendrier (ON DELETE CASCADE).
        corbeille.mettre(cur, "agenda", f"Calendrier « {nom} »",
                         [("calendrier", [cid]), ("calendrier_silence", _ids(cur, "calendrier_silence", cid)),
                          ("evenement_externe", _ids(cur, "evenement_externe", cid))],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM calendrier WHERE id=%s", (cid,))
        conn.commit()
    return {"ok": True, "calendriers": liste()}
