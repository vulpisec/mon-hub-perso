# Installation

Les commandes se lancent dans le dossier du projet, sur le serveur, avec un compte qui a le droit d'utiliser Docker.

## 1. Préparer

Le serveur a besoin d'une adresse fixe sur le réseau local, de Docker avec Compose, et des ports 443 et 2443 libres.

```sh
cp .env.example .env
chmod 600 .env
openssl rand -hex 24
```

Dans `.env`, indiquer l'adresse du serveur (`HUB_IP`) et coller le mot de passe créé par la dernière commande (`POSTGRES_PASSWORD`). Chaque réglage y est expliqué ; tout le reste est facultatif.

## 2. Démarrer

```sh
docker compose up -d --build
docker compose ps
```

Ouvrir `https://ADRESSE/` et choisir **tout de suite** le mot de passe du hub : tant qu'il n'existe pas, le premier visiteur peut le faire.

Le navigateur prévient que le certificat est inconnu : c'est normal avant l'étape suivante.

## 3. Installer le certificat racine

Caddy crée sa propre autorité. Exporter son certificat public :

```sh
docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./caddy-racine.crt
```

L'installer ensuite comme autorité de confiance sur chaque appareil. Ce fichier n'est pas secret ; la clé privée, elle, reste dans le volume de Caddy.

## 4. Donner un nom (facultatif)

Un nom est nécessaire pour une clé de sécurité, qu'un navigateur refuse sur une adresse IP. Déclarer `hub.home.arpa` et `coffre.home.arpa` dans le DNS de la maison ou dans le fichier `hosts` des appareils, ou choisir d'autres noms dans `.env` (`HUB_NOM`, `COFFRE_NOM`), puis :

```sh
docker compose up -d --force-recreate caddy
```

Ne pas ouvrir de port sur la box. Pour un accès depuis l'extérieur, utiliser un VPN comme WireGuard.

## 5. Coffre de mots de passe

Les inscriptions à Vaultwarden sont fermées. Pour créer son compte, mettre `SIGNUPS_ALLOWED` à `"true"` dans `docker-compose.yml`, lancer `docker compose up -d`, créer le compte sur `https://ADRESSE:2443/`, puis remettre `"false"` et relancer. Un test vérifie que la valeur publiée reste `"false"`.

## 6. Relier des services (facultatif)

| Service | Comment |
| --- | --- |
| Assistante locale | Installer Ollama sur une machine du réseau, puis son adresse dans la page Navi |
| Assistante avec un modèle au choix | `sudo outils/navi-agent-configurer.sh`, puis `COMPOSE_PROFILES=hermes` dans `.env` |
| Montre, application de sport | Identifiants ou clé dans `.env` selon la marque, ou simple import de fichiers : [CONNEXIONS.md](CONNEXIONS.md) |
| Banque | Rien à relier : importer les relevés dans la page Finance |
| Freebox | `sudo outils/freebox-autoriser.sh`, puis accepter sur l'écran de la box |
| TrueNAS | Créer un compte en lecture seule, puis `sudo HOTE=adresse:port outils/truenas-autoriser.sh` |
| Mails (lecture, toute messagerie IMAP) | `sudo outils/mails-autoriser.sh` |
| Mesures des conteneurs | `COMPOSE_PROFILES=mesures`, après avoir lu les limites dans [SECURITE.md](SECURITE.md) |

Les scripts demandent les secrets sans les afficher et les rangent dans `.env`. Ils se terminent par la commande à lancer pour appliquer.

Si TrueNAS tourne sur le même serveur, son interface doit quitter le port 443 : 444 est l'adresse attendue par défaut, à changer avec `TRUENAS_URL`.

## 7. Sauvegarder

```sh
sudo outils/sauvegarder.sh /chemin/vers/un/autre/disque 7
```

Le script produit une archive datée, la relit, puis n'en garde que les 7 plus récentes. À lancer chaque nuit par une tâche planifiée. Le hub affiche la dernière réussite et prévient en cas d'échec ou de retard.

**L'archive contient le `.env` et le coffre** : la ranger comme un secret.

## 8. Restaurer

À essayer une fois avant d'en avoir besoin, sur une autre machine ou un autre projet Compose.

1. Extraire l'archive et vérifier son contenu : `sha256sum -c SHA256SUMS` dans le dossier extrait.
2. Cloner ce dépôt dans un nouveau dossier, puis y recopier le contenu de `config/`, `.env` compris.
3. Créer les volumes : `docker compose up -d --build`, puis `docker compose stop app vaultwarden caddy`.
4. Remettre la base :

```sh
docker compose exec -T db sh -c 'psql -q -v ON_ERROR_STOP=1 -o /dev/null -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < DOSSIER_EXTRAIT/base.sql
```

5. Remettre chaque volume. **Cette commande vide le volume avant de le remplir** :

```sh
docker run --rm -v NOM_DU_VOLUME:/cible -v DOSSIER_EXTRAIT:/sauv:ro alpine sh -c 'find /cible -mindepth 1 -delete && tar xzf /sauv/FICHIER -C /cible'
```

| Fichier | Volume (précédé du nom du projet, voir `docker volume ls`) |
| --- | --- |
| `fichiers.tar.gz` | `hub-fichiers-data` |
| `notes.tar.gz` | `hub-obsidian` |
| `coffre.tar.gz` | `hub-vaultwarden-data` |
| `caddy.tar.gz` | `hub-caddy-data` |

6. Redémarrer : `docker compose up -d`.

## 9. Mettre à jour

```sh
outils/tests-hub.sh
docker compose up -d --build
```

Ne pas déployer si un test échoue. Sauvegarder avant : les étapes de la base avancent seules au démarrage et ne reviennent pas en arrière.

Après un changement du `Caddyfile`, recréer Caddy : `docker compose up -d --force-recreate caddy`.
