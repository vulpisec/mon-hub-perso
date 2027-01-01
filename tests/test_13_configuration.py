"""Securite — configuration de la pile (docker-compose.yml et Caddyfile), lot 29.

Le conteneur de test recoit une copie en lecture seule des deux fichiers (jamais le .env).
Ces tests empechent qu'une modification future ouvre une porte par megarde :
base et Vaultwarden sans aucune sortie, seul Caddy expose,
inscriptions fermees, secrets jamais ecrits en clair, en-tetes de securite partout.
"""
import os
import re

import pytest
import yaml

CONF = os.environ.get("HUB_CONF_DIR", "/app/conf")


@pytest.fixture(scope="module")
def compose():
    chemin = os.path.join(CONF, "docker-compose.yml")
    if not os.path.exists(chemin):
        pytest.fail(f"{chemin} absent : le conteneur de test doit recevoir docker-compose.yml (docker-compose.tests.yml)")
    with open(chemin, encoding="utf-8") as f:
        return yaml.safe_load(f)


def sans_commentaires(texte):
    """Caddyfile sans ses commentaires (« # » en debut de mot, jusqu'a la fin de la ligne)."""
    return "\n".join(re.sub(r"(^|\s)#.*$", "", ligne).rstrip() for ligne in texte.splitlines())


@pytest.fixture(scope="module")
def caddyfile():
    chemin = os.path.join(CONF, "Caddyfile")
    if not os.path.exists(chemin):
        pytest.fail(f"{chemin} absent : le conteneur de test doit recevoir le Caddyfile (docker-compose.tests.yml)")
    with open(chemin, encoding="utf-8") as f:
        return sans_commentaires(f.read())


def _reseaux(service):
    r = service.get("networks") or []
    return set(r if isinstance(r, list) else r.keys())


def _internes(compose):
    return {n for n, d in (compose.get("networks") or {}).items() if (d or {}).get("internal")}


# --- Reseau ------------------------------------------------------------------------------
def test_chaque_service_a_des_reseaux_explicites(compose):
    """Sans « networks », un service rejoindrait le reseau par defaut, qui sort sur Internet."""
    for nom, s in compose["services"].items():
        assert _reseaux(s) or nom == "mesures", f"{nom} n'a pas de réseau déclaré"


@pytest.mark.parametrize("nom", ["db", "vaultwarden", "hermes"])
def test_services_sans_aucune_sortie(compose, nom):
    s = compose["services"][nom]
    assert _reseaux(s) and _reseaux(s) <= _internes(compose), f"{nom} doit être uniquement sur un réseau internal"
    assert not s.get("ports"), f"{nom} ne doit publier aucun port"
    assert "network_mode" not in s


def test_seul_caddy_publie_des_ports(compose):
    publies = {n: s["ports"] for n, s in compose["services"].items() if s.get("ports")}
    assert set(publies) == {"caddy"}
    assert sorted(publies["caddy"]) == sorted(["443:443", "2443:2443"])


def test_aucun_service_sur_le_reseau_de_l_hote(compose):
    for nom, s in compose["services"].items():
        attendu = "none" if nom == "mesures" else None        # « none » : aucun réseau du tout
        assert s.get("network_mode") == attendu, f"{nom} : network_mode interdit"
        assert not s.get("privileged"), f"{nom} : privileged interdit"
        assert not s.get("cap_add"), f"{nom} : cap_add interdit"


def test_caddy_joint_les_services_internes(compose):
    """Caddy est le seul point d'entree : il doit etre sur le reseau interne (et sur la sortie, pour ses ports)."""
    reseaux = _reseaux(compose["services"]["caddy"])
    assert reseaux & _internes(compose) and reseaux - _internes(compose)


# --- Services --------------------------------------------------------------------------------
def test_vaultwarden_inscriptions_fermees(compose):
    env = compose["services"]["vaultwarden"]["environment"]
    assert str(env.get("SIGNUPS_ALLOWED")).lower() == "false"
    assert str(env.get("INVITATIONS_ALLOWED")).lower() == "false"
    assert str(env.get("DISABLE_ICON_DOWNLOAD")).lower() == "true"


def test_ntfy_ne_revient_pas(compose, caddyfile):
    """Lot 68 : le hub envoie lui-meme ses notifications. Ni conteneur, ni port 3443, ni volume, ni reglage."""
    assert "ntfy" not in str(compose).lower()
    assert "ntfy" not in caddyfile.lower() and "3443" not in caddyfile


def test_no_new_privileges_partout(compose):
    for nom, s in compose["services"].items():
        assert "no-new-privileges:true" in (s.get("security_opt") or []), f"{nom} sans no-new-privileges"


