"""Lot 31 — arrivées et départs des appareils (presence.py), alerte « appareil inconnu »,
dernière sauvegarde et service externe sur l'écran, état de TrueNAS (truenas.py).

Aucun appel réel : la Freebox et TrueNAS sont simulés, le réseau reste bloqué par conftest.py.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

import alertes
import presence
import reseau
import truenas
from conftest import client_jeton, compter, executer
from test_14_reseau import BoxSimulee, hote

T0 = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
TEL = "aa:bb:cc:00:00:01"
PC = "aa:bb:cc:00:00:02"
INTRUS = "00:00:5e:00:53:02"


@pytest.fixture(autouse=True)
def propre(monkeypatch, tmp_path):
    monkeypatch.delenv("FREEBOX_APP_TOKEN", raising=False)
    for v in ("TRUENAS_API_KEY", "TRUENAS_CERT_SHA256", "TRUENAS_URL", "TRUENAS_USER"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(alertes, "SAUVEGARDE_DIR", str(tmp_path / "absent"))
    reseau.oublier_cache()
    truenas.oublier_cache()
    yield
    reseau.oublier_cache()
    truenas.oublier_cache()


def box(*actifs, inactifs=()):
    return [hote(m, f"nom-{m[-2:]}", actif=True, ip=f"192.168.1.{int(m[-2:], 16) + 10}") for m in actifs] + \
           [hote(m, f"nom-{m[-2:]}", actif=False) for m in inactifs]


def evts():
    return executer("SELECT mac, type, quand FROM reseau_evenement ORDER BY id")


# --- Arrivées et départs ------------------------------------------------------------------------
def test_premier_passage_sans_evenement():
    """Juste après le déploiement : état enregistré, aucune arrivée ni alerte d'un coup."""
    assert presence.suivre(box(TEL, INTRUS, inactifs=[PC]), T0) == []
    assert compter("reseau_presence") == 3 and compter("reseau_evenement") == 0
    assert presence.conditions_alertes() == []


def test_arrivee_puis_depart_apres_dix_minutes():
    presence.suivre(box(PC), T0)
    e = presence.suivre(box(PC, TEL), T0 + timedelta(minutes=1))
    assert [(x["mac"], x["type"]) for x in e] == [(TEL, "arrivee")]
    # Téléphone plus vu à partir de +2 min : pas de départ avant 10 min d'absence.
    presence.suivre(box(PC, TEL), T0 + timedelta(minutes=2))
    assert presence.suivre(box(PC, inactifs=[TEL]), T0 + timedelta(minutes=8)) == []
    assert presence.suivre(box(PC), T0 + timedelta(minutes=11)) == []           # disparu de la liste : pareil
    e = presence.suivre(box(PC), T0 + timedelta(minutes=12))
    assert [(x["mac"], x["type"]) for x in e] == [(TEL, "depart")]
    assert e[0]["quand"] == T0 + timedelta(minutes=2), "départ daté du dernier passage vu"
    assert evts() == [(TEL, "arrivee", T0 + timedelta(minutes=1)), (TEL, "depart", T0 + timedelta(minutes=2))]
    # Retour : nouvelle arrivée.
    e = presence.suivre(box(PC, TEL), T0 + timedelta(hours=2))
    assert [x["type"] for x in e] == ["arrivee"]


def test_wifi_en_veille_quelques_minutes_ne_compte_pas():
    presence.suivre(box(TEL), T0)
    presence.suivre(box(inactifs=[TEL]), T0 + timedelta(minutes=5))
    presence.suivre(box(TEL), T0 + timedelta(minutes=9))
    presence.suivre(box(inactifs=[TEL]), T0 + timedelta(minutes=15))
    assert compter("reseau_evenement") == 0


def test_appareil_jamais_connecte_note_sans_evenement():
    presence.suivre(box(PC), T0)
    assert presence.suivre(box(PC, inactifs=[TEL]), T0 + timedelta(minutes=1)) == []
    assert executer("SELECT actif FROM reseau_presence WHERE mac=%s", (TEL,)) == [(False,)]


def test_box_injoignable_aucun_depart(monkeypatch):
    presence.suivre(box(TEL), T0 - timedelta(hours=1))
    monkeypatch.setattr(reseau, "_client_box", lambda: BoxSimulee(erreur="box injoignable (timeout)"))
    assert presence.passage() == []
    assert compter("reseau_evenement") == 0
    assert executer("SELECT actif FROM reseau_presence") == [(True,)]


