#!/bin/sh
# Mon Hub Perso — tests automatiques (lot 27). A lancer en root sur le serveur.
#   tests-hub.sh                  lance tous les tests
#   tests-hub.sh -k corbeille     seulement les tests dont le nom contient « corbeille » (options de pytest)
#   tests-hub.sh -n 0             un test à la fois, comme avant le lot 50 (plus lent)
#   tests-hub.sh references       enregistre les références (routes, empreintes des migrations)
# Code de sortie : 0 si tout passe. Autre chose = au moins un test en échec -> aucun déploiement.
set -u
HUB=${HUB:-$(cd "$(dirname "$0")/.." && pwd)}
COMPOSE="docker compose -p hub-tests -f $HUB/docker-compose.tests.yml"
cd "$HUB" || exit 1

nettoyer() {
    $COMPOSE down -v --remove-orphans >/dev/null 2>&1
}
trap nettoyer EXIT INT TERM

if [ "${1:-}" = "references" ]; then
    $COMPOSE build tests || exit 1
    mkdir -p "$HUB/tests/reference"
    for quoi in routes migrations; do
        case $quoi in
            routes) cible="$HUB/tests/reference/routes.txt" ;;
            migrations) cible="$HUB/tests/reference/empreintes_migrations.json" ;;
        esac
        tmp=$(mktemp)
        if ! $COMPOSE run --rm --no-deps -T tests python tests/generer_references.py $quoi > "$tmp"; then
            rm -f "$tmp"
            echo "Echec de la génération ($quoi)."
            exit 1
        fi
        mv "$tmp" "$cible"
        chmod 644 "$cible"
    done
    chown -R --reference="$HUB/tests" "$HUB/tests/reference"
    echo "Références enregistrées dans $HUB/tests/reference/"
    exit 0
fi

# Lot 50 : plusieurs tests en même temps. Un coeur reste libre pour le hub ; entre 2 et 6 processus.
# Un ancien conftest.py (sans base par processus) garde l'ancien fonctionnement, un test à la fois.
paralleles=0
if grep -q PYTEST_XDIST_WORKER "$HUB/tests/conftest.py"; then
    paralleles=$(( $(nproc) - 1 ))
    [ "$paralleles" -lt 2 ] && paralleles=2
    [ "$paralleles" -gt 6 ] && paralleles=6
fi

$COMPOSE run --rm --build tests python -m pytest -c tests/pytest.ini -p no:cacheprovider -n "$paralleles" tests "$@"
code=$?
if [ $code -eq 0 ]; then
    echo "TOUS LES TESTS PASSENT : déploiement possible."
else
    echo "AU MOINS UN TEST ÉCHOUE (code $code) : ne pas déployer."
fi
exit $code
