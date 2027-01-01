"""cuisine.py — Cuisine : aliments (Open Food Facts, CIQUAL), stock du frigo, recettes, journal des repas, reglages."""
import os, uuid, shutil, datetime, json
import zipfile, unicodedata
import urllib.request, urllib.parse, urllib.error
import xml.etree.ElementTree as ET
from fastapi import APIRouter, Body, UploadFile, File, HTTPException, Request
from fastapi.responses import FileResponse
from db import connexion
import corbeille
from commun import FICHIERS_DIR, _f, _lire_nombre

router = APIRouter()


OFF_UA = "MonHubPerso/1.0 (auto-heberge perso)"


def _off_extrait(p):
    n = p.get("nutriments", {}) or {}
    return {
        "nom": (p.get("product_name") or "").strip(),
        "marque": (p.get("brands") or "").strip(),
        "kcal": _f(n.get("energy-kcal_100g")),
        "proteines": _f(n.get("proteins_100g")),
        "glucides": _f(n.get("carbohydrates_100g")),
        "lipides": _f(n.get("fat_100g")),
        "image": p.get("image_front_small_url"),
        "poids_g": _poids_off(p.get("product_quantity"), p.get("product_quantity_unit")),
        "portion_g": _poids_off(p.get("serving_quantity"), p.get("serving_quantity_unit")),
    }


def _poids_off(valeur, unite):
    """Poids du paquet ou d'une portion (Open Food Facts) en grammes, si l'unite est g ou mL (lot 32)."""
    u = str(unite or "g").strip().lower()
    if u not in ("g", "ml", ""):
        return None
    v = _f(valeur)
    return round(v, 1) if v is not None and 0 < v < 100000 else None


