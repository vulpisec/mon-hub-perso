"""Lot 54 — réglages de la Freebox sur la tablette : tout se lit avec le jeton kiosque, chaque
modification demande le code de la tablette (lot 59). Box simulée, aucun appel réel.
"""
import socket
import threading

import pytest

import acces
import auth
import freebox
import freebox_reglages as fr
import reseau
from conftest import CODE, MDP, choisir_code, client_jeton, compter, executer, lignes_journal
from test_14_reseau import hote

PC, TEL, SERVEUR = "00:00:5e:00:53:02", "00:00:5e:00:53:01", "aa:bb:cc:00:00:01"
IP_PC = f"/api/reseau/freebox/ip/{PC}"
DNS = "/api/reseau/freebox/dns"


class Box:
    """Freebox simulée : garde ses réglages et note les écritures."""

    def __init__(self):
        self.dns = ["192.168.1.254", "", "", "", ""]
        self.baux = {TEL: "192.168.1.40"}
        self.dynamiques = []
        self.ecrits = []
        self.pannes = {}
        self.droit = True

    def lire(self, chemin):
        if chemin in self.pannes:
            raise self.pannes[chemin]
        return {
            "dhcp/config/": {"enabled": True, "gateway": "192.168.1.254", "netmask": "255.255.255.0",
                             "ip_range_start": "192.168.1.1", "ip_range_end": "192.168.1.100", "dns": list(self.dns)},
            "dhcp/static_lease/": [{"id": m.upper(), "mac": m.upper(), "ip": ip, "comment": ""} for m, ip in self.baux.items()],
            "dhcp/dynamic_lease/": self.dynamiques,
            "lan/browser/pub/": [hote(PC, "PC", ip="192.168.1.45"), hote(TEL, "Tel", ip="192.168.1.40"),
                                 hote(SERVEUR, "Serveur", ip="192.168.1.10")],
            "vpn/": [{"name": "openvpn_routed", "type": "openvpn", "state": "started", "connection_count": 1},
                     {"name": "nouveau", "state": "stopped"}],
            "vpn/connection/": [{"user": "utilisateur", "authenticated": True, "src_ip": "203.0.113.9"}],
            "vpn_client/status": {"enabled": False, "state": "down"},
        }[chemin]

    def peut_modifier(self):
        return self.droit

    def ecrire(self, methode, chemin, corps=None):
        if "ecrire" in self.pannes:
            raise self.pannes["ecrire"]
        self.ecrits.append((methode, chemin, corps))
        if chemin == "dhcp/config/":
            self.dns = corps["dns"]


@pytest.fixture(autouse=True)
def box(monkeypatch):
    b = Box()
    monkeypatch.setattr(reseau, "_client_box", lambda: b)
    monkeypatch.setattr(fr, "dns_repond", lambda s: s != "192.0.2.1")
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    fr.oublier_cache()
    reseau.oublier_cache()
    yield b
    fr.oublier_cache()
    reseau.oublier_cache()


@pytest.fixture
def kiosque(jeton, mdp):
    choisir_code()
    return client_jeton(jeton("kiosque", nom="Écran")[0])


# --- Lecture ------------------------------------------------------------------------------------
def test_lecture_libre_pour_la_tablette_seulement(client, kiosque):
    assert client.get("/api/reseau/freebox").status_code == 401
    d = kiosque.get("/api/reseau/freebox").json()
    assert d["dns"] == ["192.168.1.254"] and d["modifiable"] is True and d["erreurs"] == []
    assert {a["mac"]: (a["ip"], a["fixe"]) for a in d["appareils"]} == {
        PC: ("192.168.1.45", None), TEL: ("192.168.1.40", "192.168.1.40"), SERVEUR: ("192.168.1.10", None)}
    assert [(v["nom"], v["etat"]) for v in d["vpn_serveurs"]] == [("OpenVPN", "started"), ("nouveau", "stopped")]
    assert d["vpn_connexions"] == ["utilisateur"] and "203.0.113.9" not in str(d)


def test_vpn_illisible_ne_cache_pas_le_reste(kiosque, box):
    """L'API VPN de Free est annoncée comme instable : elle peut disparaître à une mise à jour."""
    for chemin in ("vpn/", "vpn/connection/", "vpn_client/status"):
        box.pannes[chemin] = freebox.FreeboxErreur("noent : absent", "noent")
    d = kiosque.get("/api/reseau/freebox").json()
    assert d["dns"] and d["appareils"] and d["vpn_serveurs"] is None and len(d["erreurs"]) == 3


