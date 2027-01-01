"""finance.py — Finance : categories, mouvements, vues mois/annee, comptes, virements, projets d'epargne.

Lot 33 (refonte) :
- Chaque mouvement appartient a un compte (par defaut le compte courant, choisi par la base :
  fonction finance_compte_defaut(), ce qui vaut aussi pour les operations recurrentes et Navi).
- Le solde d'un compte n'est plus saisi a la main a chaque fois : il est CALCULE depuis le
  releve de solde le plus proche (finance_releve : solde a la fin d'un jour, saisi ou lu dans un
  releve importe) et les mouvements et virements entre les deux. « Ajuster le solde » ajoute un
  releve du jour.
- Virements entre comptes (ni depense ni revenu), modification d'un mouvement, filtres et
  recherche, conversion d'un mouvement importe en virement.
- Projets d'epargne lies a un ou plusieurs comptes (jauge = somme des soldes), date visee et date estimee.
Import des releves bancaires et regles de categorie : finance_import.py.
Budgets, abonnements et patrimoine : finance_suivi.py.
"""
import bisect
import datetime
import re

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import corbeille
from commun import PALETTE

router = APIRouter()

TYPES_COMPTE = {"courant": "Compte courant", "epargne": "Épargne", "investissement": "Investissement",
                "credit": "Crédit", "especes": "Espèces"}
SANS_CATEGORIE = "#6c6582"


# ---------------------------------------------------------------------------
# Lecture des saisies
# ---------------------------------------------------------------------------
def _lire_montant(valeur):
    try:
        m = float(str(valeur).replace(",", ".").replace(" ", "")) if isinstance(valeur, str) else float(valeur)
    except (TypeError, ValueError):
        raise HTTPException(400, "Montant invalide")
    if m <= 0:
        raise HTTPException(400, "Le montant doit être positif")
    return round(m, 2)


def _lire_solde(valeur):
    try:
        return round(float(str(valeur).replace(",", ".").replace(" ", "")), 2)
    except (TypeError, ValueError):
        raise HTTPException(400, "Solde invalide")


def _lire_date(valeur, defaut=True):
    if not valeur:
        return datetime.date.today() if defaut else None
    try:
        return datetime.date.fromisoformat(str(valeur)[:10])
    except ValueError:
        raise HTTPException(400, "Date invalide")


def _id_ou_none(valeur):
    if valeur in (None, "", 0, "0"):
        return None
    try:
        return int(valeur)
    except (TypeError, ValueError):
        raise HTTPException(400, "Identifiant invalide")


def _verifier_compte(cur, compte_id):
    cur.execute("SELECT 1 FROM compte WHERE id=%s", (compte_id,))
    if cur.fetchone() is None:
        raise HTTPException(404, "Compte introuvable")


def _verifier_categorie(cur, categorie_id):
    cur.execute("SELECT 1 FROM finance_categorie WHERE id=%s", (categorie_id,))
    if cur.fetchone() is None:
        raise HTTPException(404, "Catégorie introuvable")


def compte_defaut(cur):
    cur.execute("SELECT finance_compte_defaut()")
    return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# Soldes calcules
# ---------------------------------------------------------------------------
def soldes(cur, dates, compte_ids=None):
    """{compte_id: [solde a la fin de chaque date de « dates »]}.

    Solde a la date d = releve le plus recent <= d + flux de (releve, d] ;
    sinon releve le plus ancien > d - flux de (d, releve] ; sans releve : somme des flux <= d."""
    filtre = "" if compte_ids is None else " WHERE id = ANY(%(ids)s)"
    cur.execute("SELECT id FROM compte" + filtre, {"ids": list(compte_ids or [])})
    ids = [r[0] for r in cur.fetchall()]
    if not ids:
        return {}
    # Un releve donne le solde au moment ou il est saisi : les mouvements du meme jour enregistres
    # apres lui s'y ajoutent. Un releve « creation » (solde 0 mis d'office) ne compte plus des
    # qu'un vrai releve existe pour le compte.
    cur.execute("""
        SELECT r.compte_id, r.le, r.solde, r.source,
               COALESCE((SELECT sum(CASE WHEN m.type='revenu' THEN m.montant ELSE -m.montant END)
                         FROM finance_mouvement m WHERE m.compte_id = r.compte_id AND m.date_op = r.le
                         AND m.created_at > r.cree_le), 0)
             + COALESCE((SELECT sum(v.montant) FROM finance_virement v WHERE v.vers_compte_id = r.compte_id
                         AND v.date_op = r.le AND v.cree_le > r.cree_le), 0)
             - COALESCE((SELECT sum(v.montant) FROM finance_virement v WHERE v.de_compte_id = r.compte_id
                         AND v.date_op = r.le AND v.cree_le > r.cree_le), 0)
        FROM finance_releve r WHERE r.compte_id = ANY(%s) ORDER BY r.le""", (ids,))
    brut = {}
    for cid, le, s, source, apres in cur.fetchall():
        brut.setdefault(cid, []).append((le, float(s) + float(apres), source))
    releves = {}
    for cid, l in brut.items():
        vrais = [x for x in l if x[2] != "creation"]
        releves[cid] = [(le, s) for le, s, _ in (vrais or l)]
    cur.execute("""
        SELECT compte_id, date_op, sum(CASE WHEN type='revenu' THEN montant ELSE -montant END)
        FROM finance_mouvement WHERE compte_id = ANY(%(ids)s) GROUP BY 1, 2
        UNION ALL
        SELECT vers_compte_id, date_op, sum(montant) FROM finance_virement
        WHERE vers_compte_id = ANY(%(ids)s) GROUP BY 1, 2
        UNION ALL
        SELECT de_compte_id, date_op, -sum(montant) FROM finance_virement
        WHERE de_compte_id = ANY(%(ids)s) GROUP BY 1, 2
    """, {"ids": ids})
    flux = {}
    for cid, d, v in cur.fetchall():
        f = flux.setdefault(cid, {})
        f[d] = f.get(d, 0.0) + float(v)
    out = {}
    for cid in ids:
        jours = sorted(flux.get(cid, {}))
        cumul, total = [], 0.0
        for j in jours:
            total += flux[cid][j]
            cumul.append(total)

        def c(x):            # somme des flux de date <= x
            i = bisect.bisect_right(jours, x)
            return cumul[i - 1] if i else 0.0

        rel = releves.get(cid, [])
        rel_dates = [r[0] for r in rel]
        valeurs = []
        for d in dates:
            i = bisect.bisect_right(rel_dates, d)
            if i:
                le, s = rel[i - 1]
                valeurs.append(round(s + c(d) - c(le), 2))
            elif rel:
                le, s = rel[0]
                valeurs.append(round(s - (c(le) - c(d)), 2))
            else:
                valeurs.append(round(c(d), 2))
        out[cid] = valeurs
    return out


