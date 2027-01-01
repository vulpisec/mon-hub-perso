"""depot.py — Depot intelligent de documents (bulletins de paie, factures...).

Tu deposes un ou plusieurs PDF ; pour chacun, le hub :
  1. lit le texte du PDF (PDF « texte » ; un scan sans texte ne peut pas etre lu) ;
  2. cherche la premiere regle dont TOUS les mots-cles sont presents
     (sans tenir compte des majuscules ni des accents) ;
  3. trouve la periode du document (« Periode du 01/10/2026 au 31/10/2026 »,
     « octobre 2026 », « 10/2026 »...) ;
  4. le renomme et le range selon les modeles de la regle, en creant les
     dossiers qui manquent. Ex. dossier « Administratif/Travail/{annee}/Bulletins de paie »,
     nom « {annee}-{mois} Bulletin de paie » -> 2026-10 Bulletin de paie.pdf ;
  5. un document deja depose (meme contenu) est ignore.
Sans regle correspondante, le document va dans le dossier « À classer ».
Variables des modeles : {annee}, {mois} (01-12), {mois_nom} (octobre), {nom} (nom d'origine).
"""
import datetime
import hashlib
import io
import os
import re
import unicodedata
import uuid

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile

from db import connexion
from commun import FICHIERS_DIR
import corbeille

router = APIRouter()

TAILLE_MAX = 30 * 1024 * 1024
A_CLASSER = "À classer"
MOIS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre",
        "octobre", "novembre", "decembre"]
MOIS_AFFICHES = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
                 "octobre", "novembre", "décembre"]


def normaliser(texte):
    t = unicodedata.normalize("NFKD", texte or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return " ".join(t.replace("’", "'").split())


def texte_pdf(data):
    """Texte des premieres pages d'un PDF ('' si illisible, chiffre ou scanne)."""
    try:
        from pypdf import PdfReader
        lecteur = PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in lecteur.pages[:5])
    except Exception as e:
        print("Depot : lecture du PDF impossible :", e)
        return ""


def periode(texte_norm, defaut=None):
    """(annee, mois) du document, ou defaut."""
    # 1) « periode du 01/10/2026 au ... », « periode : 01/10/2026 »
    m = re.search(r"periode[^0-9]{0,40}(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", texte_norm)
    if m:
        return int(m.group(3)), int(m.group(2))
    # 2) « periode : 10/2026 »
    m = re.search(r"periode[^0-9]{0,40}(\d{1,2})[/.-](\d{4})", texte_norm)
    if m and 1 <= int(m.group(1)) <= 12:
        return int(m.group(2)), int(m.group(1))
    # 3) « octobre 2026 » : le couple mois/annee le plus frequent
    compte = {}
    for nom_mois, an in re.findall(r"\b(" + "|".join(MOIS) + r")\s+(20\d{2})\b", texte_norm):
        cle = (int(an), MOIS.index(nom_mois) + 1)
        compte[cle] = compte.get(cle, 0) + 1
    if compte:
        return max(compte.items(), key=lambda kv: kv[1])[0]
    # 4) premiere date complete
    m = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](20\d{2})\b", texte_norm)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(3)), int(m.group(2))
    return defaut


def _remplir(modele, annee, mois, nom):
    valeurs = {"annee": f"{annee:04d}", "mois": f"{mois:02d}", "mois_nom": MOIS_AFFICHES[mois - 1], "nom": nom}
    return re.sub(r"\{(annee|mois|mois_nom|nom)\}", lambda m: valeurs[m.group(1)], modele)


def _propre(segment):
    """Nom de dossier ou de fichier sans caracteres genants."""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", segment).strip(" .")
    return s[:120] or "Sans nom"


def _dossier(cur, chemin):
    """Id du dossier « A/B/C », cree au besoin (comparaison sans majuscules ni accents)."""
    parent = None
    for seg in [_propre(x) for x in chemin.split("/") if x.strip()]:
        if parent is None:
            cur.execute("SELECT id, nom FROM dossier WHERE parent_id IS NULL")
        else:
            cur.execute("SELECT id, nom FROM dossier WHERE parent_id=%s", (parent,))
        existant = next((i for i, n in cur.fetchall() if normaliser(n) == normaliser(seg)), None)
        if existant is None:
            cur.execute("INSERT INTO dossier (nom, parent_id) VALUES (%s, %s) RETURNING id", (seg, parent))
            existant = cur.fetchone()[0]
        parent = existant
    return parent


def _regles(cur):
    cur.execute("SELECT id, nom, mots_cles, dossier, nom_fichier FROM doc_regle WHERE actif ORDER BY ordre, id")
    return cur.fetchall()


