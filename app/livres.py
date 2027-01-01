"""livres.py — Livres EPUB : bibliotheque et lecture (lot 39).

Un .epub est un zip qui contient des pages XHTML, des images et un sommaire. A l'ajout, le hub
le garde tel quel dans /app/data/livres, en lit le titre, l'auteur, la couverture, l'ordre des
chapitres et le sommaire, puis sert les chapitres un par un a la liseuse (/js/liseuse.js).

Securite : le contenu d'un livre vient d'ailleurs, il est traite comme non sur.
  - Un chapitre part en JSON (jamais comme une page web) : c'est la liseuse qui le nettoie
    (DOMPurify, ni script ni ressource exterieure) avant de l'afficher.
  - Seules les images et feuilles de style du livre sont servies telles quelles, en « sandbox ».
  - Tailles bornees (zip piege), livres proteges par DRM refuses avec un message clair.
  - Les pages lues ne sont pas gardees par le navigateur (no-store) : rien ne reste sur le telephone.

La place dans le livre est un chapitre + un nombre de caracteres depuis son debut : elle reste
juste quand on change d'appareil ou de taille de texte.
"""
import datetime
import hashlib
import html
import io
import json
import math
import os
import posixpath
import re
import uuid
import zipfile
import zlib
from urllib.parse import unquote
from xml.etree import ElementTree

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageOps

import corbeille
from db import connexion

router = APIRouter()

LIVRES_DIR = "/app/data/livres"
EPUB_MAX = 300 * 1024 * 1024            # taille maximale du .epub envoye
DECOMPRESSE_MAX = 1024 * 1024 * 1024    # taille totale une fois decompresse
ELEMENTS_MAX = 20000                    # fichiers dans le zip
TEXTE_MAX = 20 * 1024 * 1024            # un chapitre, un sommaire, une feuille de style
IMAGE_MAX = 60 * 1024 * 1024
SOMMAIRE_MAX = 2000

IMAGES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
          ".webp": "image/webp", ".svg": "image/svg+xml"}
SANDBOX = "sandbox; default-src 'none'; style-src 'unsafe-inline'"

# Brouillage de polices : ce n'est pas un DRM, le texte reste lisible.
POLICES_BROUILLEES = ("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC")
_ERREURS_ZIP = (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError)


# ---------------------------------------------------------------------------
# Lecture du fichier .epub
# ---------------------------------------------------------------------------
class EpubInvalide(Exception):
    """Fichier refuse ; le message est affiche tel quel."""


def _lire(z, nom, maximum):
    """Contenu d'un fichier du zip, sans jamais depasser la taille annoncee comme maximale."""
    with z.open(nom) as f:
        octets = f.read(maximum + 1)
    if len(octets) > maximum:
        raise EpubInvalide("Ce livre contient un fichier anormalement gros : il est refusé.")
    return octets


def _texte(octets):
    """Texte d'une page, selon son encodage (UTF-8 presque toujours)."""
    if octets[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return octets.decode("utf-16", "replace")
    m = re.search(rb"""(?:encoding|charset)\s*=\s*["']?([A-Za-z0-9_.:-]+)""", octets[:1024])
    encodage = m.group(1).decode("ascii") if m else "utf-8"
    try:
        return octets.decode("utf-8-sig" if encodage.lower() in ("utf-8", "utf8") else encodage, "replace")
    except LookupError:
        return octets.decode("utf-8", "replace")


def _entite(m):
    if m.group(1) in ("amp", "lt", "gt", "quot", "apos"):
        return m.group(0)
    return html.escape(html.unescape(m.group(0)))


def _xml(octets):
    """XML du livre, sans son DOCTYPE (aucune entite definie par le fichier n'est interpretee)."""
    t = re.sub(r"<\?xml[^>]*\?>", "", _texte(octets), count=1)
    t = re.sub(r"<!DOCTYPE[^>\[]*(\[.*?\]\s*)?>", "", t, count=1, flags=re.S | re.I)
    t = re.sub(r"&([A-Za-z][A-Za-z0-9]*);", _entite, t)
    return ElementTree.fromstring(t.strip())


def _nom(el):
    """Nom d'une balise sans son espace de noms."""
    return el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""


def _tous(racine, nom):
    return [e for e in racine.iter() if _nom(e) == nom]


def _contenu(el):
    return " ".join("".join(el.itertext()).split())


def _resoudre(base, lien):
    """(chemin dans le zip, ancre) d'un lien ecrit dans le fichier « base »."""
    chemin, _, ancre = (lien or "").partition("#")
    if not chemin:
        return base, unquote(ancre)
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(chemin))).lstrip("/"), unquote(ancre)


