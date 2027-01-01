"""recap.py — Récap du matin : le hub prépare l'essentiel de la journée et l'envoie sur le téléphone.

Chaque jour à l'heure réglée (07:45 par défaut, au plus 3 h de retard après un redémarrage),
une seule fois par jour :
  1. synchro de la montre si la dernière date de plus d'une heure (pour avoir la nuit) ;
  2. le CODE rédige le récap (en français) : nuit, feu du matin et séances prévues (lot 26), agenda du
     jour, contacts à relancer, demandes de Navi à échéance, propositions en attente, frigo, menu du jour,
     courses, alertes, veille tech ;
  3. si le PC de jeu répond, Navi y ajoute un court commentaire (en anglais) ; sinon le récap
     part sans lui — il ne dépend jamais d'Ollama ;
  4. le récap est écrit dans Navi/Journal/Journal - AAAA-MM-JJ.md (section « Récap du matin »)
     et envoyé au téléphone sur le sujet des rappels.

Routes (sous /api/navi : réservées à ta session, interdites aux jetons d'API) :
  GET  /api/navi/recap           réglages, dernier envoi et aperçu du récap (sans l'envoyer)
  PUT  /api/navi/recap           réglages {actif, heure, commentaire}
  POST /api/navi/recap/envoyer   envoyer maintenant (test), même si celui du jour est déjà parti
"""
import datetime
import json
import threading
import time

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import acces
import alertes
import navi
import navi_tout
import navi_pause
import rappels

router = APIRouter()

CLE_REGLAGE = "navi_recap"
DEFAUTS = {"actif": True, "heure": "07:45", "commentaire": True}
RETARD_MAX = datetime.timedelta(hours=3)
DELAI_COMMENTAIRE_S = 240
_verrou = threading.Lock()


