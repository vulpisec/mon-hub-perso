"""objectifs.py — Evenements sportifs a preparer (lot 61) : compte a rebours et semaines jusqu'au jour J.

Les evenements sont saisis par l'utilisateur (competition, test, voyage...), autant qu'il veut ; aucun n'est ecrit dans
le code. Le tableau « Échéances » de sa note Sport/calendrier.md sert a lui en proposer : il les ajoute d'un clic.

Chaque semaine, des 4 dernieres jusqu'au dernier evenement :
  - son type (travail, allegee, affutage, repos) : celui que l'utilisateur choisit ici, sinon celui du titre de la semaine
    dans sa note. Le hub n'en invente pas ;
  - le prevu, lu dans sa note (plan_sport.py), et le realise, lu dans les seances .fit : natation, course et velo,
    hors trajets. Calisthenie et escalade n'ont pas de fichier : seules les cases cochees de la note comptent.
Rien ici ne change le plan. Un type choisi remplace seulement le cycle de 4 semaines du hub (debrief._cycle).

Routes :
  GET    /api/objectifs                    evenements, echeances de la note, semaines
  POST   /api/objectifs                    {nom, type, jour, jour_fin, principal, prepa_debut, lieu, details}
  PATCH  /api/objectifs/{id}               les memes champs, seulement ceux a changer
  DELETE /api/objectifs/{id}               corbeille
  PUT    /api/objectifs/semaines/{lundi}   {type} ; vide : comme dans la note
"""
import datetime

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import corbeille
import debrief
import navi
import navi_pause
import plan_sport
import sport_fit

router = APIRouter()

TYPES = {"competition": "Compétition", "test": "Test", "voyage": "Voyage", "autre": "Autre"}
TYPES_SEMAINE = {"travail": "Travail", "allegee": "Allégée", "affutage": "Affûtage", "repos": "Repos"}
LONGUEURS = {"nom": 120, "lieu": 120, "details": 300}
SEMAINES_PASSEES, SEMAINES_AVANCE, SEMAINES_MAX = 4, 3, 40
SEPT = datetime.timedelta(days=7)


# ---------------------------------------------------------------------------
# Evenements
# ---------------------------------------------------------------------------
_COLS = "id, nom, type, jour, jour_fin, principal, prepa_debut, lieu, details"


def _evenements():
    return [dict(zip(_COLS.split(", "), r)) for r in navi._requete(f"SELECT {_COLS} FROM objectif_sport ORDER BY jour, id")]


def _fin(e):
    return e["jour_fin"] or e["jour"]