def _verifier_drm(z, noms):
    if "META-INF/license.lcpl" in noms or "META-INF/rights.xml" in noms:
        raise EpubInvalide("Ce livre est protégé par un DRM : le hub ne peut pas l'ouvrir. "
                           "Il faut une version sans protection.")
    if "META-INF/encryption.xml" not in noms:
        return
    for bloc in _tous(_xml(_lire(z, "META-INF/encryption.xml", TEXTE_MAX)), "encrypteddata"):
        methodes = [e.get("Algorithm", "") for e in _tous(bloc, "encryptionmethod")]
        if any(m not in POLICES_BROUILLEES for m in methodes):
            raise EpubInvalide("Ce livre est protégé par un DRM : le hub ne peut pas l'ouvrir. "
                               "Il faut une version sans protection.")


def _sommaire_nav(z, chemin):
    """Sommaire EPUB 3 : listes imbriquees de <nav epub:type="toc">."""
    navs = _tous(_xml(_lire(z, chemin, TEXTE_MAX)), "nav")
    toc = next((n for n in navs if any(k.rsplit("}", 1)[-1] == "type" and "toc" in v.split()
                                       for k, v in n.attrib.items())), navs[0] if navs else None)
    entrees = []

    def parcourir(liste, niveau):
        for li in liste:
            if _nom(li) != "li":
                continue
            for e in li:
                if _nom(e) == "a" and e.get("href"):
                    c, a = _resoudre(chemin, e.get("href"))
                    entrees.append({"titre": _contenu(e), "chemin": c, "ancre": a, "niveau": niveau})
                elif _nom(e) == "ol":
                    parcourir(e, niveau + 1)

    if toc is not None:
        for e in toc:
            if _nom(e) == "ol":
                parcourir(e, 0)
    return entrees


def _sommaire_ncx(z, chemin):
    """Sommaire EPUB 2 : fichier toc.ncx."""
    entrees = []

    def parcourir(noeud, niveau):
        for p in noeud:
            if _nom(p) != "navpoint":
                continue
            libelle = next((_contenu(e) for e in p if _nom(e) == "navlabel"), "")
            src = next((e.get("src") for e in p if _nom(e) == "content"), None)
            if src:
                c, a = _resoudre(chemin, src)
                entrees.append({"titre": libelle, "chemin": c, "ancre": a, "niveau": niveau})
            parcourir(p, niveau + 1)

    for carte in _tous(_xml(_lire(z, chemin, TEXTE_MAX)), "navmap"):
        parcourir(carte, 0)
    return entrees


def analyser(chemin_epub):
    """Titre, auteur, langue, chapitres, sommaire et image de couverture d'un .epub.
    Leve EpubInvalide avec un message lisible si le fichier ne peut pas etre lu."""
    try:
        with zipfile.ZipFile(chemin_epub) as z:
            return _analyser(z)
    except ElementTree.ParseError:
        raise EpubInvalide("Ce fichier EPUB est abîmé : sa description est illisible.")
    except _ERREURS_ZIP:
        raise EpubInvalide("Ce fichier n'est pas un EPUB lisible.")


