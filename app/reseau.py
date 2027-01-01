"""reseau.py — État des lieux du réseau et du serveur, pour l'écran de la tablette (lot 30).

Page : /tablette/ (static/tablette/), pensée pour la tablette murale posée à côté du serveur.

Lot 49 : deux rythmes de lecture
--------------------------------
- GET /api/reseau/serveur (toutes les 5 s sur la tablette) : processeur, mémoire, charge, place,
  température. Lu dans /proc et /sys, donc en mémoire : ni disque, ni base, ni attente d'un
  service. Ces valeurs restent en direct même quand la box ou TrueNAS ne répondent plus.
- GET /api/reseau/etat (toutes les 15 s) : tout le reste.
Lot 51 : le détail d'un service et du serveur est dans mesures.py.

Ce qui est rassemblé (GET /api/reseau/etat, gardé 10 s en mémoire)
-----------------------------------------------------------------
- Appareils du réseau local, d'après la Freebox (freebox.py) : nom, IP, MAC, connecté ou
  non, dernière activité. Un appareil sans fiche est « inconnu » et mis en évidence.
- Fiches des appareils connus (table appareil_reseau, migration 19) : nom lisible, lien
  vers la page d'administration, note. Modifiées par PUT /api/reseau/appareils/{mac}.
  Pas de suppression (rien à faire passer par la corbeille).
- Internet et box : état de la connexion, débits, temps de fonctionnement de la box.
- Serveur : temps de fonctionnement, charge, mémoire, place libre sur le disque des données. L'application
  lit /proc du conteneur, qui donne les valeurs de la machine (même noyau).
- Services : réponse du hub, de la base, de Caddy, Vaultwarden, de
  l'interface TrueNAS, de la Freebox, d'Ollama (Navi, sur le PC de jeu) et, si HUB_SERVICE_EXTERNE est rempli, d'un service hors de la pile.
- Lot 31 : dernière sauvegarde du hub (alertes.etat_sauvegarde), pool ZFS et disques
  (truenas.py, gardé 5 min), arrivées et départs récents (presence.py), « connecté depuis ».

Accès de la tablette : jeton « kiosque »
----------------------------------------
La tablette ne garde PAS de session du hub (elle donnerait accès à tout pendant 30 jours).
Elle reçoit un jeton d'API aux droits « kiosque » (acces.py) : lecture de /api/reseau/
et modification des fiches d'appareils, rien d'autre. Il est créé par
POST /api/reseau/jeton-kiosque, réservé à ta session (la page s'en charge, puis te
déconnecte de la tablette). Créer un nouveau jeton révoque le précédent.
"""
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi import APIRouter, Body, HTTPException, Request

import acces
import freebox
import truenas
from db import connexion

router = APIRouter()

CACHE_S = 10                     # état gardé en mémoire (plusieurs écrans, rafraîchissements)
DELAI_SERVICE_S = 2              # attente maximale d'un service
RECENT_S = 24 * 3600             # appareil « nouveau » : vu pour la première fois il y a moins de 24 h
NOM_JETON_KIOSQUE = "Tablette kiosque"
DISQUE_DATA = os.environ.get("SAUVEGARDE_ETAT_DIR", "/app/etat-sauvegarde")   # dossier monté depuis le disque des données
HOTE_SERVEUR = os.environ.get("HUB_IP", "").strip() or "192.168.1.10"     # adresse du serveur sur le réseau local (.env)
# Lot 96 : port de l'interface de TrueNAS, lu dans l'adresse que le hub utilise déjà pour ses disques.
PORT_TRUENAS = urllib.parse.urlsplit(truenas.config()["url"]).port or 443

