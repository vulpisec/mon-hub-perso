"""navi_agent.py — lot 43 : Navi portee par l'agent Hermes, avec le modele choisi par l'utilisateur.

La page Navi ne change pas : navi.py garde les conversations, les regles et les controles de fin de
reponse. Quand le moteur choisi est « agent », la boucle de reponse passe ici :

    page -> hub -> Hermes (conteneur hub-hermes) -> relais du hub -> modele choisi
                     |-> prise MCP du hub (navi_prise.py) pour lire et ecrire

Hermes n'a acces qu'au hub : son reseau Docker n'a aucune sortie. Il appelle donc le modele par le
RELAIS ci-dessous, et c'est le hub qui decide :
- pas de tour en cours (l'utilisateur n'a rien demande) : ni modele, ni outil ;
- le fournisseur et le modele du tour, aucun autre ; la cle d'API reste dans le hub ;
- seuls les outils permis du hub sont presentes au modele, tout le reste est retire de la demande ;
- plafond de depense du mois verifie avant chaque appel, chaque appel compte dans navi_usage.
Un modele « Chez moi » (Ollama) ouvre tous les sujets ; un modele en ligne, seulement ceux permis dans
la carte « Ce qui peut sortir ». C'est le relais qui le sait, pas une case a cocher.

  POST /api/relais/{fournisseur}/{chemin}   appel du modele par Hermes (jeton « navi » du .env)
  GET  /api/navi/agent                      etat, reglages, depense du mois (session)
  PUT  /api/navi/agent                      changer les reglages (session)
  GET  /api/navi/agent/modeles?fournisseur= modeles proposes par le fournisseur (session)
"""
import datetime
import http.client
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from db import connexion
import acces
import navi
import navi_prise
import navi_tout

router = APIRouter()

CLE_REGLAGE = "navi_agent"
HERMES_URL = os.environ.get("NAVI_AGENT_URL", "http://hub-hermes:8642").rstrip("/")
HERMES_CLE = os.environ.get("NAVI_AGENT_CLE", "")           # hub -> Hermes
HERMES_JETON = os.environ.get("NAVI_AGENT_JETON", "")       # Hermes -> hub (acces.py)

CORPS_MAX = 4 * 1024 * 1024
APPELS_MAX = 12                   # appels du modele pour une meme reponse (une boucle ne vide pas le plafond)
HISTORIQUE_MAX = 40000            # caracteres de conversation renvoyes (contexte bien plus grand que le 8B)
SORTIE_MAX = 16000                # jetons ecrits par appel du modele, reflexion comprise (borne le cout d'un appel)
DELAI_HERMES_S = 8                # Hermes joignable ?
DELAI_MODELE_S = 300              # attente maximale entre deux morceaux du modele
DELAI_ARRET_S = 10
DELAI_SEULE_S = 120              # tour ouvert par le hub (lot 48)
PREFIXE_OUTIL = "mcp__navi__"     # nom donne par Hermes aux outils de la prise « navi »
PLAFOND_DEFAUT = 10.0             # dollars par mois

# cle : libelle, adresse, variable de la cle, chemins permis, format, en ligne ?
FOURNISSEURS = {
    "anthropic": {"libelle": "Claude (Anthropic)", "base": "https://api.anthropic.com", "cle": "NAVI_CLE_ANTHROPIC",
                  "chemins": ("v1/messages",), "format": "anthropic", "en_ligne": True, "modeles": "/v1/models?limit=100"},
    "openrouter": {"libelle": "OpenRouter (GPT, Gemini, Qwen…)", "base": "https://openrouter.ai/api",
                   "cle": "NAVI_CLE_OPENROUTER", "chemins": ("v1/chat/completions",), "format": "openai",
                   "en_ligne": True, "modeles": "/v1/models"},
    "mistral": {"libelle": "Mistral", "base": "https://api.mistral.ai", "cle": "NAVI_CLE_MISTRAL",
                "chemins": ("v1/chat/completions",), "format": "openai", "en_ligne": True, "modeles": "/v1/models"},
    "ollama": {"libelle": "Chez moi (Ollama, 64 000 jetons de contexte)", "base": None, "cle": None,
               "chemins": ("v1/chat/completions",), "format": "openai", "en_ligne": False, "modeles": "/v1/models"},
}
# Dollars par million de jetons : entree, sortie, cache lu, cache ecrit (tarifs d'Anthropic au 23/12/2026).
# Le tarif d'un autre modele se saisit dans la page ; OpenRouter donne lui-meme le cout de chaque appel.
TARIFS = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10, 2.50),
    "claude-opus-5-6": (4.0, 20.0, 0.20, 5.0),
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0),
}
HAIKU_PALIER = 100_000            # au-dela, tous les tarifs de Haiku 5.5 sont multiplies par 5
DEFAUTS = {"moteur": "local", "fournisseur": "anthropic", "modele": "claude-haiku-5-5", "plafond": PLAFOND_DEFAUT,
           "secours": True, "tarifs": {}}


