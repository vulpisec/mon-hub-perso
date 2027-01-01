# Tests automatiques du hub

Lot 27 : socle et tests P1 des sections 1 à 3 du plan (socle, sécurité et accès, protection des données).
Lot 28 : tests P1 de Navi (section 5) : encadrement des écritures, propositions, journal, injection, récap du matin.
Lot 29 : tests de configuration (docker-compose.yml et Caddyfile, lus en lecture seule).
Lot 30 : écran réseau de la tablette (jeton kiosque, fiches des appareils, Freebox simulée).
Lot 39 : livres EPUB (ajout, lecture, place retenue, corbeille).
Lot 50 : tests plus rapides (en parallèle).
Lot 33 : refonte Finance (soldes calculés, virements, import CSV/OFX/QIF, règles, budgets, abonnements, patrimoine).
Lot 76 : boîtes Outlook dans le tri des mails (faux Microsoft, jetons, origine vérifiée).
Lot 91 : le hub complet sur le téléphone (barre du bas, page « Tout », semaine jour par jour ; retouches du lot 93), `test_65_telephone.py`.
Lot 32 : revue d'usage (FC de repos des nuits, pièces et entretiens, Je mange, silence des rappels, facture et garantie, notes rapides vers Obsidian).

## Lancer les tests (shell root du serveur)

- `outils/tests-hub.sh` lance tous les tests, plusieurs à la fois (lot 50 : de 2 à 6 processus selon le processeur, un cœur reste libre).
- `outils/tests-hub.sh -k corbeille` lance seulement les tests dont le nom contient « corbeille ».
- `outils/tests-hub.sh -n 0` lance un test à la fois, comme avant le lot 50 (utile si un échec paraît venir du parallèle).
- `outils/tests-hub.sh references` enregistre les références dans `tests/reference/` (liste des routes, empreintes des étapes de migration). À lancer une fois au départ, puis après chaque lot validé qui ajoute des routes ou une étape de migration.

Règle : **aucun déploiement si un test échoue** (le script finit par « AU MOINS UN TEST ÉCHOUE »).

## Comment ça marche

- Conteneur dédié construit depuis `app/` (même base que le hub, plus pytest), avec une base PostgreSQL de test vide en mémoire. Ni la vraie base ni les vrais fichiers ne sont touchés, et aucun secret du `.env` n'est utilisé.
- Réseau isolé, sans aucune sortie. De plus, `conftest.py` bloque toute connexion sortante : un appel à une montre, Open-Meteo ou Ollama reçoit une erreur réseau, comme si le service était injoignable.
- Avant chaque test, toutes les tables sont vidées puis les données de départ des migrations sont remises, et le coffre Obsidian de test (`/tmp/obsidian-test`) est vidé.
- En parallèle, chaque processus a sa base (`hubtest_gw0`…), son dossier de données et son coffre de test, dans `/tmp/hub-tests-paralleles/`. Un test qui écrit quand même dans `/app/data`, partagé, échoue avec un message clair.
- Seules les tables qui ont servi sont vidées ; un hachage de mot de passe déjà calculé avec les mêmes entrées n'est pas refait.
- Navi n'appelle jamais de vrai modèle : ses appels d'outils sont simulés (`ModeleSimule` dans `test_11_navi.py`).
- `conftest.py` refuse de tourner hors du conteneur de test (`HUB_TESTS=1`, base « hubtest… », serveur autre que « db »).

## Fichiers

