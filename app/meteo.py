"""meteo.py — meteo (Open-Meteo) : previsions du jour et des seances prevues du calendrier « Sport ».

Ce qui sort du serveur :
  - vers api.open-meteo.com : des coordonnees ARRONDIES a 0,01° (~1 km) et rien d'autre
    (pas de compte, pas de cle) ; une lecture par position et par heure au plus (cache en base) ;
  - vers Nominatim (deja utilise par les photos) : le texte du champ « lieu » d'une seance
    du calendrier Sport, une seule fois par lieu (cache en base), et le lieu par defaut quand
    tu le changes.
Lieu par defaut : Paris, modifiable dans la tuile Meteo du bandeau.

Endpoints : GET /api/meteo (jour + demain + seances des 7 prochains jours),
PUT /api/meteo/reglages {lieu}. Utilise aussi par Navi (outil « meteo »).
"""
import datetime
import json
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

from fastapi import APIRouter, Body, HTTPException

from db import connexion
from commun import _f

router = APIRouter()

DEFAUT = {"nom": "Paris", "latitude": 48.86, "longitude": 2.35}
CACHE_S = 3600                    # une lecture Open-Meteo par position et par heure au plus
JOURS_PREVISION = 8
UA = "MonHubPerso/1.0 (dashboard personnel auto-heberge)"
HORAIRE = ("temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,"
           "wind_speed_10m,wind_gusts_10m")
QUOTIDIEN = ("weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,precipitation_sum,"
             "precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max,sunrise,sunset")

# Codes meteo WMO (documentation Open-Meteo) -> libelle francais et pictogramme.
CODES = {0: ("Ciel clair", "☀️"), 1: ("Plutôt dégagé", "🌤"), 2: ("Partiellement nuageux", "⛅"), 3: ("Couvert", "☁️"),
         45: ("Brouillard", "🌫"), 48: ("Brouillard givrant", "🌫"),
         51: ("Bruine légère", "🌦"), 53: ("Bruine", "🌦"), 55: ("Bruine forte", "🌧"),
         56: ("Bruine verglaçante", "🌧"), 57: ("Bruine verglaçante forte", "🌧"),
         61: ("Pluie faible", "🌦"), 63: ("Pluie", "🌧"), 65: ("Pluie forte", "🌧"),
         66: ("Pluie verglaçante", "🌧"), 67: ("Pluie verglaçante forte", "🌧"),
         71: ("Neige faible", "🌨"), 73: ("Neige", "🌨"), 75: ("Neige forte", "❄️"), 77: ("Grains de neige", "🌨"),
         80: ("Averses faibles", "🌦"), 81: ("Averses", "🌧"), 82: ("Averses violentes", "⛈"),
         85: ("Averses de neige", "🌨"), 86: ("Averses de neige fortes", "❄️"),
         95: ("Orage", "⛈"), 96: ("Orage avec grêle", "⛈"), 99: ("Orage avec forte grêle", "⛈")}

# Seuils des points d'attention d'une seance (faits, pas des conseils).
CHALEUR_C, FROID_C, VENT_KMH, RAFALES_KMH, PLUIE_PCT = 28, 5, 30, 50, 60


def code_meteo(code):
    lib, ic = CODES.get(int(code) if code is not None else -1, ("—", "·"))
    return {"code": code, "libelle": lib, "icone": ic}


