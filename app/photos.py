"""photos.py — Photos & videos : import, miniatures, EXIF/GPS, carte, albums."""
import os, uuid, shutil, datetime, json, re, hashlib
import subprocess
import time
import urllib.request, urllib.parse, urllib.error
from fastapi import APIRouter, Body, UploadFile, File, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse, Response
from PIL import Image, ImageOps
from db import connexion
import corbeille
from commun import PHOTOS_DIR, MINIATURES_DIR

router = APIRouter()


PHOTO_EXTS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
VIDEO_EXTS = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
MEDIA_EXTS = {**PHOTO_EXTS, **VIDEO_EXTS}


def _exif_infos(img):
    """Extrait (date de prise de vue, latitude, longitude) de l'EXIF d'une image.
    Chaque champ vaut None s'il est absent ou illisible — jamais d'exception."""
    prise = lat = lon = None
    try:
        ex = img.getexif()
    except Exception:
        return None, None, None
    # Date : DateTimeOriginal (36867) / DateTimeDigitized (36868) vivent dans l'IFD Exif
    # (0x8769) ; DateTime (306) est a la racine. On prend la premiere disponible.
    try:
        ifd_exif = dict(ex.get_ifd(0x8769))
    except Exception:
        ifd_exif = {}
    for source, tag in ((ifd_exif, 36867), (ifd_exif, 36868), (ex, 306)):
        try:
            brut = source.get(tag)
            if brut:
                prise = datetime.datetime.strptime(str(brut).strip()[:19], "%Y:%m:%d %H:%M:%S")
                break
        except Exception:
            continue
    # GPS : IFD 0x8825 — degres/minutes/secondes + hemisphere (N/S, E/W)
    try:
        gps = dict(ex.get_ifd(0x8825))
        def dms(valeurs, ref):
            d, m, s = (float(v) for v in valeurs)
            deg = d + m / 60 + s / 3600
            return -deg if str(ref).upper() in ("S", "W") else deg
        if 2 in gps and 4 in gps:
            la = dms(gps[2], gps.get(1, "N"))
            lo = dms(gps[4], gps.get(3, "E"))
            # (0,0) = EXIF vide chez certains appareils ; hors bornes = corrompu
            if (la, lo) != (0.0, 0.0) and -90 <= la <= 90 and -180 <= lo <= 180:
                lat, lon = round(la, 6), round(lo, 6)
    except Exception:
        pass
    return prise, lat, lon


def _parse_date_video(v):
    """Convertit une date de metadonnee video en datetime naif (heure locale)."""
    v = str(v).strip()
    essais = (
        "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
    )
    for f in essais:
        try:
            d = datetime.datetime.strptime(v, f)
            if f.endswith("Z"):
                d = d.replace(tzinfo=datetime.timezone.utc)
            if d.tzinfo is not None:
                # Converti dans le fuseau du conteneur (TZ, Europe/Paris), comme les photos (EXIF = heure locale).
                d = d.astimezone().replace(tzinfo=None)
            if d.year > 1990:
                return d
        except ValueError:
            continue
    return None


def _parse_iso6709(v):
    """Extrait (lat, lon) d'une chaine ISO 6709, ex. '+37.7749-122.4194+000/'."""
    m = re.match(r"\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", str(v))
    if not m:
        return None
    try:
        la, lo = float(m.group(1)), float(m.group(2))
    except ValueError:
        return None
    if (la, lo) == (0.0, 0.0) or not (-90 <= la <= 90 and -180 <= lo <= 180):
        return None
    return round(la, 6), round(lo, 6)


