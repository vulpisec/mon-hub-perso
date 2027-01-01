"""Navigation et style (lot 42) : menu, pages de categorie, accueil, bouton Ajouter, telephone.

Ces tests lisent les fichiers de la page. Ils garantissent qu'aucune carte ne devient introuvable
(une carte oubliee dans la liste des pages reste atteignable, un lien ne mene pas dans le vide)
et que tout reste heberge dans le hub.
"""
import os
import re

import pytest

import alertes

STATIC = os.path.join(os.path.dirname(os.path.abspath(alertes.__file__)), "static")
IDS = re.compile(r'\bid="([^"$\'{}]+)"')


def lire(*chemin):
    with open(os.path.join(STATIC, *chemin), encoding="utf-8") as f:
        return f.read()


HTML, NAV, MOBILE, MJS = lire("index.html"), lire("js", "navigation.js"), lire("m", "index.html"), lire("m", "m.js")
SCRIPTS = {n: lire("js", n) for n in os.listdir(os.path.join(STATIC, "js")) if n.endswith(".js")}
CATEGORIES = ["contacts", "navi", "sante", "cuisine", "agenda", "finance", "maison", "notes", "photos", "systeme"]


def pages():
    """{categorie: [(page, [cartes])]} lu dans navigation.js."""
    bloc = NAV[NAV.index("const CATS = {"):]
    bloc = bloc[:bloc.index("\n  };")]
    out = {}
    for ligne in bloc.splitlines():
        c = re.match(r"\s{4}(\w+): \{ nom:", ligne)
        if c:
            courante = c.group(1)
            out[courante] = []
        for p in re.finditer(r'\{ id: "(\w+)", nom: [^\n]*?\}(?=[,\s\]]|$)', ligne):
            cartes = re.search(r"cartes: \[([^\]]*)\]", p.group(0))
            out[courante].append((p.group(1), re.findall(r'"([^"]+)"', cartes.group(1)) if cartes else []))
    return out


PAGES = pages()


@pytest.mark.parametrize("nom,html", [("hub", HTML), ("telephone", MOBILE)])
def test_aucun_identifiant_en_double(nom, html):
    ids = IDS.findall(html)
    assert sorted({i for i in ids if ids.count(i) > 1}) == []


def test_chaque_categorie_a_son_secteur_et_ses_pages():
    assert re.findall(r'<details class="secteur[^"]*"[^>]*data-secteur="(\w+)"', HTML) and \
        set(re.findall(r'data-secteur="(\w+)"', HTML)) >= set(CATEGORIES)
    for c in CATEGORIES:
        assert PAGES.get(c), f"aucune page pour {c}"


def test_les_pages_montrent_des_cartes_qui_existent():
    connus = set(IDS.findall(HTML))
    for s in SCRIPTS.values():                    # cartes creees par un module (sport.js)
        connus |= set(re.findall(r'\bid=\\?"([\w-]+)\\?"', s)) | set(re.findall(r'\.id = "([\w-]+)"', s))
    absentes = [(c, p, k) for c, l in PAGES.items() for p, cartes in l for k in cartes if k not in connus]
    assert absentes == []


def test_liens_internes_vers_de_vraies_pages():
    textes = [HTML, MJS] + list(SCRIPTS.values())
    liens = {m for t in textes for m in re.findall(r'href="/?#(\w+)/(\w+)"', t)}
    assert liens
    assert [l for l in liens if l[1] not in dict(PAGES.get(l[0], []))] == []


def test_propositions_et_prise_chez_navi():
    navi = HTML[HTML.index('data-secteur="navi"'):]
    navi = navi[:navi.index("</details>\n")] if "</details>\n" in navi else navi
    pages_navi = dict(PAGES["navi"])
    assert "pr-card" in pages_navi["propositions"] and "navi-prise-card" in pages_navi["sorties"]
    debut, fin = HTML.index('data-secteur="navi"'), HTML.index('data-secteur="sante"')
    assert debut < HTML.index('id="pr-card"') < fin


@pytest.mark.parametrize("nom,html", [("hub", HTML), ("telephone", MOBILE)])
def test_rien_ne_vient_d_internet_et_les_fichiers_existent(nom, html):
    charges = re.findall(r'<script[^>]*src="([^"]+)"', html) + re.findall(r'<link[^>]*href="([^"]+)"', html)
    assert [u for u in charges if not u.startswith("/")] == []
    manquants = [u for u in charges if not os.path.exists(os.path.join(STATIC, u.lstrip("/")))]
    assert manquants == []


def test_dessins_charges_avant_les_modules_qui_s_en_servent():
    ordre = re.findall(r'<script[^>]*src="/js/([\w./-]+)"', HTML)
    for n in ("navigation.js", "jour.js", "ajouter.js", "montre.js", "semaine.js", "recherche.js"):
        assert ordre.index("dessins.js") < ordre.index(n)
    assert MOBILE.index("/js/dessins.js") < MOBILE.index("/m/m.js")


# --- Telephone -----------------------------------------------------------------------------------
def test_telephone_identifiants_du_script_presents():
    presents = set(IDS.findall(MOBILE)) | set(re.findall(r'\bid="([\w-]+)"', MJS))
    utilises = set(re.findall(r'\$\("([\w-]+)"\)', MJS))
    assert sorted(utilises - presents) == []


def test_telephone_cinq_boutons_et_vues_atteignables():
    barre = MOBILE[MOBILE.index('<nav class="m-onglets"'):]
    assert barre[:barre.index("</nav>")].count("<button") == 5
    vues = set(re.findall(r'id="v-(\w+)"', MOBILE))
    atteintes = set(re.findall(r'data-vue="(\w+)"', MOBILE)) | {a.split("/")[0] for a in re.findall(r'data-aller="([\w/]+)"', MJS)}
    assert vues == {"jour", "sport", "navi", "tout", "agenda", "cuisine", "docs", "livres", "bilan", "contacts", "mails", "messages"}
    assert vues <= atteintes


def test_telephone_coquille_du_service_worker():
    sw = lire("m", "sw.js")
    coquille = re.findall(r'"(/[^"]*)"', sw[sw.index("const COQUILLE"):sw.index("];")])
    assert "/js/dessins.js" in coquille
    assert [u for u in coquille if u != "/m/" and not os.path.exists(os.path.join(STATIC, u.lstrip("/")))] == []
    for u in re.findall(r'(?:src|href)="(/(?:m|js|css)/[^"]+\.(?:js|css))"', MOBILE):
        assert u in coquille, f"{u} manquerait hors connexion"


# --- Textes --------------------------------------------------------------------------------------
def test_plus_de_renvoi_a_l_ancienne_carte_de_reglages():
    for n in os.listdir(os.path.dirname(STATIC)):
        if n.endswith(".py"):
            with open(os.path.join(os.path.dirname(STATIC), n), encoding="utf-8") as f:
                assert "Réglages & accès" not in f.read(), n
    assert "Réglages & accès" not in "".join(SCRIPTS.values())
