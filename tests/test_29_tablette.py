"""Lot 49 — écran de la tablette : Serveur en direct, écran jamais figé par un service qui ne répond pas,
page dans le style du hub. Aucun appel réel : /proc, la box et TrueNAS sont simulés.
"""
import os
import re
import threading
import time

import pytest

import reseau
import truenas
from conftest import client_jeton, lignes_journal

STATIQUE = os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static")


@pytest.fixture(autouse=True)
def memoire_vide(monkeypatch):
    monkeypatch.delenv("FREEBOX_APP_TOKEN", raising=False)
    monkeypatch.delenv("TRUENAS_API_KEY", raising=False)

    def vider():
        reseau.oublier_cache()
        truenas.oublier_cache()
        reseau._cpu.update(quand=0.0, compteurs=None, valeur=None)
    vider()
    yield
    vider()


def lire(*chemin):
    with open(os.path.join(STATIQUE, *chemin), encoding="utf-8") as f:
        return f.read()


# --- Serveur en direct -----------------------------------------------------------------------------
def test_serveur_reserve_au_kiosque_et_a_la_session(client, jeton):
    assert client.get("/api/reseau/serveur").status_code == 401
    texte, _ = jeton("kiosque")
    d = client_jeton(texte).get("/api/reseau/serveur").json()
    assert set(d) == {"maj", "serveur"} and "uptime_s" in d["serveur"]
    assert not [l for l in lignes_journal() if "/api/reseau/serveur" in str(l)], "une lecture toutes les 5 s ne remplit pas le journal"


def test_serveur_n_attend_ni_la_box_ni_truenas_ni_les_services(connecte, monkeypatch):
    def interdit(*a, **k):
        pytest.fail("la lecture en direct ne doit dépendre d'aucun service")
    for nom in ("lire_box", "services", "stockage", "calculer_etat"):
        monkeypatch.setattr(reseau, nom, interdit)
    monkeypatch.setattr(truenas, "lire", interdit)
    assert connecte.get("/api/reseau/serveur").status_code == 200


def test_serveur_jamais_garde_en_memoire(connecte, monkeypatch):
    valeurs = iter([10, 20])
    monkeypatch.setattr(reseau, "serveur", lambda: {"processeur_pct": next(valeurs)})
    lu = [connecte.get("/api/reseau/serveur").json()["serveur"]["processeur_pct"] for _ in range(2)]
    assert lu == [10, 20]


def test_processeur_calcule_entre_deux_mesures(monkeypatch, tmp_path):
    stat = tmp_path / "stat"
    monkeypatch.setattr(reseau, "STAT", str(stat))
    # user nice system idle iowait irq softirq steal guest guest_nice
    stat.write_text("cpu  100 0 100 800 0 0 0 0 50 0\ncpu0 1 1 1 1\n")
    reseau._cpu.update(quand=time.monotonic() - 5, compteurs=reseau._compteurs_cpu(), valeur=None)
    stat.write_text("cpu  120 0 105 860 15 0 0 0 60 0\n")
    # 100 de plus au total, dont 60 au repos et 15 à attendre un disque : 25 % de travail
    assert reseau.processeur() == 25.0
    stat.write_text("cpu  999 0 999 999 99 0 0 0 0 0\n")
    assert reseau.processeur() == 25.0, "deux écrans à la même seconde : même valeur"


def test_processeur_remesure_si_personne_ne_regardait(monkeypatch):
    mesures = iter([(1000, 900), (1100, 950)])
    monkeypatch.setattr(reseau, "_compteurs_cpu", lambda: next(mesures))
    monkeypatch.setattr(reseau, "CPU_MESURE_S", 0)
    reseau._cpu.update(quand=time.monotonic() - 3600, compteurs=(0, 0), valeur=1.0)
    assert reseau.processeur() == 50.0, "la moyenne de l'heure passée n'est pas du direct"


def test_processeur_illisible_sans_erreur(monkeypatch, tmp_path):
    monkeypatch.setattr(reseau, "STAT", str(tmp_path / "absent"))
    monkeypatch.setattr(reseau, "CPU_MESURE_S", 0)
    assert reseau.processeur() is None


