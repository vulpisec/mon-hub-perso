"""ressenti.py — Ressenti apres chaque seance (lot 60) : effort (1 a 10) et forme juste apres (1 a 5).

Les deux notes viennent de l'utilisateur, jamais d'un calcul ni de Navi. Elles sont enregistrees avec la seance
(PATCH /api/sport/seances/{id}, sport_fit.py). Ce module fait le reste :
  - les seances a noter (2 derniers jours, hors trajets, une fois finies) ;
  - la notification « Comment c'etait ? », une seule fois par seance ;
  - les reperes, calcules ici et pas par Navi : seance plus dure que d'habitude pour une charge comparable,
    seance facile ressentie dure, forme basse (ou bonne) plusieurs seances de suite.

Charge ressentie = effort x minutes (methode de Foster). Elle ne se melange jamais a la charge du hub
(frequence cardiaque), qui sert a la forme et aux garde-fous : ces calculs-la ne changent pas.
Les seuils se reglent dans la page (cle de reglage « ressenti », pas « sport_… » : ces cles-la sont lues
comme des nombres).

Routes :
  GET /api/ressenti            seances a noter, reperes, semaines, reglages
  GET /api/ressenti/a-noter    seulement les seances a noter (accueil, telephone)
  PUT /api/ressenti/reglages   {notification, delai_min, ecart_pct, effort_facile_max, forme_basse, suite}
"""
import datetime
import json
import statistics
import time

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import alertes
import debrief
import navi
import navi_pause
import rappels
import sport_fit

router = APIRouter()

CLE_REGLAGE = "ressenti"
# cle -> (depart, minimum, maximum)
NOMBRES = {"delai_min": (20, 0, 180), "ecart_pct": (25, 10, 100), "effort_facile_max": (4, 2, 9),
           "forme_basse": (2, 1, 3), "suite": (3, 2, 6)}
A_NOTER = datetime.timedelta(hours=48)       # au-dela, on ne se souvient plus assez bien
NOTIF_MAX = datetime.timedelta(hours=12)     # seance finie depuis plus longtemps (import tardif) : pas de notification
HABITUDE_J, HABITUDE_MIN = 42, 4             # comparaison aux seances du meme sport : 42 jours, 4 seances notees au moins
SIGNAL_J = 7                                 # un repere plus vieux n'est plus donne
SEMAINES = 8
TYPES_FACILES = ("endurance", "récup", "technique")


def _maintenant():
    return datetime.datetime.now(navi.FUSEAU)


# ---------------------------------------------------------------------------
# Reglages
# ---------------------------------------------------------------------------
def lire_reglages():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
    try:
        lu = json.loads(r[0][0]) if r else {}
    except (TypeError, ValueError):
        lu = {}
    lu = lu if isinstance(lu, dict) else {}
    out = {"notification": lu.get("notification") is not False}
    for k, (depart, mini, maxi) in NOMBRES.items():
        out[k] = rappels._entier(lu.get(k), depart, mini, maxi)
    return out


# ---------------------------------------------------------------------------
# Lecture des seances
# ---------------------------------------------------------------------------
def _seances(depuis):
    """Seances depuis cet instant, de la plus ancienne a la plus recente (sans les courbes ni le reste du resume)."""
    with connexion() as conn, conn.cursor() as cur:
        bornes, _ = sport_fit._bornes_fc(sport_fit._parametres(cur))
        cur.execute("""SELECT id, sport, debut, type_seance, ressenti_effort, ressenti_forme, ressenti_le,
                              jsonb_build_object('duree_mouvement_s', resume->'duree_mouvement_s',
                                  'duree_chrono_s', resume->'duree_chrono_s', 'duree_totale_s', resume->'duree_totale_s',
                                  'distance_m', resume->'distance_m', 'hist_fc', resume->'hist_fc')
                       FROM fit_seance WHERE debut >= %s ORDER BY debut, id""", (depuis,))
        lignes = cur.fetchall()
    out = []
    for sid, sport, debut, typ, effort, forme, le, r in lignes:
        s = {"id": sid, "sport": sport, "debut": debut.astimezone(navi.FUSEAU), "type": typ, "r": r, "effort": effort,
             "forme": forme, "repondu": le is not None}
        s["jour"] = s["debut"].date()
        # Duree totale d'abord : une seance avec des pauses finit plus tard que son temps en mouvement.
        s["fin"] = s["debut"] + datetime.timedelta(seconds=r.get("duree_totale_s") or r.get("duree_chrono_s")
                                                    or r.get("duree_mouvement_s") or 0)
        s["trajet"] = debrief.est_trajet(s)
        s["ressentie"] = sport_fit.charge_ressentie(effort, r)
        s["charge"] = sport_fit.charge_seance(sport, r, bornes, typ)
        out.append(s)
    return out


