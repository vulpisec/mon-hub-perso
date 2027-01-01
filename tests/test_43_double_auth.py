"""Lot 69 — une connexion se valide sur le téléphone, la tablette ou avec un code papier. Aucun appel réel."""
import base64
import subprocess
import sys
import threading

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import alertes
import auth
import double_auth
import notifications
from conftest import APP_DIR, CODE, MDP, choisir_code, client_jeton, compter, executer, lignes_journal, nouveau_client

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
APPLI = "Mozilla/5.0 (Linux; Android 16; SM-TEST01 Build/BP2A.250605; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/143.0 Mobile Safari/537.36"


@pytest.fixture(autouse=True)
def sans_attente(monkeypatch):
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)


@pytest.fixture
def envois(monkeypatch):
    liste = []
    monkeypatch.setattr(alertes, "notifier", lambda titre, texte, niveau="attention", **k: (liste.append((titre, texte, k.get("tags"))) or (True, "ok")))
    return liste


class Telephone:
    """L'appli : une clé P-256 et le jeton « notifications »."""

    def __init__(self, jeton):
        self.c, self.cle, self.id = client_jeton(jeton), ec.generate_private_key(ec.SECP256R1()), None

    def publique(self):
        return base64.b64encode(self.cle.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).decode()

    def signer(self, texte):
        return base64.b64encode(self.cle.sign(texte.encode(), ec.ECDSA(hashes.SHA256()))).decode()

    def relier(self, code, nom="Mon téléphone"):
        r = self.c.post("/api/connexions/telephone", json={"code": code, "nom": nom, "cle": self.publique(),
                                                           "signature": self.signer("hub-telephone-v1\n" + code)})
        if r.status_code == 200:
            self.id = r.json()["id"]
        return r

    def preuve(self, did, numero):
        return {"telephone": self.id, "numero": numero, "signature": self.signer(f"hub-connexion-v1\n{did}\n{numero}")}

    def valider(self, did, numero, **autre):
        return self.c.post(f"/api/connexions/demandes/{did}/valider", json={**self.preuve(did, numero), **autre})


def navigateur(ip="10.0.0.1", ua=CHROME):
    return nouveau_client(**{"User-Agent": ua, "X-Forwarded-For": ip})


def demander(c, **corps):
    r = c.post("/api/auth/login", json={"mot_de_passe": MDP, **corps})
    assert r.status_code == 202 and auth.AUTH_COOKIE not in r.cookies, r.text
    return r.json()


def ouvert(c):
    return c.get("/api/objets").status_code == 200


def etat(c):
    return c.post("/api/auth/attente").json()["etat"]


def nouveau_jeton(p, droits):
    """La fixture « jeton » a sa propre session, fermée quand la protection s'allume."""
    return p.moi.post("/api/jetons", json={"nom": "Autre " + droits, "droits": droits}).json()["jeton"]


@pytest.fixture
def pret(mdp, jeton, connecte, envois):
    """Les trois moyens essayés comme dans les Réglages, puis la protection allumée."""
    class P:
        pass
    p = P()
    choisir_code()
    p.moi, p.envois = connecte, envois
    p.jeton_tel = jeton("notifications", "Notifications : Mon téléphone")[0]
    p.tel, p.tab = Telephone(p.jeton_tel), client_jeton(jeton("kiosque", "Écran")[0])
    code = connecte.post("/api/auth/double/lien", json={"mot_de_passe": MDP}).json()["code"]
    assert p.tel.relier(code).status_code == 200
    e = connecte.post("/api/auth/double/essai").json()
    assert p.tel.valider(e["id"], e["numero"]).status_code == 200
    assert connecte.get("/api/auth/double/essai/" + e["id"]).json() == {"etat": "validee", "par": "telephone"}
    e = connecte.post("/api/auth/double/essai").json()
    assert p.tab.put("/api/reseau/connexions/" + e["id"], json={"accepter": True, "code": CODE}).status_code == 200
    p.papier = connecte.post("/api/auth/double/codes", json={"mot_de_passe": MDP}).json()["codes"]
    assert connecte.post("/api/auth/double/essai-papier", json={"code": p.papier[0].lower()}).status_code == 200
    r = connecte.post("/api/auth/double/activer", json={"mot_de_passe": MDP})
    assert r.status_code == 200, r.text
    envois.clear()
    return p


# --- Éteinte ----------------------------------------------------------------------------------------
def test_eteinte_rien_ne_change(mdp):
    c = navigateur()
    assert c.post("/api/auth/login", json={"mot_de_passe": MDP}).status_code == 200 and ouvert(c)
    assert compter("connexion_demande") == 0


