"""Lot 58 — le hub garde ses notifications et les envoie lui-même à l'appli du téléphone (notifications.py).
Rien ne doit se perdre quand le téléphone est absent, et son jeton ne doit ouvrir rien d'autre."""
import asyncio
import json
import threading

import pytest

import acces
import alertes
import notifications
from conftest import APPELS_BLOQUES, client_jeton, compter, executer, lignes_journal


@pytest.fixture
def telephone(connecte):
    """L'appli reliée : (client avec son jeton, id du jeton)."""
    r = connecte.post("/api/notifications/telephone", json={"nom": "Mon téléphone"})
    assert r.status_code == 200, r.text
    return client_jeton(r.json()["jeton"]), r.json()["id"]


def relever(client, depuis=None):
    r = client.get("/api/notifications/flux", params={"suivre": 0, **({} if depuis is None else {"depuis": depuis})})
    assert r.status_code == 200, r.text
    lignes = [json.loads(l) for l in r.text.splitlines()]
    assert lignes[0]["type"] == "debut"
    return lignes[0]["position"], lignes[1:]


# --- Rien ne se perd -------------------------------------------------------------------------------
def test_ce_qui_est_emis_en_son_absence_arrive_au_retour_dans_l_ordre(telephone):
    c, _ = telephone
    position, recues = relever(c)
    assert recues == [], "la première écoute part de maintenant"
    n = notifications.PAR_ENVOI + 20
    for i in range(n):
        assert alertes.notifier(f"Message {i}", "corps", "attention", tags=["frigo"])[0]
    _, recues = relever(c, position)
    assert [r["titre"] for r in recues] == [f"Message {i}" for i in range(n)]
    assert recues[0]["priorite"] == 4 and recues[0]["tags"] == ["frigo"] and recues[0]["sujet"] == "hub"
    assert relever(c, recues[-1]["id"])[1] == [], "rien n'est renvoyé deux fois"
    assert len(relever(c, recues[9]["id"])[1]) == n - 10, "liaison coupée au milieu : la suite repart du dernier reçu"


def test_numero_trop_grand_apres_une_restauration(telephone):
    c, _ = telephone
    alertes.notifier("Avant", "x")
    position, recues = relever(c, 9999)
    assert recues == [] and position == 1
    alertes.notifier("Après", "x")
    assert [r["titre"] for r in relever(c, position)[1]] == ["Après"]


def test_message_long_garde_en_entier(telephone):
    c, _ = telephone
    alertes.notifier("Récap", "é" * 3500, "normal", sujet="rappels")
    r = relever(c, 0)[1][0]
    assert len(r["texte"]) == 3500 and r["sujet"] == "rappels" and r["priorite"] == 3


def test_ecoute_reveillee_par_un_autre_fil_puis_coupee_a_la_revocation(telephone, connecte):
    _, jid = telephone

    async def scenario():
        flux = notifications._diffuser(jid, None, True)
        lire = lambda: asyncio.wait_for(anext(flux), 5)
        assert json.loads(await lire())["type"] == "debut"
        suivante = asyncio.ensure_future(lire())
        await asyncio.sleep(0.2)
        assert notifications.etat()["appareils"][0]["en_ligne"]
        threading.Thread(target=alertes.notifier, args=("Direct", "x")).start()
        assert json.loads(await suivante)["titre"] == "Direct"
        fin = asyncio.ensure_future(lire())
        await asyncio.sleep(0.2)
        await asyncio.to_thread(connecte.delete, f"/api/jetons/{jid}")
        with pytest.raises(StopAsyncIteration):
            await fin
    asyncio.run(scenario())
    assert notifications._ecoutes == {}


def test_signe_de_vie(telephone, monkeypatch):
    monkeypatch.setattr(notifications, "SIGNE_DE_VIE_S", 0.05)

    async def scenario():
        flux = notifications._diffuser(telephone[1], None, True)
        types = [json.loads(await anext(flux))["type"] for _ in range(3)]
        await flux.aclose()
        return types
    assert asyncio.run(scenario()) == ["debut", "vie", "vie"]
    assert notifications._ecoutes == {}


def test_purge_apres_30_jours(telephone):
    alertes.notifier("Vieille", "x"), alertes.notifier("Récente", "x")
    executer("UPDATE notification SET creee_le = now() - interval '31 days' WHERE titre='Vieille'", lire=False)
    notifications.purger()
    assert [r["titre"] for r in relever(telephone[0], 0)[1]] == ["Récente"]


# --- Sans téléphone, ou base arrêtée ---------------------------------------------------------------
def test_sans_telephone_rien_n_est_garde(connecte):
    ok, info = alertes.notifier("x", "y")
    assert not ok and "aucun téléphone relié" in info
    assert compter("notification") == 0 and not alertes.envoi_possible()
    assert not connecte.post("/api/notifications/test").json()["ok"], "la page Réglages dit que rien n'est parti"


