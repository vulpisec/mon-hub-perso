"""Lot 71 — les notes de Navi (navi_notes.py) : fiches courtes, partie d'une note longue, memoire, regles."""
import datetime
import json

import pytest

import navi
import navi_notes
import navi_prise
from conftest import compter, executer
from test_11_navi import converser, ecrire_note, executer_outil, lire, notes_du_coffre
from test_21_navi_prise import outil, prise, sans_marque  # noqa: F401 (fixtures)

AUJ = navi._aujourd_hui()
FICHE = ("---\ntype: navi\ndomaine: precepte\n{prive}revu: 2026-12-25\n---\n\n# {titre}\nQuand : {quand}\n- Règle de « {titre} ».\n")


def fiche(domaine, titre, quand="", prive=False):
    ecrire_note(f"Navi/Préceptes/{domaine}/{titre}.md", FICHE.format(titre=titre, quand=quand, prive="prive: oui\n" if prive else ""))


@pytest.fixture
def coffre():
    fiche("Sport", "Sport - Sommeil", "nuit courte, sieste")
    fiche("Sport", "Sport - Relais", "course en relais")
    fiche("Sport", "Sport - Douleur et reprise", "air froid", prive=True)
    fiche("Finance", "Finance - Livrets", "livret A", prive=True)
    fiche("Messages", "Messages - Dire non", "refuser")
    ecrire_note("Navi/Mémoire/Navi - Mémoire.md", "# Navi — Mémoire\n\n## Notes\n")
    memoire("Choix sport", "Plafond course 150 bpm")


def memoire(sujet, *faits):
    ecrire_note(f"Navi/Mémoire/Mémoire - {sujet}.md", f"---\ntype: navi\nmaj: 2026-12-01\n---\n\n# Mémoire — {sujet}\n\n## Faits\n"
                + "".join(f"- 2026-12-01 — {f} (dit par l'utilisateur)\n" for f in faits))


def ctx(message="", exterieur=False):
    c = navi._contexte_ecriture()
    c["message"] = message
    if exterieur:
        c["exterieur"], c["sources"] = True, ["Agenda"]
    return c


def titres_offerts(requete):
    o = next((t for t in requete["tools"] if t["function"]["name"] == "ouvrir_fiches"), None)
    return o and o["function"]["parameters"]["properties"]["titres"]["items"]["enum"]


# ---------------------------------------------------------------------------
# Fiches
# ---------------------------------------------------------------------------
def test_question_de_methode_offre_les_vrais_titres_du_sujet(monkeypatch, coffre):
    _, m = converser(monkeypatch, "How should I prepare my Relais run?", ["OK."])
    titres = titres_offerts(m.requetes[0])
    assert titres[0] == "Sport - Relais", "la plus proche du message d'abord"
    assert set(titres) == {"Sport - Relais", "Sport - Sommeil", "Sport - Douleur et reprise"}


@pytest.mark.parametrize("texte", ["my last run", "how are you?"])
def test_pas_de_fiches_sans_methode_ou_sans_sujet(monkeypatch, coffre, texte):
    _, m = converser(monkeypatch, texte, ["OK."])
    assert titres_offerts(m.requetes[0]) is None


def test_message_a_ecrire_offre_les_fiches_messages(monkeypatch, coffre):
    _, m = converser(monkeypatch, "reply to this message: are you free?", ["OK."])
    assert "Messages - Dire non" in titres_offerts(m.requetes[0])
    assert "contacts" in [t["function"]["name"] for t in m.requetes[0]["tools"]]


def test_un_dossier_ajoute_par_l_utilisateur_est_reconnu_par_son_nom(monkeypatch, coffre):
    fiche("Jardin", "Jardin - Tailler", "mars")
    _, m = converser(monkeypatch, "what should I do in my jardin?", ["OK."])
    assert titres_offerts(m.requetes[0]) == ["Jardin - Tailler"]


def test_ouvrir_donne_la_fiche_et_les_choix_notes(coffre):
    r = executer_outil("ouvrir_fiches", {"titres": ["sport - sommeil"]})
    assert r["fiches"] == [{"titre": "Sport - Sommeil", "texte": "# Sport - Sommeil\nQuand : nuit courte, sieste\n- Règle de « Sport - Sommeil »."}]
    assert "150 bpm" in r["choix_notes"]["Mémoire - Choix sport"][0]
    assert compter("navi_fiche", "chemin LIKE '%%Sommeil.md' AND lectures = 1") == 1