def _analyser(z):
    infos = z.infolist()
    if len(infos) > ELEMENTS_MAX or sum(i.file_size for i in infos) > DECOMPRESSE_MAX:
        raise EpubInvalide("Ce livre est trop volumineux une fois décompressé.")
    noms = {i.filename for i in infos}
    if "META-INF/container.xml" not in noms:
        raise EpubInvalide("Ce fichier n'est pas un EPUB (description du livre absente).")
    _verifier_drm(z, noms)
    racines = _tous(_xml(_lire(z, "META-INF/container.xml", TEXTE_MAX)), "rootfile")
    opf = unquote(racines[0].get("full-path") or "") if racines else ""
    if opf not in noms:
        raise EpubInvalide("Ce fichier EPUB est abîmé : sa description est introuvable.")
    paquet = _xml(_lire(z, opf, TEXTE_MAX))

    meta = next(iter(_tous(paquet, "metadata")), paquet)
    titre = next((_contenu(e) for e in _tous(meta, "title") if _contenu(e)), "")
    auteurs = [_contenu(e) for e in _tous(meta, "creator") if _contenu(e)]
    langue = next((_contenu(e) for e in _tous(meta, "language") if _contenu(e)), "")

    manifeste = {}
    for it in _tous(paquet, "item"):
        if it.get("id") and it.get("href"):
            manifeste[it.get("id")] = {"chemin": _resoudre(opf, it.get("href"))[0],
                                       "type": (it.get("media-type") or "").lower(),
                                       "props": (it.get("properties") or "").split()}

    # Chapitres, dans l'ordre de lecture. Le « poids » (longueur du texte) sert au pourcentage lu.
    chapitres, vus = [], set()
    for ref in _tous(paquet, "itemref"):
        it = manifeste.get(ref.get("idref"))
        if not it or it["chemin"] in vus or it["chemin"] not in noms or "html" not in it["type"]:
            continue
        vus.add(it["chemin"])
        brut = _texte(_lire(z, it["chemin"], TEXTE_MAX))
        corps = re.sub(r"(?is)^.*?<body[^>]*>", "", brut, count=1)
        poids = len(" ".join(re.sub(r"<[^>]*>", " ", corps).split()))
        chapitres.append({"chemin": it["chemin"], "poids": max(poids, 1)})
    if not chapitres:
        raise EpubInvalide("Aucun chapitre lisible dans ce livre.")

    # Sommaire : un sommaire abime n'empeche pas de lire le livre.
    sommaire = []
    sources = [(_sommaire_nav, i["chemin"]) for i in manifeste.values() if "nav" in i["props"]]
    sources += [(_sommaire_ncx, i["chemin"]) for i in manifeste.values() if i["type"] == "application/x-dtbncx+xml"]
    for lire, chemin in sources:
        try:
            entrees = lire(z, chemin) if chemin in noms else []
        except (ElementTree.ParseError, EpubInvalide):
            continue
        sommaire = [{**e, "titre": e["titre"][:300] or "—"} for e in entrees if e["chemin"] in vus][:SOMMAIRE_MAX]
        if sommaire:
            break

    # Couverture : declaree (EPUB 3 ou 2), sinon une image qui s'appelle « cover ».
    images = [i for i in manifeste.values() if i["type"].startswith("image/") and i["chemin"] in noms]
    declaree = next((e.get("content") for e in _tous(meta, "meta") if e.get("name") == "cover"), None)
    choix = [i for i in images if "cover-image" in i["props"]]
    choix += [manifeste[declaree]] if declaree in manifeste and manifeste[declaree] in images else []
    choix += [i for i in images if re.search(r"cover|couv", i["chemin"], re.I)]
    couverture = None
    for i in choix:
        try:
            couverture = _vignette(_lire(z, i["chemin"], IMAGE_MAX))
            break
        except Exception:           # image illisible ou format non pris en charge (SVG) : on essaie la suivante
            continue
    return {"titre": titre[:300], "auteur": ", ".join(auteurs)[:300], "langue": langue[:20],
            "chapitres": chapitres, "sommaire": sommaire, "couverture": couverture}