def _json(e, auj):
    out = {k: v.isoformat() if isinstance(v, datetime.date) else v for k, v in e.items()}
    jours = (e["jour"] - auj).days
    out.update(jours=jours, etat="passe" if _fin(e) < auj else "en_cours" if jours <= 0 else "a_venir", preparation=None)
    if e["prepa_debut"] and out["etat"] == "a_venir" and e["prepa_debut"] <= auj:
        total = (e["jour"] - e["prepa_debut"]).days
        fait = (auj - e["prepa_debut"]).days
        out["preparation"] = {"semaine": fait // 7 + 1, "semaines": -(-total // 7), "pct": round(fait / total * 100)}
    return out


def _date(valeur, nom):
    if valeur in (None, ""):
        return None
    try:
        d = datetime.date.fromisoformat(str(valeur))
    except ValueError:
        raise HTTPException(400, f"{nom} : date invalide.")
    if not 2000 <= d.year <= 2100:
        raise HTTPException(400, f"{nom} : année invalide.")
    return d


def _lire(payload, actuel=None):
    """Champs recus, ajoutes a l'evenement actuel, puis controles ensemble."""
    e = dict(actuel or {"nom": "", "type": "competition", "jour": None, "jour_fin": None, "principal": False,
                        "prepa_debut": None, "lieu": "", "details": ""})
    for k, maxi in LONGUEURS.items():
        if k in payload:
            e[k] = " ".join(str(payload[k] or "").split())
            if len(e[k]) > maxi:
                raise HTTPException(400, f"Texte trop long ({maxi} caractères au plus).")
    for k, nom in (("jour", "Date"), ("jour_fin", "Date de fin"), ("prepa_debut", "Début de la préparation")):
        if k in payload:
            e[k] = _date(payload[k], nom)
    if "principal" in payload:
        e["principal"] = payload["principal"] is True
    if "type" in payload:
        e["type"] = payload["type"]
    if not isinstance(e["type"], str) or e["type"] not in TYPES:
        raise HTTPException(400, "Type d'événement inconnu.")
    if not e["nom"]:
        raise HTTPException(400, "Donne un nom à l'événement.")
    if not e["jour"]:
        raise HTTPException(400, "Donne la date de l'événement.")
    if e["jour_fin"] == e["jour"]:
        e["jour_fin"] = None
    if e["jour_fin"] and e["jour_fin"] < e["jour"]:
        raise HTTPException(400, "La date de fin est avant le début.")
    if e["prepa_debut"] and e["prepa_debut"] >= e["jour"]:
        raise HTTPException(400, "La préparation doit commencer avant l'événement.")
    return e


def _suggestions(evenements, auj):
    """Echeances de la note, a venir et pas deja la (meme jour de debut)."""
    pris = {e["jour"] for e in evenements}
    return [{"nom": x["nom"], "details": x["details"], "jour": x["jour"].isoformat(),
             "jour_fin": x["jour_fin"].isoformat() if x["jour_fin"] else None,
             "type": "voyage" if x["jour_fin"] else "test" if "test" in navi._sans_accents(x["nom"]).lower().split() else "competition"}
            for x in plan_sport.echeances() if (x["jour_fin"] or x["jour"]) >= auj and x["jour"] not in pris]


# ---------------------------------------------------------------------------
# Semaines : type, prevu, realise
# ---------------------------------------------------------------------------
def _prevu(jours, fiches):
    """Seances de la note pour une semaine. Natation, course et velo hors trajets ; le reste a part."""
    out = {"seances": 0, "minutes": 0, "sans_duree": 0, "autres": 0, "autres_cochees": 0}
    for s in (s for l in jours for s in l):
        if s["trajet"]:
            continue
        if s["sport"] not in debrief.QUOTA:
            out["autres"] += 1
            out["autres_cochees"] += s["case"] == "☑"
            continue
        if not s["minutes"] and s["fiche"] and s["fiche"] not in fiches:
            fiches[s["fiche"]] = plan_sport.minutes(s)            # une fiche sert souvent : lue une fois
        m = s["minutes"] or fiches.get(s["fiche"])
        out["seances"] += 1
        out["minutes"] += m or 0
        out["sans_duree"] += not m
    return out


def _fait(seances, bornes):
    l = [s for s in seances if s["sport"] in debrief.QUOTA and not debrief.est_trajet(s)]
    return {"seances": len(l), "minutes": round(sum((s["r"].get("duree_mouvement_s") or 0) for s in l) / 60),
            "charge": round(sum(sport_fit.charge_seance(s["sport"], s["r"], bornes, s["type"]) or 0 for s in seances)) if bornes else None}


def semaines(auj=None, evenements=None):
    auj = auj or navi._aujourd_hui()
    evenements = _evenements() if evenements is None else evenements
    cette = debrief._lundi(auj)
    debut = cette - SEMAINES_PASSEES * SEPT
    dernier = max([cette + SEMAINES_AVANCE * SEPT] + [debrief._lundi(_fin(e)) for e in evenements])
    dernier = min(dernier, cette + SEMAINES_MAX * SEPT)
    choisis = dict(navi._requete("SELECT lundi, type FROM semaine_sport WHERE lundi BETWEEN %s AND %s AND type IS NOT NULL", (debut, dernier)))
    lu = plan_sport.lire(debut, dernier + datetime.timedelta(days=6), tout=True) or {"jours": {}, "types": {}}
    faites = debrief._seances(debut, auj)
    with connexion() as conn, conn.cursor() as cur:
        bornes, _ = sport_fit._bornes_fc(sport_fit._parametres(cur))
    but = next((e for e in evenements if e["principal"] and _fin(e) >= auj), None)
    fiches, out, lundi = {}, [], debut
    while lundi <= dernier:
        dimanche = lundi + datetime.timedelta(days=6)
        jours = [l for j, l in lu["jours"].items() if lundi <= j <= dimanche]
        out.append({"lundi": lundi.isoformat(), "en_cours": lundi == cette, "passee": lundi < cette,
                    "avant": (debrief._lundi(but["jour"]) - lundi).days // 7 if but and lundi <= but["jour"] else None,
                    "type": choisis.get(lundi) or lu["types"].get(lundi), "type_choisi": choisis.get(lundi), "type_note": lu["types"].get(lundi),
                    "evenements": [e["id"] for e in evenements if e["jour"] <= dimanche and _fin(e) >= lundi],
                    "prevu": _prevu(jours, fiches) if jours else None,
                    "fait": _fait([s for s in faites if lundi <= s["jour"] <= dimanche], bornes) if lundi <= cette else None})
        lundi += SEPT
    return out


# ---------------------------------------------------------------------------
# Pour Navi (outil sport)
# ---------------------------------------------------------------------------
def lignes_navi(auj):
    """Les evenements a venir, et la semaine en cours si l'utilisateur ou sa note lui donne un type."""
    out = []
    for e in _evenements():
        if _fin(e) < auj or len(out) == 6:
            continue
        n = (e["jour"] - auj).days
        out.append(f"{e['nom']} ({TYPES[e['type']].lower()}{', objectif principal' if e['principal'] else ''}) : "
                   + (f"{navi._jour(e['jour'])}, dans {n} jour{'s' if n > 1 else ''}" if n > 0 else "aujourd'hui" if n == 0 else "en cours")
                   + (f", jusqu'au {navi._jour(e['jour_fin'])}" if e["jour_fin"] else "") + (f" ; {e['details']}" if e["details"] else ""))
    if not out:
        return "aucun événement saisi par l'utilisateur (page Objectifs)"
    lundi = debrief._lundi(auj)
    lu = plan_sport.lire(lundi, lundi + datetime.timedelta(days=6)) or {"types": {}}
    t = debrief._type_choisi(lundi) or lu["types"].get(lundi)
    return out + ([f"semaine en cours : {TYPES_SEMAINE[t].lower()}"] if t else [])


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.get("/api/objectifs")
def objectifs_liste():
    auj, l = navi._aujourd_hui(), _evenements()
    n = plan_sport.note()
    return {"evenements": [_json(e, auj) for e in l], "suggestions": _suggestions(l, auj), "semaines": semaines(auj, l),
            "types": TYPES, "types_semaine": TYPES_SEMAINE, "note": n[0] if n else None, "suspendu": navi_pause.sport_suspendu()}


@router.post("/api/objectifs")
def objectifs_ajouter(payload: dict = Body(...)):
    e = _lire(payload)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO objectif_sport ({', '.join(e)}) VALUES ({', '.join(['%s'] * len(e))}) RETURNING id", list(e.values()))
        eid = cur.fetchone()[0]
        conn.commit()
    return {"id": eid}


@router.patch("/api/objectifs/{objectif_id}")
def objectifs_modifier(objectif_id: int, payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM objectif_sport WHERE id=%s FOR UPDATE", (objectif_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Événement introuvable.")
        actuel = dict(zip(_COLS.split(", "), r))
        actuel.pop("id")
        e = _lire(payload, actuel)
        cur.execute(f"UPDATE objectif_sport SET {', '.join(k + '=%s' for k in e)} WHERE id=%s", list(e.values()) + [objectif_id])
        conn.commit()
    return {"ok": True}


@router.delete("/api/objectifs/{objectif_id}")
def objectifs_supprimer(objectif_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM objectif_sport WHERE id=%s", (objectif_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Événement introuvable.")
        corbeille.mettre(cur, "sport", f"Événement « {r[0]} »", [("objectif_sport", [objectif_id])], acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM objectif_sport WHERE id=%s", (objectif_id,))
        conn.commit()
    return {"ok": True}


@router.put("/api/objectifs/semaines/{lundi}")
def objectifs_semaine(lundi: datetime.date, payload: dict = Body(...)):
    t = payload.get("type") or None
    if lundi.weekday() != 0:
        raise HTTPException(400, "Une semaine commence un lundi.")
    if t is not None and (not isinstance(t, str) or t not in TYPES_SEMAINE):
        raise HTTPException(400, "Type de semaine inconnu.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO semaine_sport (lundi, type) VALUES (%s,%s) ON CONFLICT (lundi) DO UPDATE SET type=EXCLUDED.type", (lundi, t))
        conn.commit()
    return {"ok": True}
