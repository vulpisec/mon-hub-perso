"""
sport_fit.py — Module Sport de « Mon Hub Perso » : import et analyse des .fit

Principe : le hub ne reprend PAS les totaux calcules par l'appareil
(montre, compteur, appli...). Il relit les mesures brutes, seconde par seconde, et recalcule
lui-meme chaque indicateur avec une methode unique et documentee, pour que
toutes les seances soient comparables quel que soit l'appareil.
Les valeurs de l'appareil sont gardees a cote, pour comparaison.

Lot 25 : chaque seance peut porter un TYPE (technique, endurance, fractionne...,
propre a chaque sport) et un CONTENU (texte libre : ce qui a ete fait), saisis
dans la page ou par Navi. Natation : la frequence cardiaque n'est pas fiable sous
l'eau (la ceinture ne transmet pas, l'optique se trompe) ; les zones cardio ne sont
plus affichees et la charge devient FORFAITAIRE (duree x facteur selon le type).

Lot 60 : chaque seance peut porter un RESSENTI, donne par l'utilisateur : effort (1 a 10) et forme juste
apres (1 a 5). Il s'enregistre ici ; questions, reperes et notification sont dans ressenti.py.

Branche dans main.py comme les autres modules (app.include_router).

Dependances : garmin-fit-sdk (SDK FIT officiel Garmin) ; db.py (pool PostgreSQL partage).
"""

import os
import json
import math
import hashlib
import datetime
import threading

from fastapi import APIRouter, UploadFile, File, HTTPException, Body, Request
from fastapi.responses import FileResponse
from garmin_fit_sdk import Decoder, Stream

from db import connexion  # pool de connexions partage avec main.py
import corbeille
import sport_xml

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FIT_DIR = os.environ.get("SPORT_FIT_DIR", "/app/data/sport_fit")
TAILLE_MAX = 50 * 1024 * 1024        # 50 Mo par fichier : largement assez
VERSION_CALCUL = 3                    # a incrementer si la methode change (recalcul auto)
# Durees de la courbe de puissance (meilleure puissance moyenne tenue sur chaque duree).
DUREES_PUISSANCE = (1, 2, 3, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 420, 600,
                    900, 1200, 1800, 2700, 3600, 5400, 7200)
DUREES_TUILES = (5, 15, 60, 300, 600, 1200, 3600)
DISTANCES_RECORDS = (400, 1000, 3000, 5000, 10000, 21097.5, 42195)
# Course : meilleure distance couverte sur chaque duree (en mouvement). 6 min = demi-Cooper (VMA), 12 min = Cooper.
DUREES_VITESSE = (60, 180, 360, 600, 720, 1200, 1800, 3600, 5400, 7200)
VITESSE_COURSE_MAX = 8.0              # m/s : au-dela, artefact de distance (GPS), on ecarte
DISTANCES_NATATION = (50, 100, 200, 400, 800, 1000, 1500)
DISTANCES_PREDICTION = (5000, 10000, 21097.5, 42195)

PAUSE_MAX_S = 10.0                    # trou entre deux mesures = pause
SEUIL_MOUVEMENT = {                   # vitesse minimale pour etre « en mouvement » (m/s)
    "course": 0.5, "velo": 1.0, "natation": 0.1, "autre": 0.3,
}
POINTS_GRAPHE = 1200                  # points max envoyes a la page par courbe
POINTS_TRACE = 2500                   # points max du trace GPS

# Types de seance proposes pour chaque sport (lot 25). « trajet » = domicile-travail :
# compte dans la charge et le volume, mais pas dans les comparaisons ni dans le quota de la semaine.
TYPES_SEANCE = {
    "natation": ("technique", "endurance", "fractionné", "récup", "compétition"),
    "course": ("endurance", "fractionné", "sortie longue", "récup", "trajet", "compétition"),
    "velo": ("endurance", "fractionné", "sortie longue", "trajet", "compétition"),
    "autre": ("endurance", "fractionné", "récup", "compétition"),
}
CONTENU_MAX = 2000                    # caracteres du contenu d'une seance
# Natation : charge forfaitaire = minutes x facteur (equivalent d'une zone cardio moyenne),
# la frequence cardiaque mesuree sous l'eau n'etant pas fiable.
CHARGE_NATATION = {"technique": 1.5, "récup": 1.5, "endurance": 2.0, "fractionné": 3.0, "compétition": 3.0}
CHARGE_NATATION_DEFAUT = 2.0
# Ressenti (lot 60). Echelle d'effort de Foster (CR-10) : une note par mot, la meme partout.
EFFORTS = ("très facile", "facile", "modéré", "un peu dur", "dur", "dur", "très dur", "très dur", "extrême", "maximal")
FORMES = ("très basse", "basse", "normale", "bonne", "excellente")

router = APIRouter(prefix="/api/sport")

_init_ok = False
_init_verrou = threading.Lock()


def _init_tables():
    """Preparation au premier appel : dossier des .fit et recalcul eventuel.
    Les tables elles-memes sont creees par migrations.py (etape 2)."""
    global _init_ok
    if _init_ok:
        return
    with _init_verrou:
        if _init_ok:
            return
        os.makedirs(FIT_DIR, exist_ok=True)
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM fit_seance WHERE version_calcul < %s", (VERSION_CALCUL,))
            anciennes = cur.fetchone()[0]
        _init_ok = True
    if anciennes:
        # Methode de calcul mise a jour : on relit les anciens .fit en tache de fond.
        threading.Thread(target=_recalculer, kwargs={"seulement_anciennes": True}, daemon=True).start()

# ---------------------------------------------------------------------------
# Petits outils numeriques
# ---------------------------------------------------------------------------
def _num(v):
    """Nombre fini ou None."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(v, n=1):
    return None if v is None else round(v, n)


def _mediane(valeurs):
    v = sorted(x for x in valeurs if x is not None)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def _moyenne_glissante(vals, fenetre):
    """Moyenne glissante centree, en ignorant les None."""
    n = len(vals)
    out = [None] * n
    demi = fenetre // 2
    for i in range(n):
        a, b = max(0, i - demi), min(n, i + demi + 1)
        bloc = [x for x in vals[a:b] if x is not None]
        out[i] = sum(bloc) / len(bloc) if bloc else None
    return out


def _haversine(lat1, lon1, lat2, lon2):
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _semicercles(v):
    v = _num(v)
    if v is None:
        return None
    deg = v * 180.0 / 2 ** 31
    return deg if -180 <= deg <= 180 else None


def _famille(sport):
    s = (sport or "").lower()
    if s in ("running", "walking", "hiking"):
        return "course"
    if s in ("cycling", "e_biking"):
        return "velo"
    if s == "swimming":
        return "natation"
    return "autre"


LIBELLES_SPORT = {
    "course": "Course", "velo": "Vélo", "natation": "Natation", "autre": "Autre",
}
LIBELLES_SOUS_SPORT = {
    "treadmill": "tapis", "trail": "trail", "track": "piste", "street": "route",
    "road": "route", "mountain": "VTT", "gravel_cycling": "gravel",
    "indoor_cycling": "home-trainer", "virtual_activity": "virtuel",
    "spin": "spinning", "lap_swimming": "piscine", "open_water": "eau libre",
    "cyclocross": "cyclo-cross", "track_cycling": "piste",
}


# ---------------------------------------------------------------------------
# 1) Lecture et nettoyage du fichier
# ---------------------------------------------------------------------------
def _lire_messages(data):
    if sport_xml.est_xml(data):
        return sport_xml.lire(data), [], True
    stream = Stream.from_byte_array(bytearray(data))
    dec = Decoder(stream)
    if not dec.is_fit():
        raise ValueError("Ce fichier n'est pas un fichier FIT valide.")
    integre = dec.check_integrity()
    stream = Stream.from_byte_array(bytearray(data))
    dec = Decoder(stream)
    messages, erreurs = dec.read(
        apply_scale_and_offset=True, convert_datetimes_to_dates=True,
        convert_types_to_strings=True, enable_crc_check=False,
        expand_sub_fields=True, expand_components=True, merge_heart_rates=True,
    )
    return messages, erreurs, integre


def _appareil(messages):
    for d in messages.get("device_info_mesgs", []) or []:
        if d.get("device_index") == "creator" and d.get("product_name"):
            return str(d["product_name"])
    for f in messages.get("file_id_mesgs", []) or []:
        fab = f.get("manufacturer")
        prod = f.get("product_name") or f.get("garmin_product") or f.get("product")
        if fab:
            return (str(fab) + (" " + str(prod) if prod not in (None, 0, "0") else "")).strip()
    return None


def _depuis_appareil(session):
    """Totaux annonces par l'appareil (pour comparaison uniquement)."""
    if not session:
        return {}
    v = lambda k: _num(session.get(k))
    vit = v("enhanced_avg_speed") or v("avg_speed")
    return {
        "distance_m": v("total_distance"),
        "duree_totale_s": v("total_elapsed_time"),
        "duree_chrono_s": v("total_timer_time"),
        "vitesse_moy": vit,
        "fc_moy": v("avg_heart_rate"),
        "fc_max": v("max_heart_rate"),
        "puissance_moy": v("avg_power"),
        "puissance_np": v("normalized_power"),
        "tss": v("training_stress_score"),
        "if": v("intensity_factor"),
        "ftp": v("threshold_power"),
        "kcal": v("total_calories"),
        "d_plus": v("total_ascent"),
        "d_moins": v("total_descent"),
    }


def _nettoyer_fc(fc):
    """Supprime les valeurs impossibles et les pics isoles (artefacts capteur)."""
    fc = [x if (x is not None and 30 <= x <= 240) else None for x in fc]
    out = list(fc)
    for i, x in enumerate(fc):
        if x is None:
            continue
        voisins = [fc[j] for j in range(max(0, i - 3), min(len(fc), i + 4)) if j != i]
        m = _mediane(voisins)
        if m is not None and abs(x - m) > 25:
            out[i] = None
    return out


def _deniveles(alt, seuil=3.0):
    """D+ / D- par extremums : on suit chaque montee jusqu'a son sommet et chaque
    descente jusqu'a son creux, et on ne valide un changement de sens que s'il
    depasse le seuil. Le bruit de l'altimetre ou du GPS (petites oscillations)
    est ainsi ignore, sans rogner les vraies bosses."""
    vals = [a for a in alt if a is not None]
    if len(vals) < 2:
        return 0.0, 0.0
    plus = moins = 0.0
    ref = cand = vals[0]
    sens = 0                       # 0 = indetermine, 1 = montee, -1 = descente
    for a in vals[1:]:
        if sens >= 0:
            if a > cand:
                cand = a
            elif cand - a >= seuil:
                plus += cand - ref
                ref, cand, sens = cand, a, -1
                continue
            if sens == 0 and ref - a >= seuil:
                ref, cand, sens = ref, a, -1
                continue
        if sens < 0:
            if a < cand:
                cand = a
            elif a - cand >= seuil:
                moins += ref - cand
                ref, cand, sens = cand, a, 1
    if sens >= 0:
        plus += max(0.0, cand - ref)
    else:
        moins += max(0.0, ref - cand)
    return plus, moins


def _serie_records(messages, famille):
    recs = [r for r in (messages.get("record_mesgs") or []) if r.get("timestamp")]
    recs.sort(key=lambda r: r["timestamp"])
    uniques, vu = [], set()
    for r in recs:
        if r["timestamp"] in vu:
            continue
        vu.add(r["timestamp"])
        uniques.append(r)
    if not uniques:
        return None
    t0 = uniques[0]["timestamp"]
    s = {k: [] for k in ("t", "lat", "lon", "dist", "vit", "alt", "fc", "pw", "cad", "temp")}
    for r in uniques:
        s["t"].append((r["timestamp"] - t0).total_seconds())
        lat, lon = _semicercles(r.get("position_lat")), _semicercles(r.get("position_long"))
        if lat is not None and lon is not None and abs(lat) > 1e-6 and abs(lon) > 1e-6:
            s["lat"].append(lat); s["lon"].append(lon)
        else:
            s["lat"].append(None); s["lon"].append(None)
        s["dist"].append(_num(r.get("distance")))
        vit = _num(r.get("enhanced_speed"))
        s["vit"].append(vit if vit is not None else _num(r.get("speed")))
        alt = _num(r.get("enhanced_altitude"))
        s["alt"].append(alt if alt is not None else _num(r.get("altitude")))
        s["fc"].append(_num(r.get("heart_rate")))
        pw = _num(r.get("power"))
        s["pw"].append(pw if (pw is None or 0 <= pw <= 2500) else None)
        cad = _num(r.get("cadence"))
        if cad is not None and famille == "course":
            # En course, le FIT stocke des foulees/min : on convertit en pas/min.
            cad = (cad + (_num(r.get("fractional_cadence")) or 0)) * 2
        s["cad"].append(cad)
        s["temp"].append(_num(r.get("temperature")))
    return t0, s


def _completer_distance(s):
    """Distance cumulee : celle mesuree par l'appareil (capteur ou GPS filtre par
    l'appareil) ; si absente, recalculee depuis le GPS en ecartant les sauts."""
    n = len(s["t"])
    if sum(1 for d in s["dist"] if d is not None) > n * 0.5:
        out, dernier = [], 0.0
        for d in s["dist"]:
            if d is not None and d >= dernier:
                dernier = d
            out.append(dernier)
        return out, "appareil"
    out, total, prec = [], 0.0, None
    for i in range(n):
        la, lo = s["lat"][i], s["lon"][i]
        if la is not None and prec is not None:
            d = _haversine(prec[1], prec[2], la, lo)
            dt = s["t"][i] - prec[0]
            if dt > 0 and d / dt < 40:      # au-dela de 144 km/h : saut GPS
                total += d
        if la is not None:
            prec = (s["t"][i], la, lo)
        out.append(total)
    return out, "gps"