def deposer(nom_origine, data, type_mime=None):
    """Range UN document. Renvoie un dict decrivant le resultat."""
    nom_origine = os.path.basename(nom_origine or "document")
    base, ext = os.path.splitext(nom_origine)
    ext = ext.lower() or ".pdf"
    if len(data) > TAILLE_MAX:
        return {"fichier": nom_origine, "statut": "erreur", "message": "Fichier trop volumineux (30 Mo maximum)."}
    sha = hashlib.sha256(data).hexdigest()
    texte = normaliser(texte_pdf(data)) if ext == ".pdf" else ""
    auj = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT f.id, f.nom_original FROM fichier f WHERE f.sha256=%s LIMIT 1", (sha,))
        dej = cur.fetchone()
        if dej:
            return {"fichier": nom_origine, "statut": "doublon", "message": f"Déjà présent (« {dej[1]} »).", "id": dej[0]}
        regle = None
        for rid, rnom, mots, dossier_modele, nom_modele in _regles(cur):
            if texte and all(normaliser(m) in texte for m in mots):
                regle = (rid, rnom, dossier_modele, nom_modele)
                break
        if regle:
            an, mo = periode(texte, (auj.year, auj.month))
            chemin = _remplir(regle[2], an, mo, base)
            nom_final = _propre(_remplir(regle[3], an, mo, base)) + ext
        else:
            chemin, nom_final = A_CLASSER, nom_origine
        dossier_id = _dossier(cur, chemin)
        # Meme nom deja present dans le dossier (ex. bulletin rectificatif) : suffixe (2), (3)...
        cur.execute("SELECT nom_original FROM fichier WHERE dossier_id=%s", (dossier_id,))
        noms = {n.lower() for (n,) in cur.fetchall()}
        candidat, n = nom_final, 2
        while candidat.lower() in noms:
            candidat = f"{os.path.splitext(nom_final)[0]} ({n}){ext}"
            n += 1
        nom_stockage = f"{uuid.uuid4().hex}{ext}"
        with open(os.path.join(FICHIERS_DIR, nom_stockage), "wb") as out:
            out.write(data)
        cur.execute("""INSERT INTO fichier (dossier_id, nom_original, nom_stockage, taille, type_mime, sha256)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (dossier_id, candidat, nom_stockage, len(data), type_mime or "application/pdf", sha))
        fid = cur.fetchone()[0]
        if regle:
            cur.execute("UPDATE doc_regle SET nb_ranges = nb_ranges + 1 WHERE id=%s", (regle[0],))
        conn.commit()
    if regle:
        return {"fichier": nom_origine, "statut": "range", "id": fid, "regle": regle[1],
                "dossier": chemin, "nom": candidat, "dossier_id": dossier_id}
    msg = ("Aucune règle ne correspond." if texte else
           "Texte illisible (scan ou PDF protégé) : à ranger à la main.")
    return {"fichier": nom_origine, "statut": "a_classer", "id": fid, "dossier": A_CLASSER,
            "nom": candidat, "dossier_id": dossier_id, "message": msg}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.post("/api/documents/depot")
def documents_depot(files: list[UploadFile] = File(...)):
    return {"resultats": [deposer(f.filename, f.file.read(TAILLE_MAX + 1), f.content_type) for f in files]}


def _ligne(r):
    return {"id": r[0], "nom": r[1], "mots_cles": list(r[2] or []), "dossier": r[3], "nom_fichier": r[4],
            "actif": r[5], "ordre": r[6], "nb_ranges": r[7]}


def _lire_regle(payload, partiel=False):
    out = {}
    if not partiel or "nom" in payload:
        nom = " ".join((payload.get("nom") or "").split())[:80]
        if not nom:
            raise HTTPException(400, "Donne un nom à la règle.")
        out["nom"] = nom
    if not partiel or "mots_cles" in payload:
        mots = payload.get("mots_cles")
        if isinstance(mots, str):
            mots = mots.split(",")
        mots = [" ".join(str(m).split())[:60] for m in (mots or []) if str(m).strip()][:10]
        if not mots:
            raise HTTPException(400, "Indique au moins un mot-clé présent dans ce type de document.")
        out["mots_cles"] = mots
    if not partiel or "dossier" in payload:
        d = "/".join(x.strip() for x in str(payload.get("dossier") or "").split("/") if x.strip())[:300]
        if not d:
            raise HTTPException(400, "Indique le dossier de rangement (ex. Administratif/Factures/{annee}).")
        out["dossier"] = d
    if not partiel or "nom_fichier" in payload:
        n = " ".join(str(payload.get("nom_fichier") or "").split())[:150] or "{annee}-{mois} {nom}"
        out["nom_fichier"] = n
    if "actif" in payload:
        out["actif"] = bool(payload["actif"])
    return out


_COLS = "id, nom, mots_cles, dossier, nom_fichier, actif, ordre, nb_ranges"


@router.get("/api/documents/regles")
def regles_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_COLS} FROM doc_regle ORDER BY ordre, id")
        return [_ligne(r) for r in cur.fetchall()]


@router.post("/api/documents/regles")
def regles_ajouter(payload: dict = Body(...)):
    r = _lire_regle(payload)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(max(ordre), 0) + 1 FROM doc_regle")
        ordre = cur.fetchone()[0]
        cur.execute(f"INSERT INTO doc_regle (nom, mots_cles, dossier, nom_fichier, ordre) VALUES (%s,%s,%s,%s,%s) "
                    f"RETURNING {_COLS}", (r["nom"], r["mots_cles"], r["dossier"], r["nom_fichier"], ordre))
        ligne = cur.fetchone()
        conn.commit()
    return _ligne(ligne)


@router.patch("/api/documents/regles/{rid}")
def regles_modifier(rid: int, payload: dict = Body(...)):
    r = _lire_regle(payload, partiel=True)
    if not r:
        raise HTTPException(400, "Rien à modifier.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE doc_regle SET {', '.join(k + '=%s' for k in r)} WHERE id=%s RETURNING {_COLS}",
                    list(r.values()) + [rid])
        ligne = cur.fetchone()
        conn.commit()
    if not ligne:
        raise HTTPException(404, "Règle introuvable.")
    return _ligne(ligne)


@router.delete("/api/documents/regles/{rid}")
def regles_supprimer(rid: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom FROM doc_regle WHERE id=%s FOR UPDATE", (rid,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Règle introuvable.")
        corbeille.mettre(cur, "documents", f"Règle de rangement « {r[0]} »", [("doc_regle", [rid])],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM doc_regle WHERE id=%s", (rid,))
        conn.commit()
    return {"ok": True}
