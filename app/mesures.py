"""mesures.py — détail de chaque service et du serveur, pour les pages de la tablette (lot 51).

- GET /api/reseau/services/{id} : un service (processeur, mémoire, réseau, disque, stockage, santé,
  et ce que le service dit de lui-même : base, Ollama, Freebox, TrueNAS).
- GET /api/reseau/serveur/detail : la machine (cœurs, courbes sur 24 h, disques, conteneurs les plus
  gourmands, alertes TrueNAS).
Les deux sont sous /api/reseau/, donc lisibles avec le jeton « kiosque ».

D'où viennent les chiffres des conteneurs : le hub n'a PAS accès à Docker (cet accès vaudrait les
droits root sur le serveur). Le conteneur « hub-mesures », sans réseau, écrit un fichier en mémoire vive
(hub/mesures/mesures.py) que le hub lit seulement. Fichier absent ou trop vieux : la page le dit,
et n'affiche jamais de vieux chiffres comme s'ils étaient actuels.
"""
import json
import os
import re
import threading
import time
import urllib.request
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

import reseau
from db import connexion

router = APIRouter()

FICHIER = os.environ.get("MESURES_FICHIER", "/app/mesures/etat.json")
VIEUX_S = 60                     # écrit toutes les 10 s : au-delà d'une minute, « hub-mesures » est arrêté
INFOS_S = 30                     # ce que le service dit de lui-même, gardé 30 s
RELEVE_S = 60                    # courbes du serveur : un point par minute...
RELEVES_MAX = 24 * 60            # ... sur 24 h, en mémoire (repart de zéro quand le hub redémarre)

CONTENEURS = {"hub": "hub-app", "base": "hub-db", "caddy": "hub-caddy", "vaultwarden": "hub-vaultwarden",
              "hermes": "hub-hermes"}

_historique = deque(maxlen=RELEVES_MAX)     # (instant, cpu %, mémoire %, température)
_infos = {}                                 # id du service -> (instant, liste)
_releve = {"quand": 0.0, "coeurs": None, "disques": None}
_verrou = threading.Lock()


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


# ---------------------------------------------------------------------------
# Conteneurs (fichier de « hub-mesures »)
# ---------------------------------------------------------------------------
def lire_conteneurs():
    """({nom: mesures}, tailles des volumes, raison) ; raison : None si les chiffres sont actuels."""
    try:
        with open(FICHIER, encoding="utf-8") as f:
            d = json.load(f)
        age = time.time() - float(d["maj"])
        conteneurs = d["conteneurs"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}, {}, "Les mesures ne sont pas disponibles : le conteneur « hub-mesures » n'est pas démarré."
    if age > VIEUX_S:
        return {}, {}, f"Les mesures sont arrêtées depuis {round(age / 60)} min : le conteneur « hub-mesures » ne répond plus."
    return conteneurs, {"le": d.get("tailles_le"), "volumes": d.get("tailles") or {}}, None


def nom_volume(nom):
    """« hub_hub-db-data » -> « db-data »."""
    return re.sub(r"^hub_(hub-)?", "", nom)


def conteneur_du_service(ident, conteneurs):
    if reseau.EXTERNE_PORT and ident == reseau.EXTERNE_NOM:      # hors pile, nom de conteneur inconnu : retrouvé par son port
        for nom, c in conteneurs.items():
            if reseau.EXTERNE_PORT in (c.get("ports") or []):
                return nom
        return None
    nom = CONTENEURS.get(ident)
    return nom if nom in conteneurs else None


def resume_services(services):
    """Ajoute à chaque service de l'écran son processeur et sa mémoire (None si pas mesuré)."""
    conteneurs, _, _ = lire_conteneurs()
    for s in services:
        c = conteneurs.get(conteneur_du_service(s["id"], conteneurs)) or {}
        s["cpu_pct"], s["memoire_o"] = c.get("cpu_pct"), c.get("memoire_o")
    return services


# ---------------------------------------------------------------------------
# Ce que chaque service dit de lui-même : [{"nom", "valeur", "type"}]
# type : texte, octets, debit (octets/s), ligne (bits/s), duree (s), depuis (date)
# ---------------------------------------------------------------------------
def _i(nom, valeur, type_="texte"):
    return {"nom": nom, "valeur": valeur, "type": type_}


def infos_base():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT current_setting('server_version'), pg_database_size(current_database()),
                              (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()),
                              (SELECT max(version) FROM schema_version),
                              (SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public')""")
        version, taille, connexions, migration, tables = cur.fetchone()
    return [_i("PostgreSQL", version.split(" ")[0]), _i("Taille des données", taille, "octets"),
            _i("Connexions ouvertes", connexions), _i("Tables", tables), _i("Dernière migration", migration)]


def _json(url):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=reseau.DELAI_SERVICE_S) as r:
        return json.loads(r.read(2_000_000))


