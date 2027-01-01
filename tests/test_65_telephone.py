"""test_65_telephone.py — lot 91 : le hub complet sur le téléphone (barre du bas, page « Tout », semaine jour par jour).

Lecture des fichiers de la page (aucun navigateur ici) : l'ordinateur et une appli Android d'avant la barre
ne changent pas, toutes les pages restent atteignables, et l'ancienne page /m/ se retrouve dans les deux sens.
"""
import os
import re

STATIQUE = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")


def lire(*chemin):
    with open(os.path.join(STATIQUE, *chemin), encoding="utf-8") as f:
        return f.read()


HTML, MOBILE, THEME = lire("index.html"), lire("m", "index.html"), lire("js", "theme.js")
JS, NAV = lire("js", "telephone.js"), lire("js", "navigation.js")
CSS = re.sub(r"/\*.*?\*/", "", lire("css", "telephone.css"), flags=re.S)
DEHORS, DEDANS = CSS.split("@media (max-width:760px){", 1)


def selecteurs(bloc):
    """Sélecteurs séparés par des virgules, hors parenthèses."""
    return [s.strip() for sel in re.findall(r"([^{}]+)\{", bloc) for s in re.split(r",(?![^(]*\))", sel)]


def test_rien_ne_change_sur_un_ordinateur_ni_dans_une_ancienne_appli():
    assert CSS.count("@media") == 1
    assert re.fullmatch(r"\s*[^{}]+\{display:none\}\s*", DEHORS), "hors téléphone : seulement cacher ce qui est ajouté"
    assert [s for s in selecteurs(DEDANS) if not re.match(r"(html)?\.tel\b(?!-)", s)] == []
    # La classe « tel » : page d'accueil du hub seulement, jamais sous la barre d'une ancienne appli.
    assert "!!window.HubNatif && !window.HubAppli" in THEME
    assert 'classList.toggle("tel", accueil && !ancienneAppli)' in THEME and 'accueil = location.pathname === "/"' in THEME


def test_tout_ce_qui_est_ajoute_est_cache_par_defaut():
    caches = set(selecteurs(DEHORS))
    ajoutes = {"." + c.split()[-1] for c in re.findall(r'className = "([^"]+)"', JS)}
    assert ajoutes - {".tel-pli"} <= caches | {".tel-loupe", ".tel-pli"} and ".tel-pli" in caches
    assert ".sem-liste" in caches and ".af-ligne.af-tel" in caches


def test_barre_et_page_tout_menent_partout():
    cats = set(re.findall(r"^    (\w+): \{ nom:", NAV[NAV.index("const CATS"):NAV.index("const MOTS")], flags=re.M))
    barre = re.findall(r'\["(\w+)", "[^"]+"\]', JS[JS.index("const BARRE"):JS.index("const CATS")])
    assert barre == ["finance", "navi", "sante", "cuisine"]                    # le choix de l'utilisateur
    # Lot 93 : « Tout » montre le reste, tout le reste, et rien de ce qui est déjà dans la barre.
    assert set(barre) < cats and "Object.keys(CATS).filter((c) => !BARRE.some((b) => b[0] === c))" in JS
    assert re.search(r"tout\.innerHTML = [^;]*autres\.map\(bloc\)", JS) and "BARRE.map((b) => bloc" not in JS
    assert "categories: CATS" in NAV and "HubNav.categories" in JS             # une page ajoutée apparaît toute seule


def test_charge_apres_les_modules_et_avant_les_animations():
    scripts = re.findall(r'<script[^>]*src="/js/([\w./-]+)"', HTML)
    assert all(scripts.index("telephone.js") > scripts.index(m) for m in ("navigation.js", "semaine.js", "finance.js"))
    feuilles = re.findall(r'<link href="([^"]+\.css)" rel="stylesheet">', HTML)
    assert feuilles[-1] == "/css/animations.css"
    assert all(feuilles.index("/css/telephone.css") > feuilles.index("/css/" + f) for f in ("navigation.css", "theme.css"))


def test_identifiants_du_script_presents():
    ids = set(re.findall(r'\bid="([\w-]+)"', HTML))
    assert sorted(set(re.findall(r'\$\("([\w-]+)"\)', JS)) - ids) == []
    assert {"fm-compte", "fm-cat", "fm-type", "fm-du", "fm-au", "sem-liste"} <= ids


def test_aller_retour_avec_l_ancienne_page():
    assert HTML.count('data-affichage-tel="ancien"') == 1 and MOBILE.count('data-affichage-tel="nouveau"') == 1
    assert "[data-affichage-tel]" in THEME
    # Ancienne page choisie : « / » y renvoie. Un lien vers le hub complet garde donc une adresse, sinon il tournerait en rond.
    assert "!location.hash" in THEME and 'location.replace("/m/")' in THEME
    assert 'href="/"' not in lire("m", "m.js") + MOBILE


def test_couleur_qui_ne_porte_pas_le_meme_nom():
    """--barre est une couleur (navigation.css, theme.css) : la hauteur de la barre du bas a un autre nom."""
    assert "--barre" not in CSS and "--tb-h" in CSS


def test_lot_93_boutons_qui_debordaient():
    """Vu page par page à 360 px : ces lignes passaient sous une autre, se chevauchaient ou sortaient de la carte."""
    for regle in (".tel .fb-ligne{grid-template-columns:minmax(0,1fr) 92px 44px}", ".tel .rec-card .rec-edit{right:58px}",
                  ".tel .agc-ligne{display:grid", ".tel #spt-filtre{display:flex;width:100%}", ".tel .fc-carte{position:relative}"):
        assert regle in CSS, regle
