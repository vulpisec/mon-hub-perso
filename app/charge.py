"""charge.py — Garde-fou de charge, avec le ressenti (lot 61) : prevenir quand la charge monte trop vite.

Deux charges, jamais melangees, chacune comparee a elle-meme : les 7 derniers jours contre la moyenne par
semaine des 4 semaines d'avant.
  - la charge du hub (frequence cardiaque, forfait en natation), trajets compris ;
  - la charge ressentie (effort x minutes, methode de Foster), hors trajets : l'utilisateur ne les note pas. Une seance
    non notee compte a l'effort moyen de sa periode, et il faut au moins 70 % des minutes notees.
Le ressenti compte aussi autrement : si ses reperes sont mauvais (ressenti.signaux : seance plus dure que
d'habitude, forme basse plusieurs fois de suite), le seuil d'alerte baisse.

Ce module previent et rien d'autre : il ne change ni la charge, ni la forme, ni le plan. Sans assez de recul
(3 semaines sur les 4), il le dit au lieu de se prononcer. Seuils dans la page (cle « garde_fou_charge »).
Sport suspendu ou Navi en pause : pas d'alerte ; la page reste lisible.

Routes :
  GET /api/charge            etat du garde-fou et reglages
  PUT /api/charge/reglages   {alerte, hausse_pct, hausse_ressenti_pct}
"""
import datetime
import json

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import debrief
import navi
import navi_pause
import rappels
import ressenti
import sport_fit

router = APIRouter()

CLE_REGLAGE = "garde_fou_charge"             # pas « sport_… » : ces cles-la sont lues comme des nombres
# cle -> (depart, minimum, maximum)
NOMBRES = {"hausse_pct": (30, 10, 100), "hausse_ressenti_pct": (15, 5, 100)}
SEMAINES_AVANT, SEMAINES_MIN = 4, 3
NOTEES_MIN = 0.7                             # part des minutes notees, sur chaque periode
# En dessous, une grosse hausse en % ne veut rien dire (reprise apres du repos) : environ une heure facile.
PLANCHER = {"hub": 100, "ressentie": 200}
NOMS = {"hub": "charge", "ressentie": "charge ressentie"}
NOMS_EN = {"hub": "training load", "ressentie": "felt load"}


def lire_reglages():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
    try:
        lu = json.loads(r[0][0]) if r else {}
    except (TypeError, ValueError):
        lu = {}
    lu = lu if isinstance(lu, dict) else {}
    return dict({"alerte": lu.get("alerte") is not False},
                **{k: rappels._entier(lu.get(k), *v) for k, v in NOMBRES.items()})


# ---------------------------------------------------------------------------
# Les deux comparaisons
# ---------------------------------------------------------------------------
def _minutes(s):
    return (s["r"].get("duree_mouvement_s") or 0) / 60