def _norm(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    return " ".join("".join(c for c in t if unicodedata.category(c) != "Mn").split())


def interieur(lieu):
    """Seance a la maison (« Home trainer ») : ni meteo, ni recherche du lieu sur Internet."""
    return bool(re.search(r"home.?trainer|interieur|indoor", _norm(lieu)))


def _cle(lat, lon):
    return f"{round(lat, 2):.2f},{round(lon, 2):.2f}"


# ---------------------------------------------------------------------------
# Lieux
# ---------------------------------------------------------------------------
def lieu_defaut(cur):
    cur.execute("SELECT cle, valeur FROM reglage WHERE cle IN ('meteo_nom', 'meteo_lat', 'meteo_lon')")
    r = dict(cur.fetchall())
    lat, lon = _f(r.get("meteo_lat")), _f(r.get("meteo_lon"))
    if lat is None or lon is None:
        return dict(DEFAUT)
    return {"nom": r.get("meteo_nom") or "Lieu choisi", "latitude": lat, "longitude": lon}


def _nominatim(texte):
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": texte, "format": "json", "limit": 1, "addressdetails": 0})
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fr"})
    with urllib.request.urlopen(req, timeout=8) as rep:
        data = json.loads(rep.read().decode("utf-8"))
    if not data:
        return None
    return round(float(data[0]["lat"]), 4), round(float(data[0]["lon"]), 4)


def geocoder(cur, texte):
    """Texte d'un lieu -> (lat, lon) ou None ; chaque texte n'est cherche qu'une fois (cache meteo_lieu)."""
    cle = _norm(texte)[:200]
    if len(cle) < 2:
        return None
    cur.execute("SELECT latitude, longitude, trouve FROM meteo_lieu WHERE texte=%s", (cle,))
    r = cur.fetchone()
    if r:
        return (r[0], r[1]) if r[2] else None
    try:
        pos = _nominatim(texte.strip()[:200])
    except Exception as e:
        print("Meteo : geocodage impossible :", e)
        return None                      # pas mis en cache : on reessaiera plus tard
    cur.execute("INSERT INTO meteo_lieu (texte, latitude, longitude, trouve) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (texte) DO NOTHING",
                (cle, pos[0] if pos else None, pos[1] if pos else None, pos is not None))
    cur.connection.commit()
    return pos


# ---------------------------------------------------------------------------
# Previsions (cache d'une heure)
# ---------------------------------------------------------------------------
def _open_meteo(lat, lon):
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": f"{round(lat, 2):.2f}", "longitude": f"{round(lon, 2):.2f}",
        "hourly": HORAIRE, "daily": QUOTIDIEN, "timezone": "Europe/Paris", "forecast_days": JOURS_PREVISION})
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=10) as rep:
        return json.loads(rep.read().decode("utf-8"))


# Lot 40 : la page ne doit pas attendre Open-Meteo. Une prevision de moins de 12 h est affichee
# tout de suite, et relue en tache de fond ; la page redemande la meteo quelques secondes apres.
FOND_MAX_S = 12 * 3600
FOND_ESSAI_S = 120                # au plus un essai toutes les 2 min si Open-Meteo ne repond pas
_fond = {}                        # position -> instant (monotonic) du dernier essai
_fond_echecs = set()              # positions dont la derniere relecture en fond a echoue
_fond_verrou = threading.Lock()


def _relire_en_fond(lat, lon):
    cle = _cle(lat, lon)
    with _fond_verrou:
        if time.monotonic() - _fond.get(cle, -FOND_ESSAI_S) < FOND_ESSAI_S:
            return
        _fond[cle] = time.monotonic()

    def lire():
        try:
            with connexion() as conn, conn.cursor() as cur:
                _, _, echec = previsions(cur, lat, lon)
            (_fond_echecs.add if echec else _fond_echecs.discard)(cle)
        except Exception as e:
            _fond_echecs.add(cle)
            print("Meteo : relecture en fond impossible :", e)
    threading.Thread(target=lire, daemon=True).start()


def previsions(cur, lat, lon, attendre=True):
    """Reponse Open-Meteo pour cette position (cache en base, relue au plus une fois par heure).
    Si Open-Meteo est injoignable, on rend la derniere reponse connue (marquee « ancienne »).
    attendre=False (page) : rend une prevision de moins de 12 h sans attendre la relecture.
    Navi et le recap du matin gardent attendre=True : toujours la derniere prevision."""
    cle = _cle(lat, lon)
    cur.execute("SELECT donnees, lu_le, now() - lu_le < make_interval(secs => %s) FROM meteo_cache WHERE cle=%s",
                (CACHE_S, cle))
    r = cur.fetchone()
    if r and r[2]:
        return r[0], r[1], False
    if r and not attendre:
        age = (datetime.datetime.now(datetime.timezone.utc) - r[1]).total_seconds()
        if age < FOND_MAX_S:
            _relire_en_fond(lat, lon)
            return r[0], r[1], cle in _fond_echecs
    try:
        d = _open_meteo(lat, lon)
        if "hourly" not in d or "daily" not in d:
            raise ValueError(d.get("reason") or "réponse incomplète")
    except Exception as e:
        print("Meteo : Open-Meteo injoignable :", e)
        if r:
            return r[0], r[1], True
        raise HTTPException(502, "Open-Meteo injoignable (le serveur a-t-il accès à Internet ?)")
    cur.execute("""INSERT INTO meteo_cache (cle, donnees, lu_le) VALUES (%s,%s::jsonb, now())
                   ON CONFLICT (cle) DO UPDATE SET donnees=EXCLUDED.donnees, lu_le=now() RETURNING lu_le""",
                (cle, json.dumps(d)))
    lu = cur.fetchone()[0]
    cur.connection.commit()
    return d, lu, False


