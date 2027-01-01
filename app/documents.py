"""documents.py — Documents : dossiers, sous-dossiers et fichiers du coffre.

Lot 75 : la facture jointe a un objet de valeur se lit dans Maison, page Objets. Elle n'est plus montree ici,
ni le dossier qui ne contient que des factures de ce genre. Rien n'est supprime ni deplace : une facture dont
l'objet est supprime, ou dont le lien est retire, reapparait ici avec son dossier.
"""
import hashlib
import os, uuid, shutil
from fastapi import APIRouter, Body, UploadFile, File, HTTPException, Request
from fastapi.responses import FileResponse
from db import connexion
import corbeille
from commun import FICHIERS_DIR

router = APIRouter()


def _chemin(cur, dossier_id):
    chemin = []
    cur_id = dossier_id
    for _ in range(100):
        cur.execute("SELECT id, nom, parent_id FROM dossier WHERE id=%s", (cur_id,))
        row = cur.fetchone()
        if row is None:
            break
        chemin.append({"id": row[0], "nom": row[1]})
        if row[2] is None:
            break
        cur_id = row[2]
    chemin.reverse()
    return chemin


def masques(cur):
    """(fichiers, dossiers) a ne pas montrer : les factures liees a un objet, et les dossiers qui en contiennent
    sans rien contenir d'autre (sous-dossiers compris)."""
    cur.execute("SELECT f.id, f.dossier_id FROM fichier f "
                "WHERE f.id IN (SELECT facture_fichier_id FROM objet WHERE facture_fichier_id IS NOT NULL)")
    liees = cur.fetchall()
    if not liees:
        return set(), set()
    cur.execute("SELECT id, parent_id FROM dossier")
    parents = dict(cur.fetchall())

    def avec_parents(dossiers):
        vus = set()
        for d in dossiers:
            while d is not None and d not in vus:
                vus.add(d)
                d = parents.get(d)
        return vus

    factures = {f for f, _ in liees}
    cur.execute("SELECT DISTINCT dossier_id FROM fichier WHERE NOT (id = ANY(%s))", (list(factures),))
    autres = avec_parents(r[0] for r in cur.fetchall())
    return factures, avec_parents(d for _, d in liees) - autres


def _sous_dossiers(cur, parent_id, factures, caches):
    """Dossiers visibles sous parent_id (None = racine), avec le compte de ce qu'ils montrent."""
    cur.execute("""
        SELECT d.id, d.nom,
          (SELECT count(*) FROM dossier s WHERE s.parent_id = d.id AND NOT (s.id = ANY(%s))),
          (SELECT count(*) FROM fichier f WHERE f.dossier_id = d.id AND NOT (f.id = ANY(%s)))
        FROM dossier d WHERE d.parent_id IS NOT DISTINCT FROM %s AND NOT (d.id = ANY(%s)) ORDER BY lower(d.nom)
    """, (list(caches), list(factures), parent_id, list(caches)))
    return [{"id": r[0], "nom": r[1], "nb_sous": r[2], "nb_fichiers": r[3]} for r in cur.fetchall()]


@router.get("/api/dossiers")
def list_dossiers_racine():
    with connexion() as conn, conn.cursor() as cur:
        return _sous_dossiers(cur, None, *masques(cur))