def infos_navi():
    url = reseau._url_ollama()
    if not url:
        return []
    out = [_i("Ollama", _json(url + "/api/version").get("version"))]
    charges = _json(url + "/api/ps").get("models") or []
    for m in charges:
        out.append(_i("Modèle chargé", m.get("name")))
        out.append(_i("Mémoire du modèle", m.get("size"), "octets"))
        if m.get("size"):
            out.append(_i("Part sur la carte graphique", f"{round(100 * (m.get('size_vram') or 0) / m['size'])} %"))
    if not charges:
        out.append(_i("Modèle chargé", "aucun en ce moment"))
    modeles = _json(url + "/api/tags").get("models") or []
    out.append(_i("Modèles installés", len(modeles)))
    out.append(_i("Place des modèles", sum(m.get("size") or 0 for m in modeles), "octets"))
    return out


def infos_freebox():
    n = reseau.etat().get("internet") or {}
    lignes = [_i("Modèle", n.get("box_modele")), _i("Logiciel", n.get("box_firmware")),
              _i("En marche depuis", n.get("box_uptime_s"), "duree"),
              _i("Température la plus haute", f"{n['box_temperature_max']} °C" if n.get("box_temperature_max") is not None else None),
              _i("Reçu en ce moment", n.get("trafic_desc_o"), "debit"), _i("Envoyé en ce moment", n.get("trafic_mont_o"), "debit"),
              _i("Ligne, réception", n.get("debit_desc_bps"), "ligne"), _i("Ligne, envoi", n.get("debit_mont_bps"), "ligne"),
              _i("Type de ligne", n.get("type")), _i("IP publique", n.get("ipv4"))]
    return [x for x in lignes if x["valeur"] is not None]


def infos_truenas():
    st = reseau.stockage() or {}
    if not st.get("ok"):
        return [_i("État", st["erreur"])] if st.get("erreur") else []
    out = [_i("Version", st.get("version"))]
    for p in st.get("pools") or []:
        out.append(_i(f"{p['nom']}, libre", p.get("libre_o"), "octets"))
    out.append(_i("Alertes", (st.get("alertes") or {}).get("total", 0)))
    out.append(_i("Lu", st.get("lu_le"), "depuis"))
    return out


INFOS = {"base": infos_base, "navi": infos_navi, "freebox": infos_freebox, "truenas": infos_truenas}


def infos(ident):
    fonction = INFOS.get(ident)
    if not fonction:
        return []
    vu = _infos.get(ident)
    if vu and time.monotonic() - vu[0] < INFOS_S:
        return vu[1]
    try:
        liste = [x for x in fonction() if x["valeur"] is not None]
    except Exception as e:            # service éteint : la page dit déjà qu'il ne répond pas
        print("Détail d'un service :", ident, "illisible :", type(e).__name__)
        liste = []
    _infos[ident] = (time.monotonic(), liste)
    return liste


def detail_service(ident):
    e = reseau.etat()
    s = next((x for x in e["services"] if x["id"] == ident), None)
    if s is None:
        raise HTTPException(404, "Service inconnu.")
    conteneurs, tailles, raison = lire_conteneurs()
    nom = conteneur_du_service(ident, conteneurs)
    c, volumes = None, []
    if nom:
        c = {k: v for k, v in conteneurs[nom].items() if k not in ("volumes", "ports")}
        c["nom"] = nom
        volumes = [{"nom": nom_volume(v), "taille_o": tailles["volumes"].get(v)} for v in conteneurs[nom].get("volumes") or []
                   if nom_volume(v) != "mesures"]
        raison = None
    elif raison is None or ident in ("truenas", "freebox", "navi"):
        raison = {"truenas": "C'est le système du serveur : touche le serveur sur l'accueil pour ses chiffres.",
                  "freebox": "La box ne donne ni son processeur ni sa mémoire.",
                  "navi": "Navi tourne sur le PC de jeu : le hub ne voit que ce qu'Ollama en dit."
                  }.get(ident, "Ce service n'a pas de conteneur visible sur le serveur.")
    return {"maj": datetime.now(timezone.utc).isoformat(), "id": ident, "nom": s["nom"], "ok": s["ok"], "ms": s["ms"],
            "detail": s["detail"], "lien": e["freebox"]["lien"] if ident == "freebox" else s["lien"],
            "conteneur": c, "sans_mesure": raison, "volumes": volumes,
            "volumes_le": _iso(tailles.get("le")) if tailles else None, "infos": infos(ident)}


# ---------------------------------------------------------------------------
# Serveur en détail
# ---------------------------------------------------------------------------
DISKSTATS = "/proc/diskstats"
RE_DISQUE = re.compile(r"^(sd[a-z]+|nvme\d+n\d+)$")       # disques entiers, pas leurs partitions


def _coeurs():
    out = []
    try:
        with open(reseau.STAT) as f:
            for ligne in f:
                m = ligne.split()
                if re.fullmatch(r"cpu\d+", m[0] if m else ""):
                    v = [int(x) for x in m[1:9]]
                    out.append((sum(v), v[3] + v[4]))
    except (OSError, ValueError, IndexError):
        return []
    return out