def _r(v, dec=0):
    if v is None:
        return None
    return round(float(v)) if dec == 0 else round(float(v), dec)


def resume_jour(d, jour):
    """Resume d'un jour (date) a partir de la partie « daily »."""
    q = d.get("daily") or {}
    try:
        i = q.get("time", []).index(jour.isoformat())
    except ValueError:
        return None
    v = lambda k: (q.get(k) or [None] * (i + 1))[i]
    return dict(code_meteo(v("weather_code")), jour=jour.isoformat(),
                t_max=_r(v("temperature_2m_max")), t_min=_r(v("temperature_2m_min")),
                ressenti_max=_r(v("apparent_temperature_max")), pluie_mm=_r(v("precipitation_sum"), 1),
                pluie_proba=_r(v("precipitation_probability_max")), vent_max=_r(v("wind_speed_10m_max")),
                rafales_max=_r(v("wind_gusts_10m_max")),
                lever=(v("sunrise") or "")[11:16] or None, coucher=(v("sunset") or "")[11:16] or None)


def creneau(d, jour, heure, minutes):
    """Meteo sur un creneau (jour, « HH:MM », duree) a partir de la partie « hourly »."""
    h = d.get("hourly") or {}
    temps = h.get("time") or []
    try:
        hh, mm = (int(x) for x in (heure or "12:00").split(":")[:2])
    except ValueError:
        hh, mm = 12, 0
    debut = datetime.datetime.combine(jour, datetime.time(hh, mm))
    fin = debut + datetime.timedelta(minutes=max(minutes or 60, 30))
    idx = [i for i, t in enumerate(temps)
           if debut.replace(minute=0) <= datetime.datetime.fromisoformat(t) < fin]
    if not idx:
        return None
    col = lambda k: [h[k][i] for i in idx if h.get(k) and h[k][i] is not None]
    temp, ress, proba = col("temperature_2m"), col("apparent_temperature"), col("precipitation_probability")
    pluie, vent, raf, codes = col("precipitation"), col("wind_speed_10m"), col("wind_gusts_10m"), col("weather_code")
    pire = max(codes) if codes else None          # le code le plus eleve = le temps le plus marque
    out = dict(code_meteo(pire), t_min=_r(min(temp)) if temp else None, t_max=_r(max(temp)) if temp else None,
               ressenti_min=_r(min(ress)) if ress else None, ressenti_max=_r(max(ress)) if ress else None,
               pluie_proba=_r(max(proba)) if proba else None, pluie_mm=_r(sum(pluie), 1) if pluie else None,
               vent_max=_r(max(vent)) if vent else None, rafales_max=_r(max(raf)) if raf else None)
    att = []
    if out["ressenti_max"] is not None and out["ressenti_max"] >= CHALEUR_C:
        att.append(f"chaleur (ressenti jusqu'à {out['ressenti_max']} °C)")
    if out["ressenti_min"] is not None and out["ressenti_min"] <= FROID_C:
        att.append(f"froid (ressenti {out['ressenti_min']} °C)")
    if (out["vent_max"] or 0) >= VENT_KMH or (out["rafales_max"] or 0) >= RAFALES_KMH:
        att.append(f"vent {out['vent_max']} km/h, rafales {out['rafales_max']} km/h")
    if (out["pluie_proba"] or 0) >= PLUIE_PCT:
        att.append(f"pluie probable ({out['pluie_proba']} %)")
    if pire is not None and pire >= 95:
        att.append("orage")
    out["attention"] = att
    return out