# Services surveillés : (identifiant, nom, vérification, lien d'administration).
# Vérifications : ("base",) requête SQL ; ("http", url) réponse 2xx ou 3xx ; ("tcp", hôte, port) port ouvert ;
# ("ollama",) adresse d'Ollama réglée dans Navi.
SERVICES = [
    ("hub", "Hub", ("interne",), f"https://{HOTE_SERVEUR}/"),
    ("base", "Base de données", ("base",), None),
    ("caddy", "Caddy (HTTPS)", ("tcp", "hub-caddy", 443), None),
    ("vaultwarden", "Vaultwarden", ("http", "http://hub-vaultwarden:80/alive"), f"https://{HOTE_SERVEUR}:2443/"),
    # Lot 51 : moteur de Navi (lot 43), sur le réseau « agent » qu'il partage avec l'app seulement.
    ("hermes", "Hermes", ("http", "http://hub-hermes:8642/health"), None),
    ("truenas", "Stockage", ("tcp", HOTE_SERVEUR, PORT_TRUENAS), f"https://{HOTE_SERVEUR}:{PORT_TRUENAS}/ui/"),
    ("freebox", "Box internet", ("box",), None),
    ("navi", "Navi (PC de jeu)", ("ollama",), None),
]

# Lot 31 : un service du serveur hors de la pile du hub, facultatif : « identifiant:port » dans HUB_SERVICE_EXTERNE.
EXTERNE_NOM, _, _port = os.environ.get("HUB_SERVICE_EXTERNE", "").strip().partition(":")
EXTERNE_PORT = int(_port) if EXTERNE_NOM and _port.isdigit() else None
if EXTERNE_PORT:
    SERVICES.append((EXTERNE_NOM, EXTERNE_NOM, ("tcp", HOTE_SERVEUR, EXTERNE_PORT), f"http://{HOTE_SERVEUR}:{EXTERNE_PORT}/"))

RE_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")

_cache = {"quand": 0.0, "etat": None}
_cache_verrou = threading.Lock()
_calcul_verrou = threading.Lock()     # lot 49 : un seul calcul de l'état à la fois
_box = {"jeton": None, "client": None}
_box_verrou = threading.Lock()


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------
def normaliser_mac(texte):
    """« 00-00-5E-00-53-01 » ou « 02:00:... » -> « 00:00:5e:00:53:01 », sinon None."""
    m = (texte or "").strip().lower().replace("-", ":")
    return m if RE_MAC.match(m) else None


def _iso(ts):
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).isoformat() if ts else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _texte(v, maxi):
    return " ".join(str(v or "").split())[:maxi]


def lien_valide(url):
    """Lien d'administration : vide, ou http(s)://hôte[...] (rien d'autre, ni javascript:)."""
    url = (url or "").strip()
    if not url:
        return ""
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or len(url) > 300 or any(c in url for c in " <>\"'"):
        raise HTTPException(400, "Lien invalide : il doit commencer par http:// ou https:// (ex. http://192.168.1.20/).")
    return url


def oublier_cache():
    with _cache_verrou:
        _cache["quand"], _cache["etat"] = 0.0, None


# ---------------------------------------------------------------------------
# Serveur (valeurs de la machine, lues depuis le conteneur)
# ---------------------------------------------------------------------------
def serveur():
    d = {}
    try:
        with open("/proc/uptime") as f:
            d["uptime_s"] = int(float(f.read().split()[0]))
    except (OSError, ValueError, IndexError):
        pass
    try:
        with open("/proc/loadavg") as f:
            d["charge"] = [float(x) for x in f.read().split()[:3]]
        d["coeurs"] = os.cpu_count()
    except (OSError, ValueError):
        pass
    m = memoire()
    if m:
        d["memoire"] = m
    try:
        s = os.statvfs(DISQUE_DATA)
        d["data"] = {"total_o": s.f_blocks * s.f_frsize, "libre_o": s.f_bavail * s.f_frsize}
    except OSError:
        pass
    d["processeur_pct"] = processeur()
    d["temperature"] = temperature_processeur()
    return d


# Lot 49 : processeur et température, pour l'affichage en direct.
STAT = "/proc/stat"
HWMON = "/sys/class/hwmon"
CPU_VIEUX_S = 30                 # mesure précédente plus vieille : on en refait une, courte
CPU_MESURE_S = 0.25
_cpu = {"quand": 0.0, "compteurs": None, "valeur": None}
_cpu_verrou = threading.Lock()