def _courbe_vitesse(tm, dist, duree_mouv):
    """Course : pour chaque duree, la plus grande distance couverte en continu
    (temps en mouvement, interpolation au franchissement). [[duree_s, distance_m], ...]"""
    n, out = len(tm), []
    for duree in DUREES_VITESSE:
        if duree > (duree_mouv or 0):
            break
        best, j = 0.0, 0
        for i in range(n):
            j = max(j, i + 1)
            while j < n - 1 and tm[j] - tm[i] < duree:
                j += 1
            if j >= n or tm[j] - tm[i] < duree:
                break
            a, b = tm[j - 1] - tm[i], tm[j] - tm[i]
            f = (duree - a) / (b - a) if b > a else 1
            d = dist[j - 1] + f * (dist[j] - dist[j - 1]) - dist[i]
            if d > best:
                best = d
        if 0 < best <= duree * VITESSE_COURSE_MAX:
            out.append([duree, round(best, 1)])
    return out


def _analyser_continu(messages, famille, sous_sport):
    """Course, velo et autres sports a enregistrement seconde par seconde."""
    res = _serie_records(messages, famille)
    if res is None:
        raise ValueError("Le fichier ne contient aucune mesure (record).")
    t0, s = res
    n = len(s["t"])
    dist, source_dist = _completer_distance(s)
    s["fc"] = _nettoyer_fc(s["fc"])

    # Vitesse : celle mesuree, ou deduite de la distance si absente.
    vit = list(s["vit"])
    if sum(1 for v in vit if v is not None) < n * 0.5:
        vit = [None] + [
            (dist[i] - dist[i - 1]) / (s["t"][i] - s["t"][i - 1])
            if s["t"][i] > s["t"][i - 1] else None for i in range(1, n)
        ]
    vit_liss = _moyenne_glissante(vit, 5)
    a_vitesse = any(v is not None and v > 0 for v in vit)

    # Mouvement : segment (i-1 -> i) compte si pas de pause et vitesse suffisante.
    seuil = SEUIL_MOUVEMENT.get(famille, 0.3)
    mouv = [False] * n
    enreg = [False] * n
    dt = [0.0] * n
    for i in range(1, n):
        d = s["t"][i] - s["t"][i - 1]
        dt[i] = d
        if 0 < d <= PAUSE_MAX_S:
            enreg[i] = True
            if not a_vitesse:
                mouv[i] = True
            else:
                v = vit_liss[i]
                mouv[i] = v is not None and v >= seuil
    duree_totale = s["t"][-1] - s["t"][0]
    duree_chrono = sum(dt[i] for i in range(n) if enreg[i])
    duree_mouv = sum(dt[i] for i in range(n) if mouv[i])

    # Temps en mouvement cumule (axe des graphes et des splits).
    tm, cumul = [], 0.0
    for i in range(n):
        if mouv[i]:
            cumul += dt[i]
        tm.append(cumul)

    def moy_ponderee(vals, filtre=None, exclure_zero=False):
        num = den = 0.0
        for i in range(1, n):
            if not mouv[i]:
                continue
            v = vals[i]
            if v is None or (exclure_zero and v <= 0):
                continue
            if filtre and not filtre(i):
                continue
            num += v * dt[i]
            den += dt[i]
        return num / den if den > 0 else None

    distance = dist[-1] - dist[0] if n else 0.0
    vitesse_moy = distance / duree_mouv if duree_mouv > 0 else None
    vit_max = max((v for v in vit_liss if v is not None), default=None)

    fc_vals = [x for x in s["fc"] if x is not None]
    fc_couverture = len(fc_vals) / n if n else 0
    fc_moy = moy_ponderee(s["fc"])
    fc_max = max(fc_vals) if fc_vals else None

    # Altitude lissee puis denivele avec hysteresis.
    a_alt = sum(1 for a in s["alt"] if a is not None) > n * 0.5
    alt_liss = _moyenne_glissante(s["alt"], 7) if a_alt else [None] * n
    d_plus, d_moins = _deniveles(alt_liss) if a_alt else (None, None)

    # Puissance.
    a_pw = sum(1 for p in s["pw"] if p is not None) > n * 0.3
    pw = [p if p is not None else 0.0 for p in s["pw"]] if a_pw else [None] * n
    pw_moy = pw_moy_ped = pw_np = travail = pw_max = None
    pw_1hz = []
    if a_pw:
        pw_moy = moy_ponderee(pw)
        pw_moy_ped = moy_ponderee(pw, exclure_zero=True)
        travail = sum(pw[i] * dt[i] for i in range(1, n) if enreg[i]) / 1000.0
        # Serie a 1 Hz sans les pauses, pour NP et meilleurs efforts.
        for i in range(1, n):
            if enreg[i]:
                pw_1hz.extend([pw[i]] * max(1, int(round(dt[i]))))
        if len(pw_1hz) >= 30:
            fen, somme, quart = 30, sum(pw_1hz[:30]), []
            quart.append((somme / fen) ** 4)
            for i in range(30, len(pw_1hz)):
                somme += pw_1hz[i] - pw_1hz[i - 30]
                quart.append((somme / fen) ** 4)
            pw_np = (sum(quart) / len(quart)) ** 0.25
        pw_max = max(pw_1hz) if pw_1hz else None

    a_cad = sum(1 for c in s["cad"] if c is not None) > n * 0.3
    cad_moy = moy_ponderee(s["cad"], exclure_zero=True) if a_cad else None
    temp_vals = [x for x in s["temp"] if x is not None]

    # Courbe de puissance : meilleure moyenne tenue sur chaque duree (serie 1 Hz).
    courbe_pw = []
    for duree in DUREES_PUISSANCE:
        if len(pw_1hz) >= duree:
            somme = sum(pw_1hz[:duree])
            best = somme
            for i in range(duree, len(pw_1hz)):
                somme += pw_1hz[i] - pw_1hz[i - duree]
                if somme > best:
                    best = somme
            courbe_pw.append([duree, round(best / duree)])
    meilleurs_pw = [{"duree_s": d_, "watts": w_} for d_, w_ in courbe_pw if d_ in DUREES_TUILES]

    # Histogramme FC (secondes en mouvement par bpm) : sert aux zones et a la charge
    # sans relire toute la serie, et suit automatiquement les changements de reglages.
    hist_fc = {}
    for i in range(1, n):
        if mouv[i] and s["fc"][i] is not None:
            k = str(int(round(s["fc"][i])))
            hist_fc[k] = round(hist_fc.get(k, 0) + dt[i], 1)

    # Meilleurs temps sur distance (course) : deux curseurs sur distance / temps en mouvement.
    meilleurs_dist = []
    if famille == "course" and distance > 0:
        for cible in DISTANCES_RECORDS:
            if cible > distance:
                break
            best, j = None, 0
            for i in range(n):
                while j < n - 1 and dist[j] - dist[i] < cible:
                    j += 1
                if dist[j] - dist[i] < cible:
                    break
                # interpolation lineaire du temps exact au franchissement
                d0, d1 = dist[j - 1] - dist[i], dist[j] - dist[i]
                f = (cible - d0) / (d1 - d0) if d1 > d0 else 1
                t = (tm[j - 1] + f * (tm[j] - tm[j - 1])) - tm[i]
                if t > 0 and (best is None or t < best):
                    best = t
            if best:
                meilleurs_dist.append({"distance_m": cible, "temps_s": round(best, 1)})

    # Splits par kilometre.
    splits = []
    if distance >= 200 and famille in ("course", "velo", "autre"):
        pas = 1000.0
        bornes, km = [0], 1
        for i in range(1, n):
            while dist[i] - dist[0] >= km * pas:
                bornes.append(i); km += 1
        if dist[-1] - dist[0] - (km - 1) * pas >= 100:
            bornes.append(n - 1)
        for k in range(1, len(bornes)):
            a, b = bornes[k - 1], bornes[k]
            dd = dist[b] - dist[a]
            tt = tm[b] - tm[a]
            idx = range(a + 1, b + 1)
            fcs = [(s["fc"][i], dt[i]) for i in idx if mouv[i] and s["fc"][i] is not None]
            pws = [(pw[i], dt[i]) for i in idx if mouv[i] and a_pw]
            cads = [(s["cad"][i], dt[i]) for i in idx if mouv[i] and s["cad"][i]]
            moy = lambda l: (sum(v * w for v, w in l) / sum(w for _, w in l)) if l and sum(w for _, w in l) > 0 else None
            sp, sm = _deniveles(alt_liss[a:b + 1]) if a_alt else (None, None)
            splits.append({
                "km": k, "distance_m": round(dd), "temps_s": round(tt, 1),
                "vitesse": dd / tt if tt > 0 else None,
                "fc_moy": _r(moy(fcs), 0), "puissance_moy": _r(moy(pws), 0),
                "cadence_moy": _r(moy(cads), 0),
                "d_plus": _r(sp, 0), "d_moins": _r(sm, 0),
            })

    # Tours enregistres par l'appareil (bouton « tour » ou tour auto).
    tours = []
    for lap in messages.get("lap_mesgs") or []:
        tours.append({
            "debut": lap.get("start_time").isoformat() if lap.get("start_time") else None,
            "duree_s": _num(lap.get("total_timer_time")),
            "distance_m": _num(lap.get("total_distance")),
            "declencheur": lap.get("lap_trigger"),
        })

    # Trace GPS allegee : on garde un point des qu'il est a plus de 5 m du precedent.
    trace, dernier = [], None
    for i in range(n):
        la, lo = s["lat"][i], s["lon"][i]
        if la is None:
            continue
        if dernier is None or _haversine(dernier[0], dernier[1], la, lo) >= 5:
            trace.append([round(la, 6), round(lo, 6)])
            dernier = (la, lo)
    if len(trace) > POINTS_TRACE:
        pas_t = len(trace) / POINTS_TRACE
        trace = [trace[int(k * pas_t)] for k in range(POINTS_TRACE)] + [trace[-1]]

    resume = {
        "distance_m": _r(distance, 1), "source_distance": source_dist,
        "duree_totale_s": _r(duree_totale, 0), "duree_chrono_s": _r(duree_chrono, 0),
        "duree_mouvement_s": _r(duree_mouv, 0),
        "vitesse_moy": vitesse_moy, "vitesse_max": vit_max,
        "fc_moy": _r(fc_moy, 0), "fc_max": _r(fc_max, 0), "fc_couverture": _r(fc_couverture, 3),
        "d_plus": _r(d_plus, 0), "d_moins": _r(d_moins, 0),
        "alt_min": _r(min((a for a in alt_liss if a is not None), default=None), 0),
        "alt_max": _r(max((a for a in alt_liss if a is not None), default=None), 0),
        "puissance_moy": _r(pw_moy, 0), "puissance_moy_pedalage": _r(pw_moy_ped, 0),
        "puissance_np": _r(pw_np, 0), "puissance_max": _r(pw_max, 0),
        "travail_kj": _r(travail, 0),
        "vi": _r(pw_np / pw_moy, 2) if (pw_np and pw_moy) else None,
        "cadence_moy": _r(cad_moy, 0),
        "temperature_moy": _r(sum(temp_vals) / len(temp_vals), 1) if temp_vals else None,
        "gps": bool(trace), "nb_mesures": n,
        "meilleurs_puissance": meilleurs_pw, "meilleurs_temps": meilleurs_dist,
        "courbe_puissance": courbe_pw, "hist_fc": hist_fc,
        "courbe_vitesse": _courbe_vitesse(tm, dist, duree_mouv) if famille == "course" else [],
    }
    if a_pw and travail:
        # Energie depensee depuis le travail mecanique : rendement brut ~24 %
        # -> 1 kJ mecanique ~ 1 kcal depensee. Methode de reference en cyclisme.
        resume["kcal_calculees"] = round(travail / (4.184 * 0.24))

    # Serie conservee pour les graphes et les calculs dependant des reglages.
    serie = {
        "t": [_r(x, 1) for x in s["t"]], "tm": [_r(x, 1) for x in tm],
        "dist": [_r(x, 1) for x in dist], "vit": [_r(x, 3) for x in vit_liss],
        "fc": s["fc"], "pw": pw if a_pw else None, "cad": s["cad"] if a_cad else None,
        "alt": [_r(x, 1) for x in alt_liss] if a_alt else None,
        "lat": [_r(x, 6) for x in s["lat"]], "lon": [_r(x, 6) for x in s["lon"]],
        "mouv": [1 if m else 0 for m in mouv], "dt": [_r(x, 2) for x in dt],
        "splits": splits, "tours": tours, "trace": trace,
    }
    return t0, resume, serie


BASSIN_DEFAUT = 25.0                  # taille de bassin supposee quand le fichier ne la donne pas
BORNES_SAISIE = {"distance_m": (25, 20000), "longueur_bassin_m": (10, 100)}


def _hist_fc_records(messages):
    """Histogramme FC (secondes par bpm) depuis les mesures seconde par seconde,
    trous de plus de PAUSE_MAX_S exclus. Sert aux zones et a la charge des seances
    sans serie continue (natation). Renvoie (histogramme, valeurs FC valides, nb mesures)."""
    recs = sorted((r for r in (messages.get("record_mesgs") or []) if r.get("timestamp")),
                  key=lambda r: r["timestamp"])
    fc = _nettoyer_fc([_num(r.get("heart_rate")) for r in recs])
    hist = {}
    for i in range(1, len(recs)):
        dt = (recs[i]["timestamp"] - recs[i - 1]["timestamp"]).total_seconds()
        if 0 < dt <= PAUSE_MAX_S and fc[i] is not None:
            k = str(int(round(fc[i])))
            hist[k] = round(hist.get(k, 0) + dt, 1)
    return hist, [x for x in fc if x is not None], len(recs)


def _bassin_du_fichier(session):
    """Taille du bassin : champ standard pool_length, sinon le champ developpeur 19
    de certaines applis (vu a 25 sur un fichier reel), sinon 25 m par defaut."""
    b = _num(session.get("pool_length"))
    if b and 10 <= b <= 100:
        return b, "fichier"
    dev = session.get("developer_fields") or {}
    b = _num(dev.get(19, dev.get("19")))
    if b and 10 <= b <= 100:
        return b, "appli"
    return BASSIN_DEFAUT, "defaut"


