"""cuisine_auto.py — Automatismes de la cuisine.

« J'ai cuisiné » : un clic sur une recette retire ses ingredients du frigo
(au prorata des portions cuisinees) et ajoute ce que tu as mange a tes macros
du jour. Les produits epuises vont a la corbeille (restaurables 30 jours).

Produits essentiels : les produits de base a ne jamais manquer (lait, oeufs,
cafe...). Quand ce qu'il en reste au frigo descend au seuil choisi (0 par
defaut = plus rien), ils s'ajoutent seuls a la liste de courses (une seule fois
tant qu'ils y sont). Verification apres chaque recette cuisinee, a chaque
modification du frigo, et toutes les 15 minutes.
"""
import datetime
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
from commun import _f, _lire_nombre
import corbeille
from courses import _principal, _joli, EN_GRAMMES, UNITES

router = APIRouter()
_verrou = threading.Lock()


# ---------------------------------------------------------------------------
# Produits essentiels
# ---------------------------------------------------------------------------
def _quantite_au_frigo(cur, principal, unite):
    """Ce qu'il reste au frigo pour ce produit, dans l'unite de l'essentiel (g pour g/kg/mL/L)."""
    cur.execute("SELECT nom, quantite, unite FROM stock")
    total, trouve = 0.0, False
    for nom, q, u in cur.fetchall():
        if _principal(nom) != principal:
            continue
        trouve = True
        q = float(q or 0)
        if unite in EN_GRAMMES and u in EN_GRAMMES:
            total += q * EN_GRAMMES[u] / EN_GRAMMES[unite]
        elif unite not in EN_GRAMMES and u not in EN_GRAMMES:
            total += q
        else:
            total += q if q else 0      # unites differentes : on compte « present » sans conversion
    return total, trouve


def verifier_essentiels():
    """Ajoute aux courses les essentiels sous leur seuil. Renvoie la liste des noms ajoutes."""
    ajoutes = []
    with _verrou, connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, seuil, unite, a_acheter FROM essentiel ORDER BY id")
        essentiels = cur.fetchall()
        if not essentiels:
            return []
        cur.execute("SELECT nom FROM courses_article WHERE NOT coche")
        sur_liste = {_principal(r[0]) for r in cur.fetchall()}
        for eid, nom, seuil, unite, a_acheter in essentiels:
            p = _principal(nom)
            if p in sur_liste:
                continue
            reste, _ = _quantite_au_frigo(cur, p, unite or "unité")
            if reste > float(seuil or 0):
                continue
            cur.execute("INSERT INTO courses_article (nom, quantite, unite, note, source) VALUES (%s,%s,%s,%s,'essentiel')",
                        (_joli(nom), a_acheter, unite if a_acheter else None, "produit essentiel"))
            sur_liste.add(p)
            ajoutes.append(_joli(nom))
        conn.commit()
    if ajoutes:
        print("Courses : essentiels ajoutes :", ", ".join(ajoutes))
    return ajoutes


def verifier_essentiels_sans_erreur():
    try:
        return verifier_essentiels()
    except Exception as e:
        print("Courses : verification des essentiels impossible :", e)
        return []


def boucle():
    time.sleep(40)
    while True:
        verifier_essentiels_sans_erreur()
        time.sleep(15 * 60)


def _ligne_essentiel(cur, r):
    reste, trouve = _quantite_au_frigo(cur, _principal(r[1]), r[3] or "unité")
    return {"id": r[0], "nom": r[1], "seuil": _f(r[2]), "unite": r[3], "a_acheter": _f(r[4]),
            "au_frigo": round(reste, 3) if trouve else 0}


@router.get("/api/essentiels")
def essentiels_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, seuil, unite, a_acheter FROM essentiel ORDER BY nom")
        lignes = cur.fetchall()
        return [_ligne_essentiel(cur, r) for r in lignes]


@router.post("/api/essentiels")
def essentiels_ajouter(payload: dict = Body(...)):
    nom = _joli(" ".join((payload.get("nom") or "").split())[:80])
    if not nom:
        raise HTTPException(400, "Indique le produit (ex. Lait).")
    unite = payload.get("unite") if payload.get("unite") in UNITES else "unité"
    seuil = _lire_nombre(payload.get("seuil"), 0) or 0
    a_acheter = _lire_nombre(payload.get("a_acheter"))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom FROM essentiel")
        for eid, n in cur.fetchall():
            if _principal(n) == _principal(nom):
                raise HTTPException(409, f"« {n} » est déjà dans les essentiels.")
        cur.execute("INSERT INTO essentiel (nom, seuil, unite, a_acheter) VALUES (%s,%s,%s,%s) RETURNING id",
                    (nom, max(0, seuil), unite, a_acheter if a_acheter and a_acheter > 0 else None))
        eid = cur.fetchone()[0]
        conn.commit()
    ajoutes = verifier_essentiels_sans_erreur()
    return {"id": eid, "ajoutes_aux_courses": ajoutes}