def _compteurs_cpu(chemin=None):
    """(temps total, temps au repos) de tous les cœurs depuis le démarrage, ou None."""
    try:
        with open(chemin or STAT) as f:
            champs = f.readline().split()
        if champs[0] != "cpu":
            return None
        v = [int(x) for x in champs[1:9]]      # user nice system idle iowait irq softirq steal
        return sum(v), v[3] + v[4]             # attente d'un disque : le processeur ne travaille pas
    except (OSError, ValueError, IndexError):
        return None


def _part_occupee(avant, apres):
    total = apres[0] - avant[0]
    if total <= 0:
        return None
    return round(100 * max(0.0, min(1.0, 1 - (apres[1] - avant[1]) / total)), 1)


def processeur():
    """Occupation du processeur (%) depuis la mesure précédente, ou None si illisible."""
    with _cpu_verrou:
        maintenant = time.monotonic()
        age = maintenant - _cpu["quand"]
        if _cpu["compteurs"] and age < 1:
            return _cpu["valeur"]              # deux écrans au même moment
        avant = _cpu["compteurs"]
        if avant is None or age > CPU_VIEUX_S:
            avant = _compteurs_cpu()           # moyenne trop ancienne : ce ne serait plus du direct
            time.sleep(CPU_MESURE_S)
        apres = _compteurs_cpu()
        valeur = _part_occupee(avant, apres) if avant and apres else None
        _cpu.update(quand=time.monotonic(), compteurs=apres, valeur=valeur)
        return valeur


def temperature_processeur(dossier=None):
    """Température la plus haute du processeur (°C), ou None si la machine ne la donne pas."""
    dossier = dossier or HWMON
    valeurs = []
    try:
        for capteur in os.listdir(dossier):
            chemin = os.path.join(dossier, capteur)
            try:
                with open(os.path.join(chemin, "name")) as f:
                    if f.read().strip() not in ("coretemp", "k10temp"):
                        continue
                for nom in os.listdir(chemin):
                    if re.fullmatch(r"temp\d+_input", nom):
                        with open(os.path.join(chemin, nom)) as f:
                            valeurs.append(int(f.read()) / 1000)
            except (OSError, ValueError):
                continue
    except OSError:
        return None
    valeurs = [v for v in valeurs if 0 < v < 130]
    return round(max(valeurs)) if valeurs else None