@router.get("/api/aliments/code-barres/{code}")
def aliment_par_code(code: str):
    code = code.strip()
    # 1) cache local
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, marque, kcal, proteines, glucides, lipides, poids_g, portion_g "
                    "FROM aliment_ref WHERE code_barres=%s", (code,))
        row = cur.fetchone()
    if row:
        return {"code_barres": code, "nom": row[0], "marque": row[1],
                "kcal": _f(row[2]), "proteines": _f(row[3]),
                "glucides": _f(row[4]), "lipides": _f(row[5]), "image": None, "source": "cache",
                "poids_g": _f(row[6]), "portion_g": _f(row[7])}
    # 2) Open Food Facts
    url = ("https://world.openfoodfacts.org/api/v2/product/" + urllib.parse.quote(code) +
           ".json?fields=product_name,brands,nutriments,image_front_small_url,"
           "product_quantity,product_quantity_unit,serving_quantity,serving_quantity_unit")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": OFF_UA})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.load(r)
    except Exception:
        raise HTTPException(502, "Open Food Facts injoignable (le serveur a-t-il accès à Internet ?)")
    if data.get("status") != 1:
        raise HTTPException(404, "Produit introuvable dans Open Food Facts")
    res = _off_extrait(data.get("product", {}))
    res["code_barres"] = code
    res["source"] = "openfoodfacts"
    # mise en cache
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO aliment_ref (code_barres, nom, marque, kcal, proteines, glucides, lipides, poids_g, portion_g, maj)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
            ON CONFLICT (code_barres) DO UPDATE SET
              nom=EXCLUDED.nom, marque=EXCLUDED.marque, kcal=EXCLUDED.kcal,
              proteines=EXCLUDED.proteines, glucides=EXCLUDED.glucides,
              lipides=EXCLUDED.lipides, poids_g=EXCLUDED.poids_g, portion_g=EXCLUDED.portion_g, maj=now()
        """, (code, res["nom"], res["marque"], res["kcal"], res["proteines"], res["glucides"], res["lipides"],
              res["poids_g"], res["portion_g"]))
        conn.commit()
    return res


# ----- CIQUAL (ANSES) : aliments bruts -----
def _normaliser(txt):
    """minuscules + sans accents, pour une recherche tolerante ('œuf', 'Poivron'...)."""
    txt = (txt or "").lower().replace("œ", "oe").replace("æ", "ae")
    txt = unicodedata.normalize("NFD", txt)
    return "".join(c for c in txt if unicodedata.category(c) != "Mn")


def _ciqual_val(texte):
    """Teneur CIQUAL -> float : '12,5' / '< 0,5' / 'traces' / '-' / ''."""
    t = (texte or "").strip().lower()
    if not t or t == "-":
        return None
    if t == "traces":
        return 0.0
    t = t.lstrip("<").strip().replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


@router.get("/api/ciqual/status")
def ciqual_status():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM ciqual")
        nb = cur.fetchone()[0]
    return {"nb": nb}


@router.post("/api/ciqual/importer")
def ciqual_importer(file: UploadFile = File(...)):
    """Importe le ZIP XML officiel de la table CIQUAL (ANSES).
    Le ZIP contient alim_*.xml (noms), const_*.xml (definitions des constituants)
    et compo_*.xml (teneurs par aliment x constituant).
    Lecture tolerante : balises insensibles a la casse, libelles variables selon les editions."""
    try:
        zf = zipfile.ZipFile(file.file)
    except zipfile.BadZipFile:
        raise HTTPException(400, "Ce fichier n'est pas un ZIP. Télécharge la table CIQUAL au format XML puis recompresse les .xml en .zip.")

    def _trouver(prefixe, exclure=None):
        for n in zf.namelist():
            base = os.path.basename(n).lower()
            if exclure and base.startswith(exclure):
                continue
            if base.startswith(prefixe) and base.endswith(".xml"):
                return n
        return None

    # alim_grp_*.xml (groupes) commence aussi par "alim" : on l'ecarte explicitement.
    f_alim = _trouver("alim", exclure="alim_grp")
    f_const = _trouver("const")
    f_compo = _trouver("compo")
    if not (f_alim and f_const and f_compo):
        raise HTTPException(400, "ZIP incomplet : il faut les fichiers alim_*.xml, const_*.xml et compo_*.xml (ZIP XML officiel CIQUAL). Contenu reçu : " +
                            ", ".join(os.path.basename(n) for n in zf.namelist()))

    def _iter_records(fh):
        """Itere sur les enregistrements XML (ALIM, CONST, COMPO...) sans charger tout
        le fichier en memoire. Renvoie chaque enregistrement en dict
        {balise en minuscules: texte} — insensible a la casse des balises.
        La memoire n'est liberee qu'APRES lecture complete de l'enregistrement."""
        ctx = ET.iterparse(fh, events=("start", "end"))
        _, root = next(ctx)  # balise racine
        for ev, el in ctx:
            if ev == "end" and el is not root and len(el):
                yield {c.tag.lower().strip(): (c.text or "").strip() for c in el}
                root.clear()

    # 1) Reperer les codes des 4 constituants par leur nom francais (tolerant aux reformulations).
    energies, proteines_c, glucides_c, lipides_c = [], [], [], []
    exemples = []
    with zf.open(f_const) as fh:
        for d in _iter_records(fh):
            code = d.get("const_code", "")
            nom = _normaliser(d.get("const_nom_fr", ""))
            if code and nom:
                if len(exemples) < 15:
                    exemples.append(d.get("const_nom_fr", ""))
                if "energie" in nom and "kcal" in nom:
                    energies.append((code, nom))
                elif nom.startswith("proteines"):
                    proteines_c.append((code, nom))
                elif nom.startswith("glucides"):
                    glucides_c.append((code, nom))
                elif nom.startswith("lipides"):
                    lipides_c.append((code, nom))

    def _choisir(cands, prefere):
        """Prend le candidat contenant le mot-cle prefere, sinon celui au nom le plus court."""
        if not cands:
            return None
        for code, nom in cands:
            if prefere in nom:
                return code
        return min(cands, key=lambda c: len(c[1]))[0]

    codes = {}
    c = _choisir(energies, "reglement")
    if c: codes[c] = "kcal"
    c = _choisir(proteines_c, "6,25") or _choisir(proteines_c, "6.25")
    if c: codes[c] = "proteines"
    c = _choisir(glucides_c, "(")
    if c: codes[c] = "glucides"
    c = _choisir(lipides_c, "(")
    if c: codes[c] = "lipides"
    if len(set(codes.values())) < 4:
        raise HTTPException(400, "Constituants introuvables dans " + os.path.basename(f_const) +
                            ". Premiers noms lus : " + " | ".join(exemples[:10]))

    # 2) Noms des aliments
    alims = {}  # alim_code -> nom francais
    with zf.open(f_alim) as fh:
        for d in _iter_records(fh):
            code = d.get("alim_code", "")
            nom = " ".join(d.get("alim_nom_fr", "").split())
            if code and nom:
                alims[code] = nom
    if not alims:
        raise HTTPException(400, "Aucun aliment lisible dans " + os.path.basename(f_alim) + " : le format a peut-être changé.")

    # 3) Teneurs (gros fichier -> lecture en flux pour ne pas tout charger en memoire)
    macros = {}  # alim_code -> {kcal, proteines, glucides, lipides}
    with zf.open(f_compo) as fh:
        for d in _iter_records(fh):
            cle = codes.get(d.get("const_code", ""))
            if cle:
                ac = d.get("alim_code", "")
                if ac in alims:
                    macros.setdefault(ac, {})[cle] = _ciqual_val(d.get("teneur"))

    lignes = []
    for ac, nom in alims.items():
        m = macros.get(ac, {})
        try:
            code_int = int(ac)
        except ValueError:
            continue
        lignes.append((code_int, nom, _normaliser(nom),
                       m.get("kcal"), m.get("proteines"), m.get("glucides"), m.get("lipides")))
    if not lignes:
        raise HTTPException(400, "Aucun aliment lisible dans ce fichier.")

    with connexion() as conn, conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO ciqual (alim_code, nom, nom_normalise, kcal, proteines, glucides, lipides, maj)
            VALUES (%s,%s,%s,%s,%s,%s,%s, now())
            ON CONFLICT (alim_code) DO UPDATE SET
              nom=EXCLUDED.nom, nom_normalise=EXCLUDED.nom_normalise, kcal=EXCLUDED.kcal,
              proteines=EXCLUDED.proteines, glucides=EXCLUDED.glucides,
              lipides=EXCLUDED.lipides, maj=now()
        """, lignes)
        conn.commit()
    return {"importes": len(lignes)}


def _ciqual_recherche(q, limite=8):
    """Recherche locale, insensible aux accents ; tous les mots doivent apparaitre."""
    mots = [m for m in _normaliser(q).split() if m]
    if not mots:
        return []
    cond = " AND ".join(["nom_normalise LIKE %s"] * len(mots))
    params = ["%" + m + "%" for m in mots]
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT nom, kcal, proteines, glucides, lipides FROM ciqual WHERE " + cond +
            " ORDER BY (CASE WHEN nom_normalise LIKE %s THEN 0 ELSE 1 END), length(nom) LIMIT %s",
            params + [mots[0] + "%", limite])
        rows = cur.fetchall()
    return [{"nom": r[0], "marque": "CIQUAL",
             "kcal": _f(r[1]), "proteines": _f(r[2]),
             "glucides": _f(r[3]), "lipides": _f(r[4]),
             "image": None, "code_barres": ""} for r in rows]


@router.get("/api/aliments/recherche")
def aliment_recherche(q: str, source: str = ""):
    """source : « local » = base CIQUAL seule (reponse immediate), « off » = Open Food Facts seul
    (plusieurs secondes parfois), vide = les deux. La page demande les deux separement (lot 40)."""
    q = (q or "").strip()
    if not q:
        return []
    if source == "local":
        return _ciqual_recherche(q)
    # 1) CIQUAL en premier : aliments bruts (riz, poivron, oeuf, farine...)
    resultats = [] if source == "off" else _ciqual_recherche(q)
    # 2) Open Food Facts en complement (produits emballes). S'il est injoignable
    #    mais que CIQUAL a repondu, on renvoie quand meme les resultats locaux.
    url = ("https://world.openfoodfacts.org/cgi/search.pl?search_terms=" +
           urllib.parse.quote(q) +
           "&search_simple=1&action=process&json=1&page_size=12"
           "&fields=code,product_name,brands,nutriments,product_quantity,product_quantity_unit,"
           "serving_quantity,serving_quantity_unit")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": OFF_UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
    except Exception:
        if resultats:
            return resultats
        raise HTTPException(502, "Open Food Facts injoignable (le serveur a-t-il accès à Internet ?)")
    for p in data.get("products", []):
        nom = (p.get("product_name") or "").strip()
        if not nom:
            continue
        e = _off_extrait(p)
        e["code_barres"] = p.get("code") or ""
        resultats.append(e)
    return resultats


@router.get("/api/stock")
def list_stock():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, nom, quantite, unite, date_peremption, code_barres, marque,
                   kcal, proteines, glucides, lipides, created_at, poids_unite_g
            FROM stock
            ORDER BY date_peremption ASC NULLS LAST, created_at DESC
        """)
        rows = cur.fetchall()
    return [{
        "id": r[0], "nom": r[1], "quantite": _f(r[2]), "unite": r[3],
        "date_peremption": r[4].isoformat() if r[4] else None,
        "code_barres": r[5], "marque": r[6],
        "kcal": _f(r[7]), "proteines": _f(r[8]), "glucides": _f(r[9]), "lipides": _f(r[10]),
        "created_at": r[11].isoformat(), "poids_unite_g": _f(r[12]),
    } for r in rows]


