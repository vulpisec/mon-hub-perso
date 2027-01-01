# Architecture

## Vue d'ensemble

```
app/                    application FastAPI, un fichier par domaine
  main.py               assemble les modules, démarre les tâches de fond
  auth.py, acces.py     portier, sessions, jetons, journal
  double_auth.py        second facteur
  migrations.py         schéma de la base, par étapes numérotées
  corbeille.py          toutes les suppressions
  montre*.py            stockage commun, puis un fichier par marque de montre
  appli_sport.py        connecteurs d'applications de sport
  finance_formats.py    lecture des formats de relevés bancaires
  navi*.py              assistante : conversation, outils, prise MCP, relais des modèles
  static/               pages, sans étape de construction
    index.html, js/, css/   hub complet (ordinateur et téléphone)
    m/                      ancienne page téléphone, installable
    tablette/               écran mural du réseau
tests/                  pytest, un fichier par sujet
hermes/                 réglages du moteur d'agent
mesures/                programme isolé qui lit les chiffres de Docker
outils/                 scripts à lancer sur le serveur
Caddyfile, docker-compose.yml, docker-compose.tests.yml, .env.example
```

## Une requête

1. Caddy termine le TLS, ajoute les en-têtes de sécurité et relaie vers `hub-app`.
2. Le portier (`auth.portier`) décide : chemin public, jeton d'API ou session. Il contrôle l'origine des écritures et note l'action au journal.
3. Le module du domaine répond. Il lit et écrit PostgreSQL par `db.connexion()`.

## Choix

**Des modules simples plutôt que des couches.** Un domaine, un fichier Python, un fichier JavaScript. Le SQL est écrit à la main, sans ORM.

**Une base qui avance par étapes.** Chaque changement de schéma est une nouvelle étape de `migrations.py`, appliquée au démarrage dans une transaction. Un test garde l'empreinte de chaque étape déjà publiée : modifier l'une d'elles le fait échouer.

**Une corbeille obligatoire.** `corbeille.mettre()` garde la ligne, ses liens et ses fichiers. Un test lit le code à la recherche de `DELETE FROM` et refuse tout nouveau cas non justifié.

**Le code calcule, le modèle parle.** Totaux, charge, signaux et plans sont calculés en Python. L'assistante les reçoit faits et n'a pas à compter.

**Pas de dépendance côté page.** Trois bibliothèques jointes au dépôt (Leaflet, marked, DOMPurify), aucune étape de compilation. `pages.py` ajoute une empreinte à l'adresse de chaque script et style : le navigateur les garde tant qu'ils ne changent pas.

**Une panne ne se propage pas.** Chaque service extérieur est facultatif. S'il ne répond pas, sa carte le dit et le reste de la page fonctionne.

## Assistante

Deux moteurs au choix :

- **Ollama**, appelé directement par `navi.py`, sur une machine du réseau local ;
- **Hermes**, un agent dans son conteneur. Il joint deux adresses du hub : la prise MCP (`navi_prise.py`) pour ses outils, et le relais (`navi_agent.py`) pour le modèle.

Les règles de conduite sont des notes modifiables, créées au premier démarrage depuis `navi_consignes.py`. Les limites qui comptent (ce qui s'écrit, ce qui sort, ce qui coûte) sont dans le code.

Les valeurs d'entraînement de `debrief.py` (plafond cardiaque, séances par semaine, horaires) sont des exemples à adapter.

## Ajouter un domaine

1. Une étape de plus à la fin de `migrations.py`.
2. Un module avec son `APIRouter`, ajouté dans `main.py`.
3. Une carte dans `index.html`, déclarée dans `js/navigation.js`.
4. Un fichier de tests, puis `outils/tests-hub.sh references` pour enregistrer les nouvelles routes et l'étape.
