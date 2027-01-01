"""1. Socle — demarrage (main.py)."""
import os
import warnings

import pytest

import empreintes

REFERENCE = os.path.join(os.path.dirname(__file__), "reference", "routes.txt")


def test_toutes_les_routes_sont_enregistrees(app):
    """Aucune route d'un module ne disparait (module oublie dans main.py, routeur casse...)."""
    if not os.path.exists(REFERENCE):
        pytest.fail("Référence absente : lance une fois « tests-hub.sh references » (shell root du serveur).")
    with open(REFERENCE, encoding="utf-8") as f:
        attendues = {l.strip() for l in f if l.strip() and not l.startswith("#")}
    actuelles = empreintes.routes(app)
    assert len(actuelles) >= 20 and len(attendues) >= 20, "lecture des routes impossible : le test doit être adapté"
    manquantes = sorted(attendues - actuelles)
    nouvelles = sorted(actuelles - attendues)
    if nouvelles:
        warnings.warn(f"{len(nouvelles)} route(s) nouvelle(s), à ajouter à la référence avec « tests-hub.sh "
                      f"references » une fois le lot validé : " + ", ".join(nouvelles[:20]))
    assert not manquantes, "Route(s) disparue(s) : " + ", ".join(manquantes)


@pytest.mark.parametrize("chemin", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_documentation_de_l_api_desactivee(connecte, chemin):
    """Meme avec une session, la documentation automatique de l'API n'existe pas."""
    r = connecte.get(chemin)
    assert r.status_code == 404, f"{chemin} répond {r.status_code}"