def test_sans_freebox_rien_ne_se_passe():
    assert presence.passage() == [] and compter("reseau_presence") == 0


def test_purge_apres_un_an():
    executer("INSERT INTO reseau_evenement (mac, type, quand) VALUES (%s,'arrivee', now() - interval '400 days'),"
             "(%s,'arrivee', now() - interval '10 days')", (TEL, TEL), lire=False)
    presence.purger()
    assert compter("reseau_evenement") == 1


# --- Alerte « appareil inconnu » ----------------------------------------------------------------
def _alertes_reseau():
    return executer("SELECT niveau, titre FROM alerte WHERE module='reseau' AND resolue_le IS NULL")


def test_inconnu_qui_arrive_alerte_puis_resolue_par_une_fiche(connecte, monkeypatch):
    executer("INSERT INTO appareil_reseau (mac, nom) VALUES (%s,'PC')", (PC,), lire=False)
    envois = []
    monkeypatch.setattr(alertes, "notifier", lambda *a, **k: (envois.append(a) or (True, "ok")))
    hotes = {"liste": box(PC)}
    monkeypatch.setattr(reseau, "_client_box", lambda: BoxSimulee(hotes["liste"]))
    presence.passage()                                   # premier passage : état initial
    hotes["liste"] = box(PC, INTRUS)
    e = presence.passage()                               # l'inconnu arrive
    assert [(x["mac"], x["type"], x["connu"]) for x in e] == [(INTRUS, "arrivee", False)]
    a = _alertes_reseau()
    assert len(a) == 1 and a[0][0] == "attention" and "nom-02" in a[0][1]
    assert len(envois) == 1, "notifiée une seule fois"
    # Un appareil connu qui arrive ne déclenche rien.
    hotes["liste"] = box(INTRUS)
    presence.suivre(hotes["liste"], datetime.now(timezone.utc) + timedelta(minutes=20))
    hotes["liste"] = box(PC, INTRUS)
    presence.passage()
    assert len(_alertes_reseau()) == 1
    # Tu lui donnes un nom : l'alerte se résout tout de suite.
    assert connecte.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "PC de Léa"}).status_code == 200
    assert _alertes_reseau() == []
    assert len(envois) == 1


def test_alerte_inconnu_resolue_quand_il_part():
    presence.suivre(box(PC), T0)
    presence.suivre(box(PC, INTRUS), T0 + timedelta(minutes=1))
    presence.juger(T0 + timedelta(minutes=1))
    assert len(presence.conditions_alertes()) == 1
    presence.suivre(box(PC), T0 + timedelta(minutes=30))
    assert presence.conditions_alertes() == []


def test_mac_aleatoire_signalee():
    assert presence.mac_aleatoire("02:00:5e:10:00:03") and not presence.mac_aleatoire("00:00:5e:00:53:02")
    m = "02:00:5e:10:00:03"
    presence.suivre(box(PC), T0)
    presence.suivre(box(PC, m), T0 + timedelta(minutes=1))
    presence.juger(T0 + timedelta(minutes=1))
    assert "aléatoire" in presence.conditions_alertes()[0]["detail"]


# --- Historique, « moi », écran -----------------------------------------------------------------
def test_historique_avec_le_nom_de_la_fiche(connecte):
    maintenant = datetime.now(timezone.utc)
    presence.suivre(box(PC), maintenant - timedelta(hours=1))
    presence.suivre(box(PC, TEL), maintenant - timedelta(minutes=50))
    connecte.put(f"/api/reseau/appareils/{TEL}", json={"nom": "Mon-telephone", "moi": True})
    h = connecte.get("/api/reseau/historique").json()
    assert [(x["nom"], x["type"], x["moi"]) for x in h["evenements"]] == [("Mon-telephone", "arrivee", True)]
    assert h["depart_apres_min"] == 10
    assert connecte.get(f"/api/reseau/historique?mac={PC}").json()["evenements"] == []
    assert connecte.get("/api/reseau/historique?mac=nimporte").status_code == 400
    p = connecte.get("/api/reseau/presence").json()
    assert p["configure"] and p["present"] is True and p["nom"] == "Mon-telephone"