def _appliquer_saisie(resume, saisie):
    """Natation sans longueurs : la distance (et au besoin le bassin) est saisie a la main.
    Recalcule allure, vitesse et nombre de longueurs a partir de la duree du fichier
    (pauses comprises : le fichier ne distingue pas nage et repos)."""
    if not resume.get("sans_longueurs"):
        return resume
    saisie = {k: v for k, v in (saisie or {}).items() if k in BORNES_SAISIE and v is not None}
    bassin = saisie.get("longueur_bassin_m") or resume.get("longueur_bassin_fichier") or BASSIN_DEFAUT
    dist = saisie.get("distance_m")
    t = resume.get("duree_mouvement_s")
    resume.update({
        "saisie": saisie, "longueur_bassin_m": bassin, "distance_m": dist,
        "nb_longueurs": round(dist / bassin) if dist and bassin else None,
        "allure_100m_s": _r(t / dist * 100, 1) if dist and t else None,
        "vitesse_moy": dist / t if dist and t else None,
        "distance_a_saisir": not dist,
    })
    return resume


def _temps_natation(messages, session):
    """(debut, duree en s) d'une natation sans longueurs : le resume de la seance, sinon les tours,
    sinon l'ecart entre la premiere et la derniere mesure, sinon l'heure de fin du resume."""
    tours = messages.get("lap_mesgs") or []
    heures = sorted(r["timestamp"] for r in (messages.get("record_mesgs") or []) if r.get("timestamp"))
    debut = (session.get("start_time") or next((x["start_time"] for x in tours if x.get("start_time")), None)
             or (heures[0] if heures else None))
    duree = _num(session.get("total_timer_time")) or _num(session.get("total_elapsed_time"))
    if not duree:
        duree = sum(_num(x.get("total_timer_time")) or _num(x.get("total_elapsed_time")) or 0 for x in tours)
    if not duree and len(heures) > 1:
        duree = (heures[-1] - heures[0]).total_seconds()
    if not duree and debut and session.get("timestamp"):
        duree = (session["timestamp"] - debut).total_seconds()
    return debut, (duree if duree and duree > 0 else None)


def _natation_sans_longueurs(messages, session):
    """Piscine sans messages « length » (ex. appli de sport sur le telephone, sans capteur
    de natation) : on garde la duree, la FC et les calories ; la distance est a saisir."""
    hist, hr, n = _hist_fc_records(messages)
    debut, duree = _temps_natation(messages, session)
    if not duree:
        raise ValueError("Fichier de natation sans longueurs ni durée exploitable.")
    bassin, source_bassin = _bassin_du_fichier(session)
    resume = {
        "sans_longueurs": True, "source_distance": "saisie",
        "longueur_bassin_fichier": bassin, "source_bassin": source_bassin,
        "duree_mouvement_s": _r(duree, 0), "duree_chrono_s": _r(duree, 0), "duree_repos_s": None,
        "duree_totale_s": _r(_num(session.get("total_elapsed_time")) or duree, 0),
        "fc_moy": _r(sum(hr) / len(hr), 0) if hr else _num(session.get("avg_heart_rate")),
        "fc_max": max(hr) if hr else _num(session.get("max_heart_rate")),
        "fc_couverture": _r(len(hr) / n, 3) if n else None,
        "hist_fc": hist, "nages": {}, "gps": False, "nb_mesures": n,
    }
    _appliquer_saisie(resume, None)
    return debut, resume, {"longueurs": []}


def _natation_en_piscine(messages, sous_sport):
    """Une natation est lue comme une seance de piscine si l'appareil le dit, s'il a compte des
    longueurs, ou s'il n'a mesure ni position ni distance (lot 47 : une appli peut noter « natation »
    sans preciser « piscine » ; ces fichiers etaient refuses, ou importes avec 0 m)."""
    if sous_sport == "lap_swimming" or messages.get("length_mesgs"):
        return True
    return not any(r.get("position_lat") is not None or (_num(r.get("distance")) or 0) > 0
                   for r in messages.get("record_mesgs") or [])


def _analyser_natation(messages, sous_sport):
    """Natation en piscine : analyse longueur par longueur (messages « length »)."""
    session = (messages.get("session_mesgs") or [{}])[0]
    if not any(True for _ in (messages.get("length_mesgs") or [])):
        return _natation_sans_longueurs(messages, session)
    longueur_bassin = _num(session.get("pool_length"))
    longueurs = []
    for ln in messages.get("length_mesgs") or []:
        duree = _num(ln.get("total_timer_time")) or _num(ln.get("total_elapsed_time"))
        actif = (ln.get("length_type") or "active") == "active"
        coups = _num(ln.get("total_strokes"))
        longueurs.append({
            "debut": ln.get("start_time").isoformat() if ln.get("start_time") else None,
            "duree_s": _r(duree, 1), "active": actif,
            "coups": _r(coups, 0), "nage": ln.get("swim_stroke"),
            "swolf": _r(duree + coups, 0) if (actif and duree and coups) else None,
        })
    actives = [l for l in longueurs if l["active"] and l["duree_s"]]
    if not actives:          # que du repos, ou des longueurs sans duree : la distance sera saisie
        return _natation_sans_longueurs(messages, session)
    debut = messages["session_mesgs"][0].get("start_time") if messages.get("session_mesgs") else None
    t_actif = sum(l["duree_s"] for l in actives)
    t_repos = sum(l["duree_s"] or 0 for l in longueurs if not l["active"])
    distance = len(actives) * longueur_bassin if longueur_bassin else None
    if longueur_bassin:
        for l in longueurs:
            if l["active"] and l["duree_s"]:
                l["allure_100m_s"] = _r(l["duree_s"] / longueur_bassin * 100, 1)
    # Meilleurs temps sur distance : longueurs actives consecutives (un repos coupe la serie).
    meilleurs_nat = []
    if longueur_bassin:
        blocs, courant = [], []
        for l in longueurs:
            if l["active"] and l["duree_s"]:
                courant.append(l["duree_s"])
            elif courant:
                blocs.append(courant)
                courant = []
        if courant:
            blocs.append(courant)
        for cible in DISTANCES_NATATION:
            k = round(cible / longueur_bassin)
            if k < 1 or abs(k * longueur_bassin - cible) > 0.5:
                continue
            best = None
            for b in blocs:
                if len(b) < k:
                    continue
                somme = sum(b[:k])
                mini = somme
                for i in range(k, len(b)):
                    somme += b[i] - b[i - k]
                    mini = min(mini, somme)
                best = mini if best is None else min(best, mini)
            if best:
                meilleurs_nat.append({"distance_m": cible, "temps_s": round(best, 1)})
    swolfs = [l["swolf"] for l in actives if l["swolf"]]
    coups = [l["coups"] for l in actives if l["coups"]]
    nages = {}
    for l in actives:
        nages[l["nage"] or "inconnue"] = nages.get(l["nage"] or "inconnue", 0) + 1
    hist, hr, _n = _hist_fc_records(messages)
    resume = {
        "hist_fc": hist,
        "distance_m": distance, "longueur_bassin_m": longueur_bassin,
        "nb_longueurs": len(actives), "duree_mouvement_s": _r(t_actif, 0),
        "duree_repos_s": _r(t_repos, 0),
        "duree_totale_s": _r(_num(session.get("total_elapsed_time")), 0),
        "allure_100m_s": _r(t_actif / distance * 100, 1) if distance else None,
        "vitesse_moy": distance / t_actif if distance and t_actif else None,
        "swolf_moy": _r(sum(swolfs) / len(swolfs), 1) if swolfs else None,
        "coups_par_longueur": _r(sum(coups) / len(coups), 1) if coups else None,
        "nages": nages, "fc_moy": _r(sum(hr) / len(hr), 0) if hr else None,
        "fc_max": max(hr) if hr else None, "gps": False,
        "meilleurs_natation": meilleurs_nat,
    }
    serie = {"longueurs": longueurs}
    return debut, resume, serie


def analyser_fit(data):
    """Point d'entree : bytes du .fit -> (infos, resume, serie). Fonction pure."""
    messages, erreurs, integre = _lire_messages(data)
    session = (messages.get("session_mesgs") or [None])[0]
    sport_msg = (messages.get("sport_mesgs") or [{}])[0]
    sport = (session or {}).get("sport") or sport_msg.get("sport") or "generic"
    sous_sport = (session or {}).get("sub_sport") or sport_msg.get("sub_sport") or "generic"
    famille = _famille(sport)
    if famille == "autre" and sport == "generic" and messages.get("length_mesgs"):
        famille = "natation"                 # resume absent, mais des longueurs : c'est de la piscine
    if famille == "natation" and _natation_en_piscine(messages, sous_sport):
        debut, resume, serie = _analyser_natation(messages, sous_sport)
    else:
        debut, resume, serie = _analyser_continu(messages, famille, sous_sport)
    if session and session.get("start_time"):
        debut = session["start_time"]
    resume["appareil_dit"] = _depuis_appareil(session)
    resume["avertissements_lecture"] = []
    if not integre:
        resume["avertissements_lecture"].append("Contrôle d'intégrité (CRC) en échec : fichier peut-être tronqué.")
    if erreurs:
        resume["avertissements_lecture"].append("Erreurs de lecture : " + "; ".join(str(e) for e in erreurs)[:300])
    infos = {
        "sport": famille, "sport_fit": sport, "sous_sport": sous_sport,
        "appareil": _appareil(messages),
        "debut": debut.isoformat() if isinstance(debut, datetime.datetime) else None,
    }
    return infos, resume, serie


# ---------------------------------------------------------------------------
# 2) Calculs qui dependent des reglages (FC max/repos, FTP) — faits a la lecture,
#    pour que changer un reglage mette a jour toutes les seances.
# ---------------------------------------------------------------------------
def _parametres(cur):
    cur.execute("SELECT cle, valeur FROM reglage WHERE cle LIKE 'sport_%'")
    p = {k: _num(v) for k, v in cur.fetchall()}
    return {"fc_max": p.get("sport_fc_max"), "fc_repos": p.get("sport_fc_repos"),
            "ftp": p.get("sport_ftp"), "fc_repos_auto": bool(p.get("sport_fc_repos_auto"))}


# FC de repos mesuree pendant les nuits (lot 32) : pour chaque nuit, la plus basse des moyennes
# sur 5 min enregistrees par la montre (montre_sommeil.fc_samples) ; FC de repos = mediane de ces
# minimums sur les 14 dernieres nuits (une nuit agitee ou malade ne fausse pas le resultat).
# La nuit, immobile, le capteur optique est fiable (son ecart de ~20 bpm concerne le mouvement).
FC_REPOS_NUITS = 14
FC_REPOS_MIN_NUITS = 3


def fc_repos_nuits(cur):
    """{"bpm", "nuits", "du", "au"} ou None (moins de 3 nuits avec des mesures)."""
    cur.execute("SELECT to_regclass('montre_sommeil')")
    if not cur.fetchone()[0]:
        return None
    cur.execute("SELECT date, fc_samples FROM montre_sommeil WHERE fc_samples IS NOT NULL "
                "ORDER BY date DESC LIMIT %s", (FC_REPOS_NUITS,))
    minimums = []
    for jour, ech in cur.fetchall():
        valeurs = []
        for e in ech or []:
            v = _num(e[1]) if isinstance(e, (list, tuple)) and len(e) == 2 else None
            if v is not None and 25 <= v <= 150:
                valeurs.append(v)
        if valeurs:
            minimums.append((jour, min(valeurs)))
    if len(minimums) < FC_REPOS_MIN_NUITS:
        return None
    vals = sorted(v for _, v in minimums)
    n = len(vals)
    med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    return {"bpm": int(round(med)), "nuits": n, "du": min(j for j, _ in minimums).isoformat(),
            "au": max(j for j, _ in minimums).isoformat()}


def maj_fc_repos_auto():
    """Apres une synchro de la montre : si le mode automatique est choisi, la FC de repos des reglages
    prend la valeur mesuree la nuit (zones de Karvonen et charge de toutes les seances suivent).
    Renvoie la nouvelle valeur, ou None si rien n'a change."""
    with connexion() as conn, conn.cursor() as cur:
        p = _parametres(cur)
        if not p["fc_repos_auto"]:
            return None
        m = fc_repos_nuits(cur)
        if not m or m["bpm"] == p["fc_repos"] or not (25 <= m["bpm"] <= 120):
            return None
        if p["fc_max"] and m["bpm"] >= p["fc_max"]:
            return None
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES ('sport_fc_repos', %s) "
                    "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur", (str(m["bpm"]),))
        conn.commit()
    print(f"Sport : FC de repos mise à jour depuis les nuits : {m['bpm']} bpm ({m['nuits']} nuits)")
    return m["bpm"]


def _bornes_fc(params):
    """5 zones FC. Avec FC repos : methode de Karvonen (% de la FC de reserve),
    plus juste ; sinon % de la FC max."""
    fmax, frep = params.get("fc_max"), params.get("fc_repos")
    if not fmax:
        return None, None
    pcts = [0.5, 0.6, 0.7, 0.8, 0.9]     # [0] = plancher du TRIMP, [1:] = limites Z1/Z2...
    if frep and frep < fmax:
        return [frep + p * (fmax - frep) for p in pcts], "karvonen"
    return [p * fmax for p in pcts], "fcmax"


BORNES_PUISSANCE = [0.55, 0.75, 0.90, 1.05, 1.20, 1.50]   # zones de Coggan (% FTP)
NOMS_ZONES_PW = ["Récup.", "Endurance", "Tempo", "Seuil", "VO2max", "Anaérobie", "Neuromusc."]
NOMS_ZONES_FC = ["Z1 Très léger", "Z2 Léger", "Z3 Modéré", "Z4 Difficile", "Z5 Maximal"]


def charge_natation(resume, type_seance=None):
    """Charge forfaitaire d'une seance de natation : minutes x facteur selon le type (lot 25)."""
    minutes = (resume.get("duree_mouvement_s") or 0) / 60.0
    if not minutes:
        return None
    return minutes * CHARGE_NATATION.get(type_seance or "", CHARGE_NATATION_DEFAUT)


