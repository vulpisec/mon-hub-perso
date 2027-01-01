"""mesures.py — processeur, mémoire, réseau, disque et stockage de chaque conteneur (lot 51).

Tourne seul dans le conteneur « hub-mesures ». Pourquoi à part : lire ces chiffres demande l'accès à
Docker, et cet accès vaut les droits root sur le serveur. Il n'est donc jamais donné au hub. Ce programme-ci :
  - n'a aucun réseau (network_mode: none), aucun port, aucun secret du .env ;
  - ne fait que des lectures (GET) : il ne démarre, n'arrête et ne modifie rien ;
  - écrit un seul fichier de chiffres, en mémoire vive, que le hub lit sans pouvoir l'écrire.
Fichier de root (mesures/), monté en lecture seule. Bibliothèque standard seulement.

Ne recopie jamais les variables d'environnement d'un conteneur (elles contiennent des secrets) :
seuls les champs nommés ci-dessous sortent.
"""
import http.client
import json
import os
import socket
import time

PRISE = "/var/run/docker.sock"
SORTIE = os.environ.get("MESURES_FICHIER", "/mesures/etat.json")
PERIODE_S = 10
POINT_S = 30                    # un point de courbe toutes les 30 s
POINTS_MAX = 120                # soit une heure
INSPECTION_S = 60               # état, redémarrages, version : une fois par minute
TAILLES_S = 12 * 3600           # taille des volumes : Docker parcourt les fichiers, donc deux fois par jour


class _Prise(http.client.HTTPConnection):
    def __init__(self, delai):
        super().__init__("docker", timeout=delai)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(PRISE)


