"""montre.py — montre connectee : un compte a la fois, quelle que soit la marque.

Le reste du hub ne connait que les tables montre_* et les adresses /api/montre/* : il ne sait pas de
quelle marque viennent les nuits. Chaque marque a son connecteur, un petit module qui parle a l'API
OFFICIELLE de la marque et range ce qu'il recoit avec les fonctions enregistrer_* d'ici :

  montre_polar.py    AccessLink (OAuth, application creee par l'utilisateur)
  montre_garmin.py   Garmin Personal API (cle personnelle posee dans le .env)
  montre_coros.py    serveur MCP de Coros (OAuth, client enregistre automatiquement)
  montre_fichiers.py toutes les autres : export Apple Sante, CSV, JSON

Un connecteur fournit :
  CLE, NOM, AIDE                     identifiant, nom affiche, phrase affichee s'il n'est pas configure
  configure()                        les reglages necessaires sont-ils dans le .env ?
  demarrer(retour, state)            (adresse d'autorisation ou None, memoire a rendre a conclure())
  conclure(code, retour, memoire)    jetons {access_token, refresh_token, expires_in, client_id}
  rafraichir(compte)                 nouveaux jetons, ou None s'il faut se reconnecter
  PARTIES                            nombre de lectures, sans compter le telechargement des fichiers
  collecter(jeton)                   lit et range les donnees ; renvoie la liste des parties en echec

Ajouter une marque = ecrire ce module et l'ajouter a CONNECTEURS.

Regles communes : lecture seule, aucun mot de passe de compte dans le hub, jamais deux synchros a la
fois, une synchro toutes les 3 heures, et les erreurs affichees ne contiennent jamais de jeton.
"""
import datetime
import json
import os
import secrets
import threading
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

import acces
import montre_coros
import montre_garmin
import montre_polar
from commun import _f
from db import connexion

router = APIRouter()

CONNECTEURS = {m.CLE: m for m in (montre_polar, montre_garmin, montre_coros)}
# Les heures des echantillons (« 23:45 ») sont en heure locale, la base rend les dates en UTC.
FUSEAU = ZoneInfo("Europe/Paris")
SYNCHRO_S = 3 * 3600
SEANCES_MAX_PAR_SYNCHRO = 8          # fichiers .fit telecharges a chaque passage
ESSAIS_MAX = 3                       # un fichier refuse trois fois n'est plus redemande
DEJA_PRESENTE_S = 120                # un .fit deja importe qui commence a 2 min pres : meme seance


def _retour():
    return os.environ.get("MONTRE_REDIRECT_URI", "").strip() or \
        "https://" + (os.environ.get("HUB_IP", "").strip() or "192.168.1.10") + "/api/montre/callback"


# ---------------------------------------------------------------------------
# Compte relie (une seule ligne)
# ---------------------------------------------------------------------------
def _compte():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT marque, access_token, refresh_token, expires_at, client_id, derniere_synchro, derniere_erreur "
                    "FROM montre_compte WHERE id=1")
        r = cur.fetchone()
    if not r or not r[1]:
        return None
    return dict(zip(("marque", "access_token", "refresh_token", "expires_at", "client_id", "derniere_synchro",
                     "derniere_erreur"), r))


def _enregistrer_jetons(marque, tok, nouveau=False):
    """Range les jetons. Une nouvelle connexion remplace l'ancienne, meme d'une autre marque."""
    expire = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=int(tok.get("expires_in") or 43199))
    with connexion() as conn, conn.cursor() as cur:
        if nouveau:
            cur.execute("DELETE FROM montre_compte WHERE id=1")
        cur.execute("""
            INSERT INTO montre_compte (id, marque, access_token, refresh_token, expires_at, scope, client_id, updated_at)
            VALUES (1,%s,%s,%s,%s,%s,%s, now())
            ON CONFLICT (id) DO UPDATE SET access_token=EXCLUDED.access_token,
              refresh_token=COALESCE(EXCLUDED.refresh_token, montre_compte.refresh_token),
              client_id=COALESCE(EXCLUDED.client_id, montre_compte.client_id),
              expires_at=EXCLUDED.expires_at, scope=EXCLUDED.scope, updated_at=now()
        """, (marque, tok["access_token"], tok.get("refresh_token"), expire, tok.get("scope"), tok.get("client_id")))
        conn.commit()


