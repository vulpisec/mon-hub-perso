#!/bin/bash
# Mon Hub Perso — sauvegarde complète dans une seule archive datée. À lancer en root sur le serveur :
#   outils/sauvegarder.sh DOSSIER [NOMBRE]
#   DOSSIER : où ranger l'archive, de préférence sur un autre disque ; NOMBRE : combien en garder (7 par défaut).
# Contenu : base PostgreSQL, fichiers, notes, coffre Vaultwarden, autorité de certification de Caddy, code et .env.
# L'archive contient donc des SECRETS : elle est lisible par root seulement, et ne doit pas quitter un endroit sûr.
# Une ancienne archive n'est effacée qu'une fois la nouvelle relue. Le hub lit l'état (ETAT_SAUVEGARDE du .env) et
# prévient en cas d'échec, ou sans sauvegarde réussie depuis 26 h. Remise en place : docs/INSTALLATION.md.
set -euo pipefail
umask 077

HUB=${HUB:-$(cd "$(dirname "$0")/.." && pwd)}
DOSSIER=${1:-}
GARDE=${2:-7}

[ "$(id -u)" = 0 ] || { echo "À lancer en root."; exit 1; }
[ -n "$DOSSIER" ] && [ -d "$DOSSIER" ] || { echo "Utilisation : outils/sauvegarder.sh DOSSIER [NOMBRE] (le dossier doit exister)"; exit 1; }
case "$GARDE" in ''|*[!0-9]*|0) echo "NOMBRE doit être au moins 1."; exit 1 ;; esac
DOSSIER=$(cd "$DOSSIER" && pwd)
cd "$HUB"
[ -f .env ] || { echo "$HUB/.env introuvable."; exit 1; }

ETAT=$(sed -n 's/^ETAT_SAUVEGARDE=//p' .env | tail -n 1)
ETAT=${ETAT:-./etat-sauvegarde}
mkdir -p "$ETAT"
chmod 755 "$ETAT"

exec 9>"$DOSSIER/.verrou"
flock -n 9 || { echo "Une sauvegarde est déjà en cours."; exit 75; }

NOM="hub-$(date +%Y%m%d-%H%M%S)"
ARCHIVE="$DOSSIER/$NOM.tar"
TEMPO=$(mktemp -d -p "$DOSSIER" .travail.XXXXXX)
T="$TEMPO/$NOM"
mkdir "$T"
DEBUT=$(date -Iseconds)
ETAPE="préparation"
REUSSI=0

ecrire_etat() {      # écrit à côté puis renomme : le hub ne lit jamais un fichier à moitié écrit
    printf '%s\n' "$2" > "$ETAT/$1.tmp"
    chmod 644 "$ETAT/$1.tmp"
    mv -f "$ETAT/$1.tmp" "$ETAT/$1"
}

fin() {
    rm -rf "$TEMPO"
    docker compose start vaultwarden >/dev/null 2>&1 || true
    if [ "$REUSSI" != 1 ]; then
        rm -f "$ARCHIVE"
        ecrire_etat derniere-tentative.json "{\"statut\": \"echec\", \"mode\": \"complète\", \"debut\": \"$DEBUT\", \"fin\": \"$(date -Iseconds)\", \"message\": \"arrêt à l'étape : $ETAPE\"}" || true
        echo "$(date '+%F %T') ÉCHEC à l'étape : $ETAPE" | tee -a "$DOSSIER/journal.log"
    fi
}
trap fin EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP

ecrire_etat derniere-tentative.json "{\"statut\": \"en_cours\", \"mode\": \"complète\", \"debut\": \"$DEBUT\"}"

volume() {           # volume <nom dans docker-compose.yml> <fichier>
    local nom
    nom=$(docker volume ls -q --filter "label=com.docker.compose.project=$PROJET" --filter "label=com.docker.compose.volume=$1")
    [ -n "$nom" ] || { echo "Volume $1 introuvable."; return 1; }
    docker run --rm --network none -v "$nom":/source:ro alpine tar czf - -C /source . > "$T/$2"
    gzip -t "$T/$2"
}

ETAPE="base de données"
PROJET=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' hub-db)
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' > "$T/base.sql"
tail -n 20 "$T/base.sql" | grep -q "PostgreSQL database dump complete" || { echo "Copie de la base incomplète."; exit 1; }

ETAPE="fichiers et notes"
volume hub-fichiers-data fichiers.tar.gz
volume hub-obsidian notes.tar.gz

ETAPE="coffre"         # arrêté quelques secondes : sa base SQLite doit être au repos
docker compose stop vaultwarden >/dev/null 2>&1
volume hub-vaultwarden-data coffre.tar.gz
docker compose start vaultwarden >/dev/null 2>&1

ETAPE="certificats"
volume hub-caddy-data caddy.tar.gz

ETAPE="code et réglages"
mkdir "$T/config"
cp -a .env docker-compose.yml Caddyfile app hermes mesures outils "$T/config/"

ETAPE="archive"
(cd "$T" && sha256sum base.sql ./*.tar.gz config/.env > SHA256SUMS)
tar cf "$ARCHIVE" -C "$TEMPO" "$NOM"
mkdir "$TEMPO/relecture"
tar xf "$ARCHIVE" -C "$TEMPO/relecture"
(cd "$TEMPO/relecture/$NOM" && sha256sum --quiet -c SHA256SUMS)

OCTETS=$(stat -c %s "$ARCHIVE")
FIN=$(date -Iseconds)
ecrire_etat derniere-reussie.json "{\"statut\": \"ok\", \"mode\": \"complète\", \"debut\": \"$DEBUT\", \"fin\": \"$FIN\", \"taille_octets\": $OCTETS}"
ecrire_etat derniere-tentative.json "{\"statut\": \"ok\", \"mode\": \"complète\", \"debut\": \"$DEBUT\", \"fin\": \"$FIN\"}"
REUSSI=1

find "$DOSSIER" -maxdepth 1 -type f -name 'hub-[0-9]*-[0-9]*.tar' | sort -r | tail -n +"$((GARDE + 1))" | while IFS= read -r vieille; do
    rm -f "$vieille"
done
echo "$(date '+%F %T') OK $ARCHIVE ($OCTETS octets)" | tee -a "$DOSSIER/journal.log"
