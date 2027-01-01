#!/bin/sh
# Mon Hub Perso — lot 70. Range dans le .env du hub l'acces a une boite mail (IMAP), pour le tri par Navi.
# A lancer en root sur le serveur :
#   outils/mails-autoriser.sh              relier une boite (ou changer son mot de passe d'application)
#   outils/mails-autoriser.sh retirer      enlever l'acces a toutes les boites
# Il faut un MOT DE PASSE D'APPLICATION, cree dans les reglages de la messagerie, jamais le mot de passe du compte
# (Gmail en donne un de 16 lettres). Outlook se relie depuis la page Mails du hub.
# Il ne s'affiche pas. Ensuite : docker compose up -d
set -u
ENV_HUB=${ENV_HUB:-$(cd "$(dirname "$0")/.." && pwd)/.env}      # le .env du projet, à côté de docker-compose.yml
umask 077

if [ "$(id -u)" != "0" ]; then
    echo "A lancer en root."
    exit 1
fi
if [ ! -f "$ENV_HUB" ]; then
    echo "$ENV_HUB introuvable : rien n'a ete fait."
    exit 1
fi

n=""
adresse=""
secret=""
serveur=""
case "${1:-}" in
    retirer) ;;
    "")
        printf "Adresse mail : "
        read -r adresse
        adresse=$(printf '%s' "$adresse" | tr -d ' ' | tr 'A-Z' 'a-z')
        case "$adresse" in
            *[!a-z0-9.@_+-]*|*@*@*|@*)
                echo "Adresse inattendue : rien n'a ete ecrit."
                exit 1
                ;;
            *@gmail.com|*@googlemail.com) ;;
            *@outlook.*|*@hotmail.*|*@live.*|*@msn.com)
                echo "Cette boite se relie depuis la page Mails du hub, pas ici."
                exit 1
                ;;
            *@*.*)
                printf "Serveur IMAP (ex. imap.exemple.org, donne par ta messagerie) : "
                read -r serveur
                serveur=$(printf '%s' "$serveur" | tr -d ' ' | tr 'A-Z' 'a-z')
                case "$serveur" in
                    ""|*[!a-z0-9.-]*|.*|-*)
                        echo "Serveur inattendu : rien n'a ete ecrit."
                        exit 1
                        ;;
                esac
                ;;
            *)
                echo "Adresse inattendue : rien n'a ete ecrit."
                exit 1
                ;;
        esac
        # Meme adresse : meme place. Sinon, la premiere place libre.
        for i in 1 2 3; do
            if grep -qxF "MAIL_${i}_ADRESSE=$adresse" "$ENV_HUB"; then n=$i; break; fi
        done
        if [ -z "$n" ]; then
            for i in 1 2 3; do
                if ! grep -q "^MAIL_${i}_ADRESSE=." "$ENV_HUB"; then n=$i; break; fi
            done
        fi
        if [ -z "$n" ]; then
            echo "Trois boites sont deja reliees : rien n'a ete ecrit."
            exit 1
        fi
        printf "Mot de passe d'application (il ne s'affiche pas), puis Entree : "
        trap 'stty echo 2>/dev/null; echo; exit 1' INT TERM
        stty -echo 2>/dev/null
        read -r secret
        stty echo 2>/dev/null
        trap - INT TERM
        echo
        if [ -z "$serveur" ]; then
            secret=$(printf '%s' "$secret" | tr -d ' ')
            case "$secret" in
                *[!A-Za-z]*) secret="" ;;
            esac
            if [ "${#secret}" -ne 16 ]; then
                echo "Un mot de passe d'application Gmail a 16 lettres : rien n'a ete ecrit."
                exit 1
            fi
        fi
        case "$secret" in
            ""|*"'"*|*"\\"*)
                echo "Mot de passe vide, ou avec une apostrophe ou une barre oblique inverse : rien n'a ete ecrit."
                exit 1
                ;;
        esac
        ;;
    *)
        echo "Utilisation : mails-autoriser.sh [retirer]"
        exit 1
        ;;
esac

tmp=$(mktemp "$ENV_HUB.XXXXXX") || exit 1
trap 'rm -f "$tmp"' EXIT
if [ -n "$n" ]; then
    grep -v "^MAIL_${n}_" "$ENV_HUB" > "$tmp"
else
    grep -v '^MAIL_[123]_' "$ENV_HUB" > "$tmp"
fi
if [ -s "$tmp" ] && [ -n "$(tail -c 1 "$tmp")" ]; then
    printf '\n' >> "$tmp"
fi
if [ -n "$n" ]; then
    printf "MAIL_%s_ADRESSE=%s\\nMAIL_%s_SECRET='%s'\\nMAIL_%s_SERVEUR=%s\\n" "$n" "$adresse" "$n" "$secret" "$n" "$serveur" >> "$tmp"
fi
secret=""
chmod 600 "$tmp"
chown root:root "$tmp"
mv "$tmp" "$ENV_HUB"
trap - EXIT
echo "Enregistre dans $ENV_HUB (droits 600). Le mot de passe n'a pas ete affiche."
echo "Ensuite : docker compose up -d"