def test_ordinateur_de_passage(mdp):
    c = navigateur()
    r = c.post("/api/auth/login", json={"mot_de_passe": MDP, "passage": True})
    assert "max-age" not in r.headers["set-cookie"].lower(), "oublié en fermant le navigateur"
    assert executer("SELECT passage, expire < now() + interval '4 hours 1 minute' FROM session") == [(True, True)]
    assert ouvert(c) and c.get("/api/auth/connexions").json()["sessions"][0]["passage"] is True


def test_ne_s_allume_pas_sans_les_trois_essais(mdp, connecte, jeton, envois):
    r = connecte.post("/api/auth/double/activer", json={"mot_de_passe": MDP})
    assert r.status_code == 409 and all(m in r.json()["detail"] for m in ("téléphone", "tablette", "papier"))
    assert not double_auth.active()


def test_un_moyen_perdu_avant_l_allumage_bloque_l_allumage(pret):
    pret.moi.post("/api/auth/double/eteindre", json={"mot_de_passe": MDP})
    pret.moi.post("/api/auth/double/codes", json={"mot_de_passe": MDP})               # nouvelle série, pas essayée
    assert pret.moi.get("/api/auth/double").json()["manque"] == ["un code papier"]
    executer("UPDATE code_tablette SET essais=20", lire=False)
    assert "la tablette" in pret.moi.get("/api/auth/double").json()["manque"]
    assert pret.moi.post("/api/auth/double/activer", json={"mot_de_passe": MDP}).status_code == 409


# --- Allumée ----------------------------------------------------------------------------------------
def test_le_mot_de_passe_seul_n_ouvre_rien(pret):
    c = navigateur()
    d = demander(c)
    assert not ouvert(c) and etat(c) == "attente" and 10 <= d["numero"] <= 99
    titre, texte, tags = pret.envois[0]
    assert "connexion:" + d["id"] in tags and "Chrome, Windows" in texte and "10.0.0.1" in texte
    assert str(d["numero"]) not in titre + texte.replace("10.0.0.1", ""), "le numéro se lit sur l'ordinateur"


def test_mauvais_mot_de_passe_pas_de_demande(pret):
    assert navigateur().post("/api/auth/login", json={"mot_de_passe": "faux"}).status_code == 401
    assert compter("connexion_demande", "sorte='connexion'") == 0 and pret.envois == []


def test_le_telephone_valide(pret):
    c, autre = navigateur(), navigateur("10.0.0.2")
    d, d2 = demander(c), demander(autre)
    vu = pret.tel.c.get("/api/connexions/demandes", params={"telephone": pret.tel.id}).json()
    assert vu["relie"] and {x["id"] for x in vu["demandes"]} == {d["id"], d2["id"]} and "numero" not in str(vu)
    assert pret.tel.valider(d["id"], d["numero"]).status_code == 200
    assert etat(c) == "ouverte" and ouvert(c)
    assert etat(autre) == "attente" and not ouvert(autre), "seul le navigateur validé entre"
    assert pret.tel.valider(d["id"], d["numero"]).status_code == 410, "une seule fois"
    assert ("connexion", "POST", "/api/auth/login", 200) in lignes_journal("connexion")


def test_le_cookie_d_attente_ne_ressert_pas(pret):
    c = navigateur()
    d = demander(c)
    secret = c.cookies[double_auth.COOKIE]
    pret.tel.valider(d["id"], d["numero"])
    assert etat(c) == "ouverte"
    voleur = navigateur()
    voleur.cookies.set(double_auth.COOKIE, secret)
    assert etat(voleur) == "expiree" and not ouvert(voleur)
    assert secret not in str(executer("SELECT * FROM connexion_demande")), "seule son empreinte est en base"


def test_deux_ouvertures_en_meme_temps_une_seule_session(pret):
    c = navigateur()
    d = demander(c)
    secret = c.cookies[double_auth.COOKIE]
    pret.tel.valider(d["id"], d["numero"])
    avant, recus = compter("session"), []

    def ouvrir():
        n = navigateur()
        n.cookies.set(double_auth.COOKIE, secret)
        recus.append(etat(n))
    fils = [threading.Thread(target=ouvrir) for _ in range(5)]
    [f.start() for f in fils], [f.join() for f in fils]
    assert recus.count("ouverte") == 1 and compter("session") == avant + 1


