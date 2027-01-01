"""navi_seule.py — Navi travaille seule (lot 48) : ce qu'elle fait sans message de l'utilisateur.

Le HUB declenche et le CODE decide ; un modele n'ecrit qu'une phrase, facultative. Tout marche donc
sans cle d'API et PC de jeu eteint. Deux taches :

  1. Seances et meteo, toutes les heures de 7 h a 21 h. Sorties Bike / Run du WEEK-END du calendrier « Sport »
     du hub (jamais un autre calendrier), dans les 4 jours qui viennent. En semaine, course et velo sont des
     trajets domicile-travail ou du home trainer : ils ne bougent pas, la seance de la veille annonce la meteo.
       - a plus de 24 h : Navi change la seance elle-meme, une seule fois par seance, puis previent ;
       - a 24 h ou moins, ou si elle l'a deja changee : elle propose, rien ne bouge sans accord ;
       - une proposition devenue inutile (temps revenu au beau, seance modifiee ou passee) est retiree.
     Nouveau creneau : meme week-end, de jour, aucun autre evenement, pas deux sorties le meme jour.
     Sinon, a velo et si l'utilisateur l'a coche : home trainer.
  2. La seance complete du lendemain, chaque soir. Elle vient du calendrier d'entrainement de l'utilisateur et de ses
     fiches (plan_sport.py) : le hub ne la change pas, il signale si elle depasse les garde-fous (doser).
     Sans calendrier dans le coffre, le hub ecrit une seance simple, bornee par ces garde-fous.

Sport suspendu (navi_pause.py, position de depart) : aucune des deux taches ne tourne.

Chaque changement est garde dans navi_action avec l'ancien creneau : « Annuler » le remet, et Navi ne
touche plus a cette seance.

Routes (sous /api/navi : reservees a ta session, interdites aux jetons d'API) :
  GET  /api/navi/seule                        reglages, seances a venir, historique
  PUT  /api/navi/seule                        reglages {pause, suspendu, meteo, home_trainer, veille, heure, phrase}
  POST /api/navi/seule/verifier               regarder la meteo maintenant
  GET  /api/navi/seule/demain                 seance de demain, sans l'envoyer
  POST /api/navi/seule/demain/envoyer         l'envoyer maintenant
  POST /api/navi/seule/actions/{id}/annuler   remettre la seance a son ancienne place
"""
import datetime
import json
import re
import statistics
import threading
import time

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import acces
import agenda
import alertes
import charge
import debrief
import meteo
import navi
import navi_agent
import navi_pause
import navi_prise
import nutrition
import plan_sport
import rappels
import recap
import sport_fit

router = APIRouter()

CLE_REGLAGE = "navi_seule"
DEFAUTS = {"meteo": True, "home_trainer": False, "veille": True, "heure": "20:30", "phrase": True}
# Preferences de l'utilisateur, en nombres : (depart, minimum, maximum). Elles se changent dans la page, pas ici.
NOMBRES = {"pluie_pct": (60, 20, 100), "vent_kmh": (30, 15, 80), "rafales_kmh": (50, 25, 120), "chaleur_c": (28, 20, 45),
           "gel_c": (0, -15, 10), "horizon_jours": (4, 1, 7)}
DELAI_DIRECT = datetime.timedelta(hours=24)      # en dessous : proposition (choix de l'utilisateur)
DELAI_PROPOSITION = datetime.timedelta(hours=2)  # trop tard pour changer quoi que ce soit
RETARD_MAX = datetime.timedelta(hours=3)
HEURES_ACTIVES = (7, 21)            # pas de changement ni de notification la nuit
PROPOSITIONS_MAX = 2                # par seance
HOME_TRAINER = "Home trainer"
NOTIF_MAX = 1000                    # caracteres d'une notification (alertes.notifier)
HOME_TRAINER_MAX = 60               # minutes : au-dela, une sortie longue ne se transpose pas
WEEKEND = tuple(f"{h:02d}:00" for h in range(9, 19))
MARGE_MIN = 30                      # entre une seance et un autre evenement
PLUIE_MIN_MM = 0.5                  # « probable » mais presque rien : on y va
MARGE_PLUIE_PCT = 20                # le nouveau creneau doit etre franchement meilleur que le seuil de l'utilisateur
CODES_GLISSANTS = {56, 57, 66, 67, 71, 73, 75, 77, 85, 86}

# Durees de depart (minutes), en semaine et le week-end ; une duree ecrite dans le titre gagne.
DUREES = {"natation": (45, 45), "course": (45, 60), "velo": (45, 90)}
SANS_HISTORIQUE = {"natation": 40, "course": 30, "velo": 60}     # rien de ce sport depuis 4 semaines
DUREE_MIN = 20                      # moins que ca : repos
HAUSSE_SEANCE = 0.10                # par rapport a la plus longue seance des 4 dernieres semaines
HAUSSE_CHARGE = 0.30                # charge des 7 derniers jours, seance comprise, par rapport a la moyenne
FACTEUR_CHARGE = {"facile": 2.0, "dure": 3.0}                    # charge par minute (TRIMP d'Edwards : zone moyenne)
NOMS = {"natation": "Natation", "course": "Course", "velo": "Vélo"}
_verrou = threading.Lock()


# ---------------------------------------------------------------------------
# Reglages
# ---------------------------------------------------------------------------
def lire_reglages():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
    try:
        lu = json.loads(r[0][0]) if r else {}
    except (TypeError, ValueError):
        lu = {}
    out = {k: (bool(lu[k]) if k in lu else v) for k, v in DEFAUTS.items() if k != "heure"}
    for k, (depart, mini, maxi) in NOMBRES.items():
        v = lu.get(k)
        out[k] = v if isinstance(v, int) and not isinstance(v, bool) and mini <= v <= maxi else depart
    out["heure"] = rappels._heure(lu.get("heure"), DEFAUTS["heure"])
    return out


def _maintenant():
    return datetime.datetime.now(navi.FUSEAU).replace(tzinfo=None)


def _hm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _min(heure):
    h, m = heure.split(":")[:2]
    return int(h) * 60 + int(m)


def _quand(p):
    """« sam. 26/12 à 10:00 », avec le lieu s'il est a la maison."""
    d = datetime.date.fromisoformat(p["jour"])
    return navi._jour(d) + (f" à {p['heure']}" if p.get("heure") else "") + (
        f" ({p['lieu']})" if meteo.interieur(p.get("lieu")) else "")


