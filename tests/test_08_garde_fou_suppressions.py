"""3. Protection des donnees — garde-fou global : aucune suppression de donnees sans corbeille.

Le test lit le code source de tous les modules du hub. Chaque « DELETE FROM <table> » doit :
  - soit se trouver dans une fonction qui appelle corbeille.mettre (la suppression passe par la corbeille) ;
  - soit viser une table technique (session, cache, journal, copie d'un service exterieur...) ;
  - soit figurer dans la liste blanche des fonctions ci-dessous, avec sa justification.
Une nouvelle suppression directe fait echouer le test : il faut la faire passer par la corbeille,
ou l'ajouter ici en expliquant pourquoi.
"""
import ast
import glob
import os
import re

from conftest import APP_DIR

# Tables techniques : ce qui y est efface n'est pas une donnee saisie par l'utilisateur.
TABLES_TECHNIQUES = {
    "session": "sessions expirées, déconnexion",
    "connexion_demande": "connexions en attente de validation (deux minutes, purge après un jour, lot 69)",
    "code_secours": "codes papier : une nouvelle série remplace l'ancienne (lot 69)",
    "journal_action": "purge du journal après 365 jours",
    "corbeille": "la corbeille elle-même (purge à 30 jours, vidage, restauration)",
    "proposition": "écritures en attente de validation (suivi technique)",
    "navi_ecriture": "historique de ce que Navi a écrit (purge après un an, lot 72)",
    "alerte": "alertes calculées par le hub",
    "message": "messages reçus sur le téléphone, copie gardée 30 jours : l'original reste dans WhatsApp, Instagram ou les SMS (lot 74)",
    "message_fil": "conversations sans plus aucun message (lot 74)",
    "message_photo": "photos des conversations, copie gardée 30 jours comme les messages, ou photo que l'utilisateur renonce à envoyer (lot 87)",
    "message_brouillon": "brouillons de réponse, purge après 30 jours (lot 74)",
    "message_import": "anciens messages importés, effacés dès que Navi les a relus : le fichier d'origine reste à l'utilisateur (lot 77)",
    "message_fait": "propositions pour une fiche, tirées des messages (purge après 30 jours, lot 77) : ce que l'utilisateur note est sur la fiche",
    "notification": "messages déjà envoyés au téléphone (purge après 30 jours, lot 58)",
    "rappel_envoye": "purge des rappels envoyés après 60 jours",
    "evenement_externe": "copie d'un calendrier ICS, remplacée à chaque synchronisation",
    "obsidian_note": "index des notes : les fichiers .md restent la référence (corbeille .trash du coffre)",
    "obsidian_version": "purge de l'historique des notes disparues du coffre",
    "obsidian_import": "suivi technique des imports .zip du coffre",
    "meteo_cache": "cache des prévisions Open-Meteo",
    "meteo_lieu": "cache des lieux géocodés",
    "veille_article": "articles de la veille (purge des anciens)",
    "reseau_evenement": "historique calculé des arrivées et départs des appareils (purge après un an, lot 31)",
    "veille_source": "liste des flux RSS de la veille (réglage)",
    "aliment_ref": "cache Open Food Facts",
    "ciqual": "table de référence CIQUAL (réimportable)",
    "reglage": "réglages (une valeur vide efface le réglage)",
    "montre_compte": "connexion au compte de la montre",
    "montre_sommeil": "copie des données de la montre (resynchronisables)",
    "montre_recharge": "copie des données de la montre (resynchronisables)",
    "montre_activite": "copie des données de la montre (resynchronisables)",
    "montre_entrainement": "copie des données de la montre (resynchronisables)",
    "montre_cardio": "copie des données de la montre (resynchronisables)",
    "appli_sport_compte": "connexion au compte de l'appli de sport",
    "appli_sport_seance": "suivi des séances de l'appli de sport déjà traitées",
    "jeton_api": "jetons d'API (normalement révoqués, pas effacés)",
    "mail": "copie partielle des mails (lot 70) : les originaux restent dans la boite, jamais modifiee",
    "mail_outlook": "connexion Outlook (lot 76) : un jeton retiré ne doit pas rester dans la corbeille",
    "eau_jour": "compteur de verres d'eau du jour",
    "memo": "ancien bloc-notes unique (remplacé par les notes)",
    "schema_version": "suivi des migrations",
}

# Fonctions autorisees a effacer directement, avec la raison (fichier, fonction) -> justification.
EXCEPTIONS = {
    ("cuisine.py", "update_recette"): "modification complète d'une recette : ses ingrédients sont remplacés "
                                      "dans la même transaction (rien n'est perdu en cas d'erreur)",
    ("notes.py", "_garder_version"): "rotation de l'historique d'une note (50 versions au plus)",
}

RE_DELETE = re.compile(r"\bDELETE\s+FROM\s+\"?([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
IGNORES = {"schema.py", "migrations.py", "conftest.py"}


def _appelle_corbeille(noeud):
    for n in ast.walk(noeud):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "mettre"
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "corbeille"):
            return True
    return False


def suppressions(chemin):
    """[(fonction, table, ligne, passe_par_la_corbeille)] pour un fichier source."""
    with open(chemin, encoding="utf-8") as f:
        arbre = ast.parse(f.read())
    out = []

    def visiter(noeud, fonction, avec_corbeille):
        for enfant in ast.iter_child_nodes(noeud):
            if isinstance(enfant, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visiter(enfant, enfant.name, _appelle_corbeille(enfant))
                continue
            if isinstance(enfant, ast.Constant) and isinstance(enfant.value, str):
                for m in RE_DELETE.finditer(enfant.value):
                    out.append((fonction, m.group(1).lower(), enfant.lineno, avec_corbeille))
            visiter(enfant, fonction, avec_corbeille)

    visiter(arbre, "<module>", False)
    return out


def test_aucune_suppression_de_donnees_sans_corbeille():
    fichiers = sorted(p for p in glob.glob(os.path.join(APP_DIR, "*.py")) if os.path.basename(p) not in IGNORES)
    assert len(fichiers) > 10, f"code du hub introuvable dans {APP_DIR}"
    fautes, vues = [], 0
    for chemin in fichiers:
        nom = os.path.basename(chemin)
        for fonction, table, ligne, avec_corbeille in suppressions(chemin):
            vues += 1
            if avec_corbeille or table in TABLES_TECHNIQUES or (nom, fonction) in EXCEPTIONS:
                continue
            fautes.append(f"{nom}:{ligne} {fonction}() efface « {table} » sans corbeille.mettre")
    assert vues > 0, "aucune suppression trouvée : le test ne lit plus le code correctement"
    assert not fautes, "Suppression(s) directe(s) de données :\n  " + "\n  ".join(fautes)


def test_le_detecteur_voit_bien_une_suppression_directe(tmp_path):
    """Controle du test lui-meme sur un faux module."""
    faux = tmp_path / "faux.py"
    faux.write_text('import corbeille\n'
                    'def ok(cur):\n    corbeille.mettre(cur, "x", "y", [])\n    cur.execute("DELETE FROM objet WHERE id=1")\n'
                    'def pas_ok(cur):\n    cur.execute(f"DELETE FROM objet WHERE id={1}")\n', encoding="utf-8")
    trouve = {(f, t, c) for f, t, _, c in suppressions(str(faux))}
    assert trouve == {("ok", "objet", True), ("pas_ok", "objet", False)}
