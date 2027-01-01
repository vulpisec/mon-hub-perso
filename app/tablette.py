"""tablette.py — Météo du jour et liste de courses sur l'écran de la maison (lot 56).

La tablette est à portée de tous ceux qui passent devant. Son jeton « kiosque » n'ouvre donc ni
/api/meteo (qui donne aussi les séances de l'agenda) ni /api/courses (qui permet de supprimer et de
ranger au frigo), mais ces quatre adresses seulement :

- GET  /api/reseau/meteo         le temps du jour et de demain, sans aucune séance ;
- GET  /api/reseau/courses       les articles (nom, quantité, coché), sans la recette d'origine ;
- POST /api/reseau/courses       ajouter un article ;
- PUT  /api/reseau/courses/{id}  cocher ou décocher, rien d'autre.

Lot 57 : version_page() permet à l'écran de se recharger seul après une installation.

Renommer, supprimer et « Terminer » restent dans le hub et l'appli.
"""
import datetime
import hashlib
import os
import time

from fastapi import APIRouter, Body, HTTPException

import courses
import meteo
from db import connexion

router = APIRouter()

ARTICLES_MAX = 200       # la tablette n'ajoute plus rien au-delà (écran laissé à un enfant, touche bloquée)

DOSSIER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "tablette")
FICHIERS = ("index.html", "tablette.css", "tablette.js")
DEMARRE = str(time.time_ns())     # change à chaque démarrage du hub
_version = {"signature": None, "empreinte": None}


def version_page():
    """Empreinte des fichiers de la page (relus seulement s'ils ont changé) et démarrage du hub."""
    chemins = [os.path.join(DOSSIER, f) for f in FICHIERS]
    signature = tuple((s.st_mtime_ns, s.st_ctime_ns, s.st_size) for s in map(os.stat, chemins))
    if _version["signature"] != signature:
        h = hashlib.sha256()
        for c in chemins:
            with open(c, "rb") as f:
                h.update(hashlib.sha256(f.read()).digest())
        _version.update(empreinte=h.hexdigest()[:16], signature=signature)
    return {"empreinte": _version["empreinte"], "demarre": DEMARRE}


@router.get("/api/reseau/meteo")
def tablette_meteo():
    auj = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        lieu = meteo.lieu_defaut(cur)
        d, lu, ancienne = meteo.previsions(cur, lieu["latitude"], lieu["longitude"], attendre=False)
    return {"lieu": lieu["nom"], "lu_le": lu.isoformat() if lu else None, "ancienne": ancienne,
            "maintenant": meteo.actuel(d), "aujourd_hui": meteo.resume_jour(d, auj),
            "demain": meteo.resume_jour(d, auj + datetime.timedelta(days=1))}


def _article(a):
    return {k: a[k] for k in ("id", "nom", "quantite", "unite", "coche")}


@router.get("/api/reseau/courses")
def tablette_courses():
    d = courses.courses_liste()
    return {"articles": [_article(a) for a in d["articles"]], "nb_restants": d["nb_restants"]}


@router.post("/api/reseau/courses")
def tablette_ajouter(payload: dict = Body(...)):
    """Ajoute un article. Déjà sur la liste et pas coché : rien n'est ajouté une deuxième fois (un
    envoi refait parce que la réponse s'est perdue ne fait donc pas de doublon)."""
    nom = payload.get("nom")
    if not isinstance(nom, str) or not nom.strip():
        raise HTTPException(400, "Indique ce qu'il faut acheter.")
    articles = courses.courses_liste()["articles"]
    cle = " ".join(nom.split())[:120].lower()
    pareil = next((a for a in articles if not a["coche"] and a["nom"].lower() == cle), None)
    if pareil:
        return dict(_article(pareil), deja=True)
    if len(articles) >= ARTICLES_MAX:
        raise HTTPException(409, "La liste est pleine : termine les courses dans le hub.")
    return dict(_article(courses.courses_ajouter({"nom": nom})), deja=False)


@router.put("/api/reseau/courses/{article_id}")
def tablette_cocher(article_id: int, payload: dict = Body(...)):
    if not isinstance(payload.get("coche"), bool):
        raise HTTPException(400, "« coche » vaut true ou false.")
    return _article(courses.courses_modifier(article_id, {"coche": payload["coche"]}))