def _decrire(s):
    km = (s["r"].get("distance_m") or 0) / 1000
    return " · ".join(x for x in (sport_fit.LIBELLES_SPORT.get(s["sport"], s["sport"]),
                                  f"{km:.1f} km".replace(".", ",") if km else "",
                                  navi._hm(s["r"].get("duree_mouvement_s"))) if x)


def a_noter(maintenant=None):
    """Seances finies depuis moins de 48 h, sans reponse, hors trajets ; la plus recente d'abord."""
    maintenant = maintenant or _maintenant()
    return [s for s in reversed(_seances(maintenant - A_NOTER))
            if not s["repondu"] and not s["trajet"] and s["fin"] <= maintenant]


def _a_noter_json(maintenant=None):
    return [{"id": s["id"], "sport": s["sport"], "debut": s["debut"].isoformat(), "texte": _decrire(s)}
            for s in a_noter(maintenant)]


# ---------------------------------------------------------------------------
# Reperes : ce que les notes montrent, calcule ici
# ---------------------------------------------------------------------------
def signaux(jour=None, seances=None):
    """Reperes des 7 derniers jours -> [{fr, en, bon}]. Aucun conseil : des faits, avec leurs nombres."""
    jour = jour or navi._aujourd_hui()
    reg = lire_reglages()
    if seances is None:
        debut = jour - datetime.timedelta(days=SIGNAL_J + HABITUDE_J)
        seances = _seances(datetime.datetime.combine(debut, datetime.time(), tzinfo=navi.FUSEAU))
    notees = [s for s in seances if not s["trajet"] and s["jour"] <= jour and (s["effort"] or s["forme"])]
    recentes = [s for s in notees if (jour - s["jour"]).days < SIGNAL_J]
    out = []
    for s in recentes:
        if not s["effort"]:
            continue
        nom = sport_fit.LIBELLES_SPORT.get(s["sport"], s["sport"])
        qui, who = f"{nom} du {navi._jour(s['jour'])}", f"{debrief.LIBELLES.get(s['sport'], s['sport'])} {debrief._jour_en(s['jour'])}"
        avant = [x["ressentie"] / x["charge"] for x in notees if x["sport"] == s["sport"] and x["debut"] < s["debut"]
                 and (s["jour"] - x["jour"]).days <= HABITUDE_J and x["ressentie"] and x["charge"]]
        if s["ressentie"] and s["charge"] and len(avant) >= HABITUDE_MIN:
            ecart = round((s["ressentie"] / s["charge"] / statistics.median(avant) - 1) * 100)
            if ecart >= reg["ecart_pct"]:
                out.append({"bon": False,
                            "fr": f"{qui} : effort {s['effort']}/10, ressentie {ecart} % plus dure que d'habitude pour une charge comparable "
                                  f"({len(avant)} séances notées avant)",
                            "en": f"{who}: felt effort {s['effort']}/10, {ecart} % harder than usual for a similar load "
                                  f"({len(avant)} rated sessions before)"})
                continue
        if s["type"] in TYPES_FACILES and s["effort"] > reg["effort_facile_max"]:
            out.append({"bon": False, "fr": f"{qui} : séance de type « {s['type']} » ressentie à {s['effort']}/10 "
                                            f"({sport_fit.EFFORTS[s['effort'] - 1]})",
                        "en": f"{who}: a session of type « {s['type']} » felt {s['effort']}/10"})
    n = reg["suite"]
    formes = [s for s in recentes if s["forme"]][-n:]
    if len(formes) == n:
        notes = [s["forme"] for s in formes]
        suite = ", ".join(str(x) for x in notes)
        if max(notes) <= reg["forme_basse"]:
            out.append({"bon": False, "fr": f"forme basse après tes {n} dernières séances notées ({suite} sur 5)",
                        "en": f"low form after the last {n} rated sessions ({suite} out of 5)"})
        elif min(notes) >= 4:
            out.append({"bon": True, "fr": f"bonne forme après tes {n} dernières séances notées ({suite} sur 5)",
                        "en": f"good form after the last {n} rated sessions ({suite} out of 5)"})
    return out


