"""Vitesse (lot 40) : adresses numerotees des scripts, copies en memoire toujours a jour,
meteo sans attente, recherche d'aliments en deux temps.

Ces tests ne mesurent pas des durees (elles dependent de la machine) : ils verifient que les
raccourcis pris pour aller vite ne montrent jamais une donnee perimee ou celle d'un autre fichier.
"""
import datetime
import json
import os
import re
import time

import pytest

import db
import meteo
import obsidian
import pages
import photos
import recherche
import sport_fit
from conftest import COFFRE_TEST, executer

AUJ = datetime.datetime.now(datetime.timezone.utc)


def seance(sha, jours=1, km=10, fc=150):
    return executer("INSERT INTO fit_seance (sha256, nom_fichier, sport, debut, resume, version_calcul) "
                    "VALUES (%s,'a.fit','course',%s,%s::jsonb,%s) RETURNING id",
                    (sha, AUJ - datetime.timedelta(days=jours),
                     json.dumps({"distance_m": km * 1000, "duree_mouvement_s": 3000, "fc_moy": fc,
                                 "hist_fc": {"150": 3000}}), sport_fit.VERSION_CALCUL))[0][0]


def distances(client):
    return sorted(s["distance_m"] for s in client.get("/api/sport/seances").json()["seances"])


# --- Pages et fichiers fixes ---------------------------------------------------------------------
@pytest.mark.parametrize("page", ["/", "/index.html", "/m/"])
def test_scripts_et_styles_numerotes(connecte, page):
    html = connecte.get(page).text
    adresses = re.findall(r'(?:src|href)="(/[^"]+\.(?:js|css)[^"]*)"', html)
    assert len(adresses) >= 5
    for a in adresses:
        r = connecte.get(a)
        if r.status_code == 404:                       # fichier absent : adresse laissee telle quelle
            assert "?v=" not in a
            continue
        assert "?v=" in a, f"{a} sans empreinte"
        assert "immutable" in r.headers["cache-control"] and "private" in r.headers["cache-control"]


def test_mauvaise_empreinte_jamais_gardee(connecte):
    for a in ("/js/commun.js", "/js/commun.js?v=0000000000"):
        assert connecte.get(a).headers["cache-control"] == "no-cache"


