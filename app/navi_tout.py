"""navi_tout.py — lot 79 : un bouton pour que l'API de Claude gere tout Navi.

Eteint (au depart) : rien ne change, chaque module garde ses regles (mails, messages et argent chez l'utilisateur).
Allume, par l'utilisateur seulement (choix, provisoire : la Navi locale est trop lente) :
  - la conversation passe toujours par le modele en ligne, tous les sujets de « Ce qui peut sortir » sont
    ouverts, meme l'argent, l'agenda du travail et les fiches privees (navi_agent.py, navi_prise.py) ;
  - les taches de fond (mails, messages, fiches Contact, depenses, menu, recap, veille) appellent directement
    l'API par demander(), sans passer par Hermes ni attendre la fin d'une autre reponse de Navi.
Les reglages d'avant ne sont pas touches : eteindre le bouton les retrouve tels quels.

Ce qui ne change pas, allume ou non :
  - un seul fournisseur : Anthropic. La cle reste dans le .env ;
  - plafond du mois verifie avant chaque appel, chaque appel compte dans navi_usage ;
  - accords, propositions et controles des ecritures ; photos et mots de passe jamais lus par Navi ;
  - un autre agent, avec son propre jeton sur /api/mcp, garde le tri normal.

  GET /api/navi/tout     etat du bouton (session)
  PUT /api/navi/tout     {actif} ; pour allumer, un tout petit appel verifie d'abord la cle (session)
"""
import datetime
import http.client
import json
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import acces
import navi

router = APIRouter()

CLE_REGLAGE = "navi_tout"
FOURNISSEUR = "anthropic"
MODELE_DEFAUT = "claude-haiku-5-5"
SORTIE_MAX = 8000                 # jetons ecrits par appel, reflexion comprise
REESSAIS = 2                      # API surchargee : deux nouveaux essais, puis on attend
ATTENTE_MAX_S = 20
PAUSE_PANNE_S = 300               # apres un echec, les taches de fond laissent l'API tranquille
_panne = {"fin": 0.0, "cause": ""}


class PasDApi(OSError):
    """L'API n'a pas repondu. OSError : les modules le traitent comme un PC de jeu eteint, et reprennent plus tard."""


# ---------------------------------------------------------------------------
# Reglage
# ---------------------------------------------------------------------------
def lire():
    lignes = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
    try:
        lu = json.loads(lignes[0][0]) if lignes else {}
    except (TypeError, ValueError):
        lu = {}
    lu = lu if isinstance(lu, dict) else {}
    modele = lu.get("modele")
    return {"actif": lu.get("actif") is True, "modele": modele if isinstance(modele, str) and modele else MODELE_DEFAUT,
            "depuis": lu.get("depuis")}


def actif():
    return lire()["actif"]


def _enregistrer(**valeurs):
    r = dict(lire(), **valeurs)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_REGLAGE, json.dumps(r, ensure_ascii=False)))
        conn.commit()


def changer_modele(modele):
    _enregistrer(modele=modele)


# ---------------------------------------------------------------------------
# Taches de fond : une question, une reponse, sans outil
# ---------------------------------------------------------------------------
def pret():
    """Reglages du modele qui va repondre, avec « api » si c'est le modele en ligne. Leve OSError si personne ne repond."""
    import navi_agent
    with connexion() as conn, conn.cursor() as cur:
        reg = navi._reglages(cur)
    if actif():
        r = navi_agent.reglages()
        empeche = _panne["cause"] if time.monotonic() < _panne["fin"] else navi_agent.manque_api(r)
        if not empeche:
            return dict(reg, api=True)
        if not r["secours"]:
            raise PasDApi(empeche)
        print("Navi : API indisponible, essai avec la Navi locale :", empeche)
    with navi._ollama(reg["ollama_url"], "/api/version"):
        return reg


def prendre(reg, attente):
    """La Navi locale ne fait qu'une chose a la fois ; l'API n'a pas cette limite. -> faux si elle est occupee."""
    return True if reg.get("api") else navi._generation.acquire(timeout=attente)


def rendre(reg):
    if not reg.get("api"):
        navi._generation.release()


def demander(reg, corps, delai):
    """« corps » : demande au format d'Ollama (messages, format). -> texte de la reponse, "" si elle est inutilisable."""
    if reg.get("api"):
        import navi_agent
        if not actif():                             # eteint pendant un tri : plus rien ne part, la suite se fera ici
            raise PasDApi("Claude ne gère plus Navi : bouton éteint.")
        return _demander_api(navi_agent.reglages(), corps, delai)
    with navi._ollama(reg["ollama_url"], "/api/chat", corps, delai=delai) as r:
        d = json.loads(r.read().decode("utf-8"))
    m = d.get("message") if isinstance(d, dict) else None
    return (m.get("content") if isinstance(m, dict) else None) or ""


def _schema(s):
    """Schema accepte par l'API : objets fermes, sans les limites de taille (le hub les verifie deja lui-meme)."""
    if isinstance(s, list):
        return [_schema(x) for x in s]
    if not isinstance(s, dict):
        return s
    out = {}
    for cle, v in s.items():
        if cle == "properties":
            out[cle] = {nom: _schema(x) for nom, x in v.items()}       # un champ peut s'appeler « maximum »
        elif cle not in ("minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems"):
            out[cle] = v if cle in ("enum", "required") else _schema(v)
    if out.get("type") == "object":
        out["additionalProperties"] = False
    return out