def test_case_moi_gardee_si_absente_de_la_demande(connecte):
    connecte.put(f"/api/reseau/appareils/{TEL}", json={"nom": "Tel", "moi": True})
    connecte.put(f"/api/reseau/appareils/{TEL}", json={"nom": "Téléphone"})
    assert executer("SELECT nom, moi FROM appareil_reseau") == [("Téléphone", True)]
    assert connecte.put(f"/api/reseau/appareils/{TEL}", json={"nom": "x", "moi": "oui"}).status_code == 400
    connecte.put(f"/api/reseau/appareils/{TEL}", json={"nom": "Tel", "moi": False})
    assert executer("SELECT moi FROM appareil_reseau") == [(False,)]
    assert connecte.get("/api/reseau/presence").json()["configure"] is False


def test_kiosque_lit_l_historique(jeton):
    texte, _ = jeton("kiosque")
    k = client_jeton(texte)
    assert k.get("/api/reseau/historique").status_code == 200
    assert k.get("/api/reseau/presence").status_code == 200


def test_etat_ecran_avec_sauvegarde_service_externe_et_historique(connecte, monkeypatch, tmp_path):
    monkeypatch.setattr(alertes, "SAUVEGARDE_DIR", str(tmp_path))
    fin = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    (tmp_path / "derniere-reussie.json").write_text(json.dumps({"fin": fin}))
    (tmp_path / "derniere-tentative.json").write_text(json.dumps({"statut": "ok", "debut": fin}))
    maintenant = datetime.now(timezone.utc)
    presence.suivre(box(PC), maintenant - timedelta(minutes=30))
    presence.suivre(box(PC, TEL), maintenant - timedelta(minutes=20))
    monkeypatch.setattr(reseau, "_client_box", lambda: BoxSimulee(box(PC, TEL)))
    e = connecte.get("/api/reseau/etat?frais=1").json()
    assert e["sauvegarde"]["suivi"] and e["sauvegarde"]["derniere_reussie"] == fin and e["sauvegarde"]["probleme"] is None
    assert 4.9 <= e["sauvegarde"]["age_h"] <= 5.1
    assert "monbot" in {s["id"] for s in e["services"]}
    assert [x["mac"] for x in e["historique"]] == [TEL]
    tel = [a for a in e["appareils"] if a["mac"] == TEL][0]
    assert tel["connecte_depuis"] is not None
    assert e["stockage"]["configure"] is False
    assert e["moi"]["configure"] is False


def test_etat_ecran_sauvegarde_pas_suivie(connecte):
    assert connecte.get("/api/reseau/etat?frais=1").json()["sauvegarde"] == {"suivi": False}


# --- TrueNAS --------------------------------------------------------------------------------------
POOL = {
    "name": "DATA", "status": "ONLINE", "healthy": True, "warning": False,
    "size": 4_000_000_000_000, "allocated": 1_000_000_000_000, "free": 3_000_000_000_000,
    "scan": {"function": "SCRUB", "state": "FINISHED", "end_time": {"$date": 1764000000000}, "errors": 0},
    "topology": {"data": [{"type": "MIRROR", "status": "ONLINE", "children": [
        {"type": "DISK", "disk": "sda", "status": "ONLINE", "stats": {"read_errors": 0, "write_errors": 0, "checksum_errors": 0}},
        {"type": "DISK", "disk": "sdb", "status": "ONLINE", "stats": {"read_errors": 1, "write_errors": 0, "checksum_errors": 2}},
    ]}], "log": [], "cache": [], "spare": [], "special": [], "dedup": []},
}
DISQUES = [{"name": "sdb", "model": "WDC MODELE-4T ", "size": 4_000_000_000_000, "type": "HDD"},
           {"name": "sda", "model": "WDC MODELE-4T", "size": 4_000_000_000_000, "type": "HDD"},
           {"name": "nvme0n1", "model": "Samsung 980", "size": 500_000_000_000, "type": "SSD"}]


class TrueNASSimule:
    def __init__(self, pool=POOL, temps=None, erreur_temp=False):
        self.pool, self.temps, self.erreur_temp = pool, temps or {"sda": 38, "sdb": 41.4, "nvme0n1": 45}, erreur_temp
        self.appels, self.ferme = [], False

    def appel(self, methode, *params):
        self.appels.append(methode)
        if methode == "system.info":
            return {"version": "26.04.0-MASTER"}
        if methode == "pool.query":
            return [self.pool]
        if methode == "disk.query":
            return DISQUES
        if methode == "disk.temperatures":
            if self.erreur_temp:
                raise truenas.TrueNASErreur("disk.temperatures : refusé")
            return self.temps
        if methode == "alert.list":
            return [{"level": "WARNING", "formatted": "Mise à jour disponible", "dismissed": False},
                    {"level": "INFO", "formatted": "x", "dismissed": True}]
        raise AssertionError(methode)

    def fermer(self):
        self.ferme = True