def _video_infos(chemin):
    """(date, latitude, longitude, duree_s) d'une video via ffprobe.
    Chaque champ vaut None si absent/illisible ou si ffprobe est indisponible."""
    prise = lat = lon = duree = None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", chemin],
            capture_output=True, text=True, timeout=30,
        )
        meta = json.loads(out.stdout or "{}")
    except Exception:
        return None, None, None, None
    fmt = meta.get("format", {}) or {}
    tags = {str(k).lower(): v for k, v in (fmt.get("tags") or {}).items()}
    try:
        duree = round(float(fmt.get("duration")), 1)
    except (TypeError, ValueError):
        duree = None
    for cle in ("creation_time", "com.apple.quicktime.creationdate", "date"):
        if tags.get(cle):
            prise = _parse_date_video(tags[cle])
            if prise:
                break
    for cle in ("com.apple.quicktime.location.iso6709", "location", "location-eng"):
        if tags.get(cle):
            g = _parse_iso6709(tags[cle])
            if g:
                lat, lon = g
                break
    return prise, lat, lon, duree


def _video_miniature(chemin_video, chemin_sortie):
    """Extrait une image d'apercu (JPEG, max 480 px de large) via ffmpeg.
    Ecrit d'abord un .jpg temporaire (pour forcer le format image) puis le renomme.
    Retourne True si reussi, False sinon (ffmpeg absent, video illisible...)."""
    tmp = chemin_sortie + ".jpg"
    ok = False
    for ss in ("1", "0"):
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-ss", ss, "-i", chemin_video,
                 "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "3", tmp],
                capture_output=True, timeout=60,
            )
            if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                ok = True
                break
        except Exception:
            continue
    if ok:
        try:
            os.replace(tmp, chemin_sortie)
        except OSError:
            ok = False
    if not ok:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return ok


def _servir_media(request, chemin, media_type):
    """Sert un fichier en gerant l'en-tete Range (206) — indispensable pour que la
    lecture video permette l'avance rapide. Sans Range, sert le fichier entier."""
    plage = request.headers.get("range")
    if not plage:
        return FileResponse(chemin, media_type=media_type)
    taille = os.path.getsize(chemin)
    try:
        valeurs = plage.split("=", 1)[1]
        debut_s, _, fin_s = valeurs.partition("-")
        debut = int(debut_s) if debut_s else 0
        fin = int(fin_s) if fin_s else taille - 1
    except (ValueError, IndexError):
        return FileResponse(chemin, media_type=media_type)
    fin = min(fin, taille - 1)
    if debut > fin or debut >= taille:
        return Response(status_code=416, headers={"Content-Range": "bytes */%d" % taille})
    longueur = fin - debut + 1

    def flux():
        with open(chemin, "rb") as f:
            f.seek(debut)
            reste = longueur
            while reste > 0:
                bloc = f.read(min(65536, reste))
                if not bloc:
                    break
                reste -= len(bloc)
                yield bloc

    entetes = {
        "Content-Range": "bytes %d-%d/%d" % (debut, fin, taille),
        "Accept-Ranges": "bytes",
        "Content-Length": str(longueur),
    }
    return StreamingResponse(flux(), status_code=206, media_type=media_type, headers=entetes)


@router.get("/api/photos")
def list_photos(limit: int = 120, offset: int = 0, album_id: int = 0, non_classe: int = 0, sans_lieu: int = 0, ignore: int = 0):
    """Liste paginee des medias, triee par date. Filtres optionnels :
    non_classe=1 -> medias sans album ; album_id=N -> medias de l'album N ;
    sans_lieu=1 -> a geolocaliser (aucun GPS et pas mis au casier) ;
    ignore=1 -> casier « sans lieu volontaire ». Retourne {items, total}."""
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    conditions, params = [], []
    if non_classe:
        conditions.append("album_id IS NULL")
    elif album_id:
        conditions.append("album_id = %s")
        params.append(album_id)
    if sans_lieu:
        conditions.append("latitude IS NULL AND lieu_ignore = false")
    if ignore:
        conditions.append("lieu_ignore = true")
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM photo " + where, params)
        total = cur.fetchone()[0]
        cur.execute(
            "SELECT id, nom_origine, prise_le, latitude, longitude, type, duree_s, album_id "
            "FROM photo " + where +
            " ORDER BY prise_le DESC NULLS LAST, id DESC LIMIT %s OFFSET %s",
            params + [limit, offset],
        )
        rows = cur.fetchall()
    items = [{"id": r[0], "nom": r[1] or "",
              "prise_le": r[2].isoformat() if r[2] else None,
              "latitude": r[3], "longitude": r[4],
              "type": r[5] or "photo",
              "duree_s": float(r[6]) if r[6] is not None else None,
              "album_id": r[7]} for r in rows]
    return {"items": items, "total": total}