def test_deux_fiches_au_plus_et_titre_inconnu(coffre):
    r = executer_outil("ouvrir_fiches", {"titres": ["Sport - Sommeil", "Relais", "Finance - Livrets", "Sport - Sommeil court"]})
    assert [f["titre"] for f in r["fiches"]] == ["Sport - Sommeil", "Sport - Relais"]
    assert "Finance - Livrets" in r["non_ouvertes"] and r["inconnus"][0]["proches"] == ["Sport - Sommeil"]
    assert executer_outil("ouvrir_fiches", {"titres": "Rien"})["erreur"]


def test_lire_une_fiche_n_est_pas_un_contenu_exterieur(monkeypatch, coffre):
    converser(monkeypatch, "remember that I swim in the morning, how should I train?",
              [[("ouvrir_fiches", {"titres": ["Sport - Sommeil"]})], [("memoriser", {"sujet": "Natation", "fait": "nage le matin"})], "Done."])
    assert "Navi/Mémoire/Mémoire - Natation.md" in notes_du_coffre()


# ---------------------------------------------------------------------------
# Modele en ligne
# ---------------------------------------------------------------------------
def test_fiches_en_ligne_fermees_puis_sans_les_privees(connecte, prise, coffre):
    assert outil(prise, "ouvrir_fiches", titres=["Sport - Sommeil"])[1], "fermé au départ"
    connecte.put("/api/navi/prise", json={"domaines": {"fiches": True}})
    texte, erreur = outil(prise, "ouvrir_fiches", titres=["Sport - Sommeil"])
    assert not erreur and "Règle de" in texte and "150 bpm" not in texte, "la mémoire ne sort pas"
    for t in ("Sport - Douleur et reprise", "Finance - Livrets", "Messages - Dire non"):
        texte, erreur = outil(prise, "ouvrir_fiches", titres=[t])
        assert erreur and "Règle de" not in texte
    connecte.put("/api/navi/prise", json={"domaines": {"finance": True, "contacts": True, "notes": True}})
    assert "Règle de" in outil(prise, "ouvrir_fiches", titres=["Messages - Dire non"])[0]
    liste = json.dumps(prise("tools/list"), ensure_ascii=False)
    assert "Douleur" not in liste and "Livrets" not in liste
    for nom, args in (("ouvrir_fiches", {"titres": ["Finance - Livrets"]}), ("lire_note", {"nom": "Finance - Livrets"})):
        texte, erreur = outil(prise, nom, **args)
        assert erreur and "Règle de" not in texte
    assert "Livrets" not in json.dumps(json.loads(outil(prise, "rechercher", texte="livret")[0])["groupes"], ensure_ascii=False)
    assert "Livrets" not in outil(prise, "lire_note", nom="livrets epargne")[0]


def test_memoire_jamais_relue_en_ligne(prise):
    memoire("Vélo", "roule 9999 km par an sur route avec son gravel")
    texte, erreur = outil(prise, "memoriser", sujet="Vélo", fait="roule sur route avec son vélo bleu")
    assert not erreur and "9999" not in texte
    assert outil(prise, "ranger_memoire", sujet="Vélo", lignes=["rien"])[1]


# ---------------------------------------------------------------------------
# Notes longues
# ---------------------------------------------------------------------------
MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def semaine(k):
    d = AUJ - datetime.timedelta(days=AUJ.weekday()) + datetime.timedelta(days=7 * k)
    f = d + datetime.timedelta(days=6)
    return f"Semaine du {d.day} {MOIS[d.month - 1]} au {f.day} {MOIS[f.month - 1]}"


@pytest.fixture
def calendrier():
    ecrire_note("Sport/calendrier.md", "# Calendrier\n\n## Mode récup\nvolume réduit\n\n" + "\n\n".join(
        f"## {semaine(k)} (semaine {'AB'[k % 2]})\nséance numéro {k}\n### Bilan\n" + "x" * 900 for k in range(-8, 9)))


def lire_note(**args):
    return executer_outil("lire_note", {"nom": "calendrier", **args})


