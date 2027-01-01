"""Genere les references des tests anti-regression (lance par « tests-hub.sh references »).

  python tests/generer_references.py routes       -> liste des routes (ecrite sur la sortie)
  python tests/generer_references.py migrations   -> empreintes des etapes (ecrites sur la sortie)

Les empreintes deja enregistrees ne sont JAMAIS remplacees : seules les nouvelles etapes sont
ajoutees. C'est ce qui permet de detecter une etape deja appliquee modifiee par erreur.
"""
import json
import os
import sys

ICI = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(ICI)
sys.path.insert(0, APP)
sys.path.insert(0, ICI)
os.chdir(APP)

import empreintes  # noqa: E402


def routes():
    import main
    print("# Routes du hub (référence des tests). Régénérée par « tests-hub.sh references ».")
    for r in sorted(empreintes.routes(main.app)):
        print(r)


def migrations_():
    import migrations
    chemin = os.path.join(ICI, "reference", "empreintes_migrations.json")
    ref = {"etapes": {}}
    if os.path.exists(chemin):
        with open(chemin, encoding="utf-8") as f:
            ref = json.load(f)
    ajoutees = []
    for numero, _, fonction in migrations.ETAPES:
        if str(numero) not in ref["etapes"]:
            ref["etapes"][str(numero)] = empreintes.empreinte_etape(fonction)
            ajoutees.append(numero)
    ref["python"] = f"{sys.version_info.major}.{sys.version_info.minor}"
    print(json.dumps(ref, indent=2, sort_keys=True))
    print(f"Empreintes ajoutées : {ajoutees or 'aucune'}", file=sys.stderr)


if __name__ == "__main__":
    {"routes": routes, "migrations": migrations_}[sys.argv[1]]()
