"""Lot 39 — livres EPUB (migration 24) : ajout, lecture, place retenue, contenu non sur, corbeille."""
import datetime
import io
import os
import zipfile

import pytest
from PIL import Image

from conftest import client_jeton, compter, executer, lignes_journal

import livres

CONTENEUR = ('<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
             '<rootfiles><rootfile full-path="OEBPS/livre.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
NAV = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
       '<nav epub:type="landmarks"><ol><li><a href="ch1.xhtml">Repère</a></li></ol></nav>'
       '<nav epub:type="toc"><ol><li><a href="ch1.xhtml">Un&nbsp;début</a><ol><li><a href="ch1.xhtml#s2">Suite</a></li></ol></li>'
       '<li><a href="texte%20deux.xhtml">Deux</a></li><li><a href="absent.xhtml">Fantôme</a></li></ol></nav></body></html>')
NCX = ('<?xml version="1.0"?><!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">'
       '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap><navPoint id="a"><navLabel><text>Un</text></navLabel>'
       '<content src="ch1.xhtml"/><navPoint id="b"><navLabel><text>Un bis</text></navLabel><content src="ch1.xhtml#s2"/></navPoint>'
       '</navPoint></navMap></ncx>')


def _image(couleur="red", taille=(900, 1200)):
    b = io.BytesIO()
    Image.new("RGB", taille, couleur).save(b, "PNG")
    return b.getvalue()


def _epub(titre="L'Étranger &amp; Cie", nav=True, plus=None, sans=(), opf=None):
    """Petit .epub : deux chapitres (dont un nom de fichier avec une espace), une image, un style."""
    opf = opf or f"""<?xml version="1.0" encoding="utf-8"?>
      <package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
      <dc:title>{titre}</dc:title><dc:creator>Albert Camus</dc:creator><dc:language>fr</dc:language><meta name="cover" content="im"/></metadata>
      <manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
      <item id="c2" href="texte%20deux.xhtml" media-type="application/xhtml+xml"/>
      <item id="im" href="img/couv.png" media-type="image/png"/>
      <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
      {'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>' if nav else ''}</manifest>
      <spine toc="ncx"><itemref idref="c1"/><itemref idref="c2"/><itemref idref="inconnu"/></spine></package>"""
    fichiers = {"mimetype": "application/epub+zip", "META-INF/container.xml": CONTENEUR, "OEBPS/livre.opf": opf,
                "OEBPS/nav.xhtml": NAV, "OEBPS/toc.ncx": NCX, "OEBPS/style.css": "p{color:red}", "OEBPS/img/couv.png": _image(),
                "OEBPS/ch1.xhtml": "<html><head><title>x</title></head><body><p>" + "Aujourd'hui. " * 50 + "</p><script>alert(1)</script></body></html>",
                "OEBPS/texte deux.xhtml": "<html><body><p>Fin.</p></body></html>", "OEBPS/secret.txt": "rien"}
    fichiers.update(plus or {})
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in fichiers.items():
            if nom not in sans:
                # Date fixe (lot 44) : sinon le même livre refait 2 s plus tard donne un autre fichier.
                z.writestr(zipfile.ZipInfo(nom, (2026, 1, 1, 0, 0, 0)), contenu, zipfile.ZIP_DEFLATED)
    return b.getvalue()


def _envoyer(c, octets, nom="etranger.epub"):
    return c.post("/api/livres", files={"file": (nom, octets, "application/epub+zip")})


@pytest.fixture
def livre(connecte):
    r = _envoyer(connecte, _epub())
    assert r.status_code == 200, r.text
    return r.json()


def _sur_disque():
    return sorted(os.listdir(livres.LIVRES_DIR)) if os.path.isdir(livres.LIVRES_DIR) else []


# --- Ajout -----------------------------------------------------------------
def test_ajout_lit_la_description(connecte, livre):
    assert livre["titre"] == "L'Étranger & Cie" and livre["auteur"] == "Albert Camus" and livre["langue"] == "fr"
    assert livre["couverture"] is True and livre["pourcent"] == 0 and livre["deja"] is False
    d = connecte.get(f"/api/livres/{livre['id']}").json()
    assert [c["chemin"] for c in d["chapitres"]] == ["OEBPS/ch1.xhtml", "OEBPS/texte deux.xhtml"]
    assert d["chapitres"][0]["poids"] > 100 * d["chapitres"][1]["poids"] / 5
    assert [(e["titre"], e["chapitre"], e["ancre"], e["niveau"]) for e in d["sommaire"]] == [
        ("Un début", 0, "", 0), ("Suite", 0, "s2", 1), ("Deux", 1, "", 0)]
    im = Image.open(io.BytesIO(connecte.get(f"/api/livres/{livre['id']}/couverture").content))
    assert im.format == "JPEG" and max(im.size) <= 600


def test_sommaire_epub2(connecte):
    lid = _envoyer(connecte, _epub(nav=False)).json()["id"]
    assert [(e["titre"], e["niveau"]) for e in connecte.get(f"/api/livres/{lid}").json()["sommaire"]] == [("Un", 0), ("Un bis", 1)]


