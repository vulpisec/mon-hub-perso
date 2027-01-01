"""main.py — point d'entree de « Mon Hub Perso ».

Ce fichier ne contient plus de logique metier : il assemble l'application.
Chaque domaine vit dans son propre fichier (un « routeur ») :

    auth.py       connexion, sessions, page de login, portier
    double_auth.py validation des connexions par le telephone, la tablette ou un code papier (lot 69)
    acces.py      jetons d'API (programmes, IA) et journal des actions
    alertes.py    alertes du hub, depart de toutes les notifications
    notifications.py  notifications gardees et envoyees a l'appli du telephone (lot 58)
    resume.py     resume du jour (tous modules, pour le bandeau et l'IA)
    corbeille.py  corbeille de 30 jours (toutes les suppressions)
    propositions.py  ecritures de l'IA soumises a ta validation
    navi.py       Navi, l'IA locale (Ollama sur le PC de jeu) : conversation, lecture, ecritures encadrees
    navi_notes.py  notes de Navi : fiches courtes, partie d'une note longue, rangement de la memoire, regles
    navi_consignes.py  texte d'origine des notes de regles de Navi (Navi/Consignes)
    navi_prise.py prise MCP de Navi pour un agent (Hermes) et tri de ce qui peut sortir (lot 41)
    navi_agent.py Navi portee par Hermes (lot 43) : choix du modele, relais, plafond de depense
    navi_tout.py  bouton « tout par l'API » (lot 79) : Claude gere toute la conversation et les taches de fond
    navi_seule.py Navi travaille seule (lot 48) : seances deplacees selon la meteo, seance complete la veille
    chevauchements.py deux evenements sur le meme creneau (lot 72) : alerte et « C'est normal »
    navi_quotidien.py outils d'ecriture de Navi pour l'agenda, la cuisine et le sport (lot 72)
    navi_direct.py ce que Navi ecrit directement (lot 72) : « Annuler », un seul avis par jour
    navi_argent.py Navi tient les categories, les budgets et les abonnements (lot 73)
    plan_sport.py lit le calendrier d'entrainement de l'utilisateur et ses fiches (coffre Obsidian)
    navi_pause.py sport suspendu, et pause generale de ce que Navi fait seule (recap et debrief compris)
    recap.py      recap du matin (journal de Navi + notification)
    reseau.py     ecran reseau de la tablette (lot 30) : appareils (Freebox), serveur, services, jeton kiosque
    mesures.py    detail de chaque service et du serveur pour la tablette (lot 51) ; chiffres du conteneur hub-mesures
    presence.py   arrivees et departs des appareils (lot 31), contacts en visite (lot 52), alerte appareil inconnu
    truenas.py    etat des disques et du pool ZFS (API TrueNAS, cle en lecture seule, lot 31)
    freebox.py    client de l'API de la Freebox et autorisation du hub aupres de la box
    freebox_reglages.py  reglages de la Freebox sur la tablette (lot 54) : IP fixes et DNS modifiables avec le mot de passe
    tablette.py   meteo du jour et courses sur la tablette (lot 56) : le strict necessaire pour le jeton kiosque
    ressenti.py   ressenti apres chaque seance (lot 60) : effort et forme, question, reperes
    objectifs.py  evenements sportifs a preparer (lot 61) : compte a rebours, semaines, prevu et realise
    charge.py     garde-fou de charge avec le ressenti (lot 61) : alerte quand la charge monte trop vite
    menu.py       menu de la semaine (lot 62) : compose par le hub et par Navi, puis liste de courses
    nutrition_notes.py  note « Nutrition - Préférences » du coffre : refus, gouts, toujours a la maison
    contacts.py   contacts (lot 64) : une fiche par personne, tiree des notes Contact/ du coffre
    messages_photos.py  photos recues et a envoyer dans les conversations (lot 87)
    messages_secrets.py identifiants et mots de passe caches avant un modele (lot 85)
    contacts_photos.py  une photo par contact (lot 84)
    domaine.py    expiration du nom de domaine (lot 92) : date saisie, bandeau et notifications
    bilan.py      bilan du mois (lot 63) : sommeil, sport, repas, depenses et ce qui a change
    debrief.py    debrief sport du soir et plan de la semaine (conversation Navi + propositions d'agenda)
    veille.py     veille tech de la nuit (flux RSS, resumes par Navi)
    mails.py      mails (lots 70 et 76) : boites lues sans rien y changer, triees par la Navi locale, domaines de spam
    mails_outlook.py  boites Outlook perso (lot 76) : connexion a Microsoft et lecture (Graph)
    messages.py   messages WhatsApp, Instagram et SMS (lot 74) : brouillons de la Navi locale, envoyes apres accord
    messages_personnes.py  fiches creees ou completees depuis le carnet d'adresses, et liste oui / non (lot 78)
    messages_import.py  anciens messages exportes par l'utilisateur, relus une fois pour les fiches (lot 77)
    messages_fiches.py  ce que ces messages apprennent, propose pour la fiche de la personne (lot 77)
    notes.py      notes rapides (etiquettes, recherche, historique)
    obsidian.py   notes Obsidian : copie du coffre, import / export par .zip, lue et modifiee par le hub
    courses.py    liste de courses (a la main ou depuis une recette, moins le frigo)
    rappels.py    rappels du quotidien (coucher, eau, agenda) + compteur d'eau
    recherche.py  recherche globale (barre du haut)
    calendriers.py calendriers de l'agenda (couleurs, calendriers externes ICS)
    silences.py   silence des rappels d'agenda : jours, conges, periodes (lot 32)
    appli_sport.py import automatique des seances de l'appli de sport (.fit), connecteur appli_wahoo.py
    recurrences.py operations financieres mensuelles automatiques
    cuisine_auto.py « J'ai cuisine » et produits essentiels (courses automatiques)
    depot.py      depot intelligent de documents (bulletins de paie, factures)
    documents.py  coffre a documents (avec apercu)
    livres.py     livres EPUB : bibliotheque et lecture (lot 39)
    objets.py     objets de valeur
    finance.py    revenus, depenses, comptes (solde calcule), virements, projets
    finance_import.py import du releve bancaire (CSV, OFX, QIF) et regles de categorie (lot 33)
    finance_suivi.py  budgets, abonnements, patrimoine (lot 33)
    finance_mois.py   salaire et loyer de fin de mois comptes le mois suivant (lot 83)
    finance_formats.py releves CAMT, MT940 et XLSX
    cuisine.py    aliments (OFF, CIQUAL), frigo, recettes, journal des repas
    nutrition.py  calories et macros du jour : depense mesuree par la montre, charge d'entrainement, objectifs
    meteo.py      meteo (Open-Meteo) : previsions du jour et des seances prevues
    agenda.py     evenements
    montre.py     montre connectee (Polar, Garmin, Coros ou fichiers) : comptes, synchronisation, nuits
    montre_polar.py, montre_garmin.py, montre_coros.py  connecteurs des marques ; montre_fichiers.py toutes les autres
    photos.py     photos, videos, albums
    compteurs.py  electricite et eau
    sport_fit.py  seances .fit (sport_xml.py : .gpx et .tcx)

Fichiers techniques : db.py (connexions PostgreSQL), migrations.py (tables),
pages.py (pages et fichiers fixes, adresses numerotees, lot 40),
commun.py (elements partages).
"""
import threading
import time
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI
from psycopg_pool import PoolTimeout
from starlette.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from db import ouvrir_pool, fermer_pool
from migrations import migrer
from pages import Pages
import acces, alertes, corbeille, propositions, resume, rappels, recherche, auth, notes, courses, documents, objets, finance, cuisine, nutrition, meteo, calendriers, agenda, montre, montre_fichiers, photos, compteurs, sport_fit, appli_sport, recurrences, cuisine_auto, depot, obsidian, navi, recap, veille, debrief, reseau, presence, silences, finance_import, finance_suivi, finance_mois, livres, navi_prise, navi_agent, navi_tout, navi_seule, mesures, freebox_reglages, tablette, notifications, ressenti, objectifs, charge, menu, bilan, contacts, contacts_photos, double_auth, mails, navi_direct, chevauchements, navi_argent, messages, messages_fiches, messages_import, messages_personnes, messages_photos, domaine
import navi_quotidien          # declare ses outils d'ecriture a navi.py