def test_journaux_limites_partout(compose):
    for nom, s in compose["services"].items():
        opts = ((s.get("logging") or {}).get("options") or {})
        assert opts.get("max-size") and opts.get("max-file"), f"{nom} : journaux non limités"


SECRETS = re.compile(r"PASSWORD|SECRET|TOKEN|_KEY$|NAVI_CLE_|NAVI_AGENT_", re.I)


def test_aucun_secret_ecrit_en_clair(compose):
    """Les secrets viennent du .env (« ${...} »), jamais ecrits dans le compose."""
    for nom, s in compose["services"].items():
        env = s.get("environment") or {}
        items = env.items() if isinstance(env, dict) else (e.split("=", 1) for e in env)
        for cle, valeur in items:
            if SECRETS.search(cle) and valeur not in (None, ""):
                assert re.fullmatch(r"\$\{[A-Z0-9_]+(:-)?\}", str(valeur)), f"{nom}.{cle} : secret écrit en clair"


def test_app_sans_port_et_base_jamais_exposee(compose):
    assert not compose["services"]["app"].get("ports")
    assert not compose["services"]["db"].get("ports")


def test_hermes_ne_voit_que_le_hub(compose):
    """Lot 43 : Hermes partage un reseau avec l'app et personne d'autre, sans fichier du hub ni cle de fournisseur."""
    h = compose["services"]["hermes"]
    assert _reseaux(h) == {"agent"}
    assert {n for n, s in compose["services"].items() if "agent" in _reseaux(s)} == {"app", "hermes"}
    assert not any("NAVI_CLE" in c or "NAVI_CLE" in str(v) for c, v in h["environment"].items())
    assert h["volumes"] == ["./hermes/config.yaml:/etc/hermes/config.yaml:ro", "./hermes/SOUL.md:/opt/data/SOUL.md:ro"]
    assert any(str(t).startswith("/opt/data") for t in h["tmpfs"]), "Hermes ne garde rien sur le disque"
    assert h.get("mem_limit") and h.get("pids_limit")


def test_prise_docker_seulement_dans_mesures(compose):
    """Lot 51 : la prise de Docker vaut les droits root sur le serveur. Un seul conteneur l'a, et il est enfermé."""
    avec = {n for n, s in compose["services"].items() if any("docker.sock" in str(v) for v in s.get("volumes") or [])}
    assert avec == {"mesures"}
    m = compose["services"]["mesures"]
    assert m["network_mode"] == "none" and not _reseaux(m) and not m.get("ports")
    assert m["cap_drop"] == ["ALL"] and m["read_only"] is True and m.get("mem_limit") and m.get("pids_limit")
    assert set(m["environment"]) == {"MESURES_FICHIER"}, "aucun secret dans ce conteneur"
    assert "build" not in m, "jamais l'image du hub : son code vient d'un dossier modifiable sans être root"
    assert m["volumes"] == ["./mesures/mesures.py:/mesures.py:ro", "/var/run/docker.sock:/var/run/docker.sock:ro", "hub-mesures:/mesures"]
    assert "hub-mesures:/app/mesures:ro" in compose["services"]["app"]["volumes"]
    assert compose["volumes"]["hub-mesures"]["driver_opts"]["type"] == "tmpfs", "rien n'est écrit sur le disque"


# --- Caddyfile ---------------------------------------------------------------------------------
def _sites(texte):
    """{adresse: bloc} pour chaque site (lignes « https://... { » en debut de ligne)."""
    sites, courant = {}, None
    for ligne in texte.splitlines():
        if re.match(r"^\S.*\{\s*$", ligne) and not ligne.startswith(("(", "{")):
            courant = ligne.rstrip("{ ").strip()
            sites[courant] = []
        elif ligne.startswith("}"):
            courant = None
        elif courant:
            sites[courant].append(ligne.strip())
    return {k: "\n".join(v) for k, v in sites.items()}


def test_caddy_que_du_https_en_interne(caddyfile):
    sites = _sites(caddyfile)
    assert sites, "aucun site trouvé dans le Caddyfile"
    for adresse, bloc in sites.items():
        assert adresse.startswith("https://"), f"site non HTTPS : {adresse}"
        assert "tls internal" in bloc, f"{adresse} : certificat public demandé (tls internal attendu)"
        assert "import entetes_securite" in bloc, f"{adresse} : en-têtes de sécurité absents"
    assert "auto_https disable_redirects" in caddyfile


IP, NOM, NOM_COFFRE = "{$HUB_IP:192.168.1.10}", "{$HUB_NOM:hub.home.arpa}", "{$COFFRE_NOM:coffre.home.arpa}"