def charge_seance(sport, resume, bornes, type_seance=None):
    """Charge d'une seance, meme regle partout (tendances, detail, Navi, debrief) :
    natation = forfait ; autres sports = TRIMP d'Edwards depuis l'histogramme FC."""
    if sport == "natation":
        return charge_natation(resume, type_seance)
    return _trimp_hist(resume.get("hist_fc"), bornes) if bornes else None


def charge_ressentie(effort, resume):
    """Charge ressentie (methode de Foster) : note d'effort x minutes. Une autre unite que la charge du hub :
    elle ne s'y ajoute jamais (lot 60)."""
    minutes = (resume.get("duree_mouvement_s") or 0) / 60.0
    return round(effort * minutes) if effort and minutes else None


def _calculs_parametres(sport, resume, serie, params, type_seance=None):
    out, avert = {}, []
    if sport == "natation":
        # FC non fiable sous l'eau : pas de zones cardio, charge forfaitaire.
        charge = charge_natation(resume, type_seance)
        if charge is not None:
            out["trimp"] = round(charge)
        out["fc_non_fiable"] = True
        facteur = f"{CHARGE_NATATION.get(type_seance or '', CHARGE_NATATION_DEFAUT):g}".replace(".", ",")
        avert.append("Natation : la fréquence cardiaque n'est pas fiable sous l'eau (la ceinture ne transmet pas, "
                     "le capteur optique se trompe) : zones cardio non affichées. Charge forfaitaire = minutes × "
                     + facteur + (f" (type « {type_seance} »)." if type_seance else " (type non précisé)."))
        return out, avert
    if not serie or "t" not in serie:
        return out, avert
    n = len(serie["t"])
    mouv, dt, fc = serie["mouv"], serie["dt"], serie["fc"]

    bornes, methode = _bornes_fc(params)
    if bornes:
        temps = [0.0] * 5
        trimp = 0.0
        for i in range(n):
            if not mouv[i] or fc[i] is None:
                continue
            z = 0                          # Z1 = tout ce qui est sous 60 %
            while z < 4 and fc[i] >= bornes[z + 1]:
                z += 1
            temps[z] += dt[i]
            if fc[i] >= bornes[0]:         # TRIMP d'Edwards : minutes x numero de zone (des 50 %)
                trimp += dt[i] / 60.0 * (z + 1)
        out["zones_fc"] = {
            "methode": methode,
            "bornes": [round(b) for b in bornes[1:]] + [round(params["fc_max"])],
            "noms": NOMS_ZONES_FC, "temps_s": [round(x) for x in temps],
        }
        out["trimp"] = round(trimp)
        if resume.get("fc_max") and resume["fc_max"] > params["fc_max"]:
            avert.append(f"FC max relevée ({resume['fc_max']:.0f}) supérieure à ta FC max réglée "
                         f"({params['fc_max']:.0f}) : pense à mettre ton réglage à jour.")
    elif resume.get("fc_moy"):
        avert.append("Renseigne ta FC max (et ta FC de repos) pour voir les zones cardio et la charge.")

    ftp = params.get("ftp")
    pw = serie.get("pw")
    if pw and ftp:
        temps = [0.0] * 7
        for i in range(n):
            if not mouv[i] or pw[i] is None:
                continue
            r = pw[i] / ftp
            z = 0
            while z < 6 and r >= BORNES_PUISSANCE[z]:
                z += 1
            temps[z] += dt[i]
        out["zones_puissance"] = {
            "bornes": [round(b * ftp) for b in BORNES_PUISSANCE],
            "noms": NOMS_ZONES_PW, "temps_s": [round(x) for x in temps],
        }
        np_ = resume.get("puissance_np")
        if np_:
            fi = np_ / ftp
            duree = resume.get("duree_chrono_s") or 0
            out["if"] = round(fi, 2)
            out["tss"] = round(duree * np_ * fi / (ftp * 3600) * 100)
            hachee = bool(resume.get("vi") and resume["vi"] > 1.25)
            if hachee:
                avert.append(f"Sortie très hachée (indice de variabilité {resume['vi']:.2f}) : "
                             "la puissance normalisée, l'IF et le TSS sont surestimés sur ce type "
                             "de parcours (arrêts, relances). Fie-toi plutôt au travail (kJ).")
            if fi > 1.15 and duree > 1200 and not hachee:
                avert.append("IF supérieur à 1,15 sur plus de 20 min : ta FTP réglée est probablement trop basse.")
    elif pw and not ftp:
        avert.append("Renseigne ta FTP pour voir les zones de puissance, l'IF et le TSS.")

    # Decouplage aerobie (derive cardiaque) : ratio vitesse (ou puissance) / FC,
    # premiere moitie vs seconde moitie du temps en mouvement. < 5 % : bonne endurance.
    effort = pw if (pw and sport == "velo") else serie.get("vit")
    trop_hache = bool(resume.get("vi") and resume["vi"] > 1.2)
    if effort and not trop_hache and resume.get("duree_mouvement_s", 0) >= 1200 and resume.get("fc_couverture", 0) > 0.8:
        moitie = resume["duree_mouvement_s"] / 2
        acc = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
        for i in range(n):
            if not mouv[i] or fc[i] is None or effort[i] is None:
                continue
            k = 0 if serie["tm"][i] <= moitie else 1
            acc[k][0] += effort[i] * dt[i]
            acc[k][1] += fc[i] * dt[i]
            acc[k][2] += dt[i]
        if acc[0][2] > 0 and acc[1][2] > 0 and acc[0][1] > 0 and acc[1][1] > 0:
            r1 = acc[0][0] / acc[0][1]
            r2 = acc[1][0] / acc[1][1]
            if r1 > 0:
                out["decouplage_pct"] = round((r1 - r2) / r1 * 100, 1)
    return out, avert


def _avertissements_donnees(sport, resume):
    a = list(resume.get("avertissements_lecture") or [])
    if sport == "natation":
        if resume.get("distance_a_saisir"):
            a.append("Fichier sans longueurs (aucun capteur de natation) : saisis la distance nagée "
                     "ci-dessous pour obtenir l'allure et le nombre de longueurs.")
        elif resume.get("sans_longueurs"):
            d, b = resume.get("distance_m"), resume.get("longueur_bassin_m")
            if d and b and abs(d / b - round(d / b)) > 0.01:
                a.append(f"La distance saisie ({d:.0f} m) n'est pas un multiple du bassin ({b:.0f} m).")
        return a
    if resume.get("d_plus") is None:
        a.append("Pas d'altitude dans le fichier : dénivelé et profil indisponibles pour cette séance.")
    if resume.get("fc_moy") is not None and resume.get("fc_couverture", 1) < 0.9:
        a.append(f"Fréquence cardiaque manquante sur {100 - resume['fc_couverture'] * 100:.0f} % "
                 "des mesures (capteur décroché ou artefacts écartés).")
    app = resume.get("appareil_dit") or {}
    if app.get("distance_m") and resume.get("distance_m"):
        ecart = abs(resume["distance_m"] - app["distance_m"]) / app["distance_m"]
        if ecart > 0.03:
            a.append(f"Distance recalculée différente de l'appareil de {ecart * 100:.0f} %.")
    return a