| Fichier | Contenu |
| --- | --- |
| `conftest.py` | Socle : garde-fous, base de test, blocage du réseau, fixtures (client, session, jetons, SQL) |
| `test_01_migrations.py` | Base vide, idempotence, base arrêtée en cours de route, étapes déjà appliquées inchangées |
| `test_02_demarrage.py` | Routes de tous les modules présentes, documentation de l'API désactivée |
| `test_03_auth.py` | Mot de passe, sessions, cookie, hachage, freinage des essais |
| `test_04_portier.py` | Accès sans session, chemins publics, contrôle de l'origine, clé interne de rejeu |
| `test_05_jetons.py` | Droits des jetons, zones interdites, révocation, jetons invalides |
| `test_06_journal.py` | Journal des actions (et jamais le contenu des requêtes) |
| `test_07_corbeille.py` | Suppression puis restauration pour chaque module, liens, échecs propres |
| `test_08_garde_fou_suppressions.py` | Lecture du code : aucune suppression de données sans corbeille |
| `test_09_propositions.py` | Propositions des jetons : enregistrement, acceptation, refus, taille |
| `test_10_sauvegardes.py` | Suivi des sauvegardes et alerte urgente |
| `test_11_navi.py` | Navi : écritures confinées, propositions, journal, injection (modèle simulé), robustesse |
| `test_12_recap.py` | Récap du matin (sans Ollama, une fois par jour, 3 h de retard au plus), veille |
| `test_13_configuration.py` | Réseau cloisonné, ports publiés, Vaultwarden fermé, ntfy retiré pour de bon (lot 68), secrets jamais en clair, en-têtes Caddy, TrueNAS en wss (lot 31), Hermes isolé avec le hub (lot 43), règle stricte des scripts appliquée (lot 46) |
| `test_14_reseau.py` | Écran réseau : jeton kiosque limité, association, fiches d'appareils, Freebox simulée, page publique sans donnée |
| `test_15_presence_truenas.py` | Lot 31 : arrivées et départs (délai de 10 min, box injoignable), alerte appareil inconnu, historique, case « mon téléphone », sauvegarde et service externe à l'écran, TrueNAS simulé (lecture, alertes, clé jamais envoyée si le certificat diffère) |
| `test_16_usage.py` | Lot 32 : FC de repos tirée des nuits, pièces et entretiens du matériel (km, alertes, corbeille), « Je mange » depuis le stock, silence des rappels par jour, période et congés, garantie et facture des objets, copie des notes rapides dans le coffre, suivi de Navi entre PC et téléphone |
| `test_17_finance.py` | Lot 33 : compte par défaut, solde calculé depuis les relevés de solde, virements, modification et filtres des mouvements, règles de catégorie, import CSV (débit/crédit, sans titres, opérations détaillées), OFX et QIF avec doublons, rapprochement et annulation, budgets et alertes, abonnements (échéances, rappel, suggestions), patrimoine, projets liés à un compte, outil Finance de Navi |
| `test_19_livres.py` | Lot 39 : lecture des .epub (titre, sommaire EPUB 2 et 3, couverture), fichiers refusés (DRM, abîmés, zip piégé), contenu jamais servi comme une page web, place retenue entre appareils, corbeille |
| `test_20_vitesse.py` | Lot 40 : scripts et styles numérotés (gardés par le navigateur, repris dès qu'ils changent, toujours derrière la connexion), séances et notes gardées en mémoire jamais périmées, météo sans attente, recherche d'aliments en deux temps, miniatures |
| `test_21_navi_prise.py` | Lot 41 : prise de Navi pour un agent (coupée au départ, jeton « navi » limité à cette adresse, sujets fermés refusés par le hub, agenda du travail réduit à « occupé », écritures en propositions après un contenu extérieur, aperçu, règles de l'utilisateur) |
| `test_22_navigation.py` | Lot 42 : menu et pages (chaque carte existe et reste atteignable, aucun lien dans le vide, propositions chez Navi), rien chargé d'internet, téléphone (cinq boutons, toutes les vues atteignables, fichiers gardés hors connexion) |
| `test_23_navi_agent.py` | Lot 43 : Navi avec Hermes et un modèle au choix (faux Hermes, faux fournisseur) : modèle, clé et outils imposés par le hub, aucun sujet fermé ne sort, réponses de la Navi locale jamais renvoyées en ligne, plafond, dépense comptée même après Stop, secours par la Navi locale, jeton limité à deux adresses |
| `test_24_animations.py` | Lot 44 : animations (chargées sur PC et téléphone, toutes coupables par le bouton ou le réglage de l'appareil, rien ne reste invisible) |
| `test_25_fluidite_fiabilite.py` | Lot 45 : beaucoup de demandes à la fois sans blocage, base arrêtée signalée en clair, conflits Syncthing signalés, lectures redemandées une fois (jamais les ajouts) |
| `test_26_securite.py` | Lot 46 : textes protégés dans les attributs des pages, aucun script écrit dans une page, couleurs contrôlées, liens de calendriers jamais redirigés vers le réseau local (le reste du lot est dans `test_03`, `test_05` et `test_13`) |
| `test_27_appli_sport.py` | Lot 47 : natation refusée à tort (sans mention « piscine », sans durée, sans longueurs nagées), raison d'un refus affichée, reprise des séances refusées par le bouton Synchroniser |
| `test_28_navi_seule.py` | Lot 48 : Navi travaille seule (calendrier d'entraînement lu dans le coffre, sport suspendu au départ, sorties du week-end déplacées selon la météo à plus de 24 h, proposées sinon, seulement dans le calendrier Sport, heures de travail et autres événements respectés, retour en arrière, débrief accordé), séance complète de la veille, garde-fous de charge, pause générale |
| `test_29_tablette.py` | Lot 49 : écran de la tablette (Serveur en direct sans attendre aucun service, processeur et température, TrueNAS relu en arrière-plan sans être sollicité plus souvent, un seul calcul pour plusieurs écrans, couleurs du hub, page légère) |
| `test_30_mesures.py` | Lot 51 : détail d'un service et du serveur (programme des mesures avec un faux Docker : lectures seulement, aucun secret recopié ; chiffres périmés jamais montrés ; jeton kiosque ; cœurs, disques, courbes) |
| `test_31_visiteurs.py` | Lot 52 : appareils associés aux contacts (arrivée annoncée une fois, réglage « me prévenir »), appareil inconnu (alerte maximale en l'absence de l'utilisateur, normale sinon, retour accompagné), recherche de noms limitée pour la tablette, outil Présence de Navi fermé aux modèles en ligne |
| `test_32_freebox_reglages.py` | Lot 54 : réglages de la Freebox sur la tablette (lecture libre, code de la tablette à chaque modification et essais freinés, aucun accès durable, adresses IP et DNS contrôlés avant d'écrire, écritures limitées sur la box, droit manquant expliqué) |
| `test_33_tablette_maison.py` | Lot 56 : météo et courses sur la tablette (jeton kiosque limité à lire, ajouter et cocher ; ni suppression, ni agenda ; pas de doublon), texte des alertes TrueNAS, batterie. Lot 57 : disque système reconnu dans le vrai texte de TrueNAS, version de la page suivie pour que l'écran se recharge seul |
| `test_34_notifications.py` | Lot 58 : notifications gardées et envoyées par le hub (rien de gardé sans téléphone relié, rattrapage après une coupure, jeton limité aux notifications, écoute coupée dès que l'accès est retiré, base en panne sans effet, purge à 30 jours). Lot 68 : le hub n'envoie plus rien vers ntfy |
| `test_35_connexions.py` | Lot 59 : mot de passe changé, appareils connectés, « tout déconnecter » (téléphones compris, tablette gardée), notification après des essais ratés, code de la tablette (bloqué après 20 essais ratés, essais envoyés en même temps), appareil approuvé signalé, réglages sensibles d'une fiche, présences et contacts fermés aux autres jetons |
| `test_36_ressenti.py` | Lot 60 : ressenti des séances (notes contrôlées, question posée une fois et jamais la nuit ni pour un trajet, repères calculés par le hub, réglages, débrief et Navi, charge et forme inchangées, corbeille) |
| `test_37_objectifs_charge.py` | Lot 61 : événements sportifs (saisie contrôlée, corbeille, échéances de la note proposées et jamais ajoutées seules), semaines (type choisi ou lu, prévu et réalisé), garde-fou de charge (seuil abaissé par le ressenti, silence sans assez de recul, une notification par semaine, rien quand le sport est suspendu, séance jamais changée) |
| `test_38_menu.py` | Lot 62 : menu de la semaine (péremptions, restes, portions selon l'objectif du jour, refus jamais proposés, choix de l'utilisateur gardés, courses remplies à la validation et jamais en double, repas mangé une seule fois), Navi (choix impossibles ignorés, réponse illisible ou PC éteint : le menu du hub reste, aucun nombre écrit par elle, règles jamais envoyées en ligne si « Notes » est fermé), idées de recettes, note nutrition jamais remplacée, préparation automatique |
| `test_39_bilan.py` | Lot 63 : bilan du mois (périodes comparées, moyennes et écarts, trajets et natation sans FC, jours notés, dépenses et budgets, comparaison refusée sans assez de données, un domaine en panne sans effet sur les autres, fermé à tous les jetons, jamais lu par Navi) ; lot 66 : données des graphiques (jours sans donnée, semaines du mois, parts qui font un tout, dépenses cumulées, rien à dessiner sans données) |
| `test_40_contacts.py` | Lot 64 : contacts (anciennes fiches lues sans être touchées, coordonnées sous une seule forme, seul ce qui change est écrit, fiche modifiée ailleurs, fiche courte pour Navi, fermé à tous les jetons, ouvrir les notes en ligne n'ouvre pas les contacts) |
| `test_41_notes_cachees.py` | Lot 65 : fiches de contact cachées des notes et des téléchargements, import, corbeilles, recherche |
| `test_42_notes_en_deux_parties.py` | Lot 67 : import et export séparés, un import dans « Mes notes » ne touche jamais celles de Navi et du hub, et l'inverse |
| `test_43_double_auth.py` | Lot 69 : le mot de passe seul n'ouvre rien une fois la protection allumée ; téléphone (signature), tablette (code), codes papier, téléphone perdu, droits de chaque jeton, dernier recours sur le serveur |
| `test_44_mails.py` | Lot 70 : mails triés par Navi (faux serveur IMAP, avec et sans les ajouts de Gmail, faux Ollama) : boîte jamais modifiée, texte effacé après le tri, PC éteint, un mail ne donne aucun ordre, domaine imité jamais accusé, corrections retenues, mot de passe jamais montré, fermé aux jetons et aux modèles en ligne |
| `test_45_navi_notes.py` | Lot 71 : notes de Navi (vrais titres des fiches proposés selon la question, deux fiches au plus, fiches privées et mémoire jamais envoyées en ligne, partie d'une note longue, même fait jamais noté deux fois, santé, famille et argent seulement sur demande, effacer un fait ou changer une règle seulement après accord) |
| `test_46_navi_direct.py` | Lot 72 : écritures directes de Navi (« Annuler » remet l'état d'avant, refus si la ligne a changé depuis, une ligne ajoutée part à la corbeille, un seul avis par jour, tables permises seulement) |
| `test_47_chevauchements.py` | Lot 72 : événements sur le même créneau (heure de fin gardée d'Outlook, fin supposée, journées et événements libres ignorés, sport suspendu, aucun titre dans l'alerte, « c'est normal ») |
| `test_48_navi_quotidien.py` | Lot 72 : agenda, cuisine et sport tenus par Navi (écriture directe, sa propre idée jamais sur un créneau pris, suppression et texte extérieur en propositions, calendrier du travail et événements récurrents intouchables) |
| `test_49_navi_argent.py` | Lot 73 : dépenses rangées, budgets et abonnements tenus par Navi (montant ou nom absent du message = proposition, jamais refait après « Annuler », argent toujours sur la Navi locale) |
| `test_50_factures_documents.py` | Lot 75 : factures des objets cachées de Documents et de la recherche, réapparition si le lien ou l'objet disparaît, dossier jamais supprimé avec une facture cachée |
| `test_51_messages.py` | Lot 74 : messages préparés par Navi (faux Ollama) : rien ne part sans accord sur ce texte, jamais deux fois, accord annulé par un nouveau message, personnes non suivies ignorées, un message ne donne aucun ordre, danger et arnaque sans brouillon, jeton du téléphone incapable de lire ou d'accorder, purge à 30 jours |
| `test_53_messages_fiches.py` | Lot 77 : ce que les nouveaux messages apprennent, proposé pour la fiche (rien d'écrit sans « Noter », source inventée ou message de l'utilisateur refusés, réglage « Navi répond » intouchable, argent et détresse jamais relus, une seule relecture), où la réception s'arrête |
| `test_54_messages_import.py` | Lot 77 : anciens messages (WhatsApp, Instagram, SMS : dates, emojis, zip), groupes et fiches de travail écartés, relecture reprise après une coupure, texte effacé à la fin |
| `test_55_messages_personnes.py` | Lot 78 : carnet d'adresses, liste oui / non, fiches créées depuis une conversation |
| `test_56_navi_tout.py` | Lot 79 : bouton « Claude gère tout Navi » (essai avant d'allumer, réglages d'avant retrouvés, sujets ouverts à Navi seulement, chaque tâche de fond, plafond, panne et surcharge, bouton éteint en cours de tri) |
| `test_57_argent_restes.py` | Lot 80 : dépense non reconnue redemandée (bouton, nouvelle catégorie, autre modèle), annulée jamais refaite, réponse vide jamais prise pour un non, raison affichée pour chaque dépense qui reste |
| `test_58_argent_virements.py` | Lot 81 : virements entre les comptes de l'utilisateur sortis des dépenses à sa demande (par destinataire ou par opération, annulables, prochains suivis, jamais devinés sur un nom) |
| `test_59_argent_livrets.py` | Lot 82 : virements entre le compte courant et deux livrets importés, au même libellé (un groupe par compte, bon livret retrouvé d'après les relevés, argent qui revient, vrais revenus) |
| `test_60_projet_comptes.py` | Lot 83 : un projet d'épargne suit plusieurs comptes (somme des soldes, compte supprimé puis restauré, anciens projets gardés) ; détail d'un budget égal à sa barre |
| `test_61_mois_compte.py` | Lot 83 : salaire et loyer de fin de mois comptés le mois suivant (bilan, budgets, Bilan du mois, Navi), dates et soldes inchangés, choix à la main |
| `test_62_contacts_messages.py` | Lot 84 : messages rangés avec les contacts (liens dans les deux sens, anciennes adresses) ; une photo par contact (réduite, sans position, corbeille, renommage, ménage, carnet d'adresses) |
| `test_63_messages_propositions.py` | Lot 85 : toujours une réponse à relire (prudente si Navi hésite, ou selon ce que l'utilisateur demande) ; identifiants et mots de passe cachés avant tout modèle (brouillons, fiches, imports) |
| `test_64_messages_photos.py` | Lot 87 : photos des conversations, reçues du téléphone ou préparées pour l'envoi (type vérifié, GPS retiré, droits, ménage, jamais données à Navi) |
| `test_67_donnees_exemple.py` | Données d'exemple : un hub vide se remplit, un hub qui contient quelque chose n'est jamais touché |
| `test_68_montres.py` | Connecteurs de montres (faux services Polar, Garmin et Coros), imports Apple Santé, CSV et JSON, séances GPX et TCX, aucune marque dans les pages |
| `test_69_releves.py` | Relevés bancaires CAMT, MT940, XLSX et CSV en plusieurs langues, XML piégés refusés |
| `empreintes.py`, `generer_references.py` | Outils des tests anti-régression |
| `reference/` | Références enregistrées sur le serveur (ne pas modifier à la main) |

## Ajouter un test

- Un test ne compte jamais sur ce qu'un autre a laissé : l'ordre change d'un lancement à l'autre. Une base ou un dossier fixe créé par un test doit porter le nom du processus (`PROCESSUS` dans `conftest.py`).
- Un bug corrigé reçoit son test (dans le fichier du domaine concerné).
- Nouvelle suppression directe dans le code : la faire passer par `corbeille.mettre`, ou l'ajouter à la liste blanche de `test_08` avec sa justification.
- Nouveau chemin public dans `auth.py` : mettre à jour `PUBLICS_ATTENDUS` dans `test_04` (choix conscient).
