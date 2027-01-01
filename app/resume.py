"""resume.py — Resume du jour : l'essentiel de tous les modules en une requete.

GET /api/resume/jour renvoie un seul objet JSON, pense a la fois pour le futur
bandeau « Aujourd'hui » de la page et pour l'IA locale (briefing du matin).
Chaque rubrique est calculee independamment : si l'une echoue, elle contient
{"erreur": ...} et les autres restent disponibles.
"""
import datetime

from fastapi import APIRouter

from db import connexion
from commun import _f
import agenda, alertes, cuisine, finance, menu, rappels, sport_fit

router = APIRouter()


def _sommeil(cur):
    cur.execute("""
        SELECT s.date, s.duree_s, s.score, s.debut, s.fin, r.rmssd_ms, r.ans_status, r.recovery_indicator
        FROM montre_sommeil s LEFT JOIN montre_recharge r ON r.date = s.date
        ORDER BY s.date DESC LIMIT 1
    """)
    r = cur.fetchone()
    if not r:
        return None
    return {"date": r[0].isoformat(), "duree_s": r[1], "score": _f(r[2]),
            "coucher": r[3].isoformat() if r[3] else None, "lever": r[4].isoformat() if r[4] else None,
            "hrv_ms": _f(r[5]), "recharge_ans": _f(r[6]), "recharge_statut": _f(r[7]),
            "de_cette_nuit": r[0] >= datetime.date.today() - datetime.timedelta(days=1)}


def _activite(cur):
    cur.execute("SELECT date, pas FROM montre_activite ORDER BY date DESC LIMIT 1")
    r = cur.fetchone()
    cur.execute("SELECT date, statut, ratio FROM montre_cardio ORDER BY date DESC LIMIT 1")
    c = cur.fetchone()
    return {"pas": {"date": r[0].isoformat(), "nombre": r[1]} if r else None,
            "charge_cardio": {"date": c[0].isoformat(), "statut": c[1], "ratio": c[2]} if c else None}


def _sport(cur):
    """Derniere seance de la liste UNIQUE (fichiers .fit + seances de la montre sans fichier)."""
    l = sport_fit.lister_seances(limite=1).get("seances") or []
    if not l:
        return {"derniere_seance": None}
    x = l[0]
    return {"derniere_seance": {"id": x.get("id"), "source": x.get("source"), "sport": x.get("sport_libelle"),
                                "debut": x.get("debut"),
                                "distance_km": round(float(x["distance_m"]) / 1000, 2) if x.get("distance_m") else None,
                                "duree_mouvement_s": _f(x.get("duree_mouvement_s"))}}


def _forme():
    t = sport_fit.tendances(jours=42)
    f = t.get("forme") or {}
    d = f.get("dernier")
    if not d:
        return None
    return {"forme_42j": d["ctl"], "fatigue_7j": d["atl"], "fraicheur_pct": d["forme_pct"]}


def _nutrition():
    j = cuisine.journal_jour()
    t, obj = j["totaux"], j["kcal_objectif"]
    return {"kcal": t["kcal"], "proteines_g": t["proteines"], "glucides_g": t["glucides"],
            "lipides_g": t["lipides"], "objectif_kcal": obj,
            "reste_kcal": round(obj - t["kcal"]) if obj else None, "nb_repas": len(j["entrees"])}


def _frigo(cur):
    auj = datetime.date.today()
    cur.execute("SELECT nom, date_peremption FROM stock WHERE date_peremption IS NOT NULL "
                "AND date_peremption <= %s ORDER BY date_peremption",
                (auj + datetime.timedelta(days=3),))
    lignes = [{"nom": n, "date": d.isoformat(), "jours": (d - auj).days} for n, d in cur.fetchall()]
    cur.execute("SELECT count(*) FROM stock")
    return {"nb_produits": cur.fetchone()[0],
            "perimes": [x for x in lignes if x["jours"] < 0],
            "a_consommer_vite": [x for x in lignes if x["jours"] >= 0]}


