"""rappels.py — Rappels du quotidien envoyes sur le telephone (notifications.py).

Rappels (chacun peut etre coupe dans Reglages & acces) :
  - Coucher  : X minutes avant l'heure de coucher. Le message s'adapte a la
               nuit precedente (montre) : nuit courte ou mauvaise recuperation
               -> conseil de se coucher un peu plus tot.
  - Eau      : quelques rappels repartis dans la journee (hors plage de
               sommeil). Un rappel est saute si le compteur de verres du hub
               montre que tu es deja dans les temps.
  - Sport    : un rappel pour boire apres une seance (montre ou fichier .fit).
  - Agenda   : X minutes avant un evenement avec heure ; le matin pour un
               evenement sur la journee entiere.

Les rappels partent sur un sujet SEPARE des alertes (« rappels » par
defaut), en priorite basse : dans l'appli, on peut leur donner un son
discret ou les couper un soir sans toucher aux alertes importantes.
Chaque rappel a une cle stable (table rappel_envoye) : jamais deux fois.
"""
import datetime
import json
import threading
import time

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import agenda
import alertes
import silences

router = APIRouter()

DEFAUTS = {
    "sujet": "rappels",
    "lever": "07:45", "coucher": "22:00",
    "coucher_actif": True, "coucher_avance_min": 30, "coucher_adaptatif": True,
    "eau_actif": True, "eau_nb": 4, "eau_objectif_verres": 8, "eau_apres_sport": True,
    "agenda_actif": True, "agenda_avance_min": 60, "agenda_journee_heure": "08:00",
}
NUIT_COURTE_S = 7 * 3600          # en dessous : nuit jugee courte
FENETRE_MIN = 15                  # un rappel peut partir jusqu'a 15 min apres son heure (redemarrage...)
CLE_REGLAGE = "rappels"


# ---------------------------------------------------------------------------
# Reglages
# ---------------------------------------------------------------------------
def _heure(v, defaut):
    try:
        h, m = str(v).strip().split(":")[:2]
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}"
    except (ValueError, AttributeError):
        pass
    return defaut


def _entier(v, defaut, mini, maxi):
    try:
        return max(mini, min(maxi, int(float(v))))
    except (TypeError, ValueError):
        return defaut


def _nettoyer(brut):
    r = dict(DEFAUTS)
    brut = brut if isinstance(brut, dict) else {}
    for k in ("coucher_actif", "coucher_adaptatif", "eau_actif", "eau_apres_sport", "agenda_actif"):
        if k in brut:
            r[k] = bool(brut[k])
    for k in ("lever", "coucher", "agenda_journee_heure"):
        if k in brut:
            r[k] = _heure(brut[k], DEFAUTS[k])
    if "coucher_avance_min" in brut:
        r["coucher_avance_min"] = _entier(brut["coucher_avance_min"], 30, 0, 180)
    if "eau_nb" in brut:
        r["eau_nb"] = _entier(brut["eau_nb"], 4, 1, 12)
    if "eau_objectif_verres" in brut:
        r["eau_objectif_verres"] = _entier(brut["eau_objectif_verres"], 8, 1, 30)
    if "agenda_avance_min" in brut:
        r["agenda_avance_min"] = _entier(brut["agenda_avance_min"], 60, 0, 1440)
    if "sujet" in brut:
        s = "".join(c for c in str(brut["sujet"]).strip() if c.isalnum() or c in "-_")[:64]
        r["sujet"] = s or DEFAUTS["sujet"]
    return r