def test_baux_de_forme_inattendue_jamais_comptes_zero(kiosque, box, monkeypatch):
    """Lot 57 : « 0 fixe » ne s'affiche que si la box dit vraiment qu'il n'y a aucune réservation."""
    lire = box.lire
    reponse = {"leases": []}
    monkeypatch.setattr(box, "lire", lambda c: reponse if c == "dhcp/static_lease/" else lire(c))
    d = kiosque.get("/api/reseau/freebox").json()
    assert d["appareils"] is None and "adresses fixes : réponse inattendue de la box" in d["erreurs"]
    reponse = None                                            # aucun bail : la box n'envoie pas de liste
    fr.oublier_cache()
    d = kiosque.get("/api/reseau/freebox").json()
    assert d["erreurs"] == [] and all(a["fixe"] is None for a in d["appareils"])


def test_baux_illisibles_rien_n_est_dit_automatique(kiosque, box):
    box.pannes["dhcp/static_lease/"] = freebox.FreeboxErreur("internal_error : x", "internal_error")
    assert kiosque.get("/api/reseau/freebox").json()["appareils"] is None


def test_adresse_reservee_a_un_appareil_oublie_par_la_box(kiosque, box):
    box.baux["02:00:00:00:00:09"] = "192.168.1.77"
    a = [x for x in kiosque.get("/api/reseau/freebox").json()["appareils"] if x["mac"] == "02:00:00:00:00:09"][0]
    assert a["fixe"] == "192.168.1.77" and a["aleatoire"] is True


# --- Code de la tablette ------------------------------------------------------------------------
@pytest.mark.parametrize("corps", [{}, {"code": "000000"}, {"code": None}, {"code": ["x"]}, {"code": MDP}, {"mot_de_passe": MDP}])
def test_rien_ne_change_sans_le_bon_code(kiosque, box, corps):
    """Lot 59 : le mot de passe du hub ne sert plus ici, il n'a donc plus à être tapé sur la tablette."""
    assert kiosque.put(IP_PC, json={"ip": "192.168.1.50", **corps}).status_code == 401
    assert kiosque.put(DNS, json={"serveurs": ["9.9.9.9"], **corps}).status_code == 401
    assert box.ecrits == []


def test_code_demande_aussi_avec_une_session(connecte, mdp, box):
    choisir_code()
    assert connecte.put(IP_PC, json={"ip": "192.168.1.50"}).status_code == 401
    assert connecte.put(IP_PC, json={"ip": "192.168.1.50", "code": CODE}).status_code == 200


def test_sans_code_choisi_l_ecran_dit_ou_le_choisir(jeton, mdp, box):
    r = client_jeton(jeton("kiosque")[0]).put(DNS, json={"serveurs": ["9.9.9.9"], "code": CODE})
    assert r.status_code == 409 and "Réglages, page Accès" in r.json()["detail"] and box.ecrits == []


def test_essais_du_code_limites_sans_bloquer_la_connexion(kiosque, client, box):
    for _ in range(auth.ESSAIS_MAX_IP):
        assert kiosque.put(DNS, json={"serveurs": ["9.9.9.9"], "code": "000000"}).status_code == 401
    assert kiosque.put(DNS, json={"serveurs": ["9.9.9.9"], "code": CODE}).status_code == 429
    assert client.post("/api/auth/login", json={"mot_de_passe": MDP}).status_code == 200
    assert box.ecrits == []


def test_le_code_n_ouvre_aucun_acces_durable(kiosque, box):
    r = kiosque.put(IP_PC, json={"ip": "192.168.1.50", "code": CODE})
    assert r.status_code == 200 and "set-cookie" not in r.headers and CODE not in r.text
    assert compter("session") == 1, "seulement la session de la fabrique de jetons des tests"
    assert kiosque.put(IP_PC, json={"ip": "192.168.1.51"}).status_code == 401, "redemandé à chaque fois"
    assert kiosque.get("/api/objets").status_code == 403
    assert ("jeton:Écran", "PUT", IP_PC, 200) in lignes_journal("jeton:Écran")
    assert CODE not in str(lignes_journal())


@pytest.mark.parametrize("droits", ["lecture", "proposition", "ecriture", "navi"])
def test_aucun_autre_jeton_ne_modifie(jeton, mdp, box, droits):
    r = client_jeton(jeton(droits)[0]).put(IP_PC, json={"ip": "192.168.1.50", "code": CODE})
    assert r.status_code == 403 and box.ecrits == []
    assert compter("proposition") == 0, "une proposition garderait le mot de passe en base"


