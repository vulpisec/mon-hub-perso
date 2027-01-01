"""finance_mois.py — Le mois ou une operation compte (lot 83).

Un salaire peut tomber entre le 28 et le 4, et le loyer suit le salaire : deux salaires (ou deux loyers) peuvent tomber
dans le meme mois civil. Une operation garde sa vraie date (date_op : soldes, import, virements), et peut compter dans un autre
mois : finance_mouvement.mois_compte (le 1er de ce mois ; NULL = le mois de la date). Tout ce qui raisonne par mois lit
finance.MOIS (bilan, budgets, Bilan du mois, Navi).

- Regle (finance_mois_regle) : « les operations de ce nom, a partir du 25, comptent pour le mois suivant ». Le salaire et le loyer
  ont chacun la leur, donc ils basculent ensemble. 25 et non 28 : un salaire verse avant un week-end ou un ferie.
- mois_source : 'regle', ou 'main' quand l'utilisateur a choisi pour cette operation (une regle n'y touche plus).
- Rien n'est decide sans lui : le hub propose les noms qui tombent autour de la fin du mois, il accepte.

  GET    /api/finance/mois-regles        regles et propositions
  POST   /api/finance/mois-regles        {mouvement_id} : les operations du meme nom que celle-ci
  DELETE /api/finance/mois-regles/{id}   (corbeille)
"""
import datetime

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import corbeille
import finance
from finance_import import motif_de, norm

router = APIRouter()