def _notifier(titre, texte, tag):
    return alertes.notifier(titre, texte, "normal", tags=[tag], sujet=rappels.lire_reglages()["sujet"])


# ---------------------------------------------------------------------------
# Meteo d'un creneau
# ---------------------------------------------------------------------------
def problemes(m):
    """Raisons de ne pas s'entrainer dehors sur ce creneau (vide : rien a changer, ou prevision absente)."""
    if not m:
        return []
    r = lire_reglages()
    out, code = [], m.get("code") if m.get("code") is not None else -1
    if code >= 95:
        out.append("orage")
    if code in CODES_GLISSANTS or (m.get("ressenti_min") is not None and m["ressenti_min"] <= r["gel_c"]):
        out.append(f"neige ou gel ({m['libelle'].lower()}, ressenti {m.get('ressenti_min')} °C)")
    if (m.get("pluie_proba") or 0) >= r["pluie_pct"] and (m.get("pluie_mm") is None or m["pluie_mm"] >= PLUIE_MIN_MM):
        out.append(f"pluie probable ({m['pluie_proba']} %)")
    if (m.get("vent_max") or 0) >= r["vent_kmh"] or (m.get("rafales_max") or 0) >= r["rafales_kmh"]:
        out.append(f"vent {m.get('vent_max')} km/h, rafales {m.get('rafales_max')} km/h")
    if m.get("ressenti_max") is not None and m["ressenti_max"] >= r["chaleur_c"]:
        out.append(f"chaleur (ressenti {m['ressenti_max']} °C)")
    return out


def _pluie_max():
    return max(0, lire_reglages()["pluie_pct"] - MARGE_PLUIE_PCT)


def _texte_meteo(m):
    if not m:
        return "prévision absente"
    temp = m["t_max"] if m["t_min"] == m["t_max"] else f"{m['t_min']} à {m['t_max']}"
    t = f"{m['icone']} {m['libelle'].lower()}, {temp} °C (ressenti {m['ressenti_min']} °C), vent {m['vent_max']} km/h"
    return t + (f", pluie {m['pluie_proba']} %" if m.get("pluie_proba") is not None else "")


def _previsions(lieu):
    """Previsions du lieu de la seance ; lieu vide ou introuvable : ta ville. None si Open-Meteo ne repond pas."""
    with connexion() as conn, conn.cursor() as cur:
        d = meteo.lieu_defaut(cur)
        pos, nom = (d["latitude"], d["longitude"]), d["nom"]
        if (lieu or "").strip():
            trouve = meteo.geocoder(cur, lieu)
            if trouve:
                pos, nom = trouve, lieu.strip()
        try:
            return meteo.previsions(cur, *pos)[0], nom
        except HTTPException:
            return None, nom


# ---------------------------------------------------------------------------
# Seances et autres evenements
# ---------------------------------------------------------------------------
_SPORTS = {v.lower(): k for k, v in debrief.TITRES.items()}


def _seances(debut, fin):
    """Swim / Bike / Run du calendrier Sport du hub, comme le plan du soir (une course a pied nommee
    autrement, un rendez-vous ou une competition ne sont donc jamais touches)."""
    lu = plan_sport.lire(debut, fin)
    prevues = {(j, x["sport"]): plan_sport.minutes(x) for j, l in (lu["jours"] if lu else {}).items() for x in l}
    return [{"id": i, "titre": t.strip(), "sport": _SPORTS[t.strip().lower()], "jour": j,
             "heure": h.strftime("%H:%M") if h else None, "lieu": lieu,
             "minutes": prevues.get((j, _SPORTS[t.strip().lower()])) or DUREES[_SPORTS[t.strip().lower()]][j.weekday() >= 5]}
            for i, t, j, h, lieu in debrief._evenements_sport(debut, fin)]


def _place(s):
    return {"jour": s["jour"].isoformat(), "heure": s["heure"], "lieu": s["lieu"]}


def _occupations(debut, fin):
    """{jour: {"plages": [(debut, fin, id)], "journee": bool, "sport": {ids}}}, tous calendriers confondus."""
    out = {}
    for a, m in sorted({(debut.year, debut.month), (fin.year, fin.month)}):
        for e in agenda.agenda_mois(a, m):
            j = datetime.date.fromisoformat(e["jour"])
            if not debut <= j <= fin:
                continue
            o = out.setdefault(j, {"plages": [], "journee": False, "sport": set()})
            if "sport" in meteo._norm(e.get("calendrier")):
                o["sport"].add(e["id"])
            if e.get("libre"):
                continue
            if e.get("heure"):
                d = _min(e["heure"])
                o["plages"].append((d, d + (agenda.minutes(e) or nutrition.duree_titre(e.get("titre")) or nutrition.DUREE_DEFAUT_MIN), e["id"]))
            elif "sport" not in meteo._norm(e.get("calendrier")):
                o["journee"] = True
    return out


def _libre(s, jour, heure, occ, jour_meteo):
    """Ce creneau du week-end respecte-t-il le jour, l'agenda et les autres sorties ? (la meteo est regardee apres)"""
    debut, fin = _min(heure), _min(heure) + s["minutes"]
    if jour_meteo and ((jour_meteo["lever"] and debut < _min(jour_meteo["lever"]))
                       or (jour_meteo["coucher"] and fin > _min(jour_meteo["coucher"]))):
        return False
    o = occ.get(jour, {"plages": [], "journee": False, "sport": set()})
    if any(i != s["id"] and debut < b + MARGE_MIN and fin + MARGE_MIN > a for a, b, i in o["plages"]):
        return False
    return jour == s["jour"] or not (o["journee"] or o["sport"] - {s["id"]})


def meilleur_creneau(s, prev, occ, au_plus_tot):
    """Premier creneau sans probleme : le meme jour d'abord, puis l'autre jour du meme week-end."""
    samedi = s["jour"] - datetime.timedelta(days=s["jour"].weekday() - 5)
    essais = [(j, h) for j in (samedi, samedi + datetime.timedelta(days=1)) for h in WEEKEND]
    essais.sort(key=lambda x: (abs((x[0] - s["jour"]).days), abs(_min(x[1]) - _min(s["heure"])), x))
    for jour, heure in essais:
        if datetime.datetime.combine(jour, datetime.time(*map(int, heure.split(":")))) < au_plus_tot:
            continue
        if (jour, heure) == (s["jour"], s["heure"]) or not _libre(s, jour, heure, occ, meteo.resume_jour(prev, jour)):
            continue
        m = meteo.creneau(prev, jour, heure, s["minutes"])
        if m and not problemes(m) and (m.get("pluie_proba") or 0) <= _pluie_max():
            return {"jour": jour.isoformat(), "heure": heure, "lieu": s["lieu"]}, m
    return None, None