def _entretien():
    """Menage periodique : corbeille (30 jours), propositions expirees (7 jours), rappels envoyes (60 jours),
    notifications (30 jours).
    Au demarrage, puis toutes les 6 heures."""
    while True:
        corbeille.purger()
        propositions.expirer()
        rappels.purger()
        notifications.purger()
        double_auth.purger()
        mails.purger()
        messages.purger()
        messages_import.purger()
        contacts_photos.purger()
        navi_direct.purger()
        time.sleep(6 * 3600)


@asynccontextmanager
async def _cycle_de_vie(app):
    """Demarrage : pool, tables, taches de fond (synchro de la montre et de l'appli de sport, calendriers externes, alertes, rappels, menage). Arret : fermeture du pool."""
    ouvrir_pool()
    await run_in_threadpool(migrer)
    await run_in_threadpool(acces.purger_journal)
    threading.Thread(target=montre.boucle, daemon=True).start()
    threading.Thread(target=alertes.boucle, daemon=True).start()
    threading.Thread(target=rappels.boucle, daemon=True).start()
    threading.Thread(target=calendriers.boucle, daemon=True).start()
    threading.Thread(target=appli_sport.boucle, daemon=True).start()
    threading.Thread(target=photos.boucle_empreintes, daemon=True).start()
    threading.Thread(target=recurrences.boucle, daemon=True).start()
    threading.Thread(target=cuisine_auto.boucle, daemon=True).start()
    threading.Thread(target=obsidian.boucle, daemon=True).start()
    threading.Thread(target=recap.boucle, daemon=True).start()
    threading.Thread(target=debrief.boucle, daemon=True).start()
    threading.Thread(target=ressenti.boucle, daemon=True).start()
    threading.Thread(target=menu.boucle, daemon=True).start()
    threading.Thread(target=veille.boucle, daemon=True).start()
    threading.Thread(target=mails.boucle, daemon=True).start()
    threading.Thread(target=messages.boucle, daemon=True).start()
    threading.Thread(target=messages_import.boucle, daemon=True).start()
    threading.Thread(target=navi_seule.boucle, daemon=True).start()
    threading.Thread(target=navi_direct.boucle, daemon=True).start()
    threading.Thread(target=navi_argent.boucle, daemon=True).start()
    threading.Thread(target=presence.boucle, daemon=True).start()
    threading.Thread(target=mesures.boucle, daemon=True).start()
    threading.Thread(target=_entretien, daemon=True).start()
    yield
    fermer_pool()


