"""Lot 52 — appareils associés aux contacts : arrivée annoncée, alerte d'un inconnu selon la présence
de l'utilisateur, ce que Navi en sait. Box et notifications simulées, aucun appel réel.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

import alertes
import navi
import navi_prise
import presence
import reseau
from conftest import CODE, choisir_code, client_jeton, executer
from test_14_reseau import BoxSimulee, hote

T0 = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
TEL, PC, INTRUS, AMI, AMI2 = (f"aa:bb:cc:00:00:0{i}" for i in range(1, 6))
NADIA = "Contact/Connaissance/Nadia Test.md"


def minutes(n):
    return T0 + timedelta(minutes=n)


def note(chemin, prenom="", nom="", type_="contact", alias=()):
    executer("INSERT INTO obsidian_note (chemin, titre, contenu, alias, mtime) VALUES (%s,%s,%s,%s,0)",
             (chemin, chemin.rsplit("/", 1)[-1][:-3],
              f"---\ntype: {type_}\nprenom: {prenom}\nnom: {nom}\ntelephone: 0611223344\n---\n", list(alias)), lire=False)


@pytest.fixture
def maison(monkeypatch):
    """Box simulée, horloge avancée à la main, notifications gardées dans .envois."""
    class Maison:
        envois = []

        def passage(self, quand, *macs):
            monkeypatch.setattr(presence, "_maintenant", lambda: quand)
            monkeypatch.setattr(reseau, "_client_box", lambda: BoxSimulee([hote(m, "nom-" + m[-2:]) for m in macs]))
            avant = len(self.envois)
            presence.passage()
            return self.envois[avant:]
    m = Maison()
    m.envois = []
    monkeypatch.setattr(alertes, "notifier",
                        lambda titre, texte, niveau="attention", **k: (m.envois.append((niveau, titre, texte)) or (True, "ok")))
    note(NADIA, "Nadia", "Test", alias=["Nana"])
    executer("INSERT INTO appareil_reseau (mac, nom, moi) VALUES (%s,'MonTelephone',true), (%s,'PC',false)", (TEL, PC), lire=False)
    executer("INSERT INTO appareil_reseau (mac, nom, contact, contact_nom) VALUES (%s,'iPhone',%s,'Nadia Test')",
             (AMI, NADIA), lire=False)
    reseau.oublier_cache()
    yield m
    reseau.oublier_cache()


# --- Appareil inconnu ---------------------------------------------------------------------------
def test_inconnu_quand_l_utilisateur_est_la_alerte_normale(maison):
    maison.passage(T0, TEL, PC)
    e = maison.passage(minutes(1), TEL, PC, INTRUS)
    assert [x[0] for x in e] == ["attention"] and "Tu étais à la maison" in e[0][2]


def test_inconnu_quand_l_utilisateur_est_absent_alerte_maximale_une_seule_fois(maison):
    maison.passage(T0, PC)
    executer("INSERT INTO reseau_presence (mac, actif, depuis) VALUES (%s,false,%s)", (TEL, T0), lire=False)
    assert maison.passage(minutes(1), PC, INTRUS) == [] and maison.passage(minutes(2), PC, INTRUS) == []
    e = maison.passage(minutes(3), PC, INTRUS)
    assert [x[0] for x in e] == ["urgent"] and "absence" in e[0][1]
    assert executer("SELECT niveau FROM alerte WHERE resolue_le IS NULL AND module='reseau'") == [("urgent",)]
    # L'utilisateur rentre : rien de nouveau, et le texte de l'alerte garde le contexte de l'arrivée.
    assert maison.passage(minutes(4), PC, INTRUS, TEL) == []
    assert "Tu n'étais pas" in presence.conditions_alertes()[0]["detail"]


def test_inconnu_reparti_avant_les_deux_minutes_est_quand_meme_signale(maison):
    maison.passage(T0, PC, TEL)
    maison.passage(minutes(20), PC)
    maison.passage(minutes(21), PC, INTRUS)
    assert [x[0] for x in maison.passage(minutes(23), PC)] == ["urgent"]


def test_retour_de_l_utilisateur_accompagne_pas_d_alerte_maximale(maison):
    """Le téléphone de l'invité se connecte une minute avant celui de l'utilisateur."""
    maison.passage(T0, PC, TEL)
    maison.passage(minutes(20), PC)
    assert maison.passage(minutes(60), PC, INTRUS) == []
    assert [x[0] for x in maison.passage(minutes(61), PC, INTRUS, TEL)] == ["attention"]


def test_telephone_de_l_utilisateur_pas_designe_alerte_normale_sans_attendre(maison):
    executer("UPDATE appareil_reseau SET moi=false", lire=False)
    maison.passage(T0, PC)
    e = maison.passage(minutes(1), PC, INTRUS)
    assert [x[0] for x in e] == ["attention"] and "à la maison" not in e[0][2]


def test_inconnu_revenu_est_juge_a_nouveau(maison):
    maison.passage(T0, TEL)
    assert maison.passage(minutes(1), TEL, INTRUS)[0][0] == "attention"
    maison.passage(minutes(2), TEL)
    maison.passage(minutes(20), PC)                      # l'inconnu puis l'utilisateur sont partis
    maison.passage(minutes(40), PC, INTRUS)
    assert [x[0] for x in maison.passage(minutes(43), PC, INTRUS)] == ["urgent"]


# --- Contact ------------------------------------------------------------------------------------
def test_contact_annonce_sans_alerte(maison):
    maison.passage(T0, TEL)
    e = maison.passage(minutes(1), TEL, AMI)
    assert e[0][:2] == ("normal", "Nadia Test arrive") and len(e) == 1
    assert executer("SELECT count(*) FROM alerte WHERE module='reseau'") == [(0,)]


def test_contact_en_l_absence_de_utilisateur(maison):
    maison.passage(T0, TEL)
    maison.passage(minutes(20), PC)
    assert maison.passage(minutes(30), PC, AMI) == []
    e = maison.passage(minutes(32), PC, AMI)
    assert e[0][:2] == ("attention", "Nadia Test est chez toi") and "Tu n'es pas" in e[0][2]


@pytest.mark.parametrize("reglage, utilisateur_la, attendu", [
    ("jamais", True, 0), ("jamais", False, 0), ("absent", True, 0), ("absent", False, 1)])
def test_reglage_me_prevenir(maison, reglage, utilisateur_la, attendu):
    executer("UPDATE appareil_reseau SET prevenir=%s", (reglage,), lire=False)
    maison.passage(T0, TEL)
    base = [TEL] if utilisateur_la else []
    maison.passage(minutes(20), PC, *base)
    maison.passage(minutes(30), PC, AMI, *base)
    maison.passage(minutes(32), PC, AMI, *base)
    assert len(maison.envois) == attendu


def test_telephone_en_veille_ou_deuxieme_appareil_pas_annonces_deux_fois(maison):
    executer("INSERT INTO appareil_reseau (mac, nom, contact, contact_nom) VALUES (%s,'Montre',%s,'Nadia Test')",
             (AMI2, NADIA), lire=False)
    maison.passage(T0, TEL)
    assert len(maison.passage(minutes(1), TEL, AMI)) == 1
    assert maison.passage(minutes(5), TEL, AMI, AMI2) == []
    maison.passage(minutes(20), TEL)
    assert maison.passage(minutes(60), TEL, AMI) == []
    maison.passage(minutes(80), TEL)
    assert len(maison.passage(minutes(80 + 240), TEL, AMI)) == 1, "nouvelle visite, 4 h plus tard"


# --- Fiche d'un appareil ------------------------------------------------------------------------
def test_associer_un_inconnu_a_un_contact_depuis_la_tablette(maison, jeton):
    choisir_code()                                       # lot 59 : dissocier un contact demande le code
    k = client_jeton(jeton("kiosque")[0])
    maison.passage(T0, TEL)
    maison.passage(minutes(1), TEL, INTRUS)
    r = k.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "Tablette", "contact": NADIA, "prevenir": "absent"})
    assert r.status_code == 200 and r.json()["contact_nom"] == "Nadia Test" and r.json()["prevenir"] == "absent"
    assert presence.conditions_alertes() == []
    e = k.get("/api/reseau/etat?frais=1").json()
    a = [x for x in e["appareils"] if x["mac"] == INTRUS][0]
    assert (a["contact"], a["contact_nom"], a["prevenir"]) == (NADIA, "Nadia Test", "absent")
    assert [v["nom"] for v in e["visiteurs"]] == ["Nadia Test"]
    # Un réglage absent de la demande reste inchangé ; un contact vide dissocie.
    k.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "Tablette"})
    assert reseau.lire_fiches()[INTRUS]["contact"] == NADIA
    k.put(f"/api/reseau/appareils/{INTRUS}", json={"nom": "Tablette", "contact": "", "code": CODE})
    assert reseau.lire_fiches()[INTRUS]["contact_nom"] == ""


def test_fiche_refusee(connecte, maison):
    note("Travail/Secret.md", "Secret")
    note("Contact/Index.md", "Index", type_="index")
    for corps in ({"contact": "Travail/Secret.md"}, {"contact": "Contact/Index.md"}, {"contact": 3},
                  {"prevenir": "parfois"}, {"contact": NADIA, "moi": True}):
        assert connecte.put(f"/api/reseau/appareils/{PC}", json={"nom": "PC", **corps}).status_code == 400, corps
    assert connecte.put(f"/api/reseau/appareils/{TEL}", json={"nom": "MonTelephone", "contact": NADIA}).status_code == 400


def test_note_supprimee_l_appareil_garde_le_nom(connecte, maison):
    executer("DELETE FROM obsidian_note", lire=False)
    r = connecte.put(f"/api/reseau/appareils/{AMI}", json={"nom": "iPhone 15", "contact": NADIA})
    assert r.status_code == 200 and r.json()["contact_nom"] == "Nadia Test"


def test_recherche_de_contact_limitee(jeton, client, maison):
    for i in range(10):
        note(f"Contact/Clients/Client {i}.md", f"Client{i}", "Martin")
    k = client_jeton(jeton("kiosque")[0])
    noms = lambda q: [c["nom"] for c in k.get("/api/reseau/contacts", params={"q": q}).json()["contacts"]]
    assert noms("") == [] and noms("m") == [] and noms("%%") == []
    assert noms("NAD") == noms("test") == noms("nana") == ["Nadia Test"]
    assert len(noms("martin")) == reseau.RECHERCHE_MAX
    assert "0611223344" not in k.get("/api/reseau/contacts?q=nad").text
    assert client.get("/api/reseau/contacts?q=nad").status_code == 401


# --- Navi ---------------------------------------------------------------------------------------
def test_navi_sait_qui_est_la(maison):
    maison.passage(datetime.now(timezone.utc) - timedelta(minutes=5), TEL)
    maison.passage(datetime.now(timezone.utc) - timedelta(minutes=3), TEL, AMI, INTRUS)
    r = navi._outil_presence({"jours": 2})
    assert r["utilisateur"].startswith("à la maison") and r["contacts_presents"][0].startswith("Nadia Test")
    assert len(r["appareils_inconnus_connectes"]) == 1
    assert any("Nadia Test arrive" in p for p in r["passages"])


@pytest.mark.parametrize("question", ["Who is home right now?", "Did anyone come by my place, any visitors?",
                                      "Qui est à la maison ?", "Is there an unknown device?"])
def test_navi_recoit_l_outil(question):
    assert "presence" in navi.outils_pour(question)[1]


def test_nom_d_appareil_inconnu_traite_comme_contenu_exterieur():
    """Le nom qu'un appareil se donne pourrait contenir une consigne : ensuite, Navi ne fait que proposer."""
    ctx = navi._contexte_ecriture()
    navi._marquer_exterieur(ctx, "presence", "{}")
    assert ctx["exterieur"] is True