def _jeton(compte):
    """Jeton d'acces valable, renouvele si besoin ; None s'il faut se reconnecter."""
    marge = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5)
    if compte["expires_at"] and compte["expires_at"] > marge:
        return compte["access_token"]
    tok = CONNECTEURS[compte["marque"]].rafraichir(compte)
    if not tok or not tok.get("access_token"):
        return None
    _enregistrer_jetons(compte["marque"], tok)
    return tok["access_token"]


# ---------------------------------------------------------------------------
# Rangement des donnees (appele par les connecteurs et par montre_fichiers)
# ---------------------------------------------------------------------------
# Une valeur absente (None) n'efface jamais une valeur deja connue.
def _ranger(table, cle, ligne, jsonb=()):
    cols = [cle] + [c for c in ligne if c != cle]
    vals = [json.dumps(ligne[c]) if c in jsonb and ligne[c] else (None if c in jsonb else ligne[c]) for c in cols]
    places = ",".join("%s::jsonb" if c in jsonb else "%s" for c in cols)
    maj = ", ".join(f"{c}=COALESCE(EXCLUDED.{c}, {table}.{c})" for c in cols[1:])
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO {table} ({','.join(cols)}, maj) VALUES ({places}, now()) "
                    f"ON CONFLICT ({cle}) DO UPDATE SET {maj + ', ' if maj else ''}maj=now()", vals)
        conn.commit()


def enregistrer_nuit(date, debut=None, fin=None, duree_s=None, score=None, deep_s=None, light_s=None, rem_s=None,
                     wake_s=None, efficiency=None, hypnogram=None, fc=None):
    """Une nuit, a la date du REVEIL. debut et fin : dates ISO ou datetime avec fuseau.
    hypnogram : [{"offset": s, "etat": "SLEEP_STATE_..."}] ; fc : [["HH:MM", bpm], ...] (heure locale)."""
    if efficiency is None and debut and fin and duree_s:
        d, f = (x if isinstance(x, datetime.datetime) else datetime.datetime.fromisoformat(x) for x in (debut, fin))
        lit = (f - d).total_seconds()
        efficiency = round(duree_s / lit * 100, 1) if lit > 0 else None
    _ranger("montre_sommeil", "date", dict(date=date, debut=debut, fin=fin, duree_s=duree_s, score=score, deep_s=deep_s,
            light_s=light_s, rem_s=rem_s, wake_s=wake_s, efficiency=efficiency, hypnogram=hypnogram, fc_samples=fc),
            ("hypnogram", "fc_samples"))


def enregistrer_recuperation(date, statut=None, ans=None, rri_ms=None, rmssd_ms=None, respiration=None, fc=None,
                             hrv=None, resp=None):
    """Recuperation de la nuit. respiration : cycles par minute ; hrv, resp : [["HH:MM", valeur], ...]."""
    _ranger("montre_recharge", "date", dict(date=date, recovery_indicator=statut, ans_status=ans, rri_ms=rri_ms,
            rmssd_ms=rmssd_ms, resp_interval_ms=round(60000 / respiration, 1) if respiration else None, hr_avg=fc,
            hrv_samples=hrv, resp_samples=resp), ("hrv_samples", "resp_samples"))


def enregistrer_activite(date, pas=None, kcal_total=None, kcal_actives=None):
    """Pas et calories du jour. Une marque peut livrer plusieurs instantanes du meme jour, dans le
    desordre : on garde toujours le plus eleve (dans une journee, ils ne peuvent que croitre)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO montre_activite (date, pas, kcal_total, kcal_actives, maj) VALUES (%s,%s,%s,%s, now())
            ON CONFLICT (date) DO UPDATE SET
              pas=GREATEST(montre_activite.pas, EXCLUDED.pas),
              kcal_total=GREATEST(montre_activite.kcal_total, EXCLUDED.kcal_total),
              kcal_actives=GREATEST(montre_activite.kcal_actives, EXCLUDED.kcal_actives), maj=now()
        """, (date, pas, kcal_total, kcal_actives))
        conn.commit()


