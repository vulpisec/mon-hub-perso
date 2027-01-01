"""truenas.py — État des disques et du pool ZFS du serveur, lu dans l'API de TrueNAS (lot 31).

Lecture seule : le hub se connecte avec la clé d'API d'un compte TrueNAS « Readonly Admin »
(créé pour lui seul). Aucune écriture n'est possible avec ce compte, même si le hub le voulait.

API : TrueNAS 26 n'a plus l'API REST ; on parle JSON-RPC 2.0 sur websocket (wss://…/api/current),
avec la bibliothèque websockets (déjà installée avec uvicorn[standard]).

Sécurité de la clé
------------------
- TrueNAS révoque une clé envoyée sans chiffrement : la connexion est toujours en wss (TLS).
- Le certificat de TrueNAS est auto-signé : au lieu de couper la vérification, le hub compare
  l'empreinte SHA-256 du certificat reçu à celle enregistrée dans le .env (TRUENAS_CERT_SHA256,
  relevée sur le serveur par truenas-autoriser.sh). Si elle diffère, la clé n'est PAS envoyée.
- La clé (TRUENAS_API_KEY) est rangée dans le .env par le script root, sans s'afficher.

Ce qui est lu (gardé CACHE_S en mémoire)
----------------------------------------
system.info (version), pool.query (état, place, dernier scrub, erreurs par disque),
disk.query (modèle, taille), disk.temperatures, alert.list (alertes de TrueNAS non ignorées).

Diagnostic (sans afficher la clé) :  docker exec hub-app python truenas.py tester
"""
import hashlib
import html
import json
import os
import re
import ssl
import sys
import threading
import time
from datetime import datetime, timezone

URL_DEFAUT = "wss://192.168.1.10:444/api/current"     # lot 96 : 443 est à Caddy
UTILISATEUR_DEFAUT = "hub-lecture"
DELAI_S = 6
CACHE_S = 5 * 60                 # les disques ne changent pas à la minute. Ne pas raccourcir sans raison :
                                 # chaque lecture ouvre une session TrueNAS et interroge les disques.
REESSAI_S = 60                   # lot 49 : TrueNAS injoignable, on réessaie plus vite
TEMP_ATTENTION_C = 50            # disque à surveiller au-delà (alerte « attention » à TEMP_ALERTE_C)
TEMP_ALERTE_C = 55
SCRUB_VIEUX_J = 40               # TrueNAS en lance un tous les 35 jours par défaut

_cache = {"quand": 0.0, "etat": None}
_verrou = threading.Lock()
_en_cours = threading.Lock()     # lot 49 : une seule relecture en arrière-plan à la fois


class TrueNASErreur(Exception):
    pass


def config():
    return {
        "url": (os.environ.get("TRUENAS_URL") or URL_DEFAUT).strip(),
        "utilisateur": (os.environ.get("TRUENAS_USER") or UTILISATEUR_DEFAUT).strip(),
        "cle": (os.environ.get("TRUENAS_API_KEY") or "").strip(),
        "empreinte": normaliser_empreinte(os.environ.get("TRUENAS_CERT_SHA256")),
    }


def normaliser_empreinte(texte):
    """« 7D:61:3A:… » ou « 7d613a… » -> 64 caractères hexadécimaux minuscules, sinon ""."""
    h = "".join(c for c in (texte or "").lower() if c in "0123456789abcdef")
    return h if len(h) == 64 else ""


