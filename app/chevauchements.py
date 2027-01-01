"""chevauchements.py — Deux evenements sur le meme creneau (lot 72, demande par l'utilisateur).

Tous les calendriers sont compares, sur les 7 prochains jours, avec l'heure de fin gardee depuis ce lot. L'alerte
passe par alertes.py : une par jour concerne, notifiee une seule fois, et elle disparait quand le creneau se libere.

Ne comptent pas : une journee entiere ou plus (vacances, astreinte), un evenement marque « libre » ou annule dans Outlook, le meme evenement
present dans deux calendriers, une seance d'entrainement tant que le sport est suspendu.
Fin inconnue : la duree ecrite dans le titre, sinon une heure ; elle est alors annoncee « fin supposee ».

« C'est normal » (chevauchement_normal) fait taire un chevauchement, ou toujours ces deux titres-la.

Routes :
  GET    /api/agenda/conflits           {conflits, normaux}
  POST   /api/agenda/conflits/normal    {cle, toujours}
  DELETE /api/agenda/conflits/normal    tout surveiller de nouveau (corbeille)
"""
import datetime
import hashlib
import re

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import agenda
import corbeille
import navi
import navi_pause
import nutrition

router = APIRouter()

HORIZON_J = 7
_RE_ANNULE = re.compile(r"^\s*(?:annule|annulee|canceled|cancelled)\s*:")
_SEANCES = ("swim", "bike", "run")


def _instant(jour, heure):
    return datetime.datetime.combine(datetime.date.fromisoformat(jour), datetime.time(*map(int, heure.split(":"))))


def bornes(e):
    """-> (debut, fin, fin supposee ?), ou None si l'evenement ne prend pas un creneau precis."""
    if not e.get("heure"):
        return None
    debut = _instant(e.get("debut") or e["jour"], e["heure"])
    if e.get("heure_fin"):
        fin = _instant(e.get("fin") or e.get("debut") or e["jour"], e["heure_fin"])
        if fin <= debut or e["heure_fin"] == "00:00":
            fin += datetime.timedelta(days=1)
        return (debut, fin, False) if fin - debut < datetime.timedelta(days=1) else None
    if e.get("fin"):                    # plusieurs jours sans heure de fin : on ne devine pas
        return None
    return debut, debut + datetime.timedelta(minutes=nutrition.duree_titre(e.get("titre")) or nutrition.DUREE_DEFAUT_MIN), True


def _titre(e):
    return " ".join(navi._sans_accents(e.get("titre") or "").split())


def _creneaux(premier, dernier):
    """[(debut, fin, supposee, evenement)] qui prennent un creneau entre ces deux jours, dans l'ordre."""
    suspendu, vus, out = navi_pause.sport_suspendu(), set(), []
    veille = premier - datetime.timedelta(days=1)                # un evenement de la veille peut finir apres minuit
    for a, m in sorted({(j.year, j.month) for j in (veille, premier, dernier)}):
        for e in agenda.agenda_mois(a, m):
            b = bornes(e)
            if not b or e.get("libre") or _RE_ANNULE.match(_titre(e)):
                continue
            if suspendu and _titre(e) in _SEANCES and "sport" in navi._sans_accents(e.get("calendrier") or ""):
                continue
            if (e["id"], b[0]) in vus or b[1] <= datetime.datetime.combine(premier, datetime.time()) or b[0].date() > dernier:
                continue
            vus.add((e["id"], b[0]))
            out.append(b + (e,))
    return sorted(out, key=lambda x: (x[0], x[1], str(x[3]["id"])))


def _sha(texte):
    return hashlib.sha1(texte.encode()).hexdigest()[:12]


def _cles(a, b):
    """-> (cle de ce chevauchement precis, cle des deux titres). La premiere change si l'un des deux est deplace."""
    return (_sha("|".join(sorted(f"{x[3]['id']}@{x[0]}" for x in (a, b)))),
            "t" + _sha("|".join(sorted(_titre(x[3]) for x in (a, b)))))


def _dit(x):
    debut, fin, supposee, e = x
    return {"titre": e["titre"], "calendrier": e.get("calendrier") or "", "calendrier_id": e.get("calendrier_id"),
            "externe": bool(e.get("externe")), "debut": debut.strftime("%H:%M"), "fin": fin.strftime("%H:%M"), "fin_supposee": supposee}


