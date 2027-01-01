"""objets.py — Objets de valeur : inventaire (quantite, prix, utile).

Lot 32 : achat et garantie d'un objet (date d'achat, magasin, n° de serie, duree de garantie,
note) et sa facture. La facture est un fichier du coffre a documents (rangee dans
« Factures/<annee d'achat> »), liee a l'objet : elle se lit ici, et n'est plus montree dans
Documents tant que le lien existe (lot 75, documents.masques). Retirer la facture
d'un objet ne supprime pas le fichier (il reste dans le coffre). Fin de garantie proche
(30 jours) : alerte « attention » (alertes.py).
"""
import calendar
import datetime
import hashlib
import os
import uuid

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile

import corbeille
from commun import FICHIERS_DIR
from db import connexion

router = APIRouter()

GARANTIE_DEFAUT_MOIS = 24          # garantie legale de conformite en France (biens neufs)
GARANTIE_ALERTE_JOURS = 30
TAILLE_FACTURE_MAX = 30 * 1024 * 1024

_COLS = ("o.id, o.nom, o.quantite, o.prix, o.utile, o.created_at, o.date_achat, o.magasin, o.numero_serie, "
         "o.garantie_mois, o.note, o.facture_fichier_id, f.nom_original")


def ajouter_mois(jour, mois):
    """Date + n mois (31 janvier + 1 mois -> 28 ou 29 fevrier)."""
    m = jour.month - 1 + mois
    annee, mois_ = jour.year + m // 12, m % 12 + 1
    return datetime.date(annee, mois_, min(jour.day, calendar.monthrange(annee, mois_)[1]))


def fin_garantie(date_achat, garantie_mois):
    if not date_achat or garantie_mois is None:
        return None
    return ajouter_mois(date_achat, garantie_mois)


def _objet_to_dict(r):
    fin = fin_garantie(r[6], r[9])
    etat = None
    if fin:
        reste = (fin - datetime.date.today()).days
        etat = "expiree" if reste < 0 else ("bientot" if reste <= GARANTIE_ALERTE_JOURS else "active")
    return {"id": r[0], "nom": r[1], "quantite": r[2],
            "prix": float(r[3]) if r[3] is not None else None,
            "utile": r[4], "created_at": r[5].isoformat(),
            "date_achat": r[6].isoformat() if r[6] else None, "magasin": r[7] or "",
            "numero_serie": r[8] or "", "garantie_mois": r[9], "note": r[10] or "",
            "garantie_fin": fin.isoformat() if fin else None, "garantie_etat": etat,
            "facture": {"id": r[11], "nom": r[12] or "facture"} if r[11] else None}


def _lire_quantite(valeur, defaut=1):
    try:
        q = int(valeur)
    except (TypeError, ValueError):
        return defaut
    return q if q >= 1 else 1


def _lire_prix(valeur):
    if valeur in ("", None):
        return None
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return None


def _lire_achat(payload):
    """Champs d'achat et de garantie presents dans payload -> {colonne: valeur}."""
    c = {}
    if "date_achat" in payload:
        v = payload.get("date_achat")
        if v in ("", None):
            c["date_achat"] = None
        else:
            try:
                d = datetime.date.fromisoformat(str(v)[:10])
            except ValueError:
                raise HTTPException(400, "Date d'achat invalide (AAAA-MM-JJ).")
            if d > datetime.date.today() + datetime.timedelta(days=1):
                raise HTTPException(400, "La date d'achat est dans le futur.")
            c["date_achat"] = d
    if "garantie_mois" in payload:
        v = payload.get("garantie_mois")
        if v in ("", None):
            c["garantie_mois"] = None
        else:
            try:
                m = int(float(str(v).replace(",", ".")))
            except ValueError:
                raise HTTPException(400, "Durée de garantie invalide (en mois).")
            if not 0 <= m <= 600:
                raise HTTPException(400, "Durée de garantie : de 0 à 600 mois.")
            c["garantie_mois"] = m
    for cle, maxi in (("magasin", 120), ("numero_serie", 120), ("note", 2000)):
        if cle in payload:
            c[cle] = (str(payload.get(cle) or "").strip()[:maxi]) or None
    return c


def _lire(cur, objet_id):
    cur.execute(f"SELECT {_COLS} FROM objet o LEFT JOIN fichier f ON f.id = o.facture_fichier_id WHERE o.id=%s",
                (objet_id,))
    r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Objet introuvable.")
    return _objet_to_dict(r)


@router.get("/api/objets")
def list_objets():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM objet o LEFT JOIN fichier f ON f.id = o.facture_fichier_id "
                    "ORDER BY o.created_at DESC")
        rows = cur.fetchall()
    return [_objet_to_dict(r) for r in rows]


@router.post("/api/objets")
def create_objet(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de l'objet est vide")
    quantite = _lire_quantite(payload.get("quantite", 1))
    prix = _lire_prix(payload.get("prix"))
    utile = bool(payload.get("utile", True))
    achat = _lire_achat(payload)
    if achat.get("date_achat") and "garantie_mois" not in achat:
        achat["garantie_mois"] = GARANTIE_DEFAUT_MOIS
    cols = ["nom", "quantite", "prix", "utile"] + list(achat)
    vals = [nom, quantite, prix, utile] + list(achat.values())
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO objet ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id", vals)
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id}