def _vignette(octets):
    with Image.open(io.BytesIO(octets)) as im:
        im = ImageOps.exif_transpose(im)
        im.thumbnail((400, 600))
        sortie = io.BytesIO()
        im.convert("RGB").save(sortie, "JPEG", quality=84)
    return sortie.getvalue()


# ---------------------------------------------------------------------------
# Bibliotheque
# ---------------------------------------------------------------------------
_COLONNES = ("id, titre, auteur, langue, nom_original, taille, couverture IS NOT NULL, chapitre, caractere, "
             "pourcent, position_le, ajoute_le, termine_le")


def _fiche(r):
    iso = lambda d: d.isoformat() if d else None
    return {"id": r[0], "titre": r[1], "auteur": r[2], "langue": r[3], "nom_fichier": r[4], "taille": r[5],
            "couverture": r[6], "chapitre": r[7], "caractere": r[8], "pourcent": round(float(r[9]), 1),
            "position_le": iso(r[10]), "ajoute_le": iso(r[11]), "termine_le": iso(r[12])}


@router.get("/api/livres")
def livres_liste():
    """Tous les livres, le dernier lu (ou ajoute) en premier."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLONNES} FROM livre ORDER BY GREATEST(position_le, ajoute_le) DESC, id DESC")
        return [_fiche(r) for r in cur.fetchall()]


def _copier(source, cible):
    """Copie le fichier envoye en s'arretant a la taille maximale. Renvoie (taille, empreinte)."""
    h, taille = hashlib.sha256(), 0
    with open(cible, "wb") as out:
        for bloc in iter(lambda: source.read(1024 * 1024), b""):
            taille += len(bloc)
            if taille > EPUB_MAX:
                raise HTTPException(413, f"Livre trop volumineux ({EPUB_MAX // 1048576} Mo maximum).")
            h.update(bloc)
            out.write(bloc)
    return taille, h.hexdigest()


@router.post("/api/livres")
def livres_ajouter(file: UploadFile = File(...)):
    """Ajoute un .epub. Un livre deja present n'est pas ajoute deux fois (« deja »)."""
    os.makedirs(LIVRES_DIR, exist_ok=True)
    base = uuid.uuid4().hex
    nom_stockage, nom_couv = base + ".epub", None
    chemin = os.path.join(LIVRES_DIR, nom_stockage)
    garde = False
    try:
        taille, sha = _copier(file.file, chemin)
        with connexion() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_COLONNES} FROM livre WHERE sha256=%s", (sha,))
            r = cur.fetchone()
        if r:
            return {**_fiche(r), "deja": True}
        try:
            infos = analyser(chemin)
        except EpubInvalide as e:
            raise HTTPException(400, str(e))
        nom = os.path.basename((file.filename or "livre.epub").replace("\\", "/"))[:200]
        if infos["couverture"]:
            nom_couv = base + ".jpg"
            with open(os.path.join(LIVRES_DIR, nom_couv), "wb") as out:
                out.write(infos["couverture"])
        with connexion() as conn, conn.cursor() as cur:
            cur.execute(f"""
                INSERT INTO livre (titre, auteur, langue, nom_original, nom_stockage, taille, sha256,
                                   couverture, chapitres, sommaire)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                ON CONFLICT (sha256) DO NOTHING RETURNING {_COLONNES}
            """, (infos["titre"] or os.path.splitext(nom)[0], infos["auteur"], infos["langue"], nom, nom_stockage,
                  taille, sha, nom_couv, json.dumps(infos["chapitres"]),
                  json.dumps(infos["sommaire"])))
            r = cur.fetchone()
            garde = r is not None
            if not garde:                       # le meme livre envoye deux fois au meme instant
                cur.execute(f"SELECT {_COLONNES} FROM livre WHERE sha256=%s", (sha,))
                r = cur.fetchone()
            conn.commit()
        return {**_fiche(r), "deja": not garde}
    finally:
        if not garde:
            for n in (nom_stockage, nom_couv):
                if n and os.path.exists(os.path.join(LIVRES_DIR, n)):
                    os.remove(os.path.join(LIVRES_DIR, n))


