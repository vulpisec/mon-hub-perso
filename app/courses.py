"""courses.py — Liste de courses.

  - Ajout a la main (nom, quantite et unite facultatives).
  - Ajout depuis une recette, pour un nombre de portions : chaque ingredient
    est converti en grammes, puis on deduit ce qui est deja au frigo quand le
    produit y est reconnu (meme nom principal, quantite en g/kg ou mL/L).
    Les articles identiques non coches sont regroupes (quantites additionnees).
  - On coche en faisant les courses, puis « Terminer » : les articles coches
    quittent la liste (corbeille) et peuvent etre ranges directement au frigo.
"""
from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
from commun import _f, _lire_nombre
import corbeille
from cuisine import _normaliser

router = APIRouter()

UNITES = ("g", "kg", "mL", "L", "unité")
EN_GRAMMES = {"g": 1, "kg": 1000, "mL": 1, "L": 1000}    # mL et L : approximation 1 mL ≈ 1 g


def _principal(nom):
    """Nom principal comparable : avant la premiere virgule, sans accents, sans pluriel.
    « Pomme de terre, sans peau, crue » et « Pommes de terre » -> « pomme de terre »."""
    base = _normaliser((nom or "").split(",")[0]).strip()
    mots = [m[:-1] if len(m) > 3 and m.endswith(("s", "x")) else m for m in base.split()]
    return " ".join(mots)


def _joli(nom):
    base = (nom or "").split(",")[0].strip()
    return base[:1].upper() + base[1:]


def _ligne(r):
    return {"id": r[0], "nom": r[1], "quantite": _f(r[2]), "unite": r[3], "note": r[4], "coche": r[5],
            "source": r[6], "cree_le": r[7].isoformat()}


_COLS = "id, nom, quantite, unite, note, coche, source, cree_le"


@router.get("/api/courses")
def courses_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM courses_article ORDER BY coche, cree_le, id")
        articles = [_ligne(r) for r in cur.fetchall()]
    return {"articles": articles, "nb_restants": sum(1 for a in articles if not a["coche"])}


@router.post("/api/courses")
def courses_ajouter(payload: dict = Body(...)):
    nom = " ".join((payload.get("nom") or "").split())[:120]
    if not nom:
        raise HTTPException(400, "Indique ce qu'il faut acheter.")
    q = _lire_nombre(payload.get("quantite"))
    unite = payload.get("unite") if payload.get("unite") in UNITES else None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO courses_article (nom, quantite, unite) VALUES (%s,%s,%s) RETURNING {_COLS}",
                    (nom, q if q and q > 0 else None, unite if q else None))
        r = cur.fetchone()
        conn.commit()
    return _ligne(r)