A_PARTIR = 25
JUSQU_AU = 6                # une echeance de fin de mois peut glisser jusqu'au 6 du mois suivant
JOURS_PROPOSITION = 400
NOMS_DE_MOIS = set("janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split())


def nom_de(libelle):
    """Le nom qui revient chaque mois : « VIR SALAIRE DECEMBRE ACME » et « VIR SALAIRE JANVIER ACME » sont le meme."""
    mots = [m for m in norm(libelle).split() if m not in NOMS_DE_MOIS]
    return motif_de(" ".join(mots)) if mots else ""


def decaler(d, n):
    """Le 1er du mois de d, n mois plus loin."""
    m = d.year * 12 + d.month - 1 + n
    return datetime.date(m // 12, m % 12 + 1, 1)


def appliquer(cur):
    """Met mois_compte a jour d'apres les regles, sans toucher a ce que l'utilisateur a choisi. A appeler apres tout ajout. -> nombre change."""
    cur.execute("SELECT type, motif, a_partir FROM finance_mois_regle")
    regles = {(t, m): j for t, m, j in cur.fetchall()}
    cur.execute("""SELECT id, type, libelle, date_op, mois_compte FROM finance_mouvement
                   WHERE mois_source IS DISTINCT FROM 'main' AND (mois_source='regle' OR EXTRACT(DAY FROM date_op) >= %s)""",
                (min(regles.values(), default=32),))
    n = 0
    for mid, type_, libelle, d, actuel in cur.fetchall():
        jour = regles.get((type_, nom_de(libelle)))
        voulu = decaler(d, 1) if jour and d.day >= jour else None
        if voulu != actuel:
            cur.execute("UPDATE finance_mouvement SET mois_compte=%s, mois_source=%s WHERE id=%s",
                        (voulu, "regle" if voulu else None, mid))
            n += 1
    return n


def choisir(cur, mouvement_id, decalage):
    """Le choix de l'utilisateur pour une operation : -1, 0 ou 1 mois par rapport a sa date."""
    if isinstance(decalage, bool) or decalage not in (-1, 0, 1):
        raise HTTPException(400, "Mois compté invalide")
    cur.execute("SELECT date_op FROM finance_mouvement WHERE id=%s", (mouvement_id,))
    cur.execute("UPDATE finance_mouvement SET mois_compte=%s, mois_source='main' WHERE id=%s",
                (decaler(cur.fetchone()[0], decalage) if decalage else None, mouvement_id))


def decalage_choisi(cur, mouvement_id):
    """Le decalage que l'utilisateur a choisi pour cette operation, ou None."""
    cur.execute("SELECT date_op, mois_compte FROM finance_mouvement WHERE id=%s AND mois_source='main'", (mouvement_id,))
    r = cur.fetchone()
    return None if not r else 0 if not r[1] else (r[1].year - r[0].year) * 12 + r[1].month - r[0].month


def creer_regle(cur, mouvement_id):
    cur.execute("SELECT type, libelle FROM finance_mouvement WHERE id=%s", (mouvement_id,))
    r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Mouvement introuvable")
    motif = nom_de(r[1])
    if not motif:
        raise HTTPException(400, "Cette opération n'a pas de libellé : choisis son mois à la main.")
    cur.execute("INSERT INTO finance_mois_regle (type, motif, a_partir) VALUES (%s,%s,%s) ON CONFLICT (type, motif) DO NOTHING",
                (r[0], motif, A_PARTIR))
    cur.execute("UPDATE finance_mouvement SET mois_compte=NULL, mois_source=NULL WHERE id=%s", (mouvement_id,))      # la regle remplace le choix
    return motif


def propositions(cur, regles):
    """Les noms qui reviennent une fois par mois, tantot a la fin d'un mois, tantot au debut du suivant."""
    cur.execute("""SELECT id, type, libelle, date_op, montant FROM finance_mouvement WHERE libelle IS NOT NULL AND date_op >= %s
                   ORDER BY date_op""", (datetime.date.today() - datetime.timedelta(days=JOURS_PROPOSITION),))
    groupes = {}
    for mid, type_, libelle, d, montant in cur.fetchall():
        groupes.setdefault((type_, nom_de(libelle)), []).append((mid, d, float(montant)))
    out = []
    for (type_, motif), ops in groupes.items():
        jours = [d.day for _, d, _ in ops]
        comptes = {decaler(d, 1 if d.day >= A_PARTIR else 0) for _, d, _ in ops}
        if (not motif or (type_, motif) in regles or len(ops) < 3 or any(JUSQU_AU < j < A_PARTIR for j in jours)
                or min(jours) > JUSQU_AU or max(jours) < A_PARTIR or len(ops) > 1.25 * len(comptes)):
            continue
        out.append({"mouvement_id": ops[-1][0], "type": type_, "motif": motif, "nombre": len(ops),
                    "montant": round(sum(m for _, _, m in ops) / len(ops), 2), "derniere": ops[-1][1].isoformat()})
    return sorted(out, key=lambda x: -x["montant"])[:5]


def etat(cur):
    cur.execute("SELECT id, type, motif, a_partir FROM finance_mois_regle ORDER BY type DESC, motif")
    l = cur.fetchall()
    return {"regles": [{"id": i, "type": t, "motif": m, "a_partir": j} for i, t, m, j in l],
            "propositions": propositions(cur, {(t, m) for _, t, m, _ in l})}


@router.get("/api/finance/mois-regles")
def mois_regles():
    with connexion() as conn, conn.cursor() as cur:
        return etat(cur)


@router.post("/api/finance/mois-regles")
def mois_regle_creer(payload: dict = Body(...)):
    mid = finance._id_ou_none(payload.get("mouvement_id"))
    if mid is None:
        raise HTTPException(400, "Choisis une opération")
    with connexion() as conn, conn.cursor() as cur:
        motif = creer_regle(cur, mid)
        n = appliquer(cur)
        out = dict(etat(cur), motif=motif, changees=n)
        conn.commit()
    return out


@router.delete("/api/finance/mois-regles/{rid}")
def mois_regle_supprimer(rid: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT motif FROM finance_mois_regle WHERE id=%s", (rid,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "finance", f"Compté le mois suivant : {r[0]}", [("finance_mois_regle", [rid])],
                             acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM finance_mois_regle WHERE id=%s", (rid,))
        appliquer(cur)
        out = etat(cur)
        conn.commit()
    return out