class Indisponible(Exception):
    """L'agent ne peut pas repondre : message pour l'utilisateur."""


# ---------------------------------------------------------------------------
# Reglages, depense
# ---------------------------------------------------------------------------
def _enregistres():
    """Reglages choisis dans la page, sans le bouton « tout par l'API »."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
        r = cur.fetchone()
    try:
        lu = json.loads(r[0]) if r else {}
    except (TypeError, ValueError):
        lu = {}
    out = dict(DEFAUTS, tarifs={})
    if isinstance(lu, dict):
        out["moteur"] = "agent" if lu.get("moteur") == "agent" else "local"
        if lu.get("fournisseur") in FOURNISSEURS:
            out["fournisseur"] = lu["fournisseur"]
        if isinstance(lu.get("modele"), str) and lu["modele"].strip():
            out["modele"] = lu["modele"].strip()
        if isinstance(lu.get("plafond"), (int, float)) and not isinstance(lu["plafond"], bool) and lu["plafond"] >= 0:
            out["plafond"] = float(lu["plafond"])
        out["secours"] = lu.get("secours") is not False
        if isinstance(lu.get("tarifs"), dict):
            out["tarifs"] = {k: [float(v[0]), float(v[1])] for k, v in lu["tarifs"].items()
                             if isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v)}
    return out


def reglages():
    """Reglages en vigueur : bouton « tout par l'API » allume (lot 79), c'est Claude pour tout, quoi que dise le reste."""
    r, t = _enregistres(), navi_tout.lire()
    if t["actif"]:
        r.update(moteur="agent", fournisseur=navi_tout.FOURNISSEUR, modele=t["modele"])
    return dict(r, tout=t["actif"])


def prise():
    """Ce qui peut sortir vers le modele choisi. Pour un autre agent (jeton a lui), navi_prise.reglages() fait seul foi."""
    p = navi_prise.reglages()
    return dict(p, active=True, tout=True) if navi_tout.actif() else p


def _cle(fournisseur):
    nom = FOURNISSEURS[fournisseur]["cle"]
    return os.environ.get(nom, "").strip() if nom else ""


def _tarif(r, fournisseur, modele):
    """(entree, sortie, cache lu, cache ecrit) ou None. Le tarif saisi par l'utilisateur gagne."""
    if not FOURNISSEURS[fournisseur]["en_ligne"]:
        return (0.0, 0.0, 0.0, 0.0)
    saisi = r["tarifs"].get(f"{fournisseur}/{modele}")
    if saisi:
        return (saisi[0], saisi[1], saisi[0], saisi[0] * 1.25)      # cache inconnu : compte au plus cher
    return TARIFS.get(modele) if fournisseur == "anthropic" else None


def _cout(tarif, modele, usage):
    if usage.get("cout") is not None:
        return usage["cout"]
    if not tarif:
        return 0.0
    lus = usage["entree"] + usage["cache_lu"] + usage["cache_ecrit"]
    facteur = 5 if modele == "claude-haiku-5-5" and lus > HAIKU_PALIER else 1
    return facteur * (usage["entree"] * tarif[0] + usage["sortie"] * tarif[1] + usage["cache_lu"] * tarif[2]
                      + usage["cache_ecrit"] * tarif[3]) / 1_000_000


def depense_du_mois():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT coalesce(sum(cout),0), count(*), coalesce(sum(entree+cache_lu+cache_ecrit),0), "
                    "coalesce(sum(sortie),0) FROM navi_usage WHERE quand >= date_trunc('month', now())")
        c, n, e, s = cur.fetchone()
    return {"cout": float(c), "appels": n, "jetons_lus": int(e), "jetons_ecrits": int(s)}