@router.post("/api/stock")
def create_stock(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de l'aliment est vide")
    quantite = _lire_nombre(payload.get("quantite"), 1) or 1
    unite = (payload.get("unite") or "unité").strip() or "unité"
    code_barres = (payload.get("code_barres") or "").strip() or None
    marque = (payload.get("marque") or "").strip() or None
    date_str = payload.get("date_peremption")
    date_per = None
    if date_str:
        try:
            date_per = datetime.date.fromisoformat(str(date_str)[:10])
        except ValueError:
            date_per = None
    kcal = _lire_nombre(payload.get("kcal"))
    prot = _lire_nombre(payload.get("proteines"))
    gluc = _lire_nombre(payload.get("glucides"))
    lip = _lire_nombre(payload.get("lipides"))
    poids = _lire_nombre(payload.get("poids_unite_g"))
    poids = poids if poids and poids > 0 else None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO stock (nom, quantite, unite, date_peremption, code_barres, marque,
                               kcal, proteines, glucides, lipides, poids_unite_g)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (nom, quantite, unite, date_per, code_barres, marque, kcal, prot, gluc, lip, poids))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id}


@router.patch("/api/stock/{stock_id}")
def update_stock(stock_id: int, payload: dict = Body(...)):
    champs, valeurs = [], []
    if "quantite" in payload:
        q = _lire_nombre(payload["quantite"])
        if q is not None and q >= 0:
            champs.append("quantite=%s"); valeurs.append(q)
    if "unite" in payload:
        u = (payload.get("unite") or "").strip()
        if u:
            champs.append("unite=%s"); valeurs.append(u)
    if "date_peremption" in payload:
        ds = payload.get("date_peremption")
        if ds:
            try:
                champs.append("date_peremption=%s")
                valeurs.append(datetime.date.fromisoformat(str(ds)[:10]))
            except ValueError:
                pass
        else:
            champs.append("date_peremption=%s"); valeurs.append(None)
    if "poids_unite_g" in payload:
        pu = _lire_nombre(payload.get("poids_unite_g"))
        champs.append("poids_unite_g=%s"); valeurs.append(pu if pu and pu > 0 else None)
    if not champs:
        raise HTTPException(400, "Rien a mettre a jour")
    valeurs.append(stock_id)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE stock SET {', '.join(champs)} WHERE id=%s", valeurs)
        conn.commit()
    _essentiels()
    return {"ok": True}


