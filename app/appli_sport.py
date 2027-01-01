"""appli_sport.py — import automatique des seances (.fit) depuis le compte d'une appli de sport.

  - Connexion une fois (OAuth2) depuis le hub : le service renvoie vers /api/appli-sport/callback
    (le navigateur est sur le reseau local ou derriere le VPN, rien n'est expose sur Internet).
  - Toutes les 30 minutes, le hub demande la liste des dernieres seances, puis telecharge le fichier
    .fit de chaque nouvelle seance et l'importe comme un televersement manuel (meme analyse, memes
    records, doublons ignores).
  - Pas de webhook : il faudrait une adresse publique, contraire au principe du hub.

Le service est decrit par un connecteur (CONNECTEUR) : appli_wahoo.py aujourd'hui. Toutes les autres
applis passent par leurs fichiers .fit, .gpx ou .tcx, deposes dans la page Seances.
"""
import datetime
import os
import secrets
import threading
import time
import urllib.request

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from db import connexion
import appli_wahoo
import sport_fit

router = APIRouter()

CONNECTEUR = appli_wahoo
SYNCHRO_S = 30 * 60
SEANCES_MAX_PAR_SYNCHRO = 8          # reste sous la limite de 25 requetes / 5 min
DEJA_PRESENTE_S = 120                # un .fit deja importe qui commence a 2 min pres : meme seance
_verrou = threading.Lock()
_states = {}
_states_verrou = threading.Lock()


def _retour():
    return os.environ.get("APPLI_SPORT_REDIRECT_URI", "").strip() or \
        "https://" + (os.environ.get("HUB_IP", "").strip() or "192.168.1.10") + "/api/appli-sport/callback"


def _enregistrer_jeton(tok):
    expire = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=int(tok.get("expires_in") or 7200))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO appli_sport_compte (id, access_token, refresh_token, expire_le) VALUES (1, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET access_token=EXCLUDED.access_token,
                refresh_token=COALESCE(EXCLUDED.refresh_token, appli_sport_compte.refresh_token),
                expire_le=EXCLUDED.expire_le, derniere_erreur=NULL
        """, (tok["access_token"], tok.get("refresh_token"), expire))
        conn.commit()


def _jeton_valide():
    """Jeton d'acces valable. On ne le rafraichit qu'au moment d'appeler le service."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT access_token, refresh_token, expire_le FROM appli_sport_compte WHERE id=1")
        r = cur.fetchone()
    if not r:
        return None
    acces, rafraichi, expire = r
    if expire and expire > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5):
        return acces
    if not rafraichi:
        return acces
    tok = CONNECTEUR.rafraichir(rafraichi)
    if not tok.get("access_token"):
        raise RuntimeError("Le service n'a pas renvoyé de nouveau jeton (reconnecte le compte).")
    _enregistrer_jeton(tok)
    return tok["access_token"]


def _noter(erreur=None):
    with connexion() as conn, conn.cursor() as cur:
        if erreur:
            cur.execute("UPDATE appli_sport_compte SET derniere_erreur=%s WHERE id=1", (erreur[:300],))
        else:
            cur.execute("UPDATE appli_sport_compte SET derniere_synchro=now(), derniere_erreur=NULL WHERE id=1")
        conn.commit()


