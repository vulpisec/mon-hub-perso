"""Lot 51 — détail de chaque service et du serveur (app/mesures.py et mesures/mesures.py).
Docker, la box, TrueNAS et Ollama sont simulés : rien ne sort."""
import ast
import importlib.util
import json
import os
import time

import pytest

import mesures
import reseau
import truenas
from conftest import client_jeton

PROGRAMME = os.path.join(os.environ.get("HUB_CONF_DIR", "/app/conf"), "mesures", "mesures.py")


@pytest.fixture(autouse=True)
def neuf(monkeypatch, tmp_path):
    monkeypatch.delenv("FREEBOX_APP_TOKEN", raising=False)
    monkeypatch.delenv("TRUENAS_API_KEY", raising=False)
    monkeypatch.setattr(mesures, "FICHIER", str(tmp_path / "etat.json"))
    monkeypatch.setattr(reseau, "CPU_MESURE_S", 0.01)

    def vider():
        reseau.oublier_cache()
        truenas.oublier_cache()
        mesures._infos.clear()
        mesures._historique.clear()
        mesures._releve.update(quand=0.0, coeurs=None, disques=None)
    vider()
    yield
    vider()


@pytest.fixture(scope="module")
def programme():
    if not os.path.isfile(PROGRAMME):
        pytest.fail(f"{PROGRAMME} absent : installe docker-compose.tests.yml et mesures/mesures.py (root) avant les tests")
    spec = importlib.util.spec_from_file_location("programme_mesures", PROGRAMME)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def conteneur(**k):
    return {**{"image": "vaultwarden/server:latest", "version": "1.34", "etat": "running", "sante": "healthy",
               "demarre_le": "2026-12-20T10:00:00Z", "redemarrages": 0, "memoire_max_o": None, "volumes": [], "ports": [],
               "cpu_pct": 1.5, "memoire_o": 50_000_000, "processus": 9, "recu_o_s": 10, "envoye_o_s": 20, "lu_o_s": 0,
               "ecrit_o_s": 0, "courbe": [[1, 1.5, 50_000_000]]}, **k}


def ecrire(conteneurs, age=0, tailles=None):
    with open(mesures.FICHIER, "w", encoding="utf-8") as f:
        json.dump({"maj": time.time() - age, "conteneurs": conteneurs, "tailles": tailles or {}, "tailles_le": time.time()}, f)


# --- Le programme qui lit Docker --------------------------------------------------------------------
class FauxDocker:
    def __init__(self):
        self.appels, self.cpu, self.systeme = [], 1_000, 100_000

    def __call__(self, chemin, delai=8):
        self.appels.append(chemin)
        if chemin.startswith("/containers/json"):
            return [{"Id": "abc", "Names": ["/hub-app"], "State": "running", "Image": "hub", "Ports": [{"PrivatePort": 1}, {"PublicPort": 8080}]},
                    {"Id": "def", "Names": ["/vieux"], "State": "exited", "Image": "x"}]
        if chemin.startswith("/system/df"):
            return {"Volumes": [{"Name": "hub_hub-db-data", "UsageData": {"Size": 42}}, {"Name": "inconnu", "UsageData": {"Size": -1}}]}
        if chemin.endswith("/json"):
            marche = "abc" in chemin
            return {"State": {"Status": "running" if marche else "exited", "Running": marche, "StartedAt": "2026-12-24T10:00:00Z", "Health": {"Status": "healthy"}},
                    "RestartCount": 2, "HostConfig": {"Memory": 0},
                    "Config": {"Image": "hub", "Env": ["POSTGRES_PASSWORD=tres-secret"], "Cmd": ["--mot=tres-secret"], "Labels": {"autre": "tres-secret"}},
                    "Mounts": [{"Type": "volume", "Name": "hub_hub-db-data"}, {"Type": "bind", "Source": "/etc"}]}
        self.cpu, self.systeme = self.cpu + 250, self.systeme + 1_000
        return {"cpu_stats": {"cpu_usage": {"total_usage": self.cpu}, "system_cpu_usage": self.systeme},
                "memory_stats": {"usage": 900, "stats": {"inactive_file": 300}}, "pids_stats": {"current": 4},
                "networks": {"eth0": {"rx_bytes": self.cpu * 10, "tx_bytes": 5}, "eth1": {"rx_bytes": 0, "tx_bytes": 5}},
                "blkio_stats": {"io_service_bytes_recursive": [{"op": "read", "value": 100}, {"op": "Write", "value": self.cpu * 2}]}}