def memoire():
    """{"total_o", "disponible_o", "cache_zfs_o" si connu}, ou None."""
    infos = {}
    try:
        with open("/proc/meminfo") as f:
            for ligne in f:
                cle, _, reste = ligne.partition(":")
                if cle in ("MemTotal", "MemAvailable"):
                    infos[cle] = int(reste.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    if len(infos) < 2:
        return None
    m = {"total_o": infos["MemTotal"], "disponible_o": infos["MemAvailable"]}
    # Lot 31 : le cache ZFS (ARC) de TrueNAS compte comme « utilisé » pour le noyau, alors qu'il
    # se libère dès qu'un programme a besoin de mémoire. On le lit à part pour afficher la vraie
    # mémoire utilisée par les programmes.
    arc = cache_zfs()
    if arc is not None:
        m["cache_zfs_o"] = arc
    return m


ARCSTATS = "/proc/spl/kstat/zfs/arcstats"


def cache_zfs(chemin=None):
    """Taille actuelle du cache ZFS (ARC), en octets, ou None si illisible (pas de ZFS)."""
    try:
        with open(chemin or ARCSTATS) as f:
            for ligne in f:
                morceaux = ligne.split()
                if len(morceaux) == 3 and morceaux[0] == "size":
                    return int(morceaux[2])
    except (OSError, ValueError):
        pass
    return None


# ---------------------------------------------------------------------------
# Services
# ---------------------------------------------------------------------------
def _url_ollama():
    try:
        import navi
        with connexion() as conn, conn.cursor() as cur:
            return navi._reglages(cur)["ollama_url"].rstrip("/")
    except Exception:
        return None


def _verifier(verif, box_ok):
    """{"ok": bool, "ms": int|None, "detail": str}."""
    debut = time.monotonic()
    ms = lambda: int((time.monotonic() - debut) * 1000)
    genre = verif[0]
    try:
        if genre == "interne":
            return {"ok": True, "ms": 0, "detail": "répond"}
        if genre == "box":
            return {"ok": box_ok is not False, "ms": None,
                    "detail": "répond" if box_ok else ("injoignable" if box_ok is False else "non vérifiée")}
        if genre == "base":
            with connexion() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
            return {"ok": True, "ms": ms(), "detail": "répond"}
        if genre == "tcp":
            with socket.create_connection((verif[1], verif[2]), timeout=DELAI_SERVICE_S):
                pass
            return {"ok": True, "ms": ms(), "detail": "port ouvert"}
        if genre in ("http", "ollama"):
            url = verif[1] if genre == "http" else _url_ollama()
            if not url:
                return {"ok": False, "ms": None, "detail": "adresse inconnue"}
            if genre == "ollama":
                url += "/api/version"
            with urllib.request.urlopen(urllib.request.Request(url), timeout=DELAI_SERVICE_S) as r:
                r.read(2000)
            return {"ok": True, "ms": ms(), "detail": "répond"}
    except Exception:
        detail = "éteint ou Ollama arrêté" if genre == "ollama" else "ne répond pas"
        return {"ok": False, "ms": None, "detail": detail}
    return {"ok": False, "ms": None, "detail": "vérification inconnue"}


def services(box_ok=None):
    with ThreadPoolExecutor(max_workers=len(SERVICES)) as pool:
        resultats = list(pool.map(lambda s: _verifier(s[2], box_ok), SERVICES))
    return [{"id": s[0], "nom": s[1], "lien": s[3], **r} for s, r in zip(SERVICES, resultats)]


# ---------------------------------------------------------------------------
# Freebox
# ---------------------------------------------------------------------------
def _client_box():
    jeton = (os.environ.get("FREEBOX_APP_TOKEN") or "").strip()
    if not jeton:
        return None
    with _box_verrou:
        if _box["jeton"] != jeton or _box["client"] is None:
            _box["jeton"], _box["client"] = jeton, freebox.Freebox(jeton)
        return _box["client"]


def lire_box():
    """{"configure": bool, "ok": bool|None, "connexion", "systeme", "hotes", "erreurs"}."""
    fb = _client_box()
    res = {"configure": fb is not None, "ok": None, "connexion": None, "systeme": None, "hotes": None,
           "erreurs": [], "lien": freebox.url_box() + "/"}
    if fb is None:
        return res
    for cle, chemin in (("connexion", "connection/"), ("systeme", "system/"), ("hotes", "lan/browser/pub/")):
        try:
            res[cle] = fb.lire(chemin)
            res["ok"] = True
        except freebox.FreeboxErreur as e:
            res["erreurs"].append(f"{cle} : {e}")
            if "injoignable" in str(e):
                res["ok"] = False
                break
    return res


def internet(box):
    c = box.get("connexion") or {}
    s = box.get("systeme") or {}
    if not c and not s:
        return None
    temperatures = [x.get("value") for x in (s.get("sensors") or [])
                    if isinstance(x, dict) and isinstance(x.get("value"), (int, float))]
    return {
        "etat": c.get("state"),                     # « up », « down », « going_up »...
        "type": c.get("media") or c.get("type"),
        "ipv4": c.get("ipv4"),
        "debit_desc_bps": c.get("bandwidth_down"),  # débit de la ligne (bits/s)
        "debit_mont_bps": c.get("bandwidth_up"),
        "trafic_desc_o": c.get("rate_down"),        # trafic en ce moment (octets/s)
        "trafic_mont_o": c.get("rate_up"),
        "box_uptime_s": s.get("uptime_val"),
        "box_modele": ((s.get("model_info") or {}).get("pretty_name")) or s.get("board_name"),
        "box_firmware": s.get("firmware_version"),
        "box_temperature_max": max(temperatures) if temperatures else None,
    }


def lire_fiches():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT mac, nom, lien_admin, note, maj_le, moi, contact, contact_nom, prevenir "
                    "FROM appareil_reseau ORDER BY lower(nom)")
        return {r[0]: {"mac": r[0], "nom": r[1], "lien_admin": r[2] or "", "note": r[3] or "",
                       "maj_le": r[4].isoformat() if r[4] else None, "moi": bool(r[5]),
                       "contact": r[6], "contact_nom": r[7], "prevenir": r[8]} for r in cur.fetchall()}