@router.get("/api/dossiers/{dossier_id}/contenu")
def contenu_dossier(dossier_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, parent_id FROM dossier WHERE id=%s", (dossier_id,))
        d = cur.fetchone()
        if d is None:
            raise HTTPException(404, "Dossier introuvable")
        chemin = _chemin(cur, dossier_id)
        factures, caches = masques(cur)
        sous = _sous_dossiers(cur, dossier_id, factures, caches)
        cur.execute("""
            SELECT id, nom_original, taille, type_mime, created_at
            FROM fichier WHERE dossier_id=%s AND NOT (id = ANY(%s)) ORDER BY created_at DESC
        """, (dossier_id, list(factures)))
        fics = [{"id": r[0], "nom": r[1], "taille": r[2], "type_mime": r[3],
                 "created_at": r[4].isoformat()} for r in cur.fetchall()]
    return {"dossier": {"id": d[0], "nom": d[1], "parent_id": d[2]},
            "chemin": chemin, "sous_dossiers": sous, "fichiers": fics}


@router.post("/api/dossiers")
def create_dossier(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom du dossier est vide")
    parent_id = payload.get("parent_id")
    with connexion() as conn, conn.cursor() as cur:
        if parent_id is not None:
            cur.execute("SELECT 1 FROM dossier WHERE id=%s", (parent_id,))
            if cur.fetchone() is None:
                raise HTTPException(404, "Dossier parent introuvable")
        cur.execute("INSERT INTO dossier (nom, parent_id) VALUES (%s, %s) RETURNING id", (nom, parent_id))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id, "nom": nom, "parent_id": parent_id, "nb_sous": 0, "nb_fichiers": 0}


@router.delete("/api/dossiers/{dossier_id}")
def delete_dossier(dossier_id: int, request: Request):
    """Supprime un dossier et tout son contenu (va a la corbeille, restaurable 30 jours)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM dossier WHERE id=%s", (dossier_id,))
        d = cur.fetchone()
        if not d:
            raise HTTPException(404, "Dossier introuvable")
        # Arborescence, du dossier vers ses sous-dossiers (ordre de restauration).
        cur.execute("""
            WITH RECURSIVE arbre AS (
                SELECT id, 0 AS prof FROM dossier WHERE id=%s
                UNION ALL
                SELECT d.id, a.prof + 1 FROM dossier d JOIN arbre a ON d.parent_id = a.id
            )
            SELECT id FROM arbre ORDER BY prof, id
        """, (dossier_id,))
        dossiers = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT id, nom_stockage FROM fichier WHERE dossier_id = ANY(%s)", (dossiers,))
        fics = cur.fetchall()
        # Des factures que cette page ne montre pas partiraient avec le dossier : on refuse.
        cur.execute("SELECT nom FROM objet WHERE facture_fichier_id = ANY(%s) ORDER BY lower(nom)", ([f[0] for f in fics],))
        objets = [r[0] for r in cur.fetchall()]
        if objets:
            raise HTTPException(409, "Ce dossier contient aussi la facture de : " + ", ".join(objets[:5])
                                + (f" et {len(objets) - 5} autres" if len(objets) > 5 else "")
                                + " (Maison, Objets). Supprime ses fichiers un par un.")
        n_sous, n_fic = len(dossiers) - 1, len(fics)
        libelle = f"Dossier « {d[0]} »" + (f" · {n_fic} fichier{'s' if n_fic > 1 else ''}" if n_fic else "") + \
                  (f" · {n_sous} sous-dossier{'s' if n_sous > 1 else ''}" if n_sous else "")
        corbeille.mettre(cur, "documents", libelle,
                         [("dossier", dossiers), ("fichier", [f[0] for f in fics])],
                         fichiers=[os.path.join(FICHIERS_DIR, f[1]) for f in fics],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM dossier WHERE id=%s", (dossier_id,))
        conn.commit()
    return {"ok": True}


@router.post("/api/dossiers/{dossier_id}/fichiers")
def upload_fichier(dossier_id: int, file: UploadFile = File(...)):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM dossier WHERE id=%s", (dossier_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Dossier introuvable")
    ext = os.path.splitext(file.filename or "")[1]
    nom_stockage = f"{uuid.uuid4().hex}{ext}"
    chemin = os.path.join(FICHIERS_DIR, nom_stockage)
    with open(chemin, "wb") as out:
        shutil.copyfileobj(file.file, out)
    taille = os.path.getsize(chemin)
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO fichier (dossier_id, nom_original, nom_stockage, taille, type_mime, sha256)
            VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
        """, (dossier_id, file.filename, nom_stockage, taille, file.content_type, h.hexdigest()))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id, "nom": file.filename, "taille": taille}


@router.get("/api/fichiers/{fichier_id}/download")
def download_fichier(fichier_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom_original, nom_stockage, type_mime FROM fichier WHERE id=%s", (fichier_id,))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(404, "Fichier introuvable")
    nom_original, nom_stockage, type_mime = row
    chemin = os.path.join(FICHIERS_DIR, nom_stockage)
    if not os.path.exists(chemin):
        raise HTTPException(404, "Fichier absent du disque")
    return FileResponse(chemin, filename=nom_original,
                        media_type=type_mime or "application/octet-stream")


# Apercu dans le navigateur : seuls des formats surs sont affiches tels quels.
# Les pages web et images SVG (qui pourraient contenir du script) sont montrees
# comme du texte brut ; les autres formats (Word, Excel...) se telechargent.
APERCU_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "gif": "image/gif", "bmp": "image/bmp",
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg", "wav": "audio/wav",
    "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime",
}
APERCU_TEXTE = {"txt", "md", "csv", "json", "log", "xml", "yml", "yaml", "ini", "conf", "cfg",
                "py", "sh", "js", "css", "html", "htm", "svg", "sql", "toml", "env"}


@router.get("/api/fichiers/{fichier_id}/apercu")
def apercu_fichier(fichier_id: int):
    """Le fichier, servi pour etre affiche dans la page (et non telecharge)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom_original, nom_stockage FROM fichier WHERE id=%s", (fichier_id,))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(404, "Fichier introuvable")
    chemin = os.path.join(FICHIERS_DIR, row[1])
    if not os.path.exists(chemin):
        raise HTTPException(404, "Fichier absent du disque")
    ext = os.path.splitext(row[0] or "")[1].lower().lstrip(".")
    if ext in APERCU_TEXTE:
        media = "text/plain; charset=utf-8"
    elif ext in APERCU_TYPES:
        media = APERCU_TYPES[ext]
    else:
        raise HTTPException(415, "Pas d'aperçu pour ce format : télécharge le fichier.")
    entetes = {"Content-Disposition": "inline", "Cache-Control": "private, max-age=300"}
    if ext != "pdf":
        # Ceinture et bretelles : rien d'executable dans ce qui est affiche.
        entetes["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'"
    return FileResponse(chemin, media_type=media, headers=entetes)


@router.delete("/api/fichiers/{fichier_id}")
def delete_fichier(fichier_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom_stockage, nom_original FROM fichier WHERE id=%s", (fichier_id,))
        row = cur.fetchone()
        if row:
            corbeille.mettre(cur, "documents", f"Fichier « {row[1]} »", [("fichier", [fichier_id])],
                             fichiers=[os.path.join(FICHIERS_DIR, row[0])], acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM fichier WHERE id=%s", (fichier_id,))
            conn.commit()
    return {"ok": True}