def noter_depense(fournisseur, modele, tarif, conv_id, usage):
    cout = _cout(tarif, modele, usage)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO navi_usage (fournisseur, modele, conversation_id, entree, cache_lu, cache_ecrit, sortie, cout) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (fournisseur, modele, conv_id, usage["entree"], usage["cache_lu"],
                     usage["cache_ecrit"], usage["sortie"], cout))
        conn.commit()
    return cout


def _noter_usage(tour, usage):
    tour.cout += noter_depense(tour.fournisseur, tour.modele, tour.tarif, tour.conv_id, usage)
    lus = usage["entree"] + usage["cache_lu"] + usage["cache_ecrit"]
    tour.mesure["jetons_prompt"] = max(tour.mesure["jetons_prompt"], lus)
    tour.mesure["jetons_reponse"] += usage["sortie"]


def manque(r):
    """Ce qui empeche l'agent de repondre, ou None. Dit a l'utilisateur quoi faire."""
    if not HERMES_CLE or not HERMES_JETON:
        return "Hermes n'est pas configuré : lance navi-agent-configurer.sh sur le serveur."
    if not prise()["active"]:
        return "La prise de Navi est coupée : active-la dans « Ce qui peut sortir »."
    return manque_api(r)


def manque_api(r):
    """Ce qui empeche d'appeler le modele, avec ou sans Hermes."""
    f = FOURNISSEURS[r["fournisseur"]]
    if f["cle"] and not _cle(r["fournisseur"]):
        return f"Aucune clé d'API pour {f['libelle']} : ajoute-la avec navi-agent-configurer.sh sur le serveur."
    if f["en_ligne"] and r["fournisseur"] != "openrouter" and not _tarif(r, r["fournisseur"], r["modele"]):
        return f"Tarif de « {r['modele']} » inconnu : saisis-le dans les réglages, sinon le plafond ne peut pas compter."
    if f["en_ligne"] and depense_du_mois()["cout"] >= r["plafond"]:
        return f"Plafond du mois atteint ({r['plafond']:.2f} $)."
    return None


# ---------------------------------------------------------------------------
# Tour en cours : une seule reponse de Navi a la fois (verrou _generation de navi.py)
# ---------------------------------------------------------------------------
class Tour:
    def __init__(self, conv_id, r, sans_outils=False):
        self.conv_id = conv_id
        self.fournisseur, self.modele = r["fournisseur"], r["modele"]
        self.plafond = r["plafond"]
        self.tarif = _tarif(r, self.fournisseur, self.modele)
        self.en_ligne = FOURNISSEURS[self.fournisseur]["en_ligne"]
        # Le hub sait ou part la demande : un modele chez l'utilisateur ouvre tout, un modele en ligne suit la carte.
        self.prise = dict(prise(), ou="en_ligne" if self.en_ligne else "local")
        self.sans_outils = sans_outils                          # tour ouvert par le hub (lot 48) : elle ecrit, sans rien lire
        self.outils_permis = [] if sans_outils else navi_prise.outils(self.prise)      # figes pour tout le tour
        self.ctx = navi_prise._contexte(self.prise, None)
        self.file = queue.Queue()
        self.outils, self.echecs = [], []
        self.mesure = navi._mesure_vide()
        self.cout, self.appels, self.erreur = 0.0, 0, None
        self.verrou = threading.Lock()
        self.ferme = False
        self.a_compter = []            # appels du modele pas encore comptes (voir _appeler)


_courant = {"tour": None}


def tour_courant():
    t = _courant["tour"]
    return t if t is not None and not t.ferme else None


def executer_outil(tour, nom, args):
    """Outil appele par Hermes pendant un tour : meme suivi que dans navi._flux (pastilles, propositions)."""
    with tour.verrou:                # Hermes peut en lancer plusieurs a la fois
        if tour.ferme:
            return json.dumps({"erreur": "this reply was stopped"}), True
        if tour.sans_outils:
            return json.dumps({"erreur": "no tool for this task: answer from the text you were given"}), True
        args, nom = args if isinstance(args, dict) else {}, navi.ANCIENS_NOMS.get(nom, nom)
        libelle = navi.LIBELLES.get(nom, nom)
        tour.file.put(("outil", {"type": "outil", "nom": nom, "libelle": libelle, "args": args}))
        texte, erreur = navi_prise.executer(nom, args, tour.prise, ctx=tour.ctx)
        tour.file.put(("ev", {"type": "resultat", "texte": texte}))
        entree = {"nom": nom, "args": args, "resultat": texte}
        if nom in navi.ECRIVAINS:
            navi._suivre_echec(tour.echecs, nom, texte)
        navi._ranger_evenements(tour.ctx, entree, lambda e: tour.file.put(("ev", e)))
        tour.outils.append(entree)
        return texte, erreur


