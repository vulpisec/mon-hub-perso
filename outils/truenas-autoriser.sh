#!/bin/sh
# Mon Hub Perso — lot 31. Range la clé d'API TrueNAS (compte en lecture seule) dans le .env du hub.
# A lancer en root sur le serveur :
#   outils/truenas-autoriser.sh               clé + empreinte du certificat (première fois)
#   outils/truenas-autoriser.sh certificat    empreinte seule (après un renouvellement du certificat de TrueNAS)
# 1. Relève l'empreinte SHA-256 du certificat de l'interface TrueNAS (192.168.1.10:444, lot 96) : le hub
#    n'enverra sa clé qu'à un serveur qui présente CE certificat.
# 2. Demande la clé d'API (collée, elle ne s'affiche pas) et le nom du compte TrueNAS.
# 3. Écrit TRUENAS_API_KEY, TRUENAS_USER et TRUENAS_CERT_SHA256 dans .env (600),
#    en remplaçant d'anciennes valeurs. Rien n'est affiché à l'écran.
# Ensuite : docker compose up -d, puis docker exec hub-app python truenas.py tester
# Pour retirer l'accès : TrueNAS > Identifiants > Utilisateurs > hub-lecture > supprimer la clé,
# puis retirer les 3 lignes TRUENAS_ du .env.
set -u
ENV_HUB=${ENV_HUB:-$(cd "$(dirname "$0")/.." && pwd)/.env}      # le .env du projet, à côté de docker-compose.yml
HOTE=${HOTE:-192.168.1.10:444}      # adresse:port de l'interface TrueNAS (HOTE=… devant la commande pour la changer)
umask 077

if [ "$(id -u)" != "0" ]; then
    echo "A lancer en root."
    exit 1
fi
if [ ! -f "$ENV_HUB" ]; then
    echo "$ENV_HUB introuvable : rien n'a ete fait."
    exit 1
fi
if ! docker exec hub-app test -f /app/truenas.py; then
    echo "Le hub n'a pas encore le lot 31 (truenas.py absent) : deploie-le d'abord."
    exit 1
fi

empreinte=$(openssl s_client -connect "$HOTE" </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256 2>/dev/null | sed 's/^.*=//' | tr -d ':' | tr 'A-F' 'a-f')
case "$empreinte" in
    ????????????????????????????????????????????????????????????????) ;;
    *)
        echo "Impossible de lire le certificat de TrueNAS sur $HOTE : rien n'a ete ecrit."
        exit 1
        ;;
esac
case "$empreinte" in
    *[!0-9a-f]*)
        echo "Empreinte illisible : rien n'a ete ecrit."
        exit 1
        ;;
esac
echo "Certificat de TrueNAS releve (empreinte SHA-256 commencant par $(echo "$empreinte" | cut -c1-8))."

cle=""
compte=""
if [ "${1:-}" != "certificat" ]; then
    printf "Nom du compte TrueNAS en lecture seule [hub-lecture] : "
    read -r compte
    compte=${compte:-hub-lecture}
    case "$compte" in
        *[!A-Za-z0-9._-]*|"")
            echo "Nom de compte invalide : rien n'a ete ecrit."
            exit 1
            ;;
    esac
    printf "Colle la cle d'API de ce compte (elle ne s'affiche pas), puis Entree : "
    stty -echo 2>/dev/null
    read -r cle
    stty echo 2>/dev/null
    echo
    case "$cle" in
        *[!A-Za-z0-9._-]*|"")
            echo "Cle vide ou caracteres inattendus : rien n'a ete ecrit."
            exit 1
            ;;
    esac
fi

tmp=$(mktemp "$ENV_HUB.XXXXXX") || exit 1
if [ -n "$cle" ]; then
    grep -v -e '^TRUENAS_API_KEY=' -e '^TRUENAS_USER=' -e '^TRUENAS_CERT_SHA256=' "$ENV_HUB" > "$tmp"
else
    grep -v -e '^TRUENAS_CERT_SHA256=' "$ENV_HUB" > "$tmp"
fi
if [ -s "$tmp" ] && [ -n "$(tail -c 1 "$tmp")" ]; then
    printf '\n' >> "$tmp"
fi
if [ -n "$cle" ]; then
    printf 'TRUENAS_USER=%s\nTRUENAS_API_KEY=%s\n' "$compte" "$cle" >> "$tmp"
fi
printf 'TRUENAS_CERT_SHA256=%s\n' "$empreinte" >> "$tmp"
chmod 600 "$tmp"
chown root:root "$tmp"
mv "$tmp" "$ENV_HUB"
cle=""
echo "Enregistre dans $ENV_HUB (droits 600)."
echo "Etapes suivantes : docker compose up -d"
echo "puis : docker exec hub-app python truenas.py tester"