# ---------------------------------------------------------------------------
# Transport JSON-RPC (remplacé par un faux dans les tests)
# ---------------------------------------------------------------------------
class Session:
    """Connexion websocket à TrueNAS, certificat vérifié par empreinte avant tout envoi."""

    def __init__(self, url, empreinte):
        from websockets.sync.client import connect
        if not url.startswith("wss://"):
            raise TrueNASErreur("adresse TrueNAS en wss:// obligatoire (une clé envoyée en clair est révoquée)")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE         # certificat auto-signé : vérifié par empreinte ci-dessous
        try:
            # Utilisé « comme un with » (__enter__) : forme demandée par websockets 17 ; fermé dans fermer().
            self.ws = connect(url, ssl=ctx, open_timeout=DELAI_S, close_timeout=2, max_size=8_000_000,
                              proxy=None, compression=None).__enter__()
        except Exception as e:
            raise TrueNASErreur(f"TrueNAS injoignable ({type(e).__name__})") from None
        der = self.ws.socket.getpeercert(binary_form=True) or b""
        recu = hashlib.sha256(der).hexdigest()
        if not empreinte or recu != empreinte:
            self.fermer()
            raise TrueNASErreur("certificat de TrueNAS différent de celui enregistré : clé non envoyée "
                                "(certificat renouvelé ? relance truenas-autoriser.sh certificat)")
        self._id = 0

    def appel(self, methode, *params):
        self._id += 1
        self.ws.send(json.dumps({"jsonrpc": "2.0", "id": self._id, "method": methode, "params": list(params)}))
        fin = time.monotonic() + DELAI_S
        while True:
            reste = fin - time.monotonic()
            if reste <= 0:
                raise TrueNASErreur(f"{methode} : pas de réponse")
            try:
                brut = self.ws.recv(timeout=reste)
            except TimeoutError:
                raise TrueNASErreur(f"{methode} : pas de réponse") from None
            except Exception as e:
                raise TrueNASErreur(f"{methode} : connexion coupée ({type(e).__name__})") from None
            try:
                d = json.loads(brut)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("id") != self._id:
                continue                          # notification ou autre réponse : ignorée
            if d.get("error"):
                err = d["error"]
                texte = str(err)
                if isinstance(err, dict):
                    data = err.get("data") if isinstance(err.get("data"), dict) else {}
                    texte = data.get("reason") or err.get("message") or "erreur"
                raise TrueNASErreur(f"{methode} : {str(texte)[:200]}")
            return d.get("result")

    def fermer(self):
        try:
            self.ws.close()
        except Exception:
            pass


def ouvrir(cfg):
    """Ouvre une session authentifiée (remplacée dans les tests)."""
    s = Session(cfg["url"], cfg["empreinte"])
    try:
        r = s.appel("auth.login_ex", {"mechanism": "API_KEY_PLAIN", "username": cfg["utilisateur"],
                                      "api_key": cfg["cle"]})
        rep = (r or {}).get("response_type") if isinstance(r, dict) else None
        if rep != "SUCCESS":
            raise TrueNASErreur({"AUTH_ERR": "clé refusée (révoquée, ou autre utilisateur ?)",
                                 "EXPIRED": "clé expirée", "DENIED": "ce compte n'a pas accès à l'API"}
                                .get(rep, f"connexion refusée ({rep})"))
    except Exception:
        s.fermer()
        raise
    return s


