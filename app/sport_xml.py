"""sport_xml.py — seances GPX et TCX, les deux formats que presque toutes les applis savent exporter.

Le fichier est mis a la forme des messages d'un .fit, puis suit exactement la meme analyse
(sport_fit.py) : memes courbes, zones, records et charge. Ce que le fichier ne contient pas (puissance,
longueurs de bassin...) manque, rien n'est invente.

Un fichier vient de l'exterieur : pas de declaration d'entites (bombes XML), aucun acces au reseau.
"""
import datetime

from commun import lire_xml

SPORTS = (("run", "running"), ("course", "running"), ("trail", "running"), ("jog", "running"), ("bik", "cycling"),
          ("cycl", "cycling"), ("rid", "cycling"), ("velo", "cycling"), ("vélo", "cycling"), ("swim", "swimming"),
          ("natation", "swimming"), ("walk", "walking"), ("marche", "walking"), ("hik", "hiking"), ("rando", "hiking"))


def est_xml(data):
    return data[:400].lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<")


def _texte(e, *chemin):
    for nom in chemin:
        e = next((x for x in e if x.tag == nom), None) if e is not None else None
    return e.text.strip() if e is not None and e.text else None


def _nombre(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _heure(v):
    try:
        t = datetime.datetime.fromisoformat((v or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)).replace(microsecond=0)


def _sport(texte):
    bas = (texte or "").lower()
    return next((s for motif, s in SPORTS if motif in bas), "generic")


def _mesure(heure, lat, lon, **valeurs):
    demi = lambda v: int(v * 2 ** 31 / 180) if v is not None else None       # unite des positions d'un .fit
    m = {"timestamp": heure, "position_lat": demi(lat), "position_long": demi(lon), **valeurs}
    return {k: v for k, v in m.items() if v is not None}


def _gpx(racine):
    mesures, sport = [], None
    for piste in (x for x in racine if x.tag == "trk"):
        sport = sport or _texte(piste, "type") or _texte(piste, "name")
        for p in piste.iter("trkpt"):
            ext = {x.tag: x.text for x in p.iter() if x.tag in ("hr", "cad", "power", "atemp")}
            t = _heure(_texte(p, "time"))
            if t:
                mesures.append(_mesure(t, _nombre(p.get("lat")), _nombre(p.get("lon")), enhanced_altitude=_nombre(_texte(p, "ele")),
                                       heart_rate=_nombre(ext.get("hr")), cadence=_nombre(ext.get("cad")),
                                       power=_nombre(ext.get("power")), temperature=_nombre(ext.get("atemp"))))
    return mesures, _sport(sport), {}, racine.get("creator")


def _tcx(racine):
    act = next(racine.iter("activity"), None)
    if act is None:
        return [], "generic", {}, None
    mesures, totaux = [], {"total_calories": 0.0, "total_timer_time": 0.0, "total_distance": 0.0}
    for tour in (x for x in act if x.tag == "lap"):
        for cle, nom in (("total_calories", "calories"), ("total_timer_time", "totaltimeseconds"), ("total_distance", "distancemeters")):
            totaux[cle] += _nombre(_texte(tour, nom)) or 0
        for p in tour.iter("trackpoint"):
            ext = {x.tag: x.text for x in p.iter() if x.tag in ("watts", "speed", "runcadence")}
            t = _heure(_texte(p, "time"))
            if t:
                mesures.append(_mesure(t, _nombre(_texte(p, "position", "latitudedegrees")), _nombre(_texte(p, "position", "longitudedegrees")),
                                       enhanced_altitude=_nombre(_texte(p, "altitudemeters")), distance=_nombre(_texte(p, "distancemeters")),
                                       heart_rate=_nombre(_texte(p, "heartratebpm", "value")), enhanced_speed=_nombre(ext.get("speed")),
                                       cadence=_nombre(_texte(p, "cadence")) or _nombre(ext.get("runcadence")), power=_nombre(ext.get("watts"))))
    appareil = next((x for x in act if x.tag == "creator"), None)
    return mesures, _sport(act.get("Sport")), {k: v for k, v in totaux.items() if v}, _texte(appareil, "name")


def lire(data):
    """Octets d'un .gpx ou d'un .tcx -> messages a la forme du SDK FIT."""
    racine = lire_xml(data)
    if racine.tag == "gpx":
        mesures, sport, totaux, appareil = _gpx(racine)
    elif racine.tag == "trainingcenterdatabase":
        mesures, sport, totaux, appareil = _tcx(racine)
    else:
        raise ValueError("Ce fichier n'est ni un GPX ni un TCX.")
    if len(mesures) < 2:
        raise ValueError("Ce fichier ne contient pas de mesures datées : rien à analyser (un simple itinéraire, par exemple).")
    mesures.sort(key=lambda m: m["timestamp"])
    debut, fin = mesures[0]["timestamp"], mesures[-1]["timestamp"]
    session = {"sport": sport, "sub_sport": "generic", "start_time": debut, "timestamp": fin,
               "total_elapsed_time": (fin - debut).total_seconds(), **totaux}
    return {"session_mesgs": [session], "record_mesgs": mesures,
            "device_info_mesgs": [{"device_index": "creator", "product_name": appareil[:80]}] if appareil else []}
