"""contacts_photos.py — Une photo par contact (lot 84).

Le hub garde une seule petite image carree (JPEG, 480 points) dans /app/data/contacts, refaite a partir du fichier
envoye : ni position GPS ni autre information de l'appareil ne reste. La fiche elle-meme n'est pas modifiee, et Navi
ne recoit jamais la photo. Table contact_photo : fiche -> fichier. Une photo remplacee ou retiree va a la corbeille.

Routes (session de l'utilisateur) :
  POST   /api/contacts/photo?chemin=     mettre ou remplacer la photo
  DELETE /api/contacts/photo?chemin=     la retirer
  GET    /api/contacts/photo/{fichier}   l'image
"""
import io
import os
import re
import uuid

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps

import contacts
import corbeille
import navi
import obsidian
from db import connexion

router = APIRouter()

DOSSIER = "/app/data/contacts"
COTE = 480
OCTETS_MAX = 20 * 1024 * 1024
POINTS_MAX = 80_000_000
_NOM = re.compile(r"[0-9a-f]{32}\.jpg")


def reduire(octets, cote=COTE):
    """-> JPEG carre. ValueError si ce n'est pas une image lisible."""
    try:
        with Image.open(io.BytesIO(octets)) as im:
            if im.width * im.height > POINTS_MAX:
                raise ValueError("image trop grande")
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                fond = Image.new("RGBA", im.size, "white")
                im = Image.alpha_composite(fond, im)
            im = ImageOps.fit(im.convert("RGB"), (cote, cote), Image.Resampling.LANCZOS, centering=(0.5, 0.4))   # un visage est plutot en haut
            sortie = io.BytesIO()
            im.save(sortie, "JPEG", quality=85)
            return sortie.getvalue()
    except ValueError:
        raise
    except Exception:                                # Pillow leve des erreurs de toutes sortes sur un fichier abime
        raise ValueError("image illisible")


def adresses():
    """{chemin de la fiche: adresse de sa photo}"""
    return {c: f"/api/contacts/photo/{f}" for c, f in navi._requete("SELECT contact, fichier FROM contact_photo")}


def _retirer(cur, chemin, acteur="moi"):
    cur.execute("SELECT id, fichier FROM contact_photo WHERE contact=%s FOR UPDATE", (chemin,))
    r = cur.fetchone()
    if not r:
        return False
    corbeille.mettre(cur, "contacts", f"Photo de {obsidian._titre(chemin)}", [("contact_photo", [r[0]])], fichiers=[os.path.join(DOSSIER, r[1])], acteur=acteur)
    cur.execute("DELETE FROM contact_photo WHERE id=%s", (r[0],))
    return True


def poser(chemin, octets, acteur="moi"):
    """octets : un JPEG deja reduit. L'ancienne photo va a la corbeille."""
    os.makedirs(DOSSIER, exist_ok=True)
    nom = uuid.uuid4().hex + ".jpg"
    fichier, garde = os.path.join(DOSSIER, nom), False
    try:
        with open(fichier, "wb") as f:
            f.write(octets)
        with connexion() as conn, conn.cursor() as cur:
            _retirer(cur, chemin, acteur)
            cur.execute("INSERT INTO contact_photo (contact, fichier) VALUES (%s,%s)", (chemin, nom))
            conn.commit()
        garde = True
    finally:
        if not garde and os.path.exists(fichier):
            os.remove(fichier)


def oublier(chemin):
    """Nouvelle fiche au nom d'une ancienne : elle ne doit pas heriter de sa photo."""
    with connexion() as conn, conn.cursor() as cur:
        if _retirer(cur, chemin):
            conn.commit()


def purger():
    """Photo d'une fiche effacee pour de bon (ni dans le coffre, ni dans ses notes supprimees) : a la corbeille."""
    try:
        if not obsidian.actif() or not contacts.lire():         # coffre absent ou pas encore lu : ne rien conclure
            return
        for chemin in adresses():
            if not any(os.path.exists(os.path.join(obsidian.COFFRE, *d, *chemin.split("/"))) for d in ((), (obsidian.CORBEILLE,))):
                oublier(chemin)
    except Exception as e:
        print("Photos des contacts : ménage impossible :", type(e).__name__)


@router.post("/api/contacts/photo")
def photo_mettre(request: Request, chemin: str, fichier: UploadFile = File(...)):
    rel = contacts._note(chemin)[0]
    octets = fichier.file.read(OCTETS_MAX + 1)
    if len(octets) > OCTETS_MAX:
        raise HTTPException(413, "Photo trop lourde : 20 Mo au plus.")
    try:
        image = reduire(octets)
    except ValueError:
        raise HTTPException(400, "Le hub ne sait pas lire cette image. Choisis une photo JPEG, PNG ou WebP.")
    poser(rel, image, corbeille.acteur_de(request))
    return contacts.fiche(rel)


@router.delete("/api/contacts/photo")
def photo_retirer(request: Request, chemin: str):
    rel = contacts._note(chemin)[0]
    with connexion() as conn, conn.cursor() as cur:
        if not _retirer(cur, rel, corbeille.acteur_de(request)):
            raise HTTPException(404, "Cette fiche n'a pas de photo.")
        conn.commit()
    return contacts.fiche(rel)


@router.get("/api/contacts/photo/{fichier}")
def photo_lire(fichier: str):
    chemin = os.path.join(DOSSIER, fichier)
    if not _NOM.fullmatch(fichier) or not os.path.exists(chemin):
        raise HTTPException(404, "Photo introuvable.")
    return FileResponse(chemin, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})   # une autre photo a un autre nom