def test_releves_entre_deux_passages(programme):
    r = programme.Releveur(FauxDocker())
    assert r.passage(t=0)["conteneurs"]["hub-app"]["cpu_pct"] is None, "un seul relevé : rien à calculer"
    r.mesurer_tailles(t=0)
    e = r.passage(t=10)
    c = e["conteneurs"]["hub-app"]
    assert c["cpu_pct"] == 25.0 and c["memoire_o"] == 600 and c["processus"] == 4
    assert c["recu_o_s"] == 250 and c["envoye_o_s"] == 0 and c["ecrit_o_s"] == 50 and c["lu_o_s"] == 0
    assert c["ports"] == [8080] and c["redemarrages"] == 2 and len(c["courbe"]) == 1
    assert e["conteneurs"]["vieux"]["etat"] == "exited" and e["conteneurs"]["vieux"]["cpu_pct"] is None
    assert e["tailles"] == {"hub_hub-db-data": 42}


def test_aucun_secret_ne_sort_de_docker(programme):
    r = programme.Releveur(FauxDocker())
    r.passage(t=0)
    assert "tres-secret" not in json.dumps(r.passage(t=10))


def test_docker_menage(programme):
    """Inspection une fois par minute, tailles deux fois par jour (Docker parcourt alors les fichiers)."""
    d = FauxDocker()
    r = programme.Releveur(d)
    for t in range(0, 60, 10):
        r.passage(t=t)
        r.mesurer_tailles(t=t)
    assert sum("/containers/abc/json" in a for a in d.appels) == 1
    assert sum(a.startswith("/system/df") for a in d.appels) == 1


def test_courbe_limitee_a_une_heure(programme):
    r = programme.Releveur(FauxDocker())
    for t in range(0, 30 * 130, 30):
        e = r.passage(t=t)
    assert len(e["conteneurs"]["hub-app"]["courbe"]) == programme.POINTS_MAX


def test_conteneur_redemarre_pas_de_valeur_absurde(programme):
    avant = {"cpu": 5000, "systeme": 100, "recu": 900, "envoye": 1, "lu": 1, "ecrit": 1}
    apres = {"cpu": 10, "systeme": 200, "recu": 3, "envoye": 2, "lu": 1, "ecrit": 1}
    d = programme.debits(avant, apres, 10)
    assert d["cpu_pct"] is None and d["recu_o_s"] is None


def test_le_programme_ne_fait_que_lire():
    with open(PROGRAMME, encoding="utf-8") as f:
        arbre = ast.parse(f.read())
    demandes = [n for n in ast.walk(arbre) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("request", "putrequest")]
    assert len(demandes) == 1 and demandes[0].args[0].value == "GET"


def test_ecriture_d_un_coup(programme, tmp_path):
    chemin = str(tmp_path / "m.json")
    programme.ecrire({"a": 1}, chemin)
    programme.ecrire({"a": 2}, chemin)
    assert json.load(open(chemin)) == {"a": 2} and "m.json.tmp" not in os.listdir(tmp_path)


# --- Détail d'un service ------------------------------------------------------------------------------
def test_detail_reserve_au_kiosque_et_a_la_session(client, jeton):
    kiosque = client_jeton(jeton("kiosque")[0])
    for chemin in ("/api/reseau/services/hub", "/api/reseau/serveur/detail"):
        assert client.get(chemin).status_code == 401
        assert kiosque.get(chemin).status_code == 200


def test_detail_d_un_service(connecte):
    ecrire({"hub-vaultwarden": conteneur(volumes=["hub_hub-vaultwarden-data"])}, tailles={"hub_hub-vaultwarden-data": 1234})
    d = connecte.get("/api/reseau/services/vaultwarden").json()
    assert d["conteneur"]["cpu_pct"] == 1.5 and d["conteneur"]["nom"] == "hub-vaultwarden" and d["sans_mesure"] is None
    assert d["volumes"] == [{"nom": "vaultwarden-data", "taille_o": 1234}] and d["volumes_le"]
    s = {x["id"]: x for x in connecte.get("/api/reseau/etat?frais=1").json()["services"]}
    assert s["vaultwarden"]["memoire_o"] == 50_000_000 and s["hermes"]["memoire_o"] is None