def configurer(monkeypatch, simule=None):
    monkeypatch.setenv("TRUENAS_API_KEY", "cle-de-test")
    monkeypatch.setenv("TRUENAS_CERT_SHA256", "AB:" * 31 + "AB")
    simule = simule or TrueNASSimule()
    vus = []
    monkeypatch.setattr(truenas, "ouvrir", lambda cfg: (vus.append(cfg) or simule))
    return simule, vus


def test_truenas_pas_configure_rien_ne_sort():
    e = truenas.lire()
    assert e["configure"] is False and e["ok"] is None and e["pools"] == []
    assert truenas.conditions_alertes() == []


def test_truenas_sans_empreinte_la_cle_n_est_pas_envoyee(monkeypatch):
    monkeypatch.setenv("TRUENAS_API_KEY", "cle-de-test")
    monkeypatch.setattr(truenas, "ouvrir", lambda cfg: pytest.fail("connexion tentée sans empreinte"))
    e = truenas.lire()
    assert e["ok"] is False and "empreinte" in e["erreur"]


def test_truenas_lecture_complete(monkeypatch):
    simule, vus = configurer(monkeypatch)
    e = truenas.lire()
    assert e["ok"] and e["version"] == "26.04.0-MASTER" and simule.ferme
    assert vus[0]["empreinte"] == "ab" * 32 and vus[0]["utilisateur"] == "hub-lecture"
    assert vus[0]["url"] == "wss://192.168.1.10:444/api/current"
    p = e["pools"][0]
    assert p["nom"] == "DATA" and p["sain"] and p["erreurs_disques"] == 3
    assert p["scrub"]["etat"] == "FINISHED" and p["scrub"]["fin"].startswith("2025-11-24")
    d = {x["nom"]: x for x in e["disques"]}
    assert list(d) == ["nvme0n1", "sda", "sdb"]
    assert d["sdb"]["temperature"] == 41 and d["sdb"]["pool"] == "DATA" and d["sdb"]["erreurs"] == 3
    assert d["sdb"]["modele"] == "WDC MODELE-4T" and d["nvme0n1"]["pool"] is None
    assert e["alertes"]["total"] == 1 and e["alertes"]["graves"] == ["Mise à jour disponible"]


def test_truenas_temperatures_absentes_sans_erreur(monkeypatch):
    configurer(monkeypatch, TrueNASSimule(erreur_temp=True))
    e = truenas.lire()
    assert e["ok"] and all(x["temperature"] is None for x in e["disques"])


def test_truenas_temperatures_au_format_detaille():
    d = truenas.disques(DISQUES, {"sda": {"temperature": 36}, "sdb": None}, [])
    assert {x["nom"]: x["temperature"] for x in d} == {"nvme0n1": None, "sda": 36, "sdb": None}


def test_truenas_partition_rattachee_au_disque():
    pool = dict(POOL, topology={"data": [{"type": "DISK", "disk": "nvme0n1p2", "status": "ONLINE", "stats": {}}]})
    d = {x["nom"]: x for x in truenas.disques(DISQUES, {}, truenas.pools([pool]))}
    assert d["nvme0n1"]["pool"] == "DATA" and d["sda"]["pool"] is None


def test_truenas_injoignable(monkeypatch):
    configurer(monkeypatch)
    def refus(cfg):
        raise truenas.TrueNASErreur("TrueNAS injoignable (TimeoutError)")
    monkeypatch.setattr(truenas, "ouvrir", refus)
    e = truenas.lire()
    assert e["ok"] is False and "injoignable" in e["erreur"]
    assert [a["niveau"] for a in truenas.conditions_alertes()] == ["info"]


def test_truenas_garde_en_cache(monkeypatch):
    simule, vus = configurer(monkeypatch)
    truenas.etat()
    truenas.etat()
    assert len(vus) == 1
    truenas.etat(frais=True)
    assert len(vus) == 2


def test_truenas_alertes_pool_degrade_et_disque_chaud(monkeypatch):
    configurer(monkeypatch, TrueNASSimule(pool=dict(POOL, status="DEGRADED", healthy=False), temps={"sda": 57}))
    a = {x["cle"]: x["niveau"] for x in truenas.conditions_alertes()}
    assert a == {"truenas:pool:DATA:DEGRADED": "urgent", "truenas:temp:sda": "attention"}


def test_truenas_erreurs_disque_attention(monkeypatch):
    configurer(monkeypatch)
    assert [(x["niveau"], x["cle"]) for x in truenas.conditions_alertes()] == [("attention", "truenas:erreurs:DATA:3")]