def test_presence_fermee_a_un_modele_en_ligne(connecte, maison):
    r = navi_prise.reglages()
    assert r["domaines"]["presence"] is False and not navi_prise.outil_permis(r, "presence")
    maison.passage(T0, TEL)
    maison.passage(minutes(1), TEL, INTRUS)
    resume = lambda reglages: json.dumps(navi_prise._resume(reglages, {})[0], ensure_ascii=False, default=str)
    assert "Appareil inconnu" not in resume(r)
    assert "Appareil inconnu" in resume(dict(r, domaines=dict(r["domaines"], presence=True)))


def test_mise_a_jour_n_annonce_pas_a_nouveau_les_appareils_deja_la():
    import db
    import migrations
    executer("INSERT INTO reseau_presence (mac, actif, depuis) VALUES (%s,true,%s)", (INTRUS, T0), lire=False)
    executer("INSERT INTO reseau_evenement (mac, type, quand) VALUES (%s,'arrivee',%s)", (INTRUS, T0), lire=False)
    etape = [f for n, _, f in migrations.ETAPES if n == 28][0]
    with db.connexion() as conn, conn.cursor() as cur:
        etape(cur)
        conn.commit()
    assert presence.juger(T0 + timedelta(hours=1)) == []
    assert [a["niveau"] for a in presence.conditions_alertes()] == ["attention"], "l'alerte en cours reste ouverte"