def test_mauvais_numero_trois_fois(pret):
    c = navigateur()
    d = demander(c)
    faux = 10 if d["numero"] != 10 else 11
    assert [pret.tel.valider(d["id"], faux).status_code for _ in range(3)] == [400, 400, 410]
    assert pret.tel.valider(d["id"], d["numero"]).status_code == 410 and etat(c) == "refusee" and not ouvert(c)


def test_signature_obligatoire_et_liee_a_la_demande(pret):
    c = navigateur()
    d = demander(c)
    autre = Telephone(pret.jeton_tel)
    autre.id = pret.tel.id
    assert autre.valider(d["id"], d["numero"]).status_code == 403, "clé d'un autre téléphone"
    n = d["numero"]
    assert pret.tel.valider(d["id"], n, signature=pret.tel.signer(f"hub-connexion-v1\nautre\n{n}")).status_code == 403
    assert pret.tel.valider(d["id"], n, signature=pret.tel.signer(f"hub-connexion-v1\n{d['id']}\n{n + 1}")).status_code == 403
    for mauvaise in (None, "", "pas du base64 !", "AAAA", 12):
        assert pret.tel.valider(d["id"], n, signature=mauvaise).status_code in (400, 403)
    for mauvais in (None, 0, -1, 2**40, "1", True):
        assert pret.tel.valider(d["id"], n, telephone=mauvais).status_code == 403
    assert pret.tel.valider(d["id"], str(n)).status_code == 400
    assert etat(c) == "attente", "rien de tout cela n'use les essais"


def test_ce_n_est_pas_moi(pret):
    c = navigateur()
    d = demander(c)
    assert pret.tel.c.post(f"/api/connexions/demandes/{d['id']}/refuser").status_code == 200
    assert etat(c) == "refusee" and pret.tel.valider(d["id"], d["numero"]).status_code == 410 and not ouvert(c)


def test_demande_expiree(pret):
    c = navigateur()
    d = demander(c)
    executer("UPDATE connexion_demande SET expire = now() - interval '1 second'", lire=False)
    assert etat(c) == "expiree"
    assert pret.tel.valider(d["id"], d["numero"]).status_code == 410
    assert pret.tab.put("/api/reseau/connexions/" + d["id"], json={"accepter": True, "code": CODE}).status_code == 410
    assert c.post("/api/auth/attente/papier", json={"code": pret.papier[0]}).status_code == 410
    assert compter("code_secours", "utilise_le IS NULL") == 10, "le code n'est pas usé pour rien"


def test_une_nouvelle_demande_remplace_l_ancienne(pret):
    c = navigateur()
    d1, d2 = demander(c), demander(c)
    assert pret.tel.valider(d1["id"], d1["numero"]).status_code == 410
    assert pret.tel.valider(d2["id"], d2["numero"]).status_code == 200


def test_trop_de_demandes(pret):
    c = navigateur("10.0.0.9")
    for _ in range(double_auth.DEMANDES_MAX):
        demander(c)
    assert c.post("/api/auth/login", json={"mot_de_passe": MDP}).status_code == 429
    demander(navigateur("10.0.0.8"))                     # une autre adresse n'est pas bloquée


def test_l_appli_se_connecte_avec_son_empreinte(pret):
    appli = navigateur("10.0.0.3", APPLI)
    d = demander(appli)
    assert appli.post("/api/auth/attente/telephone", json=pret.tel.preuve(d["id"], d["numero"] - 1)).status_code == 403
    assert navigateur().post("/api/auth/attente/telephone", json=pret.tel.preuve(d["id"], d["numero"])).status_code == 410, "sans le cookie"
    assert appli.post("/api/auth/attente/telephone", json=pret.tel.preuve(d["id"], d["numero"])).status_code == 200
    assert etat(appli) == "ouverte" and ouvert(appli)
    assert compter("session", "telephone_id = %s", (pret.tel.id,)) == 1


def test_un_essai_n_ouvre_jamais_de_session(pret):
    pret.moi.post("/api/auth/double/eteindre", json={"mot_de_passe": MDP})
    avant = compter("session")
    e = pret.moi.post("/api/auth/double/essai").json()
    pret.tel.valider(e["id"], e["numero"])
    assert etat(pret.moi) == "expiree" and compter("session") == avant