def _periodes(seances, jour):
    """(seances des 7 derniers jours, {rang de la semaine d'avant: seances})"""
    recentes, avant = [], {}
    for s in seances:
        n = (jour - s["jour"]).days
        if 0 <= n < 7:
            recentes.append(s)
        elif 7 <= n < 7 * (SEMAINES_AVANT + 1):
            avant.setdefault(n // 7, []).append(s)
    return recentes, avant


def _ressentie(seances):
    """Charge ressentie d'une periode, seances non notees a l'effort moyen ; None s'il y a trop peu de notes."""
    minutes = sum(_minutes(s) for s in seances)
    notees = sum(_minutes(s) for s in seances if s["effort"])
    if not minutes or notees / minutes < NOTEES_MIN:
        return None
    return sum(s["effort"] * _minutes(s) for s in seances if s["effort"]) / notees * minutes


def _comparer(cle, recent, moyenne, seuil):
    pct = round((recent / moyenne - 1) * 100)
    return {"cle": cle, "recent": round(recent), "moyenne": round(moyenne), "pct": pct,
            "depasse": pct >= seuil and recent >= PLANCHER[cle], "manque": None}


def _manque(cle, texte):
    return {"cle": cle, "recent": None, "moyenne": None, "pct": None, "depasse": False, "manque": texte}


def _hub(seances, jour, seuil, bornes):
    if not bornes:
        return _manque("hub", "FC max pas encore réglée (Sport, réglages)")
    recentes, avant = _periodes(seances, jour)
    sommes = [sum(s["charge"] or 0 for s in l) for l in avant.values()]
    if sum(1 for x in sommes if x) < SEMAINES_MIN:
        return _manque("hub", f"moins de {SEMAINES_MIN} semaines d'entraînement sur les {SEMAINES_AVANT} d'avant : "
                              "à la reprise, monte doucement, je ne peux pas comparer")
    return _comparer("hub", sum(s["charge"] or 0 for s in recentes), sum(sommes) / SEMAINES_AVANT, seuil)


def _notes(seances, jour, seuil):
    recentes, avant = _periodes([s for s in seances if not s["trajet"]], jour)
    toutes = [s for l in avant.values() for s in l]
    if sum(1 for l in avant.values() if any(s["effort"] for s in l)) < SEMAINES_MIN or _ressentie(toutes) is None:
        return _manque("ressentie", f"pas encore assez de notes d'effort (il en faut sur {SEMAINES_MIN} des {SEMAINES_AVANT} "
                                    f"semaines d'avant, et pour {round(NOTEES_MIN * 100)} % du temps)")
    r = _ressentie(recentes) if recentes else 0
    if r is None:
        return _manque("ressentie", "trop de séances non notées ces 7 derniers jours")
    return _comparer("ressentie", r, _ressentie(toutes) / SEMAINES_AVANT, seuil)


def etat(jour=None):
    """-> {alerte, titre, texte, en, seuil, abaisse, signes, comparaisons}. Tout est calcule ici, rien n'est ecrit."""
    jour = jour or navi._aujourd_hui()
    reg = lire_reglages()
    debut = jour - datetime.timedelta(days=ressenti.SIGNAL_J + ressenti.HABITUDE_J)
    seances = [s for s in ressenti._seances(datetime.datetime.combine(debut, datetime.time(), tzinfo=navi.FUSEAU))
               if s["jour"] <= jour]
    signes = [s for s in ressenti.signaux(jour, seances) if not s["bon"]]
    seuil = min(reg["hausse_pct"], reg["hausse_ressenti_pct"]) if signes else reg["hausse_pct"]
    with connexion() as conn, conn.cursor() as cur:
        bornes, _ = sport_fit._bornes_fc(sport_fit._parametres(cur))
    comparaisons = [_hub(seances, jour, seuil, bornes), _notes(seances, jour, seuil)]
    hautes = [c for c in comparaisons if c["depasse"]]
    out = {"jour": jour.isoformat(), "alerte": bool(hautes), "seuil": seuil, "abaisse": seuil < reg["hausse_pct"],
           "signes": [s["fr"] for s in signes], "comparaisons": comparaisons, "titre": None, "en": None}
    if hautes:
        haut = max(hautes, key=lambda c: c["pct"])
        nom = NOMS[haut["cle"]]
        out["titre"] = f"{nom[0].upper()}{nom[1:]} en hausse de {haut['pct']} % sur 7 jours"
        out["en"] = (f"{NOMS_EN[haut['cle']]} up {haut['pct']} % over 7 days ({haut['recent']} vs {haut['moyenne']} per week "
                     f"over the 4 weeks before; alert from {seuil} %" + (", lowered because of how sessions felt" if out["abaisse"] else "") + ")")
    out["texte"] = _texte(out)
    return out


def _texte(e):
    bouts = []
    for c in e["comparaisons"]:
        nom = NOMS[c["cle"]]
        bouts.append(f"{nom} : non comparée, {c['manque']}" if c["manque"] else
                     f"{nom} : {c['recent']} sur 7 jours, {c['moyenne']} par semaine avant ({c['pct']:+d} %)")
    bouts.append(f"seuil d'alerte : {e['seuil']} %" + (", abaissé à cause du ressenti" if e["abaisse"] else ""))
    return " ; ".join(bouts + e["signes"])


# ---------------------------------------------------------------------------
# Alerte (alertes.py) : une notification par semaine au plus
# ---------------------------------------------------------------------------
def conditions_alertes():
    if not lire_reglages()["alerte"] or navi_pause.en_pause() or navi_pause.sport_suspendu():
        return []
    jour = navi._aujourd_hui()
    e = etat(jour)
    if not e["alerte"]:
        return []
    cle = f"sport:charge:{debrief._lundi(jour).isoformat()}"
    # Redescendue puis remontee dans la semaine : montree, sans notifier une deuxieme fois.
    deja = navi._requete("SELECT 1 FROM alerte WHERE cle=%s AND resolue_le IS NOT NULL LIMIT 1", (cle,))
    hautes = [f"{NOMS[c['cle']]} de {c['recent']}, contre {c['moyenne']} par semaine d'habitude" for c in e["comparaisons"] if c["depasse"]]
    detail = " ; ".join(hautes)
    return [{"cle": cle, "niveau": "info" if deja else "attention", "module": "sport", "titre": e["titre"],
             "detail": detail[0].upper() + detail[1:] + "." + "".join(f" {s[0].upper()}{s[1:]}." for s in e["signes"][:2])
             + " Ton plan ne change pas : à toi de voir s'il faut alléger."}]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.get("/api/charge")
def charge_etat():
    return dict(etat(), reglages=lire_reglages(), bornes={k: [mini, maxi] for k, (_, mini, maxi) in NOMBRES.items()},
                muette=navi_pause.en_pause() or navi_pause.sport_suspendu())


@router.put("/api/charge/reglages")
def charge_regler(payload: dict = Body(...)):
    r = lire_reglages()
    if "alerte" in payload:
        r["alerte"] = payload["alerte"] is True
    for k, (_, mini, maxi) in NOMBRES.items():
        if k in payload:
            v = payload[k]
            if not isinstance(v, int) or isinstance(v, bool) or not mini <= v <= maxi:
                raise HTTPException(400, f"Valeur refusée : un nombre entier de {mini} à {maxi}.")
            r[k] = v
    debrief._ecrire_reglage(CLE_REGLAGE, json.dumps(r))
    return {"reglages": lire_reglages()}