def test_temperature_du_processeur(tmp_path):
    for dossier, nom, valeurs in (("hwmon0", "acpitz", [99000]), ("hwmon1", "coretemp", [47000, 52000])):
        (tmp_path / dossier).mkdir()
        (tmp_path / dossier / "name").write_text(nom + "\n")
        for i, v in enumerate(valeurs):
            (tmp_path / dossier / f"temp{i + 1}_input").write_text(f"{v}\n")
        (tmp_path / dossier / "temp1_max").write_text("100000\n")
    assert reseau.temperature_processeur(str(tmp_path)) == 52
    assert reseau.temperature_processeur(str(tmp_path / "absent")) is None


# --- TrueNAS ne fige plus l'écran ---------------------------------------------------------------
def test_truenas_lent_ne_retient_pas_l_ecran(monkeypatch):
    monkeypatch.setenv("TRUENAS_API_KEY", "cle-de-test")
    ancien, nouveau = {"ok": True, "n": 1}, {"ok": True, "n": 2}
    truenas._cache.update(quand=time.monotonic() - truenas.CACHE_S - 1, etat=ancien)
    libre, lectures = threading.Event(), []

    def lente():
        lectures.append(1)
        libre.wait(10)
        return nouveau
    monkeypatch.setattr(truenas, "lire", lente)
    debut = time.monotonic()
    assert truenas.etat_sans_attendre() is ancien and truenas.etat_sans_attendre() is ancien
    assert time.monotonic() - debut < 2
    libre.set()
    fin = time.monotonic() + 5
    while truenas._cache["etat"] is not nouveau and time.monotonic() < fin:
        time.sleep(0.01)
    assert truenas.etat_sans_attendre() is nouveau
    assert len(lectures) == 1, "une seule relecture à la fois"


def test_truenas_pas_lu_plus_souvent_pour_menager_le_disque(monkeypatch):
    lectures = []
    monkeypatch.setattr(truenas, "lire", lambda: lectures.append(1) or {"ok": True})
    for _ in range(20):
        truenas.etat_sans_attendre()
    assert len(lectures) == 1 and truenas.CACHE_S >= 300


@pytest.mark.parametrize("erreur, duree", [
    ("TrueNAS injoignable (TimeoutError)", truenas.REESSAI_S),
    ("clé refusée (révoquée, ou autre utilisateur ?)", truenas.CACHE_S),
])
def test_truenas_reessaye_vite_seulement_s_il_est_injoignable(erreur, duree):
    assert truenas._duree({"ok": False, "erreur": erreur}) == duree


