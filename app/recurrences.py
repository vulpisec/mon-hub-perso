"""recurrences.py — Operations financieres qui reviennent chaque mois.

Loyer, abonnements, assurances, salaire... : une operation recurrente cree
toute seule le mouvement correspondant le jour prevu de chaque mois (le
dernier jour du mois s'il est plus court, ex. le 31 -> 30 avril). Le
mouvement cree est un mouvement normal (modifiable, supprimable) relie a sa
recurrence. Verification au demarrage puis toutes les heures ; un mois deja
genere ne l'est jamais deux fois. Un mois manque (serveur eteint) est rattrape.
"""
import calendar
import datetime
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import finance_mois
from commun import _lire_nombre
import corbeille

router = APIRouter()
_verrou = threading.Lock()


def _jour_effectif(annee, mois, jour):
    return datetime.date(annee, mois, min(jour, calendar.monthrange(annee, mois)[1]))


def _mois_suivant(d):
    return datetime.date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def generer(aujourd_hui=None):
    """Cree les mouvements dus. Renvoie le nombre de mouvements crees."""
    auj = aujourd_hui or datetime.date.today()
    crees = 0
    with _verrou, connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, type, montant, libelle, categorie_id, jour_du_mois, debut, fin, dernier_mois
                       FROM finance_recurrence WHERE actif FOR UPDATE""")
        for rid, typ, montant, libelle, cat, jour, debut, fin, dernier in cur.fetchall():
            # Premier mois a examiner : celui qui suit le dernier genere, sinon celui du debut.
            mois = _mois_suivant(dernier) if dernier else debut.replace(day=1)
            garde = 0
            while garde < 24:
                garde += 1
                date_op = _jour_effectif(mois.year, mois.month, jour)
                if date_op > auj or (fin and date_op > fin):
                    break
                if date_op >= debut:
                    cur.execute("""INSERT INTO finance_mouvement (type, montant, categorie_id, libelle, date_op, recurrence_id)
                                   VALUES (%s,%s,%s,%s,%s,%s)""", (typ, montant, cat, libelle, date_op, rid))
                    crees += 1
                cur.execute("UPDATE finance_recurrence SET dernier_mois=%s WHERE id=%s", (mois, rid))
                mois = _mois_suivant(mois)
        finance_mois.appliquer(cur)
        conn.commit()
    if crees:
        print(f"Finance : {crees} operation(s) recurrente(s) ajoutee(s)")
    return crees


def boucle():
    time.sleep(30)
    while True:
        try:
            generer()
        except Exception as e:
            print("Finance : erreur des operations recurrentes :", e)
        time.sleep(3600)


def _ligne(r):
    return {"id": r[0], "type": r[1], "montant": float(r[2]), "libelle": r[3], "categorie_id": r[4],
            "categorie_nom": r[5], "jour_du_mois": r[6], "debut": r[7].isoformat(),
            "fin": r[8].isoformat() if r[8] else None, "actif": r[9],
            "prochaine": _prochaine(r[6], r[7], r[8], r[10], r[9])}


def _prochaine(jour, debut, fin, dernier, actif):
    if not actif:
        return None
    mois = _mois_suivant(dernier) if dernier else debut.replace(day=1)
    for _ in range(24):
        d = _jour_effectif(mois.year, mois.month, jour)
        if fin and d > fin:
            return None
        if d >= debut and d >= datetime.date.today():
            return d.isoformat()
        mois = _mois_suivant(mois)
    return None


_SELECT = """SELECT r.id, r.type, r.montant, r.libelle, r.categorie_id, c.nom, r.jour_du_mois, r.debut, r.fin,
                    r.actif, r.dernier_mois
             FROM finance_recurrence r LEFT JOIN finance_categorie c ON c.id = r.categorie_id"""


@router.get("/api/finance/recurrences")
def recurrences_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(_SELECT + " ORDER BY r.type DESC, r.jour_du_mois, r.id")
        lignes = [_ligne(r) for r in cur.fetchall()]
    mensuel = sum(x["montant"] * (1 if x["type"] == "revenu" else -1) for x in lignes if x["actif"])
    return {"recurrences": lignes, "solde_mensuel": round(mensuel, 2)}


@router.post("/api/finance/recurrences")
def recurrences_ajouter(payload: dict = Body(...)):
    typ = payload.get("type")
    if typ not in ("depense", "revenu"):
        raise HTTPException(400, "Type invalide (depense ou revenu).")
    montant = _lire_nombre(payload.get("montant"))
    if not montant or montant <= 0:
        raise HTTPException(400, "Montant invalide.")
    libelle = " ".join((payload.get("libelle") or "").split())[:120]
    if not libelle:
        raise HTTPException(400, "Donne un libellé (ex. Loyer, Salaire).")
    try:
        jour = int(payload.get("jour_du_mois"))
        assert 1 <= jour <= 31
    except (TypeError, ValueError, AssertionError):
        raise HTTPException(400, "Jour du mois invalide (1 à 31).")
    try:
        debut = datetime.date.fromisoformat(str(payload.get("debut"))[:10]) if payload.get("debut") else datetime.date.today()
        fin = datetime.date.fromisoformat(str(payload.get("fin"))[:10]) if payload.get("fin") else None
    except ValueError:
        raise HTTPException(400, "Date invalide.")
    cat = payload.get("categorie_id") if typ == "depense" else None
    cat = int(cat) if cat not in (None, "") else None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO finance_recurrence (type, montant, libelle, categorie_id, jour_du_mois, debut, fin)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (typ, montant, libelle, cat, jour, debut, fin))
        rid = cur.fetchone()[0]
        conn.commit()
    crees = generer()          # si le jour est deja passe ce mois-ci, le mouvement est cree tout de suite
    return {"id": rid, "crees": crees}


@router.patch("/api/finance/recurrences/{rid}")
def recurrences_modifier(rid: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "actif" in payload:
        champs.append("actif=%s"); valeurs.append(bool(payload["actif"]))
    if "montant" in payload:
        m = _lire_nombre(payload["montant"])
        if not m or m <= 0:
            raise HTTPException(400, "Montant invalide.")
        champs.append("montant=%s"); valeurs.append(m)
    if not champs:
        raise HTTPException(400, "Rien à modifier.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE finance_recurrence SET {', '.join(champs)} WHERE id=%s RETURNING id", valeurs + [rid])
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(404, "Opération récurrente introuvable.")
    return {"ok": True}


@router.delete("/api/finance/recurrences/{rid}")
def recurrences_supprimer(rid: int, request: Request):
    """Arrete la recurrence. Les mouvements deja crees restent (ce sont des depenses reelles).

    Elle va a la corbeille ; restauree, elle retrouve ses mouvements et rattrape les mois manques."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT libelle FROM finance_recurrence WHERE id=%s FOR UPDATE", (rid,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Opération récurrente introuvable.")
        cur.execute("SELECT id FROM finance_mouvement WHERE recurrence_id=%s", (rid,))
        mouvements = [m[0] for m in cur.fetchall()]
        corbeille.mettre(cur, "finance", f"Opération récurrente « {r[0]} »", [("finance_recurrence", [rid])],
                         liens=[("finance_mouvement", "recurrence_id", rid, mouvements)],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_recurrence WHERE id=%s", (rid,))
        conn.commit()
    return {"ok": True}