@router.patch("/api/objets/{objet_id}")
def update_objet(objet_id: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "nom" in payload:
        nom = (payload.get("nom") or "").strip()
        if nom:
            champs.append("nom=%s"); valeurs.append(nom)
    if "quantite" in payload:
        champs.append("quantite=%s"); valeurs.append(_lire_quantite(payload["quantite"]))
    if "prix" in payload:
        champs.append("prix=%s"); valeurs.append(_lire_prix(payload["prix"]))
    if "utile" in payload:
        champs.append("utile=%s"); valeurs.append(bool(payload["utile"]))
    for cle, v in _lire_achat(payload).items():
        champs.append(f"{cle}=%s"); valeurs.append(v)
    if not champs:
        raise HTTPException(400, "Rien a mettre a jour")
    valeurs.append(objet_id)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE objet SET {', '.join(champs)} WHERE id=%s", valeurs)
        conn.commit()
    return {"ok": True}


@router.delete("/api/objets/{objet_id}")
def delete_objet(objet_id: int, request: Request):
    # La facture n'est pas supprimee : c'est un fichier du coffre a documents.
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM objet WHERE id=%s", (objet_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "objets", f"Objet « {r[0]} »", [("objet", [objet_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM objet WHERE id=%s", (objet_id,))
        conn.commit()
    return {"ok": True}


def _nom_fichier(nom_objet, ext):
    propre = "".join("-" if c in '\\/:*?"<>|#' else c for c in nom_objet).strip(" .") or "Objet"
    return f"{propre[:80]} - facture{ext}"


@router.post("/api/objets/{objet_id}/facture")
def objet_facture(objet_id: int, file: UploadFile = File(...)):
    """Joint une facture : rangee dans le coffre (« Factures/<annee d'achat> »), puis liee a l'objet.
    Une facture deja liee reste dans le coffre (seul le lien change)."""
    import depot     # dossier « A/B » cree au besoin, comme le depot automatique
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, date_achat FROM objet WHERE id=%s", (objet_id,))
        o = cur.fetchone()
    if not o:
        raise HTTPException(404, "Objet introuvable.")
    ext = os.path.splitext(file.filename or "")[1].lower()[:10] or ".pdf"
    nom_stockage = f"{uuid.uuid4().hex}{ext}"
    chemin = os.path.join(FICHIERS_DIR, nom_stockage)
    h, taille = hashlib.sha256(), 0
    try:
        with open(chemin, "wb") as out:
            for bloc in iter(lambda: file.file.read(1024 * 1024), b""):
                taille += len(bloc)
                if taille > TAILLE_FACTURE_MAX:
                    raise HTTPException(400, "Facture trop lourde (30 Mo au plus).")
                h.update(bloc)
                out.write(bloc)
        if taille == 0:
            raise HTTPException(400, "Fichier vide.")
        annee = (o[1] or datetime.date.today()).year
        with connexion() as conn, conn.cursor() as cur:
            dossier_id = depot._dossier(cur, f"Factures/{annee}")
            nom = _nom_fichier(o[0], ext)
            cur.execute("""INSERT INTO fichier (dossier_id, nom_original, nom_stockage, taille, type_mime, sha256)
                           VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (dossier_id, nom, nom_stockage, taille, file.content_type, h.hexdigest()))
            fid = cur.fetchone()[0]
            cur.execute("UPDATE objet SET facture_fichier_id=%s WHERE id=%s", (fid, objet_id))
            conn.commit()
            return {"facture": {"id": fid, "nom": nom}, "dossier": f"Factures/{annee}", "objet": _lire(cur, objet_id)}
    except BaseException:
        if os.path.exists(chemin):
            os.remove(chemin)
        raise


@router.post("/api/objets/{objet_id}/facture/detacher")
def objet_facture_detacher(objet_id: int):
    """Retire le lien vers la facture (le fichier reste dans le coffre a documents)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE objet SET facture_fichier_id=NULL WHERE id=%s RETURNING id", (objet_id,))
        if not cur.fetchone():
            raise HTTPException(404, "Objet introuvable.")
        conn.commit()
    return {"ok": True}


def garanties_a_signaler(cur):
    """Pour alertes.py : objets dont la garantie se termine dans 30 jours ou moins (pas encore finie)."""
    cur.execute("SELECT id, nom, date_achat, garantie_mois FROM objet "
                "WHERE date_achat IS NOT NULL AND garantie_mois IS NOT NULL AND garantie_mois > 0")
    out = []
    auj = datetime.date.today()
    for oid, nom, achat, mois in cur.fetchall():
        fin = fin_garantie(achat, mois)
        if fin and 0 <= (fin - auj).days <= GARANTIE_ALERTE_JOURS:
            out.append({"id": oid, "nom": nom, "fin": fin})
    return out