def test_base_en_panne_sans_exception(monkeypatch):
    def panne():
        raise RuntimeError("base arrêtée")
    monkeypatch.setattr(notifications, "connexion", panne)
    assert notifications.garder("x", "y", 3, [], "hub") is None
    assert not alertes.notifier("x", "y")[0]


def test_anciens_reglages_ntfy_ignores(telephone, monkeypatch):
    """Lot 68 : des lignes NTFY_… restées dans le .env ne font plus rien partir ailleurs que vers l'appli."""
    monkeypatch.setenv("NTFY_URL", "http://hub-ntfy.invalid"), monkeypatch.setenv("NTFY_TOPIC", "autre")
    APPELS_BLOQUES.clear()
    assert alertes.notifier("x", "y") == (True, "gardée pour l'appli")
    assert relever(telephone[0], 0)[1][0]["sujet"] == "hub" and APPELS_BLOQUES == []


def test_une_alerte_du_hub_passe_par_l_appli(telephone, connecte):
    executer("INSERT INTO stock (nom, quantite, unite, date_peremption) VALUES ('Lait', 1, 'L', current_date - 2)", lire=False)
    alertes.verifier()
    recues = relever(telephone[0], 0)[1]
    assert len(recues) == 1 and "Lait" in recues[0]["titre"] and recues[0]["priorite"] == 5
    assert connecte.get("/api/alertes").json()["alertes"][0]["notifiee_le"]


# --- Droits ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("methode, chemin, attendu", [
    ("GET", "/api/notifications/flux", "ok"), ("DELETE", "/api/notifications/telephone", "ok"),
    ("POST", "/api/notifications/telephone", "refus"), ("GET", "/api/notifications/etat", "refus"),
    ("POST", "/api/notifications/test", "refus"), ("GET", "/api/alertes", "refus"), ("GET", "/api/resume/jour", "refus"),
    ("GET", "/api/finance/mois", "refus"), ("GET", "/api/jetons", "refus"), ("GET", "/m/", "refus"),
    ("GET", "/api/reseau/etat", "refus"), ("POST", "/api/mcp", "refus"),
])
def test_le_jeton_du_telephone_ne_sert_qu_a_ses_notifications(methode, chemin, attendu):
    assert acces.jeton_autorise({"id": 1, "nom": "t", "droits": "notifications"}, methode, chemin)[0] == attendu


@pytest.mark.parametrize("droits", ["lecture", "proposition", "ecriture", "kiosque", "navi"])
def test_les_autres_jetons_n_y_ont_pas_acces(jeton, droits):
    c = client_jeton(jeton(droits)[0])
    assert c.get("/api/notifications/flux?suivre=0").status_code == 403
    assert c.post("/api/notifications/telephone", json={"nom": "x"}).status_code == 403
    assert c.delete("/api/notifications/telephone").status_code == 403


def test_rien_sans_jeton(client, connecte):
    assert client.get("/api/notifications/flux").status_code == 401
    assert client.post("/api/notifications/telephone", json={}).status_code == 401
    assert connecte.get("/api/notifications/flux").status_code == 403
    assert connecte.delete("/api/notifications/telephone").status_code == 403


def test_relier_deux_fois_remplace_l_ancien_jeton(connecte, telephone):
    ancien, _ = telephone
    nouveau = client_jeton(connecte.post("/api/notifications/telephone", json={"nom": "Mon téléphone"}).json()["jeton"])
    assert ancien.get("/api/notifications/flux?suivre=0").status_code == 401
    assert nouveau.get("/api/notifications/flux?suivre=0").status_code == 200
    assert len(connecte.get("/api/notifications/etat").json()["appareils"]) == 1


def test_l_appli_s_oublie_elle_meme(telephone, connecte):
    c, _ = telephone
    assert c.delete("/api/notifications/telephone").status_code == 200
    assert c.get("/api/notifications/flux?suivre=0").status_code == 401
    e = connecte.get("/api/notifications/etat").json()
    assert e["appareils"] == [] and not e["configure"]


def test_les_lectures_ne_remplissent_pas_le_journal(telephone):
    c, _ = telephone
    relever(c), c.get("/api/alertes")
    assert [l[2] for l in lignes_journal("jeton:Notifications : Mon téléphone")] == ["/api/alertes"], "le refus, lui, est noté"


def test_page_reglages_sait_ce_qui_est_parti(telephone, connecte):
    assert connecte.post("/api/notifications/test").json()["ok"]
    e = connecte.get("/api/notifications/etat").json()
    assert e["configure"] and e["appareils"][0]["nom"] == "Mon téléphone" and not e["appareils"][0]["en_ligne"]
    assert e["dernieres"][0]["titre"] == "Test du hub"
    assert connecte.get("/api/rappels").json()["envoi_possible"]