def test_page_304_si_inchangee(connecte):
    r = connecte.get("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    marque = r.headers["etag"].strip('"')
    # Caddy ajoute « -zstd » ou « -gzip » a l'ETag quand il compresse.
    assert connecte.get("/", headers={"If-None-Match": f'W/"{marque}-zstd"'}).status_code == 304
    assert connecte.get("/", headers={"If-None-Match": '"autre"'}).status_code == 200


def test_fichier_modifie_change_d_adresse(tmp_path):
    """Meme taille et meme date de modification (une copie depuis Windows garde la date du fichier) :
    seule la date d'ecriture sur le disque (ctime) change, et cela suffit."""
    fichier = tmp_path / "a.js"
    fichier.write_text("1")
    p = pages.Pages(directory=str(tmp_path), html=True)
    avant, st = p._empreinte("a.js"), fichier.stat()
    # L'horloge des fichiers avance par pas de quelques millisecondes : deux ecritures dans le meme
    # pas ont la meme date, et le test echouait au hasard. On reecrit jusqu'au pas suivant.
    limite = time.monotonic() + 5
    while True:
        fichier.write_text("2")
        os.utime(fichier, ns=(st.st_atime_ns, st.st_mtime_ns))
        if fichier.stat().st_ctime_ns != st.st_ctime_ns:
            break
        assert time.monotonic() < limite, "la date d'ecriture du fichier ne change jamais"
        time.sleep(0.002)
    assert (fichier.stat().st_mtime_ns, fichier.stat().st_size) == (st.st_mtime_ns, st.st_size)
    assert p._empreinte("a.js") != avant
    assert p._empreinte("absent.js") is None


def test_scripts_toujours_proteges(client):
    """L'adresse numerotee ne contourne pas la connexion."""
    r = client.get("/js/commun.js?v=" + "0" * 10)
    assert r.status_code == 302 and r.headers["location"].startswith("/login")
    assert client.get("/").status_code == 302


# --- Seances de sport gardees en memoire -----------------------------------------------------------
def test_seance_modifiee_supprimee_restauree(connecte):
    a, b = seance("a" * 64, 1, 10), seance("b" * 64, 2, 20)
    assert distances(connecte) == [10000, 20000]
    executer("UPDATE fit_seance SET resume = resume || '{\"distance_m\": 15000}' WHERE id=%s", (a,), lire=False)
    assert distances(connecte) == [15000, 20000]
    assert connecte.delete(f"/api/sport/seances/{b}").status_code == 200
    assert distances(connecte) == [15000]
    cid = connecte.get("/api/corbeille").json()
    cid = (cid["elements"] if isinstance(cid, dict) and "elements" in cid else cid)[0]["id"]
    assert connecte.post(f"/api/corbeille/{cid}/restaurer").status_code == 200
    assert distances(connecte) == [15000, 20000]


def test_modification_annulee_pas_gardee(connecte):
    a = seance("c" * 64, 1, 10)
    with db.connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE fit_seance SET resume = resume || '{\"distance_m\": 99000}' WHERE id=%s", (a,))
        assert sport_fit._toutes_seances(cur)[0][3]["distance_m"] == 99000
        conn.rollback()
    assert distances(connecte) == [10000]


def test_jumelle_montre_rapprochee(connecte):
    """Une seance de la montre complete le .fit commence a moins de 10 min, une seule fois, pas au-dela."""
    seance("d" * 64, 1), seance("e" * 64, 3)
    for pid, jours, minutes, kcal in (("p1", 1, 9, 500), ("p2", 1, 5, 900), ("p3", 3, 11, 700)):
        executer("INSERT INTO montre_entrainement (id, debut, sport, duree_s, kcal) VALUES (%s,%s,'RUNNING',3000,%s)",
                 (pid, AUJ - datetime.timedelta(days=jours) + datetime.timedelta(minutes=minutes), kcal), lire=False)
    s = connecte.get("/api/sport/seances").json()["seances"]
    assert s[0]["kcal"] in (500, 900)
    assert s[1].get("kcal") is None


# --- Notes Obsidian ----------------------------------------------------------------------------------
def ecrire(nom, texte):
    with open(os.path.join(COFFRE_TEST, nom), "w", encoding="utf-8") as f:
        f.write(texte)
    obsidian.indexer()


def trouvees(client, q):
    g = [g for g in client.get("/api/recherche", params={"q": q}).json()["groupes"] if g["type"] == "obsidian"]
    return sorted(r["titre"] for r in g[0]["resultats"]) if g else []


def test_recherche_suit_les_notes(connecte):
    ecrire("Été.md", "Randonnée à vélo")
    ecrire("Autre.md", "rien")
    assert trouvees(connecte, "ete VELO") == ["Été"]
    ecrire("Autre.md", "un vélo aussi")
    assert trouvees(connecte, "velo") == ["Autre", "Été"]
    os.remove(os.path.join(COFFRE_TEST, "Été.md"))
    obsidian.indexer()
    assert trouvees(connecte, "velo") == ["Autre"]


def test_version_gardee_quand_la_note_change_hors_du_hub():
    ecrire("N.md", "premier texte")
    ecrire("N.md", "second texte, plus long")
    assert executer("SELECT contenu, source FROM obsidian_version") == [("premier texte", "externe")]


# --- Meteo -----------------------------------------------------------------------------------------
def prevision(age_h):
    heures = [(datetime.datetime.combine(datetime.date.today(), datetime.time()) + datetime.timedelta(hours=k))
              .strftime("%Y-%m-%dT%H:%M") for k in range(48)]
    cols = {c: [10] * 48 for c in meteo.HORAIRE.split(",")}
    d = {"hourly": dict(cols, time=heures), "daily": {"time": []}}
    executer("INSERT INTO meteo_cache (cle, donnees, lu_le) VALUES (%s,%s::jsonb, now() - make_interval(hours => %s))",
             (meteo._cle(48.86, 2.35), json.dumps(d), age_h), lire=False)
    return d


@pytest.fixture
def fond(monkeypatch):
    lances = []
    meteo._fond.clear(), meteo._fond_echecs.clear()
    monkeypatch.setattr(meteo, "_relire_en_fond", lambda lat, lon: lances.append((lat, lon)))
    monkeypatch.setattr(meteo, "_open_meteo", lambda lat, lon: pytest.fail("la page a attendu Open-Meteo"))
    return lances


def test_meteo_recente_rendue_sans_attendre(connecte, fond):
    prevision(5)
    r = connecte.get("/api/meteo").json()
    assert r["maintenant"]["temperature"] == 10 and r["a_relire"] is True and r["ancienne"] is False
    assert fond


def test_meteo_fraiche_pas_relue(connecte, fond):
    prevision(0)
    assert connecte.get("/api/meteo").json()["a_relire"] is False
    assert not fond


def test_meteo_trop_vieille_ou_pour_navi_attend(monkeypatch):
    d, appels = prevision(5), []
    monkeypatch.setattr(meteo, "_open_meteo", lambda lat, lon: appels.append(1) or d)
    with db.connexion() as conn, conn.cursor() as cur:
        meteo.previsions(cur, 48.86, 2.35)                       # Navi, recap : toujours la derniere
        assert len(appels) == 1
        cur.execute("UPDATE meteo_cache SET lu_le = now() - interval '13 hours'")
        meteo.previsions(cur, 48.86, 2.35, attendre=False)       # plus de 12 h : la page attend aussi
        assert len(appels) == 2


# --- Aliments et photos ------------------------------------------------------------------------------
def test_recherche_aliments_locale_ne_sort_pas(connecte, monkeypatch):
    import cuisine
    monkeypatch.setattr(cuisine, "_ciqual_recherche", lambda q, limite=8: [{"nom": "Riz cuit"}])
    monkeypatch.setattr(cuisine.urllib.request, "urlopen", lambda *a, **k: pytest.fail("Open Food Facts appelé"))
    assert connecte.get("/api/aliments/recherche?q=riz&source=local").json() == [{"nom": "Riz cuit"}]


def test_recherche_aliments_en_ligne_sans_doublon_local(connecte, monkeypatch):
    import cuisine
    monkeypatch.setattr(cuisine, "_ciqual_recherche", lambda q, limite=8: pytest.fail("CIQUAL déjà affiché"))
    assert connecte.get("/api/aliments/recherche?q=riz&source=off").status_code == 502      # reseau coupe en test


def test_miniature_gardee_original_non(connecte):
    pid = executer("INSERT INTO photo (fichier) VALUES ('x.jpg') RETURNING id")[0][0]
    with open(os.path.join(photos.PHOTOS_DIR, "x.jpg"), "wb") as f:
        f.write(b"original")
    assert connecte.get(f"/api/photos/{pid}/miniature").headers["cache-control"] == "no-cache"
    with open(os.path.join(photos.MINIATURES_DIR, "x.jpg"), "wb") as f:
        f.write(b"mini")
    r = connecte.get(f"/api/photos/{pid}/miniature")
    assert r.content == b"mini" and "max-age" in r.headers["cache-control"]