# ---------------------------------------------------------------------------
# Seances prevues (calendrier « Sport ») et leur meteo
# ---------------------------------------------------------------------------
def seances_a_venir(cur, jours=7, attendre=True):
    """Seances du calendrier Sport, d'aujourd'hui a J+jours, avec la meteo de leur creneau et de leur lieu."""
    import agenda
    import nutrition
    auj = datetime.date.today()
    fin = auj + datetime.timedelta(days=jours)
    mois = {(auj.year, auj.month), (fin.year, fin.month)}
    evs = []
    for a, m in sorted(mois):
        evs += [e for e in agenda.agenda_mois(a, m)
                if auj.isoformat() <= e.get("jour", "") <= fin.isoformat()
                and "sport" in _norm(e.get("calendrier"))]
    evs.sort(key=lambda e: (e["jour"], e.get("heure") or ""))
    defaut = lieu_defaut(cur)
    maintenant = datetime.datetime.now().strftime("%H:%M")
    out = []
    for e in evs:
        if e["jour"] == auj.isoformat() and e.get("heure") and e["heure"] < maintenant:
            continue                                      # deja passee aujourd'hui
        jour = datetime.date.fromisoformat(e["jour"])
        minutes = nutrition.duree_titre(e.get("titre")) or agenda.minutes(e) or nutrition.DUREE_DEFAUT_MIN
        lieu, pos = defaut["nom"], (defaut["latitude"], defaut["longitude"])
        if interieur(e.get("lieu")):
            out.append({"titre": e.get("titre"), "jour": e["jour"], "heure": e.get("heure"), "minutes": minutes,
                        "externe": bool(e.get("externe")), "sport": nutrition.famille_titre(e.get("titre")),
                        "lieu": e["lieu"].strip(), "meteo": None, "hors_horizon": False, "interieur": True})
            continue
        if (e.get("lieu") or "").strip():
            trouve = geocoder(cur, e["lieu"])
            if trouve:
                lieu, pos = e["lieu"].strip(), trouve
            else:
                lieu = defaut["nom"] + f" (lieu « {e['lieu'].strip()} » non trouvé)"
        try:
            d, _, _ = previsions(cur, *pos, attendre=attendre)
            m = creneau(d, jour, e.get("heure"), minutes)
        except HTTPException:
            m = None
        out.append({"titre": e.get("titre"), "jour": e["jour"], "heure": e.get("heure"), "minutes": minutes,
                    "externe": bool(e.get("externe")),          # calendrier externe (lien ICS) : texte venu d'ailleurs
                    "sport": nutrition.famille_titre(e.get("titre")), "lieu": lieu, "meteo": m,
                    "hors_horizon": m is None and jour < auj + datetime.timedelta(days=JOURS_PREVISION)})
    return out


def actuel(d):
    """Temps de l'heure en cours, ou None si la prévision ne la couvre pas."""
    maintenant = datetime.datetime.now()
    h = d.get("hourly") or {}
    i = next((k for k, t in enumerate(h.get("time") or [])
              if datetime.datetime.fromisoformat(t) <= maintenant < datetime.datetime.fromisoformat(t) + datetime.timedelta(hours=1)), None)
    if i is None:
        return None
    return dict(code_meteo(h["weather_code"][i]), temperature=_r(h["temperature_2m"][i]),
                ressenti=_r(h["apparent_temperature"][i]), vent=_r(h["wind_speed_10m"][i]),
                pluie_proba=_r(h["precipitation_probability"][i]))


def donnees(cur, jours_seances=7, attendre=True):
    lieu = lieu_defaut(cur)
    d, lu, ancienne = previsions(cur, lieu["latitude"], lieu["longitude"], attendre=attendre)
    auj = datetime.date.today()
    return {"lieu": lieu, "lu_le": lu.isoformat() if lu else None, "ancienne": ancienne,
            "maintenant": actuel(d), "aujourd_hui": resume_jour(d, auj),
            "demain": resume_jour(d, auj + datetime.timedelta(days=1)),
            "jours": [x for x in (resume_jour(d, auj + datetime.timedelta(days=k)) for k in range(JOURS_PREVISION)) if x],
            "seances": seances_a_venir(cur, jours_seances, attendre=attendre)}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/meteo")
def meteo():
    with connexion() as conn, conn.cursor() as cur:
        d = donnees(cur, attendre=False)
    # « a_relire » : une prevision plus recente arrive, la page redemandera dans quelques secondes.
    lu = datetime.datetime.fromisoformat(d["lu_le"]) if d["lu_le"] else None
    d["a_relire"] = bool(lu and (datetime.datetime.now(datetime.timezone.utc) - lu).total_seconds() >= CACHE_S)
    return d


@router.put("/api/meteo/reglages")
def meteo_reglages(payload: dict = Body(...)):
    """{lieu: "Annecy"} : cherche le lieu (Nominatim) et en fait le lieu par defaut ; {lieu: ""} : Paris."""
    texte = " ".join(str(payload.get("lieu") or "").split())[:120]
    with connexion() as conn, conn.cursor() as cur:
        if not texte:
            valeurs = {"meteo_nom": None, "meteo_lat": None, "meteo_lon": None}
        else:
            if not re.search(r"\w{2}", texte):
                raise HTTPException(400, "Lieu invalide.")
            pos = geocoder(cur, texte)
            if not pos:
                raise HTTPException(404, f"Lieu « {texte} » introuvable.")
            valeurs = {"meteo_nom": texte, "meteo_lat": str(pos[0]), "meteo_lon": str(pos[1])}
        for cle, v in valeurs.items():
            cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) "
                        "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur", (cle, v))
        conn.commit()
        return lieu_defaut(cur)