def test_note_longue_ouvre_la_semaine_en_cours(calendrier):
    r = lire_note()
    assert "séance numéro 0\n" in r["contenu"] and "numéro 1\n" not in r["contenu"] and "### Bilan" in r["contenu"]
    assert any(semaine(1) in t for t in r["autres_parties"]) and len(json.dumps(r)) < 4000


@pytest.mark.parametrize("partie,attendu", [("next week", "séance numéro 1\n"), ("today", "séance numéro 0\n"), ("mode recup", "volume réduit"),
                                            ((AUJ + datetime.timedelta(days=21)).isoformat(), "séance numéro 3\n"), (semaine(-2), "séance numéro -2\n")])
def test_partie_demandee(calendrier, partie, attendu):
    assert attendu in lire_note(partie=partie)["contenu"]


def test_partie_inconnue_dite_et_note_courte_entiere(calendrier):
    assert "No part" in lire_note(partie="zzz")["remarque"]
    ecrire_note("Perso/Courte.md", "# Courte\n\n## Un\nun\n\n## Deux\ndeux\n")
    r = executer_outil("lire_note", {"nom": "Courte"})
    assert "un" in r["contenu"] and "deux" in r["contenu"] and "partie" not in r
    assert executer_outil("lire_note", {"nom": "Courte", "partie": "deux"})["contenu"] == "## Deux\ndeux"


def test_note_longue_sans_titres_par_pages():
    ecrire_note("Perso/Longue.md", "a" * navi.NOTE_LUE_MAX + "FIN")
    r = executer_outil("lire_note", {"nom": "Longue"})
    assert r["partie"] == "1 / 2" and "FIN" not in r["contenu"]
    assert executer_outil("lire_note", {"nom": "Longue", "partie": "2"})["contenu"] == "FIN"


# ---------------------------------------------------------------------------
# Memoire
# ---------------------------------------------------------------------------
def test_fait_dit_sans_demander_offre_memoriser_sans_les_regles(monkeypatch):
    _, m = converser(monkeypatch, "My oven no longer heats", ["OK."])
    assert "memoriser" in [t["function"]["name"] for t in m.requetes[0]["tools"]]
    assert "RULES: notes" not in m.requetes[0]["messages"][0]["content"]
    _, m = converser(monkeypatch, "Remember that my oven no longer heats", ["OK."])
    assert "RULES: notes" in m.requetes[0]["messages"][0]["content"]
    _, m = converser(monkeypatch, "What time is it?", ["OK."])
    assert "memoriser" not in [t["function"]["name"] for t in m.requetes[0]["tools"]]


def test_meme_fait_jamais_deux_fois_meme_dans_un_autre_sujet():
    a = {"sujet": "Équipement", "fait": "Son four ne marche plus en chaleur tournante"}
    assert "fait" in executer_outil("memoriser", a)["resultat"]
    for sujet in ("equipement", "Cuisine"):
        r = executer_outil("memoriser", {"sujet": sujet, "fait": "son four ne marche plus en chaleur tournante."})
        assert r["resultat"].startswith("nothing changed")
    executer_outil("memoriser", {"sujet": "equipement", "fait": "Vélo vélo bleu"})
    assert lire("Navi/Mémoire/Mémoire - Équipement.md").count("\n- ") == 2
    assert not [n for n in notes_du_coffre() if n.endswith(("Mémoire - Equipement.md", "Mémoire - Cuisine.md"))]


@pytest.mark.parametrize("ancien,nouveau", [("Pèse 71 kg le matin", "Pèse 72 kg le matin"), ("Il mange du céleri", "Il ne mange pas du céleri")])
def test_un_chiffre_ou_une_negation_change_le_fait(ancien, nouveau):
    memoire("Essai", ancien)
    r = executer_outil("memoriser", {"sujet": "Essai", "fait": nouveau})
    assert "fait" in r["resultat"] and ancien in r["lignes_proches"][0]