# ---------------------------------------------------------------------------
# Contacts (lot 52) : fiches « type: contact » du dossier Contact/ du coffre
# ---------------------------------------------------------------------------
RECHERCHE_MIN = 2                # lettres à taper avant de proposer des noms
RECHERCHE_MAX = 6


def contacts():
    """[{"chemin", "nom", "formes"}] : toutes les fiches, avec les façons de désigner la personne."""
    import navi
    out = []
    for chemin, titre, contenu, alias in navi._requete(
            "SELECT chemin, titre, contenu, alias FROM obsidian_note WHERE chemin ILIKE 'Contact/%%' ORDER BY titre"):
        e = navi._entete_simple(contenu)
        if e.get("type") != "contact":
            continue
        nom = " ".join(x for x in (e.get("prenom"), e.get("nom")) if x) or titre
        formes = " | ".join(navi._sans_accents(x) for x in (nom, titre, e.get("surnom"), *(alias or [])) if x)
        out.append({"chemin": chemin, "nom": _texte(nom, 80), "formes": formes})
    return out


def _contact_choisi(chemin):
    """(chemin, nom) d'une fiche existante, ("", "") pour dissocier."""
    if not chemin:
        return "", ""
    for c in contacts():
        if c["chemin"] == chemin:
            return c["chemin"], c["nom"]
    raise HTTPException(400, "Cette fiche de contact n'existe pas (ou plus) : choisis un nom dans la liste.")