@router.get("/api/photos/geo")
def photos_geo():
    """Points geolocalises seuls (id, lat, lon, type) — charge legere pour la carte."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, latitude, longitude, type FROM photo "
                    "WHERE latitude IS NOT NULL AND longitude IS NOT NULL")
        rows = cur.fetchall()
    return [{"id": r[0], "latitude": r[1], "longitude": r[2], "type": r[3] or "photo"} for r in rows]


@router.get("/api/photos/geocoder")
def photos_geocoder(q: str = ""):
    """Convertit un nom de lieu en coordonnees via Nominatim (OpenStreetMap).
    Seul le texte saisi sort ; l'appel est fait cote serveur avec un User-Agent
    identifiant le hub (exige par la politique d'usage de Nominatim)."""
    q = (q or "").strip()
    if len(q) < 2:
        return {"resultats": []}
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        "q": q, "format": "json", "limit": 5, "addressdetails": 0,
    })
    req = urllib.request.Request(url, headers={
        "User-Agent": "MonHubPerso/1.0 (dashboard personnel auto-heberge)",
        "Accept-Language": "fr",
    })
    try:
        with urllib.request.urlopen(req, timeout=8) as rep:
            data = json.loads(rep.read().decode("utf-8"))
    except Exception:
        raise HTTPException(502, "Service de recherche de lieu indisponible")
    res = []
    for it in data:
        try:
            res.append({
                "nom": it.get("display_name", ""),
                "latitude": round(float(it["lat"]), 6),
                "longitude": round(float(it["lon"]), 6),
            })
        except (KeyError, ValueError, TypeError):
            continue
    return {"resultats": res}


@router.get("/api/photos/stats")
def photos_stats():
    """Compteurs pour la carte : total, geolocalises, a geolocaliser, casier volontaire."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT count(*),
                   count(*) FILTER (WHERE latitude IS NOT NULL),
                   count(*) FILTER (WHERE latitude IS NULL AND lieu_ignore = false),
                   count(*) FILTER (WHERE lieu_ignore = true)
            FROM photo
        """)
        r = cur.fetchone()
    return {"total": r[0], "avec_lieu": r[1], "a_geolocaliser": r[2], "lieu_ignore": r[3]}


@router.post("/api/photos/lot")
def maj_lot(data: dict = Body(...)):
    """Mise a jour de plusieurs medias a la fois. Trois formes possibles :
    - {ids, latitude, longitude} : attribue ce lieu a tous (sort du casier) ;
    - {ids, lieu_ignore: true}   : range tous au casier « sans lieu volontaire » (efface le GPS) ;
    - {ids, lieu_ignore: false}  : ressort tous du casier (redeviennent « a geolocaliser »)."""
    ids = data.get("ids") or []
    ids = [int(i) for i in ids if str(i).isdigit()]
    if not ids:
        return {"ok": True, "modifies": 0}
    champs, valeurs = [], []
    if "latitude" in data and "longitude" in data:
        try:
            lat, lon = float(data["latitude"]), float(data["longitude"])
        except (ValueError, TypeError):
            raise HTTPException(400, "Coordonnees invalides")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(400, "Coordonnees hors bornes")
        champs += ["latitude=%s", "longitude=%s", "lieu_ignore=false"]
        valeurs += [lat, lon]
    elif "lieu_ignore" in data:
        if data.get("lieu_ignore"):
            champs += ["lieu_ignore=true", "latitude=NULL", "longitude=NULL"]
        else:
            champs += ["lieu_ignore=false"]
    else:
        raise HTTPException(400, "Rien a mettre a jour")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE photo SET " + ", ".join(champs) + " WHERE id = ANY(%s)", valeurs + [ids])
        n = cur.rowcount
        conn.commit()
    return {"ok": True, "modifies": n}