def _corps_api(modele, corps):
    import navi_agent
    systeme = "\n\n".join(m["content"] for m in corps["messages"] if m["role"] == "system")
    out = {"model": modele, "max_tokens": SORTIE_MAX, "system": systeme,
           "messages": [{"role": m["role"], "content": m["content"]} for m in corps["messages"] if m["role"] != "system"]}
    sortie = {}
    if modele in navi_agent.TARIFS:                # modeles connus du hub : peu de reflexion suffit pour ces taches
        sortie["effort"] = "low"
    if isinstance(corps.get("format"), dict):
        sortie["format"] = {"type": "json_schema", "schema": _schema(corps["format"])}
    if sortie:
        out["output_config"] = sortie
    return out


def _echec(cause):
    _panne.update(fin=time.monotonic() + PAUSE_PANNE_S, cause=cause)
    print("Navi : API :", cause)
    return PasDApi(cause)


def _demander_api(r, corps, delai):
    import navi_agent
    empeche = navi_agent.manque_api(r)              # relu a chaque appel : un tri de cent mails ne depasse pas le plafond
    if empeche:
        raise PasDApi(empeche)
    demande = _corps_api(r["modele"], corps)
    req = urllib.request.Request(navi_agent.FOURNISSEURS[FOURNISSEUR]["base"] + "/v1/messages", method="POST",
                                 data=json.dumps(demande, ensure_ascii=False).encode("utf-8"), headers=navi_agent._entetes(FOURNISSEUR))
    for essai in range(REESSAIS + 1):
        try:
            with navi_agent._ouvrir(req, delai) as rep:
                brut = rep.read()
            break
        except urllib.error.HTTPError as e:
            if (e.code == 429 or e.code >= 500) and essai < REESSAIS:
                try:
                    attente = float(e.headers.get("retry-after") or 2 * (essai + 1))
                except (AttributeError, ValueError):
                    attente = 2.0 * (essai + 1)
                time.sleep(max(0.0, min(attente, ATTENTE_MAX_S)))
                continue
            try:
                detail = json.loads(e.read(20000))["error"]["message"]
            except (ValueError, KeyError, TypeError, OSError):
                detail = ""
            raise _echec(navi_agent.erreur_modele(FOURNISSEUR, r["modele"], e.code, str(detail)))
        except (OSError, http.client.HTTPException) as e:
            raise _echec(f"Claude (Anthropic) injoignable ({getattr(e, 'reason', e)}).")
    compteur = navi_agent._Compteur("anthropic", False)
    compteur.morceau(brut)
    navi_agent.noter_depense(FOURNISSEUR, r["modele"], navi_agent._tarif(r, FOURNISSEUR, r["modele"]), None, compteur.fin())
    try:
        d = json.loads(brut)
        texte = "".join(b.get("text") or "" for b in d["content"] if b.get("type") == "text")
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""
    # Refus, ou reponse coupee ou hors schema : jamais prise pour une vraie reponse.
    return texte if d.get("stop_reason") in ("end_turn", "stop_sequence") else ""


# ---------------------------------------------------------------------------
# Le bouton (session)
# ---------------------------------------------------------------------------
def _etat():
    import navi_agent
    t = lire()
    r = navi_agent.reglages()
    return dict(t, modele=r["modele"] if t["actif"] else _modele_prevu(), cle=bool(navi_agent._cle(FOURNISSEUR)),
                manque=navi_agent.manque(r) if t["actif"] else None,
                panne=_panne["cause"] if t["actif"] and time.monotonic() < _panne["fin"] else None,
                mois=navi_agent.depense_du_mois(), plafond=r["plafond"])


def _modele_prevu():
    """Le modele deja choisi s'il est chez Anthropic, sinon le moins cher."""
    import navi_agent
    r = navi_agent._enregistres()
    return r["modele"] if r["fournisseur"] == FOURNISSEUR else MODELE_DEFAUT


@router.get("/api/navi/tout")
def tout_etat(request: Request):
    navi._session(request)
    return _etat()


@router.put("/api/navi/tout")
def tout_regler(request: Request, payload: dict = Body(...)):
    navi._session(request)
    if not isinstance(payload.get("actif"), bool):
        raise HTTPException(400, "actif : vrai ou faux.")
    if not payload["actif"]:
        _enregistrer(actif=False)
    elif not actif():
        import navi_agent
        modele = _modele_prevu()
        _panne.update(fin=0.0, cause="")
        essai = dict(navi_agent._enregistres(), fournisseur=FOURNISSEUR, modele=modele)
        try:                                        # rien de personnel dans cet essai
            _demander_api(essai, {"messages": [{"role": "user", "content": "Reply with the word OK."}]}, 30)
        except PasDApi as e:
            raise HTTPException(502, f"{e} Rien n'a été changé.")
        _enregistrer(actif=True, modele=modele, depuis=datetime.datetime.now(navi.FUSEAU).isoformat())
    acces.noter("moi", "NAVI", "/navi/tout/" + ("allume" if payload["actif"] else "eteint"), 200, None)
    return _etat()