@router.delete("/api/stock/{stock_id}")
def delete_stock(stock_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM stock WHERE id=%s", (stock_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "frigo", f"Aliment « {r[0]} »", [("stock", [stock_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM stock WHERE id=%s", (stock_id,))
        conn.commit()
    _essentiels()
    return {"ok": True}


# Lot 32 : « Manger » un produit du stock = une ligne au journal du jour (macros calculees
# depuis les valeurs pour 100 g du produit) + la quantite retiree du stock. Un produit
# epuise part a la corbeille, comme quand on cuisine une recette.
EN_GRAMMES = {"g": 1, "kg": 1000, "mL": 1, "L": 1000}      # meme table que courses.py (1 mL ~ 1 g)


def _fmt_q(v):
    return f"{v:.3f}".rstrip("0").rstrip(".")


@router.post("/api/stock/{stock_id}/manger")
def manger_stock(stock_id: int, request: Request, payload: dict = Body(...)):
    """{grammes} ou {quantite} (dans l'unite du stock), jour facultatif ; poids_unite_g pour
    un produit compte en unites dont le poids n'est pas encore connu (il est retenu)."""
    grammes = _lire_nombre(payload.get("grammes"))
    quantite = _lire_nombre(payload.get("quantite"))
    try:
        jour = datetime.date.fromisoformat(str(payload.get("jour"))[:10]) if payload.get("jour") else datetime.date.today()
    except (TypeError, ValueError):
        jour = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT nom, quantite, unite, kcal, proteines, glucides, lipides, poids_unite_g, marque
                       FROM stock WHERE id=%s FOR UPDATE""", (stock_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Produit introuvable dans le stock.")
        nom, stock_q, unite, kcal, prot, gluc, lip, poids_u, marque = r
        stock_q = float(stock_q)
        nouveau_poids = _lire_nombre(payload.get("poids_unite_g"))
        if nouveau_poids and nouveau_poids > 0:
            poids_u = nouveau_poids
            cur.execute("UPDATE stock SET poids_unite_g=%s WHERE id=%s", (nouveau_poids, stock_id))
        poids_u = float(poids_u) if poids_u else None
        en_unites = unite not in EN_GRAMMES
        # Quantite retiree du stock (dans son unite) et grammes manges.
        if grammes is not None and grammes > 0:
            if en_unites:
                retire = grammes / poids_u if poids_u else None
            else:
                retire = grammes / EN_GRAMMES[unite]
        elif quantite is not None and quantite > 0:
            retire = quantite
            if en_unites:
                if not poids_u:
                    raise HTTPException(400, "Poids d'une unité inconnu : indique les grammes mangés, ou le poids "
                                             "d'une unité (il sera retenu pour la suite).")
                grammes = quantite * poids_u
            else:
                grammes = quantite * EN_GRAMMES[unite]
        else:
            raise HTTPException(400, "Indique combien tu as mangé (grammes ou quantité).")
        if grammes > 20000:
            raise HTTPException(400, "Quantité invraisemblable.")
        fac = grammes / 100.0
        val = lambda v: round(float(v) * fac, 1) if v is not None else None
        detail = f"{_fmt_q(grammes)} g" + (f" ({_fmt_q(quantite)} {unite})" if en_unites and quantite else "") + " · frigo"
        cur.execute("""INSERT INTO journal_alim (jour, nom, detail, kcal, proteines, glucides, lipides)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (jour, nom + (f" ({marque})" if marque else ""), detail, val(kcal), val(prot), val(gluc), val(lip)))
        entree = cur.fetchone()[0]
        reste = None
        if retire is not None:
            reste = round(stock_q - retire, 3)
            if reste <= 0.0005:
                corbeille.mettre(cur, "frigo", f"Épuisé en mangeant « {nom} »", [("stock", [stock_id])],
                                 acteur=corbeille.acteur_de(request))
                cur.execute("DELETE FROM stock WHERE id=%s", (stock_id,))
                reste = 0
            else:
                cur.execute("UPDATE stock SET quantite=%s WHERE id=%s", (reste, stock_id))
        conn.commit()
    _essentiels()
    return {"journal_id": entree, "grammes": round(grammes, 1), "reste": reste, "unite": unite,
            "kcal": val(kcal), "macros_connues": kcal is not None,
            "stock_inchange": retire is None}