def _passe(eid):
    """Ce que Navi a deja fait pour cette seance : (etat, statut de la proposition)."""
    return navi._requete("""SELECT a.id, a.etat, p.statut, a.proposition_id FROM navi_action a LEFT JOIN proposition p
                            ON p.id = a.proposition_id WHERE a.evenement_id=%s AND a.tache='meteo' ORDER BY a.id""", (eid,))


def decider(s, maintenant, occ, home_trainer):
    """Que faire de cette seance ? -> dict {etat, raisons, apres, meteo, direct}. N'ecrit rien.
    etat : ok, sans_meteo, laissee (l'utilisateur a tranche), en_attente (proposition), rien (aucun creneau), changer."""
    out = {"etat": "ok", "raisons": [], "apres": None, "meteo": None, "direct": False}
    prev, _ = _previsions(s["lieu"])
    m = meteo.creneau(prev, s["jour"], s["heure"], s["minutes"]) if prev else None
    out["meteo"], out["raisons"] = m, problemes(m)
    if not m:
        return dict(out, etat="sans_meteo")
    if not out["raisons"]:
        return out
    passe = _passe(s["id"])
    if any(e == "annulee" or st in ("refusee", "expiree", "echec") and e == "proposee" for _, e, st, _ in passe):
        return dict(out, etat="laissee")
    if any(e == "proposee" and st == "en_attente" for _, e, st, _ in passe):
        return dict(out, etat="en_attente")
    if sum(p[3] is not None for p in passe) >= PROPOSITIONS_MAX:
        return dict(out, etat="laissee")
    debut = datetime.datetime.combine(s["jour"], datetime.time(*map(int, s["heure"].split(":"))))
    if debut - maintenant < DELAI_PROPOSITION:
        return dict(out, etat="rien")
    deja = any(e == "faite" or st == "acceptee" for _, e, st, _ in passe)
    out["direct"] = debut - maintenant > DELAI_DIRECT and not deja
    apres, m2 = meilleur_creneau(s, prev, occ, maintenant + (DELAI_DIRECT if out["direct"] else DELAI_PROPOSITION))
    if not apres and s["sport"] == "velo" and home_trainer:
        apres, m2 = dict(_place(s), lieu=HOME_TRAINER), None
    if not apres:
        return dict(out, etat="rien")
    return dict(out, etat="changer", apres=apres, meteo_apres=m2)


# ---------------------------------------------------------------------------
# Changer une seance (seule ecriture directe de Navi dans l'agenda)
# ---------------------------------------------------------------------------
def _ecrire_place(cur, eid, de, vers):
    """Change jour, heure et lieu si la seance est encore a la place « de ». -> bool.
    Les conditions sont dans la requete : calendrier local « Sport », seance simple. Rien d'autre ne peut bouger."""
    cur.execute("""UPDATE evenement e SET jour=%s, heure=%s, lieu=%s FROM calendrier c
                   WHERE e.id=%s AND c.id = e.calendrier_id AND c.type='local' AND lower(c.nom)='sport'
                     AND e.recurrence IS NULL AND e.jour_fin IS NULL
                     AND e.jour=%s AND e.heure IS NOT DISTINCT FROM %s::time AND e.lieu IS NOT DISTINCT FROM %s RETURNING e.id""",
                (vers["jour"], vers["heure"], vers["lieu"], eid, de["jour"], de["heure"], de["lieu"]))
    return cur.fetchone() is not None


def deplacer(s, apres, raison, maintenant=None):
    """Changement direct, a plus de 24 h seulement. -> id de l'action, ou None si la seance a bouge entre-temps."""
    maintenant = maintenant or _maintenant()
    avant = _place(s)
    if datetime.datetime.fromisoformat(f"{avant['jour']}T{avant['heure']}") - maintenant <= DELAI_DIRECT:
        raise ValueError("moins de 24 h avant la séance : proposition obligatoire")
    with connexion() as conn, conn.cursor() as cur:
        if not _ecrire_place(cur, s["id"], avant, apres):
            return None
        cur.execute("""INSERT INTO navi_action (tache, etat, evenement_id, titre, avant, apres, raison)
                       VALUES ('meteo', 'faite', %s, %s, %s::jsonb, %s::jsonb, %s) RETURNING id""",
                    (s["id"], s["titre"], json.dumps(avant), json.dumps(apres), raison))
        aid = cur.fetchone()[0]
        conn.commit()
    acces.noter("navi", "PATCH", f"/api/agenda/{s['id']}", 200, None)
    navi._journal(f"🌦 {NOMS[s['sport']]} : {_quand(avant)} devient {_quand(apres)} ; {raison}")
    return aid