# ---------------------------------------------------------------------------
# Réglages
# ---------------------------------------------------------------------------
def lire_reglages(cur=None):
    def _lire(c):
        c.execute("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
        row = c.fetchone()
        try:
            brut = json.loads(row[0]) if row and row[0] else {}
        except ValueError:
            brut = {}
        r = dict(DEFAUTS)
        for k in ("actif", "commentaire"):
            if k in brut:
                r[k] = bool(brut[k])
        r["heure"] = rappels._heure(brut.get("heure"), DEFAUTS["heure"])
        return r
    if cur is not None:
        return _lire(cur)
    with connexion() as conn, conn.cursor() as c:
        return _lire(c)


# ---------------------------------------------------------------------------
# Rédaction (par le code)
# ---------------------------------------------------------------------------
def _partie(lignes, titre, fonction):
    try:
        contenu = fonction()
    except Exception as e:
        print("Récap :", titre, e)
        contenu = [f"(indisponible : {str(e)[:120]})"]
    if contenu:
        lignes.append((titre, contenu))


def _nuit(jour):
    r = navi._requete("""SELECT s.duree_s, s.score, s.debut, s.fin, r.rmssd_ms, r.recovery_indicator, r.ans_status
                         FROM montre_sommeil s LEFT JOIN montre_recharge r ON r.date = s.date
                         WHERE s.date = %s""", (jour,))
    if not r:
        return ["Nuit pas encore synchronisée (montre → appli de la marque → hub). Elle apparaîtra dans le hub plus tard."]
    duree, score, debut, fin, hrv, statut, ans = r[0]
    moy = navi._requete("SELECT avg(duree_s) FROM montre_sommeil WHERE date >= %s AND date < %s AND duree_s > 0",
                        (jour - datetime.timedelta(days=7), jour))[0][0]
    ligne = f"{navi._hm(duree)}"
    if moy:
        ecart = int(round((duree - float(moy)) / 60)) if duree else 0
        ligne += f" ({'+' if ecart >= 0 else '−'}{abs(ecart)} min par rapport à ta moyenne des 7 nuits d'avant)"
    if score:
        ligne += f" · score {float(score):.0f}/100"
    out = [ligne, f"Coucher {navi._heure(debut)} → lever {navi._heure(fin)}"]
    if debut and 6 <= debut.astimezone(navi.FUSEAU).hour < 18:
        out.append("⚠ Horaire anormal pour une nuit (sieste, montre posée ou erreur de la montre) : à vérifier.")
    rec = []
    if hrv is not None:
        rec.append(f"HRV {float(hrv):.0f} ms")
    if statut is not None:
        rec.append(f"recharge {float(statut):.0f}/6")
    if ans is not None:
        rec.append(f"ANS {float(ans):+.1f}")
    if rec:
        out.append("Récupération : " + " · ".join(rec))
    return out


def voyants_nuit(jour):
    """2 voyants mesurés par le hub (VFC et FC de la nuit, comparées aux 7 nuits d'avant, mêmes seuils que
    les signaux de Navi) -> (nombre de rouges, [textes]) ; aucun texte si la nuit manque."""
    r = navi._requete("SELECT rmssd_ms, hr_avg, rri_ms FROM montre_recharge WHERE date = %s", (jour,))
    rouges, voyants = 0, []
    if r:
        hrv, fc = r[0][0], navi._fc_nuit(r[0][1], r[0][2])
        avant = navi._requete("SELECT rmssd_ms, hr_avg, rri_ms FROM montre_recharge WHERE date >= %s AND date < %s",
                              (jour - datetime.timedelta(days=7), jour))
        moy_hrv = navi._moyenne(x[0] for x in avant)
        moy_fc = navi._moyenne(navi._fc_nuit(x[1], x[2]) for x in avant)
        if hrv is not None and moy_hrv:
            ecart = (float(hrv) - moy_hrv) / moy_hrv * 100
            rouge = ecart <= -navi.SEUIL_HRV_PCT
            rouges += rouge
            voyants.append(f"VFC {'🔴' if rouge else '🟢'} {float(hrv):.0f} ms ({ecart:+.0f} % par rapport aux 7 nuits d'avant)")
        if fc is not None and moy_fc is not None:
            ecart = fc - moy_fc
            rouge = ecart >= navi.SEUIL_FC_BPM
            rouges += rouge
            voyants.append(f"FC de la nuit {'🔴' if rouge else '🟢'} {fc} bpm ({ecart:+.0f} bpm)")
    return rouges, voyants


def _feu(jour):
    """Feu du matin du plan d'entraînement. Le 3e voyant, le ressenti au réveil, reste à l'utilisateur."""
    out = []
    rouges, voyants = voyants_nuit(jour)
    if voyants:
        out.append(" · ".join(voyants))
        out.append(f"{rouges} voyant(s) rouge(s) sur les 2 mesurés ; le 3e, ton ressenti au réveil, c'est toi qui l'ajoutes. "
                   "Plan : 0 rouge = pousser un peu si jour qualité · 1 = séance prévue sans rien ajouter · "
                   "2 = journée légère · 3 = repos. Jambes lourdes = repos, même au vert.")
    import debrief
    prevues = debrief.consignes_du_jour(jour)
    out += [f"Prévu : {p}" for p in prevues]
    return out


def _agenda(jour):
    import agenda
    evs = [e for e in agenda.agenda_prochains(limite=60) if e["jour"] == jour.isoformat()]
    return [(e["heure"] or "journée") + f" · {e['titre']}" + (f" · {e['lieu']}" if e.get("lieu") else "")
            + (f" ({e['calendrier']})" if e.get("calendrier") else "") for e in evs] or ["Rien à l'agenda aujourd'hui."]


def _contacts():
    return navi._outil_contacts({}).get("a_relancer") or []


def _demandes(jour):
    out = []
    for chemin, contenu in navi._requete("""SELECT chemin, contenu FROM obsidian_note
                                            WHERE chemin LIKE 'Navi/Demandes/Demande - %%' ORDER BY chemin"""):
        e = navi._entete_simple(contenu)
        statut = (e.get("statut") or "").lower()
        if statut.startswith("termin"):
            continue
        ech = (e.get("echeance") or "")[:10]
        titre = chemin.rsplit("/", 1)[-1][:-3].replace("Demande - ", "")
        if ech and ech <= (jour + datetime.timedelta(days=1)).isoformat():
            out.append(f"{titre} — échéance {ech} ({statut or 'ouverte'})")
        elif statut == "en attente":
            out.append(f"{titre} — en attente")
    return out


def _propositions():
    return [f"n°{i} · {r}" for i, r in navi._requete(
        "SELECT id, resume FROM proposition WHERE statut='en_attente' ORDER BY cree_le LIMIT 8")]


def _frigo(jour):
    out = []
    for nom, d in navi._requete("""SELECT nom, date_peremption FROM stock WHERE date_peremption IS NOT NULL
                                   AND date_peremption <= %s ORDER BY date_peremption""",
                                (jour + datetime.timedelta(days=1),)):
        out.append(f"{nom} — " + ("périmé" if d < jour else "aujourd'hui" if d == jour else "demain"))
    return out


def _menu(jour):
    import menu
    return [f"{x['libelle']} : {x['nom']}" for x in menu.du_jour(jour)]


def _courses():
    n = navi._requete("SELECT count(*) FROM courses_article WHERE NOT coche")[0][0]
    return [f"{n} article(s) sur la liste."] if n else []


def _alertes():
    return [f"{'🔴' if a['niveau'] == 'urgent' else '🟠'} {a['titre']}" for a in alertes._actives()["alertes"]
            if a["niveau"] in ("urgent", "attention") and not a["module"] == "ia"]


def _mails():
    import mails
    return mails.lignes_recap()


def _messages():
    import messages
    return messages.lignes_recap()


def _veille(jour):
    import veille
    return veille.lignes_recap(jour)


def rediger(jour=None):
    """-> (titre, texte) du récap, calculés par le code."""
    jour = jour or datetime.datetime.now(navi.FUSEAU).date()
    parties = []
    _partie(parties, "🌙 Nuit", lambda: _nuit(jour))
    _partie(parties, "🚦 Feu du matin et séances", lambda: _feu(jour))
    _partie(parties, "📅 Aujourd'hui", lambda: _agenda(jour))
    _partie(parties, "👥 À relancer", _contacts)
    _partie(parties, "📌 Demandes", lambda: _demandes(jour))
    _partie(parties, "📝 Propositions de Navi en attente", _propositions)
    _partie(parties, "✉ Mails", _mails)
    _partie(parties, "💬 Messages", _messages)
    _partie(parties, "🧊 Frigo", lambda: _frigo(jour))
    _partie(parties, "🍽 Menu", lambda: _menu(jour))
    _partie(parties, "🛒 Courses", _courses)
    _partie(parties, "⚠ Alertes", _alertes)
    _partie(parties, "📰 Veille", lambda: _veille(jour))
    texte = "\n\n".join(t + "\n" + "\n".join("- " + l for l in contenu) for t, contenu in parties)
    titre = "Récap du " + navi._date_longue(jour)
    return titre, texte


# ---------------------------------------------------------------------------
# Commentaire de Navi (facultatif, jamais bloquant)
# ---------------------------------------------------------------------------
CONSIGNE = ("You are Navi, the user's personal assistant. Below is his morning recap, computed by his hub (in French). "
            "Write 2 or 3 short sentences IN ENGLISH: what stands out for today, based ONLY on these lines. "
            "No generic advice, no feelings attributed to him, no numbers that are not in the recap, no greeting "
            "formula, no list.")


def commentaire(texte, consigne=CONSIGNE):
    """Commentaire court de Navi, ou None (PC de jeu éteint, Navi occupée, erreur)."""
    try:
        reg = navi_tout.pret()
    except Exception as e:
        print("Récap : Navi injoignable, récap sans commentaire :", str(e)[:120])
        return None
    if not navi_tout.prendre(reg, 60):
        print("Récap : Navi occupée, récap sans commentaire")
        return None
    try:
        corps = {"model": reg["modele"], "stream": False, "keep_alive": navi.GARDER_EN_MEMOIRE,
                 "options": {"num_ctx": 4096},
                 "messages": [{"role": "system", "content": consigne}, {"role": "user", "content": texte}]}
        rep = navi_tout.demander(reg, corps, DELAI_COMMENTAIRE_S).strip()
        return " ".join(rep.split())[:600] or None
    except Exception as e:
        print("Récap : commentaire impossible :", str(e)[:200])
        return None
    finally:
        navi_tout.rendre(reg)


# ---------------------------------------------------------------------------
# Envoi
# ---------------------------------------------------------------------------
def _synchro_montre():
    try:
        import montre
        r = navi._requete("SELECT derniere_synchro FROM montre_compte WHERE id=1")
        der = r[0][0] if r else None
        if der is None or der < datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=60):
            montre.synchroniser()
    except Exception as e:
        print("Récap : synchro de la montre impossible :", str(e)[:120])


