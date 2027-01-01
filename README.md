# Mon Hub Perso

Un tableau de bord personnel, auto-hébergé, qui réunit ce que l'on confie d'habitude à dix services en ligne : sommeil et sport, cuisine, agenda, finances, notes, documents, photos, mots de passe, état du réseau de la maison, et une assistante qui peut tourner entièrement en local.

Son principe tient en une phrase : **rien ne sort de la machine sans une raison évaluée**. Le hub n'a aucune porte ouverte sur Internet, il se consulte depuis la maison ou par un VPN.

**[Read this page in English](README.en.md)**

![Page d'accueil du hub, avec la météo, les aliments à finir et la nuit passée](docs/captures/accueil.png)

<sub>Toutes les captures montrent des données inventées (`app/donnees_exemple.py`).</sub>

## Ce qui se passe côté réseau et sécurité

![Schéma de sécurité : une seule entrée par Caddy, des réseaux séparés sans sortie, un agent d'IA enfermé et des sorties choisies une par une](docs/schemas/securite-fr.svg)

- **Un seul point d'entrée.** Caddy est le seul conteneur qui publie des ports. La base et le coffre de mots de passe sont sur un réseau Docker `internal` : même compromis, ils ne peuvent rien envoyer dehors.
- **Le moteur d'IA est enfermé.** Il ne voit que le hub, n'a ni sortie, ni disque, ni clé d'API. C'est un relais du hub qui choisit le modèle, retire les outils non permis, compte la dépense et décide de ce qui peut partir, domaine par domaine.
- **L'accès à Docker est isolé.** La prise Docker vaut les droits root : un seul conteneur la voit, il n'a aucun réseau, aucun secret et aucune capacité Linux. Il est éteint par défaut.
- **Une connexion se valide.** PBKDF2 à 600 000 tours, sessions et jetons gardés en base sous forme d'empreintes, freinage des essais, double authentification par signature sur le téléphone, code sur la tablette ou code papier à usage unique.
- **Des jetons à portée étroite.** Six niveaux de droits. Un jeton « proposition » ne modifie rien : ses écritures attendent une validation.
- **Des pages strictes.** La politique CSP interdit tout script écrit dans une page, et tout script ou style venu d'ailleurs. Aucun CDN : bibliothèques et polices sont servies par le hub.
- **Un contenu extérieur ne donne pas d'ordre.** Après la lecture d'un texte venu d'ailleurs, les écritures de l'assistante deviennent des propositions à valider.
- **Des tests qui gardent ces choix.** Environ 1 800 tests automatiques, dont une série qui lit `docker-compose.yml` et le `Caddyfile`, et échoue si un port s'ouvre, si un secret est écrit en clair ou si la base gagne une sortie.

Le détail, les menaces prises en compte et **les limites connues** sont dans [docs/SECURITE.md](docs/SECURITE.md).

## Ce que fait le hub

| Domaine | Contenu |
| --- | --- |
| Santé et sport | Montres connectées de toutes marques (nuits, récupération, activité), séances `.fit`, `.gpx` et `.tcx` analysées (allure, puissance, zones, charge, records), ressenti, garde-fou de charge, objectifs |
| Cuisine | Frigo et péremptions, recettes, macros, objectif calorique selon la charge, menu de la semaine, courses |
| Agenda | Plusieurs calendriers, abonnements ICS, chevauchements, rappels |
| Finance | Relevés de presque toutes les banques (CSV, Excel, CAMT, MT940, OFX, QIF) importés sans doublons, solde calculé, budgets, abonnements, patrimoine |
| Notes, documents, livres, photos | Coffre compatible Obsidian, rangement automatique des PDF, liseuse EPUB, galerie et carte |
| Réseau de la maison | Appareils présents, alerte sur un appareil inconnu, services, disques, sur une tablette murale |
| Assistante « Navi » | Modèle local (Ollama) ou en ligne au choix, écritures annulables, tout ce qui est chiffré est calculé par le code |

**Aucune marque imposée.** Polar, Garmin et Coros ont leur connecteur, les autres montres passent par un fichier. Toute messagerie IMAP peut être reliée, et aucun identifiant bancaire n'est jamais demandé. Ce qui marche avec quoi, et ce qui n'a pas encore été essayé avec de vrais comptes, est écrit dans [docs/CONNEXIONS.md](docs/CONNEXIONS.md).

Chaque suppression passe par une corbeille de 30 jours, et un test lit le code pour le vérifier.

<p>
  <img src="docs/captures/seance.png" width="49%" alt="Détail d'une sortie à vélo : vitesse, puissance, fréquence cardiaque, altitude">
  <img src="docs/captures/bilan.png" width="49%" alt="Bilan du mois : sommeil et sport comparés au mois précédent">
  <img src="docs/captures/finance.png" width="49%" alt="Finances du mois par catégorie">
  <img src="docs/captures/acces.png" width="49%" alt="Appareils connectés et validation des connexions">
</p>

![Le hub sur un téléphone : accueil, cuisine et séances](docs/captures/telephone.png)

## Essayer

Il faut Linux, Docker avec Compose, et environ 2 Go de mémoire libre.

```sh
cp .env.example .env
chmod 600 .env
```

Dans `.env`, indiquer `HUB_IP` (l'adresse du serveur) et `POSTGRES_PASSWORD` (à créer avec `openssl rand -hex 24`), puis :

```sh
docker compose up -d --build
docker compose exec app python donnees_exemple.py
```

Ouvrir ensuite `https://ADRESSE_DU_SERVEUR/` et choisir le mot de passe. La deuxième commande est facultative : elle remplit un hub vide avec des données inventées, et refuse de toucher à un hub qui contient déjà quelque chose.

Le guide complet (certificat, noms, services reliés, sauvegardes, restauration) est dans [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Tests

```sh
outils/tests-hub.sh
```

Les tests tournent dans des conteneurs à part, avec une base vide en mémoire et un réseau sans sortie. Ils ne lisent ni la vraie base, ni le `.env`. Voir [tests/LISEZMOI.md](tests/LISEZMOI.md).

## Technique

Python et FastAPI, PostgreSQL 16, psycopg 3, JavaScript sans framework ni étape de construction, Caddy, Vaultwarden, Docker Compose. L'organisation du code et les choix qui l'expliquent sont dans [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Les commentaires « Lot N » datent les étapes de développement : le hub a été construit par petites livraisons numérotées, chacune testée avant la suivante.

## Écrit avec l'aide d'une IA

Le code, les tests et la documentation ont été écrits avec Claude, l'IA d'Anthropic. Les besoins, les choix (ce qui sort de la machine, ce qui reste cloisonné, ce qui est refusé), l'installation et l'usage au quotidien sont les miens.

## Ce qui n'est pas dans ce dépôt

- **Les applications Android.** Elles ajoutent les notifications, la validation par empreinte digitale et la lecture des messages. Sans elles, le hub marche, mais ces fonctions restent éteintes.
- **L'outil d'administration du serveur** (déploiement, mise à jour, redémarrage). Il a des droits root, il vit donc hors du hub, à part.

C'est un projet personnel, fait pour un seul utilisateur. L'interface est en français. Il est publié comme exemple et sans garantie de suivi.

## Licence

[MIT](LICENSE). Les bibliothèques et polices jointes gardent leur propre licence : [LICENCES-TIERS.md](LICENCES-TIERS.md).
