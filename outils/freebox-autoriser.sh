#!/bin/sh
# Mon Hub Perso — lot 30. Autorise le hub aupres de la Freebox (une seule fois). A lancer en root sur le serveur.
#   outils/freebox-autoriser.sh
# 1. Le hub (conteneur hub-app, deja a jour du lot 30) demande un jeton d'application a la box.
# 2. Un message s'affiche sur la Freebox : il faut repondre OUI avec les boutons de la box (3 minutes au plus).
# 3. Le jeton est ajoute a la fin de .env (FREEBOX_APP_TOKEN), sans jamais s'afficher a l'ecran.
# Ensuite : docker compose up -d   (pour que le hub lise le jeton).
# Pour retirer l'acces plus tard : Freebox OS > Parametres de la Freebox > Gestion des acces > Applications,
# puis supprimer la ligne FREEBOX_APP_TOKEN du .env.
set -u
ENV_HUB=${ENV_HUB:-$(cd "$(dirname "$0")/.." && pwd)/.env}      # le .env du projet, à côté de docker-compose.yml

if [ "$(id -u)" != "0" ]; then
    echo "A lancer en root."
    exit 1
fi
if [ ! -f "$ENV_HUB" ]; then
    echo "$ENV_HUB introuvable : rien n'a ete fait."
    exit 1
fi
if grep -q '^FREEBOX_APP_TOKEN=.' "$ENV_HUB"; then
    echo "Un jeton Freebox est deja dans $ENV_HUB : rien a faire."
    echo "Pour recommencer, retire d'abord la ligne FREEBOX_APP_TOKEN de ce fichier."
    exit 1
fi
if ! docker exec hub-app test -f /app/freebox.py; then
    echo "Le hub n'a pas encore le lot 30 (freebox.py absent) : deploie-le d'abord."
    exit 1
fi

jeton=$(docker exec hub-app python freebox.py autoriser)
code=$?
if [ $code -ne 0 ] || [ -z "$jeton" ]; then
    echo "Autorisation non obtenue : rien n'a ete ecrit dans $ENV_HUB."
    exit 1
fi
case "$jeton" in
    *[!A-Za-z0-9+/=_-]*)
        echo "Reponse inattendue de la box : rien n'a ete ecrit."
        exit 1
        ;;
esac

if [ -n "$(tail -c 1 "$ENV_HUB")" ]; then
    printf '\n' >> "$ENV_HUB"
fi
printf 'FREEBOX_APP_TOKEN=%s\n' "$jeton" >> "$ENV_HUB"
chmod 600 "$ENV_HUB"
chown root:root "$ENV_HUB"
echo "Jeton enregistre dans $ENV_HUB (droits 600)."
echo "Etape suivante : docker compose up -d"