@router.delete("/api/essentiels/{eid}")
def essentiels_supprimer(eid: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM essentiel WHERE id=%s FOR UPDATE", (eid,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Produit essentiel introuvable.")
        corbeille.mettre(cur, "courses", f"Produit essentiel « {r[0]} »", [("essentiel", [eid])],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM essentiel WHERE id=%s", (eid,))
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# « J'ai cuisiné »
# ---------------------------------------------------------------------------
@router.post("/api/recettes/{recette_id}/cuisinee")
def recette_cuisinee(recette_id: int, request: Request, payload: dict = Body(default={})):
    """portions_cuisinees : retirees du frigo ; portions_mangees : ajoutees aux macros du jour (0 = rien).
    jour (facultatif) : jour du repas au journal, aujourd'hui sinon (menu de la semaine, lot 62)."""
    try:
        jour = datetime.date.fromisoformat(str(payload["jour"])[:10]) if payload.get("jour") else datetime.date.today()
    except ValueError:
        raise HTTPException(400, "Date invalide (AAAA-MM-JJ).")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, portions FROM recette WHERE id=%s", (recette_id,))
        rec = cur.fetchone()
        if not rec:
            raise HTTPException(404, "Recette introuvable.")
        nom_rec, portions_rec = rec[0], rec[1] or 1
        cuisinees = _lire_nombre(payload.get("portions_cuisinees"), portions_rec) or portions_rec
        mangees = _lire_nombre(payload.get("portions_mangees"), 1)
        mangees = 0 if mangees is None else max(0.0, mangees)
        if cuisinees <= 0:
            raise HTTPException(400, "Nombre de portions invalide.")
        facteur = cuisinees / portions_rec
        cur.execute("SELECT nom, grammes, kcal, proteines, glucides, lipides FROM recette_ingredient "
                    "WHERE recette_id=%s ORDER BY id", (recette_id,))
        ingredients = cur.fetchall()
        cur.execute("SELECT id, nom, quantite, unite, poids_unite_g FROM stock ORDER BY date_peremption ASC NULLS LAST, id")
        # Dernier element : grammes pour 1 dans l'unite du stock ; None = unite au poids inconnu (lot 62 : « 6 oeufs »
        # dont le poids est connu sont maintenant retires).
        stock = [[sid, n, float(q or 0), u, EN_GRAMMES.get(u) or (float(p) if p else None)] for sid, n, q, u, p in cur.fetchall()]

        retires, a_verifier, absents, epuises = [], [], [], []
        for nom, grammes, *_ in ingredients:
            p = _principal(nom)
            besoin = float(grammes or 0) * facteur
            lignes = [s for s in stock if _principal(s[1]) == p]
            if not lignes:
                absents.append(_joli(nom))
                continue
            pris_g = 0.0
            for s in lignes:            # d'abord ce qui perime le plus tot
                if besoin <= 0:
                    break
                if not s[4]:                    # compte en unites : on ne devine pas le poids
                    a_verifier.append(_joli(nom))
                    continue
                dispo_g = s[2] * s[4]
                pris = min(dispo_g, besoin)
                besoin -= pris
                pris_g += pris
                s[2] = round((dispo_g - pris) / s[4], 3)
                if s[2] <= 0:
                    epuises.append(s[0])
                else:
                    cur.execute("UPDATE stock SET quantite=%s WHERE id=%s", (s[2], s[0]))
            if pris_g > 0:
                retires.append(f"{_joli(nom)} : {round(pris_g)} g")
        if epuises:
            corbeille.mettre(cur, "frigo", f"Épuisé en cuisinant « {nom_rec} » ({len(epuises)} produit(s))",
                             [("stock", epuises)], acteur=corbeille.acteur_de(request))
            cur.execute("DELETE FROM stock WHERE id = ANY(%s)", (epuises,))

        # Macros de ce qui a ete mange (valeurs des ingredients pour 100 g).
        entree = None
        if mangees > 0:
            tot = {"kcal": 0.0, "proteines": 0.0, "glucides": 0.0, "lipides": 0.0}
            for nom, grammes, kcal, prot, gluc, lip in ingredients:
                fac = float(grammes or 0) / 100.0 * mangees / portions_rec
                for k, v in zip(tot, (kcal, prot, gluc, lip)):
                    tot[k] += float(v or 0) * fac
            cur.execute("""INSERT INTO journal_alim (jour, nom, detail, kcal, proteines, glucides, lipides)
                           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (jour, nom_rec, f"{mangees:g} portion(s) · recette", round(tot["kcal"], 1), round(tot["proteines"], 1),
                         round(tot["glucides"], 1), round(tot["lipides"], 1)))
            entree = {"id": cur.fetchone()[0], **{k: round(v, 1) for k, v in tot.items()}}
        conn.commit()
    ajoutes = verifier_essentiels_sans_erreur()
    return {"recette": nom_rec, "portions_cuisinees": cuisinees, "retires": retires,
            "absents": absents, "a_verifier": sorted(set(a_verifier)), "epuises": len(epuises),
            "journal": entree, "ajoutes_aux_courses": ajoutes}
