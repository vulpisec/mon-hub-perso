"""Lot 46 (securite) : textes ecrits dans les pages, scripts en ligne, liens de calendriers, couleurs.

Le reste du lot est verifie la ou se trouve deja le sujet : connexion et sessions (test_03),
jetons (test_05), regles du navigateur dans le Caddyfile (test_13), Navi (test_21).
"""
import os
import re

import pytest

import auth
import calendriers

STATIC = os.path.join(os.path.dirname(os.path.abspath(auth.__file__)), "static")


def _fichiers(extension):
    for dossier, _, noms in os.walk(STATIC):
        if "vendor" in dossier:
            continue
        for n in noms:
            if n.endswith(extension):
                with open(os.path.join(dossier, n), encoding="utf-8") as f:
                    yield os.path.relpath(os.path.join(dossier, n), STATIC), f.read()


# --- A : un nom de produit ne peut pas sortir de son attribut ------------------------------------
def test_esc_protege_aussi_les_guillemets():
    """Chaque « esc » du hub sert dans des attributs (aria-label="...") : guillemets et apostrophes compris."""
    vus = 0
    for nom, code in _fichiers(".js"):
        for corps in re.findall(r"function esc\(s\) \{(.*?return [^\n]*)", code, re.S):
            vus += 1
            assert '.replace(/"/g, "&quot;")' in corps and "&#39;" in corps, f"{nom} : esc() laisse passer les guillemets"
        definis = len(re.findall(r"function esc\b|\besc\s*=[^=]", code))
        assert definis == len(re.findall(r"function esc\(s\) \{", code)), f"{nom} : autre forme de esc(), a verifier"
    assert vus >= 20


def test_aucun_script_ecrit_dans_les_pages():
    """La regle stricte du Caddyfile les bloquerait : l'ecran cesserait de marcher sans message."""
    pages = list(_fichiers(".html")) + [("page de connexion", auth._PAGE_LOGIN)]
    for nom, code in pages:
        assert not re.search(r"<script(?![^>]*\bsrc=)", code), f"{nom} : script dans la page"
        assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", code, re.I), f"{nom} : attribut on...="
        assert "javascript:" not in code, nom
    for nom, code in _fichiers(".js"):
        assert not re.search(r"""\son(click|change|input|error|load|submit|key\w+)=\\?["']""", code), f"{nom} : attribut on...="
        assert not re.search(r"\beval\(|new Function\(", code), nom


@pytest.mark.parametrize("methode,chemin,corps", [
    ("POST", "/api/finance/categories", {"nom": "Test"}),
    ("PATCH", "/api/finance/categories/1", {}),
    ("POST", "/api/finance/comptes", {"nom": "Test", "solde": 0}),
    ("PATCH", "/api/finance/comptes/1", {}),
])
def test_couleur_de_finance_controlee(connecte, methode, chemin, corps):
    """La couleur est ecrite dans un style : seul #RRVVBB est accepte."""
    r = connecte.request(methode, chemin, json={**corps, "couleur": 'red"><b x="'})
    assert r.status_code == 400 and "Couleur" in r.json()["detail"]
    assert connecte.request(methode, chemin, json={**corps, "couleur": "#A1b2C3"}).status_code == 200


# --- F : liens de calendriers --------------------------------------------------------------------
@pytest.mark.parametrize("cible", ["https://127.0.0.1/x", "https://192.168.1.10/api", "http://1.1.1.1/x",
                                   "https://169.254.169.254/", "https://[::1]/x", "file:///etc/passwd"])
def test_redirection_de_calendrier_vers_le_reseau_local_refusee(cible):
    redirection = next(h for h in calendriers._ouvreur.handlers if isinstance(h, calendriers._Redirection))
    req = calendriers.urllib.request.Request("https://1.1.1.1/agenda.ics")
    with pytest.raises(ValueError):
        redirection.redirect_request(req, None, 302, "Found", {}, cible)
    suite = redirection.redirect_request(req, None, 302, "Found", {}, "https://1.0.0.1/agenda.ics")
    assert suite.full_url == "https://1.0.0.1/agenda.ics"       # une redirection normale passe toujours


def test_lien_de_calendrier_reverifie_a_chaque_lecture(monkeypatch):
    """Un nom public au moment de l'ajout, puis redirige vers le reseau local, n'est plus lu."""
    monkeypatch.setattr(calendriers.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("192.168.1.1", 443))])
    monkeypatch.setattr(calendriers._ouvreur, "open", lambda *a, **k: pytest.fail("serveur local contacté"))
    with pytest.raises(ValueError, match="réseau local"):
        calendriers._telecharger("https://calendrier.exemple/agenda.ics")