def enregistrer_entrainement(ident, debut=None, sport=None, duree_s=None, kcal=None, distance_m=None, hr_avg=None, hr_max=None):
    _ranger("montre_entrainement", "id", dict(id=str(ident), debut=debut, sport=sport, duree_s=duree_s, kcal=kcal,
            distance_m=distance_m, hr_avg=hr_avg, hr_max=hr_max))


def enregistrer_charge(date, **valeurs):
    """Charge cardio du jour : statut, ratio, charge, strain, tolerance."""
    _ranger("montre_cardio", "date", dict(date=date, **valeurs))


def importer_fichiers_fit(prefixe, telecharger):
    """Telecharge et importe les .fit des seances pas encore traitees (au plus SEANCES_MAX_PAR_SYNCHRO).
    telecharger(identifiant de la marque) -> octets du .fit, ou None si la seance n'a pas de fichier."""
    import sport_fit
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, debut FROM montre_entrainement WHERE id LIKE %s AND fit_statut IS DISTINCT FROM 'fait'
                         AND fit_essais < %s ORDER BY debut DESC NULLS LAST LIMIT %s""",
                    (prefixe + ":%", ESSAIS_MAX, SEANCES_MAX_PAR_SYNCHRO))
        a_faire = cur.fetchall()
    erreurs = 0
    for ident, debut in a_faire:
        fait = False
        if debut:
            marge = datetime.timedelta(seconds=DEJA_PRESENTE_S)
            with connexion() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1 FROM fit_seance WHERE debut BETWEEN %s AND %s LIMIT 1", (debut - marge, debut + marge))
                fait = cur.fetchone() is not None       # deja la par un import manuel ou une autre appli
        if not fait:
            try:
                octets = telecharger(ident.split(":", 1)[1])
                res = sport_fit.importer_octets(ident.replace(":", "-") + ".fit", octets) if octets else None
                fait = bool(res) and res["statut"] in ("ajoutee", "doublon")
                erreurs += bool(res) and not fait
            except Exception as e:
                print("Montre : fichier .fit non recu :", type(e).__name__, str(e)[:120])
                erreurs += 1
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("UPDATE montre_entrainement SET fit_statut=%s, fit_essais=fit_essais+1 WHERE id=%s",
                        ("fait" if fait else "erreur", ident))
            conn.commit()
    return erreurs


# ---------------------------------------------------------------------------
# Synchronisation
# ---------------------------------------------------------------------------
_verrou = threading.Lock()


def _noter(erreur, reussie):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE montre_compte SET derniere_erreur=%s, derniere_synchro=CASE WHEN %s THEN now() "
                    "ELSE derniere_synchro END WHERE id=1", (erreur, reussie))
        conn.commit()


def synchroniser():
    """Une synchro a la fois (bouton, boucle, Navi et recap du matin peuvent la demander ensemble)."""
    if not _verrou.acquire(blocking=False):
        return {"ok": True, "message": "Synchronisation déjà en cours."}
    try:
        compte = _compte()
        if not compte or compte["marque"] not in CONNECTEURS:
            return {"ok": False, "raison": "non connecté"}
        try:
            jeton = _jeton(compte)
        except Exception as e:
            print("Montre : renouvellement du jeton impossible :", type(e).__name__, str(e)[:120])
            _noter("connexion au service de la marque impossible", False)
            return {"ok": False, "raison": "service de la marque injoignable"}
        if not jeton:
            _noter("autorisation expirée : reconnecte la montre", False)
            return {"ok": False, "raison": "autorisation expirée, reconnecte la montre"}
        module = CONNECTEURS[compte["marque"]]
        echecs = module.collecter(jeton)
        reussie = len([e for e in echecs if not e.startswith("fichiers")]) < module.PARTIES
        _noter("pas reçu : " + ", ".join(echecs) if echecs else None, reussie)
        try:
            import sport_fit
            sport_fit.maj_fc_repos_auto()      # FC de repos des reglages Sport, si elle suit les nuits (lot 32)
        except Exception as e:
            print("Sport : FC de repos automatique :", e)
        return {"ok": True, "echecs": echecs} if reussie else {"ok": False, "raison": "aucune donnée reçue", "echecs": echecs}
    finally:
        _verrou.release()


def boucle():
    time.sleep(120)                            # le temps que tout soit pret
    while True:
        try:
            if _compte():
                res = synchroniser()
                acces.noter("systeme:montre", "SYNC", "synchronisation automatique", 200 if res.get("ok") else 500)
        except Exception as e:
            print("Montre : erreur de la boucle :", e)
        time.sleep(SYNCHRO_S)


# ---------------------------------------------------------------------------
# Connexion d'un compte
# ---------------------------------------------------------------------------
# « state » OAuth : valeur aleatoire a usage unique, valable 10 minutes, qui garantit que le retour de la
# marque fait suite a une demande lancee depuis le hub. Elle porte aussi la marque et le secret PKCE.
_demandes = {}                # state -> (expiration, marque, memoire)
_demandes_verrou = threading.Lock()


@router.get("/api/montre/status")
def montre_status():
    c = _compte()
    return {"connecte": bool(c), "marque": c["marque"] if c else None,
            "nom": CONNECTEURS[c["marque"]].NOM if c and c["marque"] in CONNECTEURS else None,
            "derniere_synchro": c["derniere_synchro"].isoformat() if c and c["derniere_synchro"] else None,
            "erreur": c["derniere_erreur"] if c else None,
            "marques": [{"cle": m.CLE, "nom": m.NOM, "configure": m.configure(), "aide": m.AIDE} for m in CONNECTEURS.values()]}


@router.get("/api/montre/connecter")
def montre_connecter(marque: str = ""):
    """Renvoie l'adresse d'autorisation, ou relie tout de suite une marque a cle personnelle."""
    m = CONNECTEURS.get(marque)
    if not m:
        raise HTTPException(400, "Choisis la marque de ta montre.")
    if not m.configure():
        raise HTTPException(400, m.AIDE)
    state = secrets.token_urlsafe(24)
    try:
        url, memoire = m.demarrer(_retour(), state)
        if url is None:
            _enregistrer_jetons(m.CLE, m.conclure(None, _retour(), memoire), nouveau=True)
            threading.Thread(target=synchroniser, daemon=True).start()
            return {"url": None, "connecte": True}
    except Exception as e:
        print("Montre : connexion impossible :", type(e).__name__, str(e)[:200])
        raise HTTPException(502, f"{m.NOM} n'a pas accepté la connexion. Vérifie les réglages et l'accès Internet du serveur.")
    maintenant = time.monotonic()
    with _demandes_verrou:
        for k in [k for k, d in _demandes.items() if d[0] < maintenant]:
            del _demandes[k]
        _demandes[state] = (maintenant + 600, m.CLE, memoire)
    return {"url": url}


@router.get("/api/montre/callback")
def montre_callback(code: str = "", error: str = "", state: str = ""):
    page = lambda titre, msg: HTMLResponse(
        "<body style='font-family:system-ui;background:#161420;color:#ECE8F5;padding:40px;text-align:center'>"
        "<h2>" + titre + "</h2><p style='color:#9A93B0'>" + msg + "</p></body>")
    if error or not code:
        return page("Connexion annulée", "Tu peux fermer cet onglet et réessayer depuis le tableau de bord.")
    with _demandes_verrou:
        demande = _demandes.pop(state, None) if state else None
    if demande is None or demande[0] < time.monotonic():
        return page("Demande expirée ou inconnue",
                    "Relance la connexion depuis le tableau de bord (le lien n'est valable que 10 minutes).")
    m = CONNECTEURS[demande[1]]
    try:
        tok = m.conclure(code, _retour(), demande[2])
    except Exception as e:
        print("Montre : echange du code refuse :", type(e).__name__, str(e)[:200])
        return page("Erreur d'échange du code", "Vérifie les identifiants et l'adresse de retour.")
    if not tok or not tok.get("access_token"):
        return page("Erreur de connexion", m.NOM + " n'a pas renvoyé de jeton.")
    _enregistrer_jetons(m.CLE, tok, nouveau=True)
    threading.Thread(target=synchroniser, daemon=True).start()
    return page("✅ Montre connectée", "Données en cours de synchronisation. Reviens au tableau de bord et rafraîchis la page.")


@router.post("/api/montre/sync")
def montre_sync():
    return synchroniser()


@router.delete("/api/montre")
def montre_deconnecter():
    """Oublie les jetons (les donnees deja recues restent)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM montre_compte WHERE id=1")
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Lecture : nuits, courbes, resume
# ---------------------------------------------------------------------------
def _secondes_depuis(heure, debut):
    """« HH:MM » ou « HH:MM:SS » (heure locale de la montre) -> secondes depuis l'endormissement.

    Calcul modulo 24 h : independant de l'ordre des echantillons et du passage a
    minuit (une nuit dure moins de 24 h). Un echantillon jusqu'a 1 h AVANT le debut
    du sommeil donne un decalage negatif (mesure lancee un peu avant l'endormissement).
    """
    try:
        morceaux = [int(float(x)) for x in str(heure).strip().split(":")]
        h, m = morceaux[0], morceaux[1]
        s = morceaux[2] if len(morceaux) > 2 else 0
    except (TypeError, ValueError, IndexError):
        return None
    if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60):
        return None
    t = h * 3600 + m * 60 + s
    t0 = debut.hour * 3600 + debut.minute * 60 + debut.second
    decalage = (t - t0) % 86400
    if decalage > 86400 - 3600:
        decalage -= 86400
    return decalage