@router.post("/api/photos/regenerer-videos")
def regenerer_videos():
    """Regenere les miniatures manquantes des videos (a lancer apres l'installation
    de ffmpeg). Complete aussi date/GPS/duree si absents, sans ecraser l'existant."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, fichier, prise_le, latitude FROM photo WHERE type='video'")
        videos = cur.fetchall()
    faits = echecs = 0
    for vid_id, fichier, prise_le, lat in videos:
        chemin = os.path.join(PHOTOS_DIR, fichier)
        mini = os.path.join(MINIATURES_DIR, fichier)
        if not os.path.exists(chemin):
            continue
        ok = os.path.exists(mini) or _video_miniature(chemin, mini)
        prise, la, lo, duree = _video_infos(chemin)
        champs, valeurs = [], []
        if prise is not None and prise_le is None:
            champs.append("prise_le=%s"); valeurs.append(prise)
        if la is not None and lat is None:
            champs += ["latitude=%s", "longitude=%s"]; valeurs += [la, lo]
        if duree is not None:
            champs.append("duree_s=%s"); valeurs.append(duree)
        if champs:
            with connexion() as conn, conn.cursor() as cur:
                valeurs.append(vid_id)
                cur.execute("UPDATE photo SET " + ", ".join(champs) + " WHERE id=%s", valeurs)
                conn.commit()
        faits += 1 if ok else 0
        echecs += 0 if ok else 1
    return {"total": len(videos), "faits": faits, "echecs": echecs}


@router.get("/api/photos/{photo_id}")
def get_photo(photo_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom_origine, prise_le, latitude, longitude, type, duree_s, album_id, lieu_ignore "
                    "FROM photo WHERE id=%s", (photo_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Media introuvable")
    return {"id": r[0], "nom": r[1] or "",
            "prise_le": r[2].isoformat() if r[2] else None,
            "latitude": r[3], "longitude": r[4],
            "type": r[5] or "photo",
            "duree_s": float(r[6]) if r[6] is not None else None,
            "album_id": r[7], "lieu_ignore": r[8]}


@router.patch("/api/photos/{photo_id}")
def maj_media(photo_id: int, data: dict = Body(...)):
    """Met a jour une photo/video : position (latitude+longitude ensemble) et/ou
    rangement dans un album (album_id, ou null pour « non classe »). Seuls les
    champs fournis sont modifies."""
    champs, valeurs = [], []
    if "latitude" in data or "longitude" in data:
        lat = data.get("latitude")
        lon = data.get("longitude")
        if lat is not None:
            try:
                lat = float(lat)
            except (ValueError, TypeError):
                raise HTTPException(400, "Latitude invalide")
            if not (-90 <= lat <= 90):
                raise HTTPException(400, "Latitude hors bornes")
        if lon is not None:
            try:
                lon = float(lon)
            except (ValueError, TypeError):
                raise HTTPException(400, "Longitude invalide")
            if not (-180 <= lon <= 180):
                raise HTTPException(400, "Longitude hors bornes")
        if (lat is None) != (lon is None):
            raise HTTPException(400, "Latitude et longitude doivent etre fournies ensemble")
        champs += ["latitude=%s", "longitude=%s", "lieu_ignore=false"]
        valeurs += [lat, lon]
    if "album_id" in data:
        aid = data.get("album_id")
        if aid is not None:
            try:
                aid = int(aid)
            except (ValueError, TypeError):
                raise HTTPException(400, "album_id invalide")
        champs += ["album_id=%s"]
        valeurs += [aid]
    if not champs:
        raise HTTPException(400, "Rien a mettre a jour")
    with connexion() as conn, conn.cursor() as cur:
        if "album_id" in data and data.get("album_id") is not None:
            cur.execute("SELECT 1 FROM album WHERE id=%s", (int(data["album_id"]),))
            if cur.fetchone() is None:
                raise HTTPException(404, "Album introuvable")
        valeurs.append(photo_id)
        cur.execute("UPDATE photo SET " + ", ".join(champs) + " WHERE id=%s RETURNING id", valeurs)
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(404, "Media introuvable")
    return {"ok": True}


EMPREINTES_PAR_PASSAGE = 200


def empreintes_manquantes():
    """Calcule l'empreinte de quelques photos importees avant qu'elle existe : elle sert a reperer les doublons."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, fichier FROM photo WHERE sha256 IS NULL ORDER BY id LIMIT %s", (EMPREINTES_PAR_PASSAGE,))
        lignes = cur.fetchall()
    for pid, fichier in lignes:
        try:
            sha = _sha256_fichier(os.path.join(PHOTOS_DIR, fichier))
        except OSError:
            sha = "absent"
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("UPDATE photo SET sha256=%s WHERE id=%s", (sha, pid))
            conn.commit()
    return len(lignes)