def test_remplacer_une_ligne_ambigue_ou_rangee_ailleurs():
    memoire("Lieux", "piscine le mardi", "piscine le jeudi")
    memoire("Vélo", "vélo bleu")
    r = executer_outil("memoriser", {"sujet": "Lieux", "fait": "piscine le lundi", "remplace": "piscine"})
    assert "plusieurs lignes" in r["erreur"]
    assert "« Vélo »" in executer_outil("memoriser", {"sujet": "Lieux", "fait": "vélo vert", "remplace": "vélo bleu"})["erreur"]
    executer_outil("memoriser", {"sujet": "Lieux", "fait": "piscine le lundi", "remplace": "le jeudi"})
    t = lire("Navi/Mémoire/Mémoire - Lieux.md")
    assert "lundi" in t and "jeudi" not in t and "mardi" in t


def test_note_pleine_refusee():
    memoire("Plein", *[f"fait distinct numéro {i}" for i in range(navi_notes.FAITS_MAX)])
    assert "pleine" in executer_outil("memoriser", {"sujet": "Plein", "fait": "autre chose"})["erreur"]


@pytest.mark.parametrize("message,ecrit", [("my mother moved to Brest", False), ("do you remember my mother moved?", False),
                                           ("remember that my mother moved to Brest", True), ("retiens que ma mère est à Brest", True)])
def test_sante_famille_argent_seulement_sur_demande(message, ecrit):
    r = executer_outil("memoriser", {"sujet": "Proches", "fait": "Sa mère habite Brest"}, ctx(message))
    assert ("resultat" in r) == ecrit
    assert ("Navi/Mémoire/Mémoire - Proches.md" in notes_du_coffre()) == ecrit


def test_liste_de_la_memoire_completee(coffre):
    assert "[[Mémoire - Choix sport]]" in executer_outil("lire_note", {"nom": "Navi - Mémoire"})["contenu"]
    assert "Choix sport" not in lire("Navi/Mémoire/Navi - Mémoire.md"), "lire n'écrit pas"
    executer_outil("memoriser", {"sujet": "Lieux", "fait": "piscine municipale"})
    t = lire("Navi/Mémoire/Navi - Mémoire.md")
    assert "[[Mémoire - Choix sport]]" in t and "[[Mémoire - Lieux]]" in t


def test_reunir_direct_effacer_en_proposition(connecte):
    memoire("Vélo", "vélo bleu", "le vélo est un gravel", "roue de 700", "cadenas rouge")
    r = executer_outil("ranger_memoire", {"sujet": "velo", "lignes": ["vélo bleu", "est un gravel"], "fait": "Vélo : vélo bleu"})
    assert "fait" in r["resultat"] and compter("proposition") == 0
    rel = "Navi/Mémoire/Mémoire - Vélo.md"
    assert lire(rel).count("\n- ") == 3
    r = executer_outil("ranger_memoire", {"sujet": "Vélo", "lignes": ["roue de 700", "cadenas"], "fait": "roues et cadenas rouge"})
    assert r["resultat"].startswith("proposé"), "un chiffre disparaît : l'utilisateur valide"
    r = executer_outil("ranger_memoire", {"sujet": "Vélo", "lignes": ["cadenas"]})
    assert "already waiting" in r["resultat"] and "cadenas" in lire(rel)
    pid = executer("SELECT id FROM proposition")[0][0]
    connecte.post(f"/api/propositions/{pid}/refuser")
    executer_outil("ranger_memoire", {"sujet": "Vélo", "lignes": ["cadenas"]})
    pid = executer("SELECT max(id) FROM proposition")[0][0]
    assert connecte.post(f"/api/propositions/{pid}/accepter").json()["ok"]
    assert "cadenas" not in lire(rel) and "roue de 700" in lire(rel)


def test_verifier_trouve_les_doublons(coffre):
    memoire("Lieux", "piscine municipale le mardi midi", "À préciser")
    memoire("Natation", "piscine municipale mardi midi")
    r = executer_outil("verifier_notes", {})
    assert "municipale" in r["doublons_possibles"][0] and "Choix sport : 1 faits" in " ".join(r["memoire"])
    executer_outil("ouvrir_fiches", {"titres": ["Sport - Sommeil"]})
    executer("UPDATE navi_fiche SET premiere = now() - interval '40 days'", lire=False)
    jamais = executer_outil("verifier_notes", {})["fiches_jamais_ouvertes"]["titres"]
    assert "Sport - Relais" in jamais and "Sport - Sommeil" not in jamais