def trouver(premier=None, jours=HORIZON_J, maintenant=None):
    """[{cle, cle_titres, jour, a, b}] : les paires d'evenements qui se chevauchent, sans celles jugees normales."""
    maintenant = maintenant or datetime.datetime.now(navi.FUSEAU).replace(tzinfo=None)
    premier = premier or maintenant.date()
    normaux = {c for (c,) in navi._requete("SELECT cle FROM chevauchement_normal")}
    l, out = _creneaux(premier, premier + datetime.timedelta(days=jours)), []
    for i, a in enumerate(l):
        for b in l[i + 1:]:
            if b[0] >= a[1]:
                break
            if min(a[1], b[1]) <= maintenant or (_titre(a[3]) == _titre(b[3]) and a[0] == b[0]):
                continue                                          # deja passe, ou le meme evenement deux fois
            cle, titres = _cles(a, b)
            if cle not in normaux and titres not in normaux:
                out.append({"cle": cle, "cle_titres": titres, "jour": max(b[0].date(), premier).isoformat(), "a": _dit(a), "b": _dit(b)})
    return out


def sur_le_creneau(debut, fin, sauf=None):
    """Ce qui occupe deja ce creneau, pour les outils de Navi : le calendrier et l'heure, jamais le titre
    (il peut venir de l'exterieur). sauf : id de l'evenement qu'elle deplace."""
    return [f"{e.get('calendrier') or 'agenda'} {a.strftime('%H:%M')}-{b.strftime('%H:%M')}"
            for a, b, _, e in _creneaux(debut.date(), fin.date()) if a < fin and debut < b and e["id"] != sauf]


def phrase(x):
    return f"« {x['titre']} » ({x['calendrier']}, {x['debut']}-{x['fin']}{', fin supposée' if x['fin_supposee'] else ''})"


def conditions_alertes():
    """Une alerte par jour. Sa cle liste les paires : une nouvelle est notifiee, mais pas une paire en moins."""
    par_jour = {}
    for c in trouver():
        par_jour.setdefault(c["jour"], []).append(c)
    actives = [c for (c,) in navi._requete("SELECT cle FROM alerte WHERE resolue_le IS NULL AND cle LIKE 'agenda:conflit:%%'")]
    out = []
    for jour, l in sorted(par_jour.items()):
        debut, paires = f"agenda:conflit:{jour}:", {c["cle"] for c in l}
        cle = next((k for k in actives if k.startswith(debut) and paires <= set(k[len(debut):].split("."))), None)
        n = len(l)
        quand = navi._jour(datetime.date.fromisoformat(jour))
        out.append({"cle": cle or debut + ".".join(sorted(paires)), "niveau": "attention", "module": "agenda",
                    "titre": f"{quand} : {'deux événements' if n == 1 else f'{n} fois deux événements'} sur le même créneau",
                    "detail": " ; ".join(phrase(c["a"]) + " et " + phrase(c["b"]) for c in l[:4])
                              + (f" ; et {n - 4} de plus" if n > 4 else "")
                              + ". Déplace l'un des deux, ou touche « C'est normal » dans Agenda."})
    return out


def _etat():
    return {"conflits": trouver(), "normaux": navi._requete("SELECT count(*) FROM chevauchement_normal")[0][0]}


@router.get("/api/agenda/conflits")
def conflits_liste():
    return _etat()


def _alertes_a_jour():
    try:
        import alertes
        alertes.verifier()
    except Exception as e:
        print("Chevauchements : alertes non mises à jour :", e)


@router.post("/api/agenda/conflits/normal")
def conflits_normal(payload: dict = Body(...)):
    c = next((c for c in trouver() if c["cle"] == payload.get("cle")), None)
    if not c:
        raise HTTPException(404, "Ce chevauchement n'existe plus.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO chevauchement_normal (cle, libelle) VALUES (%s,%s) ON CONFLICT (cle) DO NOTHING",
                    (c["cle_titres"] if payload.get("toujours") is True else c["cle"], f"{c['a']['titre']} / {c['b']['titre']}"[:300]))
        conn.commit()
    _alertes_a_jour()
    return _etat()


@router.delete("/api/agenda/conflits/normal")
def conflits_oublier(request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT cle FROM chevauchement_normal")
        cles = [c for (c,) in cur.fetchall()]
        if cles:
            corbeille.mettre(cur, "agenda", f"Chevauchements jugés normaux ({len(cles)})", [("chevauchement_normal", cles, "cle")],
                             acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM chevauchement_normal WHERE cle = ANY(%s)", (cles,))
            conn.commit()
    _alertes_a_jour()
    return _etat()