def test_caddy_le_nom_et_l_adresse_ip_menent_au_meme_hub(caddyfile):
    """Lot 95 : le nom du hub s'ajoute (cles de securite), l'adresse IP reste (appli, tablette)."""
    for adresse in (f"https://{IP}", f"https://{NOM}"):
        blocs = [b for a, b in _sites(caddyfile).items() if adresse in a.split(", ")]
        assert len(blocs) == 1, adresse
        assert "reverse_proxy hub-app:8000" in blocs[0]
    assert f"default_sni {IP}" in caddyfile


def test_caddy_le_coffre_par_son_nom_et_par_l_adresse_ip(caddyfile):
    """Lots 95 et 96 : le coffre repond a son nom sans port, et a l'adresse IP sur le port 2443 (celle de DOMAIN)."""
    for adresse in (f"https://{IP}:2443", f"https://{NOM_COFFRE}"):
        blocs = [b for a, b in _sites(caddyfile).items() if adresse in a.split(", ")]
        assert len(blocs) == 1, adresse
        assert "reverse_proxy hub-vaultwarden:80" in blocs[0]


def test_toutes_les_variables_sont_dans_le_modele(compose):
    """Chaque ${VARIABLE} de docker-compose.yml est expliquee dans .env.example, qui ne contient aucun secret."""
    with open(os.path.join(CONF, "env.example"), encoding="utf-8") as f:
        modele = dict(re.findall(r"^#?([A-Z][A-Z0-9_]+)=(.*)$", f.read(), re.M))
    voulues = set(re.findall(r"\$\{([A-Z0-9_]+)", str(compose)))
    assert voulues <= set(modele), f"absentes de .env.example : {sorted(voulues - set(modele))}"
    assert not [c for c, v in modele.items() if SECRETS.search(c) and v.strip()], "un secret a une valeur dans .env.example"


def test_caddy_entetes_de_securite(caddyfile):
    for entete in ("X-Content-Type-Options nosniff", "X-Frame-Options", "Referrer-Policy no-referrer", "-Server"):
        assert entete in caddyfile, f"en-tête manquant : {entete}"


def test_caddy_entetes_du_hub(caddyfile):
    sites = _sites(caddyfile)
    hub = [b for b in sites.values() if "reverse_proxy hub-app:8000" in b]
    assert hub, "aucun site ne sert le hub"
    for bloc in hub:
        assert "import entetes_hub" in bloc


def test_caddy_csp_stricte_appliquee(caddyfile):
    """Lot 46 : la regle stricte est appliquee, plus seulement observee ; aucun script hors des fichiers du hub."""
    assert "Content-Security-Policy-Report-Only" not in caddyfile
    regles = re.findall(r'Content-Security-Policy "([^"]+)"', caddyfile)
    assert len(regles) == 1
    csp = {d.split()[0]: d.split()[1:] for d in regles[0].split(";") if d.strip()}
    for directive in ("default-src", "script-src", "connect-src", "worker-src", "base-uri", "form-action", "frame-ancestors"):
        assert csp[directive] == ["'self'"], directive
    assert csp["object-src"] == ["'none'"]


def test_commentaires_ignores():
    """Controle du test lui-meme (lot 29) : un commentaire qui cite « reverse_proxy le » n'est pas une directive."""
    texte = sans_commentaires("# reverse_proxy le gere nativement\nhttps://x {\n\treverse_proxy hub-app:8000 # fin\n}")
    assert re.findall(r"reverse_proxy\s+(\S+)", texte) == ["hub-app:8000"]


def test_caddy_vers_les_services_internes_seulement(caddyfile, compose):
    """Caddy ne relaie que vers des conteneurs de la pile (aucune adresse exterieure)."""
    noms = {s.get("container_name") for s in compose["services"].values()}
    for cible in re.findall(r"reverse_proxy\s+(\S+)", caddyfile):
        assert cible.split(":")[0] in noms, f"reverse_proxy vers {cible} : hors de la pile"


def test_truenas_cle_du_env_et_connexion_chiffree(compose):
    """Lot 31 : la clé TrueNAS vient du .env, et l'adresse par défaut est en wss (TrueNAS révoque
    une clé envoyée sans chiffrement)."""
    env = compose["services"]["app"]["environment"]
    assert env["TRUENAS_API_KEY"] == "${TRUENAS_API_KEY:-}"
    assert env["TRUENAS_CERT_SHA256"] == "${TRUENAS_CERT_SHA256:-}"
    assert str(env["TRUENAS_URL"]).startswith("${TRUENAS_URL:-wss://")


def test_caddy_laisse_garder_les_fichiers_numerotes(caddyfile):
    """Lot 40 : « no-cache » partout, sauf sur les scripts et styles demandes avec leur empreinte (?v=)."""
    bloc = re.search(r"@page \{(.*?)\n\t\}", caddyfile, re.S)
    assert bloc and "*.js" in bloc.group(1) and "not query v=*" in bloc.group(1)