def test_le_kiosque_n_a_pas_d_autre_methode():
    k = {"id": 1, "nom": "k", "droits": "kiosque"}
    assert acces.jeton_autorise(k, "PUT", DNS)[0] == "ok"
    assert acces.jeton_autorise(k, "POST", DNS)[0] == acces.jeton_autorise(k, "DELETE", IP_PC)[0] == "refus"


# --- Adresse IP fixe ----------------------------------------------------------------------------
def changer(k, mac, ip):
    return k.put(f"/api/reseau/freebox/ip/{mac}", json={"ip": ip, "code": CODE})


def test_fixer_changer_puis_liberer_une_adresse(kiosque, box):
    assert "prochaine connexion" in changer(kiosque, PC, " 192.168.1.50 ").json()["message"]
    assert "gardera" in changer(kiosque, PC, "192.168.1.45").json()["message"]
    changer(kiosque, TEL, "192.168.1.41")
    changer(kiosque, TEL, None)
    assert changer(kiosque, PC, None).status_code == 200, "déjà automatique : rien à écrire"
    bail = f"dhcp/static_lease/{TEL.upper()}"
    assert box.ecrits == [("POST", "dhcp/static_lease/", {"mac": PC, "ip": "192.168.1.50"}),
                          ("POST", "dhcp/static_lease/", {"mac": PC, "ip": "192.168.1.45"}),
                          ("PUT", bail, {"ip": "192.168.1.41"}), ("DELETE", bail, None)]


@pytest.mark.parametrize("ip, motif", [
    ("192.168.1", "quatre nombres"), ("192.168.1.300", "quatre nombres"), (50, "quatre nombres"),
    ("10.0.0.5", "réseau de la maison"), ("192.168.1.0", "réseau de la maison"), ("192.168.1.255", "réseau de la maison"),
    ("192.168.1.254", "box"), ("192.168.1.10", "serveur"),
    ("192.168.1.40", "déjà réservée"), ("192.168.1.99", "encore prêtée"),
])
def test_adresse_refusee(kiosque, box, ip, motif):
    box.dynamiques = [{"mac": "02:00:00:00:00:07", "hostname": "invite", "ip": "192.168.1.99", "lease_remaining": 3600}]
    r = changer(kiosque, PC, ip)
    assert r.status_code == 400 and motif in r.json()["detail"], r.text
    assert box.ecrits == []


def test_adresse_deja_utilisee_par_un_appareil_connecte(kiosque, box):
    r = changer(kiosque, TEL, "192.168.1.45")
    assert r.status_code == 400 and "utilisée en ce moment" in r.json()["detail"]
    assert box.ecrits == []


def test_l_adresse_de_serveur_ne_se_change_pas(kiosque, box):
    assert changer(kiosque, SERVEUR, "192.168.1.60").status_code == 400
    assert box.ecrits == []


# --- DNS ----------------------------------------------------------------------------------------
def dns(k, *serveurs):
    return k.put(DNS, json={"serveurs": list(serveurs), "code": CODE})


def test_changer_le_dns(kiosque, box):
    r = dns(kiosque, "9.9.9.9", "", "9.9.9.9", "149.112.112.112")
    assert r.status_code == 200 and r.json()["avant"] == ["192.168.1.254"]
    assert box.ecrits == [("PUT", "dhcp/config/", {"dns": ["9.9.9.9", "149.112.112.112", "", "", ""]})]
    assert kiosque.get("/api/reseau/freebox").json()["dns"] == ["9.9.9.9", "149.112.112.112"]


@pytest.mark.parametrize("serveurs", [[], ["", ""], ["dns.google"], ["127.0.0.1"], ["0.0.0.0"], ["224.0.0.1"], ["9.9.9.9"] * 6])
def test_dns_invalide(kiosque, box, serveurs):
    assert dns(kiosque, *serveurs).status_code == 400
    assert box.ecrits == []


def test_un_dns_qui_ne_repond_pas_n_est_jamais_pose(kiosque, box):
    """Un mauvais DNS couperait Internet dans toute la maison."""
    r = dns(kiosque, "9.9.9.9", "192.0.2.1")
    assert r.status_code == 400 and "192.0.2.1 ne répond pas" in r.json()["detail"]
    assert box.ecrits == []


@pytest.mark.parametrize("drapeaux, reponses, attendu", [(b"\x81\x80", b"\0\1", True), (b"\x81\x83", b"\0\0", False),
                                                          (b"\x81\x80", b"\0\0", False), (b"\x01\x00", b"\0\1", False)])