def _essentiels():
    """Produit essentiel epuise -> liste de courses (import ici : cuisine_auto importe deja ce module)."""
    import cuisine_auto
    cuisine_auto.verifier_essentiels_sans_erreur()


# ============================================================
#  RECETTES  (plats + macros calculees depuis les ingredients)
# ============================================================
def _macro_totaux(ingredients):
    """Somme des macros : chaque ingredient porte ses valeurs pour 100 g."""
    tot = {"kcal": 0.0, "proteines": 0.0, "glucides": 0.0, "lipides": 0.0}
    for ing in ingredients:
        try:
            fac = float(ing.get("grammes") or 0) / 100.0
        except (TypeError, ValueError):
            continue
        for k in tot:
            v = ing.get(k)
            if v is not None:
                try:
                    tot[k] += float(v) * fac
                except (TypeError, ValueError):
                    pass
    return {k: round(v, 1) for k, v in tot.items()}


@router.get("/api/recettes")
def list_recettes():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, portions, photo, created_at, preparation FROM recette ORDER BY created_at DESC")
        recettes = cur.fetchall()
        cur.execute("""
            SELECT recette_id, nom, grammes, kcal, proteines, glucides, lipides
            FROM recette_ingredient ORDER BY id
        """)
        ings = cur.fetchall()
    par_recette = {}
    for r in ings:
        par_recette.setdefault(r[0], []).append({
            "nom": r[1], "grammes": _f(r[2]),
            "kcal": _f(r[3]), "proteines": _f(r[4]), "glucides": _f(r[5]), "lipides": _f(r[6]),
        })
    out = []
    for rec in recettes:
        ingr = par_recette.get(rec[0], [])
        out.append({
            "id": rec[0], "nom": rec[1], "portions": rec[2],
            "a_photo": bool(rec[3]),
            "preparation": rec[5] or "",
            "ingredients": ingr,
            "totaux": _macro_totaux(ingr),
            "created_at": rec[4].isoformat(),
        })
    return out


