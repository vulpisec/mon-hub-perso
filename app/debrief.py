"""debrief.py — Débrief sport du soir et planification de la semaine (lot 26).

Chaque soir à l'heure réglée (20:00 par défaut), une seule fois par jour :
  - s'il y a eu au moins une séance dans la journée, le hub ouvre dans Navi une conversation
    « Débrief sport — <jour> » : les séances du jour, les QUESTIONS qui restent (type de séance,
    distance nagée, contenu, fréquence cardiaque douteuse), l'état de la semaine et le plan des
    jours qui restent ;
  - le dimanche, le débrief part toujours (même sans séance) et planifie la semaine suivante ;
  - un jour sans séance (hors dimanche) : pas de débrief.
L'utilisateur répond dans la conversation : Navi écrit ses réponses dans les séances (outil noter_seance).

Tout ce qui est chiffré ou décidé ici l'est PAR LE CODE, pas par le modèle : questions, quotas,
séances dures, volume, plan. Le message est donc prêt même si le PC de jeu est éteint ; Navi
n'intervient que pour traiter les réponses de l'utilisateur.

Lot 48 : quand le calendrier d'entraînement de l'utilisateur est dans le coffre (Sport/calendrier.md, voir
plan_sport.py), c'est lui qui fait le plan ; quotas et semaine type ne servent plus que sans lui. Quand
le sport est suspendu (navi_pause.py), rien n'est prévu ni proposé.

Sans calendrier, le plan suit la semaine type ci-dessous (lecture du plan d'entraînement de l'utilisateur, note
« Moi - Entraînement ») et entre dans le calendrier « Sport » (titres Swim / Bike / Run) : les séances
manquantes sont ajoutées, avec un bouton « Annuler » (lot 72), sauf si le créneau est pris (proposition).
Il s'adapte chaque soir : séance déjà faite un autre jour -> celle en trop est PROPOSÉE à l'annulation.

Routes (sous /api/navi : réservées à la session, interdites aux jetons d'API) :
  GET  /api/navi/debrief           réglages, dernier envoi et aperçu (sans rien créer)
  PUT  /api/navi/debrief           réglages {actif, heure}
  POST /api/navi/debrief/envoyer   lancer le débrief maintenant (test)
"""
import datetime
import json
import threading
import time

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import acces
import agenda
import alertes
import chevauchements
import meteo
import navi
import navi_direct
import navi_pause
import nutrition
import plan_sport
import rappels
import sport_fit

router = APIRouter()

CLE_REGLAGE = "navi_debrief"
CLE_CYCLE = "navi_cycle_debut"      # lundi de la semaine 1 du cycle (pas « sport_… » : ces cles-la sont lues comme des nombres)
DEFAUTS = {"actif": True, "heure": "20:00"}
RETARD_MAX = datetime.timedelta(hours=3)
TITRE_CONVERSATION = "Débrief sport — "
_verrou = threading.Lock()

# --- Règles de départ d'un plan d'entraînement : valeurs d'exemple, à adapter à chacun ---
PLAFOND_FC_COURSE = 145                    # bpm : plafond en course
REPRISE_FC_COURSE = 130                    # bpm : on repart en courant vers cette valeur
QUOTA = {"natation": 2, "velo": 2, "course": 2}      # séances par semaine
SEANCES_DURES_MAX = 1                      # par semaine (celle du week-end), jamais deux jours de suite
HAUSSE_MAX = {"course": 0.10, "velo": 0.15}          # hausse maximale du volume d'une semaine sur l'autre
SEUIL_DUR_FTP = 0.91                       # vélo : séance dure si la meilleure puissance sur 5 min atteint 91 % de la FTP (zone 4)
SEUIL_DUR_COURSE_S = 300                   # course : séance dure à partir de 5 min au-dessus du plafond
SEUIL_QUESTION_FC_S = 120                  # course : question à partir de 2 min au-dessus du plafond
TRAJET_MAX_M = 6000                        # course ou vélo de moins de 6 km sans type : traitée comme un trajet (déplacement quotidien)
CYCLE_SEMAINES = 4                         # 3 semaines de montée, la 4e en décharge
TITRES = {"natation": "Swim", "velo": "Bike", "course": "Run"}
LIBELLES = {"natation": "Swim", "velo": "Bike", "course": "Run", "autre": "Other"}
# Semaine type : jour de la semaine (0 = lundi) -> [(sport, heure)]. « A » et « B » alternent d'une semaine
# à l'autre (A = course les semaines paires du cycle, vélo les impaires ; B = l'inverse). Exemple à adapter.
SEMAINE_TYPE = {1: [("natation", "12:30"), ("A", "18:30")],
                3: [("natation", "12:30"), ("B", "18:30")],
                5: [("velo", "10:00")],
                6: [("course", "10:00")]}