def _disques():
    """{disque: (octets lus, octets écrits)} depuis le démarrage."""
    out = {}
    try:
        with open(DISKSTATS) as f:
            for ligne in f:
                m = ligne.split()
                if len(m) >= 10 and RE_DISQUE.match(m[2]):
                    out[m[2]] = (int(m[5]) * 512, int(m[9]) * 512)
    except (OSError, ValueError):
        pass
    return out


def activite():
    """(occupation de chaque cœur en %, {disque: (lu/s, écrit/s)}) depuis la mesure précédente."""
    with _verrou:
        t0, coeurs0, disques0 = _releve["quand"], _releve["coeurs"], _releve["disques"]
        if coeurs0 is None or not 1 <= time.monotonic() - t0 <= reseau.CPU_VIEUX_S:
            t0, coeurs0, disques0 = time.monotonic(), _coeurs(), _disques()
            time.sleep(reseau.CPU_MESURE_S)
        t1, coeurs1, disques1 = time.monotonic(), _coeurs(), _disques()
        _releve.update(quand=t1, coeurs=coeurs1, disques=disques1)
    s = max(0.001, t1 - t0)
    pct = [reseau._part_occupee(a, b) for a, b in zip(coeurs0, coeurs1)] if len(coeurs0) == len(coeurs1) else []
    return pct, {n: tuple(max(0, round((b - a) / s)) for a, b in zip(disques0[n], v)) for n, v in disques1.items() if n in disques0}


def processeur_nom(chemin="/proc/cpuinfo"):
    try:
        with open(chemin) as f:
            for ligne in f:
                if ligne.startswith("model name"):
                    return " ".join(re.sub(r"\((R|TM)\)|CPU|@.*", " ", ligne.split(":", 1)[1]).split())
    except OSError:
        pass
    return None


def _meminfo(*cles):
    out = {}
    try:
        with open("/proc/meminfo") as f:
            for ligne in f:
                cle, _, reste = ligne.partition(":")
                if cle in cles:
                    out[cle] = int(reste.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return out


def part_memoire(m):
    """Mémoire des programmes en % (sans le cache ZFS), ou None."""
    if not m or not m.get("total_o"):
        return None
    return round(100 * max(0, m["total_o"] - m["disponible_o"] - (m.get("cache_zfs_o") or 0)) / m["total_o"], 1)


def detail_serveur():
    z = reseau.serveur()
    coeurs, debits = activite()
    st = reseau._sans_erreur(reseau.stockage) or {}
    disques = [{"nom": d["nom"], "modele": d.get("modele"), "taille_o": d.get("taille_o"), "pool": d.get("pool"),
                "temperature": d.get("temperature"), "erreurs": d.get("erreurs") or 0} for d in st.get("disques") or []]
    connus = {d["nom"] for d in disques}
    disques += [{"nom": n, "modele": None, "taille_o": None, "pool": None, "temperature": None, "erreurs": 0}
                for n in sorted(debits) if n not in connus]
    for d in disques:
        d["lu_o_s"], d["ecrit_o_s"] = debits.get(d["nom"], (None, None))
    conteneurs, _, raison = lire_conteneurs()
    echange = _meminfo("SwapTotal", "SwapFree")
    processus = None
    try:
        with open("/proc/loadavg") as f:
            processus = int(f.read().split()[3].split("/")[1])
    except (OSError, ValueError, IndexError):
        pass
    return {
        "maj": datetime.now(timezone.utc).isoformat(), "serveur": z, "coeurs": coeurs, "processeur": processeur_nom(),
        "noyau": os.uname().release, "taches": processus,
        "echange": {"total_o": echange["SwapTotal"], "utilise_o": echange["SwapTotal"] - echange.get("SwapFree", 0)}
        if echange.get("SwapTotal") else None,
        "disques": disques, "truenas_version": st.get("version"), "disques_lus_le": st.get("lu_le"),
        "alertes": (st.get("alertes") or {}).get("graves") or [],
        "conteneurs": [{"nom": n, "service": next((i for i in [*CONTENEURS, reseau.EXTERNE_NOM] if conteneur_du_service(i, conteneurs) == n), None),
                        "etat": c.get("etat"), "cpu_pct": c.get("cpu_pct"), "memoire_o": c.get("memoire_o")}
                       for n, c in conteneurs.items()],
        "sans_mesure": raison,
        "historique": list(_historique),
    }


# ---------------------------------------------------------------------------
# Courbes du serveur sur 24 h
# ---------------------------------------------------------------------------
def relever(avant):
    """Ajoute un point (moyenne du processeur depuis « avant ») et rend les nouveaux compteurs."""
    apres = reseau._compteurs_cpu()
    if avant and apres:
        _historique.append((int(time.time()), reseau._part_occupee(avant, apres), part_memoire(reseau.memoire()),
                            reseau.temperature_processeur()))
    return apres


def boucle():
    compteurs = None
    while True:
        try:
            compteurs = relever(compteurs)
        except Exception as e:
            print("Courbes du serveur : relevé impossible :", e)
        time.sleep(RELEVE_S)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/reseau/services/{ident}")
def reseau_service(ident: str):
    return detail_service(ident)


@router.get("/api/reseau/serveur/detail")
def reseau_serveur_detail():
    return detail_serveur()