@router.post("/api/recettes")
def create_recette(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de la recette est vide")
    try:
        portions = int(payload.get("portions") or 1)
    except (TypeError, ValueError):
        portions = 1
    if portions < 1:
        portions = 1
    ingredients = payload.get("ingredients")
    if not isinstance(ingredients, list):
        ingredients = []
    preparation = (payload.get("preparation") or "").strip() or None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO recette (nom, portions, preparation) VALUES (%s,%s,%s) RETURNING id",
                    (nom, portions, preparation))
        rid = cur.fetchone()[0]
        for ing in ingredients:
            if not isinstance(ing, dict):
                continue
            inom = (ing.get("nom") or "").strip()
            if not inom:
                continue
            grammes = _lire_nombre(ing.get("grammes"), 0) or 0
            cur.execute("""
                INSERT INTO recette_ingredient (recette_id, nom, grammes, kcal, proteines, glucides, lipides)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
            """, (rid, inom, grammes,
                  _lire_nombre(ing.get("kcal")), _lire_nombre(ing.get("proteines")),
                  _lire_nombre(ing.get("glucides")), _lire_nombre(ing.get("lipides"))))
        conn.commit()
    return {"id": rid}


@router.put("/api/recettes/{recette_id}")
def update_recette(recette_id: int, payload: dict = Body(...)):
    """Modification complete : nom, portions, preparation, et REMPLACE tous les ingredients.
    La photo n'est pas touchee ici (endpoint /photo separe)."""
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de la recette est vide")
    try:
        portions = int(payload.get("portions") or 1)
    except (TypeError, ValueError):
        portions = 1
    if portions < 1:
        portions = 1
    preparation = (payload.get("preparation") or "").strip() or None
    ingredients = payload.get("ingredients")
    if not isinstance(ingredients, list):
        ingredients = []
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM recette WHERE id=%s", (recette_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Recette introuvable")
        cur.execute("UPDATE recette SET nom=%s, portions=%s, preparation=%s WHERE id=%s",
                    (nom, portions, preparation, recette_id))
        # Remplacement complet des ingredients, dans la MEME transaction :
        # si un insert echoue, rien n'est perdu (rollback automatique).
        cur.execute("DELETE FROM recette_ingredient WHERE recette_id=%s", (recette_id,))
        for ing in ingredients:
            if not isinstance(ing, dict):
                continue
            inom = (ing.get("nom") or "").strip()
            if not inom:
                continue
            grammes = _lire_nombre(ing.get("grammes"), 0) or 0
            cur.execute("""
                INSERT INTO recette_ingredient (recette_id, nom, grammes, kcal, proteines, glucides, lipides)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
            """, (recette_id, inom, grammes,
                  _lire_nombre(ing.get("kcal")), _lire_nombre(ing.get("proteines")),
                  _lire_nombre(ing.get("glucides")), _lire_nombre(ing.get("lipides"))))
        conn.commit()
    return {"ok": True}


@router.post("/api/recettes/{recette_id}/photo")
def upload_photo_recette(recette_id: int, file: UploadFile = File(...)):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT photo FROM recette WHERE id=%s", (recette_id,))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(404, "Recette introuvable")
    ancienne = row[0]
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"):
        ext = ".jpg"
    nom_stockage = f"recette_{uuid.uuid4().hex}{ext}"
    chemin = os.path.join(FICHIERS_DIR, nom_stockage)
    with open(chemin, "wb") as out:
        shutil.copyfileobj(file.file, out)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE recette SET photo=%s WHERE id=%s", (nom_stockage, recette_id))
        conn.commit()
    if ancienne:
        vieux = os.path.join(FICHIERS_DIR, ancienne)
        if os.path.exists(vieux):
            try:
                os.remove(vieux)
            except OSError:
                pass
    return {"ok": True}