def lire(chemin, delai=8):
    """Lecture de l'API de Docker (jamais autre chose que GET)."""
    c = _Prise(delai)
    try:
        c.request("GET", chemin)
        r = c.getresponse()
        corps = r.read()
        if r.status != 200:
            raise OSError(f"Docker répond {r.status} à {chemin.split('?')[0]}")
        return json.loads(corps)
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Mise en forme (fonctions pures, testées)
# ---------------------------------------------------------------------------
def compteurs(s):
    """Compteurs bruts d'une réponse « stats » de Docker."""
    cpu, mem = s.get("cpu_stats") or {}, s.get("memory_stats") or {}
    detail = mem.get("stats") or {}
    usage = mem.get("usage")
    if usage is not None:
        # Comme « docker stats » : sans le cache de fichiers, que le noyau reprend quand il veut.
        usage = max(0, usage - (detail.get("inactive_file") or detail.get("total_inactive_file") or 0))
    reseaux = s.get("networks") or {}
    lu = ecrit = 0
    for x in (s.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []:
        genre = str(x.get("op")).lower()
        lu += x.get("value", 0) if genre == "read" else 0
        ecrit += x.get("value", 0) if genre == "write" else 0
    return {"cpu": (cpu.get("cpu_usage") or {}).get("total_usage"), "systeme": cpu.get("system_cpu_usage"),
            "memoire_o": usage, "processus": (s.get("pids_stats") or {}).get("current"),
            "recu": sum(r.get("rx_bytes", 0) for r in reseaux.values()) if reseaux else None,
            "envoye": sum(r.get("tx_bytes", 0) for r in reseaux.values()) if reseaux else None,
            "lu": lu, "ecrit": ecrit}


def debits(avant, apres, secondes):
    """Valeurs « en ce moment » entre deux relevés. None quand il n'y a pas encore deux relevés
    ou que le conteneur a redémarré entre les deux (compteurs repartis de zéro)."""
    vide = {"cpu_pct": None, "recu_o_s": None, "envoye_o_s": None, "lu_o_s": None, "ecrit_o_s": None}
    if not avant or secondes <= 0:
        return vide
    out = dict(vide)
    if None not in (avant["cpu"], apres["cpu"], avant["systeme"], apres["systeme"]):
        d, total = apres["cpu"] - avant["cpu"], apres["systeme"] - avant["systeme"]
        if d >= 0 and total > 0:
            out["cpu_pct"] = round(min(100.0, 100 * d / total), 2)      # part de toute la machine
    for cle, sortie in (("recu", "recu_o_s"), ("envoye", "envoye_o_s"), ("lu", "lu_o_s"), ("ecrit", "ecrit_o_s")):
        if avant[cle] is not None and apres[cle] is not None and apres[cle] >= avant[cle]:
            out[sortie] = round((apres[cle] - avant[cle]) / secondes)
    return out


def fiche(c, d):
    """Champs utiles d'un conteneur (liste + inspection). Rien d'autre ne sort d'ici."""
    etat, hote = d.get("State") or {}, d.get("HostConfig") or {}
    config = d.get("Config") or {}
    etiquettes = config.get("Labels") or {}
    return {
        "image": config.get("Image") or c.get("Image"),
        "version": etiquettes.get("org.opencontainers.image.version") or None,
        "etat": etat.get("Status"),                       # running, exited, restarting...
        "sante": (etat.get("Health") or {}).get("Status"),   # healthy, unhealthy, starting ; None sans contrôle
        "demarre_le": etat.get("StartedAt") if etat.get("Running") else None,
        "redemarrages": d.get("RestartCount"),
        "memoire_max_o": hote.get("Memory") or None,
        "volumes": sorted({m["Name"] for m in d.get("Mounts") or [] if m.get("Type") == "volume" and m.get("Name")}),
        "ports": sorted({p["PublicPort"] for p in c.get("Ports") or [] if p.get("PublicPort")}),
    }


def tailles(df):
    """{volume: octets} d'après « system/df » (-1 = non mesurée)."""
    volumes = df.get("Volumes") or (df.get("VolumeUsage") or {}).get("Items") or []
    return {v["Name"]: v["UsageData"]["Size"] for v in volumes
            if (v.get("UsageData") or {}).get("Size", -1) >= 0}


# ---------------------------------------------------------------------------
# Relevés
# ---------------------------------------------------------------------------
class Releveur:
    def __init__(self, lecture=lire):
        self.lire = lecture
        self.avant, self.fiches, self.courbes = {}, {}, {}
        self.dernier_point, self.dernieres_tailles = None, None
        self.tailles, self.tailles_le = {}, None

    def passage(self, t=None):
        direct = t is None               # t : donné par les tests seulement
        t = time.monotonic() if direct else t
        vus = self.lire("/containers/json?all=1")
        point = self.dernier_point is None or t - self.dernier_point >= POINT_S
        out, ids = {}, set()
        for c in vus:
            cid, nom = c["Id"], (c.get("Names") or ["?"])[0].lstrip("/")
            ids.add(cid)
            try:
                connue = self.fiches.get(cid)
                if not connue or t - connue[0] >= INSPECTION_S or connue[2] != c.get("State"):
                    connue = (t, fiche(c, self.lire(f"/containers/{cid}/json")), c.get("State"))
                    self.fiches[cid] = connue
                e = dict(connue[1], cpu_pct=None, memoire_o=None, processus=None)
                if c.get("State") == "running":
                    # « one-shot » : réponse immédiate. L'instant est celui de la réponse.
                    brut = compteurs(self.lire(f"/containers/{cid}/stats?stream=false&one-shot=true"))
                    ici = time.monotonic() if direct else t
                    ancien = self.avant.get(cid)
                    e.update(debits(ancien and ancien[1], brut, ici - ancien[0] if ancien else 0),
                             memoire_o=brut["memoire_o"], processus=brut["processus"])
                    self.avant[cid] = (ici, brut)
                else:
                    self.avant.pop(cid, None)
            except (OSError, ValueError, KeyError, http.client.HTTPException) as err:
                print("Mesures :", nom, "illisible :", err, flush=True)
                continue
            courbe = self.courbes.setdefault(cid, [])
            if point and e["cpu_pct"] is not None:
                courbe.append([int(time.time()), e["cpu_pct"], e["memoire_o"]])
                del courbe[:-POINTS_MAX]
            e["courbe"] = courbe
            out[nom] = e
        if point and any(e["courbe"] for e in out.values()):
            self.dernier_point = t
        for memo in (self.avant, self.fiches, self.courbes):
            for cid in set(memo) - ids:
                del memo[cid]
        return {"maj": time.time(), "conteneurs": out, "tailles": self.tailles, "tailles_le": self.tailles_le}

    def mesurer_tailles(self, t=None):
        t = time.monotonic() if t is None else t
        if self.dernieres_tailles is not None and t - self.dernieres_tailles < TAILLES_S:
            return
        self.dernieres_tailles = t
        try:
            self.tailles = tailles(self.lire("/system/df?type=volume", delai=300))
            self.tailles_le = time.time()
        except (OSError, ValueError, KeyError, http.client.HTTPException) as err:
            print("Mesures : taille des volumes illisible :", err, flush=True)


def ecrire(etat, chemin=None):
    """Remplacement d'un coup : le hub ne lit jamais un fichier à moitié écrit."""
    chemin = chemin or SORTIE
    provisoire = chemin + ".tmp"
    with open(provisoire, "w", encoding="utf-8") as f:
        json.dump(etat, f, separators=(",", ":"))
    os.chmod(provisoire, 0o644)
    os.replace(provisoire, chemin)


def boucle():
    r = Releveur()
    while True:
        debut = time.monotonic()
        try:
            ecrire(r.passage())
            r.mesurer_tailles()
        except (OSError, ValueError, KeyError, http.client.HTTPException) as err:
            print("Mesures : passage impossible :", err, flush=True)
        time.sleep(max(1.0, PERIODE_S - (time.monotonic() - debut)))


if __name__ == "__main__":
    boucle()