def _finance():
    auj = datetime.date.today()
    m = finance.finance_mois(auj.year, auj.month)
    top = m["categories"][:3]
    return {"mois": f"{auj.year}-{auj.month:02d}", "revenus": m["revenus_total"],
            "depenses": m["depenses_total"], "solde": m["solde"],
            "principales_depenses": [{"categorie": c["nom"], "montant": c["montant"]} for c in top]}


def _courses(cur):
    cur.execute("SELECT nom, quantite, unite FROM courses_article WHERE NOT coche ORDER BY cree_le")
    lignes = cur.fetchall()
    return {"nb_restants": len(lignes),
            "articles": [n + (f" ({float(q):g} {u or ''})".rstrip() if q else "") for n, q, u in lignes[:15]]}


def _notes(cur):
    # Lot 32 : les notes rapides sont retirees ; dernieres notes modifiees du coffre Obsidian.
    # Lot 65 : les fiches de contact n'y sont pas, elles restent dans la page Contacts.
    import obsidian
    cur.execute("SELECT chemin, titre, mtime FROM obsidian_note WHERE chemin <> ALL(%s) ORDER BY mtime DESC LIMIT 5",
                (list(obsidian.fiches(cur)),))
    return [{"id": c, "titre": t or "sans titre",
             "maj_le": datetime.datetime.fromtimestamp(m, datetime.timezone.utc).isoformat()} for c, t, m in cur.fetchall()]


def _eau(cur):
    return rappels.eau_du_jour(cur)


def _propositions(cur):
    cur.execute("SELECT count(*) FROM proposition WHERE statut='en_attente'")
    return {"en_attente": cur.fetchone()[0]}


def _prochain_rappel(cur):
    maintenant = datetime.datetime.now()
    prevus, r = rappels.rappels_du_jour(cur, maintenant)
    for p in prevus:
        if p["quand"] > maintenant and not p.get("saute"):
            return {"heure": p["quand"].strftime("%H:%M"), "type": p["type"], "titre": p["titre"]}
    return None


def _sauvegarde():
    e = alertes.etat_sauvegarde()
    if not e["suivi"]:
        return {"suivi": False}
    ok = e.get("derniere_reussie") or {}
    return {"suivi": True, "derniere_reussie": ok.get("fin"), "mode": ok.get("mode"),
            "taille_octets": ok.get("taille_octets"), "age_h": e.get("age_h"), "probleme": e.get("probleme"),
            "en_cours_min": e.get("en_cours_min")}


def _agenda():
    evs = agenda.agenda_prochains(limite=8)
    auj = datetime.date.today().isoformat()
    return {"aujourd_hui": [e for e in evs if e["jour"] == auj],
            "a_venir": [e for e in evs if e["jour"] > auj][:5]}


def _rubrique(fonction, *args):
    try:
        return fonction(*args)
    except Exception as e:
        print("Resume du jour :", fonction.__name__, e)
        return {"erreur": str(e)[:200]}


@router.get("/api/resume/jour")
def resume_jour():
    out = {"genere_le": datetime.datetime.now().astimezone().isoformat(),
           "date": datetime.date.today().isoformat()}
    with connexion() as conn, conn.cursor() as cur:
        for nom, fn in (("sommeil", _sommeil), ("activite", _activite), ("sport", _sport), ("frigo", _frigo),
                        ("courses", _courses), ("notes_recentes", _notes), ("eau", _eau),
                        ("propositions", _propositions), ("prochain_rappel", _prochain_rappel)):
            try:
                out[nom] = fn(cur)
            except Exception as e:
                conn.rollback()       # la transaction doit rester utilisable pour les rubriques suivantes
                print("Resume du jour :", nom, e)
                out[nom] = {"erreur": str(e)[:200]}
    if isinstance(out.get("sport"), dict) and "erreur" not in out["sport"]:
        out["sport"]["forme"] = _rubrique(_forme)
    out["nutrition"] = _rubrique(_nutrition)
    out["menu"] = _rubrique(menu.du_jour)
    out["finance"] = _rubrique(_finance)
    out["agenda"] = _rubrique(_agenda)
    out["sauvegarde"] = _rubrique(_sauvegarde)
    a = _rubrique(alertes._actives)
    out["alertes"] = a.get("alertes", a) if isinstance(a, dict) else a
    return out
