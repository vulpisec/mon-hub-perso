"""test_24_animations.py — lot 44 : animations du hub, PC et téléphone.

Lecture des fichiers de la page (aucun navigateur ici) : tout ce qui bouge peut être coupé, rien ne
reste invisible si une animation ne se joue pas, et l'appli téléphone garde les nouveaux fichiers.
"""
import os
import re

import pytest

STATIQUE = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")


def lire(*chemin):
    with open(os.path.join(STATIQUE, *chemin), encoding="utf-8") as f:
        return f.read()


CSS, JS, THEME = lire("css", "animations.css"), lire("js", "animations.js"), lire("js", "theme.js")
SANS_COMMENTAIRES = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)


@pytest.mark.parametrize("page", [("index.html",), ("m", "index.html")])
def test_animations_chargees_au_bon_moment(page):
    html = lire(*page)
    feuilles = re.findall(r'<link href="([^"]+\.css)" rel="stylesheet">', html)
    assert feuilles[-1] == "/css/animations.css"                  # après les couleurs, qu'elle complète
    ordre = [html.index(f'src="{s}"') for s in ("/js/dessins.js", "/js/animations.js")]
    suivant = html.index('src="/m/m.js"' if page[0] == "m" else 'src="/js/navigation.js"')
    assert ordre[0] < ordre[1] < suivant
    assert html.count("data-bascule-anim") == 1                   # le bouton pour tout couper


def test_tout_mouvement_peut_etre_coupe():
    """Chaque règle qui anime est sous html:not(.sans-anim)."""
    for selecteur, corps in re.findall(r"([^{}]+)\{([^{}]*)\}", SANS_COMMENTAIRES):
        if re.search(r"(?:^|;)\s*(?:animation|transition)\s*:(?!\s*none)", corps):
            assert "html:not(.sans-anim)" in selecteur, selecteur.strip()
    assert 'classList.contains("sans-anim")' in JS


def test_reglage_de_l_appareil_respecte():
    assert "prefers-reduced-motion: reduce" in THEME and '"hub-anim"' in THEME


def test_rien_ne_reste_invisible():
    """Une animation part d'un contenu déjà visible : jamais d'état final à atteindre (« forwards »),
    et aucune opacité nulle en dehors de ce qui est fermé."""
    assert "forwards" not in SANS_COMMENTAIRES and not re.search(r'fill:\s*"(forwards|both)"', JS)
    sans_depart = SANS_COMMENTAIRES[:SANS_COMMENTAIRES.index("@starting-style")]
    for selecteur, corps in re.findall(r"([^{}]+)\{([^{}]*)\}", sans_depart):
        if re.search(r"opacity:\s*0(?![.\d])", corps):
            assert "[hidden]" in selecteur or ":not([open])" in selecteur, selecteur.strip()
    # L'ancienne apparition des cartes est remplacée, sans gêner le repère du lot 36.
    assert ".reveal:not(.hub-repere){animation:none;opacity:1;transform:none}" in SANS_COMMENTAIRES


def test_aucun_mouvement_sans_fin():
    """Rien ne tourne sans fin dans les pages du hub (batterie du téléphone) ; le fond de l'accueil est une image fixe."""
    assert "infinite" not in SANS_COMMENTAIRES and "Infinity" not in JS


def test_couleur_d_accent():
    """Une seule couleur à choisir : chaque bouton a sa couleur dans la feuille, et rien d'autre qu'une couleur n'est accepté."""
    html, css = lire("index.html"), lire("css", "theme.css")
    boutons = re.findall(r'data-accent="(#[0-9A-F]{6})"', html)
    assert len(boutons) == 9 and boutons[0] in THEME and "--accent:" + boutons[0] in css
    assert boutons == re.findall(r'\[data-accent="(#[0-9A-F]{6})"\]\{--ca:\1\}', css)
    assert "/^#[0-9A-F]{6}$/.test(" in THEME
    for page in ("css", "m"):
        assert "--plein:var(--accent)" in lire(page, "theme.css")


def test_appli_telephone_garde_les_fichiers():
    sw = lire("m", "sw.js")
    assert '"/js/animations.js"' in sw and '"/css/animations.css"' in sw
    assert int(re.search(r'VERSION = "hub-m-(\d+)"', sw).group(1)) >= 9