def test_sommaire_ou_couverture_abimes_livre_lisible(connecte):
    r = _envoyer(connecte, _epub(plus={"OEBPS/nav.xhtml": "<nav", "OEBPS/toc.ncx": "<ncx", "OEBPS/img/couv.png": b"pas une image"}))
    assert r.status_code == 200 and r.json()["couverture"] is False
    assert connecte.get(f"/api/livres/{r.json()['id']}").json()["sommaire"] == []
    assert connecte.get(f"/api/livres/{r.json()['id']}/couverture").status_code == 404


def test_sans_titre_le_nom_du_fichier_sert(connecte):
    assert _envoyer(connecte, _epub(titre=""), nom="Mon roman.epub").json()["titre"] == "Mon roman"


def test_meme_livre_deux_fois(connecte, livre):
    r = _envoyer(connecte, _epub(), nom="copie.epub").json()
    assert r["deja"] is True and r["id"] == livre["id"]
    assert compter("livre") == 1 and len(_sur_disque()) == 2         # le .epub et sa couverture


@pytest.mark.parametrize("octets, message", [
    (b"du texte", "pas un EPUB"),
    (_epub(sans=("META-INF/container.xml",)), "pas un EPUB"),
    (_epub(sans=("OEBPS/livre.opf",)), "introuvable"),
    (_epub(opf="<package"), "abîmé"),
    (_epub(sans=("OEBPS/ch1.xhtml", "OEBPS/texte deux.xhtml")), "Aucun chapitre"),
    (_epub(plus={"META-INF/rights.xml": "<rights/>"}), "DRM"),
    (_epub(plus={"META-INF/license.lcpl": "{}"}), "DRM"),
    (_epub(plus={"META-INF/encryption.xml": '<encryption><EncryptedData><EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes256-cbc"/>'
                                            '</EncryptedData></encryption>'}), "DRM"),
])
def test_fichiers_refuses(connecte, octets, message):
    r = _envoyer(connecte, octets)
    assert r.status_code == 400 and message in r.json()["detail"], r.text
    assert compter("livre") == 0 and _sur_disque() == []


def test_polices_brouillees_acceptees(connecte):
    x = '<encryption><EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/></EncryptedData></encryption>'
    assert _envoyer(connecte, _epub(plus={"META-INF/encryption.xml": x})).status_code == 200


def test_livre_trop_gros(connecte, monkeypatch):
    monkeypatch.setattr(livres, "EPUB_MAX", 1000)
    assert _envoyer(connecte, _epub()).status_code == 413 and _sur_disque() == []


def test_zip_piege(connecte, monkeypatch):
    monkeypatch.setattr(livres, "TEXTE_MAX", 100_000)
    r = _envoyer(connecte, _epub(plus={"OEBPS/ch1.xhtml": "<html><body>" + "a" * 200_000}))
    assert r.status_code == 400 and "anormalement gros" in r.json()["detail"]


def test_entites_xml_du_fichier_ignorees(connecte):
    """Une entite definie dans le fichier (lecture de fichiers du serveur, explosion de memoire) n'est jamais developpee."""
    opf = ('<!DOCTYPE package [<!ENTITY x SYSTEM "file:///etc/passwd">]><package><metadata><title>A&x;B</title></metadata><manifest>'
           '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c1"/></spine></package>')
    r = _envoyer(connecte, _epub(opf=opf))
    assert r.status_code == 200 and r.json()["titre"] == "A&x;B"


# --- Contenu ---------------------------------------------------------------
def test_chapitre_jamais_servi_comme_une_page(connecte, livre):
    r = connecte.get(f"/api/livres/{livre['id']}/chapitres/0")
    assert r.headers["content-type"].startswith("application/json") and r.headers["cache-control"] == "no-store"
    assert "Aujourd'hui" in r.json()["html"] and r.json()["chemin"] == "OEBPS/ch1.xhtml"
    assert connecte.get(f"/api/livres/{livre['id']}/chapitres/2").status_code == 404


def test_encodages():
    assert livres._texte('<?xml version="1.0" encoding="iso-8859-1"?><p>été</p>'.encode("latin-1")).endswith("<p>été</p>")
    assert livres._texte("<p>été</p>".encode("utf-16")) == "<p>été</p>"
    assert livres._texte(b'<?xml encoding="nimporte"?>\xc3\xa9').endswith("é")