@router.get("/api/recettes/{recette_id}/photo")
def photo_recette(recette_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT photo FROM recette WHERE id=%s", (recette_id,))
        row = cur.fetchone()
    if row is None or not row[0]:
        raise HTTPException(404, "Pas de photo")
    chemin = os.path.join(FICHIERS_DIR, row[0])
    if not os.path.exists(chemin):
        raise HTTPException(404, "Photo absente du disque")
    return FileResponse(chemin)


@router.delete("/api/recettes/{recette_id}")
def delete_recette(recette_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT photo, nom FROM recette WHERE id=%s", (recette_id,))
        row = cur.fetchone()
        if row:
            cur.execute("SELECT id FROM recette_ingredient WHERE recette_id=%s ORDER BY id", (recette_id,))
            ings = [x[0] for x in cur.fetchall()]
            corbeille.mettre(cur, "recettes", f"Recette « {row[1]} »",
                             [("recette", [recette_id]), ("recette_ingredient", ings)],
                             fichiers=[os.path.join(FICHIERS_DIR, row[0])] if row[0] else [],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM recette WHERE id=%s", (recette_id,))
        conn.commit()
    return {"ok": True}


# ============================================================
#  JOURNAL ALIMENTAIRE  (macros du jour)
# ============================================================
def _reglage_get(cur, cle, defaut=None):
    cur.execute("SELECT valeur FROM reglage WHERE cle=%s", (cle,))
    row = cur.fetchone()
    return row[0] if row else defaut


@router.get("/api/journal")
def journal_jour(jour: str = None):
    try:
        d = datetime.date.fromisoformat(jour[:10]) if jour else datetime.date.today()
    except (TypeError, ValueError):
        d = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, nom, detail, kcal, proteines, glucides, lipides
            FROM journal_alim WHERE jour=%s ORDER BY id
        """, (d,))
        rows = cur.fetchall()
        obj = _reglage_get(cur, "kcal_objectif")
    entrees, tot = [], {"kcal": 0.0, "proteines": 0.0, "glucides": 0.0, "lipides": 0.0}
    for r in rows:
        e = {"id": r[0], "nom": r[1], "detail": r[2] or "",
             "kcal": _f(r[3]), "proteines": _f(r[4]), "glucides": _f(r[5]), "lipides": _f(r[6])}
        entrees.append(e)
        for k in tot:
            if e[k] is not None:
                tot[k] += e[k]
    tot = {k: round(v, 1) for k, v in tot.items()}
    try:
        objectif = int(float(obj)) if obj else None
    except (TypeError, ValueError):
        objectif = None
    return {"jour": d.isoformat(), "entrees": entrees, "totaux": tot, "kcal_objectif": objectif}


@router.post("/api/journal")
def add_journal(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de l'aliment est vide")
    try:
        jour = datetime.date.fromisoformat(str(payload.get("jour"))[:10]) if payload.get("jour") else datetime.date.today()
    except (TypeError, ValueError):
        jour = datetime.date.today()
    detail = (payload.get("detail") or "").strip() or None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO journal_alim (jour, nom, detail, kcal, proteines, glucides, lipides)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (jour, nom, detail,
              _lire_nombre(payload.get("kcal")), _lire_nombre(payload.get("proteines")),
              _lire_nombre(payload.get("glucides")), _lire_nombre(payload.get("lipides"))))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id}


@router.delete("/api/journal/{entree_id}")
def del_journal(entree_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, jour FROM journal_alim WHERE id=%s", (entree_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "macros", f"Repas « {r[0]} » du {r[1].strftime('%d/%m/%Y')}",
                             [("journal_alim", [entree_id])], acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM journal_alim WHERE id=%s", (entree_id,))
        conn.commit()
    return {"ok": True}


@router.put("/api/reglages")
def set_reglage(payload: dict = Body(...)):
    cle = (payload.get("cle") or "").strip()
    if not cle:
        raise HTTPException(400, "Clé manquante")
    valeur = payload.get("valeur")
    valeur = None if valeur is None else str(valeur)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO reglage (cle, valeur) VALUES (%s,%s)
            ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur
        """, (cle, valeur))
        conn.commit()
    return {"ok": True}