def _courbe(stockes, debut, total_s):
    """[["HH:MM", v], ...] -> [[secondes_depuis_le_debut, v], ...] triee, limitee a la nuit
    (de l'endormissement au reveil : les statistiques portent sur ce qui est affiche)."""
    if not stockes or not debut:
        return []
    if debut.tzinfo is not None:
        debut = debut.astimezone(FUSEAU)
    points = []
    for e in stockes:
        try:
            heure, v = e[0], float(e[1])
        except (TypeError, ValueError, IndexError):
            continue
        sec = _secondes_depuis(heure, debut)
        if sec is None:
            continue
        if sec < 0 or (total_s and sec > total_s):
            continue
        points.append([sec, round(v, 1)])
    points.sort(key=lambda p: p[0])
    return points


def _stats(points):
    vals = [p[1] for p in points]
    if not vals:
        return None
    return {"min": round(min(vals), 1), "max": round(max(vals), 1),
            "moy": round(sum(vals) / len(vals), 1), "nb": len(vals)}


# Colonnes lues pour une nuit (ordre utilise par _nuit_payload).
_SELECT_NUIT = """SELECT s.date, s.debut, s.fin, s.duree_s, s.score, s.deep_s, s.light_s, s.rem_s, s.wake_s,
                         s.efficiency, s.hypnogram, r.rmssd_ms, r.rri_ms, r.resp_interval_ms,
                         s.fc_samples, r.hr_avg, r.hrv_samples, r.resp_samples
                  FROM montre_sommeil s LEFT JOIN montre_recharge r ON r.date = s.date """