def test_ressources_images_et_styles_seulement(connecte, livre):
    base = f"/api/livres/{livre['id']}/ressources/"
    r = connecte.get(base + "OEBPS/img/couv.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "sandbox" in r.headers["content-security-policy"] and r.headers["cache-control"] == "no-store"
    assert connecte.get(base + "OEBPS/style.css").headers["content-type"].startswith("text/css")
    assert connecte.get(base + "OEBPS/ch1.xhtml").status_code == 415
    assert connecte.get(base + "OEBPS/secret.txt").status_code == 415
    assert connecte.get(base + "OEBPS/absent.png").status_code == 404
    assert connecte.get(base + "..%2f..%2fetc%2fx.png").status_code == 404


def test_fichier_d_origine(connecte, livre):
    r = connecte.get(f"/api/livres/{livre['id']}/fichier")
    assert r.content[:2] == b"PK" and "etranger.epub" in r.headers["content-disposition"]


# --- Place dans le livre ---------------------------------------------------
def _placer(c, lid, **corps):
    return c.put(f"/api/livres/{lid}/position", json=corps)


def test_place_retenue_et_livre_termine(connecte, livre):
    assert _placer(connecte, livre["id"], chapitre=0, caractere=120, pourcent=42.5).json()["retenue"] is True
    f = connecte.get("/api/livres").json()[0]
    assert (f["chapitre"], f["caractere"], f["pourcent"], f["termine_le"]) == (0, 120, 42.5, None)
    _placer(connecte, livre["id"], chapitre=1, caractere=0, pourcent=100)
    assert connecte.get("/api/livres").json()[0]["termine_le"]


def test_page_lue_hors_reseau_n_ecrase_pas_une_plus_recente(connecte, livre):
    t = datetime.datetime.now(datetime.timezone.utc)
    il_y_a = lambda m: (t - datetime.timedelta(minutes=m)).isoformat().replace("+00:00", "Z")
    assert _placer(connecte, livre["id"], chapitre=0, caractere=10, pourcent=1, le=il_y_a(30)).json()["retenue"] is True
    assert _placer(connecte, livre["id"], chapitre=0, caractere=90, pourcent=9, le=il_y_a(10)).json()["retenue"] is True
    assert _placer(connecte, livre["id"], chapitre=0, caractere=50, pourcent=5, le=il_y_a(20)).json()["retenue"] is False
    assert connecte.get("/api/livres").json()[0]["caractere"] == 90


@pytest.mark.parametrize("corps", [{}, {"chapitre": 2}, {"chapitre": -1}, {"chapitre": 0, "caractere": -5}, {"chapitre": "x"},
                                   {"chapitre": 0, "le": "hier"}, {"chapitre": 0, "pourcent": "nan"}])
def test_place_invalide(connecte, livre, corps):
    assert _placer(connecte, livre["id"], **corps).status_code == 400


def test_pages_tournees_absentes_du_journal(connecte, livre):
    avant = len(lignes_journal("moi"))
    _placer(connecte, livre["id"], chapitre=0, caractere=1, pourcent=1)
    assert len(lignes_journal("moi")) == avant
    _placer(connecte, 999, chapitre=0)                                    # un refus, lui, est note
    assert lignes_journal("moi")[-1][3] == 404


def test_modifier_marquer_lu_recommencer(connecte, livre):
    url = f"/api/livres/{livre['id']}"
    r = connecte.patch(url, json={"titre": " La Peste ", "auteur": "Camus"}).json()
    assert (r["titre"], r["auteur"]) == ("La Peste", "Camus")
    assert connecte.patch(url, json={"titre": " "}).status_code == 400
    assert connecte.patch(url, json={}).status_code == 400
    _placer(connecte, livre["id"], chapitre=1, caractere=3, pourcent=99)
    assert connecte.patch(url, json={"termine": True}).json()["termine_le"]
    r = connecte.patch(url, json={"recommencer": True}).json()
    assert (r["chapitre"], r["caractere"], r["pourcent"], r["termine_le"]) == (0, 0, 0, None)


# --- Corbeille, recherche, acces -------------------------------------------
def test_corbeille_puis_restauration_avec_la_place(connecte, livre):
    _placer(connecte, livre["id"], chapitre=0, caractere=77, pourcent=30)
    disque = _sur_disque()
    assert connecte.delete(f"/api/livres/{livre['id']}").status_code == 200
    assert connecte.get("/api/livres").json() == [] and _sur_disque() == []
    c = connecte.get("/api/corbeille").json()[0]
    assert c["module_libelle"] == "Livres" and c["nb_fichiers"] == 2
    assert connecte.post(f"/api/corbeille/{c['id']}/restaurer").status_code == 200
    assert _sur_disque() == disque
    assert connecte.get("/api/livres").json()[0]["caractere"] == 77
    assert connecte.get(f"/api/livres/{livre['id']}/chapitres/0").status_code == 200


def test_recherche_globale(connecte, livre):
    g = {x["type"]: x for x in connecte.get("/api/recherche?q=camus etranger").json()["groupes"]}
    assert g["livre"]["secteur"] == "notes"


def test_acces(client, jeton, livre):
    assert client.get("/api/livres").status_code == 401
    assert client.get(f"/api/livres/{livre['id']}/chapitres/0").status_code == 401
    lecture = client_jeton(jeton("lecture")[0])
    assert lecture.get("/api/livres").status_code == 200
    assert lecture.delete(f"/api/livres/{livre['id']}").status_code == 403
    assert executer("SELECT count(*) FROM livre")[0][0] == 1