JOURS_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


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
        if "actif" in brut:
            r["actif"] = bool(brut["actif"])
        r["heure"] = rappels._heure(brut.get("heure"), DEFAUTS["heure"])
        return r
    if cur is not None:
        return _lire(cur)
    with connexion() as conn, conn.cursor() as c:
        return _lire(c)


def _ecrire_reglage(cle, valeur):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (cle, valeur))
        conn.commit()


# ---------------------------------------------------------------------------
# Séances et règles
# ---------------------------------------------------------------------------
def _lundi(jour):
    return jour - datetime.timedelta(days=jour.weekday())


def _jour_en(d):
    return f"{JOURS_EN[d.weekday()]} {d.day:02d}/{d.month:02d}"


def _seances(debut, fin):
    """Séances .fit du jour « debut » au jour « fin » inclus -> [dict]."""
    a = datetime.datetime.combine(debut, datetime.time(0, 0), tzinfo=navi.FUSEAU)
    b = datetime.datetime.combine(fin + datetime.timedelta(days=1), datetime.time(0, 0), tzinfo=navi.FUSEAU)
    out = []
    for sid, sport, deb, r, typ, contenu, effort, forme, repondu in navi._requete(
            """SELECT id, sport, debut, resume, type_seance, contenu, ressenti_effort, ressenti_forme, ressenti_le FROM fit_seance
               WHERE debut >= %s AND debut < %s ORDER BY debut""", (a, b)):
        local = deb.astimezone(navi.FUSEAU)
        out.append({"id": sid, "sport": sport, "debut": local, "jour": local.date(), "r": r or {},
                    "type": typ, "contenu": contenu or "", "effort": effort, "forme": forme, "repondu": repondu is not None})
    return out


def _parametres():
    with connexion() as conn, conn.cursor() as cur:
        return sport_fit._parametres(cur)


def _secondes_au_dessus(r, bpm):
    return sum(float(sec) for b, sec in (r.get("hist_fc") or {}).items() if float(b) > bpm)


def est_trajet(s):
    if s["type"]:
        return s["type"] == "trajet"
    return _courte(s)


def _courte(s):
    return s["sport"] in ("course", "velo") and 0 < (s["r"].get("distance_m") or 0) < TRAJET_MAX_M


def est_dure(s, ftp):
    """Séance dure au sens du plan : fractionné ou compétition, montée au seuil à vélo,
    temps passé au-dessus du plafond en course."""
    if s["type"] in ("fractionné", "compétition"):
        return True
    if s["type"] in ("récup", "technique"):
        return False
    r = s["r"]
    if s["sport"] == "velo" and ftp:
        p5 = next((w for d, w in (r.get("courbe_puissance") or []) if d == 300), None)
        return bool(p5 and p5 >= SEUIL_DUR_FTP * ftp)
    if s["sport"] == "course":
        return _secondes_au_dessus(r, PLAFOND_FC_COURSE) >= SEUIL_DUR_COURSE_S
    return False


