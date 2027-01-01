# Sécurité

Ce document dit contre quoi le hub se protège, comment, et ce qu'il ne fait pas.

![Schéma de sécurité du hub](schemas/securite-fr.svg)

## Contexte

Le hub garde des données intimes (santé, argent, contacts, mots de passe) pour **une seule personne**. Il tourne sur un serveur à la maison, joignable depuis le réseau local ou par un VPN. Il n'est pas conçu pour être ouvert à Internet, et rien dans ce dépôt ne l'y expose.

## Menaces prises en compte

| Menace | Réponse |
| --- | --- |
| Un appareil du réseau local devient hostile | HTTPS partout, mot de passe et second facteur, freinage, notification après cinq essais ratés |
| Un site web visité tente d'agir sur le hub | Cookie `SameSite=Lax`, `HttpOnly`, `Secure`, et contrôle de l'en-tête `Origin` sur chaque écriture |
| Un texte piégé (nom de produit, note, livre, mail) contient du code | Échappement, nettoyage par DOMPurify, CSP stricte : aucun script hors des fichiers du hub |
| Un texte piégé donne des ordres à l'assistante | Après une lecture extérieure, ses écritures deviennent des propositions ; les limites sont dans le code, pas dans les consignes |
| Un conteneur est compromis | Réseaux séparés, utilisateur sans droits, code en lecture seule, `no-new-privileges` |
| Un modèle en ligne apprend trop de choses | Domaines fermés par défaut (finance, contacts, notes, travail), tri fait par le hub, clés jamais données à l'agent |
| Une copie de la base fuit | Mot de passe, sessions, jetons et codes n'y sont que sous forme d'empreintes |
| Une erreur efface des données | Corbeille de 30 jours, écritures annulables, sauvegarde relue avant d'effacer l'ancienne |

## Réseau

Trois réseaux Docker :

- `interne` (`internal: true`) : Caddy, l'application, PostgreSQL, Vaultwarden. Aucune sortie, ni vers Internet, ni vers le réseau local.
- `agent` (`internal: true`) : l'application et Hermes, et personne d'autre.
- `sortie` : Caddy, pour ses ports, et l'application, pour les services choisis.

Seul Caddy publie des ports : 443 pour le hub, 2443 pour le coffre. Les certificats viennent de l'autorité interne de Caddy : aucun domaine public, aucune demande à l'extérieur.

## Connexion

- Mot de passe de 12 caractères au moins, haché par PBKDF2-SHA256 avec 600 000 tours.
- Le jeton de session n'est gardé que sous forme d'empreinte SHA-256. Durée de 30 jours, ou 4 heures sur un « ordinateur de passage ».
- Un essai est compté avant la vérification, pour que des essais simultanés ne passent pas entre les mailles. Chaque réponse est retardée à partir du cinquième échec, puis refusée après dix échecs d'une même adresse en 15 minutes.
- Second facteur facultatif : le bon mot de passe ouvre seulement une demande de deux minutes. Elle se valide par une signature sur le téléphone (clé P-256 dans sa puce de sécurité, le hub n'a que la clé publique) avec un numéro à deux chiffres, par un code sur la tablette, ou par un code papier à usage unique.
- Le second facteur ne s'allume qu'après un essai réussi de chaque moyen, pour ne pas s'enfermer dehors.

## Jetons d'API

| Droits | Ce qu'ils ouvrent |
| --- | --- |
| `lecture` | Requêtes `GET` seulement |
| `proposition` | Lecture ; les écritures attendent une validation |
| `ecriture` | Écriture directe, sauf zones réservées |
| `kiosque` | L'écran réseau de la tablette, rien d'autre |
| `navi` | La prise de l'assistante, rien d'autre |
| `notifications` | Les notifications du téléphone et la validation des connexions |

Aucun jeton ne peut changer le mot de passe, créer un jeton, accepter une proposition ou vider la corbeille. Toute écriture et tout refus sont notés dans un journal, sans le contenu des requêtes.

## Assistante

Un modèle de langage est traité comme un programme **non fiable** :

- il n'a que des outils précis, jamais la base, un terminal, des fichiers ou le web ;
- les chiffres sont calculés par le code et lui sont donnés tout faits ;
- le relais du hub vérifie qu'un message est bien en cours, impose le fournisseur et le modèle, et s'arrête au plafond de dépense ;
- avec un modèle en ligne, chaque domaine a un interrupteur. Un agenda de travail fermé devient « occupé », sans titre ni lieu ;
- un interrupteur séparé permet de tout confier à un modèle en ligne. Il est éteint par défaut, dit ce qui partira et demande une confirmation.

## Services extérieurs

- **TrueNAS** : compte en lecture seule. Le certificat étant auto-signé, le hub compare son empreinte SHA-256 à celle relevée à l'installation, et n'envoie pas la clé si elle diffère.
- **Freebox** : lecture, et deux écritures seulement (adresse réservée, DNS), avec un code redemandé à chaque fois.
- **Mails** : lecture par IMAP en mode `readonly`. Aucun message n'est modifié ni envoyé. Le contrôle d'origine d'une messagerie inconnue n'est pas cru tant que son nom n'a pas été indiqué.
- **Banques** : aucune connexion. Les relevés sont des fichiers ; les XML qui déclarent une DTD ou une entité sont refusés (XXE), et la taille décompressée d'un classeur est limitée.
- **Calendriers ICS** : les redirections vers une adresse privée sont refusées (SSRF).

## Limites connues

- **Le conteneur `mesures` lit la prise Docker.** Le `:ro` du montage ne protège que le fichier, pas ce que l'on demande à Docker : celui qui prend ce conteneur prend le serveur. Il n'a pour cela aucun réseau, et son programme ne fait que des lectures. Il est éteint par défaut ; un proxy de prise limité à quelques chemins serait une amélioration.
- **Les images ne sont pas épinglées** (`caddy:2`, `vaultwarden/server:latest`, paquets Python). Ce choix privilégie les correctifs et compte sur les tests pour repérer une casse. Une installation plus stricte épinglerait les empreintes.
- **Pas de chiffrement au repos.** Les volumes et les sauvegardes sont en clair : c'est au disque du serveur d'être chiffré. Une archive contient le `.env` et le coffre.
- **Certains secrets sont lisibles par l'application** : identifiants de services dans le `.env`, jetons OAuth en base. C'est nécessaire pour s'en servir sans intervention.
- **Les styles en ligne restent permis** (`style-src 'unsafe-inline'`), de même que les images `https:` pour les fonds de carte. Une note qui contient une image distante la charge donc depuis son site.
- **Le tout premier mot de passe est choisi par le premier visiteur.** Il faut le faire juste après le premier démarrage.
- **Les connecteurs de montres gardent un jeton ou une clé.** Ils ne font que des lectures, mais un jeton volé dans la base donnerait accès aux données de santé chez le fabricant. Coros ne propose pas d'autorisation limitée à la lecture : c'est le hub qui n'appelle qu'une liste fermée d'outils de lecture.
- **Pas d'audit externe.** Les contrôles viennent de l'auteur et des tests.

## Signaler un problème

Voir [SECURITY.md](../SECURITY.md).