# ---------------------------------------------------------------------------
# 3) Courbes allegees pour la page
# ---------------------------------------------------------------------------
def _courbes(sport, serie):
    if sport == "natation" or not serie or "t" not in serie:
        return None
    n = len(serie["t"])
    idx = [i for i in range(n) if serie["mouv"][i]]
    if len(idx) < 2:
        idx = list(range(n))
    pw_liss = _moyenne_glissante(serie["pw"], 5) if serie.get("pw") else None
    seaux = max(1, math.ceil(len(idx) / POINTS_GRAPHE))
    pts = {k: [] for k in ("tm", "km", "vit", "fc", "pw", "cad", "alt", "lat", "lon")}
    for k in range(0, len(idx), seaux):
        bloc = idx[k:k + seaux]
        milieu = bloc[len(bloc) // 2]

        def moy(vals):
            if not vals:
                return None
            v = [vals[i] for i in bloc if vals[i] is not None]
            return sum(v) / len(v) if v else None
        pts["tm"].append(serie["tm"][milieu])
        pts["km"].append(_r((serie["dist"][milieu] - serie["dist"][0]) / 1000, 3))
        pts["vit"].append(_r(moy(serie["vit"]), 3))
        pts["fc"].append(_r(moy(serie["fc"]), 0))
        pts["pw"].append(_r(moy(pw_liss), 0) if pw_liss else None)
        pts["cad"].append(_r(moy(serie["cad"]), 0) if serie.get("cad") else None)
        pts["alt"].append(_r(moy(serie["alt"]), 1) if serie.get("alt") else None)
        pts["lat"].append(serie["lat"][milieu])
        pts["lon"].append(serie["lon"][milieu])
    for k in ("pw", "cad", "alt"):
        if all(v is None for v in pts[k]):
            pts[k] = None
    return pts


# ---------------------------------------------------------------------------
# 4) Base de donnees
# ---------------------------------------------------------------------------
COLONNES = "id, nom_fichier, sport, sous_sport, appareil, debut, resume, materiel_id, type_seance, contenu, " \
           "ressenti_effort, ressenti_forme, ressenti_le"


def _ligne_liste(r):
    rid, nom, sport, sous, app, debut, resume, materiel_id, type_seance, contenu, effort, forme, ressenti_le = r
    return {
        "materiel_id": materiel_id,
        "id": rid, "nom_fichier": nom, "sport": sport,
        "sport_libelle": LIBELLES_SPORT.get(sport, sport),
        "sous_sport": LIBELLES_SOUS_SPORT.get(sous) if sous and sous != "generic" else None,
        "appareil": app, "debut": debut.isoformat() if debut else None,
        "distance_m": resume.get("distance_m"),
        "duree_mouvement_s": resume.get("duree_mouvement_s"),
        "vitesse_moy": resume.get("vitesse_moy"),
        "allure_100m_s": resume.get("allure_100m_s"),
        "fc_moy": resume.get("fc_moy"), "d_plus": resume.get("d_plus"),
        "puissance_moy": resume.get("puissance_moy"),
        "type_seance": type_seance, "contenu": contenu or "",
        "effort": effort, "forme": forme, "ressenti_le": ressenti_le.isoformat() if ressenti_le else None,
        "charge_ressentie": charge_ressentie(effort, resume),
    }


def _enregistrer(cur, sha, nom, infos, resume, serie):
    # Materiel par defaut du sport (ex. chaussures en cours d'utilisation).
    cur.execute("SELECT id FROM sport_materiel WHERE sport=%s AND actif AND par_defaut AND parent_id IS NULL "
                "ORDER BY id DESC LIMIT 1", (infos["sport"],))
    m = cur.fetchone()
    cur.execute("""
        INSERT INTO fit_seance (sha256, nom_fichier, sport, sous_sport, appareil, debut, resume,
                                version_calcul, materiel_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING id
    """, (sha, nom, infos["sport"], infos["sous_sport"], infos["appareil"], infos["debut"],
          json.dumps(resume), VERSION_CALCUL, m[0] if m else None))
    sid = cur.fetchone()[0]
    cur.execute("INSERT INTO fit_serie (seance_id, donnees) VALUES (%s, %s::jsonb)",
                (sid, json.dumps(serie)))
    return sid


# ---------------------------------------------------------------------------
# 5) Endpoints
# ---------------------------------------------------------------------------
def importer_octets(nom, data):
    """Importe UN fichier .fit deja lu en memoire (televersement ou synchro d'une appli).
    Renvoie {"fichier", "statut": ajoutee|doublon|erreur, ...}."""
    _init_tables()
    nom = os.path.basename(nom or "seance.fit")
    if len(data) > TAILLE_MAX:
        return {"fichier": nom, "statut": "erreur", "message": "Fichier trop volumineux."}
    sha = hashlib.sha256(data).hexdigest()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM fit_seance WHERE sha256=%s", (sha,))
        dej = cur.fetchone()
    if dej:
        return {"fichier": nom, "statut": "doublon", "id": dej[0], "message": "Déjà importé."}
    try:
        infos, resume, serie = analyser_fit(data)
    except Exception as e:   # fichier corrompu ou inattendu
        return {"fichier": nom, "statut": "erreur", "message": str(e)[:200]}
    chemin = os.path.join(FIT_DIR, sha + ".fit")
    with open(chemin, "wb") as out:
        out.write(data)
    try:
        with connexion() as conn, conn.cursor() as cur:
            records = _nouveaux_records(cur, infos["sport"], resume)
            sid = _enregistrer(cur, sha, nom, infos, resume, serie)
            conn.commit()
    except Exception as e:
        try:
            os.remove(chemin)
        except OSError:
            pass
        return {"fichier": nom, "statut": "erreur", "message": "Enregistrement impossible : " + str(e)[:150]}
    return {"fichier": nom, "statut": "ajoutee", "id": sid,
            "sport": LIBELLES_SPORT.get(infos["sport"], infos["sport"]), "records": records}


@router.post("/fit")
def importer_fit(files: list[UploadFile] = File(...)):
    """Import d'un ou plusieurs .fit, .gpx ou .tcx. Un fichier deja importe (meme contenu) est ignore."""
    resultats = []
    for f in files:
        nom = os.path.basename(f.filename or "seance.fit")
        if not nom.lower().endswith((".fit", ".gpx", ".tcx")):
            resultats.append({"fichier": nom, "statut": "erreur", "message": "Fichier .fit, .gpx ou .tcx attendu."})
            continue
        resultats.append(importer_octets(nom, f.file.read(TAILLE_MAX + 1)))
    return {"resultats": resultats}


# Seances de la montre (montre, compte relie) : nom du sport -> famille du hub.
MONTRE_LIBELLES = {
    "RUNNING": "Course", "ROAD_RUNNING": "Course sur route", "TRAIL_RUNNING": "Trail",
    "TREADMILL_RUNNING": "Course sur tapis", "CYCLING": "Vélo", "ROAD_BIKING": "Vélo de route",
    "MOUNTAIN_BIKING": "VTT", "INDOOR_CYCLING": "Home-trainer", "SWIMMING": "Natation",
    "POOL_SWIMMING": "Natation en piscine", "OPEN_WATER_SWIMMING": "Natation en eau libre",
    "WALKING": "Marche", "HIKING": "Randonnée", "STRENGTH_TRAINING": "Renforcement",
    "CORE": "Gainage", "YOGA": "Yoga", "PILATES": "Pilates", "OTHER_INDOOR": "Activité en salle",
    "OTHER_OUTDOOR": "Activité extérieure", "CIRCUIT_TRAINING": "Circuit training",
}
DOUBLON_S = 10 * 60      # une seance de la montre et un .fit qui commencent a moins de 10 min : la meme seance


def famille_montre(nom):
    n = (nom or "").upper()
    if "RUN" in n:
        return "course"
    if "BIK" in n or "CYCL" in n:
        return "velo"
    if "SWIM" in n:
        return "natation"
    return "autre"


def libelle_montre(nom):
    n = (nom or "").upper()
    return MONTRE_LIBELLES.get(n) or (n.replace("_", " ").capitalize() if n else "Séance")


def _seances_montre(cur):
    """Seances de la montre : [{...}] au meme format que les .fit (source « montre »)."""
    cur.execute("SELECT to_regclass('montre_entrainement')")
    if not cur.fetchone()[0]:
        return []
    cur.execute("""SELECT id, debut, sport, duree_s, kcal, distance_m, charge_cardio, hr_avg, hr_max
                   FROM montre_entrainement WHERE debut IS NOT NULL ORDER BY debut DESC LIMIT 1000""")
    out = []
    for pid, debut, sp, duree, kcal, dist, charge, fc, fcmax in cur.fetchall():
        dist = float(dist) if dist else None
        vit = (dist / duree) if dist and duree else None
        fam = famille_montre(sp)
        out.append({"source": "montre", "id": None, "montre_id": pid, "sport": fam,
                    "sport_libelle": libelle_montre(sp), "sous_sport": None, "appareil": "Montre",
                    "debut": debut.isoformat(), "_debut": debut, "distance_m": dist, "duree_mouvement_s": duree,
                    "vitesse_moy": vit,
                    "allure_100m_s": (100 / vit) if vit and fam == "natation" else None,
                    "fc_moy": fc, "fc_max": fcmax, "kcal": float(kcal) if kcal is not None else None,
                    "charge_cardio": float(charge) if charge is not None else None,
                    "d_plus": None, "puissance_moy": None, "materiel_id": None})
    return out


@router.get("/seances")
def lister_seances(sport: str = "", limite: int = 200, sources: str = "tout"):
    """Liste des seances = fichiers .fit uniquement (choix : la montre
    ne sert qu'aux calories, a la frequence cardiaque et a la charge). Quand une
    seance de la montre commence presque en meme temps qu'un .fit, ses calories et sa
    charge completent le .fit ; les seances de la montre sans fichier ne sont pas listees."""
    _init_tables()
    limite = max(1, min(limite, 1000))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT " + COLONNES.replace("resume", "NULL") + ", xmin::text, ctid::text FROM fit_seance "
                    "ORDER BY debut DESC NULLS LAST, id DESC LIMIT 2000")
        lignes = cur.fetchall()
        resumes = _resumes(cur, [(r[0], r[-2], r[-1]) for r in lignes])
        fit = []
        for r in lignes:
            if r[0] not in resumes:              # supprimee entre les deux lectures
                continue
            d = _ligne_liste(r[:6] + (resumes[r[0]],) + r[7:-2])
            d["source"], d["_debut"] = "fit", r[5]
            fit.append(d)
        montres = _seances_montre(cur)
    # Rapprochement : un .fit et une seance de la montre qui commencent presque en meme temps.
    # (.fit ranges par tranches de 10 min : on ne compare qu'aux tranches voisines, dans l'ordre de la liste.)
    tranches = {}
    for i, f in enumerate(fit):
        if f["_debut"]:
            tranches.setdefault(int(f["_debut"].timestamp() // DOUBLON_S), []).append((i, f))
    for p in montres:
        t = int(p["_debut"].timestamp() // DOUBLON_S)
        voisins = sorted((x for k in (t - 1, t, t + 1) for x in tranches.get(k, [])), key=lambda x: x[0])
        jumeau = next((f for _, f in voisins if "montre_id" not in f
                       and abs((f["_debut"] - p["_debut"]).total_seconds()) <= DOUBLON_S), None)
        if jumeau:
            jumeau.update({"montre_id": p["montre_id"], "kcal": p["kcal"], "charge_cardio": p["charge_cardio"],
                           "fc_moy": jumeau.get("fc_moy") or p["fc_moy"]})
    toutes = fit
    compte = {}
    for x in toutes:
        compte[x["sport"]] = compte.get(x["sport"], 0) + 1
    if sport in LIBELLES_SPORT:
        toutes = [x for x in toutes if x["sport"] == sport]
    toutes.sort(key=lambda x: (x["_debut"] is not None, x["_debut"] or 0), reverse=True)
    for x in toutes:
        x.pop("_debut", None)
    return {"seances": toutes[:limite], "compte": compte,
            "compte_sources": {"fit": len(fit)}}


@router.get("/seances/{seance_id}")
def detail_seance(seance_id: int):
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT " + COLONNES + " FROM fit_seance WHERE id=%s", (seance_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Séance introuvable")
        cur.execute("SELECT donnees FROM fit_serie WHERE seance_id=%s", (seance_id,))
        s = cur.fetchone()
        params = _parametres(cur)
        drapeaux = _drapeaux_records(cur, seance_id, r[2], r[6])
        materiels = _liste_materiel(cur, actifs_seulement=False, avec_entretiens=False)
        jumeau = None
        if r[5]:
            cur.execute("SELECT to_regclass('montre_entrainement')")
            if cur.fetchone()[0]:
                # Seance de la montre jumelle (meme depart a 10 min pres) : calories et charge de la montre.
                cur.execute("""SELECT kcal, charge_cardio FROM montre_entrainement
                               WHERE debut BETWEEN %s AND %s
                               ORDER BY abs(extract(epoch FROM debut - %s)) LIMIT 1""",
                            (r[5] - datetime.timedelta(seconds=DOUBLON_S),
                             r[5] + datetime.timedelta(seconds=DOUBLON_S), r[5]))
                jumeau = cur.fetchone()
    sport, resume, serie = r[2], r[6], (s[0] if s else {})
    calc, avert = _calculs_parametres(sport, resume, serie, params, r[8])
    base = _ligne_liste(r)
    base.update({
        "resume": resume, "calculs": calc, "parametres": params,
        "avertissements": _avertissements_donnees(sport, resume) + avert,
        "courbes": _courbes(sport, serie),
        "trace": serie.get("trace") if serie else None,
        "splits": serie.get("splits") if serie else None,
        "tours": serie.get("tours") if serie else None,
        "longueurs": serie.get("longueurs") if serie else None,
        "records": drapeaux,
        "kcal": float(jumeau[0]) if jumeau and jumeau[0] is not None else None,
        "charge_cardio": float(jumeau[1]) if jumeau and jumeau[1] is not None else None,
        "materiels": [m for m in materiels if m["sport"] == sport and not m["piece"]
                      and (m["actif"] or m["id"] == r[7])],
        "types_possibles": list(TYPES_SEANCE.get(sport, TYPES_SEANCE["autre"])),
        "efforts": EFFORTS, "formes": FORMES,
    })
    return base


@router.delete("/seances/{seance_id}")
def supprimer_seance(seance_id: int, request: Request):
    """Met la seance (et son fichier .fit) a la corbeille, restaurable 30 jours."""
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT sha256, sport, debut FROM fit_seance WHERE id=%s", (seance_id,))
        r = cur.fetchone()
        if r:
            quand = r[2].astimezone(_FUSEAU).strftime("%d/%m/%Y %H:%M") if r[2] else "date inconnue"
            corbeille.mettre(cur, "sport", f"Séance {LIBELLES_SPORT.get(r[1], r[1]).lower()} du {quand}",
                             [("fit_seance", [seance_id]), ("fit_serie", [seance_id], "seance_id")],
                             fichiers=[os.path.join(FIT_DIR, r[0] + ".fit")],
                             acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM fit_seance WHERE id=%s", (seance_id,))
        conn.commit()
    return {"ok": True}


@router.get("/seances/{seance_id}/fichier")
def telecharger_fit(seance_id: int):
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT sha256, nom_fichier FROM fit_seance WHERE id=%s", (seance_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Séance introuvable")
    chemin = os.path.join(FIT_DIR, r[0] + ".fit")
    if not os.path.exists(chemin):
        raise HTTPException(404, "Fichier absent du disque")
    return FileResponse(chemin, filename=r[1] or (r[0] + ".fit"), media_type="application/octet-stream")


@router.get("/parametres")
def lire_parametres():
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        return _parametres(cur)


@router.put("/parametres")
def ecrire_parametres(payload: dict = Body(...)):
    _init_tables()
    bornes = {"fc_max": (100, 240), "fc_repos": (25, 120), "ftp": (30, 600)}
    with connexion() as conn, conn.cursor() as cur:
        for cle, (mini, maxi) in bornes.items():
            if cle not in payload:
                continue
            v = payload.get(cle)
            if v in ("", None):
                cur.execute("DELETE FROM reglage WHERE cle=%s", ("sport_" + cle,))
                continue
            f = _num(v)
            if f is None or not (mini <= f <= maxi):
                raise HTTPException(400, f"Valeur hors limites pour {cle} ({mini}–{maxi}).")
            cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) "
                        "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                        ("sport_" + cle, str(round(f))))
        if "fc_repos_auto" in payload:
            cur.execute("INSERT INTO reglage (cle, valeur) VALUES ('sport_fc_repos_auto', %s) "
                        "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                        ("1" if payload.get("fc_repos_auto") else "0",))
            if payload.get("fc_repos_auto") and "fc_repos" not in payload:
                m = fc_repos_nuits(cur)
                if m and 25 <= m["bpm"] <= 120:
                    cur.execute("INSERT INTO reglage (cle, valeur) VALUES ('sport_fc_repos', %s) "
                                "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur", (str(m["bpm"]),))
        p = _parametres(cur)
        # Controle avant validation : en cas d'erreur, rien n'est enregistre.
        if p["fc_max"] and p["fc_repos"] and p["fc_repos"] >= p["fc_max"]:
            raise HTTPException(400, "La FC de repos doit être inférieure à la FC max.")
        conn.commit()
    return p


_recalcul_verrou = threading.Lock()


def _recalculer(seulement_anciennes=False):
    if not _recalcul_verrou.acquire(blocking=False):
        return {"total": 0, "faits": 0, "echecs": 0, "message": "Recalcul déjà en cours."}
    try:
        return _recalculer_interne(seulement_anciennes)
    finally:
        _recalcul_verrou.release()


def _recalculer_interne(seulement_anciennes):
    with connexion() as conn, conn.cursor() as cur:
        if seulement_anciennes:
            cur.execute("SELECT id, sha256, resume->'saisie' FROM fit_seance WHERE version_calcul < %s",
                        (VERSION_CALCUL,))
        else:
            cur.execute("SELECT id, sha256, resume->'saisie' FROM fit_seance")
        lignes = cur.fetchall()
    faits = echecs = 0
    for sid, sha, saisie in lignes:
        chemin = os.path.join(FIT_DIR, sha + ".fit")
        try:
            with open(chemin, "rb") as fh:
                infos, resume, serie = analyser_fit(fh.read())
            _appliquer_saisie(resume, saisie)          # la distance saisie a la main survit au recalcul
            with connexion() as conn, conn.cursor() as cur:
                cur.execute("UPDATE fit_seance SET sport=%s, sous_sport=%s, appareil=%s, debut=%s, "
                            "resume=%s::jsonb, version_calcul=%s WHERE id=%s",
                            (infos["sport"], infos["sous_sport"], infos["appareil"], infos["debut"],
                             json.dumps(resume), VERSION_CALCUL, sid))
                cur.execute("UPDATE fit_serie SET donnees=%s::jsonb WHERE seance_id=%s",
                            (json.dumps(serie), sid))
                conn.commit()
            faits += 1
        except Exception as e:
            print("Sport recalcul echec", sid, e)
            echecs += 1
    return {"total": len(lignes), "faits": faits, "echecs": echecs}


# ---------------------------------------------------------------------------
# 6) Analyses multi-seances : charge, forme/fatigue, efficacite, records
# ---------------------------------------------------------------------------
try:
    from zoneinfo import ZoneInfo
    _FUSEAU = ZoneInfo("Europe/Paris")
except Exception:                       # base de fuseaux absente : on reste en UTC
    _FUSEAU = datetime.timezone.utc


def _jour_local(debut):
    if not debut:
        return None
    if isinstance(debut, str):
        debut = datetime.datetime.fromisoformat(debut)
    return debut.astimezone(_FUSEAU).date()


def _trimp_hist(hist, bornes):
    """TRIMP d'Edwards depuis l'histogramme FC : minutes x numero de zone (1 a 5),
    rien sous 50 % de la reserve (ou de la FC max)."""
    if not hist or not bornes:
        return None
    total = 0.0
    for bpm, sec in hist.items():
        b = float(bpm)
        if b < bornes[0]:
            continue
        z = 1 + sum(1 for k in range(1, 5) if b >= bornes[k])
        total += float(sec) / 60.0 * z
    return total


# Resumes deja lus (lot 40) : relire et decoder ceux de tout l'historique a chaque affichage prenait
# l'essentiel du temps. xmin et ctid (tenus par PostgreSQL) changent a chaque modification d'une ligne :
# un resume modifie est donc toujours relu. Ces resumes sont partages : ne jamais les modifier.
_resumes_lus = {}                 # id -> (xmin, ctid, resume)
_resumes_verrou = threading.Lock()


def _resumes(cur, cles):
    """{id: resume} pour cles = [(id, xmin, ctid)] ; ne lit en base que les resumes nouveaux ou modifies."""
    with _resumes_verrou:
        lus = dict(_resumes_lus)
    out = {i: lus[i][2] for i, x, c in cles if i in lus and lus[i][:2] == (x, c)}
    manquants = [i for i, _, _ in cles if i not in out]
    if manquants:
        cur.execute("SELECT id, xmin::text, ctid::text, resume FROM fit_seance WHERE id = ANY(%s)", (manquants,))
        nouveaux = {r[0]: r[1:] for r in cur.fetchall()}
        out.update({i: v[2] for i, v in nouveaux.items()})
        with _resumes_verrou:
            _resumes_lus.update(nouveaux)
            presents = {i for i, _, _ in cles}
            if len(_resumes_lus) > len(presents) + 200:      # seances supprimees : on les oublie
                for i in [i for i in _resumes_lus if i not in presents]:
                    del _resumes_lus[i]
    return out


def _toutes_seances(cur):
    cur.execute("SELECT id, sport, debut, xmin::text, ctid::text FROM fit_seance WHERE debut IS NOT NULL ORDER BY debut")
    lignes = cur.fetchall()
    resumes = _resumes(cur, [(r[0], r[3], r[4]) for r in lignes])
    return [(r[0], r[1], r[2], resumes[r[0]]) for r in lignes if r[0] in resumes]


def _types_seances(cur):
    """{id de seance: type} pour les seances qui en ont un."""
    cur.execute("SELECT id, type_seance FROM fit_seance WHERE type_seance IS NOT NULL")
    return dict(cur.fetchall())


def _efficacite(sport, r):
    """Indice d'efficacite : ce que tu produis par battement cardiaque.
    Course : vitesse (m/min) / FC moyenne. Velo : puissance normalisee / FC moyenne.
    Seances trop courtes, trop hachees ou avec FC lacunaire : ecartees."""
    fc = r.get("fc_moy")
    if not fc or (r.get("fc_couverture") or 0) < 0.8:
        return None
    if sport == "course":
        if (r.get("duree_mouvement_s") or 0) < 900 or not r.get("vitesse_moy"):
            return None
        return r["vitesse_moy"] * 60 / fc
    if sport == "velo":
        if (r.get("duree_mouvement_s") or 0) < 1200 or not r.get("puissance_np"):
            return None
        if r.get("vi") and r["vi"] > 1.25:
            return None
        return r["puissance_np"] / fc
    return None


def _regression(points):
    """Pente (unite par jour) d'une regression lineaire simple, ou None."""
    if len(points) < 4:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    if max(xs) - min(xs) < 21:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return None
    pente = sum((x - mx) * (y - my) for x, y in points) / den
    return pente, my, mx


@router.get("/tendances")
def tendances(jours: int = 180):
    _init_tables()
    jours = max(28, min(jours, 730))
    with connexion() as conn, conn.cursor() as cur:
        params = _parametres(cur)
        lignes = _toutes_seances(cur)
        types = _types_seances(cur)
    aujourd_hui = datetime.datetime.now(_FUSEAU).date()
    debut_fenetre = aujourd_hui - datetime.timedelta(days=jours - 1)
    bornes, methode = _bornes_fc(params)
    avert = []

    # --- Charge quotidienne (TRIMP ; natation : forfait) ---
    charge_jour, sans_fc, nb_natation = {}, 0, 0
    for sid, sport, debut, r in lignes:
        j = _jour_local(debut)
        t = charge_seance(sport, r, bornes, types.get(sid))
        if t is None:
            sans_fc += 1
            continue
        if sport == "natation":
            nb_natation += 1
        charge_jour[j] = charge_jour.get(j, 0.0) + t

    forme = None
    if not bornes:
        avert.append("Renseigne ta FC max (et ta FC de repos) dans les réglages pour calculer la charge, la forme et la fatigue.")
    elif charge_jour:
        premier = min(charge_jour)
        ctl = atl = 0.0
        jours_serie = []
        d = min(premier, debut_fenetre)          # axe aligne sur la periode demandee
        while d <= aujourd_hui:
            c = charge_jour.get(d, 0.0)
            tsb = ctl - atl                      # fraicheur du jour = etat de la veille
            # En % de la forme ; non calcule tant que la forme est quasi nulle (debut d'historique).
            pct = max(-60.0, min(60.0, tsb / ctl * 100)) if ctl >= 5 else None
            ctl += (c - ctl) / 42.0
            atl += (c - atl) / 7.0
            if d >= debut_fenetre:
                jours_serie.append({"jour": d.isoformat(), "charge": round(c), "ctl": round(ctl, 1),
                                    "atl": round(atl, 1), "tsb": round(tsb, 1),
                                    "forme_pct": round(pct, 1) if pct is not None else None})
            d += datetime.timedelta(days=1)
        historique = (aujourd_hui - premier).days + 1
        dernier = jours_serie[-1] if jours_serie else None
        forme = {"jours": jours_serie, "historique_jours": historique, "dernier": dernier,
                 "methode_fc": methode}
        if historique < 42:
            avert.append(f"Seulement {historique} jours d'historique : la forme (moyenne sur 42 jours) "
                         "n'est pas encore stabilisée. Importe tes anciennes séances pour l'affiner.")
        if sans_fc:
            pl = "s" if sans_fc > 1 else ""
            avert.append(f"{sans_fc} séance{pl} sans fréquence cardiaque : non comptée{pl} dans la charge.")
        if nb_natation:
            avert.append("Natation : charge forfaitaire (durée × 1,5 à 3 selon le type de séance, 2 si le type "
                         "n'est pas précisé), car la fréquence cardiaque n'est pas fiable sous l'eau.")

    # --- Volume par semaine (lundi a dimanche) et par sport ---
    semaines = {}
    lundi0 = debut_fenetre - datetime.timedelta(days=debut_fenetre.weekday())
    d = lundi0
    while d <= aujourd_hui:
        semaines[d] = {}
        d += datetime.timedelta(days=7)
    for sid, sport, debut, r in lignes:
        j = _jour_local(debut)
        if j is None or j < lundi0:
            continue
        lundi = j - datetime.timedelta(days=j.weekday())
        v = semaines.setdefault(lundi, {}).setdefault(sport, {"km": 0.0, "heures": 0.0, "d_plus": 0.0, "nb": 0})
        v["km"] += (r.get("distance_m") or 0) / 1000
        v["heures"] += (r.get("duree_mouvement_s") or 0) / 3600
        v["d_plus"] += r.get("d_plus") or 0
        v["nb"] += 1
    volume = [{"semaine": k.isoformat(),
               "sports": {sp: {kk: round(vv, 2) for kk, vv in val.items()} for sp, val in v.items()}}
              for k, v in sorted(semaines.items())]

    # --- Efficacite au fil du temps ---
    eff = {"course": [], "velo": []}
    ecartees = {"course": 0, "velo": 0}
    for sid, sport, debut, r in lignes:
        if sport not in eff:
            continue
        j = _jour_local(debut)
        if j < debut_fenetre:
            continue
        e = _efficacite(sport, r)
        if e is None:
            ecartees[sport] += 1
            continue
        eff[sport].append({"id": sid, "jour": j.isoformat(), "ef": round(e, 3),
                           "vitesse_moy": r.get("vitesse_moy"), "puissance_np": r.get("puissance_np"),
                           "fc_moy": r.get("fc_moy"), "d_plus": r.get("d_plus")})
    tendance_eff = {}
    for sp, pts in eff.items():
        reg = _regression([((datetime.date.fromisoformat(p["jour"]) - debut_fenetre).days, p["ef"]) for p in pts])
        if reg:
            pente, moy, mx = reg
            tendance_eff[sp] = {"pct_par_mois": round(pente * 30 / moy * 100, 1),
                                "pente_par_jour": pente, "moyenne": moy, "x_moyen": mx}
    return {"jours": jours, "debut": debut_fenetre.isoformat(), "fin": aujourd_hui.isoformat(),
            "forme": forme, "volume": volume, "efficacite": eff, "efficacite_ecartees": ecartees,
            "tendance_efficacite": tendance_eff, "avertissements": avert}


def _meilleurs(lignes, depuis=None):
    """Records toutes seances : temps sur distance (course) et puissance par duree."""
    temps, puissance, fc_max = {}, {}, None
    for sid, sport, debut, r in lignes:
        j = _jour_local(debut)
        if depuis and j < depuis:
            continue
        for x in (r.get("meilleurs_temps") or []) if sport == "course" else []:
            k = x["distance_m"]
            if k not in temps or x["temps_s"] < temps[k]["temps_s"]:
                temps[k] = {"distance_m": k, "temps_s": x["temps_s"], "id": sid, "jour": j.isoformat()}
        for duree, watts in r.get("courbe_puissance") or []:
            if duree not in puissance or watts > puissance[duree]["watts"]:
                puissance[duree] = {"duree_s": duree, "watts": watts, "id": sid, "jour": j.isoformat()}
        if sport in ("course", "velo") and r.get("fc_max"):
            if fc_max is None or r["fc_max"] > fc_max["bpm"]:
                fc_max = {"bpm": r["fc_max"], "id": sid, "jour": j.isoformat()}
    return temps, puissance, fc_max


@router.get("/records")
def records():
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        params = _parametres(cur)
        lignes = _toutes_seances(cur)
        fc_nuits = fc_repos_nuits(cur)
    auj = datetime.datetime.now(_FUSEAU).date()
    t_tout, p_tout, _ = _meilleurs(lignes)
    _, p_90, _ = _meilleurs(lignes, auj - datetime.timedelta(days=90))
    _, _, fc_an = _meilleurs(lignes, auj - datetime.timedelta(days=365))

    # FTP estimee sur 90 jours : meilleure heure si elle existe, sinon 95 % du meilleur 20 min.
    ftp_est = None
    if 3600 in p_90:
        ftp_est = {"watts": p_90[3600]["watts"], "methode": "meilleure puissance tenue 1 h (90 jours)",
                   "id": p_90[3600]["id"], "jour": p_90[3600]["jour"]}
    elif 1200 in p_90:
        ftp_est = {"watts": round(p_90[1200]["watts"] * 0.95),
                   "methode": "95 % de la meilleure puissance sur 20 min (90 jours)",
                   "id": p_90[1200]["id"], "jour": p_90[1200]["jour"]}
    if ftp_est:
        ftp_est["remarque"] = ("Estimation valable seulement si tu as fait un effort maximal "
                               "sur cette durée ; sinon elle sous-estime ta FTP réelle.")
    return {
        "temps": [t_tout[k] for k in DISTANCES_RECORDS if k in t_tout],
        "puissance_tout": [p_tout[k] for k in sorted(p_tout)],
        "puissance_90j": [p_90[k] for k in sorted(p_90)],
        "ftp_estimee": ftp_est, "fc_max_observee": fc_an, "fc_repos_nuits": fc_nuits, "parametres": params,
        "course": _records_course(lignes, auj), "velo": _records_velo(lignes, auj),
        "natation": _records_natation(lignes, auj),
    }


def _ref(sid, debut, r, **extra):
    d = {"id": sid, "jour": _jour_local(debut).isoformat(), "distance_m": r.get("distance_m"),
         "duree_s": r.get("duree_mouvement_s"), "pauses_comprises": bool(r.get("sans_longueurs"))}
    d.update(extra)
    return d


def _extreme(lignes, cle, plus_grand=True, filtre=None):
    """Seance qui a la plus grande (ou plus petite) valeur de « cle » dans son resume."""
    best = None
    for sid, sp, debut, r in lignes:
        v = r.get(cle)
        if v is None or v <= 0 or (filtre and not filtre(r)):
            continue
        if best is None or (v > best["valeur"] if plus_grand else v < best["valeur"]):
            best = _ref(sid, debut, r, valeur=v)
    return best


def _bilan(lignes, auj):
    """Volume : annee civile en cours, 12 derniers mois, depuis le debut."""
    debut_annee, m12 = auj.replace(month=1, day=1), auj - datetime.timedelta(days=365)
    out = {k: {"nb": 0, "km": 0.0, "heures": 0.0} for k in ("annee", "mois_12", "total")}
    for sid, sp, debut, r in lignes:
        j = _jour_local(debut)
        for k, ok in (("annee", j >= debut_annee), ("mois_12", j > m12), ("total", True)):
            if ok:
                out[k]["nb"] += 1
                out[k]["km"] += (r.get("distance_m") or 0) / 1000
                out[k]["heures"] += (r.get("duree_mouvement_s") or 0) / 3600
    for v in out.values():
        v["km"], v["heures"] = round(v["km"], 2), round(v["heures"], 3)
    return out


def _records_course(lignes, auj):
    cs = [l for l in lignes if l[1] == "course"]
    if not cs:
        return None
    an = auj - datetime.timedelta(days=365)
    cs_an = [l for l in cs if _jour_local(l[2]) > an]
    temps, _, _ = _meilleurs(cs)
    temps_an, _, _ = _meilleurs(cs_an)
    vit = {}
    for sid, sp, debut, r in cs:
        for duree, d in r.get("courbe_vitesse") or []:
            if duree not in vit or d > vit[duree]["distance_m"]:
                vit[duree] = {"duree_s": duree, "distance_m": d, "vitesse": d / duree,
                              "id": sid, "jour": _jour_local(debut).isoformat()}
    vit_an = {}
    for sid, sp, debut, r in cs_an:
        for duree, d in r.get("courbe_vitesse") or []:
            if duree not in vit_an or d > vit_an[duree]["distance_m"]:
                vit_an[duree] = {"distance_m": d, "id": sid, "jour": _jour_local(debut).isoformat()}
    remarque = ("Valable seulement si tu as couru à fond sur cette durée ; "
                "sur une sortie tranquille, c'est une valeur basse.")
    vma = cooper = None
    if 360 in vit_an:
        v = vit_an[360]
        vma = {"kmh": round(v["distance_m"] / 100, 1), "distance_m": v["distance_m"], "id": v["id"],
               "jour": v["jour"], "methode": "demi-Cooper : distance en 6 min ÷ 100 (12 mois)", "remarque": remarque}
    if 720 in vit_an and vit_an[720]["distance_m"] > 1200:
        v = vit_an[720]
        cooper = {"vo2max": round((v["distance_m"] - 504.9) / 44.73, 1), "distance_m": v["distance_m"],
                  "id": v["id"], "jour": v["jour"],
                  "methode": "Cooper : (distance en 12 min − 504,9) ÷ 44,73 (12 mois)", "remarque": remarque}
    # Predictions (formule de Riegel, exposant 1,06) depuis le plus long record de 5 km ou plus (12 mois).
    predictions, reference = [], None
    for k in reversed(DISTANCES_PREDICTION):
        if k in temps_an:
            reference = temps_an[k]
            break
    if reference:
        for k in DISTANCES_PREDICTION:
            if k != reference["distance_m"]:
                predictions.append({"distance_m": k, "temps_s": round(
                    reference["temps_s"] * (k / reference["distance_m"]) ** 1.06)})
    return {
        "temps": [temps[k] for k in DISTANCES_RECORDS if k in temps],
        "vitesse": [vit[k] for k in DUREES_VITESSE if k in vit],
        "vma": vma, "cooper": cooper, "predictions": predictions, "reference_prediction": reference,
        "plus_longue": _extreme(cs, "distance_m"), "plus_long_temps": _extreme(cs, "duree_mouvement_s"),
        "plus_gros_dplus": _extreme(cs, "d_plus"),
        "allure_10km_plus": _extreme(cs, "vitesse_moy", filtre=lambda r: (r.get("distance_m") or 0) >= 10000),
        "bilan": _bilan(cs, auj),
    }


def _records_velo(lignes, auj):
    vs = [l for l in lignes if l[1] == "velo"]
    if not vs:
        return None
    return {
        "plus_longue": _extreme(vs, "distance_m"), "plus_long_temps": _extreme(vs, "duree_mouvement_s"),
        "plus_gros_dplus": _extreme(vs, "d_plus"), "plus_gros_travail": _extreme(vs, "travail_kj"),
        "vitesse_1h_plus": _extreme(vs, "vitesse_moy", filtre=lambda r: (r.get("duree_mouvement_s") or 0) >= 3600),
        "bilan": _bilan(vs, auj),
    }


def _records_natation(lignes, auj):
    ns = [l for l in lignes if l[1] == "natation"]
    if not ns:
        return None
    temps = {}
    for sid, sp, debut, r in ns:
        for x in r.get("meilleurs_natation") or []:
            k = x["distance_m"]
            if k not in temps or x["temps_s"] < temps[k]["temps_s"]:
                temps[k] = {"distance_m": k, "temps_s": x["temps_s"], "id": sid, "jour": _jour_local(debut).isoformat()}
    a_saisir = sum(1 for l in ns if l[3].get("distance_a_saisir"))
    return {
        "temps": [temps[k] for k in DISTANCES_NATATION if k in temps],
        "meilleure_allure": _extreme(ns, "allure_100m_s", plus_grand=False,
                                     filtre=lambda r: (r.get("distance_m") or 0) >= 400),
        "plus_longue": _extreme(ns, "distance_m"), "plus_long_temps": _extreme(ns, "duree_mouvement_s"),
        "seances_a_saisir": a_saisir, "bilan": _bilan(ns, auj),
    }


def _nouveaux_records(cur, sport, resume):
    """Records battus par une seance qu'on importe (compare aux seances deja en base)."""
    lignes = [l for l in _toutes_seances(cur) if l[1] == sport]
    if not lignes:
        return []
    temps, puissance, _ = _meilleurs(lignes)
    out = []
    noms = {400: "400 m", 1000: "1 km", 3000: "3 km", 5000: "5 km", 10000: "10 km", 21097.5: "semi-marathon", 42195: "marathon"}
    for x in resume.get("meilleurs_temps") or []:
        anc = temps.get(x["distance_m"])
        if anc and x["temps_s"] < anc["temps_s"]:
            out.append(f"{noms.get(x['distance_m'], x['distance_m'])} en {_fmt_duree(x['temps_s'])} "
                       f"(ancien record {_fmt_duree(anc['temps_s'])})")
    for duree, watts in resume.get("courbe_puissance") or []:
        if duree not in (5, 60, 300, 1200, 3600):
            continue
        anc = puissance.get(duree)
        if anc and watts > anc["watts"]:
            out.append(f"puissance {_fmt_duree_courte(duree)} : {watts} W (ancien record {anc['watts']} W)")
    return out


def _drapeaux_records(cur, seance_id, sport, resume):
    """Efforts de cette seance qui sont les meilleurs de tout l'historique."""
    lignes = [l for l in _toutes_seances(cur) if l[1] == sport]
    temps, puissance, _ = _meilleurs(lignes)
    out = {"temps": [], "puissance": []}
    for k, v in temps.items():
        if v["id"] == seance_id:
            out["temps"].append(k)
    for k, v in puissance.items():
        if v["id"] == seance_id and k in DUREES_TUILES:
            out["puissance"].append(k)
    return out


def _fmt_duree(s):
    s = int(round(s))
    h, m, x = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}h{m:02d}'{x:02d}" if h else f"{m}'{x:02d}\""


def _fmt_duree_courte(s):
    return f"{s} s" if s < 60 else (f"{s // 60} min" if s < 3600 else f"{s // 3600} h")


# ---------------------------------------------------------------------------
# 7) Materiel : kilometrage et usure, pieces et entretiens (lot 32)
#    - un materiel « principal » (chaussures, velo...) est attribue aux seances ;
#    - une piece (pneu, chaine...) appartient a un materiel et compte les km des seances
#      de son parent depuis son montage (jusqu'a son retrait) ;
#    - un entretien (nettoyer la chaine...) revient tous les X km et/ou tous les X jours
#      apres la derniere fois qu'il a ete fait.
# ---------------------------------------------------------------------------
TYPES_MATERIEL = ("chaussures", "velo", "autre", "piece")


def _km_seances(cur, materiel_id, depuis=None, jusqu_a=None):
    """km des seances attribuees a un materiel, entre deux dates (incluse, exclue)."""
    cur.execute("""SELECT COALESCE(sum((resume->>'distance_m')::numeric), 0) / 1000.0, count(*), max(debut)
                   FROM fit_seance WHERE materiel_id=%s
                     AND (%s::date IS NULL OR debut >= %s::date)
                     AND (%s::date IS NULL OR debut < %s::date)""",
                (materiel_id, depuis, depuis, jusqu_a, jusqu_a))
    km, n, der = cur.fetchone()
    return float(km or 0), n, der


def _etat_usure(total, alerte):
    if not alerte:
        return None
    return "a_changer" if total >= alerte else ("bientot" if total >= alerte * 0.9 else "ok")


def _entretiens(cur, materiel, aujourd_hui=None):
    """Entretiens d'un materiel (dict de _liste_materiel), avec km et jours depuis la derniere fois."""
    auj = aujourd_hui or datetime.datetime.now(_FUSEAU).date()
    base_id = materiel["parent_id"] or materiel["id"]          # une piece roule avec son parent
    cur.execute("""SELECT id, nom, tous_km, tous_jours, fait_le, actif FROM sport_entretien
                   WHERE materiel_id=%s ORDER BY actif DESC, nom""", (materiel["id"],))
    out = []
    for eid, nom, tous_km, tous_jours, fait_le, actif in cur.fetchall():
        km, _, _ = _km_seances(cur, base_id, depuis=fait_le)
        jours = (auj - fait_le).days
        ratios = []
        if tous_km:
            ratios.append(km / float(tous_km))
        if tous_jours:
            ratios.append(jours / tous_jours)
        r = max(ratios) if ratios else 0
        etat = "du" if r >= 1 else ("bientot" if r >= 0.9 else "ok")
        restes = []
        if tous_km:
            restes.append(f"{max(0, round(float(tous_km) - km))} km")
        if tous_jours:
            restes.append(f"{max(0, tous_jours - jours)} j")
        cur.execute("SELECT fait_le, km FROM sport_entretien_fait WHERE entretien_id=%s "
                    "ORDER BY fait_le DESC, id DESC LIMIT 5", (eid,))
        histo = [{"fait_le": h[0].isoformat(), "km": float(h[1]) if h[1] is not None else None}
                 for h in cur.fetchall()]
        out.append({"id": eid, "nom": nom, "tous_km": float(tous_km) if tous_km is not None else None,
                    "tous_jours": tous_jours, "fait_le": fait_le.isoformat(), "actif": actif,
                    "km_depuis": round(km, 1), "jours_depuis": jours, "etat": etat if actif else None,
                    "reste": " ou ".join(restes), "historique": histo})
    return out


def _liste_materiel(cur, actifs_seulement=False, avec_entretiens=True):
    cur.execute("""SELECT id, nom, type, sport, km_initial, alerte_km, actif, par_defaut, parent_id,
                          monte_le, retire_le
                   FROM sport_materiel """ + (" WHERE actif " if actifs_seulement else "") + """
                   ORDER BY actif DESC, sport, cree_le DESC""")
    lignes = cur.fetchall()
    noms = {r[0]: r[1] for r in lignes}
    out = []
    for (mid, nom, typ, sport, km_init, alerte, actif, defaut, parent, monte, retire) in lignes:
        if parent:
            km, n, der = _km_seances(cur, parent, depuis=monte, jusqu_a=retire)
        else:
            km, n, der = _km_seances(cur, mid)
        total = float(km_init) + km
        alerte = float(alerte) if alerte is not None else None
        m = {"id": mid, "nom": nom, "type": typ, "sport": sport, "km_initial": float(km_init),
             "alerte_km": alerte, "actif": actif, "par_defaut": defaut,
             "km_seances": round(km, 1), "km_total": round(total, 1),
             "nb_seances": n, "derniere": der.isoformat() if der else None,
             "etat": _etat_usure(total, alerte),
             "parent_id": parent, "parent_nom": noms.get(parent) if parent else None, "piece": bool(parent),
             "monte_le": monte.isoformat() if monte else None, "retire_le": retire.isoformat() if retire else None}
        if avec_entretiens:
            m["entretiens"] = _entretiens(cur, m)
        out.append(m)
    return out


def _lire_materiel(payload, partiel=False):
    champs = {}
    if "nom" in payload or not partiel:
        nom = (payload.get("nom") or "").strip()
        if not nom:
            raise HTTPException(400, "Donne un nom au matériel.")
        champs["nom"] = nom[:120]
    if "type" in payload or not partiel:
        t = payload.get("type") or "chaussures"
        if t not in TYPES_MATERIEL:
            raise HTTPException(400, "Type de matériel inconnu.")
        champs["type"] = t
    if "sport" in payload or not partiel:
        sp = payload.get("sport") or "course"
        if sp not in LIBELLES_SPORT:
            raise HTTPException(400, "Sport inconnu.")
        champs["sport"] = sp
    if "km_initial" in payload or not partiel:
        k = _num(payload.get("km_initial")) or 0.0
        if k < 0:
            raise HTTPException(400, "Kilométrage initial négatif.")
        champs["km_initial"] = k
    if "alerte_km" in payload or not partiel:
        a = payload.get("alerte_km")
        a = None if a in ("", None) else _num(a)
        if a is not None and a <= 0:
            raise HTTPException(400, "Seuil d'alerte invalide.")
        champs["alerte_km"] = a
    for b in ("actif", "par_defaut"):
        if b in payload:
            champs[b] = bool(payload[b])
    if "monte_le" in payload:
        champs["monte_le"] = _date_ou_400(payload.get("monte_le"), "Date de montage invalide.")
    return champs


def _date_ou_400(v, message, defaut=None):
    if v in ("", None):
        return defaut
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(400, message)


@router.get("/materiel")
def materiel_liste():
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        return _liste_materiel(cur)


@router.post("/materiel")
def materiel_ajout(payload: dict = Body(...)):
    _init_tables()
    parent_id = payload.get("parent_id")
    with connexion() as conn, conn.cursor() as cur:
        if parent_id not in (None, ""):
            # Piece d'un materiel : meme sport que son parent, jamais attribuee aux seances.
            cur.execute("SELECT sport, parent_id FROM sport_materiel WHERE id=%s", (parent_id,))
            p = cur.fetchone()
            if not p:
                raise HTTPException(404, "Matériel parent introuvable.")
            if p[1]:
                raise HTTPException(400, "Une pièce ne peut pas avoir de pièces.")
            c = _lire_materiel({**payload, "type": "piece", "sport": p[0], "par_defaut": False})
            monte = c.get("monte_le") or datetime.datetime.now(_FUSEAU).date()
            cur.execute("INSERT INTO sport_materiel (nom, type, sport, km_initial, alerte_km, par_defaut, parent_id, monte_le) "
                        "VALUES (%s,'piece',%s,%s,%s,false,%s,%s) RETURNING id",
                        (c["nom"], c["sport"], c["km_initial"], c["alerte_km"], int(parent_id), monte))
            mid = cur.fetchone()[0]
            conn.commit()
            return {"id": mid, "seances_attribuees": 0}
        c = _lire_materiel(payload)
        if c["type"] == "piece":
            raise HTTPException(400, "Une pièce s'ajoute sous un matériel (parent).")
        if c.get("par_defaut"):
            cur.execute("UPDATE sport_materiel SET par_defaut=false WHERE sport=%s AND parent_id IS NULL",
                        (c["sport"],))
        cur.execute("INSERT INTO sport_materiel (nom, type, sport, km_initial, alerte_km, par_defaut) "
                    "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                    (c["nom"], c["type"], c["sport"], c["km_initial"], c["alerte_km"], c.get("par_defaut", False)))
        mid = cur.fetchone()[0]
        attribuees = 0
        if payload.get("attribuer_existantes"):
            # Seances de ce sport encore sans materiel, a partir d'une date facultative.
            depuis = payload.get("depuis")
            if depuis:
                cur.execute("UPDATE fit_seance SET materiel_id=%s WHERE sport=%s AND materiel_id IS NULL "
                            "AND debut >= %s::date", (mid, c["sport"], depuis))
            else:
                cur.execute("UPDATE fit_seance SET materiel_id=%s WHERE sport=%s AND materiel_id IS NULL",
                            (mid, c["sport"]))
            attribuees = cur.rowcount
        conn.commit()
    return {"id": mid, "seances_attribuees": attribuees}


@router.patch("/materiel/{materiel_id}")
def materiel_maj(materiel_id: int, payload: dict = Body(...)):
    _init_tables()
    c = _lire_materiel(payload, partiel=True)
    if not c:
        raise HTTPException(400, "Rien à mettre à jour.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT sport, parent_id FROM sport_materiel WHERE id=%s", (materiel_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Matériel introuvable.")
        if row[1]:
            # Une piece garde le sport de son parent et n'est jamais « par defaut ».
            c.pop("sport", None)
            c.pop("par_defaut", None)
            c["type"] = "piece"
            if c.get("actif") is False:
                c["retire_le"] = datetime.datetime.now(_FUSEAU).date()
            elif c.get("actif") is True:
                c["retire_le"] = None
        elif c.get("type") == "piece":
            raise HTTPException(400, "Type réservé aux pièces.")
        if c.get("par_defaut"):
            cur.execute("UPDATE sport_materiel SET par_defaut=false WHERE sport=%s AND parent_id IS NULL",
                        (c.get("sport", row[0]),))
        if c.get("actif") is False:
            c["par_defaut"] = False              # un materiel retire n'est plus propose par defaut
        sets = ", ".join(k + "=%s" for k in c)
        cur.execute("UPDATE sport_materiel SET " + sets + " WHERE id=%s", list(c.values()) + [materiel_id])
        conn.commit()
    return {"ok": True}


@router.post("/materiel/{materiel_id}/remplacer")
def materiel_remplacer(materiel_id: int, payload: dict = Body(default={})):
    """Piece remplacee : l'ancienne est retiree (gardee avec ses km), une neuve du meme nom
    (ou du nom donne) est montee aujourd'hui avec le meme seuil d'alerte."""
    _init_tables()
    auj = datetime.datetime.now(_FUSEAU).date()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, sport, alerte_km, parent_id, actif FROM sport_materiel WHERE id=%s", (materiel_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Pièce introuvable.")
        if not r[3]:
            raise HTTPException(400, "Seule une pièce se remplace (pour un matériel principal : ajoute-en un nouveau).")
        nom = ((payload or {}).get("nom") or "").strip()[:120] or r[0]
        cur.execute("UPDATE sport_materiel SET actif=false, retire_le=%s WHERE id=%s", (auj, materiel_id))
        cur.execute("INSERT INTO sport_materiel (nom, type, sport, km_initial, alerte_km, par_defaut, parent_id, monte_le) "
                    "VALUES (%s,'piece',%s,0,%s,false,%s,%s) RETURNING id", (nom, r[1], r[2], r[3], auj))
        nid = cur.fetchone()[0]
        conn.commit()
    return {"id": nid}


@router.delete("/materiel/{materiel_id}")
def materiel_suppr(materiel_id: int, request: Request):
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM sport_materiel WHERE id=%s", (materiel_id,))
        r = cur.fetchone()
        if r:
            # Le materiel part avec ses pieces et leurs entretiens (et leur historique).
            cur.execute("SELECT id FROM sport_materiel WHERE parent_id=%s ORDER BY id", (materiel_id,))
            pieces = [x[0] for x in cur.fetchall()]
            tous = [materiel_id] + pieces
            cur.execute("SELECT id FROM sport_entretien WHERE materiel_id = ANY(%s) ORDER BY id", (tous,))
            entretiens = [x[0] for x in cur.fetchall()]
            cur.execute("SELECT id FROM sport_entretien_fait WHERE entretien_id = ANY(%s) ORDER BY id", (entretiens,))
            faits = [x[0] for x in cur.fetchall()]
            cur.execute("SELECT id FROM fit_seance WHERE materiel_id=%s", (materiel_id,))
            seances = [x[0] for x in cur.fetchall()]
            corbeille.mettre(cur, "sport", f"Matériel « {r[0]} »",
                             [("sport_materiel", tous), ("sport_entretien", entretiens),
                              ("sport_entretien_fait", faits)],
                             liens=[("fit_seance", "materiel_id", materiel_id, seances)],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM sport_materiel WHERE id=%s", (materiel_id,))
        conn.commit()
    return {"ok": True}


def _lire_entretien(payload, partiel=False):
    c = {}
    if "nom" in payload or not partiel:
        nom = " ".join(str(payload.get("nom") or "").split())[:120]
        if not nom:
            raise HTTPException(400, "Donne un nom à l'entretien (ex : nettoyer la chaîne).")
        c["nom"] = nom
    for cle, mini in (("tous_km", 1), ("tous_jours", 1)):
        if cle in payload or not partiel:
            v = payload.get(cle)
            v = None if v in ("", None) else _num(v)
            if v is not None and v < mini:
                raise HTTPException(400, "Fréquence invalide.")
            c[cle] = (round(v, 1) if cle == "tous_km" else int(v)) if v is not None else None
    if not partiel and c.get("tous_km") is None and c.get("tous_jours") is None:
        raise HTTPException(400, "Indique une fréquence : tous les X km et/ou tous les X jours.")
    if "fait_le" in payload or not partiel:
        c["fait_le"] = _date_ou_400(payload.get("fait_le"), "Date invalide.",
                                    defaut=datetime.datetime.now(_FUSEAU).date())
    if "actif" in payload:
        c["actif"] = bool(payload["actif"])
    return c


@router.post("/materiel/{materiel_id}/entretiens")
def entretien_ajout(materiel_id: int, payload: dict = Body(...)):
    _init_tables()
    c = _lire_entretien(payload)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM sport_materiel WHERE id=%s", (materiel_id,))
        if not cur.fetchone():
            raise HTTPException(404, "Matériel introuvable.")
        cur.execute("INSERT INTO sport_entretien (materiel_id, nom, tous_km, tous_jours, fait_le) "
                    "VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (materiel_id, c["nom"], c["tous_km"], c["tous_jours"], c["fait_le"]))
        eid = cur.fetchone()[0]
        conn.commit()
    return {"id": eid}


@router.patch("/entretiens/{entretien_id}")
def entretien_maj(entretien_id: int, payload: dict = Body(...)):
    _init_tables()
    c = _lire_entretien(payload, partiel=True)
    if not c:
        raise HTTPException(400, "Rien à mettre à jour.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT tous_km, tous_jours FROM sport_entretien WHERE id=%s", (entretien_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Entretien introuvable.")
        km = c.get("tous_km", r[0]) if "tous_km" in c else r[0]
        jours = c.get("tous_jours", r[1]) if "tous_jours" in c else r[1]
        if km is None and jours is None:
            raise HTTPException(400, "Garde au moins une fréquence (km ou jours).")
        sets = ", ".join(k + "=%s" for k in c)
        cur.execute("UPDATE sport_entretien SET " + sets + " WHERE id=%s", list(c.values()) + [entretien_id])
        conn.commit()
    return {"ok": True}


@router.post("/entretiens/{entretien_id}/fait")
def entretien_fait(entretien_id: int, payload: dict = Body(default={})):
    """« Fait » : note la date (aujourd'hui par defaut) et les km parcourus depuis la fois d'avant,
    puis remet le compteur a zero."""
    _init_tables()
    quand = _date_ou_400((payload or {}).get("fait_le"), "Date invalide.",
                         defaut=datetime.datetime.now(_FUSEAU).date())
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT e.fait_le, COALESCE(m.parent_id, m.id) FROM sport_entretien e
                       JOIN sport_materiel m ON m.id = e.materiel_id WHERE e.id=%s""", (entretien_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Entretien introuvable.")
        km, _, _ = _km_seances(cur, r[1], depuis=r[0], jusqu_a=quand + datetime.timedelta(days=1))
        cur.execute("INSERT INTO sport_entretien_fait (entretien_id, fait_le, km) VALUES (%s,%s,%s)",
                    (entretien_id, quand, round(km, 1)))
        cur.execute("UPDATE sport_entretien SET fait_le=%s WHERE id=%s", (quand, entretien_id))
        conn.commit()
    return {"ok": True, "km": round(km, 1)}


@router.delete("/entretiens/{entretien_id}")
def entretien_suppr(entretien_id: int, request: Request):
    _init_tables()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM sport_entretien WHERE id=%s", (entretien_id,))
        r = cur.fetchone()
        if r:
            cur.execute("SELECT id FROM sport_entretien_fait WHERE entretien_id=%s ORDER BY id", (entretien_id,))
            faits = [x[0] for x in cur.fetchall()]
            corbeille.mettre(cur, "sport", f"Entretien « {r[0]} »",
                             [("sport_entretien", [entretien_id]), ("sport_entretien_fait", faits)],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM sport_entretien WHERE id=%s", (entretien_id,))
        conn.commit()
    return {"ok": True}


def type_valide(sport, valeur):
    """Type de seance accepte pour ce sport (accents et casse ignores) -> type, "" (effacer) ou None (refuse)."""
    import unicodedata
    plat = lambda t: "".join(c for c in unicodedata.normalize("NFD", str(t or "").strip().lower())
                             if unicodedata.category(c) != "Mn")
    v = plat(valeur)
    if not v:
        return ""
    synonymes = {"recuperation": "recup", "recovery": "recup", "easy": "endurance", "interval": "fractionne",
                 "intervals": "fractionne", "intervalles": "fractionne", "technical": "technique", "drills": "technique",
                 "long": "sortie longue", "long run": "sortie longue", "long ride": "sortie longue",
                 "commute": "trajet", "race": "competition", "course officielle": "competition",
                 "distance": "endurance"}
    v = synonymes.get(v, v)
    for t in TYPES_SEANCE.get(sport, TYPES_SEANCE["autre"]):
        if plat(t) == v:
            return t
    return None


def note_ressentie(valeur, maxi, nom):
    """Note entiere de 1 a maxi, ou None (vide = effacer). 400 sinon."""
    if valeur in (None, ""):
        return None
    f = None if isinstance(valeur, bool) else _num(valeur)
    if f is None or f != int(f) or not 1 <= f <= maxi:
        raise HTTPException(400, f"{nom} : une note entière de 1 à {maxi}.")
    return int(f)


@router.patch("/seances/{seance_id}")
def seance_maj(seance_id: int, payload: dict = Body(...)):
    """Changer le materiel utilise (ou aucun), le type de la seance, son contenu (texte libre) ;
    pour une natation sans longueurs, saisir la distance nagee et/ou la taille du bassin
    (valeur vide = effacer). Lot 60 : effort et forme ressentis, ou ressenti_passe (ne plus demander)."""
    _init_tables()
    saisies = [k for k in BORNES_SAISIE if k in payload]
    if not saisies and not any(k in payload for k in ("materiel_id", "type_seance", "contenu", "effort", "forme", "ressenti_passe")):
        raise HTTPException(400, "Rien à mettre à jour.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT resume, sport, type_seance, contenu, ressenti_effort, ressenti_forme FROM fit_seance "
                    "WHERE id=%s FOR UPDATE", (seance_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Séance introuvable.")
        sport, type_seance, contenu, effort, forme = row[1:]
        if "materiel_id" in payload:
            mid = payload.get("materiel_id")
            if mid not in (None, ""):
                cur.execute("SELECT 1 FROM sport_materiel WHERE id=%s AND parent_id IS NULL", (int(mid),))
                if not cur.fetchone():
                    raise HTTPException(404, "Matériel introuvable.")
            cur.execute("UPDATE fit_seance SET materiel_id=%s WHERE id=%s",
                        (None if mid in (None, "") else int(mid), seance_id))
        if "type_seance" in payload:
            t = type_valide(sport, payload.get("type_seance"))
            if t is None:
                raise HTTPException(400, "Type de séance inconnu pour ce sport. Types possibles : "
                                    + ", ".join(TYPES_SEANCE.get(sport, TYPES_SEANCE["autre"])) + ".")
            type_seance = t or None
            cur.execute("UPDATE fit_seance SET type_seance=%s WHERE id=%s", (type_seance, seance_id))
        if "contenu" in payload:
            contenu = str(payload.get("contenu") or "").replace("\r\n", "\n").strip()
            if len(contenu) > CONTENU_MAX:
                raise HTTPException(400, f"Contenu trop long ({CONTENU_MAX} caractères maximum).")
            contenu = contenu or None
            cur.execute("UPDATE fit_seance SET contenu=%s WHERE id=%s", (contenu, seance_id))
        if "effort" in payload or "forme" in payload:
            effort = note_ressentie(payload.get("effort", effort), len(EFFORTS), "Effort")
            forme = note_ressentie(payload.get("forme", forme), len(FORMES), "Forme")
            cur.execute("UPDATE fit_seance SET ressenti_effort=%s, ressenti_forme=%s, "
                        "ressenti_le=CASE WHEN %s THEN now() END WHERE id=%s",
                        (effort, forme, effort is not None or forme is not None, seance_id))
        elif payload.get("ressenti_passe"):
            cur.execute("UPDATE fit_seance SET ressenti_le=coalesce(ressenti_le, now()) WHERE id=%s", (seance_id,))
        resume = row[0] or {}
        if saisies:
            if not resume.get("sans_longueurs"):
                raise HTTPException(400, "La distance ne se saisit que pour une séance de natation sans longueurs.")
            saisie = dict(resume.get("saisie") or {})
            for k in saisies:
                v = payload.get(k)
                if v in (None, ""):
                    saisie.pop(k, None)
                    continue
                f = _num(str(v).replace(",", "."))
                mini, maxi = BORNES_SAISIE[k]
                if f is None or not (mini <= f <= maxi):
                    nom = "Distance" if k == "distance_m" else "Bassin"
                    raise HTTPException(400, f"{nom} hors limites ({mini}–{maxi} m).")
                saisie[k] = round(f, 1)
            _appliquer_saisie(resume, saisie)
            cur.execute("UPDATE fit_seance SET resume=%s::jsonb WHERE id=%s", (json.dumps(resume), seance_id))
        conn.commit()
    return {"ok": True, "distance_m": resume.get("distance_m"), "allure_100m_s": resume.get("allure_100m_s"),
            "nb_longueurs": resume.get("nb_longueurs"), "type_seance": type_seance, "contenu": contenu or "",
            "effort": effort, "forme": forme, "charge_ressentie": charge_ressentie(effort, resume)}