def lire_reglages(cur=None):
    def _lire(c):
        c.execute("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
        row = c.fetchone()
        try:
            return _nettoyer(json.loads(row[0]) if row and row[0] else {})
        except ValueError:
            return dict(DEFAUTS)
    if cur is not None:
        return _lire(cur)
    with connexion() as conn, conn.cursor() as c:
        return _lire(c)


def _hm(texte, jour):
    h, m = map(int, texte.split(":"))
    return datetime.datetime.combine(jour, datetime.time(h, m))


def _en_plage_sommeil(r, maintenant):
    """Vrai entre l'heure de coucher et l'heure de lever (plage silencieuse)."""
    t = maintenant.strftime("%H:%M")
    if r["coucher"] > r["lever"]:          # cas normal : 22:00 -> 07:45
        return t >= r["coucher"] or t < r["lever"]
    return r["lever"] > t >= r["coucher"]  # coucher apres minuit


def heures_eau(r, jour):
    """Heures des rappels d'eau : de lever + 1 h 15 a coucher - 2 h, reparties uniformement."""
    debut = _hm(r["lever"], jour) + datetime.timedelta(minutes=75)
    fin = _hm(r["coucher"], jour) - datetime.timedelta(hours=2)
    if fin <= debut:
        fin = debut + datetime.timedelta(hours=8)
    n = r["eau_nb"]
    if n == 1:
        return [debut + (fin - debut) / 2]
    pas = (fin - debut) / (n - 1)
    return [(debut + pas * i).replace(second=0, microsecond=0) for i in range(n)]


# ---------------------------------------------------------------------------
# Compteur d'eau
# ---------------------------------------------------------------------------
def _verres(cur, jour):
    cur.execute("SELECT verres FROM eau_jour WHERE date=%s", (jour,))
    row = cur.fetchone()
    return row[0] if row else 0


def eau_du_jour(cur=None):
    def _f(c):
        r = lire_reglages(c)
        return {"date": datetime.date.today().isoformat(), "verres": _verres(c, datetime.date.today()),
                "objectif": r["eau_objectif_verres"]}
    if cur is not None:
        return _f(cur)
    with connexion() as conn, conn.cursor() as c:
        return _f(c)


# ---------------------------------------------------------------------------
# Calcul des rappels dus
# ---------------------------------------------------------------------------
def _derniere_nuit(cur):
    cur.execute("""
        SELECT s.date, s.duree_s, s.score, r.recovery_indicator
        FROM montre_sommeil s LEFT JOIN montre_recharge r ON r.date = s.date
        WHERE s.date >= current_date - 1 ORDER BY s.date DESC LIMIT 1
    """)
    return cur.fetchone()


def _texte_duree(s):
    return f"{s // 3600} h {s % 3600 // 60:02d}"


def message_coucher(cur, r):
    """(titre, message) du rappel de coucher, adapte a la nuit precedente."""
    titre = f"Coucher à {r['coucher'].replace(':', ' h ')}"
    base = "Écrans de côté, lumière douce : c'est le moment de décrocher."
    if not r["coucher_adaptatif"]:
        return titre, base
    nuit = _derniere_nuit(cur)
    if not nuit:
        return titre, base
    _, duree_s, score, recup = nuit
    courte = duree_s is not None and duree_s < NUIT_COURTE_S
    recup_basse = recup is not None and 1 <= float(recup) <= 2   # Nightly Recharge : 1 (très bas) à 6
    if courte or recup_basse:
        plus_tot = (_hm(r["coucher"], datetime.date.today()) - datetime.timedelta(minutes=15)).strftime("%H h %M")
        raison = (f"nuit dernière courte ({_texte_duree(duree_s)})" if courte
                  else "récupération de la nuit dernière faible")
        return titre, f"{raison[:1].upper()}{raison[1:]} : ce soir, vise plutôt {plus_tot}. {base}"
    if score is not None:
        return titre, f"Nuit dernière : {_texte_duree(duree_s)}, score {float(score):.0f}/100. {base}"
    return titre, base


def rappels_du_jour(cur, maintenant=None):
    """Rappels prevus aujourd'hui : [{cle, quand (datetime), type, titre, message, niveau}].
    Sert a l'envoi ET a l'affichage dans le hub."""
    maintenant = maintenant or datetime.datetime.now()
    jour = maintenant.date()
    r = lire_reglages(cur)
    out = []
    if r["coucher_actif"]:
        quand = _hm(r["coucher"], jour) - datetime.timedelta(minutes=r["coucher_avance_min"])
        titre, msg = message_coucher(cur, r)
        out.append({"cle": f"coucher:{jour}", "quand": quand, "type": "coucher", "titre": titre,
                    "message": msg, "niveau": "normal", "tags": ["zzz"]})
    if r["eau_actif"]:
        verres, n, obj = _verres(cur, jour), r["eau_nb"], r["eau_objectif_verres"]
        for i, quand in enumerate(heures_eau(r, jour)):
            attendu = round(obj * (i + 1) / n)
            out.append({"cle": f"eau:{jour}:{i}", "quand": quand, "type": "eau",
                        "titre": "Un verre d'eau ?",
                        "message": f"{verres} verre(s) sur {obj} aujourd'hui (objectif à cette heure : {attendu}).",
                        "niveau": "discret", "tags": ["droplet"], "saute": verres >= attendu})
    if r["agenda_actif"]:
        cur_evts = agenda.agenda_prochains(limite=50)
        cache_silence = {}
        for e in cur_evts:
            if e["jour"] != jour.isoformat() or (e.get("jour_index") or 1) != 1:
                continue
            if e.get("rappels") is False:      # calendrier dont les rappels sont coupes
                continue
            # Lot 32 : jours sans rappels, conges, periodes de silence (silences.py) : le rappel
            # reste affiche dans le hub mais ne part pas sur le telephone.
            silence = silences.raison_silence(cur, e.get("calendrier_id"), jour, cache_silence)
            if e["heure"]:
                debut = _hm(e["heure"], jour)
                quand = debut - datetime.timedelta(minutes=r["agenda_avance_min"])
                avance = r["agenda_avance_min"]
                delai = (f"dans {avance // 60} h{avance % 60:02d}" if avance >= 60 and avance % 60
                         else f"dans {avance // 60} h" if avance >= 60 else f"dans {avance} min")
                msg = f"{e['heure'].replace(':', ' h ')} — {delai}" + (f" · {e['lieu']}" if e.get("lieu") else "")
            else:
                quand = _hm(r["agenda_journee_heure"], jour)
                msg = "Aujourd'hui" + (f" · {e['lieu']}" if e.get("lieu") else "")
            rappel = {"cle": f"agenda:{e['id']}:{jour}", "quand": quand, "type": "agenda",
                      "titre": e["titre"], "message": msg, "niveau": "attention", "tags": ["date"]}
            if silence:
                rappel.update({"saute": True, "silence": silence})
            out.append(rappel)
    out.sort(key=lambda x: x["quand"])
    return out, r


def _seances_recentes(cur):
    """Seances terminees depuis moins de 2 h (montre ou .fit) : [(cle, libelle)]."""
    res = {}
    cur.execute("SELECT to_regclass('fit_seance')")
    if cur.fetchone()[0]:
        cur.execute("""
            SELECT debut, sport, COALESCE((resume->>'duree_totale_s')::numeric, (resume->>'duree_mouvement_s')::numeric, 0)
            FROM fit_seance WHERE debut > now() - interval '8 hours'
        """)
        for debut, sport, duree in cur.fetchall():
            fin = debut + datetime.timedelta(seconds=float(duree or 0))
            if fin > datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2):
                res[debut.strftime("%Y%m%d%H") + str(debut.minute // 20)] = sport
    cur.execute("SELECT debut, sport, duree_s FROM montre_entrainement WHERE debut > now() - interval '8 hours'")
    for debut, sport, duree in cur.fetchall():
        if not debut:
            continue
        fin = debut + datetime.timedelta(seconds=duree or 0)
        if fin > datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2):
            res.setdefault(debut.strftime("%Y%m%d%H") + str(debut.minute // 20), sport)
    return list(res.items())


# ---------------------------------------------------------------------------
# Envoi
# ---------------------------------------------------------------------------
_verrou = threading.Lock()


def _deja(cur, cle):
    cur.execute("SELECT 1 FROM rappel_envoye WHERE cle=%s", (cle,))
    return cur.fetchone() is not None


def _marquer(cle):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO rappel_envoye (cle) VALUES (%s) ON CONFLICT DO NOTHING", (cle,))
        conn.commit()


def verifier(maintenant=None):
    """Envoie les rappels dont l'heure est arrivee (une seule fois chacun). Renvoie la liste des cles envoyees."""
    maintenant = maintenant or datetime.datetime.now()
    envoyes = []
    with _verrou:
        a_envoyer = []
        with connexion() as conn, conn.cursor() as cur:
            prevus, r = rappels_du_jour(cur, maintenant)
            silence = _en_plage_sommeil(r, maintenant)
            for p in prevus:
                if not (p["quand"] <= maintenant < p["quand"] + datetime.timedelta(minutes=FENETRE_MIN)):
                    continue
                if _deja(cur, p["cle"]):
                    continue
                if (p["type"] == "eau" and (silence or p.get("saute"))) or (p["type"] == "agenda" and p.get("saute")):
                    a_envoyer.append((p, False))      # marque comme traite, sans notification
                    continue
                a_envoyer.append((p, True))
            if r["eau_actif"] and r["eau_apres_sport"] and not silence:
                for cle, sport in _seances_recentes(cur):
                    cle = f"sport:{cle}"
                    if not _deja(cur, cle):
                        a_envoyer.append(({"cle": cle, "titre": "Après la séance : on s'hydrate",
                                           "message": "Bois un ou deux verres d'eau dans l'heure qui suit.",
                                           "niveau": "discret", "tags": ["droplet"]}, True))
        for p, notifier in a_envoyer:
            if notifier:
                ok, info = alertes.notifier(p["titre"], p["message"], p["niveau"], tags=p.get("tags"), sujet=r["sujet"])
                if not ok:
                    print("Rappels : envoi impossible :", p["cle"], info)
                    continue          # sera retente a la minute suivante (dans la fenetre de 15 min)
                envoyes.append(p["cle"])
            _marquer(p["cle"])
    return envoyes


def purger():
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM rappel_envoye WHERE envoye_le < now() - interval '60 days'")
            conn.commit()
    except Exception as e:
        print("Rappels : purge impossible :", e)


def boucle():
    """Tache de fond : verification chaque minute (au debut de la minute)."""
    time.sleep(20)
    while True:
        try:
            verifier()
        except Exception as e:
            print("Rappels : verification impossible :", e)
        time.sleep(60 - datetime.datetime.now().second % 60 + 1)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
def _etat():
    maintenant = datetime.datetime.now()
    with connexion() as conn, conn.cursor() as cur:
        prevus, r = rappels_du_jour(cur, maintenant)
        cles = [p["cle"] for p in prevus]
        cur.execute("SELECT cle FROM rappel_envoye WHERE cle = ANY(%s)", (cles,))
        faits = {x[0] for x in cur.fetchall()}
        eau = eau_du_jour(cur)
    return {"reglages": r, "envoi_possible": alertes.envoi_possible(), "eau": eau,
            "aujourd_hui": [{"heure": p["quand"].strftime("%H:%M"), "type": p["type"], "titre": p["titre"],
                             "message": p["message"],
                             "etat": ("coupé : " + p["silence"] if p.get("silence") else
                                      "envoyé" if p["cle"] in faits else
                                      "inutile" if p.get("saute") and p["quand"] > maintenant else
                                      "passé" if p["quand"] + datetime.timedelta(minutes=FENETRE_MIN) < maintenant
                                      else "à venir")}
                            for p in prevus]}


@router.get("/api/rappels")
def rappels_etat():
    return _etat()


@router.put("/api/rappels")
def rappels_regler(payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        actuels = lire_reglages(cur)
        actuels.update({k: v for k, v in payload.items() if k in DEFAUTS})
        propres = _nettoyer(actuels)
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) "
                    "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_REGLAGE, json.dumps(propres)))
        conn.commit()
    return _etat()


@router.post("/api/rappels/test")
def rappels_test():
    r = lire_reglages()
    ok, info = alertes.notifier("Test des rappels", "Les rappels du quotidien arrivent bien sur ce sujet.",
                                "normal", tags=["alarm_clock"], sujet=r["sujet"])
    if not ok:
        raise HTTPException(502, f"Envoi impossible sur le sujet « {r['sujet']} » : {info}")
    return {"ok": True, "sujet": r["sujet"], "info": info}


@router.get("/api/eau")
def eau_lire():
    return eau_du_jour()


@router.post("/api/eau")
def eau_ajouter(payload: dict = Body(default={})):
    try:
        delta = int(payload.get("delta", 1))
    except (TypeError, ValueError):
        raise HTTPException(400, "delta invalide")
    delta = max(-5, min(5, delta))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO eau_jour (date, verres) VALUES (current_date, GREATEST(0, %s))
            ON CONFLICT (date) DO UPDATE SET verres = GREATEST(0, eau_jour.verres + %s), maj_le = now()
        """, (delta, delta))
        conn.commit()
        return eau_du_jour(cur)