def semaines(jour, seances):
    """Les 8 dernieres semaines, la plus recente d'abord ; trajets compris s'ils sont notes."""
    lundi = jour - datetime.timedelta(days=jour.weekday())
    moyenne = lambda l: round(statistics.mean(l), 1) if l else None
    out = []
    for k in range(SEMAINES):
        a = lundi - datetime.timedelta(weeks=k)
        l = [s for s in seances if a <= s["jour"] < a + datetime.timedelta(days=7)]
        notees = [s for s in l if s["effort"] or s["forme"]]
        out.append({"lundi": a.isoformat(), "notees": len(notees), "seances": sum(1 for s in l if not s["trajet"] or s in notees),
                    "charge_ressentie": sum(s["ressentie"] or 0 for s in l), "effort": moyenne([s["effort"] for s in l if s["effort"]]),
                    "forme": moyenne([s["forme"] for s in l if s["forme"]])})
    while out and not out[-1]["notees"]:         # rien avant la premiere note : pas de lignes vides
        out.pop()
    return out


# ---------------------------------------------------------------------------
# La question sur le telephone
# ---------------------------------------------------------------------------
def verifier(maintenant=None):
    """Une notification par seance, un peu apres la fin. Silence la nuit (heures de coucher et de lever de
    L'utilisateur) : la question attend le matin. Respecte la pause generale, pas « Suspendre le sport » : la seance
    a eu lieu, et le debrief du soir fait pareil."""
    maintenant = maintenant or _maintenant()
    reg = lire_reglages()
    if not reg["notification"] or navi_pause.en_pause():
        return []
    r = rappels.lire_reglages()
    if rappels._en_plage_sommeil(r, maintenant):
        return []
    delai = datetime.timedelta(minutes=reg["delai_min"])
    pretes = [s for s in a_noter(maintenant) if delai <= maintenant - s["fin"] <= NOTIF_MAX]
    with connexion() as conn, conn.cursor() as cur:
        pretes = [s for s in pretes if not rappels._deja(cur, f"ressenti:{s['id']}")]
    if not pretes:
        return []
    for s in pretes:
        rappels._marquer(f"ressenti:{s['id']}")       # avant l'envoi : une seule tentative
    # Etiquette « runner » : l'appli ouvre la page des seances, ou la question est affichee en haut.
    alertes.notifier("Comment c'était ?", "\n".join(_decrire(s) for s in pretes) + "\nNote ton effort et ta forme.",
                     "normal", tags=["runner"], sujet=r["sujet"])
    return [s["id"] for s in pretes]


def boucle():
    time.sleep(105)
    while True:
        try:
            verifier()
        except Exception as e:
            print("Ressenti : vérification impossible :", e)
        time.sleep(60)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _echelles():
    return {"efforts": sport_fit.EFFORTS, "formes": sport_fit.FORMES}


@router.get("/api/ressenti/a-noter")
def ressenti_a_noter():
    return {"a_noter": _a_noter_json(), "echelles": _echelles()}


@router.get("/api/ressenti")
def ressenti_etat():
    jour = navi._aujourd_hui()
    debut = jour - datetime.timedelta(days=jour.weekday() + 7 * (SEMAINES - 1))
    seances = _seances(datetime.datetime.combine(debut, datetime.time(), tzinfo=navi.FUSEAU))
    return {"a_noter": _a_noter_json(), "echelles": _echelles(), "signaux": signaux(jour, seances),
            "semaines": semaines(jour, seances), "reglages": lire_reglages(),
            "bornes": {k: [mini, maxi] for k, (_, mini, maxi) in NOMBRES.items()}}


@router.put("/api/ressenti/reglages")
def ressenti_regler(payload: dict = Body(...)):
    r = lire_reglages()
    if "notification" in payload:
        r["notification"] = payload["notification"] is True
    for k, (_, mini, maxi) in NOMBRES.items():
        if k in payload:
            v = payload[k]
            if not isinstance(v, int) or isinstance(v, bool) or not mini <= v <= maxi:
                raise HTTPException(400, f"Valeur refusée : un nombre entier de {mini} à {maxi}.")
            r[k] = v
    debrief._ecrire_reglage(CLE_REGLAGE, json.dumps(r))
    return {"reglages": lire_reglages()}