def _ecrire_journal(jour, texte):
    rel = f"{navi.DOSSIER_JOURNAL}/Journal - {jour.isoformat()}.md"
    _, rel, actuel, _ = navi._lire_note_coffre(rel)
    if actuel is None:
        actuel = (f"---\ntype: navi\ndomaine: journal\ndate: {jour.isoformat()}\ntags: [navi, journal]\n---\n\n"
                  f"# Journal — {navi._date_longue(jour)}\n\n## Récap du matin\n\n## Actions de Navi\n")
    lignes = actuel.rstrip("\n").split("\n")
    debut = next((i for i, l in enumerate(lignes) if l.strip().lower() == "## récap du matin"), None)
    bloc = [f"*Envoyé à {datetime.datetime.now(navi.FUSEAU).strftime('%H:%M')}*", ""] + texte.split("\n")
    if debut is None:
        nouveau = "\n".join(lignes) + "\n\n## Récap du matin\n" + "\n".join(bloc) + "\n"
    else:
        fin = next((i for i in range(debut + 1, len(lignes)) if lignes[i].startswith("## ")), len(lignes))
        lignes[debut + 1:fin] = bloc + [""]
        nouveau = "\n".join(lignes) + "\n"
    navi._ecrire_note_directe(rel, nouveau)
    return rel