def _nuit_payload(n):
    # FC nocturne : moyenne mesuree par la montre si disponible, sinon deduite de l'intervalle R-R moyen.
    if n[15]:
        fc = round(float(n[15]))
    else:
        fc = round(60000 / float(n[12])) if n[12] else None
    fr = round(60000 / float(n[13]), 1) if n[13] else None
    total = int((n[2] - n[1]).total_seconds()) if (n[1] and n[2]) else None
    courbes = {"fc": _courbe(n[14], n[1], total), "hrv": _courbe(n[16], n[1], total),
               "resp": _courbe(n[17], n[1], total)}
    return {
        "date": n[0].isoformat(), "debut": n[1].isoformat() if n[1] else None,
        "fin": n[2].isoformat() if n[2] else None, "duree_s": n[3],
        "score": _f(n[4]), "deep_s": n[5], "light_s": n[6], "rem_s": n[7], "wake_s": n[8],
        "efficiency": _f(n[9]), "hypnogram": n[10] or [],
        "hrv_ms": _f(n[11]), "fc_nocturne": fc, "freq_resp": fr,
        "courbes": courbes, "stats": {k: _stats(v) for k, v in courbes.items()},
    }


@router.get("/api/montre/cardio")
def montre_cardio():
    """Dernier etat de charge cardio connu (pour le badge du dashboard)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT date, statut, ratio, charge, strain, tolerance
            FROM montre_cardio ORDER BY date DESC LIMIT 1
        """)
        row = cur.fetchone()
    if not row:
        return {"disponible": False}
    return {"disponible": True, "date": row[0].isoformat(), "statut": row[1],
            "ratio": row[2], "charge": row[3], "strain": row[4], "tolerance": row[5]}