def _cycle(lundi):
    """(numéro de la semaine dans le cycle, 1 à 4 ; vrai si semaine de décharge ; parité pour A/B)."""
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_CYCLE,))
    try:
        debut = _lundi(datetime.date.fromisoformat(r[0][0])) if r else None
    except (ValueError, TypeError):
        debut = None
    if debut is None:
        # Premier passage : le cycle de 4 semaines commence cette semaine-ci (reglage modifiable en base).
        debut = lundi
        _ecrire_reglage(CLE_CYCLE, debut.isoformat())
    n = ((lundi - debut).days // 7)
    choix = _type_choisi(lundi)               # lot 61 : le type choisi par l'utilisateur passe avant le cycle
    return n % CYCLE_SEMAINES + 1, choix != "travail" if choix else n % CYCLE_SEMAINES == CYCLE_SEMAINES - 1, n % 2


def _type_choisi(lundi):
    """Type que l'utilisateur a donne a cette semaine dans la page Objectifs, ou None."""
    r = navi._requete("SELECT type FROM semaine_sport WHERE lundi=%s", (lundi,))
    return r[0][0] if r else None


def etat_semaine(jour=None):
    """État de la semaine en cours (lundi -> jour), calculé par le hub."""
    jour = jour or navi._aujourd_hui()
    lundi = _lundi(jour)
    ftp = _parametres().get("ftp")
    cette = _seances(lundi, jour)
    avant = _seances(lundi - datetime.timedelta(days=7), lundi - datetime.timedelta(days=1))
    faites = {sp: sum(1 for s in cette if s["sport"] == sp and not est_trajet(s)) for sp in QUOTA}
    dures = sorted({s["jour"] for s in cette if est_dure(s, ftp)})
    km = {}
    for sp, hausse in HAUSSE_MAX.items():
        k = lambda l: sum((s["r"].get("distance_m") or 0) for s in l if s["sport"] == sp) / 1000
        km[sp] = {"cette": round(k(cette), 1), "avant": round(k(avant), 1),
                  "plafond": round(k(avant) * (1 + hausse), 1) if k(avant) > 0 else None}
    numero, decharge, parite = _cycle(lundi)
    return {"jour": jour, "lundi": lundi, "faites": faites, "dures": dures, "km": km, "ftp": ftp,
            "cycle": numero, "decharge": decharge, "parite": parite, "seances": cette}


def etat_semaine_texte(jour=None):
    """Lignes en français pour l'outil sport de Navi."""
    e = etat_semaine(jour)
    note = plan_sport.note()
    sur = (lambda sp: "") if note else (lambda sp: f" sur {QUOTA[sp]}")
    lignes = ["SPORT SUSPENDU par l'utilisateur : ne propose aucune séance, ni aucune date de reprise"] if navi_pause.sport_suspendu() else []
    if note:
        lignes.append(f"le plan de l'utilisateur est sa note « {note[0]} » (lire_note) : elle décide des séances, pas des quotas")
    lignes += [f"semaine du {navi._jour(e['lundi'])} : semaine {e['cycle']} sur {CYCLE_SEMAINES} du cycle"
              + (" (DÉCHARGE : un tiers de volume en moins)" if e["decharge"] else " (montée)"),
              "séances faites, hors trajets : " + ", ".join(
                  f"{navi.LIBELLES_SPORT[sp].lower()} {e['faites'][sp]}{sur(sp)}" for sp in QUOTA),
              f"séances dures : {len(e['dures'])} sur {SEANCES_DURES_MAX} au plus"
              + (" (" + ", ".join(navi._jour(d) for d in e["dures"]) + ")" if e["dures"] else "")
              + " ; jamais deux jours de suite"]
    for sp, v in e["km"].items():
        if v["plafond"] is not None:
            lignes.append(f"volume {navi.LIBELLES_SPORT[sp].lower()} : {v['cette']} km cette semaine, {v['avant']} km la semaine "
                          f"d'avant ; plafond {v['plafond']} km (+{int(HAUSSE_MAX[sp] * 100)} %)"
                          + (" — DÉPASSÉ" if v["cette"] > v["plafond"] else f", reste {round(v['plafond'] - v['cette'], 1)} km"))
    lignes.append(f"règles du plan de l'utilisateur : course plafonnée à {PLAFOND_FC_COURSE} bpm ; une course ou un vélo de moins de "
                  "6 km sans type compte comme un trajet (hors quota)")
    return lignes


# ---------------------------------------------------------------------------
# Plan des jours à venir
# ---------------------------------------------------------------------------
def _consigne(sport, jour, heure, etat, simul, anglais=True, interieur=False):
    """Consigne d'une séance prévue, d'après les règles du plan. « simul » suit les séances dures prévues."""
    T = lambda en, fr: en if anglais else fr
    morceaux = []
    if sport == "natation":
        morceaux.append(T("technique, by feel; ignore heart rate in the pool",
                          "technique, au ressenti ; ignore la FC en piscine"))
    elif sport == "course":
        morceaux.append(T(f"easy, ceiling {PLAFOND_FC_COURSE} bpm (walk at {PLAFOND_FC_COURSE}, run again near {REPRISE_FC_COURSE})",
                          f"facile, plafond {PLAFOND_FC_COURSE} bpm (marche dès {PLAFOND_FC_COURSE}, repars vers {REPRISE_FC_COURSE})"))
    else:
        veille_dure = (jour - datetime.timedelta(days=1)) in simul["dures"]
        if jour.weekday() < 5 and simul["budget"] > 0 and not veille_dure and jour not in simul["dures"]:
            simul["budget"] -= 1
            simul["dures"].add(jour)
            n = SEANCES_DURES_MAX - simul["budget"]
            morceaux.append(T(f"home trainer: hard intervals possible (hard session {n} of {SEANCES_DURES_MAX})",
                              f"home trainer : blocs durs possibles (séance dure {n} sur {SEANCES_DURES_MAX})") if interieur else
                            T(f"ride home: the climb may be hard (hard session {n} of {SEANCES_DURES_MAX})",
                              f"retour : montée à fond possible (séance dure {n} sur {SEANCES_DURES_MAX})"))
        else:
            z2 = f" ({round(0.56 * etat['ftp'])}-{round(0.75 * etat['ftp'])} W)" if etat.get("ftp") else ""
            raison = (T("hard session the day before", "séance dure la veille") if veille_dure
                      else T("hard-session budget used", "quota de séances dures atteint") if simul["budget"] <= 0 and jour.weekday() < 5
                      else "")
            morceaux.append(T(f"easy, zone 2{z2}, small gear on climbs", f"facile, zone 2{z2}, petit braquet en côte")
                            + (f" — {raison}" if raison else ""))
    v = etat["km"].get(sport)
    if v and v["plafond"] is not None and simul.get("meme_semaine"):
        reste = round(v["plafond"] - v["cette"], 1)
        morceaux.append(T(f"{max(reste, 0)} km left under the weekly cap ({v['plafond']} km)",
                          f"reste {max(reste, 0)} km sous le plafond de la semaine ({v['plafond']} km)"))
    if simul["decharge"]:
        morceaux.append(T("deload week: one third less volume", "semaine de décharge : un tiers de volume en moins"))
    return "; ".join(morceaux)


def _consigne_note(s, anglais=True):
    """Résumé d'une séance du calendrier d'entraînement, SANS recopier la note : le débrief peut partir vers un modèle
    en ligne (domaines Santé et Agenda), pas le contenu du coffre."""
    n = plan_sport.minutes(s)
    bouts = ([f"{n} min"] if n else []) + ([("commute", "trajet")[not anglais]] if s["trajet"] else []) \
        + ([("hard session", "séance dure")[not anglais]] if s["dure"] else [])
    return " · ".join(bouts + [("details in your training calendar", "détail dans ton calendrier d'entraînement")[not anglais]])


def plan(jour=None, anglais=True):
    """Plan des jours à venir -> dict {jours_cibles, creneaux, etat}.
    Du lendemain au dimanche ; le dimanche : toute la semaine suivante."""
    jour = jour or navi._aujourd_hui()
    etat = etat_semaine(jour)
    if jour.weekday() == 6:
        debut = jour + datetime.timedelta(days=1)
        fin = debut + datetime.timedelta(days=6)
        numero, decharge, parite = _cycle(debut)
        reste = dict(QUOTA)
        simul = {"budget": SEANCES_DURES_MAX, "dures": set(), "decharge": decharge, "meme_semaine": False}
    else:
        debut, fin = jour + datetime.timedelta(days=1), etat["lundi"] + datetime.timedelta(days=6)
        numero, decharge, parite = etat["cycle"], etat["decharge"], etat["parite"]
        reste = {sp: max(0, QUOTA[sp] - etat["faites"][sp]) for sp in QUOTA}
        simul = {"budget": SEANCES_DURES_MAX - len(etat["dures"]), "dures": set(etat["dures"]),
                 "decharge": decharge, "meme_semaine": True}
    prevus = []
    suspendu = navi_pause.sport_suspendu()
    lu = None if suspendu else plan_sport.lire(debut, fin)
    note = lu["note"] if lu and lu["jours"] else None
    if note:
        for j, seances in lu["jours"].items():
            for s in seances:
                if s["sport"] in TITRES and not any((p["jour"], p["sport"]) == (j, s["sport"]) for p in prevus):
                    prevus.append({"jour": j, "heure": s["heure"] or "10:00", "sport": s["sport"], "titre": TITRES[s["sport"]],
                                   "lieu": "Home trainer" if s["interieur"] else None, "consigne": _consigne_note(s, anglais)})
                if s["dure"]:
                    simul["dures"].add(j)
    d = fin + datetime.timedelta(days=1) if note or suspendu else debut      # sinon : la semaine type
    while d <= fin:
        for sport, heure in SEMAINE_TYPE.get(d.weekday(), []):
            if sport in ("A", "B"):
                sport = ("course", "velo")[(parite + (sport == "B")) % 2]
            if reste.get(sport, 0) <= 0:
                continue
            reste[sport] -= 1
            prevus.append({"jour": d, "heure": heure, "sport": sport, "titre": TITRES[sport], "lieu": None})
        d += datetime.timedelta(days=1)
    # Séances déplacées par Navi à cause de la météo (lot 48) : le plan suit leur nouvelle place.
    # Sinon le débrief proposerait d'annuler la séance déplacée et de la recréer à l'ancienne date.
    ailleurs = {(x["avant"], x["titre"]): x for x in _deplacees(debut, fin)}
    creneaux = []
    for c in prevus:
        x = ailleurs.get((c["jour"], c["titre"].lower()))
        if x and x["jour"] < debut:
            continue                      # avancée à aujourd'hui : rien à recréer
        if x:
            c.update(jour=x["jour"], heure=x["heure"] or c["heure"], lieu=x["lieu"])
        creneaux.append(c)
    creneaux.sort(key=lambda c: (c["jour"], c["heure"]))
    for c in creneaux:
        c["consigne"] = c.get("consigne") or _consigne(c["sport"], c["jour"], c["heure"], etat, simul, anglais, meteo.interieur(c["lieu"]))
    return {"debut": debut, "fin": fin, "creneaux": creneaux, "etat": etat, "cycle": numero, "decharge": decharge,
            "dures": set(simul["dures"]), "note": note, "suspendu": suspendu}


def _deplacees(debut, fin):
    """Séances que Navi a changées de jour, prévues au départ entre « debut » et « fin » et encore à venir."""
    out = {}
    for eid, avant, titre, j, heure, lieu in navi._requete(
            """SELECT e.id, a.avant->>'jour', lower(e.titre), e.jour, e.heure, e.lieu
               FROM navi_action a JOIN evenement e ON e.id = a.evenement_id
               LEFT JOIN proposition p ON p.id = a.proposition_id
               WHERE a.tache = 'meteo' AND (a.etat = 'faite' OR (a.etat = 'proposee' AND p.statut = 'acceptee'))
                 AND (a.avant->>'jour')::date BETWEEN %s AND %s AND e.jour >= %s ORDER BY a.id""",
            (debut, fin, debut - datetime.timedelta(days=1))):
        out.setdefault(eid, {"avant": datetime.date.fromisoformat(avant), "titre": titre, "jour": j, "lieu": lieu,
                             "heure": heure.strftime("%H:%M") if heure else None})
    return list(out.values())


def _evenements_sport(debut, fin):
    """Événements Swim / Bike / Run du calendrier Sport du hub -> [(id, titre, jour, heure, lieu)]."""
    return [x for x in navi._requete(
        """SELECT e.id, e.titre, e.jour, e.heure, e.lieu FROM evenement e JOIN calendrier c ON c.id = e.calendrier_id
           WHERE c.type = 'local' AND lower(c.nom) = 'sport' AND e.recurrence IS NULL
             AND e.jour >= %s AND e.jour <= %s ORDER BY e.jour, e.heure""", (debut, fin))
        if (x[1] or "").strip().lower() in ("swim", "bike", "run")]


def _ecarts(p):
    """Ce qu'il faut changer pour que l'agenda suive le plan -> (a_creer, a_annuler)."""
    if p["suspendu"]:
        return [], []                     # l'agenda reste tel quel : ni ajout ni annulation
    existants = _evenements_sport(p["debut"], p["fin"])
    voulus = {(c["jour"], c["titre"].lower()) for c in p["creneaux"]}
    presents = {(j, (t or "").strip().lower()) for _, t, j, _, _ in existants}
    a_creer = [c for c in p["creneaux"] if (c["jour"], c["titre"].lower()) not in presents]
    a_annuler = [x for x in existants if (x[2], (x[1] or "").strip().lower()) not in voulus]
    return a_creer, a_annuler


def _deja_proposee(resume):
    return bool(navi._requete("SELECT 1 FROM proposition WHERE statut='en_attente' AND resume=%s LIMIT 1", (resume[:500],)))


def _agenda_a_jour(p):
    """Met le calendrier Sport en accord avec le plan (lot 72). Une seance manquante est ajoutee tout de suite,
    L'utilisateur l'annule d'un bouton ; si le creneau est deja pris, ou pour en retirer une, c'est une proposition.
    Un ajout qu'il a annule ou efface n'est jamais refait. -> {"ecritures": [...], "propositions": [...]}"""
    a_creer, a_annuler = _ecarts(p)
    cid, cnom = navi._calendrier_id("Sport")
    ctx = navi._contexte_ecriture()
    pourquoi = "ton calendrier d'entraînement" if p["note"] else "le quota de la semaine"
    for c in a_creer:
        corps = {"titre": c["titre"], "jour": c["jour"].isoformat(), "heure": c["heure"]}
        if c["lieu"]:
            corps["lieu"] = c["lieu"]
        if cid:
            corps["calendrier_id"] = cid
        quoi = f"« {c['titre']} » le {navi._jour(c['jour'])} à {c['heure']} (Sport)"
        debut = datetime.datetime.combine(c["jour"], datetime.time(*map(int, c["heure"].split(":"))))
        pris = chevauchements.sur_le_creneau(debut, debut + datetime.timedelta(minutes=nutrition.DUREE_DEFAUT_MIN))
        if navi_direct.deja_fait("agenda", f"agenda : {quoi}"):
            continue
        if not pris:
            navi_direct.suivre("agenda", f"agenda : {quoi}", lambda: agenda.create_evenement(corps),
                               nouvelles=lambda r: [("evenement", r["id"])], raison=pourquoi, ctx=ctx)
        elif not _deja_proposee(f"Navi : planifier {quoi}"):
            navi._proposer(ctx, "POST", "/api/agenda", corps, f"Navi : planifier {quoi}",
                           f"Événement : {c['titre']}\nQuand : {navi._jour(c['jour'])} à {c['heure']}\n"
                           f"Calendrier : {cnom or 'par défaut'}\nCréneau déjà pris : {', '.join(pris)}\nConsigne : {c['consigne']}")
    for eid, titre, j, heure, _ in a_annuler:
        resume = f"Navi : annuler « {titre} » du {navi._jour(j)} (" + (
            "absente de ton calendrier d'entraînement" if p["note"] else "quota de la semaine déjà atteint") + ")"
        if _deja_proposee(resume):
            continue
        navi._proposer(ctx, "DELETE", f"/api/agenda/{eid}", {}, resume,
                       f"Annuler (corbeille 30 jours) : « {titre} » le {navi._jour(j)}"
                       + (f" à {heure.strftime('%H:%M')}" if heure else ""))
    return {cle: [{k: v for k, v in e.items() if k != "type"} for e in ctx["evenements"] if e["type"] == genre]
            for cle, genre in (("ecritures", "ecriture"), ("propositions", "proposition"))}


# ---------------------------------------------------------------------------
# Questions sur les séances du jour
# ---------------------------------------------------------------------------
def _ligne_seance(s):
    r = s["r"]
    km = (r.get("distance_m") or 0) / 1000
    morceaux = [f"#{s['id']} {LIBELLES.get(s['sport'], s['sport'])} {s['debut'].strftime('%H:%M')}",
                f"{km:.2f} km" if km else "distance missing", navi._hm(r.get("duree_mouvement_s"))]
    if s["sport"] != "natation" and r.get("fc_moy"):
        morceaux.append(f"avg HR {navi._n(r['fc_moy'])}")
    if r.get("puissance_moy"):
        morceaux.append(f"{navi._n(r['puissance_moy'])} W")
    morceaux.append(f"type: {s['type']}" if s["type"] else "type: not set")
    if s["effort"]:
        morceaux.append(f"felt effort {s['effort']}/10")
    if s["forme"]:
        morceaux.append(f"form after {s['forme']}/5")
    return " · ".join(morceaux)


def questions(seances, parametres):
    """Questions que le hub se pose sur les séances du jour -> [texte], une ligne par séance."""
    out = []
    for s in seances:
        r, q = s["r"], []
        types = sport_fit.TYPES_SEANCE.get(s["sport"], sport_fit.TYPES_SEANCE["autre"])
        if not s["type"]:
            q.append(f"which type? ({', '.join(types)})"
                     + (" Under 6 km: I count it as a commute (trajet) unless you say otherwise." if _courte(s) else ""))
        if s["sport"] == "natation":
            if r.get("distance_a_saisir"):
                q.append("how many metres?")
            if not s["contenu"]:
                q.append("what did you do (sets, drills)?")
        if s["sport"] == "course":
            sec = _secondes_au_dessus(r, PLAFOND_FC_COURSE)
            if sec >= SEUIL_QUESTION_FC_S:
                q.append(f"{navi._hm(sec)} above {PLAFOND_FC_COURSE} bpm, your ceiling: was the chest strap on? "
                         "(the wrist sensor reads about 20 bpm high)")
        fmax = parametres.get("fc_max")
        if s["sport"] != "natation" and fmax and r.get("fc_max") and r["fc_max"] > fmax:
            q.append(f"max HR {navi._n(r['fc_max'])} is above your setting ({navi._n(fmax)}): real effort or sensor error?")
        if not s["repondu"] and not est_trajet(s):
            q.append("how hard was it, 1 (very easy) to 10 (maximal)? And your form right after, 1 (very low) to 5 (excellent)?")
        if q:
            out.append(f"#{s['id']} {LIBELLES.get(s['sport'], s['sport'])} {s['debut'].strftime('%H:%M')} — " + " · ".join(q))
    return out


# ---------------------------------------------------------------------------
# Rédaction et envoi
# ---------------------------------------------------------------------------
def rediger(jour=None):
    """-> dict {titre, texte, plan, seances, questions} ; ne crée rien."""
    jour = jour or navi._aujourd_hui()
    du_jour = _seances(jour, jour)
    params = _parametres()
    p = plan(jour)
    e = p["etat"]
    q = questions(du_jour, params)
    lignes = [f"Evening debrief — {_jour_en(jour)}", ""]
    if du_jour:
        lignes.append("Sessions today:")
        lignes += [f"- {_ligne_seance(s)}" for s in du_jour]
    else:
        lignes.append("No session today.")
    if q:
        lignes += ["", "My questions:"] + [f"- {x}" for x in q]
        lignes.append("Answer here in your own words: I write your answers into the sessions.")
    lignes += ["", f"Week so far (cycle week {e['cycle']} of {CYCLE_SEMAINES}" + (", deload" if e["decharge"] else "") + "):",
               "- sessions, commutes excluded: " + ", ".join(f"{LIBELLES[sp]} {e['faites'][sp]}" + ("" if p["note"] or p["suspendu"] else f"/{QUOTA[sp]}") for sp in QUOTA),
               f"- hard sessions: {len(e['dures'])}/{SEANCES_DURES_MAX}"
               + (" (" + ", ".join(_jour_en(d) for d in e["dures"]) + ")" if e["dures"] else "")]
    for sp, v in e["km"].items():
        if v["plafond"] is not None:
            lignes.append(f"- {LIBELLES[sp]} volume: {v['cette']} km, cap {v['plafond']} km (last week {v['avant']} km "
                          f"+{int(HAUSSE_MAX[sp] * 100)} %)" + (" — OVER THE CAP" if v["cette"] > v["plafond"] else ""))
    import ressenti                      # ici : ressenti.py importe deja ce module
    lignes += [f"- {x['en']}" for x in ressenti.signaux(jour)]
    import charge
    garde = charge.etat(jour)
    if garde["alerte"]:
        lignes.append(f"- {garde['en']}")
    lignes += ["", ("Plan for next week" if jour.weekday() == 6 else "Plan for the rest of the week")
               + f" ({_jour_en(p['debut'])} to {_jour_en(p['fin'])}"
               + (f", cycle week {p['cycle']}" + (", deload" if p["decharge"] else "") if jour.weekday() == 6 else "") + "):"]
    if p["creneaux"]:
        lignes += [f"- {_jour_en(c['jour'])} {c['heure']} {c['titre']} — {c['consigne']}" for c in p["creneaux"]]
    elif p["suspendu"]:
        lignes.append("- training is on hold: nothing planned, nothing proposed. Resume it in Navi > Travail seule.")
    else:
        lignes.append("- nothing left to plan: " + ("no session in your training calendar." if p["note"] else "the week's sessions are done."))
    a_creer, a_annuler = _ecarts(p)
    if a_creer or a_annuler:
        lignes += ["", "Agenda: " + ", ".join(
            ([f"{len(a_creer)} session(s) added below (a taken slot is only proposed; undo what you don't want)"] if a_creer else [])
            + ([f"{len(a_annuler)} to cancel: accept or refuse below"] if a_annuler else [])) + "."]
    else:
        lignes += ["", "Agenda: left as it is." if p["suspendu"] else "Agenda: already in line with the plan."]
    return {"titre": f"Débrief sport — {navi._jour(jour)}", "texte": "\n".join(lignes), "plan": p,
            "seances": du_jour, "questions": q, "a_creer": a_creer, "a_annuler": a_annuler}


def envoyer(forcer=False):
    """Met l'agenda à jour, ouvre la conversation dans Navi et notifie. -> dict."""
    if not _verrou.acquire(blocking=False):
        return {"ok": False, "info": "débrief déjà en cours de préparation"}
    try:
        jour = navi._aujourd_hui()
        try:
            import appli_sport
            appli_sport.synchroniser()           # dernières séances de l'appli de sport, si elle est reliée
        except Exception as e:
            print("Débrief : synchro d'une appli non faite :", str(e)[:120])
        d = rediger(jour)
        if not forcer and not d["seances"] and jour.weekday() != 6:
            return {"ok": True, "info": "pas de séance aujourd'hui : pas de débrief", "envoye": False}
        fait = _agenda_a_jour(d["plan"])
        faits = {"seances_du_jour": [_ligne_seance(s) for s in d["seances"]], "questions": d["questions"],
                 "semaine": etat_semaine_texte(jour),
                 "plan": [f"{navi._jour(c['jour'])} {c['heure']} {c['titre']} — {c['consigne']}" for c in d["plan"]["creneaux"]]}
        outils = [{"nom": "debrief", "args": {}, "resultat": json.dumps(faits, ensure_ascii=False, default=str),
                   **fait}]
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO navi_conversation (titre) VALUES (%s) RETURNING id", (d["titre"],))
            conv = cur.fetchone()[0]
            cur.execute("""INSERT INTO navi_message (conversation_id, role, contenu, outils, modele)
                           VALUES (%s, 'assistant', %s, %s::jsonb, 'hub')""",
                        (conv, d["texte"], json.dumps(outils, ensure_ascii=False)))
            conn.commit()
        resume = (f"{len(d['seances'])} séance(s), {len(d['questions'])} question(s), {len(fait['ecritures'])} séance(s) ajoutée(s) à "
                  f"l'agenda, {len(fait['propositions'])} proposition(s). Ouvre Navi pour répondre.")
        ok, info = alertes.notifier(d["titre"], resume, "normal", tags=["runner"], sujet=rappels.lire_reglages()["sujet"])
        acces.noter("navi", "DEBRIEF", "/navi/debrief", 200 if ok else 502, None)
        navi._journal(f"🏁 Débrief sport : {resume}")
        _ecrire_reglage("navi_debrief_dernier", json.dumps({
            "date": jour.isoformat(), "heure": datetime.datetime.now(navi.FUSEAU).strftime("%H:%M"),
            "notifie": ok, "info": str(info)[:200], "conversation": conv, "force": forcer}))
        return {"ok": ok, "info": info, "envoye": True, "conversation": conv, "titre": d["titre"], "texte": d["texte"],
                "ajoutees": len(fait["ecritures"]), "propositions": len(fait["propositions"])}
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
    cle = f"debrief:{maintenant.date().isoformat()}"
    with connexion() as conn, conn.cursor() as cur:
        if rappels._deja(cur, cle):
            return None
    rappels._marquer(cle)         # une seule tentative par jour
    return envoyer()


def boucle():
    time.sleep(75)
    while True:
        try:
            verifier()
        except Exception as e:
            print("Débrief : vérification impossible :", e)
        time.sleep(60 - datetime.datetime.now().second % 60 + 4)


def consignes_du_jour(jour=None):
    """Séances prévues aujourd'hui dans le calendrier Sport, avec leur consigne (pour le récap du matin)."""
    if navi_pause.sport_suspendu():
        return []
    jour = jour or navi._aujourd_hui()
    lu = plan_sport.lire(jour, jour)
    if lu and jour in lu["jours"]:
        return [(f"{s['heure']} " if s["heure"] else "") + s["texte"] for s in lu["jours"][jour]]
    etat = etat_semaine(jour)
    simul = {"budget": SEANCES_DURES_MAX - len(etat["dures"]), "dures": set(etat["dures"]),
             "decharge": etat["decharge"], "meme_semaine": True}
    sports = {v.lower(): k for k, v in TITRES.items()}
    return [f"{heure.strftime('%H:%M') if heure else 'journée'} {titre} — "
            + _consigne(sports[titre.strip().lower()], jour, None, etat, simul, anglais=False,
                        interieur=meteo.interieur(lieu))
            for _, titre, _, heure, lieu in _evenements_sport(jour, jour)]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _dernier():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle='navi_debrief_dernier'")
    try:
        return json.loads(r[0][0]) if r else None
    except ValueError:
        return None


@router.get("/api/navi/debrief")
def debrief_etat(apercu: int = 0):
    out = {"reglages": lire_reglages(), "dernier": _dernier()}
    if apercu:
        d = rediger()
        out["apercu"] = {"titre": d["titre"], "texte": d["texte"]}
    return out


@router.put("/api/navi/debrief")
def debrief_regler(payload: dict = Body(...)):
    r = lire_reglages()
    if "actif" in payload:
        r["actif"] = bool(payload["actif"])
    if "heure" in payload:
        h = rappels._heure(payload["heure"], None)
        if not h:
            raise HTTPException(400, "Heure au format HH:MM.")
        r["heure"] = h
    _ecrire_reglage(CLE_REGLAGE, json.dumps(r))
    return {"reglages": r, "dernier": _dernier()}


@router.post("/api/navi/debrief/envoyer")
def debrief_envoyer():
    res = envoyer(forcer=True)
    if not res.get("envoye") and res.get("info") == "débrief déjà en cours de préparation":
        raise HTTPException(409, res["info"])
    return res