def solde_actuel(cur, compte_id):
    return soldes(cur, [datetime.date.today()], [compte_id]).get(compte_id, [0.0])[0]


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------
def _couleur(v):
    """Couleur « #RRVVBB » ou "" si elle n'est pas donnee. Lot 46 : la page l'ecrit telle quelle dans ses styles."""
    v = str(v or "").strip()
    if v and not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        raise HTTPException(400, "Couleur invalide (format #RRVVBB).")
    return v


@router.get("/api/finance/categories")
def list_categories():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, couleur FROM finance_categorie ORDER BY lower(nom)")
        rows = cur.fetchall()
    return [{"id": r[0], "nom": r[1], "couleur": r[2]} for r in rows]


@router.post("/api/finance/categories")
def create_categorie(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom de la catégorie est vide")
    couleur = _couleur(payload.get("couleur"))
    with connexion() as conn, conn.cursor() as cur:
        if not couleur:
            cur.execute("SELECT count(*) FROM finance_categorie")
            n = cur.fetchone()[0]
            couleur = PALETTE[n % len(PALETTE)]
        cur.execute("INSERT INTO finance_categorie (nom, couleur) VALUES (%s,%s) RETURNING id", (nom, couleur))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id, "nom": nom, "couleur": couleur}


@router.patch("/api/finance/categories/{categorie_id}")
def update_categorie(categorie_id: int, payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        _verifier_categorie(cur, categorie_id)
        if "nom" in payload:
            nom = (payload.get("nom") or "").strip()
            if not nom:
                raise HTTPException(400, "Le nom de la catégorie est vide")
            cur.execute("UPDATE finance_categorie SET nom=%s WHERE id=%s", (nom[:60], categorie_id))
        if payload.get("couleur"):
            cur.execute("UPDATE finance_categorie SET couleur=%s WHERE id=%s",
                        (_couleur(payload["couleur"]), categorie_id))
        conn.commit()
    return {"ok": True}


@router.delete("/api/finance/categories/{categorie_id}")
def delete_categorie(categorie_id: int, request: Request):
    # Les depenses de cette categorie passent en "Sans categorie" (ON DELETE SET NULL) ;
    # la corbeille retient lesquelles, pour les rattacher si on restaure la categorie.
    # Ses regles et son budget partent avec elle (et reviennent a la restauration).
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM finance_categorie WHERE id=%s", (categorie_id,))
        r = cur.fetchone()
        if r:
            cur.execute("SELECT id FROM finance_mouvement WHERE categorie_id=%s", (categorie_id,))
            mvts = [x[0] for x in cur.fetchall()]
            cur.execute("SELECT id FROM finance_regle WHERE categorie_id=%s", (categorie_id,))
            regles = [x[0] for x in cur.fetchall()]
            cur.execute("SELECT id FROM finance_abonnement WHERE categorie_id=%s", (categorie_id,))
            abos = [x[0] for x in cur.fetchall()]
            corbeille.mettre(cur, "finance", f"Catégorie « {r[0]} »" + (f" ({len(mvts)} dépense(s) liée(s))" if mvts else ""),
                             [("finance_categorie", [categorie_id]), ("finance_regle", regles),
                              ("finance_budget", [categorie_id], "categorie_id")],
                             liens=[("finance_mouvement", "categorie_id", categorie_id, mvts),
                                    ("finance_abonnement", "categorie_id", categorie_id, abos)],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_categorie WHERE id=%s", (categorie_id,))
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Vues mois / annee (virements exclus : ni depense ni revenu)
# ---------------------------------------------------------------------------
# Le mois ou une operation compte : celui de sa date, sauf salaire ou loyer de fin de mois (finance_mois.py, lot 83).
MOIS = "COALESCE(m.mois_compte, m.date_op)"


def _filtre_compte(compte_id, alias="m"):
    return (f" AND {alias}.compte_id = %s", [compte_id]) if compte_id else ("", [])


def _categories_depenses(cur, annee, mois=None, compte_id=None):
    """Depenses regroupees par categorie, pour une annee (et un mois facultatif)."""
    fc, pc = _filtre_compte(compte_id)
    cond = f"EXTRACT(YEAR FROM {MOIS})=%s" + (f" AND EXTRACT(MONTH FROM {MOIS})=%s" if mois else "")
    params = [annee] + ([mois] if mois else []) + pc
    cur.execute(f"""
        SELECT m.categorie_id, c.nom, c.couleur, sum(m.montant), b.montant
        FROM finance_mouvement m
        LEFT JOIN finance_categorie c ON c.id = m.categorie_id
        LEFT JOIN finance_budget b ON b.categorie_id = m.categorie_id
        WHERE m.type='depense' AND {cond}{fc}
        GROUP BY m.categorie_id, c.nom, c.couleur, b.montant
        ORDER BY sum(m.montant) DESC
    """, params)
    brut = cur.fetchall()
    total = sum(float(r[3]) for r in brut) if brut else 0.0
    cats = []
    for r in brut:
        montant = float(r[3])
        budget = float(r[4]) * (1 if mois else 12) if r[4] is not None else None
        cats.append({
            "id": r[0], "nom": r[1] if r[0] is not None else "Sans catégorie",
            "couleur": (r[2] if r[0] is not None else SANS_CATEGORIE) or "#9DB0E0",
            "montant": montant,
            "pourcentage": round(montant / total * 100, 1) if total > 0 else 0,
            "budget": budget,
            "budget_pourcent": round(montant / budget * 100) if budget else None,
            "budget_depasse": bool(budget) and montant > budget + 0.005,
        })
    return cats, total


def _totaux(cur, annee, mois=None, compte_id=None):
    fc, pc = _filtre_compte(compte_id)
    cond = f"EXTRACT(YEAR FROM {MOIS})=%s" + (f" AND EXTRACT(MONTH FROM {MOIS})=%s" if mois else "")
    cur.execute(f"""
        SELECT COALESCE(sum(montant) FILTER (WHERE type='revenu'),0),
               COALESCE(sum(montant) FILTER (WHERE type='depense'),0)
        FROM finance_mouvement m WHERE {cond}{fc}
    """, [annee] + ([mois] if mois else []) + pc)
    r = cur.fetchone()
    return float(r[0]), float(r[1])


def _ligne_mouvement(r):
    return {"id": r[0], "type": r[1], "montant": float(r[2]), "categorie_id": r[3],
            "categorie_nom": r[4] if r[3] is not None else ("Sans catégorie" if r[1] == "depense" else ""),
            "couleur": (r[5] if r[3] is not None else SANS_CATEGORIE) or "#9DB0E0",
            "libelle": r[6] or "", "date_op": r[7].isoformat(), "compte_id": r[8], "compte_nom": r[9],
            "note": r[10] or "", "importe": r[11] is not None, "recurrence_id": r[12],
            "mois_compte": r[13].isoformat()[:7] if r[13] else None}


_SELECT_MVT = """
    SELECT m.id, m.type, m.montant, m.categorie_id, c.nom, c.couleur, m.libelle, m.date_op,
           m.compte_id, k.nom, m.note, m.cle_import, m.recurrence_id, m.mois_compte
    FROM finance_mouvement m
    LEFT JOIN finance_categorie c ON c.id = m.categorie_id
    LEFT JOIN compte k ON k.id = m.compte_id
"""


@router.get("/api/finance/mois")
def finance_mois(annee: int, mois: int, compte_id: int = 0):
    with connexion() as conn, conn.cursor() as cur:
        revenus_total, depenses_total = _totaux(cur, annee, mois, compte_id)
        cats, _ = _categories_depenses(cur, annee, mois, compte_id)
        fc, pc = _filtre_compte(compte_id)
        cur.execute(_SELECT_MVT + f"""
            WHERE EXTRACT(YEAR FROM {MOIS})=%s AND EXTRACT(MONTH FROM {MOIS})=%s{fc}
            ORDER BY m.date_op DESC, m.id DESC""", [annee, mois] + pc)
        lignes = [_ligne_mouvement(r) for r in cur.fetchall()]
    return {"annee": annee, "mois": mois,
            "revenus_total": revenus_total, "depenses_total": depenses_total,
            "solde": round(revenus_total - depenses_total, 2),
            "categories": cats,
            "depenses": [x for x in lignes if x["type"] == "depense"],
            "revenus": [x for x in lignes if x["type"] == "revenu"]}


@router.get("/api/finance/annee")
def finance_annee(annee: int, compte_id: int = 0):
    with connexion() as conn, conn.cursor() as cur:
        revenus_total, depenses_total = _totaux(cur, annee, None, compte_id)
        cats, _ = _categories_depenses(cur, annee, None, compte_id)
        fc, pc = _filtre_compte(compte_id)
        cur.execute(f"""
            SELECT EXTRACT(MONTH FROM {MOIS})::int AS mois,
                   COALESCE(sum(montant) FILTER (WHERE type='revenu'),0),
                   COALESCE(sum(montant) FILTER (WHERE type='depense'),0)
            FROM finance_mouvement m WHERE EXTRACT(YEAR FROM {MOIS})=%s{fc}
            GROUP BY mois ORDER BY mois
        """, [annee] + pc)
        brut = {r[0]: (float(r[1]), float(r[2])) for r in cur.fetchall()}
    par_mois = []
    for m in range(1, 13):
        rev, dep = brut.get(m, (0.0, 0.0))
        par_mois.append({"mois": m, "revenus": rev, "depenses": dep})
    return {"annee": annee,
            "revenus_total": revenus_total, "depenses_total": depenses_total,
            "solde": round(revenus_total - depenses_total, 2),
            "par_mois": par_mois, "categories": cats}


# ---------------------------------------------------------------------------
# Mouvements : liste filtree, ajout, modification, suppression, conversion en virement
# ---------------------------------------------------------------------------
@router.get("/api/finance/mouvements")
def list_mouvements(compte_id: int = 0, categorie_id: str = "", type: str = "", q: str = "",
                    du: str = "", au: str = "", limit: int = 100, offset: int = 0, mois: str = ""):
    """Mouvements (et virements, sauf filtre de categorie) du plus recent au plus ancien.
    categorie_id « sans » = depenses sans categorie. mois (AAAA-MM) : les depenses et revenus comptes dans ce mois."""
    limit = max(1, min(int(limit or 100), 500))
    offset = max(0, int(offset or 0))
    cond, params = ["TRUE"], []
    if compte_id:
        cond.append("m.compte_id = %s"); params.append(compte_id)
    if categorie_id == "sans":
        cond.append("m.categorie_id IS NULL AND m.type='depense'")
    elif categorie_id:
        cond.append("m.categorie_id = %s"); params.append(_id_ou_none(categorie_id))
    if type in ("depense", "revenu"):
        cond.append("m.type = %s"); params.append(type)
    mots = [w for w in (q or "").split() if w][:6]
    for w in mots:
        cond.append("(m.libelle ILIKE %s OR m.note ILIKE %s OR c.nom ILIKE %s OR m.montant::text = %s)")
        params += [f"%{w}%", f"%{w}%", f"%{w}%", w.replace(",", ".")]
    d1, d2 = _lire_date(du, False), _lire_date(au, False)
    if mois:
        cond.append(f"to_char({MOIS}, 'YYYY-MM') = %s"); params.append(mois)
    if d1:
        cond.append("m.date_op >= %s"); params.append(d1)
    if d2:
        cond.append("m.date_op <= %s"); params.append(d2)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(_SELECT_MVT + " WHERE " + " AND ".join(cond) + " ORDER BY m.date_op DESC, m.id DESC", params)
        lignes = [_ligne_mouvement(r) for r in cur.fetchall()]
        virements = []
        if not categorie_id and not mois and type in ("", "virement"):
            vc, vp = ["TRUE"], []
            if compte_id:
                vc.append("(v.de_compte_id = %s OR v.vers_compte_id = %s)"); vp += [compte_id, compte_id]
            for w in mots:
                vc.append("(v.libelle ILIKE %s OR a.nom ILIKE %s OR b.nom ILIKE %s)"); vp += [f"%{w}%"] * 3
            if d1:
                vc.append("v.date_op >= %s"); vp.append(d1)
            if d2:
                vc.append("v.date_op <= %s"); vp.append(d2)
            cur.execute("""SELECT v.id, v.montant, v.date_op, v.libelle, v.de_compte_id, a.nom, v.vers_compte_id, b.nom
                           FROM finance_virement v JOIN compte a ON a.id = v.de_compte_id
                           JOIN compte b ON b.id = v.vers_compte_id WHERE """ + " AND ".join(vc), vp)
            virements = [{"id": r[0], "type": "virement", "montant": float(r[1]), "date_op": r[2].isoformat(),
                          "libelle": r[3] or "", "de_compte_id": r[4], "de_compte_nom": r[5],
                          "vers_compte_id": r[6], "vers_compte_nom": r[7]} for r in cur.fetchall()]
            if type == "virement":
                lignes = []
    tout = sorted(lignes + virements, key=lambda x: (x["date_op"], x["id"]), reverse=True)
    return {"total": len(tout),
            "somme_depenses": round(sum(x["montant"] for x in lignes if x["type"] == "depense"), 2),
            "somme_revenus": round(sum(x["montant"] for x in lignes if x["type"] == "revenu"), 2),
            "mouvements": tout[offset:offset + limit]}


@router.post("/api/finance/mouvements")
def create_mouvement(payload: dict = Body(...)):
    import finance_import
    import finance_mois
    type_ = payload.get("type")
    if type_ not in ("depense", "revenu"):
        raise HTTPException(400, "Type invalide (depense ou revenu)")
    montant = _lire_montant(payload.get("montant"))
    date_op = _lire_date(payload.get("date_op"))
    libelle = (payload.get("libelle") or "").strip()[:200] or None
    note = (payload.get("note") or "").strip()[:500] or None
    categorie_id = None if type_ == "revenu" else _id_ou_none(payload.get("categorie_id"))
    compte_id = _id_ou_none(payload.get("compte_id"))
    with connexion() as conn, conn.cursor() as cur:
        if categorie_id is not None:
            _verifier_categorie(cur, categorie_id)
        elif type_ == "depense" and libelle:
            categorie_id = finance_import.categorie_par_regle(cur, libelle)
        if compte_id is not None:
            _verifier_compte(cur, compte_id)
        else:
            compte_id = compte_defaut(cur)
        cur.execute("""
            INSERT INTO finance_mouvement (type, montant, categorie_id, libelle, date_op, compte_id, note)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (type_, montant, categorie_id, libelle, date_op, compte_id, note))
        new_id = cur.fetchone()[0]
        finance_mois.appliquer(cur)
        conn.commit()
    return {"id": new_id, "categorie_id": categorie_id, "compte_id": compte_id}


@router.patch("/api/finance/mouvements/{mouvement_id}")
def update_mouvement(mouvement_id: int, payload: dict = Body(...)):
    """Modifie un mouvement. regle=true : cree une regle « ce libelle -> cette categorie »
    et l'applique aux autres depenses sans categorie qui y correspondent.
    decalage (-1, 0, 1) : le mois ou elle compte, par rapport a sa date. mois_toujours=true : regle « compte le mois suivant »."""
    import finance_import
    import finance_mois
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT type, libelle, categorie_id FROM finance_mouvement WHERE id=%s", (mouvement_id,))
        r = cur.fetchone()
        if r is None:
            raise HTTPException(404, "Mouvement introuvable")
        type_, libelle, categorie_id = r
        champs, valeurs = [], []
        if "type" in payload:
            if payload["type"] not in ("depense", "revenu"):
                raise HTTPException(400, "Type invalide (depense ou revenu)")
            type_ = payload["type"]
            champs.append("type=%s"); valeurs.append(type_)
        if "montant" in payload:
            champs.append("montant=%s"); valeurs.append(_lire_montant(payload["montant"]))
        if "date_op" in payload:
            champs.append("date_op=%s"); valeurs.append(_lire_date(payload["date_op"]))
        if "libelle" in payload:
            libelle = (payload.get("libelle") or "").strip()[:200] or None
            champs.append("libelle=%s"); valeurs.append(libelle)
        if "note" in payload:
            champs.append("note=%s"); valeurs.append((payload.get("note") or "").strip()[:500] or None)
        if "compte_id" in payload:
            cid = _id_ou_none(payload["compte_id"])
            if cid is None:
                raise HTTPException(400, "Choisis un compte")
            _verifier_compte(cur, cid)
            champs.append("compte_id=%s"); valeurs.append(cid)
        if "categorie_id" in payload:
            categorie_id = _id_ou_none(payload["categorie_id"])
            if categorie_id is not None:
                _verifier_categorie(cur, categorie_id)
            champs.append("categorie_id=%s"); valeurs.append(categorie_id)
        if type_ == "revenu" and categorie_id is not None:
            champs.append("categorie_id=NULL")
            categorie_id = None
        if not champs and not payload.get("regle") and "decalage" not in payload and not payload.get("mois_toujours"):
            raise HTTPException(400, "Rien à modifier")
        garde = finance_mois.decalage_choisi(cur, mouvement_id)
        if champs:
            cur.execute(f"UPDATE finance_mouvement SET {', '.join(champs)}, modifie_le=now() WHERE id=%s",
                        valeurs + [mouvement_id])
        if payload.get("mois_toujours"):
            finance_mois.creer_regle(cur, mouvement_id)
        elif "decalage" in payload or garde is not None:        # une date corrigee garde le mois choisi, par rapport a elle
            finance_mois.choisir(cur, mouvement_id, payload.get("decalage", garde))
        finance_mois.appliquer(cur)
        regle = None
        if payload.get("regle") and type_ == "depense" and categorie_id and libelle:
            regle = finance_import.creer_regle(cur, finance_import.motif_de(libelle), categorie_id, appliquer=True)
        conn.commit()
    return {"ok": True, "regle": regle}


@router.delete("/api/finance/mouvements/{mouvement_id}")
def delete_mouvement(mouvement_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT type, montant, libelle, date_op FROM finance_mouvement WHERE id=%s", (mouvement_id,))
        r = cur.fetchone()
        if r:
            lib = ("Dépense" if r[0] == "depense" else "Revenu") + f" de {float(r[1]):.2f} € du {r[3].strftime('%d/%m/%Y')}" + \
                  (f" ({r[2]})" if r[2] else "")
            corbeille.mettre(cur, "finance", lib, [("finance_mouvement", [mouvement_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_mouvement WHERE id=%s", (mouvement_id,))
        conn.commit()
    return {"ok": True}


def _miroir(cur, type_, montant, date_op, autre):
    """Le mouvement en face, sur l'autre compte : meme montant, sens oppose, a 4 jours pres. -> id ou None."""
    cur.execute("""SELECT id FROM finance_mouvement WHERE compte_id=%s AND type=%s AND montant=%s
                   AND date_op BETWEEN %s AND %s ORDER BY abs(date_op - %s), id LIMIT 1""",
                (autre, "revenu" if type_ == "depense" else "depense", montant,
                 date_op - datetime.timedelta(days=4), date_op + datetime.timedelta(days=4), date_op))
    r = cur.fetchone()
    return r[0] if r else None


def convertir_en_virement(cur, mouvement_id, autre, acteur, miroir=None):
    """Remplace un mouvement par un virement avec « autre », dans la transaction de l'appelant.
    miroir : le mouvement en face, si l'appelant l'a deja choisi. -> (id du virement, id du miroir ou None)."""
    cur.execute("SELECT type, montant, date_op, libelle, COALESCE(compte_id, finance_compte_defaut()) FROM finance_mouvement WHERE id=%s",
                (mouvement_id,))
    r = cur.fetchone()
    if r is None:
        raise HTTPException(404, "Mouvement introuvable")
    type_, montant, date_op, libelle, compte_id = r
    _verifier_compte(cur, autre)
    if autre == compte_id:
        raise HTTPException(400, "Choisis un autre compte que celui du mouvement")
    de, vers = (compte_id, autre) if type_ == "depense" else (autre, compte_id)
    miroir = miroir or _miroir(cur, type_, montant, date_op, autre)
    ids = [mouvement_id] + ([miroir] if miroir else [])
    # Les lignes de releve absorbees restent reconnues a un prochain import du meme releve.
    cur.execute("""INSERT INTO finance_cle_absorbee (compte_id, cle)
                   SELECT compte_id, cle_import FROM finance_mouvement WHERE id = ANY(%s) AND cle_import IS NOT NULL
                   ON CONFLICT DO NOTHING""", (ids,))
    corbeille.mettre(cur, "finance", f"Mouvement de {float(montant):.2f} € du {date_op.strftime('%d/%m/%Y')} "
                     f"remplacé par un virement" + (f" ({libelle})" if libelle else ""),
                     [("finance_mouvement", ids)], acteur=acteur)
    cur.execute("DELETE FROM finance_mouvement WHERE id = ANY(%s)", (ids,))
    cur.execute("""INSERT INTO finance_virement (de_compte_id, vers_compte_id, montant, date_op, libelle)
                   VALUES (%s,%s,%s,%s,%s) RETURNING id""", (de, vers, montant, date_op, libelle))
    vid = cur.fetchone()[0]
    return vid, miroir


@router.post("/api/finance/mouvements/{mouvement_id}/virement")
def mouvement_en_virement(mouvement_id: int, request: Request, payload: dict = Body(...)):
    """Un mouvement qui est en fait un virement vers (ou depuis) un autre de tes comptes :
    il devient un virement. Le mouvement miroir de l'autre compte (meme montant, sens oppose,
    a 4 jours pres), s'il existe (releve de l'autre compte importe aussi), est absorbe."""
    autre = _id_ou_none(payload.get("compte_id"))
    if autre is None:
        raise HTTPException(400, "Choisis l'autre compte")
    with connexion() as conn, conn.cursor() as cur:
        vid, miroir = convertir_en_virement(cur, mouvement_id, autre, corbeille.acteur_de(request))
        conn.commit()
    return {"id": vid, "miroir_absorbe": bool(miroir)}


# ---------------------------------------------------------------------------
# Virements
# ---------------------------------------------------------------------------
def _lire_virement(cur, payload, partiel=False):
    champs = {}
    if not partiel or "de_compte_id" in payload:
        champs["de_compte_id"] = _id_ou_none(payload.get("de_compte_id"))
    if not partiel or "vers_compte_id" in payload:
        champs["vers_compte_id"] = _id_ou_none(payload.get("vers_compte_id"))
    for k in ("de_compte_id", "vers_compte_id"):
        if k in champs:
            if champs[k] is None:
                raise HTTPException(400, "Choisis les deux comptes")
            _verifier_compte(cur, champs[k])
    if not partiel or "montant" in payload:
        champs["montant"] = _lire_montant(payload.get("montant"))
    if not partiel or "date_op" in payload:
        champs["date_op"] = _lire_date(payload.get("date_op"))
    if not partiel or "libelle" in payload:
        champs["libelle"] = (payload.get("libelle") or "").strip()[:200] or None
    return champs


@router.post("/api/finance/virements")
def create_virement(payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        v = _lire_virement(cur, payload)
        if v["de_compte_id"] == v["vers_compte_id"]:
            raise HTTPException(400, "Les deux comptes doivent être différents")
        cur.execute("""INSERT INTO finance_virement (de_compte_id, vers_compte_id, montant, date_op, libelle)
                       VALUES (%(de_compte_id)s, %(vers_compte_id)s, %(montant)s, %(date_op)s, %(libelle)s)
                       RETURNING id""", v)
        vid = cur.fetchone()[0]
        conn.commit()
    return {"id": vid}


@router.patch("/api/finance/virements/{virement_id}")
def update_virement(virement_id: int, payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT de_compte_id, vers_compte_id FROM finance_virement WHERE id=%s", (virement_id,))
        r = cur.fetchone()
        if r is None:
            raise HTTPException(404, "Virement introuvable")
        v = _lire_virement(cur, payload, partiel=True)
        if not v:
            raise HTTPException(400, "Rien à modifier")
        if v.get("de_compte_id", r[0]) == v.get("vers_compte_id", r[1]):
            raise HTTPException(400, "Les deux comptes doivent être différents")
        cur.execute(f"UPDATE finance_virement SET {', '.join(k + '=%s' for k in v)} WHERE id=%s",
                    list(v.values()) + [virement_id])
        conn.commit()
    return {"ok": True}


@router.delete("/api/finance/virements/{virement_id}")
def delete_virement(virement_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT v.montant, v.date_op, a.nom, b.nom FROM finance_virement v
                       JOIN compte a ON a.id = v.de_compte_id JOIN compte b ON b.id = v.vers_compte_id
                       WHERE v.id=%s""", (virement_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "finance", f"Virement de {float(r[0]):.2f} € du {r[1].strftime('%d/%m/%Y')} "
                             f"({r[2]} → {r[3]})", [("finance_virement", [virement_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_virement WHERE id=%s", (virement_id,))
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Comptes (courant, epargne, PEA, credit...) : solde calcule, releves
# ---------------------------------------------------------------------------
@router.get("/api/finance/comptes")
def list_comptes(archives: int = 1):
    auj = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT c.id, c.nom, c.couleur, c.updated_at, c.type, c.defaut, c.archive, c.banque, c.ordre,
                              (SELECT count(*) FROM finance_mouvement m WHERE m.compte_id = c.id),
                              (SELECT max(le) FROM finance_releve r WHERE r.compte_id = c.id)
                       FROM compte c """ + ("" if archives else "WHERE NOT c.archive ")
                    + "ORDER BY c.archive, c.ordre, c.created_at, c.id")
        rows = cur.fetchall()
        s = soldes(cur, [auj - datetime.timedelta(days=30), auj], [r[0] for r in rows])
    out = []
    for r in rows:
        avant, maintenant = s.get(r[0], [0.0, 0.0])
        out.append({"id": r[0], "nom": r[1], "couleur": r[2], "updated_at": r[3].isoformat(),
                    "type": r[4], "type_nom": TYPES_COMPTE.get(r[4], r[4]), "defaut": r[5], "archive": r[6],
                    "banque": r[7] or "", "ordre": r[8], "nb_mouvements": r[9],
                    "dernier_releve": r[10].isoformat() if r[10] else None,
                    "solde": maintenant, "variation_30j": round(maintenant - avant, 2)})
    return out


def _ajouter_releve(cur, compte_id, solde, le, source="manuel"):
    cur.execute("""INSERT INTO finance_releve (compte_id, le, solde, source) VALUES (%s,%s,%s,%s)
                   ON CONFLICT (compte_id, le) DO UPDATE SET solde = EXCLUDED.solde, source = EXCLUDED.source,
                   cree_le = now()""", (compte_id, le, solde, source))
    cur.execute("UPDATE compte SET updated_at=now() WHERE id=%s", (compte_id,))


@router.post("/api/finance/comptes")
def create_compte(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()[:80]
    if not nom:
        raise HTTPException(400, "Le nom du compte est vide")
    solde = _lire_solde(payload.get("solde") or 0)
    type_ = payload.get("type") or "epargne"
    if type_ not in TYPES_COMPTE:
        raise HTTPException(400, "Type de compte invalide")
    couleur = _couleur(payload.get("couleur"))
    with connexion() as conn, conn.cursor() as cur:
        if not couleur:
            cur.execute("SELECT count(*) FROM compte")
            couleur = PALETTE[cur.fetchone()[0] % len(PALETTE)]
        cur.execute("SELECT 1 FROM compte WHERE defaut")
        defaut = bool(payload.get("defaut")) or cur.fetchone() is None
        if defaut:
            cur.execute("UPDATE compte SET defaut=false WHERE defaut")
        cur.execute("""INSERT INTO compte (nom, solde, couleur, type, banque, defaut)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (nom, solde, couleur, type_, (payload.get("banque") or "").strip()[:80] or None, defaut))
        new_id = cur.fetchone()[0]
        _ajouter_releve(cur, new_id, solde, _lire_date(payload.get("solde_le")), "manuel" if solde else "creation")
        conn.commit()
    return {"id": new_id, "nom": nom, "solde": solde, "couleur": couleur, "type": type_, "defaut": defaut}


@router.patch("/api/finance/comptes/{compte_id}")
def update_compte(compte_id: int, payload: dict = Body(...)):
    """solde : « ajuster le solde » (releve du jour, ou de solde_le). delta : ajoute/retire un
    montant au solde du jour (ancien bouton +/-). nom, type, banque, couleur, defaut, archive, ordre."""
    with connexion() as conn, conn.cursor() as cur:
        _verifier_compte(cur, compte_id)
        le = _lire_date(payload.get("solde_le"))
        if "delta" in payload:
            try:
                delta = float(payload["delta"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Montant invalide")
            actuel = soldes(cur, [le], [compte_id])[compte_id][0]
            _ajouter_releve(cur, compte_id, round(actuel + delta, 2), le)
        if "solde" in payload:
            _ajouter_releve(cur, compte_id, _lire_solde(payload["solde"]), le)
        if "nom" in payload:
            nom = (payload.get("nom") or "").strip()[:80]
            if nom:
                cur.execute("UPDATE compte SET nom=%s WHERE id=%s", (nom, compte_id))
        if "type" in payload:
            if payload["type"] not in TYPES_COMPTE:
                raise HTTPException(400, "Type de compte invalide")
            cur.execute("UPDATE compte SET type=%s WHERE id=%s", (payload["type"], compte_id))
        if "banque" in payload:
            cur.execute("UPDATE compte SET banque=%s WHERE id=%s",
                        ((payload.get("banque") or "").strip()[:80] or None, compte_id))
        if payload.get("couleur"):
            cur.execute("UPDATE compte SET couleur=%s WHERE id=%s", (_couleur(payload["couleur"]), compte_id))
        if "ordre" in payload:
            cur.execute("UPDATE compte SET ordre=%s WHERE id=%s", (int(payload["ordre"] or 0), compte_id))
        if payload.get("defaut") is True:
            cur.execute("UPDATE compte SET defaut=false WHERE defaut AND id<>%s", (compte_id,))
            cur.execute("UPDATE compte SET defaut=true, archive=false WHERE id=%s", (compte_id,))
        if "archive" in payload:
            cur.execute("SELECT defaut FROM compte WHERE id=%s", (compte_id,))
            if payload["archive"] and cur.fetchone()[0]:
                raise HTTPException(400, "C'est le compte par défaut : choisis d'abord un autre compte par défaut")
            cur.execute("UPDATE compte SET archive=%s WHERE id=%s", (bool(payload["archive"]), compte_id))
        conn.commit()
    return {"ok": True}


@router.delete("/api/finance/comptes/{compte_id}")
def delete_compte(compte_id: int, request: Request):
    """Le compte part a la corbeille avec ses releves, mouvements, virements et imports
    (tout revient a la restauration). Le compte par defaut ne se supprime pas s'il en reste d'autres."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom, defaut FROM compte WHERE id=%s", (compte_id,))
        r = cur.fetchone()
        if r:
            cur.execute("SELECT count(*) FROM compte WHERE id<>%s", (compte_id,))
            if r[1] and cur.fetchone()[0]:
                raise HTTPException(400, "C'est le compte par défaut : choisis d'abord un autre compte par défaut")
            ids = {}
            for table, sql in (("finance_releve", "SELECT id FROM finance_releve WHERE compte_id=%s"),
                               ("finance_import", "SELECT id FROM finance_import WHERE compte_id=%s"),
                               ("finance_mouvement", "SELECT id FROM finance_mouvement WHERE compte_id=%s"),
                               ("finance_virement", "SELECT id FROM finance_virement WHERE de_compte_id=%(c)s OR vers_compte_id=%(c)s"),
                               ("projet", "SELECT id FROM projet WHERE compte_id=%s"),
                               ("finance_abonnement", "SELECT id FROM finance_abonnement WHERE compte_id=%s")):
                cur.execute(sql, {"c": compte_id} if "%(c)s" in sql else (compte_id,))
                ids[table] = [x[0] for x in cur.fetchall()]
            solde = solde_actuel(cur, compte_id)
            n = len(ids["finance_mouvement"])
            corbeille.mettre(cur, "finance", f"Compte « {r[0]} » ({solde:.2f} €)" + (f", {n} mouvement(s)" if n else ""),
                             [("compte", [compte_id]), ("finance_releve", ids["finance_releve"]),
                              ("finance_cle_absorbee", [compte_id], "compte_id"),
                              ("finance_import", ids["finance_import"]),
                              ("finance_mouvement", ids["finance_mouvement"]),
                              ("finance_virement", ids["finance_virement"])],
                             liens=[("projet", "compte_id", compte_id, ids["projet"]),
                                    ("finance_abonnement", "compte_id", compte_id, ids["finance_abonnement"])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM compte WHERE id=%s", (compte_id,))
        conn.commit()
    return {"ok": True}


@router.get("/api/finance/comptes/{compte_id}/releves")
def list_releves(compte_id: int):
    with connexion() as conn, conn.cursor() as cur:
        _verifier_compte(cur, compte_id)
        cur.execute("SELECT id, le, solde, source FROM finance_releve WHERE compte_id=%s ORDER BY le DESC LIMIT 60",
                    (compte_id,))
        return [{"id": r[0], "le": r[1].isoformat(), "solde": float(r[2]), "source": r[3]} for r in cur.fetchall()]


@router.delete("/api/finance/releves/{releve_id}")
def delete_releve(releve_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT r.le, r.solde, c.nom FROM finance_releve r JOIN compte c ON c.id = r.compte_id
                       WHERE r.id=%s""", (releve_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "finance", f"Solde de {float(r[1]):.2f} € au {r[0].strftime('%d/%m/%Y')} ({r[2]})",
                             [("finance_releve", [releve_id])], acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_releve WHERE id=%s", (releve_id,))
        conn.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Projets d'epargne (budget cible + jauge), lies ou non a des comptes
# ---------------------------------------------------------------------------
def _mois_entre(a, b):
    return (b.year - a.year) * 12 + b.month - a.month + (b.day - a.day) / 30.0


def _comptes_du_projet(cur, payload):
    """Comptes suivis demandes : « comptes » (liste), ou « compte_id » (un seul, ancienne forme). -> liste sans doublon."""
    brut = payload["comptes"] if "comptes" in payload else [payload.get("compte_id")]
    if brut is None:
        brut = []
    if not isinstance(brut, list):
        raise HTTPException(400, "Liste de comptes invalide")
    ids = list(dict.fromkeys(i for i in map(_id_ou_none, brut) if i))
    for i in ids:
        _verifier_compte(cur, i)
    return ids


@router.get("/api/finance/projets")
def list_projets():
    auj = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT p.id, p.nom, p.budget, p.montant, p.couleur, p.updated_at,
                              COALESCE(p.comptes, ARRAY[p.compte_id]), p.echeance
                       FROM projet p ORDER BY p.created_at, p.id""")
        rows = cur.fetchall()
        lies = list({i for r in rows for i in r[6] if i})
        cur.execute("SELECT id, nom FROM compte WHERE id = ANY(%s)", (lies,))
        noms = dict(cur.fetchall())
        dates = [auj - datetime.timedelta(days=182), auj]
        s = soldes(cur, dates, lies) if lies else {}
    out = []
    for r in rows:
        budget = float(r[2])
        montant = float(r[3])
        par_mois = None
        suivis = [i for i in r[6] if i in s]             # un compte supprime est ignore
        if suivis:
            il_y_a_6_mois, montant = (sum(s[i][k] for i in suivis) for k in (0, 1))
            par_mois = round((montant - il_y_a_6_mois) / 6, 2)
        reste = max(0.0, budget - montant)
        estimee = None
        if reste == 0:
            estimee = auj.isoformat()
        elif par_mois and par_mois > 0:
            estimee = (auj + datetime.timedelta(days=round(reste / par_mois * 30.44))).isoformat()
        necessaire = None
        if r[7] and reste > 0:
            mois = _mois_entre(auj, r[7])
            necessaire = round(reste / mois, 2) if mois > 0.5 else reste
        out.append({"id": r[0], "nom": r[1], "budget": budget, "montant": round(montant, 2), "couleur": r[4],
                    "updated_at": r[5].isoformat(), "comptes": [{"id": i, "nom": noms[i], "solde": round(s[i][1], 2)} for i in suivis],
                    "compte_id": suivis[0] if suivis else None, "compte_nom": " + ".join(noms[i] for i in suivis) or None,
                    "echeance": r[7].isoformat() if r[7] else None, "reste": round(reste, 2),
                    "epargne_par_mois": par_mois, "date_estimee": estimee, "par_mois_necessaire": necessaire})
    return out


@router.post("/api/finance/projets")
def create_projet(payload: dict = Body(...)):
    nom = (payload.get("nom") or "").strip()
    if not nom:
        raise HTTPException(400, "Le nom du projet est vide")
    try:
        budget = float(payload.get("budget") or 0)
    except (TypeError, ValueError):
        budget = 0.0
    if budget <= 0:
        raise HTTPException(400, "Le budget cible doit être supérieur à 0")
    try:
        montant = max(0.0, float(payload.get("montant") or 0))
    except (TypeError, ValueError):
        montant = 0.0
    echeance = _lire_date(payload.get("echeance"), False)
    with connexion() as conn, conn.cursor() as cur:
        comptes = _comptes_du_projet(cur, payload)
        cur.execute("SELECT count(*) FROM projet")
        n = cur.fetchone()[0]
        couleur = PALETTE[n % len(PALETTE)]
        cur.execute("""INSERT INTO projet (nom, budget, montant, couleur, compte_id, comptes, echeance)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (nom, budget, montant, couleur, comptes[0] if comptes else None, comptes, echeance))
        new_id = cur.fetchone()[0]
        conn.commit()
    return {"id": new_id, "nom": nom, "budget": budget, "montant": montant, "couleur": couleur}


@router.patch("/api/finance/projets/{projet_id}")
def update_projet(projet_id: int, payload: dict = Body(...)):
    """delta : ajoute/retire un montant (plancher a 0). budget : change la cible. nom : renomme.
    comptes : les comptes suivis, leurs soldes s'additionnent (liste vide = plus de lien). echeance : date visee."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM projet WHERE id=%s", (projet_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Projet introuvable")
        if "delta" in payload:
            try:
                delta = float(payload["delta"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Montant invalide")
            # GREATEST(0, ...) : on ne peut jamais passer sous zero.
            cur.execute("UPDATE projet SET montant = GREATEST(0, montant + %s), updated_at=now() WHERE id=%s",
                        (delta, projet_id))
        if "budget" in payload:
            try:
                budget = float(payload["budget"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Budget invalide")
            if budget > 0:
                cur.execute("UPDATE projet SET budget=%s, updated_at=now() WHERE id=%s", (budget, projet_id))
        if "nom" in payload:
            nom = (payload.get("nom") or "").strip()
            if nom:
                cur.execute("UPDATE projet SET nom=%s WHERE id=%s", (nom, projet_id))
        if "comptes" in payload or "compte_id" in payload:
            comptes = _comptes_du_projet(cur, payload)
            cur.execute("UPDATE projet SET compte_id=%s, comptes=%s, updated_at=now() WHERE id=%s",
                        (comptes[0] if comptes else None, comptes, projet_id))
        if "echeance" in payload:
            cur.execute("UPDATE projet SET echeance=%s WHERE id=%s",
                        (_lire_date(payload["echeance"], False), projet_id))
        conn.commit()
    return {"ok": True}


@router.delete("/api/finance/projets/{projet_id}")
def delete_projet(projet_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM projet WHERE id=%s", (projet_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "finance", f"Projet « {r[0]} »", [("projet", [projet_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM projet WHERE id=%s", (projet_id,))
        conn.commit()
    return {"ok": True}
