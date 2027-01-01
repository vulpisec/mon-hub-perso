#!/bin/sh
# Mon Hub Perso — lot 43. Range dans le .env du hub ce qu'il faut a Navi pour utiliser Hermes et un modele au choix.
# A lancer en root sur le serveur :
#   outils/navi-agent-configurer.sh            choisir un fournisseur et coller sa cle
#   outils/navi-agent-configurer.sh local      sans cle : seulement les secrets entre le hub et Hermes
#   outils/navi-agent-configurer.sh retirer    enlever toutes les cles de fournisseurs
# 1. Cree les deux secrets entre le hub et Hermes s'ils n'existent pas encore (NAVI_AGENT_CLE, NAVI_AGENT_JETON).
# 2. Demande la cle d'API du fournisseur (collee, elle ne s'affiche pas).
# 3. Ecrit le tout dans .env (600), en remplacant l'ancienne cle. Aucun secret n'est affiche.
# Ensuite : docker compose up -d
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

nom=""
cle=""
case "${1:-}" in
    local|retirer) ;;
    "")
        echo "Quel fournisseur ?"
        echo "  1  Claude (Anthropic)"
        echo "  2  OpenRouter (GPT, Gemini, Qwen et autres)"
        echo "  3  Mistral"
        printf "Numero : "
        read -r choix
        case "$choix" in
            1) nom=NAVI_CLE_ANTHROPIC ;;
            2) nom=NAVI_CLE_OPENROUTER ;;
            3) nom=NAVI_CLE_MISTRAL ;;
            *)
                echo "Choix inconnu : rien n'a ete ecrit."
                exit 1
                ;;
        esac
        printf "Colle la cle d'API (elle ne s'affiche pas), puis Entree : "
        trap 'stty echo 2>/dev/null; echo; exit 1' INT TERM
        stty -echo 2>/dev/null
        read -r cle
        stty echo 2>/dev/null
        trap - INT TERM
        echo
        case "$cle" in
            *[!A-Za-z0-9._-]*|"")
                echo "Cle vide ou caracteres inattendus : rien n'a ete ecrit."
                exit 1
                ;;
        esac
        ;;
    *)
        echo "Utilisation : navi-agent-configurer.sh [local|retirer]"
        exit 1
        ;;
esac

hasard() {
    od -An -N32 -tx1 /dev/urandom | tr -d ' \n'
}

tmp=$(mktemp "$ENV_HUB.XXXXXX") || exit 1
trap 'rm -f "$tmp"' EXIT
if [ "${1:-}" = "retirer" ]; then
    grep -v '^NAVI_CLE_' "$ENV_HUB" > "$tmp"
elif [ -n "$nom" ]; then
    grep -v "^$nom=" "$ENV_HUB" > "$tmp"
else
    cat "$ENV_HUB" > "$tmp"
fi
if [ -s "$tmp" ] && [ -n "$(tail -c 1 "$tmp")" ]; then
    printf '\n' >> "$tmp"
fi
if ! grep -q '^NAVI_AGENT_CLE=..*' "$tmp"; then
    printf 'NAVI_AGENT_CLE=%s\n' "$(hasard)" >> "$tmp"
fi
if ! grep -q '^NAVI_AGENT_JETON=hub_..*' "$tmp"; then
    printf 'NAVI_AGENT_JETON=hub_%s\n' "$(hasard)" >> "$tmp"
fi
if [ -n "$cle" ]; then
    printf '%s=%s\n' "$nom" "$cle" >> "$tmp"
fi
cle=""
chmod 600 "$tmp"
chown root:root "$tmp"
mv "$tmp" "$ENV_HUB"
trap - EXIT
echo "Enregistre dans $ENV_HUB (droits 600). Aucun secret n'a ete affiche."
echo "Ensuite : docker compose up -d"