def test_chaque_service_de_l_ecran_a_une_page(connecte):
    for ident in [s[0] for s in reseau.SERVICES]:
        r = connecte.get(f"/api/reseau/services/{ident}")
        assert r.status_code == 200 and r.json()["id"] == ident
    assert connecte.get("/api/reseau/services/inconnu").status_code == 404


def test_chiffres_perimes_jamais_montres(connecte):
    ecrire({"hub-vaultwarden": conteneur()}, age=mesures.VIEUX_S + 120)
    d = connecte.get("/api/reseau/services/vaultwarden").json()
    assert d["conteneur"] is None and "hub-mesures" in d["sans_mesure"]
    assert connecte.get("/api/reseau/serveur/detail").json()["conteneurs"] == []


@pytest.mark.parametrize("contenu", ["", "{", "[]", '{"maj": "x", "conteneurs": {}}'])
def test_fichier_abime_sans_erreur(contenu):
    with open(mesures.FICHIER, "w") as f:
        f.write(contenu)
    assert mesures.lire_conteneurs()[0] == {}


def test_service_externe_retrouve_par_son_port(connecte):
    ecrire({"annonces-1": conteneur(ports=[8080])})
    assert connecte.get("/api/reseau/services/monbot").json()["conteneur"]["nom"] == "annonces-1"


def test_detail_de_la_base(connecte):
    infos = {i["nom"]: i["valeur"] for i in connecte.get("/api/reseau/services/base").json()["infos"]}
    assert infos["Taille des données"] > 0 and infos["Dernière migration"] >= 27 and infos["PostgreSQL"]


def test_detail_de_navi(connecte, monkeypatch):
    reponses = {"/api/version": {"version": "0.9"}, "/api/tags": {"models": [{"size": 5}, {"size": 7}]},
                "/api/ps": {"models": [{"name": "qwen3:8b", "size": 100, "size_vram": 80}]}}
    monkeypatch.setattr(reseau, "_url_ollama", lambda: "http://pc")
    monkeypatch.setattr(mesures, "_json", lambda url: reponses[url[len("http://pc"):]])
    infos = {i["nom"]: i["valeur"] for i in mesures.infos("navi")}
    assert infos["Modèle chargé"] == "qwen3:8b" and infos["Part sur la carte graphique"] == "80 %" and infos["Place des modèles"] == 12


# --- Serveur -----------------------------------------------------------------------------------------------
def test_coeurs_et_disques(monkeypatch, tmp_path):
    stat, disques = tmp_path / "stat", tmp_path / "diskstats"
    monkeypatch.setattr(reseau, "STAT", str(stat))
    monkeypatch.setattr(mesures, "DISKSTATS", str(disques))
    stat.write_text("cpu 0 0 0 0 0 0 0 0\ncpu0 0 0 0 100 0 0 0 0\ncpu1 0 0 0 100 0 0 0 0\nintr 5\n")
    disques.write_text("8 0 sda 1 0 100 0 1 0 200 0 0 0 0\n8 1 sda1 1 0 100 0 1 0 200 0 0 0 0\n7 0 loop0 1 0 1 0 1 0 1 0 0 0 0\n")
    mesures._releve.update(quand=time.monotonic() - 10, coeurs=mesures._coeurs(), disques=mesures._disques())
    stat.write_text("cpu 0 0 0 0 0 0 0 0\ncpu0 50 0 0 150 0 0 0 0\ncpu1 0 0 0 200 0 0 0 0\n")
    disques.write_text("8 0 sda 1 0 2100 0 1 0 200 0 0 0 0\n")
    coeurs, debits = mesures.activite()
    assert coeurs == [50.0, 0.0] and set(debits) == {"sda"}
    assert 90_000 < debits["sda"][0] < 103_000 and debits["sda"][1] == 0


def test_detail_de_serveur(connecte):
    ecrire({"hub-app": conteneur(), "autre": conteneur()})
    d = connecte.get("/api/reseau/serveur/detail").json()
    assert d["coeurs"] and d["serveur"]["memoire"] and d["noyau"]
    assert {c["nom"]: c["service"] for c in d["conteneurs"]} == {"hub-app": "hub", "autre": None}


def test_courbes_de_serveur():
    premier = mesures.relever(None)
    assert not mesures._historique, "il faut deux mesures pour un point"
    time.sleep(0.05)
    mesures.relever(premier)
    assert len(mesures._historique) == 1 and 0 < mesures._historique[0][2] < 100
    assert mesures._historique.maxlen == 1440