def _marquer(wid, statut, debut=None, nom=None, fit_id=None, message=None):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO appli_sport_seance (workout_id, statut, debut, nom, fit_seance_id, message) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (workout_id) DO UPDATE SET statut=EXCLUDED.statut, fit_seance_id=EXCLUDED.fit_seance_id,
                message=EXCLUDED.message, vu_le=now()
        """, (wid, statut, debut, nom, fit_id, message))
        conn.commit()


def _date(v):
    try:
        return datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _anciennes_en_erreur(cur, deja_listees):
    """Seances refusees trop anciennes pour etre dans la liste du service (10 dernieres)."""
    cur.execute("SELECT workout_id, nom, debut FROM appli_sport_seance WHERE statut = 'erreur' "
                "ORDER BY debut DESC NULLS LAST")
    return [{"id": i, "nom": nom, "debut": debut} for i, nom, debut in cur.fetchall() if i not in deja_listees]


def synchroniser(manuel=False):
    """Importe les nouvelles seances. Renvoie un resume {importees, deja, sans_fichier, erreurs, message}.
    Les seances en erreur sont reessayees a chaque fois tant qu'elles sont dans la liste du service ;
    les plus anciennes seulement a la demande (bouton Synchroniser), pour menager la limite de 250 requetes / jour."""
    if not _verrou.acquire(blocking=False):
        return {"message": "Synchronisation déjà en cours."}
    bilan = {"importees": [], "deja": 0, "sans_fichier": 0, "erreurs": 0}
    try:
        jeton = _jeton_valide()
        if not jeton:
            return {"message": "Aucune appli de sport n'est connectée."}
        listees = CONNECTEUR.seances(jeton)
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("SELECT workout_id FROM appli_sport_seance WHERE statut <> 'erreur'")
            connues = {r[0] for r in cur.fetchall()}
            nouvelles = [w for w in listees if w["id"] not in connues]
            if manuel:
                nouvelles += _anciennes_en_erreur(cur, {w["id"] for w in listees})
        nouvelles = nouvelles[:SEANCES_MAX_PAR_SYNCHRO]
        for w in nouvelles:
            wid, nom, debut = w["id"], (w["nom"] or "Séance")[:120], _date(w["debut"])
            # Deja importee a la main (meme heure de depart) : inutile de la telecharger.
            if debut:
                with connexion() as conn, conn.cursor() as cur:
                    cur.execute("SELECT id FROM fit_seance WHERE debut BETWEEN %s AND %s LIMIT 1",
                                (debut - datetime.timedelta(seconds=DEJA_PRESENTE_S),
                                 debut + datetime.timedelta(seconds=DEJA_PRESENTE_S)))
                    r = cur.fetchone()
                if r:
                    _marquer(wid, "deja_presente", debut, nom, r[0])
                    bilan["deja"] += 1
                    continue
            try:
                fichier, manuelle = CONNECTEUR.fichier(jeton, wid)
                if not fichier:
                    # Seance sans fichier (saisie a la main, ou resume pas encore pret) : on reessaiera.
                    if manuelle:
                        _marquer(wid, "sans_fichier", debut, nom, message="séance saisie à la main")
                    bilan["sans_fichier"] += 1
                    continue
                with urllib.request.urlopen(urllib.request.Request(fichier, headers={"User-Agent": "MonHubPerso/1.0"}),
                                            timeout=60) as r:
                    data = r.read(sport_fit.TAILLE_MAX + 1)
                res = sport_fit.importer_octets(f"{CONNECTEUR.CLE}-{wid}.fit", data)
            except CONNECTEUR.LimiteAtteinte:
                raise
            except Exception as e:
                _marquer(wid, "erreur", debut, nom, message=str(e)[:300])
                bilan["erreurs"] += 1
                continue
            if res["statut"] == "ajoutee":
                _marquer(wid, "importee", debut, nom, res["id"])
                bilan["importees"].append(res.get("sport") or nom)
            elif res["statut"] == "doublon":
                _marquer(wid, "deja_presente", debut, nom, res.get("id"))
                bilan["deja"] += 1
            else:
                _marquer(wid, "erreur", debut, nom, message=res.get("message"))
                bilan["erreurs"] += 1
        _noter()
        n = len(bilan["importees"])
        bilan["message"] = (f"{n} séance(s) importée(s)" if n else "Aucune nouvelle séance") + \
            (f", {bilan['erreurs']} en erreur" if bilan["erreurs"] else "") + "."
        return bilan
    except Exception as e:
        try:
            _noter(str(e))
        except Exception:
            pass
        print("Appli de sport : synchronisation impossible :", e)
        bilan["message"] = "Synchronisation impossible : " + str(e)[:200]
        return bilan
    finally:
        _verrou.release()


def boucle():
    time.sleep(60)
    while True:
        try:
            if CONNECTEUR.configure():
                with connexion() as conn, conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM appli_sport_compte WHERE id=1")
                    connecte = cur.fetchone() is not None
                if connecte:
                    synchroniser()
        except Exception as e:
            print("Appli de sport : erreur de la boucle :", e)
        time.sleep(SYNCHRO_S)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/appli-sport/status")
def appli_sport_status():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT derniere_synchro, derniere_erreur FROM appli_sport_compte WHERE id=1")
        r = cur.fetchone()
        cur.execute("SELECT count(*) FILTER (WHERE statut='importee'), count(*) FILTER (WHERE statut='erreur') "
                    "FROM appli_sport_seance")
        n_imp, n_err = cur.fetchone()
        cur.execute("SELECT nom, debut, message FROM appli_sport_seance WHERE statut='erreur' "
                    "ORDER BY debut DESC NULLS LAST LIMIT 5")
        refusees = [{"nom": nom, "debut": d.isoformat() if d else None, "message": m or "raison inconnue"}
                    for nom, d, m in cur.fetchall()]
    return {"configure": CONNECTEUR.configure(), "nom": CONNECTEUR.NOM, "aide": CONNECTEUR.AIDE, "connecte": r is not None,
            "derniere_synchro": r[0].isoformat() if r and r[0] else None,
            "erreur": r[1] if r else None, "importees": n_imp, "en_erreur": n_err,
            "refusees": refusees}


@router.get("/api/appli-sport/connecter")
def appli_sport_connecter():
    if not CONNECTEUR.configure():
        raise HTTPException(400, CONNECTEUR.AIDE)
    state = secrets.token_urlsafe(24)
    maintenant = time.monotonic()
    with _states_verrou:
        for k in [k for k, exp in _states.items() if exp < maintenant]:
            del _states[k]
        _states[state] = maintenant + 600
    return {"url": CONNECTEUR.autorisation(_retour(), state)}


@router.get("/api/appli-sport/callback")
def appli_sport_callback(code: str = "", error: str = "", state: str = ""):
    page = lambda titre, msg: HTMLResponse(
        "<body style='font-family:system-ui;background:#161420;color:#ECE8F5;padding:40px;text-align:center'>"
        "<h2>" + titre + "</h2><p style='color:#9A93B0'>" + msg + "</p></body>")
    if error or not code:
        return page("Connexion annulée", "Tu peux fermer cet onglet et réessayer depuis le tableau de bord.")
    with _states_verrou:
        expiration = _states.pop(state, None) if state else None
    if expiration is None or expiration < time.monotonic():
        return page("Demande expirée ou inconnue", "Relance la connexion depuis le tableau de bord (lien valable 10 minutes).")
    try:
        tok = CONNECTEUR.echanger(code, _retour())
    except Exception as e:
        return page("Erreur d'échange du code", "Vérifie le client id/secret et l'URL de redirection. (" +
                    str(e)[:150].replace("<", "&lt;") + ")")
    if not tok.get("access_token"):
        return page("Erreur de connexion", "Le service n'a pas renvoyé de jeton.")
    _enregistrer_jeton(tok)
    threading.Thread(target=synchroniser, daemon=True).start()
    return page("✅ Compte connecté", "Les dernières séances arrivent. Reviens au tableau de bord et rafraîchis la page.")


@router.post("/api/appli-sport/sync")
def appli_sport_sync():
    return synchroniser(manuel=True)


@router.delete("/api/appli-sport")
def appli_sport_deconnecter():
    """Oublie les jetons (les seances deja importees restent)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM appli_sport_compte WHERE id=1")
        conn.commit()
    return {"ok": True}
