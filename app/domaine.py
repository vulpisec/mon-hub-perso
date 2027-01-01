"""domaine.py — Date d'expiration du nom de domaine de l'utilisateur (lot 92) : grand bandeau et notifications.

La date est saisie par l'utilisateur (Réglages, page Domaine) : le registre suisse ne publie pas la date
d'expiration d'un .ch, et rien n'est demande a l'exterieur. Garde dans « reglage », cle « domaine ».

  - 60 jours avant  : alerte (cloche) et notification ;
  - 30 jours avant  : alerte urgente, notification, et bandeau rouge sur toutes les pages ;
  - 14 jours, puis chaque jour a partir de 7, et tant que la date n'est pas changee : nouvelle notification.
Une nouvelle notification part quand la cle de l'alerte change (alertes.py). Le changement de jour est
compte a 9 h : pas de notification en pleine nuit.

Routes :
  GET /api/domaine   {nom, expire, jours, niveau, bandeau, report}
  PUT /api/domaine   {nom, expire} ; nom vide : plus de suivi
"""
import datetime
import json
import re

from fastapi import APIRouter, Body, HTTPException

from db import connexion
import alertes

router = APIRouter()

CLE = "domaine"
PALIERS = (7, 14, 30, 60)         # jours restants ; au-dela du dernier, rien
BANDEAU_J = 30
CHAQUE_JOUR_J = 7                 # a partir de la : une notification par jour, bandeau impossible a reporter
HEURE = 9
_RE_NOM = re.compile(r"(?=.{4,253}$)(?:[^\W_](?:[\w-]{0,61}[^\W_])?\.)+[^\W\d_]{2,63}")


def _maintenant():
    return datetime.datetime.now()


def lire():
    """(nom, date d'expiration), ou None si rien n'est saisi."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT valeur FROM reglage WHERE cle=%s", (CLE,))
        r = cur.fetchone()
    try:
        d = json.loads(r[0])
        return d["nom"], datetime.date.fromisoformat(d["expire"])
    except (TypeError, ValueError, KeyError):
        return None


def _titre(nom, j):
    if j < 0:
        return f"{nom} a expiré depuis {-j} jour{'s' if j < -1 else ''}"
    return f"{nom} expire " + ("aujourd'hui" if j == 0 else "demain" if j == 1 else f"dans {j} jours")


def etat():
    d = lire()
    if not d:
        return {"nom": "", "expire": None, "jours": None, "niveau": None, "bandeau": False, "report": False, "titre": ""}
    nom, expire = d
    j = (expire - _maintenant().date()).days
    return {"nom": nom, "expire": expire.isoformat(), "jours": j, "titre": _titre(nom, j),
            "niveau": "urgent" if j <= BANDEAU_J else "attention" if j <= PALIERS[-1] else None,
            "bandeau": j <= BANDEAU_J, "report": j > CHAQUE_JOUR_J}


def conditions_alertes():
    d = lire()
    if not d:
        return []
    nom, expire = d
    j = (expire - (_maintenant() - datetime.timedelta(hours=HEURE)).date()).days
    if j > PALIERS[-1]:
        return []
    etape = f"j{j}" if j <= CHAQUE_JOUR_J else str(min(p for p in PALIERS if j <= p))
    reel = (expire - _maintenant().date()).days
    return [{"cle": f"domaine:{nom}:{expire.isoformat()}:{etape}", "niveau": "urgent" if j <= BANDEAU_J else "attention",
             "module": "systeme", "titre": _titre(nom, reel),
             "detail": f"Date d'expiration : {expire.strftime('%d/%m/%Y')}. Renouvelle-le chez ton vendeur, puis change la "
                       "date dans Réglages, page Domaine. Sans renouvellement, le site et les adresses mail du domaine "
                       "s'arrêtent, et quelqu'un d'autre peut le prendre."}]


@router.get("/api/domaine")
def domaine_lire():
    return etat()


@router.put("/api/domaine")
def domaine_ecrire(payload: dict = Body(...)):
    nom = str(payload.get("nom") or "").strip().lower()
    nom = re.sub(r"^https?://", "", nom).split("/")[0].removeprefix("www.").rstrip(".")
    valeur = ""
    if nom:
        if not _RE_NOM.fullmatch(nom):
            raise HTTPException(400, "Nom de domaine invalide. Exemple : mondomaine.ch")
        try:
            expire = datetime.date.fromisoformat(str(payload.get("expire") or ""))
        except ValueError:
            raise HTTPException(400, "Donne la date d'expiration.")
        if not 2020 <= expire.year <= 2100:
            raise HTTPException(400, "Année invalide.")
        valeur = json.dumps({"nom": nom, "expire": expire.isoformat()})
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE, valeur))
        conn.commit()
    try:
        alertes.verifier()              # l'ancienne alerte disparait tout de suite
    except Exception as ex:
        print("Domaine : alertes pas remises a jour :", ex)
    return etat()