@router.get("/api/montre/resume")
def montre_resume():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(_SELECT_NUIT + "ORDER BY s.date DESC LIMIT 1")
        n = cur.fetchone()
        derniere_nuit = _nuit_payload(n) if n else None
        cur.execute("""SELECT date, duree_s, score, deep_s, light_s, rem_s, wake_s
                       FROM montre_sommeil ORDER BY date DESC LIMIT 7""")
        sem = [{"date": r[0].isoformat(), "duree_s": r[1], "score": _f(r[2]),
                "deep_s": r[3], "light_s": r[4], "rem_s": r[5], "wake_s": r[6]}
               for r in cur.fetchall()][::-1]
        cur.execute("SELECT date, pas FROM montre_activite ORDER BY date DESC LIMIT 7")
        act = [{"date": r[0].isoformat(), "pas": r[1]} for r in cur.fetchall()]
        pas_jour = act[0]["pas"] if act else None
        pas_semaine = act[::-1]
        cur.execute("""
            SELECT id, debut, sport, duree_s, kcal, charge_cardio, charge_muscle, hr_avg, hr_max
            FROM montre_entrainement
            WHERE debut >= now() - interval '8 days'
            ORDER BY debut DESC
        """)
        seances = [{"id": r[0], "debut": r[1].isoformat() if r[1] else None, "sport": r[2],
                    "duree_s": r[3], "kcal": _f(r[4]), "charge_cardio": _f(r[5]), "charge_muscle": _f(r[6]),
                    "hr_avg": r[7], "hr_max": r[8]}
                   for r in cur.fetchall()]
    tot_cardio = sum(s["charge_cardio"] or 0 for s in seances)
    tot_muscle = sum(s["charge_muscle"] or 0 for s in seances)
    tot_kcal = sum(s["kcal"] or 0 for s in seances)
    hrs = [s["hr_avg"] for s in seances if s["hr_avg"]]
    hr_moyen = round(sum(hrs) / len(hrs)) if hrs else None
    return {
        "derniere_nuit": derniere_nuit,
        "sommeil_semaine": sem,
        "pas_jour": pas_jour, "pas_semaine": pas_semaine,
        "entrainements": {"charge_cardio": round(tot_cardio), "charge_muscle": round(tot_muscle),
                          "kcal_total": round(tot_kcal), "hr_moyen": hr_moyen,
                          "nb_seances": len(seances), "seances": seances},
    }


@router.get("/api/montre/nuit")
def montre_nuit(date: str = None):
    with connexion() as conn, conn.cursor() as cur:
        if date:
            cur.execute(_SELECT_NUIT + "WHERE s.date = %s", (date,))
        else:
            cur.execute(_SELECT_NUIT + "ORDER BY s.date DESC LIMIT 1")
        n = cur.fetchone()
        nuit = _nuit_payload(n) if n else None
        prec = suiv = None
        if nuit:
            cur.execute("SELECT max(date) FROM montre_sommeil WHERE date < %s", (nuit["date"],))
            r = cur.fetchone(); prec = r[0].isoformat() if r and r[0] else None
            cur.execute("SELECT min(date) FROM montre_sommeil WHERE date > %s", (nuit["date"],))
            r = cur.fetchone(); suiv = r[0].isoformat() if r and r[0] else None
    return {"nuit": nuit, "date_precedente": prec, "date_suivante": suiv}