def _ligne(livre_id, colonnes):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {colonnes} FROM livre WHERE id=%s", (livre_id,))
        r = cur.fetchone()
    if r is None:
        raise HTTPException(404, "Livre introuvable")
    return r


def _chemin_disque(nom):
    chemin = os.path.join(LIVRES_DIR, nom)
    if not os.path.exists(chemin):
        raise HTTPException(404, "Fichier du livre absent du disque")
    return chemin


@router.get("/api/livres/{livre_id}")
def livres_detail(livre_id: int):
    """Fiche du livre, chapitres et sommaire (chaque entree pointe vers un numero de chapitre)."""
    r = _ligne(livre_id, _COLONNES + ", chapitres, sommaire")
    numeros = {c["chemin"]: n for n, c in enumerate(r[-2])}
    return {**_fiche(r), "chapitres": r[-2],
            "sommaire": [{"titre": e["titre"], "ancre": e["ancre"], "niveau": e["niveau"],
                          "chapitre": numeros[e["chemin"]]} for e in r[-1] if e["chemin"] in numeros]}


@router.patch("/api/livres/{livre_id}")
def livres_modifier(livre_id: int, payload: dict = Body(...)):
    """Corrige le titre ou l'auteur, marque comme lu ou non lu (« termine »), ou repart du debut (« recommencer »)."""
    _ligne(livre_id, "id")
    champs, params = [], []
    if "titre" in payload:
        titre = str(payload["titre"] or "").strip()[:300]
        if not titre:
            raise HTTPException(400, "Le titre est vide")
        champs.append("titre=%s")
        params.append(titre)
    if "auteur" in payload:
        champs.append("auteur=%s")
        params.append(str(payload["auteur"] or "").strip()[:300])
    if payload.get("recommencer"):
        champs.append("chapitre=0, caractere=0, pourcent=0, position_le=now(), termine_le=NULL")
    elif "termine" in payload:
        champs.append("termine_le=" + ("COALESCE(termine_le, now())" if payload["termine"] else "NULL"))
    if not champs:
        raise HTTPException(400, "Rien à modifier")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE livre SET {', '.join(champs)} WHERE id=%s RETURNING {_COLONNES}", params + [livre_id])
        r = cur.fetchone()
        conn.commit()
    return _fiche(r)


