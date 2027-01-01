"""corbeille.py — Corbeille de 30 jours pour toutes les suppressions.

Quand on supprime quelque chose (objet, depense, recette, photo, dossier...),
le module concerne appelle ``mettre()`` juste avant la suppression :
  - les lignes de la base sont copiees en JSON (y compris les lignes liees qui
    partent avec, ex. les ingredients d'une recette, les sous-dossiers) ;
  - les fichiers sur disque sont DEPLACES dans /app/data/corbeille/<id>/ ;
  - les « liens » defaits par la suppression sont notes (ex. les depenses
    d'une categorie supprimee repassent en « sans categorie ») pour etre
    refaits a la restauration.
Restaurer remet les lignes avec leurs identifiants d'origine, les fichiers a
leur place et les liens. Au bout de 30 jours, l'element est efface pour de bon.

Lot 27 : la remise a niveau du compteur d'identifiants ne vise plus que les tables
qui ont une colonne « id ». Avant, restaurer une seance de sport echouait (erreur 500) :
sa serie (fit_serie) est identifiee par « seance_id ». Trouve par les tests automatiques.
"""
import datetime
import json
import os
import shutil

from fastapi import APIRouter, HTTPException

from db import connexion

router = APIRouter()

CORBEILLE_DIR = "/app/data/corbeille"
DUREE_JOURS = 30

# Libelles des modules, pour l'affichage.
MODULES = {"documents": "Documents", "objets": "Objets de valeur", "finance": "Finance",
           "frigo": "Frigo", "recettes": "Recettes", "macros": "Macros du jour", "agenda": "Agenda",
           "photos": "Photos", "compteurs": "Compteurs", "sport": "Sport", "notes": "Notes",
           "courses": "Liste de courses", "navi": "Navi", "livres": "Livres", "contacts": "Contacts"}


def _capturer(cur, table, ids, colonne="id"):
    """Lignes d'une table, en JSON, dans l'ordre des identifiants donnes."""
    if not ids:
        return []
    cur.execute(f"SELECT row_to_json(t) FROM {table} t WHERE {colonne} = ANY(%s) "
                f"ORDER BY array_position(%s, t.{colonne})", (list(ids), list(ids)))
    return [r[0] for r in cur.fetchall()]


def mettre(cur, module, libelle, captures, fichiers=(), liens=(), acteur="moi"):
    """Met un element a la corbeille, dans la transaction de la suppression.

    captures : [(table, [ids...]), ...] dans l'ordre de restauration (parents d'abord) ;
               (table, [ids...], colonne) si la cle n'est pas la colonne « id ».
    fichiers : chemins absolus a deplacer dans la corbeille.
    liens    : [(table, colonne, valeur, [ids...])] a refaire a la restauration
               (UPDATE table SET colonne=valeur WHERE id = ANY(ids)).
    Renvoie l'identifiant de l'element dans la corbeille.
    """
    lignes = [{"table": c[0], "lignes": _capturer(cur, *c)} for c in captures]
    cur.execute("""
        INSERT INTO corbeille (module, libelle, lignes, liens, acteur, expire_le)
        VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, now() + make_interval(days => %s)) RETURNING id
    """, (module, libelle[:300], json.dumps(lignes, default=str),
          json.dumps([{"table": t, "colonne": c, "valeur": v, "ids": list(ids)} for t, c, v, ids in liens if ids]),
          acteur[:120], DUREE_JOURS))
    cid = cur.fetchone()[0]
    deplaces = []
    if fichiers:
        dossier = os.path.join(CORBEILLE_DIR, str(cid))
        os.makedirs(dossier, exist_ok=True)
        for n, chemin in enumerate(fichiers):
            if not chemin or not os.path.exists(chemin):
                continue
            cible = os.path.join(dossier, f"{n:04d}_{os.path.basename(chemin)}")
            shutil.move(chemin, cible)
            deplaces.append({"origine": chemin, "corbeille": cible})
        cur.execute("UPDATE corbeille SET fichiers=%s::jsonb WHERE id=%s", (json.dumps(deplaces), cid))
    return cid


def acteur_de(request):
    """Qui supprime (« moi », « jeton:MonScript »...), pour l'affichage."""
    return getattr(getattr(request, "state", None), "acteur", None) or "moi"


def _effacer_fichiers(cid):
    shutil.rmtree(os.path.join(CORBEILLE_DIR, str(cid)), ignore_errors=True)