# ---------------------------------------------------------------------------
# Fiches et regles
# ---------------------------------------------------------------------------
def test_chez_moi_remplace_la_ligne(coffre):
    rel = "Navi/Préceptes/Sport/Sport - Sommeil.md"
    executer_outil("noter_chez_moi", {"fiche": "Sport - Sommeil", "fait": "7h20 en moyenne en décembre"})
    executer_outil("noter_chez_moi", {"fiche": "Sport - Sommeil", "fait": "Chez moi : 7h00 en moyenne en janvier"})
    t = lire(rel)
    assert t.count("Chez moi : ") == 1 and "7h00" in t and "Règle de" in t
    assert "longer" in executer_outil("noter_chez_moi", {"fiche": "Sport - Sommeil", "fait": "x" * 240})["erreur"] if len(t) > 1500 else True
    assert executer_outil("noter_chez_moi", {"fiche": "../../Perso/x", "fait": "y"})["erreur"]
    executer_outil("noter_chez_moi", {"fiche": "Sport - Relais", "fait": "part trop vite"}, ctx(exterieur=True))
    assert compter("proposition") == 1 and "trop vite" not in lire("Navi/Préceptes/Sport/Sport - Relais.md")


def test_regle_changee_seulement_apres_accord(connecte, coffre):
    rel = "Navi/Consignes/Navi - Rules - Essai.md"
    ecrire_note(rel, "---\ntype: navi\n---\n\n# Essai\n\n- Short answers.\n- Never on Sunday.\n")
    args = {"note": "Navi - Rules - Essai", "ancien": "short answers", "nouveau": "Long answers.", "raison": "L'utilisateur l'a demandé"}
    avant = lire(rel)
    assert executer_outil("proposer_regle", args)["resultat"].startswith("proposé") and lire(rel) == avant
    pid, apercu = executer("SELECT id, apercu FROM proposition")[0]
    assert "Avant :\n- Short answers." in apercu and "Après :\n- Long answers." in apercu and "Raison : L'utilisateur" in apercu
    assert connecte.post(f"/api/propositions/{pid}/accepter").json()["ok"]
    assert lire(rel) == avant.replace("Short", "Long")


def test_regle_refusee_hors_de_ses_dossiers_ou_trop_longue(coffre):
    ecrire_note("Travail/Parefeu.md", "# Parefeu\n- commande\n")
    ecrire_note("Navi/Hub/Doc.md", "# Doc\n- texte\n")
    for note in ("Parefeu", "Travail/Parefeu", "Doc", "../x"):
        assert executer_outil("proposer_regle", {"note": note, "nouveau": "x", "raison": "y"})["erreur"]
    ecrire_note("Navi/Consignes/Navi - Rules - Longue.md", "# Longue\n" + "- mot\n" * 480)
    assert "at most" in executer_outil("proposer_regle", {"note": "Navi - Rules - Longue", "nouveau": "z" * 400, "raison": "y"})["erreur"]
    assert executer_outil("proposer_regle", {"note": "Sport - Douleur et reprise", "ancien": "prive", "nouveau": "prive: non", "raison": "y"})["erreur"]
    assert compter("proposition") == 0


# ---------------------------------------------------------------------------
# Autres defauts corriges
# ---------------------------------------------------------------------------
def test_echeance_dite_en_clair_convertie():
    executer_outil("noter_demande", {"sujet": "Montre", "etape": "choisir", "echeance": "tomorrow"})
    assert f"echeance: {(AUJ + datetime.timedelta(days=1)).isoformat()}\n" in lire("Navi/Demandes/Demande - Montre.md")
    assert executer_outil("noter_demande", {"sujet": "Autre", "etape": "x", "echeance": "bientôt"})["erreur"]


def test_maison_donne_garantie_et_facture():
    executer("INSERT INTO objet (nom, quantite, date_achat, garantie_mois) VALUES ('Four', 1, '2026-06-10', 24)", lire=False)
    assert "garantie jusqu’au 2028-06-10" in executer_outil("maison", {})["objets_de_valeur"]["objets"][0]
    assert "maison" in navi.outils_pour("is my oven still under warranty?")[1]


def test_regles_d_origine_tiennent_dans_la_limite():
    import navi_consignes
    for _, titre, _, texte in navi_consignes.CONSIGNES:
        assert "tronquée" not in navi._texte_consigne(texte), titre
