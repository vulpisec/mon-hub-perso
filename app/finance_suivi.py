"""finance_suivi.py — Budgets, abonnements et patrimoine (lot 33).

- Budget mensuel par categorie de depense : jauge du mois, alerte a 80 % puis a 100 %.
- Abonnements : montant, frequence (1, 2, 3, 6 ou 12 mois), prochaine echeance calculee depuis
  une echeance connue, cout annuel, rappel X jours avant (alerte « attention » -> telephone).
  Ils ne creent pas de mouvement : le releve importe ou les operations recurrentes s'en chargent.
  Suggestions : depenses au meme libelle et au meme montant (a 10 % pres) qui reviennent
  a intervalle regulier.
- Patrimoine : solde de tous les comptes a la fin de chaque mois (credits en negatif).
"""
import calendar
import datetime
import statistics

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import corbeille
import finance
from finance_import import motif_de, norm

router = APIRouter()

FREQUENCES = {1: "mensuel", 2: "bimestriel", 3: "trimestriel", 6: "semestriel", 12: "annuel"}
SEUILS_BUDGET = (80, 100)


def ajouter_mois(d, n):
    m = d.month - 1 + n
    a, m = d.year + m // 12, m % 12 + 1
    return datetime.date(a, m, min(d.day, calendar.monthrange(a, m)[1]))


def fin_de_mois(d):
    return datetime.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------
def budgets_du_mois(cur, annee, mois):
    cur.execute(f"""
        SELECT c.id, c.nom, c.couleur, b.montant,
               COALESCE((SELECT sum(m.montant) FROM finance_mouvement m WHERE m.categorie_id = c.id
                         AND m.type='depense' AND EXTRACT(YEAR FROM {finance.MOIS})=%s
                         AND EXTRACT(MONTH FROM {finance.MOIS})=%s), 0)
        FROM finance_categorie c LEFT JOIN finance_budget b ON b.categorie_id = c.id
        ORDER BY (b.montant IS NULL), lower(c.nom)""", (annee, mois))
    out = []
    for cid, nom, couleur, budget, depense in cur.fetchall():
        depense = float(depense)
        budget = float(budget) if budget is not None else None
        pct = round(depense / budget * 100) if budget else None
        etat = None
        if pct is not None:
            # « depasse » seulement au-dela du budget : 100 % tout juste, c'est « atteint » (lot 34).
            etat = ("depasse" if depense > budget + 0.005 else "atteint" if pct >= 100
                    else "attention" if pct >= 80 else "ok")
        out.append({"categorie_id": cid, "nom": nom, "couleur": couleur, "budget": budget,
                    "depense": round(depense, 2), "pourcentage": pct, "etat": etat,
                    "reste": round(budget - depense, 2) if budget else None})
    return out


@router.get("/api/finance/budgets")
def budgets(annee: int = 0, mois: int = 0):
    auj = datetime.date.today()
    annee, mois = annee or auj.year, mois or auj.month
    with connexion() as conn, conn.cursor() as cur:
        lignes = budgets_du_mois(cur, annee, mois)
    avec = [l for l in lignes if l["budget"]]
    jours = calendar.monthrange(annee, mois)[1]
    ecoule = 1.0 if (annee, mois) < (auj.year, auj.month) else (
        auj.day / jours if (annee, mois) == (auj.year, auj.month) else 0.0)
    return {"annee": annee, "mois": mois, "budgets": lignes, "part_du_mois_ecoulee": round(ecoule, 3),
            "total_budget": round(sum(l["budget"] for l in avec), 2),
            "total_depense": round(sum(l["depense"] for l in avec), 2)}