# ---------------------------------------------------------------------------
# Hermes
# ---------------------------------------------------------------------------
def _hermes(methode, chemin, corps=None, delai=DELAI_HERMES_S):
    req = urllib.request.Request(HERMES_URL + chemin, method=methode,
                                 data=json.dumps(corps).encode("utf-8") if corps is not None else None,
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + HERMES_CLE})
    return urllib.request.urlopen(req, timeout=delai)


def _suivre_hermes(tour, run_id):
    """Fil d'execution : recopie le fil d'evenements de Hermes dans la file du tour."""
    try:
        with _hermes("GET", f"/v1/runs/{run_id}/events", delai=DELAI_MODELE_S) as r:
            for ligne in r:
                if ligne.startswith(b"data:"):
                    try:
                        tour.file.put(("hermes", json.loads(ligne[5:])))
                    except ValueError:
                        pass
    except Exception as e:
        tour.file.put(("coupure", str(e)))
    finally:
        tour.file.put(("fini", None))


def _message_hermes(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"Hermes a répondu une erreur {e.code}."
    return "Hermes est injoignable (conteneur hub-hermes arrêté ou en cours de démarrage ?)."


def instructions(tour, incomplet):
    texte = navi_prise.instructions(tour.prise)
    texte += (f"\n\nTOOL NAMES\nHere every hub tool has the prefix {PREFIXE_OUTIL} (sante is {PREFIXE_OUTIL}sante). "
              "All the tools you may use are offered. The hub adds the buttons under your reply.")
    if incomplet:
        texte += ("\n\nEarlier messages of this conversation were handled by the local Navi and stay on the user's machine: "
                  "you do not see them. If he refers to one, say so in one sentence.")
    return texte


def repondre(tour, histo, incomplet, arret, consigne=None):
    """Generateur d'evenements pour navi._flux : ("texte", t), ("efface", garde) ou ("ev", evenement).
    Leve Indisponible si le modele n'a pas pu repondre."""
    _courant["tour"] = tour
    run_id, fini, ecrit, final = None, False, "", None
    try:
        corps = {"input": histo[-1]["content"], "conversation_history": histo[:-1],
                 "instructions": consigne or instructions(tour, incomplet),
                 "provider": "navi-" + tour.fournisseur, "model": tour.modele}
        try:
            with _hermes("POST", "/v1/runs", corps) as r:
                run_id = json.loads(r.read())["run_id"]
        except (OSError, http.client.HTTPException, ValueError, KeyError) as e:
            raise Indisponible(_message_hermes(e))
        threading.Thread(target=_suivre_hermes, args=(tour, run_id), daemon=True).start()
        while True:
            try:
                genre, x = tour.file.get(timeout=0.5)
            except queue.Empty:
                if arret.is_set():
                    yield "ev", {"type": "arret"}       # navi._producteur ferme le generateur ici
                continue
            if genre == "ev":
                yield "ev", x
            elif genre == "outil":
                if ecrit:                               # « Je regarde… » ecrit avant l'appel : non garde
                    ecrit = ""
                    yield "efface", ""
                yield "ev", x
            elif genre == "hermes":
                ev = x.get("event")
                if ev == "message.delta" and x.get("delta"):
                    ecrit += x["delta"]
                    yield "texte", x["delta"]
                elif ev == "run.completed":
                    final = x.get("output") or ""
                elif ev in ("run.failed", "run.cancelled", "run.interrupted"):
                    tour.erreur = tour.erreur or f"Hermes s'est arrêté : {str(x.get('error') or ev)[:300]}"
            elif genre == "coupure":
                tour.erreur = tour.erreur or "La connexion avec Hermes a été coupée."
            elif genre == "fini":
                fini = True
                break
        if final is None or tour.erreur:                # un appel reussi efface l'erreur d'avant
            raise Indisponible(tour.erreur or "Hermes n'a pas rendu de réponse.")
        if final.strip() != ecrit.strip():              # la reponse complete de Hermes fait foi
            yield "efface", ""
            yield "texte", final
    finally:
        tour.ferme = True                               # plus aucun appel de modele ni d'outil pour ce tour
        if run_id and not fini:
            _arreter(tour, run_id)
        for noter in list(tour.a_compter):              # appel coupe par Stop : compte ici, jamais oublie
            noter()
        if _courant["tour"] is tour:
            _courant["tour"] = None


def ecrire_seule(texte, consigne, delai=DELAI_SEULE_S):
    """Tour ouvert par le hub, sans message de l'utilisateur (lot 48) : le modele choisi ecrit d'apres « texte », sans aucun
    outil. -> texte ou None. Memes portes que le reste : prise, plafond, depense comptee."""
    r = reglages()
    if r["moteur"] != "agent" or manque(r) or not _joignable():
        return None
    if not navi._generation.acquire(timeout=60):
        return None
    try:
        arret, ecrit = threading.Event(), ""
        minuteur = threading.Timer(delai, arret.set)
        minuteur.start()
        suite = repondre(Tour(None, r, sans_outils=True), [{"role": "user", "content": texte}], False, arret, consigne)
        try:
            for genre, x in suite:
                if genre == "texte":
                    ecrit += x
                elif genre == "efface":
                    ecrit = ""
                elif x.get("type") == "arret":
                    return None
        finally:
            suite.close()
            minuteur.cancel()
        return " ".join(ecrit.split()) or None
    except Exception as e:                       # Indisponible compris : la tache se fait sans la phrase
        print("Navi : phrase non écrite par le modèle choisi :", str(e)[:200])
        return None
    finally:
        navi._generation.release()


def _arreter(tour, run_id):
    """Arrete Hermes et attend qu'il ait fini, pour qu'il n'agisse jamais pendant le tour suivant."""
    try:
        _hermes("POST", f"/v1/runs/{run_id}/stop", {}).close()
        limite = time.monotonic() + DELAI_ARRET_S
        while time.monotonic() < limite:
            try:
                if tour.file.get(timeout=1)[0] == "fini":
                    return
            except queue.Empty:
                pass
        print("Navi : Hermes n'a pas confirmé l'arrêt en", DELAI_ARRET_S, "s")
    except Exception as e:
        print("Navi : arrêt de Hermes :", e)


# ---------------------------------------------------------------------------
# Relais vers le modele
# ---------------------------------------------------------------------------
class _SansRedirection(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                  # la cle ne suit jamais une redirection


_ouvreur = urllib.request.build_opener(_SansRedirection)


def _ouvrir(req, delai):
    """Appel sortant (remplace dans les tests)."""
    return _ouvreur.open(req, timeout=delai)


def _base(fournisseur):
    if fournisseur != "ollama":
        return FOURNISSEURS[fournisseur]["base"]
    with connexion() as conn, conn.cursor() as cur:
        return navi._reglages(cur)["ollama_url"]


def _entetes(fournisseur, recus=None):
    h = {"Content-Type": "application/json", "Accept-Encoding": "identity", "User-Agent": "navi"}
    if fournisseur == "anthropic":
        h["x-api-key"] = _cle(fournisseur)
        h["anthropic-version"] = (recus or {}).get("anthropic-version") or "2023-06-01"
        if (recus or {}).get("anthropic-beta"):
            h["anthropic-beta"] = recus["anthropic-beta"]
    elif FOURNISSEURS[fournisseur]["cle"]:
        h["Authorization"] = "Bearer " + _cle(fournisseur)
    return h


def _filtrer(tour, corps):
    """Demande de Hermes -> demande envoyee : modele du tour, et seulement les outils permis du hub."""
    fmt = FOURNISSEURS[tour.fournisseur]["format"]
    permis = {PREFIXE_OUTIL + o["name"]: o for o in tour.outils_permis}
    recus, gardes = corps.get("tools") or [], []
    for o in recus:
        nom = (o.get("function") or {}).get("name") if fmt == "openai" else o.get("name")
        hub = permis.get(nom)
        if not hub:
            continue
        if fmt == "openai":
            gardes.append({"type": "function", "function": {"name": nom, "description": hub["description"],
                                                            "parameters": hub["inputSchema"]}})
        else:
            gardes.append({**{k: v for k, v in o.items() if k == "cache_control"}, "name": nom,
                           "description": hub["description"], "input_schema": hub["inputSchema"]})
    if fmt == "anthropic" and gardes and any(o.get("cache_control") for o in recus):
        gardes[-1].setdefault("cache_control", {"type": "ephemeral"})     # le repere etait peut-etre sur un outil retire
    corps = {k: v for k, v in corps.items() if k not in ("mcp_servers", "container", "plugins", "web_search_options")}
    corps["model"] = tour.modele
    for cle in ("max_tokens", "max_completion_tokens"):
        if isinstance(corps.get(cle), int):
            corps[cle] = min(corps[cle], SORTIE_MAX)
    if gardes:
        corps["tools"] = gardes
    else:
        corps.pop("tools", None)
        corps.pop("tool_choice", None)
    if fmt == "openai" and corps.get("stream"):
        corps["stream_options"] = {"include_usage": True}
    if tour.fournisseur == "openrouter":
        corps["provider"] = {"data_collection": "deny"}      # jamais un hebergeur qui garde ou reutilise les donnees
        corps["usage"] = {"include": True}
    return corps, len(gardes)


class _Compteur:
    """Lit l'usage au passage, sans retenir la reponse. Reponse coupee (Stop) : le fournisseur n'a pas donne
    le compte final, il est estime (3 caracteres par jeton, plutot trop que pas assez)."""
    def __init__(self, fmt, flux, envoye=0):
        self.fmt, self.flux, self.reste = fmt, flux, b""
        self.envoye, self.ecrits, self.complet = envoye, 0, False
        self.usage = {"entree": 0, "cache_lu": 0, "cache_ecrit": 0, "sortie": 0, "cout": None}
        self.vu = False

    def _lire(self, d):
        if not isinstance(d, dict):
            return
        u = d.get("usage") or (d.get("message") or {}).get("usage") if isinstance(d.get("message") or {}, dict) else None
        if not isinstance(u, dict):
            return
        self.vu = True
        n = lambda v: int(v) if isinstance(v, (int, float)) else 0
        if self.fmt == "anthropic":
            for cle, champ in (("entree", "input_tokens"), ("cache_lu", "cache_read_input_tokens"),
                               ("cache_ecrit", "cache_creation_input_tokens"), ("sortie", "output_tokens")):
                self.usage[cle] = max(self.usage[cle], n(u.get(champ)))
        else:
            lu = n((u.get("prompt_tokens_details") or {}).get("cached_tokens"))
            self.usage.update(entree=max(0, n(u.get("prompt_tokens")) - lu), cache_lu=lu, sortie=n(u.get("completion_tokens")))
            if isinstance(u.get("cost"), (int, float)):
                self.usage["cout"] = float(u["cost"])

    def _compter(self, l):
        try:
            d = json.loads(l[5:])
            delta = d.get("delta") if self.fmt == "anthropic" else ((d.get("choices") or [{}])[0] or {}).get("delta")
            self.ecrits += sum(len(v) for k, v in (delta or {}).items() if k != "type" and isinstance(v, str))
        except (ValueError, AttributeError, IndexError):
            pass

    def morceau(self, b):
        self.reste += b
        if not self.flux:
            return
        *lignes, self.reste = self.reste.split(b"\n")
        for l in lignes:
            if l.startswith(b"data:") and b"delta" in l:
                self._compter(l)
            if l.startswith(b"data:") and b'"usage"' in l:
                try:
                    self._lire(json.loads(l[5:]))
                except ValueError:
                    pass

    def fin(self):
        if not self.flux:
            try:
                self._lire(json.loads(self.reste))
            except ValueError:
                pass
        elif not self.complet:
            u = self.usage
            u["sortie"] = max(u["sortie"], self.ecrits // 3)
            if not self.vu:
                u["entree"] = self.envoye // 3
        return self.usage


def erreur_modele(fournisseur, modele, code, detail):
    f = FOURNISSEURS[fournisseur]["libelle"]
    if code in (401, 403):
        return f"{f} refuse la clé d'API (erreur {code})."
    if code == 402:
        return f"{f} : crédit épuisé."
    if code == 404:
        return f"{f} ne connaît pas le modèle « {modele} »."
    if code == 429:
        return f"{f} : trop de demandes ou limite atteinte, réessaie dans un moment."
    if code >= 500:
        return f"{f} est en panne ou surchargé (erreur {code})."
    return f"{f} a refusé la demande (erreur {code}) : {detail[:300]}"


def _refus(tour, code, message):
    if tour:
        tour.erreur = message
    return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": message}}, status_code=code)


def _appeler(tour, chemin, corps, entetes):
    """(dans un fil d'execution) -> reponse a renvoyer a Hermes."""
    f = FOURNISSEURS[tour.fournisseur]
    with tour.verrou:
        tour.appels += 1
        trop = tour.appels > APPELS_MAX
    if trop:
        return _refus(tour, 400, f"Réponse arrêtée : plus de {APPELS_MAX} appels du modèle.")
    if f["en_ligne"] and depense_du_mois()["cout"] >= tour.plafond:
        return _refus(tour, 400, f"Plafond du mois atteint ({tour.plafond:.2f} $).")
    corps, nb = _filtrer(tour, corps)
    if not nb and not tour.sans_outils:
        return _refus(tour, 400, "Hermes n'a pas encore retrouvé les outils du hub : réessaie dans une minute.")
    req = urllib.request.Request(_base(tour.fournisseur) + "/" + chemin, method="POST",
                                 data=json.dumps(corps, ensure_ascii=False).encode("utf-8"),
                                 headers=_entetes(tour.fournisseur, entetes))
    try:
        r = _ouvrir(req, DELAI_MODELE_S)
    except urllib.error.HTTPError as e:
        brut = e.read(20000)
        try:
            d = json.loads(brut).get("error")
            detail = d.get("message") if isinstance(d, dict) else str(d)
        except (ValueError, AttributeError):
            detail = ""
        tour.erreur = erreur_modele(tour.fournisseur, tour.modele, e.code, str(detail or ""))
        print("Navi : relais :", tour.erreur)
        garde = {k: v for k, v in (("retry-after", e.headers.get("retry-after")),) if v}
        return Response(brut, status_code=e.code, media_type="application/json", headers=garde)
    except (OSError, http.client.HTTPException) as e:
        message = f"{f['libelle']} injoignable ({getattr(e, 'reason', e)})."
        tour.erreur = message
        return JSONResponse({"type": "error", "error": {"type": "api_error", "message": message}}, status_code=503)
    typ = r.headers.get("content-type") or "application/json"
    compteur = _Compteur(f["format"], "event-stream" in typ, len(req.data))

    def noter():
        with tour.verrou:
            if noter not in tour.a_compter:
                return
            tour.a_compter.remove(noter)
        try:
            _noter_usage(tour, compteur.fin())
        except Exception as e:
            print("Navi : usage non noté :", e)
    tour.a_compter.append(noter)

    def passer():
        try:
            while not tour.ferme:                       # Stop : on cesse de lire, le fournisseur cesse d'ecrire
                b = r.read1(65536)
                if not b:
                    compteur.complet, tour.erreur = True, None
                    break
                compteur.morceau(b)
                yield b
        except (OSError, http.client.HTTPException) as e:
            tour.erreur = f"{f['libelle']} : réponse coupée ({e})."
            raise
        finally:
            r.close()
            noter()
    return StreamingResponse(passer(), media_type=typ)


@router.api_route("/api/relais/{fournisseur}/{chemin:path}", methods=["GET", "POST"])
async def relais(fournisseur: str, chemin: str, request: Request):
    if getattr(request.state, "jeton_id", None) != acces.ID_JETON_AGENT:
        raise HTTPException(403, "Relais réservé à l'agent de Navi.")
    f = FOURNISSEURS.get(fournisseur)
    if not f or request.method != "POST" or chemin not in f["chemins"]:
        raise HTTPException(404, "Adresse inconnue du relais.")
    tour = tour_courant()
    if tour is None:
        return _refus(None, 403, "No reply in progress: the hub did not ask for this call.")
    if tour.fournisseur != fournisseur:
        return _refus(tour, 403, "Fournisseur différent de celui choisi pour ce message.")
    brut = b""
    async for morceau in request.stream():
        brut += morceau
        if len(brut) > CORPS_MAX:
            return _refus(tour, 413, "Demande trop longue pour le relais.")
    try:
        corps = json.loads(brut)
    except ValueError:
        corps = None
    if not isinstance(corps, dict):
        return _refus(tour, 400, "Demande illisible.")
    return await run_in_threadpool(_appeler, tour, chemin, corps, dict(request.headers))


# ---------------------------------------------------------------------------
# Reglages (session)
# ---------------------------------------------------------------------------
def _joignable():
    if not HERMES_CLE:
        return False
    try:
        with _hermes("GET", "/health", delai=3) as r:
            return r.status == 200
    except Exception:
        return False


def resume(r=None):
    """Pour la liste « Répondre avec » de la page : sans appel au reseau."""
    r = r or reglages()
    f = FOURNISSEURS[r["fournisseur"]]
    return {"moteur": r["moteur"], "modele": r["modele"], "en_ligne": f["en_ligne"], "manque": manque(r), "tout": r["tout"],
            "configure": bool(HERMES_CLE and HERMES_JETON)}


@router.get("/api/navi/agent")
def agent_etat(request: Request):
    navi._session(request)
    r = reglages()
    t = _tarif(r, r["fournisseur"], r["modele"])
    return dict(resume(r), reglages=r, joignable=_joignable(), mois=depense_du_mois(),
                tarif=list(t[:2]) if t else None, date=datetime.date.today().isoformat(),
                fournisseurs=[{"cle": k, "libelle": v["libelle"], "en_ligne": v["en_ligne"],
                               "pret": not v["cle"] or bool(_cle(k)),
                               "suggestions": list(TARIFS)[:3] if k == "anthropic" else []}
                              for k, v in FOURNISSEURS.items()])


@router.put("/api/navi/agent")
def agent_regler(request: Request, payload: dict = Body(...)):
    navi._session(request)
    r, tout = _enregistres(), navi_tout.actif()
    if tout and (payload.get("moteur", "agent") != "agent" or payload.get("fournisseur", navi_tout.FOURNISSEUR) != navi_tout.FOURNISSEUR):
        raise HTTPException(409, "Claude gère tout Navi en ce moment : éteins d'abord ce bouton dans Navi, page Moteur.")
    if "moteur" in payload and not tout:
        if payload["moteur"] not in ("local", "agent"):
            raise HTTPException(400, "Moteur : « local » ou « agent ».")
        r["moteur"] = payload["moteur"]
    if "fournisseur" in payload and not tout:
        if payload["fournisseur"] not in FOURNISSEURS:
            raise HTTPException(400, "Fournisseur inconnu.")
        r["fournisseur"] = payload["fournisseur"]
    if "modele" in payload:
        m = str(payload["modele"] or "").strip()
        if not m or len(m) > 120 or any(c.isspace() for c in m):
            raise HTTPException(400, "Nom de modèle invalide (ex. claude-haiku-5-5).")
        if tout:                                        # le choix d'avant le bouton reste enregistre tel quel
            navi_tout.changer_modele(m)
        else:
            r["modele"] = m
    if "plafond" in payload:
        p = payload["plafond"]
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1000:
            raise HTTPException(400, "Plafond entre 0 et 1000 $ par mois.")
        r["plafond"] = float(p)
    if "secours" in payload:
        if not isinstance(payload["secours"], bool):
            raise HTTPException(400, "secours : vrai ou faux.")
        r["secours"] = payload["secours"]
    if payload.get("tarif") is not None:
        t = payload["tarif"]
        if (not isinstance(t, list) or len(t) != 2
                or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 1000 for x in t)):
            raise HTTPException(400, "Tarif : deux nombres, en dollars par million de jetons.")
        vise = reglages() if tout else r
        cle = f"{vise['fournisseur']}/{vise['modele']}"
        connu = TARIFS.get(vise["modele"]) if vise["fournisseur"] == "anthropic" else None
        if connu and list(connu[:2]) == [float(x) for x in t]:
            r["tarifs"].pop(cle, None)                  # tarif deja connu du hub, avec celui du cache
        else:
            r["tarifs"][cle] = [float(x) for x in t]
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_REGLAGE, json.dumps(r, ensure_ascii=False)))
        conn.commit()
    return agent_etat(request)


@router.get("/api/navi/agent/modeles")
def agent_modeles(request: Request, fournisseur: str):
    """Liste donnee par le fournisseur (aucune donnee de l'utilisateur n'est envoyee, seulement la cle)."""
    navi._session(request)
    f = FOURNISSEURS.get(fournisseur)
    if not f:
        raise HTTPException(400, "Fournisseur inconnu.")
    if f["cle"] and not _cle(fournisseur):
        return {"modeles": []}
    try:
        with _ouvrir(urllib.request.Request(_base(fournisseur) + f["modeles"], headers=_entetes(fournisseur)), 8) as r:
            lus = json.loads(r.read(5_000_000)).get("data") or []
    except Exception as e:
        raise HTTPException(502, f"Liste des modèles de {f['libelle']} indisponible ({getattr(e, 'code', '') or getattr(e, 'reason', e)}).")
    return {"modeles": sorted({str(m["id"]) for m in lus if isinstance(m, dict) and m.get("id")})[:600]}