def lire_presence():
    """{mac: début de la connexion en cours (ISO)} d'après le suivi de presence.py (lot 31)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT mac, depuis FROM reseau_presence WHERE actif")
        return {r[0]: r[1].isoformat() for r in cur.fetchall()}


def appareils(hotes, fiches, maintenant=None, presence=None):
    """Fusionne les appareils vus par la box et les fiches. Ordre : connectés d'abord
    (inconnus en tête), puis les autres par dernière activité."""
    maintenant = maintenant or time.time()
    presence = presence or {}
    vus, out = set(), []
    for h in hotes or []:
        if not isinstance(h, dict):
            continue
        l2 = h.get("l2ident") or {}
        mac = normaliser_mac(l2.get("id"))
        if not mac or mac in vus:
            continue
        vus.add(mac)
        l3 = [c for c in (h.get("l3connectivities") or []) if isinstance(c, dict) and c.get("af") == "ipv4"]
        l3.sort(key=lambda c: (not c.get("active"), -(c.get("last_activity") or 0)))
        fiche = fiches.get(mac)
        premiere = h.get("first_activity") or 0
        out.append({
            "mac": mac,
            "nom": (fiche or {}).get("nom") or h.get("primary_name") or h.get("vendor_name") or mac,
            "nom_box": h.get("primary_name") or "",
            "fabricant": h.get("vendor_name") or "",
            "type": h.get("host_type") or "",
            "ip": l3[0].get("addr") if l3 else None,
            "actif": bool(h.get("active")),
            "derniere_activite": _iso(h.get("last_activity")),
            "premiere_activite": _iso(premiere),
            "nouveau": bool(premiere) and maintenant - premiere < RECENT_S,
            "connu": fiche is not None,
            "lien_admin": (fiche or {}).get("lien_admin", ""),
            "note": (fiche or {}).get("note", ""),
            "moi": bool((fiche or {}).get("moi")),
            "contact": (fiche or {}).get("contact", ""),
            "contact_nom": (fiche or {}).get("contact_nom", ""),
            "prevenir": (fiche or {}).get("prevenir", "toujours"),
            "connecte_depuis": presence.get(mac) if h.get("active") else None,
            "vu_par_la_box": True,
        })
    for mac, fiche in fiches.items():
        if mac not in vus:
            out.append({"mac": mac, "nom": fiche["nom"], "nom_box": "", "fabricant": "", "type": "",
                        "ip": None, "actif": False, "derniere_activite": None, "premiere_activite": None,
                        "nouveau": False, "connu": True, "lien_admin": fiche["lien_admin"], "note": fiche["note"],
                        "moi": bool(fiche.get("moi")), "connecte_depuis": None, "vu_par_la_box": False,
                        "contact": fiche.get("contact", ""), "contact_nom": fiche.get("contact_nom", ""),
                        "prevenir": fiche.get("prevenir", "toujours")})
    # Connectés : inconnus d'abord, puis par nom. Déconnectés : du plus récemment vu au plus ancien.
    actifs = sorted((a for a in out if a["actif"]), key=lambda a: (a["connu"], a["nom"].lower()))
    autres = sorted((a for a in out if not a["actif"]), key=lambda a: a["derniere_activite"] or "", reverse=True)
    return actifs + autres


# ---------------------------------------------------------------------------
# État complet
# ---------------------------------------------------------------------------
def _sans_erreur(fonction, defaut=None):
    try:
        return fonction()
    except Exception as e:
        print("Écran réseau :", getattr(fonction, "__name__", "?"), "illisible :", e)
        return defaut


def sauvegarde():
    """Dernière sauvegarde du hub, pour l'écran (fichiers d'état de sauvegarde-hub.sh)."""
    import alertes
    e = alertes.etat_sauvegarde()
    if not e.get("suivi"):
        return {"suivi": False}
    reussie = e.get("derniere_reussie") or {}
    return {"suivi": True, "derniere_reussie": reussie.get("fin"), "age_h": e.get("age_h"),
            "statut": e.get("statut"), "en_cours_min": e.get("en_cours_min"), "probleme": e.get("probleme")}


def stockage():
    return truenas.etat_sans_attendre()


def calculer_etat():
    import mesures
    import presence as presence_mod
    import tablette
    box = lire_box()
    liste = appareils(box.get("hotes"), lire_fiches(), presence=_sans_erreur(lire_presence, {}))
    return {
        "maj": datetime.now(timezone.utc).isoformat(),
        "serveur": serveur(),
        "services": mesures.resume_services(services(box["ok"])),
        "internet": internet(box),
        "freebox": {"configure": box["configure"], "ok": box["ok"], "erreurs": box["erreurs"], "lien": box["lien"]},
        "appareils": liste,
        "compte": {"connectes": sum(1 for a in liste if a["actif"]),
                   "inconnus_connectes": sum(1 for a in liste if a["actif"] and not a["connu"]),
                   "total": len(liste)},
        "page": _sans_erreur(tablette.version_page),
        "sauvegarde": _sans_erreur(sauvegarde, {"suivi": False}),
        "stockage": _sans_erreur(stockage),
        "historique": _sans_erreur(lambda: presence_mod.historique(jours=2, limite=12), []),
        "moi": _sans_erreur(presence_mod.presence_moi),
        "visiteurs": _sans_erreur(presence_mod.personnes_presentes, []),
    }


def etat(frais=False):
    def en_cache():
        with _cache_verrou:
            if not frais and _cache["etat"] and time.monotonic() - _cache["quand"] < CACHE_S:
                return _cache["etat"]
    e = en_cache()
    if e:
        return e
    with _calcul_verrou:
        e = en_cache()                 # un autre écran vient peut-être de le calculer
        if e:
            return e
        e = calculer_etat()
        with _cache_verrou:
            _cache["quand"], _cache["etat"] = time.monotonic(), e
        return e


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/reseau/etat")
def reseau_etat(frais: int = 0):
    return etat(bool(frais))


@router.get("/api/reseau/serveur")
def reseau_serveur():
    """Lot 49 : seulement le serveur, en direct (rien sur le disque, aucune attente)."""
    return {"maj": datetime.now(timezone.utc).isoformat(), "serveur": serveur()}


# Lot 59 : recherches de contacts permises à la tablette (fenêtre en secondes, nombre). Largement assez
# pour associer quelques appareils ; pas assez pour reconstituer la liste des contacts.
RECHERCHES_PERMISES = ((3600, 30), (86400, 60))
_recherches = []
_recherches_verrou = threading.Lock()


def _compter_recherche():
    maintenant = time.monotonic()
    with _recherches_verrou:
        _recherches[:] = [t for t in _recherches if maintenant - t < RECHERCHES_PERMISES[-1][0]]
        if any(sum(maintenant - t < duree for t in _recherches) >= nombre for duree, nombre in RECHERCHES_PERMISES):
            raise HTTPException(429, "trop de recherches sur la tablette. Réessaie plus tard, ou ouvre cette page sur ton PC.")
        _recherches.append(maintenant)


@router.get("/api/reseau/contacts")
def reseau_contacts(request: Request, q: str = ""):
    """Lot 52 : noms de contacts qui correspondent aux lettres tapées, pour associer un appareil.
    La tablette (jeton kiosque) y a accès : quelques noms seulement, jamais la liste entière ni le
    contenu d'une fiche."""
    import navi
    cherche = navi._sans_accents(q)
    if len(cherche) < RECHERCHE_MIN:
        return {"contacts": []}
    if not _est_moi(request):
        _compter_recherche()
    trouves = [c for c in contacts() if any(m.startswith(cherche) for forme in c["formes"].split(" | ")
                                            for m in (forme, *forme.split()))]
    return {"contacts": [{"chemin": c["chemin"], "nom": c["nom"]} for c in trouves[:RECHERCHE_MAX]]}