@router.patch("/api/courses/{article_id}")
def courses_modifier(article_id: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "coche" in payload:
        champs += ["coche=%s", "coche_le=CASE WHEN %s THEN now() ELSE NULL END"]
        valeurs += [bool(payload["coche"]), bool(payload["coche"])]
    if "nom" in payload:
        nom = " ".join((payload.get("nom") or "").split())[:120]
        if nom:
            champs.append("nom=%s"); valeurs.append(nom)
    if "quantite" in payload:
        q = _lire_nombre(payload.get("quantite"))
        champs.append("quantite=%s"); valeurs.append(q if q and q > 0 else None)
    if "unite" in payload:
        champs.append("unite=%s"); valeurs.append(payload["unite"] if payload.get("unite") in UNITES else None)
    if not champs:
        raise HTTPException(400, "Rien à mettre à jour.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE courses_article SET {', '.join(champs)} WHERE id=%s RETURNING {_COLS}",
                    valeurs + [article_id])
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(404, "Article introuvable.")
    return _ligne(r)


@router.delete("/api/courses/{article_id}")
def courses_supprimer(article_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM courses_article WHERE id=%s", (article_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "courses", f"Article de courses « {r[0]} »", [("courses_article", [article_id])],
                             acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM courses_article WHERE id=%s", (article_id,))
        conn.commit()
    return {"ok": True}


@router.post("/api/courses/depuis-recette")
def courses_depuis_recette(payload: dict = Body(...)):
    """Ajoute les ingredients d'une recette pour N portions, moins ce qui est au frigo."""
    try:
        rid = int(payload.get("recette_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Recette manquante.")
    portions = _lire_nombre(payload.get("portions"), None)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, portions FROM recette WHERE id=%s", (rid,))
        rec = cur.fetchone()
        if not rec:
            raise HTTPException(404, "Recette introuvable.")
        facteur = (portions / rec[1]) if portions and portions > 0 and rec[1] else 1.0
        cur.execute("SELECT nom, grammes FROM recette_ingredient WHERE recette_id=%s ORDER BY id", (rid,))
        ingredients = cur.fetchall()
        if not ingredients:
            raise HTTPException(400, "Cette recette n'a pas d'ingrédient.")
        # Ce qui est deja au frigo, par nom principal.
        cur.execute("SELECT nom, quantite, unite FROM stock")
        frigo = {}
        for nom, q, u in cur.fetchall():
            frigo.setdefault(_principal(nom), []).append((float(q or 0), u))
        # Articles deja sur la liste (non coches), pour regrouper.
        cur.execute("SELECT id, nom, quantite, unite, note FROM courses_article WHERE NOT coche")
        existants = {}
        for aid, nom, q, u, note in cur.fetchall():
            existants[(_principal(nom), u)] = (aid, float(q) if q is not None else None, note)

        ajoutes, regroupes, deduits, au_frigo = 0, 0, [], []
        for nom, grammes in ingredients:
            cle = _principal(nom)
            besoin = round(float(grammes or 0) * facteur)
            dispo_g, unites_frigo = 0.0, 0.0
            for q, u in frigo.get(cle, []):
                if u in EN_GRAMMES:
                    dispo_g += q * EN_GRAMMES[u]
                else:
                    unites_frigo += q
            note = f"pour : {rec[0]}"
            if dispo_g > 0:
                pris = min(dispo_g, besoin)
                besoin -= round(pris)
                frigo[cle] = [(max(0.0, dispo_g - pris), "g")]   # le reste servira a l'ingredient suivant
                deduits.append(f"{_joli(nom)} : {round(pris)} g déjà au frigo")
            elif unites_frigo:
                note += f" · au frigo : {unites_frigo:g} unité(s), à vérifier"
            if besoin <= 0:
                au_frigo.append(_joli(nom))
                continue
            if (cle, "g") in existants:
                aid, q, ancienne = existants[(cle, "g")]
                nouvelle = (q or 0) + besoin
                note_fusion = ancienne if rec[0] in (ancienne or "") else ((ancienne + ", " + rec[0]) if ancienne else note)
                cur.execute("UPDATE courses_article SET quantite=%s, note=%s WHERE id=%s", (nouvelle, note_fusion, aid))
                existants[(cle, "g")] = (aid, nouvelle, note_fusion)
                regroupes += 1
            else:
                cur.execute("INSERT INTO courses_article (nom, quantite, unite, note, source) VALUES (%s,%s,'g',%s,%s) "
                            "RETURNING id", (_joli(nom), besoin, note, f"recette:{rid}"))
                existants[(cle, "g")] = (cur.fetchone()[0], float(besoin), note)
                ajoutes += 1
        conn.commit()
    return {"recette": rec[0], "portions": portions or rec[1], "ajoutes": ajoutes, "regroupes": regroupes,
            "deduits": deduits, "deja_au_frigo": au_frigo}


@router.post("/api/courses/terminer")
def courses_terminer(request: Request, payload: dict = Body(default={})):
    """Retire les articles coches de la liste ; avec ranger=true, ils sont ajoutes au frigo."""
    ranger = bool(payload.get("ranger"))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, quantite, unite FROM courses_article WHERE coche ORDER BY id")
        coches = cur.fetchall()
        if not coches:
            return {"retires": 0, "ranges": 0}
        if ranger:
            for _, nom, q, u in coches:
                cur.execute("INSERT INTO stock (nom, quantite, unite) VALUES (%s,%s,%s)",
                            (nom, float(q) if q else 1, u if u in UNITES else "unité"))
        ids = [c[0] for c in coches]
        corbeille.mettre(cur, "courses", f"Courses terminées ({len(ids)} article{'s' if len(ids) > 1 else ''}"
                         + (", rangés au frigo)" if ranger else ")"), [("courses_article", ids)],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM courses_article WHERE id = ANY(%s)", (ids,))
        conn.commit()
    return {"retires": len(coches), "ranges": len(coches) if ranger else 0}