def _proposer(s, apres, raison):
    avant = _place(s)
    resume = f"Navi : « {s['titre']} » du {_quand(avant)} à passer au {_quand(apres)} ({raison})"
    pid = navi._proposer(navi._contexte_ecriture(), "PATCH", f"/api/agenda/{s['id']}",
                         {"jour": apres["jour"], "heure": apres["heure"], "lieu": apres["lieu"] or ""}, resume,
                         f"Séance : {s['titre']}\nPrévue : {_quand(avant)}\nProposé : {_quand(apres)}\nRaison : {raison}")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO navi_action (tache, etat, evenement_id, proposition_id, titre, avant, apres, raison)
                       VALUES ('meteo', 'proposee', %s, %s, %s, %s::jsonb, %s::jsonb, %s)""",
                    (s["id"], pid, s["titre"], json.dumps(avant), json.dumps(apres), raison))
        conn.commit()
    return pid


def _retirer_perimees(maintenant):
    """Propositions meteo qui n'ont plus lieu d'etre : seance passee, supprimee, modifiee, ou beau temps revenu."""
    n = 0
    for aid, pid, avant, eid in navi._requete(
            """SELECT a.id, a.proposition_id, a.avant, a.evenement_id FROM navi_action a JOIN proposition p ON p.id = a.proposition_id
               WHERE a.etat='proposee' AND p.statut='en_attente'"""):
        jour = datetime.date.fromisoformat(avant["jour"])
        s = next((x for x in _seances(jour, jour) if x["id"] == eid and _place(x) == avant), None)
        motif = None
        if navi_pause.sport_suspendu():
            motif = "le sport est suspendu"
        elif s is None:
            motif = "séance modifiée ou supprimée depuis"
        elif datetime.datetime.fromisoformat(f"{avant['jour']}T{avant['heure']}") <= maintenant:
            motif = "séance passée"
        else:
            prev, _ = _previsions(s["lieu"])
            m = meteo.creneau(prev, s["jour"], s["heure"], s["minutes"]) if prev else None
            if m and not problemes(m) and (m.get("pluie_proba") or 0) <= _pluie_max():
                motif = "la météo est redevenue bonne"
        if motif:
            with connexion() as conn, conn.cursor() as cur:
                cur.execute("""UPDATE proposition SET statut='expiree', decide_le=now(), resultat=%s, corps=NULL
                               WHERE id=%s AND statut='en_attente' RETURNING id""", ("Retirée par Navi : " + motif, pid))
                if cur.fetchone():
                    cur.execute("UPDATE navi_action SET etat='retiree', annulee_le=now(), raison = raison || %s WHERE id=%s",
                                (" ; retirée : " + motif, aid))
                    n += 1
                conn.commit()
    if n:
        alertes.verifier()
    return n


def _a_examiner(maintenant):
    if navi_pause.sport_suspendu():
        return []
    auj = maintenant.date()
    return [s for s in _seances(auj, auj + datetime.timedelta(days=lire_reglages()["horizon_jours"]))
            if s["sport"] in ("course", "velo") and s["jour"].weekday() >= 5 and s["heure"] and not meteo.interieur(s["lieu"])
            and datetime.datetime.combine(s["jour"], datetime.time(*map(int, s["heure"].split(":")))) > maintenant]


def verifier_meteo(maintenant=None):
    """Regarde chaque seance a venir et agit. -> liste de ce qui a ete fait."""
    if not _verrou.acquire(blocking=False):
        return []
    try:
        maintenant = maintenant or _maintenant()
        reg, faits = lire_reglages(), []
        _retirer_perimees(maintenant)
        seances = _a_examiner(maintenant)
        for s in seances:
            # L'agenda est relu a chaque seance : la precedente vient peut-etre de prendre une place.
            occ = _occupations(maintenant.date(), s["jour"] + datetime.timedelta(days=7))
            d = decider(s, maintenant, occ, reg["home_trainer"])
            if d["etat"] != "changer":
                continue
            raison, nom = " et ".join(d["raisons"]), NOMS[s["sport"]].lower()
            suite = f"\nNouveau créneau : {_texte_meteo(d['meteo_apres'])}" if d.get("meteo_apres") else ""
            if d["direct"]:
                if deplacer(s, d["apres"], raison, maintenant) is None:
                    continue
                _notifier(f"Navi a changé ta séance de {nom}",
                          f"Avant : {_quand(_place(s))}\nMaintenant : {_quand(d['apres'])}\nRaison : {raison}{suite}\n"
                          "Pour revenir en arrière : hub, Navi, Travail seule.", "arrows_counterclockwise")
            else:
                _proposer(s, d["apres"], raison)
                _notifier(f"Séance de {nom} : Navi propose un changement",
                          f"Prévue : {_quand(_place(s))}\nProposé : {_quand(d['apres'])}\nRaison : {raison}{suite}\n"
                          "Rien ne change sans ton accord : accepte ou refuse dans le hub.", "question")
            faits.append({"titre": s["titre"], "avant": _place(s), "apres": d["apres"], "raison": raison, "direct": d["direct"]})
        return faits
    finally:
        _verrou.release()


# ---------------------------------------------------------------------------
# Garde-fous de charge : la duree d'une seance ecrite par le hub ne depend jamais du modele
# ---------------------------------------------------------------------------
def _minutes_faites(s):
    return (s["r"].get("duree_mouvement_s") or s["r"].get("duree_chrono_s") or 0) / 60


def charge_recente(jour):
    """(charge des 6 jours avant « jour », moyenne par semaine des 4 semaines d'avant), ou None sans assez de recul."""
    bornes, _ = sport_fit._bornes_fc(debrief._parametres())
    debut = jour - datetime.timedelta(days=34)
    limite = jour - datetime.timedelta(days=6)
    recent, avant, semaines = 0.0, 0.0, set()
    for s in debrief._seances(debut, jour - datetime.timedelta(days=1)):
        c = sport_fit.charge_seance(s["sport"], s["r"], bornes, s["type"]) or 0
        if s["jour"] >= limite:
            recent += c
        else:
            avant += c
            if c:
                semaines.add((limite - s["jour"]).days // 7)
    return (recent, avant / 4) if len(semaines) >= 3 else None


def doser(sport, base, jour, etat, restantes, rouges, dure, hausse=HAUSSE_CHARGE):
    """Duree permise pour cette seance (minutes, 0 = repos) et ce qui l'a limitee. « hausse » : montee de charge admise sur 7 jours."""
    faites = [s for s in debrief._seances(jour - datetime.timedelta(days=28), jour - datetime.timedelta(days=1))
              if s["sport"] == sport and not debrief.est_trajet(s) and _minutes_faites(s) > 0]
    limites = [(base, None)]
    if faites:
        longue = max(_minutes_faites(s) for s in faites)
        limites.append((longue * (1 + HAUSSE_SEANCE), f"au plus {int(HAUSSE_SEANCE * 100)} % de plus que ta plus longue séance du mois ({longue:.0f} min)"))
    else:
        limites.append((SANS_HISTORIQUE[sport], "reprise : rien de ce sport depuis 4 semaines"))
    v = etat["km"].get(sport)
    vitesses = [s["r"]["distance_m"] / 1000 / _minutes_faites(s) for s in faites if s["r"].get("distance_m")]
    if v and v["plafond"] is not None and vitesses:
        reste = max(0.0, v["plafond"] - v["cette"]) / max(1, restantes)
        limites.append((reste / statistics.median(vitesses), f"plafond de la semaine : {v['cette']} km faits sur {v['plafond']}"))
    c = charge_recente(jour)
    if c:
        limites.append((max(0.0, c[1] * (1 + hausse) - c[0]) / FACTEUR_CHARGE["dure" if dure else "facile"],
                        f"charge des 7 jours limitée à {round(hausse * 100)} % au-dessus de ta moyenne du mois"))
    minutes, raison = min(limites, key=lambda x: x[0])
    raisons = [raison] if raison else []
    if etat["decharge"]:
        minutes, raisons = minutes * 2 / 3, raisons + ["semaine de décharge : un tiers en moins"]
    if rouges >= 2:
        minutes, raisons = minutes * 2 / 3, raisons + ["nuit en rouge (VFC et FC) : un tiers en moins"]
    minutes = int(minutes // 5 * 5)
    return (minutes if minutes >= DUREE_MIN else 0), raisons


# ---------------------------------------------------------------------------
# La seance complete
# ---------------------------------------------------------------------------
def _zone2(params):
    bornes, _ = sport_fit._bornes_fc(params)
    return (round(bornes[1]), round(bornes[2])) if bornes else None


def _corps_course(minutes, params, dure, interieur):
    z, plafond = _zone2(params), debrief.PLAFOND_FC_COURSE
    bas = min(z[0], plafond - 10) if z else debrief.REPRISE_FC_COURSE
    corps = minutes - 15
    return (["10 min : 5 min de marche rapide, puis trot très souple, sous " + f"{bas} bpm"],
            [f"{corps} min en course facile, entre {bas} et {min(z[1], plafond) if z else plafond} bpm",
             f"plafond {plafond} bpm : à {plafond} tu marches, tu repars en courant vers {debrief.REPRISE_FC_COURSE}",
             "allure : tu dois pouvoir parler par phrases entières"],
            ["5 min de marche, puis mollets et hanches"])


def _corps_velo(minutes, params, dure, interieur):
    ftp = params.get("ftp")
    w = lambda a, b: f"{round(a * ftp)} à {round(b * ftp)} W" if ftp else None
    if dure:
        n = min(5, max(2, (minutes - 20) // 8))
        reste = minutes - n * 8 - 15
        return ([f"15 min progressives{", jusqu'à " + str(round(0.75 * ftp)) + ' W' if ftp else ''}, dont 3 accélérations de 20 s"],
                [f"{n} × 5 min fort, {w(0.95, 1.05) or 'souffle court mais régulier'}, 3 min très souples entre chaque"
                 + ("" if interieur else " (sers-toi de la montée du retour)"),
                 "si la puissance tombe de plus de 10 % sur un bloc, arrête les blocs"],
                [f"{reste} min très souples{', sous ' + str(round(0.55 * ftp)) + ' W' if ftp else ''}"])
    z = _zone2(params)
    cibles = " · ".join(x for x in (w(0.56, 0.75), f"{z[0]} à {z[1]} bpm" if z else None) if x) or "tu dois pouvoir parler"
    return (["10 min très souples, cadence 85 à 95"],
            [f"{minutes - 15} min en endurance, zone 2 : {cibles}",
             "cadence 85 à 95, ventilateur et bidon à portée de main" if interieur else "petit braquet en côte, ne force pas pour suivre quelqu'un"],
            ["5 min très souples"])


def _corps_natation(minutes, params, dure, interieur):
    # Environ 35 m par minute, repos compris : 200 m d'echauffement, 300 m d'educatifs, 100 m pour finir.
    n = max(2, min(20, round((minutes * 35 - 600) / 100)))
    return (["200 m souples, crawl et dos"],
            ["6 × 50 m d'éducatifs (rattrapé, poings fermés, 6 battements), 20 s de repos",
             f"{n} × 100 m en crawl facile, 20 s de repos, même nombre de coups de bras à chaque longueur",
             "au ressenti : la FC est fausse sous l'eau, ignore-la"],
            [f"100 m souples (total {600 + n * 100} m)"])


_CORPS = {"course": _corps_course, "velo": _corps_velo, "natation": _corps_natation}


def seance_complete(s, etat, simul, rouges, voyants, restantes):
    """Seance prevue -> {titre, texte, minutes, dure}. Tout est calcule ici."""
    dedans, avant = meteo.interieur(s["lieu"]), set(simul["dures"])
    debrief._consigne(s["sport"], s["jour"], s["heure"], etat, simul, anglais=False, interieur=dedans)
    dure = s["sport"] == "velo" and s["jour"] in simul["dures"] and s["jour"] not in avant and rouges < 2
    minutes, raisons = doser(s["sport"], s["minutes"], s["jour"], etat, restantes, rouges, dure)
    if dure and minutes < 40:                           # trop court pour des blocs durs
        dure = False
        minutes, raisons = doser(s["sport"], s["minutes"], s["jour"], etat, restantes, rouges, False)
    params = debrief._parametres()
    lignes = []
    if s["sport"] == "natation":
        lieu = (s["lieu"] or "").strip() or "piscine"
    elif dedans:
        lieu = s["lieu"].strip()
    else:
        prev, lieu = _previsions(s["lieu"])
        m = meteo.creneau(prev, s["jour"], s["heure"], minutes or s["minutes"]) if prev else None
        lignes.append(_texte_meteo(m))
        if problemes(m):
            lignes.append("⚠ " + " et ".join(problemes(m)))
            if any(e == "proposee" and st == "en_attente" for _, e, st, _ in _passe(s["id"])):
                lignes.append("Navi t'a proposé un autre créneau : à accepter ou refuser dans le hub.")
        elif m and m["ressenti_min"] is not None and m["ressenti_min"] <= meteo.FROID_C:
            lignes.append("couvre mains et tête, il fera froid au départ")
    titre = f"Demain {s['heure'] or ''} · {NOMS[s['sport']]}".replace("  ", " ")
    if not minutes:
        return {"titre": f"{titre} : repos conseillé", "minutes": 0, "dure": False, "texte": "\n".join(
            [f"📍 {lieu}"] + lignes + ["", "Repos, ou 20 min de marche. " + " ; ".join(raisons).capitalize() + ".",
                                        "La séance reste dans ton agenda : c'est toi qui décides."])}
    ech, corps, fin = _CORPS[s["sport"]](minutes, params, dure, dedans)
    pourquoi = [f"semaine {etat['cycle']} sur {debrief.CYCLE_SEMAINES}" + (", décharge" if etat["decharge"] else ""),
                f"{NOMS[s['sport']].lower()} {min(etat['faites'][s['sport']] + 1, 9)} sur {debrief.QUOTA[s['sport']]}",
                "séance dure" if dure else "séance technique" if s["sport"] == "natation" else "séance facile",
                f"dernière nuit : {rouges} voyant(s) rouge(s) sur {len(voyants)}" if voyants else "pas de nuit mesurée"]
    texte = [f"📍 {lieu} · {minutes} min" + (" · DURE" if dure else "")] + lignes
    for nom, bloc in (("Échauffement", ech), ("Séance", corps), ("Retour au calme", fin)):
        texte += ["", nom] + ["• " + x for x in bloc]
    texte += ["", "Pourquoi : " + " ; ".join(pourquoi + raisons) + "."]
    return {"titre": titre + f", {minutes} min", "texte": "\n".join(texte), "minutes": minutes, "dure": dure}


def _du_plan(jour):
    """Seances du calendrier de l'utilisateur pour ce jour, changements de Navi compris -> [seance] ou None (pas au calendrier).
    Heure et lieu sont ceux de l'agenda du hub quand la seance y est."""
    lu = plan_sport.lire(jour - datetime.timedelta(days=1), jour + datetime.timedelta(days=1))
    if not lu or jour not in lu["jours"]:
        return None
    autour = debrief._deplacees(jour - datetime.timedelta(days=1), jour + datetime.timedelta(days=1))
    parties = {x["titre"] for x in autour if x["avant"] == jour != x["jour"]}
    seances = [dict(s, jour=jour) for s in lu["jours"][jour] if debrief.TITRES.get(s["sport"], "").lower() not in parties]
    for x in autour:
        if x["jour"] == jour != x["avant"]:
            seances += [dict(s, jour=jour) for s in lu["jours"].get(x["avant"], []) if debrief.TITRES.get(s["sport"], "").lower() == x["titre"]]
    agenda_ = {s["sport"]: s for s in _seances(jour, jour)}
    for s in seances:
        e = None if s["trajet"] and s["heure"] else agenda_.get(s["sport"])
        s["heure"] = (e and e["heure"]) or s["heure"] or ("10:00" if jour.weekday() >= 5 and s["sport"] in debrief.TITRES else None)
        s["lieu"] = (e and e["lieu"]) or (HOME_TRAINER if s["interieur"] else None)
    return seances


def _couper(lignes, place):
    """Autant de lignes entieres que possible en « place » caracteres."""
    out = []
    for i, l in enumerate(lignes):
        if len("\n".join(out + [l])) > place - (25 if i < len(lignes) - 1 else 0):
            return out + ["… la suite est dans la fiche"]
        out.append(l)
    return out


def seance_du_plan(s, etat, rouges, restantes, autres=(), surveillance=None, premiere=True):
    """Seance du calendrier de l'utilisateur -> {titre, texte, minutes, dure}. Son contenu n'est pas change : le hub ajoute
    la meteo et, si besoin, l'avis des garde-fous (« surveillance » : charge.etat, ressenti compris, lot 61)."""
    fiche = plan_sport.fiche(s["fiche"])
    minutes, dedans = plan_sport.minutes(s), meteo.interieur(s["lieu"])
    tete, nom = [], plan_sport.NOMS[s["sport"]]
    if s["sport"] in ("course", "velo") and not dedans:
        prev, lieu = _previsions(s["lieu"])
        m = meteo.creneau(prev, s["jour"], s["heure"], minutes or 60) if prev and s["heure"] else None
        tete += [f"📍 {lieu}", _texte_meteo(m)]
        if problemes(m):
            tete.append("⚠ " + " et ".join(problemes(m)) + (" : à pied ou en tram si besoin" if s["trajet"] else ""))
    elif s["lieu"]:
        tete.append(f"📍 {s['lieu'].strip()}")
    if dedans and (minutes or 0) > HOME_TRAINER_MAX:
        minutes = HOME_TRAINER_MAX
        tete.append(f"Sur home trainer : {HOME_TRAINER_MAX} min au plus, pas la sortie longue entière.")
    if s["sport"] in debrief.QUOTA and minutes and not s["trajet"]:
        # Le calendrier compte deja ses semaines allegees : la decharge du hub (cycle de 4 semaines) ne s'y ajoute pas.
        permis, raisons = doser(s["sport"], minutes, s["jour"], dict(etat, decharge=False), restantes, rouges, s["dure"],
                                 surveillance["seuil"] / 100 if surveillance else HAUSSE_CHARGE)
        if permis < minutes * 0.8:
            tete.append("⚠ Garde-fou du hub : " + (f"{permis} min au plus" if permis else "repos conseillé") + f" ({' ; '.join(raisons)})")
    elif rouges >= 2:
        tete.append("⚠ Nuit en rouge (VFC et FC) : version courte, ou repos")
    if premiere and surveillance and surveillance["alerte"]:
        tete.append(f"⚠ {surveillance['titre']}" + (" ; et ton ressenti est moins bon" if surveillance["signes"] else ""))
    pied = ([f"Objectif : {fiche['objectif']}"] if fiche and fiche["objectif"] else []) + [f"Aussi demain : {x}" for x in autres]
    texte = "\n".join(tete + ([""] if tete else []) + [f"Au plan : {s['texte']}"])
    fin = "\n\n" + "\n".join(pied) if pied else ""
    if fiche and fiche["lignes"]:
        # « 4×2 min » au calendrier, « 6×1 min » dans la fiche : le calendrier est ecrit pour cette semaine-la.
        series = lambda t: {re.sub(r"\s", "", x).replace("x", "×") for x in re.findall(r"\d+\s*[×x]\s*\d+", t)}
        if series(s["texte"]) - series(" ".join(fiche["lignes"])):
            texte += "\n⚠ La fiche ci-dessous décrit d'autres répétitions : suis le plan."
        texte += "\n\n" + "\n".join(_couper(fiche["lignes"], NOTIF_MAX - len(texte) - len(fin) - 2))
    return {"titre": "Demain " + (f"{s['heure']} · " if s["heure"] else ": ") + nom + (f", {minutes} min" if minutes else "")
            + (" · DURE" if s["dure"] else ""), "texte": (texte + fin)[:NOTIF_MAX], "minutes": minutes, "dure": s["dure"], "note": True}


def seances_de_demain(maintenant=None):
    """[] si le sport est suspendu, si c'est repos, ou si rien n'est prevu."""
    if navi_pause.sport_suspendu():
        return []
    demain = (maintenant or _maintenant()).date() + datetime.timedelta(days=1)
    du_plan = _du_plan(demain)
    # Une seance ajoutee dans l'agenda du hub mais absente du calendrier est ecrite par le hub.
    ajoutees = [s for s in _seances(demain, demain) if s["sport"] not in {x["sport"] for x in du_plan or []}]
    lu = plan_sport.lire(demain, demain)
    # Ligne du plan non comprise : citee telle quelle, sans rien inventer autour.
    incomprises = [{"titre": "Demain : une ligne de ton plan non comprise", "minutes": None, "dure": False, "note": True,
                    "texte": f"Au plan : {t[:600]}\n\nJe n'ai pas reconnu le sport, donc je n'ajoute rien. "
                             "Pour que je comprenne : commence la ligne par Course, Vélo, Natation, Calisthénie ou Escalade."}
                   for t in (lu or {"incompris": {}})["incompris"].get(demain, [])]
    if not du_plan and not ajoutees:
        return incomprises
    etat = debrief.etat_semaine(demain)
    rouges, voyants = recap.voyants_nuit(demain - datetime.timedelta(days=1))
    dimanche = demain + datetime.timedelta(days=6 - demain.weekday())
    a_venir = [s["sport"] for s in _seances(demain, dimanche)]
    out = []
    # Un trajet n'a pas sa notification s'il y a une autre seance ce jour-la : il y est cite.
    principales = [s for s in du_plan or [] if not s["trajet"]] or list(du_plan or [])[:1]
    citees = [f"{s['heure'] or ''} {s['texte']}".strip() for s in du_plan or [] if s not in principales]
    surveillance = charge.etat(demain - datetime.timedelta(days=1)) if principales else None
    for i, s in enumerate(principales):
        out.append(seance_du_plan(s, etat, rouges, a_venir.count(s["sport"]), citees if i == 0 else (), surveillance, i == 0))
    simul = {"budget": debrief.SEANCES_DURES_MAX - len(etat["dures"]), "dures": set(etat["dures"]) | (
        {demain} if any(s["dure"] for s in du_plan or []) else set()), "decharge": etat["decharge"], "meme_semaine": True}
    return out + incomprises + [seance_complete(s, etat, simul, rouges, voyants, a_venir.count(s["sport"])) for s in ajoutees]


CONSIGNE_PHRASE = ("You are Navi, the user's personal assistant. Below is tomorrow's training session, computed by his hub (in French). "
                   "Write ONE or TWO short sentences IN ENGLISH: the one thing that matters most in this session and why, based ONLY "
                   "on these lines. Never change a duration, a target or a rest. No number that is not there, no greeting, no list, "
                   "no medical advice.")


def _agent_permis(r, note):
    """Le modele choisi peut-il lire cette seance ? (Sante et Agenda ouverts, et Notes si elle vient du coffre)"""
    prise = navi_agent.prise()
    return not navi_agent.FOURNISSEURS[r["fournisseur"]]["en_ligne"] or all(
        navi_prise.ouvert(prise, d) for d in ("sante", "agenda") + (("notes",) if note else ()))


def phrase(texte, note=False):
    """Un mot de Navi sous la seance, ou None. Avec le modele choisi si l'utilisateur l'a mis en service (et si « Sante » et
    « Agenda » peuvent sortir, et « Notes » si le texte vient du coffre), sinon avec la Navi locale si le PC de jeu est allume. Jamais bloquant."""
    r = navi_agent.reglages()
    if r["moteur"] == "agent" and not r.get("tout"):           # bouton « tout par l'API » : recap.commentaire l'appelle
        if _agent_permis(r, note):
            t = navi_agent.ecrire_seule(texte, CONSIGNE_PHRASE)
            if t:
                return t[:300]
        if not r["secours"]:
            return None
    t = recap.commentaire(texte, CONSIGNE_PHRASE)
    return t[:300] if t else None


def envoyer_veille(maintenant=None):
    """Envoie chaque seance de demain (une notification par seance) et l'ecrit dans le journal de Navi."""
    faits = []
    for s in seances_de_demain(maintenant):
        texte = s["texte"]
        mot = phrase(texte, s.get("note", False)) if lire_reglages()["phrase"] else None
        if mot and len(texte) + len(mot) + 12 <= NOTIF_MAX:
            texte += f"\n\n✦ Navi : {mot}"
        ok, info = _notifier(s["titre"], texte, "runner")
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO navi_action (tache, etat, titre, raison) VALUES ('veille', 'faite', %s, %s)", (s["titre"], texte))
            conn.commit()
        acces.noter("navi", "SEANCE", "/navi/seule", 200 if ok else 502, None)
        _journal_seance(s["titre"], texte)
        faits.append({"titre": s["titre"], "texte": texte, "notifie": ok, "info": str(info)[:200], "phrase": bool(mot)})
    return faits


def _journal_seance(titre, texte):
    """La seance entiere, dans la note du jour de Navi/Journal (navi._journal ne garde qu'une ligne courte)."""
    navi._journal(f"🏃 Séance envoyée : {titre}")
    try:
        rel = f"{navi.DOSSIER_JOURNAL}/Journal - {navi._aujourd_hui().isoformat()}.md"
        _, rel, actuel, _ = navi._lire_note_coffre(rel)
        if actuel:
            navi._ecrire_note_directe(rel, navi._ajouter_dans_section(actuel, "Séance de demain", f"### {titre}\n{texte}\n"))
    except Exception as e:
        print("Navi : séance non écrite dans le journal :", e)


# ---------------------------------------------------------------------------
# Boucle
# ---------------------------------------------------------------------------
def verifier(maintenant=None):
    """Appelee chaque minute : la meteo une fois par heure, la seance une fois par soir."""
    maintenant = maintenant or _maintenant()
    reg = lire_reglages()
    if navi_pause.en_pause():
        return None
    faits = {}
    cles = []
    if navi_pause.sport_suspendu():
        return faits
    if reg["meteo"] and HEURES_ACTIVES[0] <= maintenant.hour <= HEURES_ACTIVES[1]:
        cles.append(("meteo", f"seule-meteo:{maintenant.strftime('%Y-%m-%d %H')}", verifier_meteo))
    prevu = rappels._hm(reg["heure"], maintenant.date())
    if reg["veille"] and prevu <= maintenant < prevu + RETARD_MAX:
        cles.append(("veille", f"seule-veille:{maintenant.date().isoformat()}", envoyer_veille))
    for nom, cle, tache in cles:
        with connexion() as conn, conn.cursor() as cur:
            if rappels._deja(cur, cle):
                continue
        rappels._marquer(cle)
        try:
            faits[nom] = tache(maintenant)
        except Exception as e:                    # une tache en panne n'empeche pas l'autre
            print(f"Navi seule : tâche « {nom} » impossible :", str(e)[:300])
    return faits


def boucle():
    time.sleep(90)
    while True:
        try:
            verifier()
        except Exception as e:
            print("Navi seule : vérification impossible :", e)
        time.sleep(60 - datetime.datetime.now().second % 60 + 7)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
_LIBELLES_ETAT = {"ok": "rien à changer", "sans_meteo": "prévision absente", "laissee": "laissée telle quelle, tu as tranché",
                  "en_attente": "proposition en attente", "rien": "aucun meilleur créneau", "changer": "à changer au prochain passage"}


def _a_venir():
    maintenant, reg = _maintenant(), lire_reglages()
    seances = _a_examiner(maintenant)
    out = []
    for s in seances:
        occ = _occupations(maintenant.date(), s["jour"] + datetime.timedelta(days=7))
        d = decider(s, maintenant, occ, reg["home_trainer"])
        out.append({"titre": NOMS[s["sport"]], "quand": _quand(_place(s)), "meteo": _texte_meteo(d["meteo"]),
                    "probleme": " et ".join(d["raisons"]), "etat": _LIBELLES_ETAT[d["etat"]]
                    + (f" : {_quand(d['apres'])}" + ("" if d["direct"] else ", avec ton accord") if d["apres"] else "")})
    return out


def _historique(limite=30):
    out, maintenant = [], _maintenant()
    for aid, quand, tache, etat, statut, titre, avant, apres, raison in navi._requete(
            """SELECT a.id, a.quand, a.tache, a.etat, p.statut, a.titre, a.avant, a.apres, a.raison FROM navi_action a
               LEFT JOIN proposition p ON p.id = a.proposition_id ORDER BY a.id DESC LIMIT %s""", (limite,)):
        fait = etat == "faite" or (etat == "proposee" and statut == "acceptee")
        out.append({"id": aid, "quand": quand.astimezone(navi.FUSEAU).strftime("%d/%m à %H:%M"), "tache": tache, "titre": titre,
                    "avant": _quand(avant) if avant else None, "apres": _quand(apres) if apres else None, "raison": raison,
                    "etat": {"annulee": "annulé", "retiree": "retirée"}.get(etat) or (
                        {"en_attente": "en attente", "acceptee": "acceptée", "refusee": "refusée", "expiree": "expirée",
                         "echec": "échec"}.get(statut, "proposée") if etat == "proposee" else "fait"),
                    "annulable": bool(tache == "meteo" and fait and _debut(avant) > maintenant)})
    return out


def _debut(place):
    return datetime.datetime.fromisoformat(f"{place['jour']}T{place['heure']}")


def _etat():
    r, n = navi_agent.resume(), plan_sport.note()
    return {"pause": navi_pause.en_pause(), "suspendu": navi_pause.sport_suspendu(),
            "plan": {"note": n[0], "modifiee": n[2].strftime("%d/%m à %H:%M")} if n else None, "reglages": lire_reglages(), "historique": _historique(),
            "autres": {"recap": recap.lire_reglages(), "debrief": debrief.lire_reglages()},
            "phrase_par": r["modele"] if r["moteur"] == "agent" and not r["manque"] and _agent_permis(navi_agent.reglages(), bool(n)) else "la Navi locale, si le PC de jeu est allumé"}


@router.get("/api/navi/seule")
def seule_etat():
    return _etat()


@router.get("/api/navi/seule/seances")
def seule_seances():
    """A part : la meteo peut prendre quelques secondes."""
    auj = _maintenant().date()
    lu = plan_sport.lire(auj, auj + datetime.timedelta(days=6))
    semaine = [{"jour": navi._jour(j), "seances": [(f"{s['heure']} · " if s["heure"] else "") + s["texte"] for s in l],
                "incompris": lu["incompris"].get(j, [])} for j, l in sorted(lu["jours"].items())] if lu else []
    return {"seances": _a_venir(), "semaine": semaine}


@router.put("/api/navi/seule")
def seule_regler(payload: dict = Body(...)):
    r = lire_reglages()
    for k in DEFAUTS:
        if k != "heure" and k in payload:
            r[k] = bool(payload[k])
    for k, (_, mini, maxi) in NOMBRES.items():
        if k in payload:
            v = payload[k]
            if not isinstance(v, int) or isinstance(v, bool) or not mini <= v <= maxi:
                raise HTTPException(400, f"Valeur refusée : un nombre entier de {mini} à {maxi}.")
            r[k] = v
    if "heure" in payload:
        r["heure"] = rappels._heure(payload["heure"], None)
        if not r["heure"]:
            raise HTTPException(400, "Heure au format HH:MM.")
    debrief._ecrire_reglage(CLE_REGLAGE, json.dumps(r))
    if "suspendu" in payload:
        debrief._ecrire_reglage(navi_pause.CLE_SPORT, "oui" if payload["suspendu"] else "non")
        if payload["suspendu"]:
            _retirer_perimees(_maintenant())
    if "pause" in payload:
        debrief._ecrire_reglage(navi_pause.CLE, "oui" if payload["pause"] else "non")
    return _etat()


@router.post("/api/navi/seule/verifier")
def seule_verifier():
    if navi_pause.en_pause():
        raise HTTPException(409, "Navi est en pause : rien n'est changé.")
    if navi_pause.sport_suspendu():
        raise HTTPException(409, "Le sport est suspendu : rien n'est changé.")
    return {"faits": verifier_meteo()}


@router.get("/api/navi/seule/demain")
def seule_demain():
    return {"seances": seances_de_demain()}


@router.post("/api/navi/seule/demain/envoyer")
def seule_envoyer():
    return {"envoyees": envoyer_veille()}


@router.post("/api/navi/seule/actions/{action_id}/annuler")
def seule_annuler(action_id: int):
    """Retour en arriere : la seance reprend son ancienne place, et Navi n'y touche plus."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT a.etat, p.statut, a.evenement_id, a.avant, a.apres FROM navi_action a
                       LEFT JOIN proposition p ON p.id = a.proposition_id WHERE a.id=%s AND a.tache='meteo' FOR UPDATE OF a""", (action_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Changement introuvable.")
        etat, statut, eid, avant, apres = r
        if not (etat == "faite" or (etat == "proposee" and statut == "acceptee")):
            raise HTTPException(409, "Ce changement n'est pas en place : rien à annuler.")
        if _debut(avant) <= _maintenant():
            raise HTTPException(409, "L'ancien créneau est déjà passé.")
        if not _ecrire_place(cur, eid, apres, avant):
            raise HTTPException(409, "La séance a été modifiée ou supprimée depuis : change-la dans l'agenda.")
        cur.execute("UPDATE navi_action SET etat='annulee', annulee_le=now() WHERE id=%s", (action_id,))
        conn.commit()
    navi._journal(f"↩ Changement annulé par l'utilisateur : la séance revient au {_quand(avant)}")
    return _etat()