def test_question_dns(monkeypatch, drapeaux, reponses, attendu):
    monkeypatch.undo()
    monkeypatch.setattr(fr, "DNS_DELAI_S", 0.5)
    recues = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        s.settimeout(3)

        def serveur():
            for _ in range(2):
                try:
                    q, client = s.recvfrom(512)
                except OSError:
                    return
                recues.append(q)
                s.sendto(q[:2] + drapeaux + q[4:6] + reponses + q[8:], client)
                if attendu:
                    return
        fil = threading.Thread(target=serveur)
        fil.start()
        assert fr.dns_repond("127.0.0.1", s.getsockname()[1]) is attendu
        fil.join()
    assert recues[0][12:] == b"\4free\2fr\0\0\1\0\1"


# --- Droit de modifier, et écritures permises ---------------------------------------------------
def test_droit_manquant_explique_ou_le_donner(kiosque, box):
    box.droit = False
    assert kiosque.get("/api/reseau/freebox").json()["modifiable"] is False
    box.pannes["ecrire"] = freebox.FreeboxErreur("insufficient_rights : non", "insufficient_rights")
    r = changer(kiosque, PC, "192.168.1.50")
    assert r.status_code == 409 and "Gestion des accès" in r.json()["detail"]


def test_box_muette_pendant_l_ecriture(kiosque, box):
    box.pannes["ecrire"] = freebox.FreeboxErreur("box injoignable (timed out)")
    r = changer(kiosque, PC, "192.168.1.50")
    assert r.status_code == 502 and "Vérifie sur l'écran" in r.json()["detail"]


def test_client_freebox_n_ecrit_que_ce_qui_est_prevu(monkeypatch):
    monkeypatch.setattr(freebox, "_appel", lambda *a, **k: pytest.fail("rien ne doit partir vers la box"))
    fb = freebox.Freebox("secret", "http://box")
    for methode, chemin, corps in [("PUT", "dhcp/config/", {"enabled": False}), ("PUT", "wifi/config/", {}),
                                   ("DELETE", "dhcp/static_lease/", None), ("PUT", "vpn/pptp/config/", {"enabled": True}),
                                   ("PUT", "dhcp/static_lease/../config/", {"ip": "x"}), ("POST", "system/reboot/", None)]:
        with pytest.raises(ValueError):
            fb.ecrire(methode, chemin, corps)


def test_droit_donne_pendant_que_le_hub_tourne(monkeypatch):
    """Droit ajouté dans Freebox OS : l'ancienne session ne l'a pas, le hub en rouvre une."""
    sessions, ecrits = [], []

    def appel(url, methode="GET", corps=None, entetes=None):
        if url.endswith("/api_version"):
            return {"api_version": "8.0"}
        if url.endswith("/login/"):
            return {"success": True, "result": {"challenge": "c"}}
        if url.endswith("/login/session/"):
            sessions.append(1)
            return {"success": True, "result": {"session_token": f"S{len(sessions)}", "permissions": {"settings": len(sessions) > 1}}}
        if entetes["X-Fbx-App-Auth"] == "S1":
            return {"success": False, "error_code": "insufficient_rights", "msg": "non"}
        ecrits.append((methode, corps))
        return {"success": True, "result": {}}
    monkeypatch.setattr(freebox, "_appel", appel)
    fb = freebox.Freebox("t", "http://box")
    assert fb.peut_modifier() is False and fb.peut_modifier() is False and len(sessions) == 1
    fb.ecrire("PUT", "dhcp/config/", {"dns": ["9.9.9.9"]})
    assert fb.peut_modifier() is True and len(sessions) == 2 and ecrits == [("PUT", {"dns": ["9.9.9.9"]})]


# --- La page ------------------------------------------------------------------------------------
def test_l_ecran_ne_garde_jamais_le_code():
    import os
    with open(os.path.join(os.environ.get("HUB_APP_DIR", "/app"), "static", "tablette", "tablette.js"), encoding="utf-8") as f:
        js = f.read()
    assert js.count('$("reglage-code").value') == js.count('$("reglage-code").value = ""') + 1, "lu une fois, pour l'envoi"
    fermer = js[js.index("function fermerReglage()"):js.index("function ouvrirIp(")]
    assert '$("reglage-code").value = ""' in fermer
    assert "if (reglage && performance.now() - toucheLe > RETOUR_ACCUEIL_MS) fermerReglage();" in js
    assert js.count("localStorage.setItem(") == 1, "seul le jeton kiosque est gardé"