# --- Tablette ---------------------------------------------------------------------------------------
def test_la_tablette_valide_avec_son_code(pret):
    c = navigateur()
    d = demander(c)
    vu = pret.tab.get("/api/reseau/connexions").json()["demandes"]
    assert [(x["id"], x["numero"]) for x in vu] == [(d["id"], d["numero"])]
    u = "/api/reseau/connexions/" + d["id"]
    assert pret.tab.put(u, json={"accepter": True}).status_code == 401
    assert pret.tab.put(u, json={"accepter": True, "code": "999111"}).status_code == 401
    assert pret.tab.put(u, json={"accepter": True, "code": MDP}).status_code == 401
    assert etat(c) == "attente"
    assert pret.tab.put(u, json={"accepter": True, "code": CODE}).status_code == 200
    assert etat(c) == "ouverte" and ouvert(c)
    assert pret.envois[-1][0] == "Connexion validée sur la tablette"


def test_la_tablette_refuse_sans_code(pret):
    c = navigateur()
    d = demander(c)
    assert pret.tab.put("/api/reseau/connexions/" + d["id"], json={"accepter": False}).status_code == 200
    assert etat(c) == "refusee" and "mot de passe" in pret.envois[-1][1]


# --- Codes papier -----------------------------------------------------------------------------------
def test_code_papier_une_seule_fois(pret):
    c = navigateur()
    demander(c)
    r = c.post("/api/auth/attente/papier", json={"code": pret.papier[3].lower().replace("-", " ")})
    assert r.status_code == 200 and r.json()["etat"] == "ouverte" and ouvert(c)
    assert "Codes restants : 9" in pret.envois[-1][1]
    c = navigateur()
    demander(c)
    assert c.post("/api/auth/attente/papier", json={"code": pret.papier[3]}).status_code == 400 and not ouvert(c)


def test_code_papier_sans_mot_de_passe_ou_au_hasard(pret):
    assert navigateur().post("/api/auth/attente/papier", json={"code": pret.papier[0]}).status_code == 410
    c = navigateur()
    demander(c)
    assert [c.post("/api/auth/attente/papier", json={"code": x}).status_code for x in ("AAAA", None, "B" * 5000)] == [400, 400, 410]
    assert c.post("/api/auth/attente/papier", json={"code": pret.papier[0]}).status_code == 410
    assert pret.papier[0].replace("-", "") not in str(executer("SELECT * FROM code_secours"))


def test_nouvelle_serie_annule_l_ancienne(pret):
    pret.moi.post("/api/auth/double/codes", json={"mot_de_passe": MDP})
    c = navigateur()
    demander(c)
    assert c.post("/api/auth/attente/papier", json={"code": pret.papier[0]}).status_code == 400
    assert double_auth.active(), "allumée, elle le reste"


# --- Relier, perdre un téléphone --------------------------------------------------------------------
def test_relier_demande_le_code_du_hub(pret):
    nouveau = Telephone(nouveau_jeton(pret, "notifications"))
    assert nouveau.relier("12345678", "Pixel").status_code == 400, "aucun code demandé"
    assert pret.moi.post("/api/auth/double/lien", json={"mot_de_passe": "faux"}).status_code == 401
    code = pret.moi.post("/api/auth/double/lien", json={"mot_de_passe": MDP}).json()["code"]
    faux = "0" * 8 if code != "0" * 8 else "1" * 8
    for _ in range(double_auth.LIEN_ESSAIS_MAX):
        assert nouveau.relier(faux, "Pixel").status_code == 400
    assert nouveau.relier(code, "Pixel").status_code == 400, "trop d'essais : le code est mort"
    code = pret.moi.post("/api/auth/double/lien", json={"mot_de_passe": MDP}).json()["code"]
    assert nouveau.relier(code, "Pixel").status_code == 200
    assert Telephone(pret.jeton_tel).relier(code, "Voleur").status_code == 400, "une seule fois"
    assert pret.envois[-1][0] == "Téléphone relié" and compter("telephone_cle", "revoque_le IS NULL") == 2


def test_code_de_liaison_expire(pret):
    code = pret.moi.post("/api/auth/double/lien", json={"mot_de_passe": MDP}).json()["code"]
    executer("UPDATE double_auth SET lien_expire = now() - interval '1 second'", lire=False)
    assert Telephone(pret.jeton_tel).relier(code).status_code == 400


def test_telephone_perdu(pret):
    appli, pc = navigateur("10.0.0.3", APPLI), navigateur("10.0.0.4")
    d = demander(appli)
    appli.post("/api/auth/attente/telephone", json=pret.tel.preuve(d["id"], d["numero"]))
    assert etat(appli) == "ouverte"
    d = demander(pc)
    pret.tab.put("/api/reseau/connexions/" + d["id"], json={"accepter": True, "code": CODE})
    assert etat(pc) == "ouverte" and ouvert(pc) and ouvert(appli)
    r = pc.delete(f"/api/auth/double/telephones/{pret.tel.id}")
    assert r.status_code == 200 and r.json()["sessions"] == 1
    assert not ouvert(appli) and ouvert(pc) and ouvert(pret.moi)
    assert pret.tel.c.get("/api/connexions/demandes").status_code == 401, "notifications coupées aussi"
    voleur = navigateur("10.0.0.3", APPLI)
    d = demander(voleur)
    assert voleur.post("/api/auth/attente/telephone", json=pret.tel.preuve(d["id"], d["numero"])).status_code == 403
    assert double_auth.active() and not notifications.telephone_relie()