def envoyer(forcer=False):
    """Prépare, écrit dans le journal et envoie le récap du jour. -> dict (résultat)."""
    if not _verrou.acquire(blocking=False):
        return {"ok": False, "info": "récap déjà en cours de préparation"}
    try:
        jour = datetime.datetime.now(navi.FUSEAU).date()
        reg = lire_reglages()
        _synchro_montre()
        titre, texte = rediger(jour)
        note = commentaire(texte) if reg["commentaire"] else None
        complet = (f"✦ Navi : {note}\n\n" if note else "") + texte
        chemin = _ecrire_journal(jour, complet)
        ok, info = alertes.notifier(titre, complet[:3500], "normal", tags=["sunrise"],
                                    sujet=rappels.lire_reglages()["sujet"])
        acces.noter("navi", "RECAP", "/navi/recap", 200 if ok else 502, None)
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                        ("navi_recap_dernier", json.dumps({"date": jour.isoformat(), "heure": datetime.datetime.now(
                            navi.FUSEAU).strftime("%H:%M"), "notifie": ok, "info": str(info)[:200],
                            "commentaire": bool(note), "force": forcer})))
            conn.commit()
        return {"ok": ok, "info": info, "journal": chemin, "commentaire": note, "titre": titre, "texte": complet}
    finally:
        _verrou.release()


def verifier(maintenant=None):
    maintenant = maintenant or datetime.datetime.now(navi.FUSEAU).replace(tzinfo=None)
    reg = lire_reglages()
    if not reg["actif"] or navi_pause.en_pause():
        return None
    prevu = rappels._hm(reg["heure"], maintenant.date())
    if not (prevu <= maintenant < prevu + RETARD_MAX):
        return None
    cle = f"recap:{maintenant.date().isoformat()}"
    with connexion() as conn, conn.cursor() as cur:
        if rappels._deja(cur, cle):
            return None
    rappels._marquer(cle)     # une seule tentative par jour, même si l'envoi échoue : le récap reste dans le journal
    return envoyer()


def boucle():
    time.sleep(45)
    while True:
        try:
            verifier()
        except Exception as e:
            print("Récap : vérification impossible :", e)
        time.sleep(60 - datetime.datetime.now().second % 60 + 2)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _dernier():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle='navi_recap_dernier'")
    try:
        return json.loads(r[0][0]) if r else None
    except ValueError:
        return None


@router.get("/api/navi/recap")
def recap_etat(apercu: int = 0):
    out = {"reglages": lire_reglages(), "dernier": _dernier()}
    if apercu:
        titre, texte = rediger()
        out["apercu"] = {"titre": titre, "texte": texte}
    return out


@router.put("/api/navi/recap")
def recap_regler(payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        r = lire_reglages(cur)
        for k in ("actif", "commentaire"):
            if k in payload:
                r[k] = bool(payload[k])
        if "heure" in payload:
            h = rappels._heure(payload["heure"], None)
            if not h:
                raise HTTPException(400, "Heure au format HH:MM.")
            r["heure"] = h
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_REGLAGE, json.dumps(r)))
        conn.commit()
    return {"reglages": r, "dernier": _dernier()}


@router.post("/api/navi/recap/envoyer")
def recap_envoyer():
    res = envoyer(forcer=True)
    if not res.get("ok") and res.get("info") == "récap déjà en cours de préparation":
        raise HTTPException(409, res["info"])
    return res