def _est_moi(request):
    """Vrai pour ta session ; faux pour un jeton (la tablette)."""
    return getattr(request.state, "acteur", None) == "moi"


def _changement_sensible(actuelle, moi, prevenir, lien, contact):
    """Vrai si la demande change ce qui protège : ton téléphone (il décide du niveau d'alerte), le contact
    ou l'annonce d'un appareil déjà associé, « ne jamais prévenir », ou un lien à ouvrir."""
    return bool((moi is not None and moi != bool(actuelle.get("moi")))
                or (prevenir == "jamais" and actuelle.get("prevenir") != "jamais")
                or (lien and lien != actuelle.get("lien_admin"))
                or (actuelle.get("contact") and contact != actuelle["contact"]))


def _signaler_approbation(mac, nom, contact_nom):
    """Lot 59 : nommer un appareil éteint son alerte, ou l'empêche d'exister. Le téléphone le dit donc toujours."""
    import alertes
    import presence
    try:
        with connexion() as conn, conn.cursor() as cur:
            absent = presence._ou_est_utilisateur(cur) == "absent"
            cur.execute("SELECT ip, fabricant FROM reseau_presence WHERE mac=%s", (mac,))
            ip, fabricant = cur.fetchone() or (None, None)
        detail = [f"« {nom} »", f"associé à {contact_nom}" if contact_nom else "", f"MAC {mac}", f"IP {ip}" if ip else "",
                  f"fabricant : {fabricant}" if fabricant else "", "" if ip or fabricant else "jamais vu sur le réseau"]
        ok, _ = alertes.notifier("Appareil approuvé en ton absence" if absent else "Appareil approuvé sur la tablette",
                                 " · ".join(x for x in detail if x) + ". Il ne déclenchera plus d'alerte. "
                                 "Si ce n'est pas toi, regarde qui a touché la tablette.",
                                 "urgent" if absent else "attention", tags=["shield"])
        if ok:
            acces.noter("systeme:presence", "NOTIF", "notification : appareil approuvé sur la tablette", 200)
    except Exception as e:
        print("Écran réseau : approbation non signalée :", e)