@router.put("/api/livres/{livre_id}/position")
def livres_position(livre_id: int, payload: dict = Body(...)):
    """Retient la page lue. « le » (facultatif) : date d'une page lue sans reseau et envoyee plus tard ;
    elle est ignoree si un autre appareil a avance entre-temps."""
    nb_chapitres = _ligne(livre_id, "jsonb_array_length(chapitres)")[0]
    try:
        chapitre, caractere = int(payload.get("chapitre")), int(payload.get("caractere") or 0)
        pourcent = float(payload.get("pourcent") or 0)
        le = datetime.datetime.fromisoformat(str(payload["le"]).replace("Z", "+00:00")) if payload.get("le") else None
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, "Position invalide")
    if not (0 <= chapitre < nb_chapitres and 0 <= caractere < 2 ** 31 and math.isfinite(pourcent)):
        raise HTTPException(400, "Position invalide")
    if le is not None and le.tzinfo is None:
        le = le.replace(tzinfo=datetime.timezone.utc)
    pourcent = min(100.0, max(0.0, pourcent))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE livre SET chapitre=%s, caractere=%s, pourcent=%s, position_le=LEAST(COALESCE(%s, now()), now()),
                   termine_le = CASE WHEN %s >= 100 THEN COALESCE(termine_le, now()) ELSE termine_le END
            WHERE id=%s AND (%s::timestamptz IS NULL OR position_le IS NULL OR position_le < %s)
            RETURNING position_le
        """, (chapitre, caractere, pourcent, le, pourcent, livre_id, le, le))
        r = cur.fetchone()
        conn.commit()
    return {"ok": True, "retenue": r is not None, "position_le": r[0].isoformat() if r else None}


@router.delete("/api/livres/{livre_id}")
def livres_supprimer(livre_id: int, request: Request):
    """Met le livre a la corbeille (restaurable 30 jours, avec sa place)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT titre, nom_stockage, couverture FROM livre WHERE id=%s FOR UPDATE", (livre_id,))
        r = cur.fetchone()
        if r is None:
            raise HTTPException(404, "Livre introuvable")
        corbeille.mettre(cur, "livres", f"Livre « {r[0]} »", [("livre", [livre_id])],
                         fichiers=[os.path.join(LIVRES_DIR, n) for n in r[1:] if n],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM livre WHERE id=%s", (livre_id,))
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Contenu
# ---------------------------------------------------------------------------
@router.get("/api/livres/{livre_id}/couverture")
def livres_couverture(livre_id: int):
    nom = _ligne(livre_id, "couverture")[0]
    if not nom:
        raise HTTPException(404, "Ce livre n'a pas de couverture")
    return FileResponse(_chemin_disque(nom), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=300"})


@router.get("/api/livres/{livre_id}/fichier")
def livres_fichier(livre_id: int):
    """Le .epub d'origine."""
    nom, stockage = _ligne(livre_id, "nom_original, nom_stockage")
    return FileResponse(_chemin_disque(stockage), filename=nom, media_type="application/epub+zip")


def _extraire(stockage, nom, maximum):
    try:
        with zipfile.ZipFile(_chemin_disque(stockage)) as z:
            return _lire(z, nom, maximum)
    except KeyError:
        raise HTTPException(404, "Élément absent du livre")
    except EpubInvalide as e:
        raise HTTPException(413, str(e))
    except _ERREURS_ZIP:
        raise HTTPException(500, "Le fichier du livre est illisible")


@router.get("/api/livres/{livre_id}/chapitres/{numero}")
def livres_chapitre(livre_id: int, numero: int, reponse: Response):
    """Un chapitre, tel qu'il est dans le livre : la liseuse le nettoie avant de l'afficher."""
    stockage, chapitres = _ligne(livre_id, "nom_stockage, chapitres")
    if not 0 <= numero < len(chapitres):
        raise HTTPException(404, "Chapitre introuvable")
    chemin = chapitres[numero]["chemin"]
    reponse.headers["Cache-Control"] = "no-store"
    return {"numero": numero, "chemin": chemin, "html": _texte(_extraire(stockage, chemin, TEXTE_MAX))}


@router.get("/api/livres/{livre_id}/ressources/{chemin:path}")
def livres_ressource(livre_id: int, chemin: str):
    """Une image ou une feuille de style du livre, et rien d'autre."""
    ext = posixpath.splitext(chemin)[1].lower()
    if ext not in IMAGES and ext != ".css":
        raise HTTPException(415, "Seules les images et feuilles de style du livre sont servies")
    octets = _extraire(_ligne(livre_id, "nom_stockage")[0], chemin, IMAGE_MAX if ext in IMAGES else TEXTE_MAX)
    if ext == ".css":
        octets = _texte(octets).encode("utf-8")
    return Response(octets, media_type=IMAGES.get(ext, "text/css; charset=utf-8"),
                    headers={"Cache-Control": "no-store", "Content-Security-Policy": SANDBOX,
                             "X-Content-Type-Options": "nosniff"})