def boucle_empreintes():
    """Tache de fond : toutes les 5 minutes (jusqu'au lot 58, faite par photos_entrant.py)."""
    time.sleep(45)
    while True:
        try:
            empreintes_manquantes()
        except Exception as e:
            print("Photos : empreintes impossibles :", e)
        time.sleep(300)


def _sha256_fichier(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def importer_media(cur, nom_origine, source):
    """Importe UNE photo ou video. source = objet fichier (televersement) ou chemin
    (import automatique depuis le telephone). Renvoie (statut, avec_gps) avec
    statut = « ajoutee », « doublon » ou « ignoree ».
    Doublon = meme contenu (empreinte), ou meme nom d'origine et meme date de prise de vue."""
    ext = os.path.splitext(nom_origine or "")[1].lower()
    est_video = ext in VIDEO_EXTS
    if ext not in MEDIA_EXTS:
        return "ignoree", False
    nom_fichier = uuid.uuid4().hex + ext
    chemin = os.path.join(PHOTOS_DIR, nom_fichier)
    duree = None
    try:
        if isinstance(source, str):
            shutil.copyfile(source, chemin)
        else:
            with open(chemin, "wb") as sortie:
                shutil.copyfileobj(source, sortie)
        sha = _sha256_fichier(chemin)
        cur.execute("SELECT 1 FROM photo WHERE sha256=%s LIMIT 1", (sha,))
        if cur.fetchone():
            os.remove(chemin)
            return "doublon", False
        if est_video:
            # ffprobe/ffmpeg gerent eux-memes leurs erreurs : une video sans
            # miniature (ffmpeg absent) reste ajoutee et lisible.
            prise, lat, lon, duree = _video_infos(chemin)
        else:
            with Image.open(chemin) as img:
                prise, lat, lon = _exif_infos(img)
        if prise:
            cur.execute("SELECT 1 FROM photo WHERE nom_origine=%s AND prise_le=%s LIMIT 1", (nom_origine, prise))
            if cur.fetchone():
                os.remove(chemin)
                return "doublon", False
        if est_video:
            _video_miniature(chemin, os.path.join(MINIATURES_DIR, nom_fichier))
        else:
            with Image.open(chemin) as img:
                # Miniature : orientation EXIF corrigee, max 480 px, JPEG leger
                mini = ImageOps.exif_transpose(img)
                mini.thumbnail((480, 480))
                if mini.mode not in ("RGB", "L"):
                    mini = mini.convert("RGB")
                mini.save(os.path.join(MINIATURES_DIR, nom_fichier), "JPEG", quality=82)
    except Exception:
        # fichier corrompu / illisible : on nettoie et on passe
        for d in (PHOTOS_DIR, MINIATURES_DIR):
            try:
                os.remove(os.path.join(d, nom_fichier))
            except OSError:
                pass
        return "ignoree", False
    cur.execute("""INSERT INTO photo (fichier, nom_origine, prise_le, latitude, longitude, type, duree_s, sha256)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (nom_fichier, nom_origine, prise or datetime.datetime.now(), lat, lon,
                 "video" if est_video else "photo", duree, sha))
    return "ajoutee", lat is not None


@router.post("/api/photos")
def upload_photos(files: list[UploadFile] = File(...)):
    """Upload multiple, photos ET videos. Pour une photo : EXIF (date + GPS) via
    Pillow + miniature. Pour une video : date/GPS/duree via ffprobe + miniature
    extraite via ffmpeg. Un fichier illisible est ignore sans faire echouer les autres."""
    ajoutees = avec_gps = ignorees = doublons = 0
    with connexion() as conn, conn.cursor() as cur:
        for f in files:
            statut, gps = importer_media(cur, f.filename, f.file)
            if statut == "ajoutee":
                ajoutees += 1
                avec_gps += 1 if gps else 0
            elif statut == "doublon":
                doublons += 1
            else:
                ignorees += 1
            conn.commit()
    return {"ajoutees": ajoutees, "avec_gps": avec_gps, "ignorees": ignorees, "doublons": doublons}


def _photo_chemin(photo_id, miniature=False):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT fichier FROM photo WHERE id=%s", (photo_id,))
        r = cur.fetchone()
    if r is None:
        raise HTTPException(404, "Photo introuvable")
    dossier = MINIATURES_DIR if miniature else PHOTOS_DIR
    chemin = os.path.join(dossier, r[0])
    # Une vieille miniature manquante ne doit pas casser la galerie : on sert l'original.
    if miniature and not os.path.exists(chemin):
        chemin = os.path.join(PHOTOS_DIR, r[0])
    if not os.path.exists(chemin):
        raise HTTPException(404, "Fichier absent du disque")
    return chemin, r[0]


@router.get("/api/photos/{photo_id}/miniature")
def photo_miniature(photo_id: int):
    chemin, _ = _photo_chemin(photo_id, miniature=True)
    # Lot 40 : une miniature ne change jamais, le navigateur la garde 30 jours sans la redemander.
    # Pas l'original servi a la place d'une miniature manquante (elle peut etre regeneree).
    garder = os.path.dirname(chemin) == MINIATURES_DIR.rstrip("/")
    return FileResponse(chemin, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=2592000" if garder else "no-cache"})


@router.get("/api/photos/{photo_id}/fichier")
def photo_fichier(photo_id: int, request: Request, dl: int = 0):
    chemin, nom = _photo_chemin(photo_id)
    ext = os.path.splitext(nom)[1].lower()
    media = MEDIA_EXTS.get(ext, "application/octet-stream")
    if dl:
        # Telechargement : force la piece jointe avec le nom d'origine du fichier.
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("SELECT nom_origine FROM photo WHERE id=%s", (photo_id,))
            r = cur.fetchone()
        nom_dl = (r[0] if r and r[0] else nom)
        return FileResponse(chemin, media_type=media, filename=nom_dl)
    return _servir_media(request, chemin, media)


@router.delete("/api/photos/{photo_id}")
def delete_photo(photo_id: int, request: Request):
    """Met le media (original + miniature) a la corbeille, restaurable 30 jours."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT fichier, nom_origine, type FROM photo WHERE id=%s", (photo_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "photos", ("Vidéo" if r[2] == "video" else "Photo") + f" « {r[1] or r[0]} »",
                             [("photo", [photo_id])],
                             fichiers=[os.path.join(PHOTOS_DIR, r[0]), os.path.join(MINIATURES_DIR, r[0])],
                             acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM photo WHERE id=%s", (photo_id,))
        conn.commit()
    return {"ok": True}


# ============================================================
#  ALBUMS  (dossiers/sous-albums de medias — un album par media)
# ============================================================
@router.get("/api/albums")
def list_albums():
    """Liste plate de tous les albums avec, pour chacun, le nombre de sous-albums
    et de medias. Le frontend reconstruit l'arborescence a partir de parent_id."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT a.id, a.nom, a.parent_id,
              (SELECT count(*) FROM album s WHERE s.parent_id = a.id),
              (SELECT count(*) FROM photo p WHERE p.album_id = a.id)
            FROM album a ORDER BY lower(a.nom)
        """)
        rows = cur.fetchall()
    return [{"id": r[0], "nom": r[1], "parent_id": r[2], "nb_sous": r[3], "nb_medias": r[4]}
            for r in rows]


@router.post("/api/albums")
def create_album(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de l'album est vide")
    parent_id = payload.get("parent_id")
    with connexion() as conn, conn.cursor() as cur:
        if parent_id is not None:
            cur.execute("SELECT 1 FROM album WHERE id=%s", (parent_id,))
            if cur.fetchone() is None:
                raise HTTPException(404, "Album parent introuvable")
        cur.execute("INSERT INTO album (nom, parent_id) VALUES (%s, %s) RETURNING id", (nom, parent_id))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id, "nom": nom, "parent_id": parent_id, "nb_sous": 0, "nb_medias": 0}


@router.patch("/api/albums/{album_id}")
def rename_album(album_id: int, payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de l'album est vide")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE album SET nom=%s WHERE id=%s RETURNING id", (nom, album_id))
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(404, "Album introuvable")
    return {"ok": True, "nom": nom}


@router.delete("/api/albums/{album_id}")
def delete_album(album_id: int, request: Request):
    """Supprime un album SANS supprimer les medias : ses medias repassent en
    « non classes » (album_id = NULL) et ses sous-albums remontent d'un cran.
    A la restauration (corbeille), medias et sous-albums y sont remis."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT parent_id, nom FROM album WHERE id=%s", (album_id,))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "Album introuvable")
        parent = row[0]
        cur.execute("SELECT id FROM photo WHERE album_id=%s", (album_id,))
        medias = [x[0] for x in cur.fetchall()]
        cur.execute("SELECT id FROM album WHERE parent_id=%s", (album_id,))
        sous = [x[0] for x in cur.fetchall()]
        corbeille.mettre(cur, "photos", f"Album « {row[1]} »" + (f" ({len(medias)} média(s), conservés)" if medias else ""),
                         [("album", [album_id])],
                         liens=[("photo", "album_id", album_id, medias), ("album", "parent_id", album_id, sous)],
                         acteur=corbeille.acteur_de(request))
        cur.execute("UPDATE photo SET album_id=NULL WHERE album_id=%s", (album_id,))
        cur.execute("UPDATE album SET parent_id=%s WHERE parent_id=%s", (parent, album_id))
        cur.execute("DELETE FROM album WHERE id=%s", (album_id,))
        conn.commit()
    return {"ok": True}


@router.post("/api/albums/{album_id}/medias")
def ajouter_medias_album(album_id: int, payload: dict = Body(...)):
    """Range plusieurs medias dans cet album en une fois."""
    ids = payload.get("ids") or []
    ids = [int(i) for i in ids if str(i).isdigit()]
    if not ids:
        return {"ok": True, "ranges": 0}
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM album WHERE id=%s", (album_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Album introuvable")
        cur.execute("UPDATE photo SET album_id=%s WHERE id = ANY(%s)", (album_id, ids))
        n = cur.rowcount
        conn.commit()
    return {"ok": True, "ranges": n}