# --- Qui a droit à quoi -----------------------------------------------------------------------------
def test_les_jetons_et_les_sessions_restent_a_leur_place(pret):
    c = navigateur()
    d = demander(c)
    valider, tablette = f"/api/connexions/demandes/{d['id']}/valider", "/api/reseau/connexions/" + d["id"]
    for droits in ("lecture", "proposition", "ecriture", "navi", "kiosque"):
        j = client_jeton(nouveau_jeton(pret, droits))
        assert j.get("/api/connexions/demandes").status_code == 403, droits
        assert j.post(valider, json=pret.tel.preuve(d["id"], d["numero"])).status_code == 403, droits
        assert j.get("/api/auth/double").status_code == 403, droits
        if droits != "kiosque":
            assert j.get("/api/reseau/connexions").status_code == 403, droits
            assert j.put(tablette, json={"accepter": True, "code": CODE}).status_code == 403, droits
    assert pret.tel.c.get("/api/reseau/connexions").status_code == 403
    assert pret.tel.c.get("/api/auth/double").status_code == 403
    assert pret.tel.c.get("/api/objets").status_code == 403, "le jeton du téléphone ne lit toujours rien d'autre"
    assert pret.moi.get("/api/reseau/connexions").status_code == 403 and pret.moi.get("/api/connexions/demandes").status_code == 403
    assert compter("proposition") == 0
    sans = navigateur()
    for methode, chemin in (("GET", ""), ("POST", "/lien"), ("POST", "/codes"), ("POST", "/essai"), ("POST", "/activer"), ("POST", "/eteindre"), ("DELETE", "/telephones/1")):
        assert sans.request(methode, "/api/auth/double" + chemin, json={}).status_code == 401
    assert etat(c) == "attente"


@pytest.mark.parametrize("chemin", ["lien", "codes", "activer", "eteindre"])
def test_reglages_avec_le_mot_de_passe(pret, chemin):
    assert pret.moi.post("/api/auth/double/" + chemin, json={"mot_de_passe": "faux"}).status_code == 401
    assert pret.moi.post("/api/auth/double/" + chemin, json={}).status_code == 401
    assert double_auth.active()


def test_origine_etrangere_refusee(pret):
    c = navigateur()
    d = demander(c)
    pret.tel.valider(d["id"], d["numero"])
    assert c.post("/api/auth/attente", headers={"Origin": "https://site-malveillant.example"}).status_code == 403


def test_allumer_ferme_les_autres_sessions(pret):
    pret.moi.post("/api/auth/double/eteindre", json={"mot_de_passe": MDP})
    ailleurs = navigateur()
    assert ailleurs.post("/api/auth/login", json={"mot_de_passe": MDP}).status_code == 200 and ouvert(ailleurs)
    assert pret.moi.post("/api/auth/double/activer", json={"mot_de_passe": MDP}).json()["sessions"] == 1
    assert not ouvert(ailleurs) and ouvert(pret.moi)


def test_dernier_recours_sur_serveur(pret):
    r = subprocess.run([sys.executable, "double_auth.py", "eteindre"], cwd=APP_DIR, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "éteinte" in r.stdout, r.stderr
    c = navigateur()
    assert c.post("/api/auth/login", json={"mot_de_passe": MDP}).status_code == 200 and ouvert(c)
    assert subprocess.run([sys.executable, "double_auth.py"], cwd=APP_DIR, capture_output=True, timeout=60).returncode != 0


def test_purge(pret):
    demander(navigateur())
    executer("UPDATE connexion_demande SET cree_le = now() - interval '2 days'", lire=False)
    double_auth.purger()
    assert compter("connexion_demande") == 0


def test_aucun_secret_dans_le_journal(pret):
    c = navigateur()
    d = demander(c)
    c.post("/api/auth/attente/papier", json={"code": pret.papier[1]})
    journal = str(executer("SELECT acteur, methode, chemin, statut, ip FROM journal_action"))
    assert pret.papier[1] not in journal and MDP not in journal and CODE not in journal and d["numero"]