@router.put("/api/reseau/appareils/{mac}")
def reseau_fiche(mac: str, request: Request, payload: dict = Body(...)):
    """Crée ou modifie la fiche d'un appareil (nom lisible, lien d'administration, note, contact).
    « moi », « contact » et « prevenir » absents de la demande : valeurs inchangées.
    Lot 59 : depuis la tablette, ce qui peut faire taire une alerte ou ouvrir une autre adresse demande
    son code, et chaque appareil approuvé est signalé sur le téléphone."""
    m = normaliser_mac(mac)
    if not m:
        raise HTTPException(400, "Adresse MAC invalide.")
    nom = _texte(payload.get("nom"), 60)
    if not nom:
        raise HTTPException(400, "Donne un nom à l'appareil.")
    lien = lien_valide(payload.get("lien_admin"))
    note = _texte(payload.get("note"), 300)
    moi = payload.get("moi")
    if moi is not None and not isinstance(moi, bool):
        raise HTTPException(400, "« moi » vaut true ou false.")
    prevenir = payload.get("prevenir")
    if prevenir is not None and prevenir not in ("toujours", "absent", "jamais"):
        raise HTTPException(400, "« prevenir » vaut toujours, absent ou jamais.")
    contact = payload.get("contact")
    if contact is not None and not isinstance(contact, str):
        raise HTTPException(400, "« contact » est le chemin d'une fiche.")
    actuelle = lire_fiches().get(m) or {}
    if contact is None or contact == actuelle.get("contact"):
        # Fiche déjà associée : gardée même si sa note a été déplacée depuis.
        contact, contact_nom = actuelle.get("contact", ""), actuelle.get("contact_nom", "")
    else:
        contact, contact_nom = _contact_choisi(contact)
    if contact and (actuelle.get("moi") if moi is None else moi):
        raise HTTPException(400, "C'est ton téléphone ou celui d'un contact : choisis l'un des deux.")
    if not _est_moi(request) and _changement_sensible(actuelle, moi, prevenir, lien, contact):
        import auth
        auth.exiger_code_tablette(request, payload.get("code"))
    with connexion() as conn, conn.cursor() as cur:
        # « moi » absent de la demande : valeur inchangée (false pour une nouvelle fiche).
        cur.execute("""
            INSERT INTO appareil_reseau (mac, nom, lien_admin, note, moi, contact, contact_nom, prevenir)
            VALUES (%s,%s,%s,%s,COALESCE(%s, false),%s,%s,COALESCE(%s, 'toujours'))
            ON CONFLICT (mac) DO UPDATE SET nom=EXCLUDED.nom, lien_admin=EXCLUDED.lien_admin,
                note=EXCLUDED.note, moi=COALESCE(%s, appareil_reseau.moi), contact=EXCLUDED.contact,
                contact_nom=EXCLUDED.contact_nom, prevenir=COALESCE(%s, appareil_reseau.prevenir), maj_le=now()
            RETURNING mac, nom, lien_admin, note, moi, contact, contact_nom, prevenir
        """, (m, nom, lien, note, moi, contact, contact_nom, prevenir, moi, prevenir))
        r = cur.fetchone()
        conn.commit()
    oublier_cache()
    try:
        import alertes
        alertes.verifier()          # un appareil inconnu qui reçoit un nom : son alerte se résout
    except Exception as e:
        print("Écran réseau : alertes non vérifiées :", e)
    if not actuelle and not _est_moi(request):
        _signaler_approbation(m, nom, contact_nom)
    return {"mac": r[0], "nom": r[1], "lien_admin": r[2], "note": r[3], "moi": r[4],
            "contact": r[5], "contact_nom": r[6], "prevenir": r[7]}


@router.post("/api/reseau/jeton-kiosque")
def reseau_jeton_kiosque(request: Request):
    """Associe un écran (la tablette) : nouveau jeton « kiosque », l'ancien est révoqué.
    Réservé à ta session : un jeton, même en écriture, ne peut pas en créer."""
    acces._reserve_session(request)
    acces.revoquer_par_nom(NOM_JETON_KIOSQUE)
    cree = acces.creer_jeton(NOM_JETON_KIOSQUE, "kiosque")
    return {"jeton": cree["jeton"], "nom": cree["nom"],
            "detail": "Jeton gardé par cet écran seulement. Pour le retirer : Réglages > Jetons > Révoquer."}
