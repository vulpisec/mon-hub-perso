"""messages_photos.py — Les photos des conversations (lot 87).

Recues : « Hub Messages » prend l'image que la messagerie met dans sa notification et l'appli Hub la remet au serveur. Une
messagerie qui n'en met pas n'en donne pas : le hub n'a alors que le mot « Photo ».
Envoyees : une notification ne permet pas de repondre par une photo. L'utilisateur la depose ici, son telephone l'annonce, et
un appui ouvre la messagerie avec la photo prete. C'est lui qui appuie sur envoyer, puis qui dit au hub que c'est fait.

Aucun modele ne recoit ces images. Fichiers dans /app/data/messages-photos, gardes comme les messages (30 jours).

Table message_photo : attendue (annoncee par le telephone) -> recue ; prete (a envoyer) -> ouverte -> envoyee.

Routes :
  GET    /api/navi/messages/photo/{id}                    l'image (session) ; ?telecharger=1 pour l'enregistrer
  POST   /api/navi/messages/{fil}/photo                   preparer une photo a envoyer (session)
  POST   /api/navi/messages/photo/{id}/envoyee            « c'est envoye » (session)
  POST   /api/navi/messages/photo/{id}/annuler            ne plus l'envoyer (session)
  POST   /api/messages/telephone/photo?image=             une image recue (jeton du telephone)
  GET    /api/messages/telephone/photo/{id}               ce que le telephone doit savoir d'une photo a envoyer
  GET    /api/messages/telephone/photo/{id}/image         et son image
"""
import io
import os
import re
import time
import uuid

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps

import alertes
import contacts
import messages
import navi
from db import connexion

router = APIRouter()

DOSSIER = "/app/data/messages-photos"
OCTETS_MAX = 20 * 1024 * 1024
POINTS_MAX = 80_000_000
COTE_ENVOI = 2560
TYPES = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"), "WEBP": ("webp", "image/webp"), "GIF": ("gif", "image/gif")}
IMAGE = re.compile(r"[0-9a-f]{64}")


def _format(octets):
    """-> « JPEG », « PNG »… Le type est lu dans l'image, jamais cru sur parole."""
    try:
        with Image.open(io.BytesIO(octets)) as im:
            if im.format not in TYPES or im.width * im.height > POINTS_MAX:
                raise ValueError
            f = im.format
            im.load()
            return f
    except Exception:
        raise HTTPException(400, "Le hub ne sait pas lire cette image.")


def _pour_envoi(octets):
    """Photo choisie par l'utilisateur : JPEG, 2560 points au plus, sans position GPS ni informations de l'appareil."""
    try:
        with Image.open(io.BytesIO(octets)) as im:
            if im.width * im.height > POINTS_MAX:
                raise ValueError
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
            im = im.convert("RGB")
            im.thumbnail((COTE_ENVOI, COTE_ENVOI), Image.Resampling.LANCZOS)
            s = io.BytesIO()
            im.save(s, "JPEG", quality=90)
            return s.getvalue()
    except Exception:
        raise HTTPException(400, "Le hub ne sait pas lire cette image. Choisis une photo JPEG, PNG ou WebP.")


def _ranger(octets, ext):
    os.makedirs(DOSSIER, exist_ok=True)
    nom = f"{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(DOSSIER, nom), "wb") as f:
        f.write(octets)
    return nom


def _effacer(nom):
    try:
        os.remove(os.path.join(DOSSIER, nom))
    except OSError:
        pass


def annoncer(cur, fil_id, message_id, image):
    """Une image annoncee avec un message : sa place est gardee, le telephone l'apporte ensuite."""
    cur.execute("INSERT INTO message_photo (fil_id, message_id, image) VALUES (%s,%s,%s) ON CONFLICT (image) DO NOTHING", (fil_id, message_id, image))


def manquantes(images):
    """Parmi ces images, celles que le serveur attend encore."""
    images = [i for i in images if isinstance(i, str) and IMAGE.fullmatch(i)]
    return [i for (i,) in navi._requete("SELECT image FROM message_photo WHERE image = ANY(%s) AND etat='attendue'", (images,))] if images else []


def des_messages(ids):
    """{message: [photo]} pour la page."""
    out = {}
    for mid, pid in navi._requete("SELECT message_id, id FROM message_photo WHERE message_id = ANY(%s) AND etat IN ('recue','envoyee') ORDER BY id", (list(ids),)) if ids else []:
        out.setdefault(mid, []).append(pid)
    return out


def a_envoyer():
    """{conversation: [{id, etat}]}"""
    out = {}
    for fid, pid, etat in navi._requete("SELECT fil_id, id, etat FROM message_photo WHERE etat IN ('prete','ouverte') ORDER BY id"):
        out.setdefault(fid, []).append({"id": pid, "etat": etat})
    return out


def purger():
    """Les lignes partent avec leur message ; ici, ce qui n'a pas de message, puis les fichiers que plus rien ne nomme."""
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM message_photo WHERE cree_le < now() - make_interval(days => %s)", (messages.GARDE_J,))
            conn.commit()
        if os.path.isdir(DOSSIER):
            presents = os.listdir(DOSSIER)                  # avant de lire la base : une photo qui arrive maintenant n'est pas dans la liste
            connus = {f for (f,) in navi._requete("SELECT fichier FROM message_photo WHERE fichier IS NOT NULL")}
            for n in presents:
                c = os.path.join(DOSSIER, n)
                if n not in connus and os.path.exists(c) and time.time() - os.path.getmtime(c) > 3600:
                    _effacer(n)
    except Exception as e:
        print("Photos des messages : ménage impossible :", type(e).__name__)