@router.put("/api/finance/budgets/{categorie_id}")
def budget_regler(categorie_id: int, request: Request, payload: dict = Body(...)):
    """montant > 0 : budget mensuel de la categorie ; vide ou 0 : plus de budget (corbeille)."""
    v = payload.get("montant")
    with connexion() as conn, conn.cursor() as cur:
        finance._verifier_categorie(cur, categorie_id)
        if v in (None, "", 0, "0"):
            cur.execute("SELECT c.nom, b.montant FROM finance_budget b JOIN finance_categorie c ON c.id = b.categorie_id "
                        "WHERE b.categorie_id=%s", (categorie_id,))
            r = cur.fetchone()
            if r:
                corbeille.mettre(cur, "finance", f"Budget « {r[0]} » ({float(r[1]):.2f} € par mois)",
                                 [("finance_budget", [categorie_id], "categorie_id")],
                                 acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM finance_budget WHERE categorie_id=%s", (categorie_id,))
        else:
            montant = finance._lire_montant(v)
            cur.execute("""INSERT INTO finance_budget (categorie_id, montant) VALUES (%s,%s)
                           ON CONFLICT (categorie_id) DO UPDATE SET montant = EXCLUDED.montant""", (categorie_id, montant))
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Abonnements
# ---------------------------------------------------------------------------
def prochaine_echeance(echeance, frequence, auj=None):
    auj = auj or datetime.date.today()
    d, n = echeance, 0
    while d < auj and n < 1200:
        n += frequence
        d = ajouter_mois(echeance, n)
    return d


_SELECT_ABO = """SELECT a.id, a.nom, a.montant, a.frequence_mois, a.echeance, a.categorie_id, c.nom, a.compte_id, k.nom,
                        a.rappel_jours, a.actif, a.note
                 FROM finance_abonnement a LEFT JOIN finance_categorie c ON c.id = a.categorie_id
                 LEFT JOIN compte k ON k.id = a.compte_id"""


def _ligne_abo(r, auj):
    prochaine = prochaine_echeance(r[4], r[3], auj)
    montant = float(r[2])
    return {"id": r[0], "nom": r[1], "montant": montant, "frequence_mois": r[3],
            "frequence": FREQUENCES.get(r[3], f"{r[3]} mois"), "echeance": r[4].isoformat(),
            "prochaine": prochaine.isoformat(), "dans_jours": (prochaine - auj).days,
            "categorie_id": r[5], "categorie_nom": r[6], "compte_id": r[7], "compte_nom": r[8],
            "rappel_jours": r[9], "actif": r[10], "note": r[11] or "",
            "cout_mensuel": round(montant / r[3], 2), "cout_annuel": round(montant * 12 / r[3], 2)}


def abonnements_liste(cur):
    auj = datetime.date.today()
    cur.execute(_SELECT_ABO + " ORDER BY NOT a.actif, lower(a.nom)")
    return [_ligne_abo(r, auj) for r in cur.fetchall()]


@router.get("/api/finance/abonnements")
def abonnements():
    with connexion() as conn, conn.cursor() as cur:
        l = abonnements_liste(cur)
    actifs = [a for a in l if a["actif"]]
    return {"abonnements": l, "total_mensuel": round(sum(a["cout_mensuel"] for a in actifs), 2),
            "total_annuel": round(sum(a["cout_annuel"] for a in actifs), 2)}


def _lire_abo(cur, payload, partiel=False):
    v = {}
    if not partiel or "nom" in payload:
        nom = " ".join(str(payload.get("nom") or "").split())[:80]
        if not nom:
            raise HTTPException(400, "Donne un nom (ex. Netflix)")
        v["nom"] = nom
    if not partiel or "montant" in payload:
        v["montant"] = finance._lire_montant(payload.get("montant"))
    if not partiel or "frequence_mois" in payload:
        try:
            f = int(payload.get("frequence_mois") or 1)
        except (TypeError, ValueError):
            f = 0
        if f not in FREQUENCES:
            raise HTTPException(400, "Fréquence invalide (1, 2, 3, 6 ou 12 mois)")
        v["frequence_mois"] = f
    if not partiel or "echeance" in payload:
        v["echeance"] = finance._lire_date(payload.get("echeance"))
    for k, verif in (("categorie_id", finance._verifier_categorie), ("compte_id", finance._verifier_compte)):
        if not partiel or k in payload:
            i = finance._id_ou_none(payload.get(k))
            if i is not None:
                verif(cur, i)
            v[k] = i
    if not partiel or "rappel_jours" in payload:
        try:
            rj = int(payload.get("rappel_jours", 7))
        except (TypeError, ValueError):
            rj = -1
        if not 0 <= rj <= 60:
            raise HTTPException(400, "Rappel invalide (0 à 60 jours)")
        v["rappel_jours"] = rj
    if "actif" in payload:
        v["actif"] = bool(payload["actif"])
    if not partiel or "note" in payload:
        v["note"] = (payload.get("note") or "").strip()[:300] or None
    return v


@router.post("/api/finance/abonnements")
def abonnement_ajouter(payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        v = _lire_abo(cur, payload)
        cur.execute(f"INSERT INTO finance_abonnement ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id",
                    list(v.values()))
        aid = cur.fetchone()[0]
        conn.commit()
    return {"id": aid}


@router.patch("/api/finance/abonnements/{abo_id}")
def abonnement_modifier(abo_id: int, payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM finance_abonnement WHERE id=%s", (abo_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Abonnement introuvable")
        v = _lire_abo(cur, payload, partiel=True)
        if not v:
            raise HTTPException(400, "Rien à modifier")
        cur.execute(f"UPDATE finance_abonnement SET {', '.join(k + '=%s' for k in v)} WHERE id=%s",
                    list(v.values()) + [abo_id])
        conn.commit()
    return {"ok": True}


@router.delete("/api/finance/abonnements/{abo_id}")
def abonnement_supprimer(abo_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM finance_abonnement WHERE id=%s", (abo_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "finance", f"Abonnement « {r[0]} »", [("finance_abonnement", [abo_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_abonnement WHERE id=%s", (abo_id,))
        conn.commit()
    return {"ok": True}


def suggestions(cur, auj=None):
    """Depenses qui reviennent : meme libelle (commercant), montant a 10 % pres, intervalle
    regulier (mensuel, trimestriel ou annuel), au moins 3 fois (2 fois pour l'annuel), sur 13 mois.
    Les commercants deja suivis en abonnement sont ecartes."""
    auj = auj or datetime.date.today()
    cur.execute("""SELECT libelle, montant, date_op, categorie_id, compte_id FROM finance_mouvement
                   WHERE type='depense' AND libelle IS NOT NULL AND date_op >= %s ORDER BY date_op""",
                (auj - datetime.timedelta(days=400),))
    groupes = {}
    for libelle, montant, d, cat, compte in cur.fetchall():
        cle = motif_de(libelle)
        if cle:
            groupes.setdefault(cle, []).append((d, float(montant), cat, compte, libelle))
    cur.execute("SELECT nom FROM finance_abonnement")
    suivis = [motif_de(r[0]) or norm(r[0]) for r in cur.fetchall()]
    out = []
    for cle, ops in groupes.items():
        if any(s and (s in cle or cle in s) for s in suivis):
            continue
        montants = [o[1] for o in ops]
        med = statistics.median(montants)
        proches = [o for o in ops if abs(o[1] - med) <= max(0.1 * med, 0.01)]
        if len(proches) < 2:
            continue
        ecarts = [(b[0] - a[0]).days for a, b in zip(proches, proches[1:])]
        if not ecarts:
            continue
        ecart = statistics.median(ecarts)
        freq = next((f for f, (lo, hi) in ((1, (25, 35)), (2, (55, 66)), (3, (85, 97)), (6, (170, 195)),
                                             (12, (350, 380))) if lo <= ecart <= hi), None)
        if freq is None or (freq < 12 and len(proches) < 3):
            continue
        if any(not (0.6 * ecart <= e <= 1.4 * ecart) for e in ecarts):
            continue
        dernier = proches[-1]
        prochaine = ajouter_mois(dernier[0], freq)
        if prochaine < auj - datetime.timedelta(days=ecart * 0.5):
            continue          # plus preleve depuis un moment : sans doute resilie
        out.append({"nom": dernier[4][:80], "motif": cle, "montant": round(statistics.median(o[1] for o in proches), 2),
                    "frequence_mois": freq, "frequence": FREQUENCES[freq], "occurrences": len(proches),
                    "dernier": dernier[0].isoformat(), "echeance": prochaine.isoformat(),
                    "categorie_id": dernier[2], "compte_id": dernier[3]})
    return sorted(out, key=lambda s: -s["montant"] * 12 / s["frequence_mois"])


@router.get("/api/finance/abonnements/suggestions")
def abonnements_suggestions():
    with connexion() as conn, conn.cursor() as cur:
        return suggestions(cur)


# ---------------------------------------------------------------------------
# Patrimoine
# ---------------------------------------------------------------------------
@router.get("/api/finance/patrimoine")
def patrimoine(mois: int = 24):
    """Solde de chaque compte a la fin des « mois » derniers mois (et aujourd'hui) ; total net."""
    mois = max(2, min(int(mois or 24), 120))
    auj = datetime.date.today()
    dates = [fin_de_mois(ajouter_mois(auj.replace(day=1), -i)) for i in range(mois - 1, 0, -1)] + [auj]
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, type, couleur, archive, created_at::date FROM compte ORDER BY ordre, id")
        comptes = cur.fetchall()
        s = finance.soldes(cur, dates, [c[0] for c in comptes])
        cur.execute("SELECT min(le) FROM finance_releve")
        premier_releve = cur.fetchone()[0]
        cur.execute("SELECT min(date_op) FROM finance_mouvement")
        premier_mvt = cur.fetchone()[0]
    debut = min([d for d in (premier_releve, premier_mvt) if d] or [auj])
    points = []
    for i, d in enumerate(dates):
        par_type, total = {}, 0.0
        for c in comptes:
            v = s.get(c[0], [0.0] * len(dates))[i]
            par_type[c[2]] = round(par_type.get(c[2], 0.0) + v, 2)
            total += v
        points.append({"date": d.isoformat(), "total": round(total, 2), "par_type": par_type,
                       "connu": d >= fin_de_mois(debut) or d == auj})
    return {"points": points,
            "comptes": [{"id": c[0], "nom": c[1], "type": c[2], "couleur": c[3], "archive": c[4],
                         "soldes": s.get(c[0], [])} for c in comptes],
            "total": points[-1]["total"],
            "variation_1_mois": round(points[-1]["total"] - points[-2]["total"], 2),
            "variation_12_mois": round(points[-1]["total"] - points[max(0, len(points) - 13)]["total"], 2)}


# ---------------------------------------------------------------------------
# Alertes (alertes.py)
# ---------------------------------------------------------------------------
def alertes(cur, auj=None):
    """[{cle, niveau, titre, detail}] : budgets a 80 % / depasses ce mois, abonnements a renouveler."""
    auj = auj or datetime.date.today()
    out = []
    for b in budgets_du_mois(cur, auj.year, auj.month):
        if not b["budget"] or b["pourcentage"] < SEUILS_BUDGET[0]:
            continue
        seuil = {"depasse": "depasse", "atteint": 100}.get(b["etat"], 80)
        out.append({"cle": f"finance:budget:{b['categorie_id']}:{auj:%Y-%m}:{seuil}", "niveau": "attention",
                    "titre": f"Budget « {b['nom']} » " + {"depasse": "dépassé", 100: "atteint"}.get(seuil, "à 80 %"),
                    "detail": f"{b['depense']:.2f} € dépensés sur {b['budget']:.2f} € ce mois-ci ({b['pourcentage']} %)."})
    cur.execute(_SELECT_ABO + " WHERE a.actif")
    for r in cur.fetchall():
        a = _ligne_abo(r, auj)
        if 0 <= a["dans_jours"] <= a["rappel_jours"] and a["rappel_jours"] > 0:
            quand = "aujourd'hui" if a["dans_jours"] == 0 else f"dans {a['dans_jours']} jour(s)"
            out.append({"cle": f"finance:abonnement:{a['id']}:{a['prochaine']}", "niveau": "attention",
                        "titre": f"Abonnement « {a['nom']} » {quand}",
                        "detail": f"{a['montant']:.2f} € ({a['frequence']}) le "
                                  f"{datetime.date.fromisoformat(a['prochaine']).strftime('%d/%m/%Y')}. "
                                  "Toujours utile ? Sinon, c'est le moment de résilier."})
    return out