# Lot 21 : pas de documentation automatique de l'API (/docs, /redoc, /openapi.json).
# Elle etait deja derriere le mot de passe, mais ne sert a rien au quotidien et
# decrirait toute l'API a qui obtiendrait une session.
app = FastAPI(lifespan=_cycle_de_vie, docs_url=None, redoc_url=None, openapi_url=None)

# Portier : bloque tout acces non authentifie (sauf la page de login).
app.middleware("http")(auth.portier)



class BaseInjoignable:
    """Lot 45 : base arretee ou debordee -> reponse 503 lisible, au lieu d'une « Internal Server Error ».
    « Retry-After » dit a la page qu'elle peut redemander une fois (commun.js, m.js).
    Ajoute apres le portier, donc autour de lui : il lit lui aussi la base (session)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        commencee = False

        async def envoyer(message):
            nonlocal commencee
            commencee = True
            await send(message)

        try:
            await self.app(scope, receive, envoyer)
        except (PoolTimeout, psycopg.OperationalError) as e:
            if scope["type"] != "http" or commencee:
                raise
            print("Base injoignable :", scope["path"], type(e).__name__, str(e)[:200])
            reponse = JSONResponse({"detail": "La base de données ne répond pas. Réessaie dans un instant."},
                                   status_code=503, headers={"Retry-After": "2", "Cache-Control": "no-store"})
            await reponse(scope, receive, send)


app.add_middleware(BaseInjoignable)

# Routes /api de chaque module (l'ordre n'a pas d'importance entre modules).
for module in (acces, alertes, corbeille, propositions, resume, rappels, recherche, auth, notes, courses, documents, objets, finance, cuisine, nutrition, meteo, calendriers, agenda, montre, montre_fichiers, photos, compteurs, sport_fit, appli_sport, recurrences, cuisine_auto, depot, obsidian, navi, recap, veille, debrief, reseau, presence, silences, finance_import, finance_suivi, finance_mois, livres, navi_prise, navi_agent, navi_tout, navi_seule, mesures, freebox_reglages, tablette, notifications, ressenti, objectifs, charge, menu, bilan, contacts, contacts_photos, double_auth, mails, navi_direct, chevauchements, navi_argent, messages, messages_fiches, messages_import, messages_personnes, messages_photos, domaine):
    app.include_router(module.router)

# Sert la page (et tout le dossier static) a la racine du site.
# IMPORTANT : doit rester en DERNIER, apres toutes les routes /api.
app.mount("/", Pages(directory="static", html=True), name="static")