def test_truenas_refuse_une_adresse_non_chiffree():
    with pytest.raises(truenas.TrueNASErreur, match="wss"):
        truenas.Session("ws://192.168.1.10/api/current", "ab" * 32)


class FausseSocket:
    def __init__(self, der):
        self.der = der

    def getpeercert(self, binary_form=False):
        return self.der


class FauxWebsocket:
    def __init__(self, der, reponses=()):
        self.socket = FausseSocket(der)
        self.envoye, self.reponses, self.ferme = [], list(reponses), False

    def __enter__(self):
        return self

    def send(self, texte):
        self.envoye.append(json.loads(texte))

    def recv(self, timeout=None):
        return self.reponses.pop(0)

    def close(self):
        self.ferme = True


def _connexion_simulee(monkeypatch, ws):
    import websockets.sync.client as client
    monkeypatch.setattr(client, "connect", lambda url, **k: ws)


def test_truenas_certificat_inattendu_cle_jamais_envoyee(monkeypatch):
    ws = FauxWebsocket(b"certificat-pirate")
    _connexion_simulee(monkeypatch, ws)
    cfg = {"url": "wss://192.168.1.10/api/current", "empreinte": hashlib.sha256(b"vrai-certificat").hexdigest(),
           "utilisateur": "hub-lecture", "cle": "cle-secrete"}
    with pytest.raises(truenas.TrueNASErreur, match="certificat"):
        truenas.ouvrir(cfg)
    assert ws.envoye == [] and ws.ferme


def test_truenas_certificat_attendu_connexion_et_lecture(monkeypatch):
    ws = FauxWebsocket(b"vrai-certificat", [
        json.dumps({"jsonrpc": "2.0", "method": "collection_update", "params": {}}),     # notification ignorée
        json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"response_type": "SUCCESS"}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "error": {"message": "Not authorized", "data": {"reason": "refusé"}}}),
    ])
    _connexion_simulee(monkeypatch, ws)
    cfg = {"url": "wss://192.168.1.10/api/current", "empreinte": hashlib.sha256(b"vrai-certificat").hexdigest(),
           "utilisateur": "hub-lecture", "cle": "cle-secrete"}
    s = truenas.ouvrir(cfg)
    assert ws.envoye[0]["method"] == "auth.login_ex"
    assert ws.envoye[0]["params"] == [{"mechanism": "API_KEY_PLAIN", "username": "hub-lecture", "api_key": "cle-secrete"}]
    with pytest.raises(truenas.TrueNASErreur, match="refusé"):
        s.appel("pool.query")


def test_truenas_cle_refusee(monkeypatch):
    ws = FauxWebsocket(b"c", [json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"response_type": "AUTH_ERR"}})])
    _connexion_simulee(monkeypatch, ws)
    cfg = {"url": "wss://h/api/current", "empreinte": hashlib.sha256(b"c").hexdigest(), "utilisateur": "u", "cle": "k"}
    with pytest.raises(truenas.TrueNASErreur, match="clé refusée"):
        truenas.ouvrir(cfg)
    assert ws.ferme


def test_ecran_avec_truenas(connecte, monkeypatch):
    configurer(monkeypatch)
    e = connecte.get("/api/reseau/etat?frais=1").json()
    assert e["stockage"]["ok"] and e["stockage"]["pools"][0]["nom"] == "DATA"
    assert "cle-de-test" not in json.dumps(e), "la clé ne sort jamais vers l'écran"


# --- Mémoire du serveur sans le cache ZFS ----------------------------------------------------------
def test_cache_zfs_lu_dans_arcstats(tmp_path):
    f = tmp_path / "arcstats"
    f.write_text("13 1 0x01 123 33456 1234 5678\nname                            type data\nhits                            4    1000\n"
                 "size                            4    12884901888\nc_max                           4    16000000000\n")
    assert reseau.cache_zfs(str(f)) == 12884901888
    assert reseau.cache_zfs(str(tmp_path / "absent")) is None


def test_memoire_avec_cache_zfs(monkeypatch):
    monkeypatch.setattr(reseau, "cache_zfs", lambda chemin=None: 8_000_000_000)
    assert reseau.serveur()["memoire"]["cache_zfs_o"] == 8_000_000_000
    monkeypatch.setattr(reseau, "cache_zfs", lambda chemin=None: None)
    assert "cache_zfs_o" not in reseau.serveur()["memoire"]