# ---------------------------------------------------------------------------
# Mise en forme (fonctions pures, testées)
# ---------------------------------------------------------------------------
def _date(v):
    """{"$date": ms} (JSON-RPC de TrueNAS) ou nombre de secondes -> ISO, sinon None."""
    try:
        if isinstance(v, dict) and "$date" in v:
            return datetime.fromtimestamp(int(v["$date"]) / 1000, timezone.utc).isoformat()
        if isinstance(v, (int, float)) and v > 0:
            return datetime.fromtimestamp(v, timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


def _feuilles(noeud, out):
    """Disques (feuilles) de la topologie d'un pool, avec leurs compteurs d'erreurs."""
    if isinstance(noeud, list):
        for n in noeud:
            _feuilles(n, out)
        return out
    if not isinstance(noeud, dict):
        return out
    enfants = noeud.get("children") or []
    if enfants:
        _feuilles(enfants, out)
    elif noeud.get("type") == "DISK" or noeud.get("disk"):
        st = noeud.get("stats") or {}
        out.append({"disque": noeud.get("disk") or noeud.get("name") or "?", "etat": noeud.get("status") or "?",
                    "erreurs": int(st.get("read_errors") or 0) + int(st.get("write_errors") or 0)
                    + int(st.get("checksum_errors") or 0)})
    return out


def pools(brut):
    out = []
    for p in brut or []:
        if not isinstance(p, dict):
            continue
        scan = p.get("scan") or {}
        topo = p.get("topology") or {}
        membres = _feuilles([topo.get(k) or [] for k in ("data", "log", "cache", "spare", "special", "dedup")], [])
        taille, utilise = p.get("size"), p.get("allocated")
        out.append({
            "nom": p.get("name") or "?",
            "etat": p.get("status") or "?",               # ONLINE, DEGRADED, FAULTED...
            "sain": bool(p.get("healthy")) and p.get("status") == "ONLINE",
            "avertissement": bool(p.get("warning")),
            "taille_o": taille, "utilise_o": utilise, "libre_o": p.get("free"),
            "scrub": {"genre": scan.get("function"), "etat": scan.get("state"),
                      "fin": _date(scan.get("end_time")), "erreurs": scan.get("errors"),
                      "progression": scan.get("percentage")} if scan else None,
            "disques": membres,
            "erreurs_disques": sum(m["erreurs"] for m in membres),
        })
    return out


def disques(brut, temperatures, membres):
    """Liste des disques : modèle, taille, température, pool, erreurs ZFS."""
    temps = {}
    for nom, t in (temperatures or {}).items():
        if isinstance(t, dict):
            t = t.get("temperature") if "temperature" in t else t.get("temp")
        if isinstance(t, (int, float)):
            temps[nom] = round(float(t))
    par_disque = {}
    for p in membres:
        for m in p["disques"]:
            # La topologie donne « sda » ou « sda2 » / « nvme0n1p1 » : on rattache au disque.
            par_disque[m["disque"]] = (p["nom"], m)
    out = []
    for d in brut or []:
        if not isinstance(d, dict):
            continue
        nom = d.get("name") or "?"
        pool, membre = None, None
        for cle, (pn, m) in par_disque.items():
            if cle == nom or (cle.startswith(nom) and cle[len(nom):].lstrip("p").isdigit()):
                pool, membre = pn, m
                break
        out.append({"nom": nom, "modele": (d.get("model") or "").strip(), "taille_o": d.get("size"),
                    "type": d.get("type"), "temperature": temps.get(nom), "pool": d.get("pool") or pool,
                    "etat": (membre or {}).get("etat"), "erreurs": (membre or {}).get("erreurs", 0)})
    out.sort(key=lambda x: x["nom"])
    return out


def _texte_alerte(a):
    """Texte d'une alerte sans les balises que TrueNAS y met (<br>, <b>...)."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", str(a.get("formatted") or a.get("text") or "")))
    return " ".join(t.split())[:300]


def alertes_truenas(brut):
    vues = [a for a in (brut or []) if isinstance(a, dict) and not a.get("dismissed")]
    niveaux = {}
    for a in vues:
        niveaux[a.get("level") or "INFO"] = niveaux.get(a.get("level") or "INFO", 0) + 1
    graves = [_texte_alerte(a) for a in vues
              if a.get("level") in ("WARNING", "ERROR", "CRITICAL", "ALERT", "EMERGENCY")]
    return {"total": len(vues), "par_niveau": niveaux, "graves": graves[:5]}


# ---------------------------------------------------------------------------
# Lecture complète
# ---------------------------------------------------------------------------
def lire():
    cfg = config()
    res = {"configure": bool(cfg["cle"]), "ok": None, "erreur": None, "lu_le": datetime.now(timezone.utc).isoformat(),
           "version": None, "pools": [], "disques": [], "alertes": None}
    if not cfg["cle"]:
        return res
    if not cfg["empreinte"]:
        res.update(ok=False, erreur="empreinte du certificat absente (TRUENAS_CERT_SHA256) : clé non envoyée")
        return res
    s = None
    try:
        s = ouvrir(cfg)
        info = s.appel("system.info") or {}
        res["version"] = info.get("version")
        res["pools"] = pools(s.appel("pool.query"))
        brut_disques = s.appel("disk.query")
        try:
            temps = s.appel("disk.temperatures", [d.get("name") for d in brut_disques or [] if isinstance(d, dict)])
        except TrueNASErreur:
            temps = {}
        res["disques"] = disques(brut_disques, temps, res["pools"])
        try:
            res["alertes"] = alertes_truenas(s.appel("alert.list"))
        except TrueNASErreur:
            res["alertes"] = None
        res["ok"] = True
    except TrueNASErreur as e:
        res.update(ok=False, erreur=str(e))
    except Exception as e:
        res.update(ok=False, erreur=f"lecture impossible ({type(e).__name__})")
    finally:
        if s is not None:
            s.fermer()
    return res


def etat(frais=False):
    with _verrou:
        if not frais and _cache["etat"] is not None and time.monotonic() - _cache["quand"] < _duree(_cache["etat"]):
            return _cache["etat"]
    e = lire()
    with _verrou:
        _cache["quand"], _cache["etat"] = time.monotonic(), e
    return e


def _duree(e):
    """Durée de vie d'une lecture : courte si TrueNAS était injoignable (aucune clé envoyée)."""
    return REESSAI_S if e.get("ok") is False and "injoignable" in (e.get("erreur") or "") else CACHE_S


def _relire():
    try:
        etat(frais=True)
    finally:
        _en_cours.release()


def etat_sans_attendre():
    """Lot 49, pour l'écran : rend la dernière lecture tout de suite. Si elle est trop vieille,
    elle est refaite en arrière-plan : un TrueNAS qui ne répond plus ne fige plus l'écran."""
    with _verrou:
        e, age = _cache["etat"], time.monotonic() - _cache["quand"]
    if e is None:
        return etat()                    # toute première lecture après le démarrage
    if age >= _duree(e) and _en_cours.acquire(blocking=False):
        threading.Thread(target=_relire, daemon=True).start()
    return e


def oublier_cache():
    with _verrou:
        _cache["quand"], _cache["etat"] = 0.0, None


def conditions_alertes():
    """Alertes du hub tirées de l'état TrueNAS (appelé par alertes._conditions)."""
    e = etat()
    if not e["configure"]:
        return []
    if not e["ok"]:
        return [{"cle": "truenas:illisible", "niveau": "info", "module": "systeme",
                 "titre": "Stockage : état des disques illisible", "detail": e["erreur"] or "erreur inconnue"}]
    out = []
    for p in e["pools"]:
        if not p["sain"]:
            out.append({"cle": f"truenas:pool:{p['nom']}:{p['etat']}", "niveau": "urgent", "module": "systeme",
                        "titre": f"Pool ZFS « {p['nom']} » : {p['etat']}",
                        "detail": "Le pool n'est pas en bon état. Ouvre TrueNAS > Stockage pour voir le disque en cause."})
        elif p["erreurs_disques"]:
            out.append({"cle": f"truenas:erreurs:{p['nom']}:{p['erreurs_disques']}", "niveau": "attention",
                        "module": "systeme", "titre": f"Pool « {p['nom']} » : {p['erreurs_disques']} erreur(s) disque",
                        "detail": "Erreurs de lecture, d'écriture ou de somme de contrôle relevées par ZFS (TrueNAS > Stockage)."})
    for d in e["disques"]:
        if d["temperature"] is not None and d["temperature"] >= TEMP_ALERTE_C:
            out.append({"cle": f"truenas:temp:{d['nom']}", "niveau": "attention", "module": "systeme",
                        "titre": f"Disque {d['nom']} chaud : {d['temperature']} °C",
                        "detail": f"{d['modele'] or 'Disque'} au-delà de {TEMP_ALERTE_C} °C : vérifie l'aération du serveur."})
    return out


if __name__ == "__main__":
    if sys.argv[1:] != ["tester"]:
        print("Usage : python truenas.py tester", file=sys.stderr)
        sys.exit(2)
    r = lire()
    if not r["configure"]:
        print("Pas de clé TrueNAS (TRUENAS_API_KEY vide) : lance truenas-autoriser.sh puis docker compose up -d.")
        sys.exit(1)
    if not r["ok"]:
        print("Échec :", r["erreur"])
        sys.exit(1)
    print(f"TrueNAS {r['version']} : connexion OK (lecture seule).")
    for p in r["pools"]:
        print(f"  Pool {p['nom']} : {p['etat']}, {len(p['disques'])} disque(s), erreurs {p['erreurs_disques']}")
    for d in r["disques"]:
        t = f"{d['temperature']} °C" if d["temperature"] is not None else "température inconnue"
        print(f"  Disque {d['nom']} ({d['modele']}) : {t}, pool {d['pool'] or '—'}")
    if r["alertes"] is not None:
        print(f"  Alertes TrueNAS non ignorées : {r['alertes']['total']}")
    # Diagnostic des températures (réponse brute de TrueNAS, sans rien de secret).
    if all(d["temperature"] is None for d in r["disques"]):
        s = ouvrir(config())
        try:
            noms = [d["nom"] for d in r["disques"]]
            for params in ((noms,), ()):
                try:
                    print(f"  disk.temperatures{params!r} ->", repr(s.appel("disk.temperatures", *params))[:400])
                except TrueNASErreur as e:
                    print(f"  disk.temperatures{params!r} -> erreur :", e)
        finally:
            s.fermer()
