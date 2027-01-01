"""compteurs.py — Compteurs : electricite et eau (releves d'index, conso, cout).

Principe : on releve periodiquement l'index affiche (kWh / m3).
La conso d'une periode = ecart d'index entre deux releves.
Cout = conso x prix_unitaire + part abonnement (prorata des jours).
Tarif simple (Base) + abonnement fixe mensuel, reglables dans l'interface.
"""
import datetime
from fastapi import APIRouter, Body, HTTPException, Request
from db import connexion
import corbeille
from commun import _lire_nombre

router = APIRouter()


COMPTEUR_TYPES = ("electricite", "eau")


def _compteur_tarifs():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT type, libelle, unite, prix_unitaire, abonnement_mensuel FROM compteur_tarif"
        )
        rows = cur.fetchall()
    return {
        r[0]: {
            "type": r[0], "libelle": r[1], "unite": r[2],
            "prix_unitaire": float(r[3]), "abonnement_mensuel": float(r[4]),
        }
        for r in rows
    }


def _compteur_releves_calcules(type_compteur):
    """Releves d'un type, du plus recent au plus ancien, chaque releve portant
    la conso et le cout de la periode ecoulee depuis le releve precedent."""
    tarifs = _compteur_tarifs()
    t = tarifs.get(type_compteur, {"prix_unitaire": 0.0, "abonnement_mensuel": 0.0})
    prix, abo = t["prix_unitaire"], t["abonnement_mensuel"]
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, date_releve, index_valeur, note FROM compteur_releve "
            "WHERE type=%s ORDER BY date_releve ASC, id ASC",
            (type_compteur,),
        )
        rows = cur.fetchall()
    items, prev = [], None
    for rid, d, idx, note in rows:
        idx = float(idx)
        item = {
            "id": rid, "date_releve": d.isoformat(), "index_valeur": idx,
            "note": note or "", "conso": None, "jours": None,
            "cout_conso": None, "cout_abo": None, "cout_total": None, "anomalie": False,
        }
        if prev is not None:
            conso = idx - prev["index"]
            jours = (d - prev["date"]).days
            item["jours"] = jours
            item["conso"] = conso
            if conso < 0:
                # Index en baisse (compteur change, saisie erronee...) : on signale, pas de cout.
                item["anomalie"] = True
            else:
                cout_conso = conso * prix
                cout_abo = abo * 12.0 / 365.0 * max(jours, 0)
                item["cout_conso"] = round(cout_conso, 2)
                item["cout_abo"] = round(cout_abo, 2)
                item["cout_total"] = round(cout_conso + cout_abo, 2)
        prev = {"index": idx, "date": d}
        items.append(item)
    items.reverse()  # plus recent en premier
    return items


@router.get("/api/compteurs/tarifs")
def compteurs_tarifs():
    return _compteur_tarifs()


@router.put("/api/compteurs/tarifs/{type_compteur}")
def compteurs_tarif_maj(type_compteur: str, payload: dict = Body(...)):
    if type_compteur not in COMPTEUR_TYPES:
        raise HTTPException(404, "Type de compteur inconnu")
    prix = _lire_nombre(payload.get("prix_unitaire"), 0) or 0
    abo = _lire_nombre(payload.get("abonnement_mensuel"), 0) or 0
    if prix < 0 or abo < 0:
        raise HTTPException(400, "Les tarifs ne peuvent pas etre negatifs")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE compteur_tarif SET prix_unitaire=%s, abonnement_mensuel=%s WHERE type=%s",
            (prix, abo, type_compteur),
        )
        conn.commit()
    return {"ok": True}


@router.get("/api/compteurs/releves/{type_compteur}")
def compteurs_releves(type_compteur: str):
    if type_compteur not in COMPTEUR_TYPES:
        raise HTTPException(404, "Type de compteur inconnu")
    return _compteur_releves_calcules(type_compteur)


@router.post("/api/compteurs/releves")
def compteurs_releve_ajout(payload: dict = Body(...)):
    type_compteur = (payload.get("type") or "").strip()
    if type_compteur not in COMPTEUR_TYPES:
        raise HTTPException(400, "Type de compteur inconnu")
    try:
        d = datetime.date.fromisoformat(str(payload.get("date_releve"))[:10])
    except (ValueError, TypeError):
        raise HTTPException(400, "Date de releve invalide")
    idx = _lire_nombre(payload.get("index_valeur"))
    if idx is None or idx < 0:
        raise HTTPException(400, "Index de compteur invalide")
    note = (payload.get("note") or "").strip() or None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO compteur_releve (type, date_releve, index_valeur, note) "
            "VALUES (%s,%s,%s,%s) RETURNING id",
            (type_compteur, d, idx, note),
        )
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id}


@router.patch("/api/compteurs/releves/{releve_id}")
def compteurs_releve_maj(releve_id: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "date_releve" in payload:
        try:
            valeurs.append(datetime.date.fromisoformat(str(payload["date_releve"])[:10]))
            champs.append("date_releve=%s")
        except (ValueError, TypeError):
            raise HTTPException(400, "Date de releve invalide")
    if "index_valeur" in payload:
        idx = _lire_nombre(payload["index_valeur"])
        if idx is None or idx < 0:
            raise HTTPException(400, "Index de compteur invalide")
        champs.append("index_valeur=%s"); valeurs.append(idx)
    if "note" in payload:
        champs.append("note=%s"); valeurs.append((payload.get("note") or "").strip() or None)
    if not champs:
        raise HTTPException(400, "Rien a mettre a jour")
    valeurs.append(releve_id)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE compteur_releve SET {', '.join(champs)} WHERE id=%s", valeurs)
        conn.commit()
    return {"ok": True}


@router.delete("/api/compteurs/releves/{releve_id}")
def compteurs_releve_suppr(releve_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT type, date_releve, index_valeur FROM compteur_releve WHERE id=%s", (releve_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "compteurs", f"Relevé {r[0]} du {r[1].strftime('%d/%m/%Y')} (index {float(r[2]):g})",
                             [("compteur_releve", [releve_id])], acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM compteur_releve WHERE id=%s", (releve_id,))
        conn.commit()
    return {"ok": True}
