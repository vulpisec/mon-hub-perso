"""Empreintes du code (etapes de migrations) et liste des routes, pour les tests anti-regression.

L'empreinte d'une etape ignore les commentaires, les lignes vides et la mise en page :
seul un vrai changement du code la modifie.
"""
import hashlib
import inspect
import io
import textwrap
import tokenize

IGNORES = {tokenize.COMMENT, tokenize.NL, tokenize.ENCODING, tokenize.ENDMARKER}


def empreinte_etape(fonction):
    source = textwrap.dedent(inspect.getsource(fonction))
    # On saute le decorateur et la ligne « def » : numero et description ne comptent pas.
    lignes = source.splitlines(keepends=True)
    debut = next(i for i, l in enumerate(lignes) if l.lstrip().startswith("def "))
    corps = textwrap.dedent("".join(lignes[debut + 1:]))
    morceaux = []
    for jeton in tokenize.generate_tokens(io.StringIO(corps).readline):
        if jeton.type in IGNORES:
            continue
        if jeton.type == tokenize.NEWLINE:
            morceaux.append("\n")
        elif jeton.type == tokenize.INDENT:
            morceaux.append("<INDENT>")
        elif jeton.type == tokenize.DEDENT:
            morceaux.append("<DEDENT>")
        else:
            morceaux.append(jeton.string)
    return hashlib.sha256(" ".join(morceaux).encode("utf-8")).hexdigest()


def routes(app):
    """{"GET /api/objets", ...} : toutes les routes enregistrees par les modules.

    Selon la version de FastAPI, app.routes contient les routes elles-memes, ou (versions
    recentes) un objet par routeur inclus : on descend dans les deux cas."""
    out = set()

    def parcourir(liste, prefixe=""):
        for r in liste:
            inclus = getattr(r, "original_router", None)
            if inclus is not None:
                contexte = getattr(r, "include_context", None)
                parcourir(inclus.routes, prefixe + (getattr(contexte, "prefix", "") or ""))
                continue
            methodes = getattr(r, "methods", None)
            if not methodes or not hasattr(r, "path"):
                continue
            for m in methodes:
                if m != "HEAD":
                    out.add(f"{m} {prefixe}{r.path}")
    parcourir(app.routes)
    return out