def test_deux_ecrans_un_seul_calcul(monkeypatch):
    calculs = []

    def lent():
        calculs.append(1)
        time.sleep(0.2)
        return {"n": len(calculs)}
    monkeypatch.setattr(reseau, "calculer_etat", lent)
    resultats = []
    fils = [threading.Thread(target=lambda: resultats.append(reseau.etat())) for _ in range(4)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    assert calculs == [1] and resultats == [{"n": 1}] * 4


# --- Jamais « Tout va bien » avec une alerte de TrueNAS (lot 55) --------------------------------
def test_disque_systeme_degrade_visible_par_les_alertes_seulement(monkeypatch):
    """pool.query ne rend que les pools de données. Le disque système dégradé n'existe
    que dans alert.list : l'état donné à l'écran doit le transmettre."""
    alerte = {"level": "CRITICAL", "formatted": "Pool boot-pool state is DEGRADED", "dismissed": False}
    reponses = {"system.info": {"version": "26.04"}, "disk.query": [], "disk.temperatures": {},
                "pool.query": [{"name": "DATA", "status": "ONLINE", "healthy": True}], "alert.list": [alerte]}

    class Session:
        def appel(self, methode, *params):
            return reponses[methode]

        def fermer(self):
            pass
    monkeypatch.setenv("TRUENAS_API_KEY", "cle-de-test")
    monkeypatch.setenv("TRUENAS_CERT_SHA256", "a" * 64)
    monkeypatch.setattr(truenas, "ouvrir", lambda cfg: Session())
    st = reseau.stockage()
    assert st["ok"] and [p["nom"] for p in st["pools"]] == ["DATA"] and st["pools"][0]["sain"]
    assert st["alertes"]["graves"] == ["Pool boot-pool state is DEGRADED"]


def test_accueil_compte_les_alertes_de_truenas():
    js = lire("tablette", "tablette.js")
    points = js[js.index("function pointsARegarder("):js.index("function afficherResume(")]
    assert "alertesGraves(st).forEach" in points, "une alerte de TrueNAS interdit « Tout va bien »"
    assert 'if (st.ok && !st.alertes) p.push("Alertes du stockage illisibles")' in points, "ne pas savoir n'est pas aller bien"


# --- La page ------------------------------------------------------------------------------------
def test_page_au_style_du_hub():
    """Mêmes couleurs que css/theme.css : si la palette du hub change, la tablette suit."""
    theme, tablette = lire("css", "theme.css"), lire("tablette", "tablette.css")
    jour = tablette.split("body.nuit")[0]
    for ici, hub in (("menu", "menu"), ("feuille", "feuille"), ("card", "card"), ("tuile", "bg-2"),
                     ("txt", "txt"), ("muted", "muted"), ("plein", "accent"), ("ok", "frigo"), ("ko", "danger")):
        couleur = lambda nom, css: re.search(r"--" + nom + r":\s*(#[0-9A-Fa-f]{6})", css).group(1).upper()
        assert couleur(ici, jour) == couleur(hub, theme), ici


def test_page_legere_pour_la_vieille_tablette():
    css = re.sub(r"/\*.*?\*/", "", lire("tablette", "tablette.css"), flags=re.S)
    for lourd in ("animation", "transition", "blur(", "box-shadow", "gradient("):
        assert lourd not in css, lourd


def test_les_mesures_de_serveur_glissent_sans_fatiguer_la_tablette():
    """Lot 53 : l'anneau du processeur sautait d'une valeur à l'autre, car il était recréé à chaque
    lecture. Il est maintenant créé une fois, puis glisse : mouvement court, peu d'images, qui s'arrête."""
    js = lire("tablette", "tablette.js")
    creation = re.search(r'poser\("anneaux", (.*)\);', js).group(1)
    assert creation == 'anneau("processeur") + anneau("mémoire") + anneau("stockage")', "aucune valeur dans ce qui recrée l'anneau"
    assert 'glisser("anneau" + i' in js and 'glisser("coeur" + i' in js
    image, court, longue = map(int, re.search(r"IMAGE_MS = (\d+), GLISSE_MIN_MS = (\d+), GLISSE_MAX_MS = (\d+)", js).groups())
    assert image >= 40 and court < longue <= 1000, "25 images par seconde au plus, une seconde au plus"
    assert "requestAnimationFrame" not in js
    avancer = js[js.index("function avancer()"):js.index("function tuile(")]
    assert "if (reste) minuteurGlisse = setTimeout" in avancer and "document.hidden" in avancer


def test_chaque_element_utilise_par_le_script_existe():
    html, js = lire("tablette", "index.html"), lire("tablette", "tablette.js")
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    utilises = set(re.findall(r'(?:\$|poser|info)\("([a-z-]+)"', js))
    assert utilises and utilises <= ids, utilises - ids
    pages = set(re.findall(r'<section class="page[^"]*" data-page="(\w+)"', html))
    menu = set(re.findall(r'<button class="lien-menu"[^>]*data-page="(\w+)"', html))
    assert menu == {"accueil", "courses", "appareils", "services", "box"}, "lot 54 : Freebox, lot 56 : courses"
    assert pages == menu | {"service", "serveur"}, "lot 51 : les pages de détail s'ouvrent en touchant un service ou le serveur"


def test_une_demande_sans_reponse_est_abandonnee():
    js = lire("tablette", "tablette.js")
    assert "AbortController" in js and js.count("await lire(") == 7
    assert int(re.search(r"SERVEUR_MS = (\d+)", js).group(1)) <= 5000