def purger():
    """Efface definitivement les elements de plus de 30 jours."""
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM corbeille WHERE expire_le < now() RETURNING id")
            ids = [r[0] for r in cur.fetchall()]
            conn.commit()
        for cid in ids:
            _effacer_fichiers(cid)
        if ids:
            print(f"Corbeille : {len(ids)} element(s) de plus de {DUREE_JOURS} jours efface(s)")
    except Exception as e:
        print("Corbeille : purge impossible :", e)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/corbeille")
def corbeille_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, module, libelle, acteur, supprime_le, expire_le,
                   COALESCE(jsonb_array_length(fichiers), 0)
            FROM corbeille ORDER BY supprime_le DESC
        """)
        rows = cur.fetchall()
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    return [{"id": r[0], "module": r[1], "module_libelle": MODULES.get(r[1], r[1]), "libelle": r[2],
             "acteur": r[3], "supprime_le": r[4].isoformat(), "expire_le": r[5].isoformat(),
             "jours_restants": max(0, (r[5] - maintenant).days), "nb_fichiers": r[6]} for r in rows]


@router.post("/api/corbeille/{cid}/restaurer")
def corbeille_restaurer(cid: int):
    with connexion() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT lignes, liens, fichiers, libelle FROM corbeille WHERE id=%s FOR UPDATE", (cid,))
            r = cur.fetchone()
            if not r:
                raise HTTPException(404, "Élément introuvable dans la corbeille.")
            lignes, liens, fichiers, libelle = r[0] or [], r[1] or [], r[2] or [], r[3]
            # Les fichiers d'origine ne doivent pas avoir ete recrees entre-temps.
            for f in fichiers:
                if os.path.exists(f["origine"]):
                    raise HTTPException(409, "Un fichier existe déjà à l'emplacement d'origine : restauration annulée.")
            try:
                for bloc in lignes:
                    table = bloc["table"]
                    for ligne in bloc["lignes"]:
                        cur.execute(f"INSERT INTO {table} SELECT * FROM json_populate_record(NULL::{table}, %s::json)",
                                    (json.dumps(ligne),))
                for l in liens:
                    cur.execute(f"UPDATE {l['table']} SET {l['colonne']}=%s WHERE id = ANY(%s)",
                                (l["valeur"], l["ids"]))
                # Par securite : le compteur d'identifiants de chaque table ne doit jamais
                # rester en dessous du plus grand identifiant present. Seulement pour les tables
                # qui ont une colonne « id » (fit_serie, par exemple, est identifiee par seance_id).
                for bloc in lignes:
                    cur.execute("SELECT pg_get_serial_sequence(%s, 'id') FROM information_schema.columns "
                                "WHERE table_schema = current_schema() AND table_name = %s AND column_name = 'id'",
                                (bloc["table"], bloc["table"]))
                    ligne_seq = cur.fetchone()
                    seq = ligne_seq[0] if ligne_seq else None
                    if seq:
                        cur.execute(f"SELECT setval(%s, GREATEST((SELECT COALESCE(max(id), 1) FROM {bloc['table']}), "
                                    f"(SELECT last_value FROM {seq})))", (seq,))
            except Exception as e:
                conn.rollback()
                msg = str(e).split("\n")[0]
                if "duplicate key" in msg or "unique" in msg.lower():
                    raise HTTPException(409, "Cet élément existe déjà (restauré auparavant ?).")
                if "foreign key" in msg.lower():
                    raise HTTPException(409, "L'élément parent n'existe plus (ex. dossier ou album supprimé) : "
                                             "restaure-le d'abord s'il est dans la corbeille.")
                raise HTTPException(500, "Restauration impossible : " + msg[:200])
            cur.execute("DELETE FROM corbeille WHERE id=%s", (cid,))
            # Fichiers remis en place AVANT la validation : en cas d'echec, la base est annulee.
            for f in fichiers:
                if os.path.exists(f["corbeille"]):
                    os.makedirs(os.path.dirname(f["origine"]), exist_ok=True)
                    shutil.move(f["corbeille"], f["origine"])
        conn.commit()
    _effacer_fichiers(cid)
    return {"ok": True, "libelle": libelle}


@router.delete("/api/corbeille/{cid}")
def corbeille_supprimer(cid: int):
    """Suppression definitive d'un element (avant les 30 jours)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM corbeille WHERE id=%s RETURNING id", (cid,))
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(404, "Élément introuvable dans la corbeille.")
    _effacer_fichiers(cid)
    return {"ok": True}


@router.delete("/api/corbeille")
def corbeille_vider():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM corbeille RETURNING id")
        ids = [r[0] for r in cur.fetchall()]
        conn.commit()
    for cid in ids:
        _effacer_fichiers(cid)
    return {"ok": True, "supprimes": len(ids)}