def _servir(pid, etats, telecharger=False):
    r = navi._requete("""SELECT p.fichier, f.nom, p.cree_le FROM message_photo p JOIN message_fil f ON f.id=p.fil_id
                         WHERE p.id=%s AND p.fichier IS NOT NULL AND p.etat = ANY(%s)""", (pid, list(etats)))
    if not r or not os.path.exists(os.path.join(DOSSIER, r[0][0])):
        raise HTTPException(404, "Photo introuvable, ou effacée après 30 jours.")
    nom, qui, quand = r[0]
    ext = nom.rsplit(".", 1)[1]
    mime = next(m for e, m in TYPES.values() if e == ext)
    joli = f"{navi._nom_fichier(qui) or 'photo'} {quand.astimezone(navi.FUSEAU):%Y-%m-%d %Hh%M}.{ext}"
    return FileResponse(os.path.join(DOSSIER, nom), media_type=mime, filename=joli, content_disposition_type="attachment" if telecharger else "inline",
                        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


# --- Page ---------------------------------------------------------------------------------------------
@router.get("/api/navi/messages/photo/{pid}")
def photo_lire(pid: int, telecharger: int = 0):
    return _servir(pid, ("recue", "prete", "ouverte", "envoyee"), telecharger == 1)


@router.post("/api/navi/messages/{fil_id}/photo")
def photo_preparer(fil_id: int, fichier: UploadFile = File(...)):
    octets = fichier.file.read(OCTETS_MAX + 1)
    if len(octets) > OCTETS_MAX:
        raise HTTPException(413, "Photo trop lourde : 20 Mo au plus.")
    f = navi._requete("SELECT nom, source, contact FROM message_fil WHERE id=%s", (fil_id,))
    if not f:
        raise HTTPException(404, "Conversation introuvable.")
    nom, source, contact = f[0]
    if not messages.lire_reglages()["actif"] or contact not in {p["chemin"] for p in messages.personnes()[0]}:
        raise HTTPException(400, "Cette personne n'est plus suivie, ou les messages sont coupés.")
    image = _ranger(_pour_envoi(octets), "jpg")
    garde = False
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO message_photo (fil_id, fichier, etat) VALUES (%s,%s,'prete') RETURNING id", (fil_id, image))
            pid = cur.fetchone()[0]
            conn.commit()
        garde = True
    finally:
        if not garde:
            _effacer(image)
    alertes.notifier("Photo à envoyer", f"Pour {nom}, par {messages.SOURCES[source]}. Touche ici pour ouvrir la messagerie.", "attention", ["messages", f"photo-message:{pid}"], "rappels")
    return {"ok": True, "id": pid}


@router.post("/api/navi/messages/photo/{pid}/envoyee")
def photo_envoyee(pid: int):
    """L'utilisateur dit qu'elle est partie : elle prend sa place dans la conversation, et la reponse de Navi n'a plus lieu d'etre."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE message_photo SET etat='envoyee' WHERE id=%s AND etat IN ('prete','ouverte') RETURNING fil_id", (pid,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(409, "Cette photo n'attend plus d'envoi.")
        cur.execute("INSERT INTO message (fil_id, moi, texte, heure) VALUES (%s, true, 'Photo', now()) RETURNING id", r)
        cur.execute("UPDATE message_photo SET message_id=%s WHERE id=%s", (cur.fetchone()[0], pid))
        cur.execute("UPDATE message_brouillon SET etat='remplace', fini_le=now() WHERE fil_id=%s AND etat IN ('attente','pret','laisse','echec')", r)
        conn.commit()
    return {"ok": True}


@router.post("/api/navi/messages/photo/{pid}/annuler")
def photo_annuler(pid: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM message_photo WHERE id=%s AND etat IN ('prete','ouverte') RETURNING fichier", (pid,))
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(409, "Cette photo n'attend plus d'envoi.")
    _effacer(r[0])
    return {"ok": True}


# --- Telephone ----------------------------------------------------------------------------------------
@router.post("/api/messages/telephone/photo")
def telephone_photo(request: Request, image: str, octets: bytes = Body(..., media_type="application/octet-stream")):
    messages._telephone(request)
    if len(octets) > OCTETS_MAX:
        raise HTTPException(413, "Photo trop lourde.")
    if not manquantes([image]):
        raise HTTPException(409, "Cette photo n'est pas attendue.")
    nom = _ranger(octets, TYPES[_format(octets)][0])
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE message_photo SET fichier=%s, etat='recue' WHERE image=%s AND etat='attendue' RETURNING id", (nom, image))
        fait = cur.fetchone()
        conn.commit()
    if not fait:
        _effacer(nom)
    return {"ok": bool(fait)}


@router.get("/api/messages/telephone/photo/{pid}")
def telephone_photo_infos(request: Request, pid: int):
    messages._telephone(request)
    r = navi._requete("""SELECT f.nom, f.source, f.contact FROM message_photo p JOIN message_fil f ON f.id=p.fil_id
                         WHERE p.id=%s AND p.etat IN ('prete','ouverte')""", (pid,))
    if not r:
        raise HTTPException(410, "Cette photo n'attend plus d'envoi.")
    nom, source, contact = r[0]
    f = next((f for f in contacts.lire() if f["chemin"] == contact), None)
    try:
        tel = contacts.telephone(f["entete"].get("telephone") or "") if f else ""
    except ValueError:                                  # absent ou illisible : la messagerie demandera a qui l'envoyer
        tel = ""
    return {"nom": nom, "source": source, "telephone": tel}


@router.get("/api/messages/telephone/photo/{pid}/image")
def telephone_photo_image(request: Request, pid: int):
    messages._telephone(request)
    rep = _servir(pid, ("prete", "ouverte"))
    _ecrire("UPDATE message_photo SET etat='ouverte' WHERE id=%s AND etat='prete'", (pid,))
    return rep


def _ecrire(sql, args):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        conn.commit()
