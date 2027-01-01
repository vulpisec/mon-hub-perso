"""finance_import.py — Import du releve bancaire (CSV, OFX, QIF) et regles de categorie (lot 33).

Le fichier est telecharge par l'utilisateur sur le site de sa banque puis depose dans le hub (aucun
agregateur : rien ne sort de la machine, et aucun code d'acces bancaire n'est demande).

Formats : OFX, QIF, CAMT (XML ISO 20022), MT940, XLSX et CSV. Un CSV n'a pas de norme : ses colonnes sont
reconnues par leurs titres (francais, anglais, allemand, italien, espagnol), ou choisies a la main.

Deroulement :
1. POST /api/finance/import/apercu (fichier + compte) : le fichier est lu (format reconnu seul,
   colonnes d'un CSV reconnues par leur titre, ou devinees), chaque ligne recoit un statut :
   « doublon » (deja importee : meme cle), « rapproche » (une saisie a la main ou une operation
   recurrente du meme montant, a 4 jours pres : elle est gardee et marquee), ou « nouveau », avec
   la categorie proposee par les regles. Rien n'est ecrit.
2. POST /api/finance/import : les lignes cochees sont enregistrees (la cle anti-doublon est
   verifiee de nouveau), le solde lu dans le releve (OFX) devient un releve de solde du compte.
3. Un import se defait en entier (corbeille) depuis l'historique.

Cle anti-doublon : l'identifiant de l'operation (FITID) dans un OFX ; sinon une empreinte
date + montant + libelle + rang parmi les lignes identiques du fichier (deux exports qui se
chevauchent donnent les memes cles).
"""
import csv
import datetime
import hashlib
import io
import json
import re
import unicodedata

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile

from db import connexion
import corbeille
import finance
import finance_formats

router = APIRouter()

TAILLE_MAX = 5 * 1024 * 1024
JOURS_RAPPROCHEMENT = 4

# Mots sans valeur pour reconnaitre un commercant dans un libelle bancaire.
BRUIT = set("""cb carte prlv prelevement prelev sepa vir virement inst instantane recu emis paiement paie par achat
de du le la les des a au aux en sur fact facture retrait dab ref mandat ech echeance com ecom web www fr com
sas sa sarl eurl x xx xxx eur euro euros frais date le l d n no num et pour """.split())


# ---------------------------------------------------------------------------
# Libelles et regles
# ---------------------------------------------------------------------------
def norm(texte):
    t = unicodedata.normalize("NFKD", str(texte or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def motif_de(libelle):
    """« PRLV SEPA FREE MOBILE 12/11 » -> « free mobile » : les mots qui designent le commercant."""
    mots = [m for m in norm(libelle).split()
            if m not in BRUIT and len(m) > 1 and not any(ch.isdigit() for ch in m)]
    if not mots:
        mots = norm(libelle).split()[:1]
    return " ".join(mots[:3])


def _regles(cur):
    cur.execute("SELECT id, motif, categorie_id FROM finance_regle ORDER BY length(motif) DESC, id")
    return [(r[0], norm(r[1]).split(), r[2]) for r in cur.fetchall() if norm(r[1])]


def _categorie(regles, libelle):
    texte = norm(libelle)
    for rid, mots, cat in regles:
        if all(m in texte for m in mots):
            return rid, cat
    return None, None


def categorie_par_regle(cur, libelle, regles=None):
    rid, cat = _categorie(regles if regles is not None else _regles(cur), libelle)
    if rid:
        cur.execute("UPDATE finance_regle SET utilisee = utilisee + 1 WHERE id=%s", (rid,))
    return cat


def creer_regle(cur, motif, categorie_id, appliquer=True):
    """Cree (ou redirige) la regle « motif -> categorie » ; appliquer : range aussi les depenses
    sans categorie qui y correspondent."""
    motif = " ".join(norm(motif).split())[:80]
    if not motif:
        raise HTTPException(400, "Donne au moins un mot du libellé (ex. carrefour)")
    finance._verifier_categorie(cur, categorie_id)
    cur.execute("SELECT id FROM finance_regle WHERE motif=%s", (motif,))
    r = cur.fetchone()
    if r:
        rid = r[0]
        cur.execute("UPDATE finance_regle SET categorie_id=%s WHERE id=%s", (categorie_id, rid))
    else:
        cur.execute("INSERT INTO finance_regle (motif, categorie_id) VALUES (%s,%s) RETURNING id", (motif, categorie_id))
        rid = cur.fetchone()[0]
    appliquees = _appliquer(cur, [(rid, motif.split(), categorie_id)]) if appliquer else 0
    return {"id": rid, "motif": motif, "categorie_id": categorie_id, "appliquees": appliquees}


def _appliquer(cur, regles):
    cur.execute("SELECT id, libelle FROM finance_mouvement WHERE type='depense' AND categorie_id IS NULL "
                "AND libelle IS NOT NULL")
    n = 0
    for mid, libelle in cur.fetchall():
        rid, cat = _categorie(regles, libelle)
        if cat:
            cur.execute("UPDATE finance_mouvement SET categorie_id=%s WHERE id=%s", (cat, mid))
            cur.execute("UPDATE finance_regle SET utilisee = utilisee + 1 WHERE id=%s", (rid,))
            n += 1
    return n


@router.get("/api/finance/regles")
def regles_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT r.id, r.motif, r.categorie_id, c.nom, c.couleur, r.utilisee FROM finance_regle r
                       JOIN finance_categorie c ON c.id = r.categorie_id ORDER BY lower(c.nom), r.motif""")
        return [{"id": r[0], "motif": r[1], "categorie_id": r[2], "categorie_nom": r[3], "couleur": r[4],
                 "utilisee": r[5]} for r in cur.fetchall()]


@router.post("/api/finance/regles")
def regles_ajouter(payload: dict = Body(...)):
    cat = finance._id_ou_none(payload.get("categorie_id"))
    if cat is None:
        raise HTTPException(400, "Choisis une catégorie")
    with connexion() as conn, conn.cursor() as cur:
        r = creer_regle(cur, payload.get("motif"), cat, appliquer=payload.get("appliquer", True) is not False)
        conn.commit()
    return r


@router.patch("/api/finance/regles/{regle_id}")
def regles_modifier(regle_id: int, payload: dict = Body(...)):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM finance_regle WHERE id=%s", (regle_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Règle introuvable")
        if "motif" in payload:
            motif = " ".join(norm(payload.get("motif")).split())[:80]
            if not motif:
                raise HTTPException(400, "Donne au moins un mot du libellé")
            cur.execute("UPDATE finance_regle SET motif=%s WHERE id=%s", (motif, regle_id))
        if "categorie_id" in payload:
            cat = finance._id_ou_none(payload["categorie_id"])
            if cat is None:
                raise HTTPException(400, "Choisis une catégorie")
            finance._verifier_categorie(cur, cat)
            cur.execute("UPDATE finance_regle SET categorie_id=%s WHERE id=%s", (cat, regle_id))
        conn.commit()
    return {"ok": True}


@router.delete("/api/finance/regles/{regle_id}")
def regles_supprimer(regle_id: int, request: Request):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT motif FROM finance_regle WHERE id=%s", (regle_id,))
        r = cur.fetchone()
        if r:
            corbeille.mettre(cur, "finance", f"Règle « {r[0]} »", [("finance_regle", [regle_id])],
                             acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_regle WHERE id=%s", (regle_id,))
        conn.commit()
    return {"ok": True}


@router.post("/api/finance/regles/appliquer")
def regles_appliquer():
    """Range les depenses sans categorie avec toutes les regles."""
    with connexion() as conn, conn.cursor() as cur:
        n = _appliquer(cur, _regles(cur))
        conn.commit()
    return {"appliquees": n}


@router.post("/api/finance/mouvements/ranger")
def mouvements_ranger(payload: dict = Body(...)):
    """{mouvements: [ids], categorie_id, motif?} : ces depenses vont dans cette categorie ; motif : et les prochaines aussi.
    Sert aux propositions de Navi acceptees par l'utilisateur (lot 73)."""
    cat = finance._id_ou_none(payload.get("categorie_id"))
    ids = payload.get("mouvements")
    if cat is None:
        raise HTTPException(400, "Choisis une catégorie")
    if not isinstance(ids, list) or len(ids) > 500 or any(not isinstance(i, int) or isinstance(i, bool) for i in ids):
        raise HTTPException(400, "Mouvements invalides (500 au plus)")
    with connexion() as conn, conn.cursor() as cur:
        finance._verifier_categorie(cur, cat)
        cur.execute("UPDATE finance_mouvement SET categorie_id=%s WHERE id = ANY(%s) AND type='depense'", (cat, ids))
        n = cur.rowcount
        if payload.get("motif"):
            creer_regle(cur, payload["motif"], cat, appliquer=False)
        conn.commit()
    return {"rangees": n}


# ---------------------------------------------------------------------------
# Lecture des fichiers
# ---------------------------------------------------------------------------
def lire_montant(s):
    """« -1 234,56 € », « 12.30 », « (45,00) », « +3,2 » -> nombre ; None si ce n'est pas un montant."""
    if s is None:
        return None
    t = str(s).strip().replace(" ", "").replace(" ", "").replace(" ", "")
    t = re.sub(r"(?i)(eur|euros?|€)", "", t)
    negatif = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if t.endswith("-"):
        negatif, t = True, t[:-1]
    if not re.fullmatch(r"[+-]?\d[\d.,']*", t or ""):
        return None
    t = t.replace("'", "")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".") if t.count(",") == 1 else t.replace(",", "")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return -abs(v) if negatif else v


_FORMATS_DATE = ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y", "%d.%m.%y", "%Y/%m/%d", "%Y%m%d",
                 "%d %b %Y", "%d-%b-%Y", "%b %d, %Y")


def lire_date(s, formats=None):
    t = str(s or "").strip()
    if not t:
        return None
    if not re.search(r"[A-Za-z]{3}", t):
        t = re.split(r"[ T]", t)[0]
    for f in formats or _FORMATS_DATE:
        try:
            d = datetime.datetime.strptime(t, f).date()
        except ValueError:
            continue
        if 1990 <= d.year <= 2100:
            return d
    return None


def _decoder(brut):
    if brut[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return brut.decode("utf-16", "replace")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return brut.decode(enc)
        except UnicodeDecodeError:
            continue
    return brut.decode("latin-1", "replace")


def _ofx(texte):
    def champ(bloc, tag):
        m = re.search(rf"<{tag}>\s*([^<\r\n]*)", bloc, re.I)
        return m.group(1).strip() if m else ""

    lignes = []
    for m in re.finditer(r"<STMTTRN>(.*?)(?=</STMTTRN>|<STMTTRN>|</BANKTRANLIST>)", texte, re.S | re.I):
        bloc = m.group(1)
        d = lire_date(champ(bloc, "DTPOSTED")[:8])
        montant = lire_montant(champ(bloc, "TRNAMT"))
        if not d or montant is None:
            continue
        nom, memo = champ(bloc, "NAME"), champ(bloc, "MEMO")
        libelle = nom if not memo or memo in nom else (f"{nom} {memo}".strip())
        lignes.append({"date": d, "montant": montant, "libelle": libelle, "fitid": champ(bloc, "FITID")})
    solde = None
    m = re.search(r"<LEDGERBAL>(.*?)(?=</LEDGERBAL>|<AVAILBAL>|</STMTRS>|$)", texte, re.S | re.I)
    if m:
        s, d = lire_montant(champ(m.group(1), "BALAMT")), lire_date(champ(m.group(1), "DTASOF")[:8])
        if s is not None and d:
            solde = {"le": d, "solde": s}
    return lignes, solde


def _qif(texte):
    lignes, courant = [], {}
    for ligne in texte.splitlines():
        ligne = ligne.rstrip()
        if not ligne or ligne.startswith("!"):
            continue
        if ligne.startswith("^"):
            d, montant = lire_date(courant.get("D", "").replace("'", "/")), lire_montant(courant.get("T") or courant.get("U"))
            if d and montant is not None:
                libelle = " ".join(x for x in (courant.get("P", ""), courant.get("M", "")) if x).strip()
                lignes.append({"date": d, "montant": montant, "libelle": libelle, "fitid": ""})
            courant = {}
        else:
            courant[ligne[0]] = ligne[1:].strip()
    return lignes, None


MOTS_LIBELLE = ("libelle", "label", "description", "intitule", "nature", "tiers", "beneficiaire", "payee",
                "wording", "operation", "detail", "complement", "information", "memo", "commentaire", "communication", "motif",
                "merchant", "counterparty", "narrative", "name", "text", "verwendungszweck", "buchungstext",
                "auftraggeber", "empfaenger", "empfanger", "beguenstigter", "begunstigter", "beschreibung", "causale", "descrizione", "concepto",
                "descripcion")
# Titres de colonnes des autres langues. « date » (francais, anglais) est cherche partout dans le titre.
MOTS_DATE = ("date", "datum", "buchungstag", "fecha", "data", "data contabile", "data operazione")
MOTS_MONTANT = ("montant", "amount", "betrag", "importe", "importo", "umsatz")
MOTS_DEBIT = ("debit", "money out", "paid out", "withdrawal", "belastung", "lastschrift", "soll", "addebit", "uscite", "cargo")
MOTS_CREDIT = ("credit", "money in", "paid in", "deposit", "gutschrift", "haben", "accredit", "entrate", "abono")


def _titre_date(c):
    return "date" in c.split() or c.startswith("date") or "datum" in c or c in MOTS_DATE or c.startswith(("fecha ", "data "))


def _colonnes_par_entete(entete):
    n = [norm(c) for c in entete]
    col = {"date": None, "libelle": [], "montant": None, "debit": None, "credit": None}
    dates = [i for i, c in enumerate(n) if "date" in c or _titre_date(c)]
    if dates:
        pref = [i for i in dates if "operation" in n[i] or "comptable" in n[i] or n[i] == "date" or "buchung" in n[i] or "booking" in n[i]]
        sans_valeur = [i for i in dates if not any(m in n[i] for m in ("valeur", "value", "valuta", "valor", "wert"))]
        col["date"] = (pref or sans_valeur or dates)[0]
    for i, c in enumerate(n):
        if i in dates:
            continue
        if any(m in c for m in MOTS_DEBIT) and col["debit"] is None:
            col["debit"] = i
        elif any(m in c for m in MOTS_CREDIT) and col["credit"] is None:
            col["credit"] = i
        elif (any(m in c for m in MOTS_MONTANT) or c in ("somme", "valeur")) and col["montant"] is None:
            col["montant"] = i
        elif any(m in c for m in MOTS_LIBELLE) and "categ" not in c and "solde" not in c:
            col["libelle"].append(i)
    return col


def _colonnes_devinees(rangs):
    """Sans ligne de titres : la colonne de dates, celle des montants, le texte le plus long."""
    largeur = max((len(r) for r in rangs), default=0)
    col = {"date": None, "libelle": [], "montant": None, "debit": None, "credit": None}
    if not rangs:
        return col

    def part(i, f):
        vals = [r[i] for r in rangs if i < len(r) and r[i].strip()]
        return sum(1 for v in vals if f(v) is not None) / len(vals) if vals else 0

    for i in range(largeur):
        if part(i, lire_date) >= 0.8:
            col["date"] = i
            break
    montants = [i for i in range(largeur) if i != col["date"] and part(i, lire_montant) >= 0.8]
    if montants:
        col["montant"] = montants[0]
    textes = [(sum(len(r[i]) for r in rangs if i < len(r)), i) for i in range(largeur)
              if i != col["date"] and i not in montants]
    if textes:
        col["libelle"] = [max(textes)[1]]
    return col


def _mois_en_premier(valeurs):
    """« 10/25/2026 » : ecriture americaine, reconnue quand une date du fichier serait impossible autrement."""
    vues = [v for v in valeurs if re.match(r"\d{1,2}/\d{1,2}/\d{2,4}\b", v)]
    return bool(vues) and any(lire_date(v) is None for v in vues) and all(lire_date(v, ("%m/%d/%Y", "%m/%d/%y")) for v in vues)


def _csv(texte, colonnes=None):
    lignes_brutes = [l for l in texte.splitlines() if l.strip()]
    echantillon = lignes_brutes[:40]
    sep = max((";", ",", "\t", "|"), key=lambda s: sum(1 for l in echantillon if l.count(s) >= 1) * 100
              + sum(l.count(s) for l in echantillon) / 1000)
    return _tableau([[c.strip() for c in r] for r in csv.reader(io.StringIO("\n".join(lignes_brutes)), delimiter=sep)], sep, colonnes)


def _tableau(rangs, sep="", colonnes=None):
    """Lignes deja decoupees (CSV ou classeur) -> operations."""
    entete_i = None
    for i, r in enumerate(rangs[:30]):
        n = [norm(c) for c in r]
        if any(_titre_date(c) for c in n) and len(r) >= 2:
            entete_i = i
            break
    solde = None
    for r in rangs[:entete_i if entete_i is not None else 0]:
        texte_r = norm(" ".join(r))
        if "solde" in texte_r:
            montants = [lire_montant(c) for c in r if lire_montant(c) is not None and not lire_date(c)]
            d = next((lire_date(x) for c in r for x in re.findall(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{2,4}", c) if lire_date(x)), None)
            if montants:
                solde = {"le": d or datetime.date.today(), "solde": montants[-1]}
                break
    entete = rangs[entete_i] if entete_i is not None else None
    donnees = rangs[entete_i + 1:] if entete_i is not None else rangs
    col = _colonnes_par_entete(entete) if entete else _colonnes_devinees(donnees[:50])
    inverser = False
    if colonnes:
        for k in ("date", "montant", "debit", "credit"):
            if k in colonnes:
                col[k] = None if colonnes[k] in (None, "", -1) else int(colonnes[k])
        if "libelle" in colonnes:
            col["libelle"] = [int(x) for x in (colonnes["libelle"] or [])]
        inverser = bool(colonnes.get("inverser"))
    americain = ("%m/%d/%Y", "%m/%d/%y") if col["date"] is not None and _mois_en_premier([r[col["date"]] for r in donnees if col["date"] < len(r)]) else None
    lignes, ignorees = [], 0
    for r in donnees:
        def cellule(i):
            return r[i] if i is not None and i < len(r) else ""
        d = lire_date(cellule(col["date"]), americain)
        montant = None
        if col["montant"] is not None:
            montant = lire_montant(cellule(col["montant"]))
        elif col["debit"] is not None or col["credit"] is not None:
            deb, cre = lire_montant(cellule(col["debit"])), lire_montant(cellule(col["credit"]))
            if deb is not None or cre is not None:
                montant = abs(cre or 0) - abs(deb or 0)
        if not d or montant is None or montant == 0:
            ignorees += 1
            continue
        libelle = " ".join(cellule(i) for i in col["libelle"] if cellule(i)).strip()
        lignes.append({"date": d, "montant": -montant if inverser else montant,
                       "libelle": " ".join(libelle.split()), "fitid": ""})
    infos = {"separateur": sep, "entetes": entete, "colonnes": col, "inverser": inverser,
             "exemple": (donnees[:5] if donnees else []), "ignorees": ignorees}
    return lignes, solde, infos


# Export detaille de certains courtiers et neobanques : une ligne par operation, avec type, frais et
# impot a part, identifiant unique. Les achats et ventes de titres deplacent de l'argent
# entre le compte especes et le portefeuille : ce ne sont ni des depenses ni des revenus, ils sont
# decoches par defaut. Frais et impots deviennent des lignes a part.
DETAIL_COLONNES = {"datetime", "date", "type", "amount", "fee", "tax", "transaction_id", "description"}
DETAIL_TITRES = {"BUY", "SELL", "SAVINGS_PLAN", "SAVEBACK", "ROUND_UP"}


def _est_detaille(entete):
    return DETAIL_COLONNES <= {norm(c).replace(" ", "_") for c in entete}


def _detaille(texte):
    rangs = list(csv.reader(io.StringIO(texte.lstrip("\ufeff")), delimiter=","))
    entete = [norm(c).replace(" ", "_") for c in rangs[0]]
    lignes, ignorees = [], 0
    for r in rangs[1:]:
        if not any(x.strip() for x in r):
            continue
        v = dict(zip(entete, r))
        d = lire_date(v.get("date") or v.get("datetime"))
        montant = lire_montant(v.get("amount"))
        if not d or montant is None:
            ignorees += 1
            continue
        genre = (v.get("type") or "").upper()
        nom = " ".join(re.sub(r"null$", "", v.get("name") or "").split())
        desc = " ".join(re.sub(r"null$", "", v.get("description") or "").split())
        libelle = nom or desc
        if genre in DETAIL_TITRES and nom:
            libelle = ("Achat" if montant < 0 else "Vente") + " de titres " + nom
        nature = ("titres" if genre in DETAIL_TITRES else "virement" if genre.startswith("TRANSFER")
                  else "interets" if genre in ("INTEREST_PAYMENT", "DIVIDEND") else "carte" if genre == "CARD_TRANSACTION"
                  else "autre")
        tid = (v.get("transaction_id") or "").strip()
        if montant:
            lignes.append({"date": d, "montant": montant, "libelle": libelle, "fitid": "", "cle_fixe": "op:" + tid if tid else "",
                           "nature": nature, "importer_defaut": nature != "titres"})
        for champ, quoi in (("fee", "Frais"), ("tax", "Impôt")):
            m = lire_montant(v.get(champ))
            if m:
                lignes.append({"date": d, "montant": -abs(m), "libelle": quoi + (f" ({nom})" if nom else ""),
                               "fitid": "", "cle_fixe": f"op:{tid}:{champ}" if tid else "", "nature": "frais",
                               "importer_defaut": True})
    return lignes, None, {"separateur": ",", "entetes": rangs[0], "colonnes": None, "inverser": False,
                          "exemple": [], "ignorees": ignorees, "profil": "opérations détaillées"}


def lire_fichier(brut, nom="", colonnes=None):
    """{format, lignes:[{date, montant (signe), libelle, cle}], solde, infos}."""
    if brut[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("Ancien format Excel (.xls) : ouvre-le et enregistre-le en .xlsx ou en CSV.")
    classeur = finance_formats.xlsx(brut) if brut[:4] == b"PK\x03\x04" else None
    texte = "" if classeur is not None else _decoder(brut)
    debut = texte.lstrip()[:2000].upper()
    infos = {}
    if classeur is not None:
        fmt, (lignes, solde, infos) = "xlsx", _tableau(classeur, "", colonnes)
    elif "URN:ISO:STD:ISO:20022" in debut or "<BKTOCSTMR" in debut:
        fmt, (lignes, solde) = "camt", finance_formats.camt(brut)
    elif finance_formats.est_mt940(texte):
        fmt, (lignes, solde) = "mt940", finance_formats.mt940(texte)
    elif "<OFX" in debut or "OFXHEADER" in debut or nom.lower().endswith((".ofx", ".qfx")):
        fmt, (lignes, solde) = "ofx", _ofx(texte)
    elif debut.startswith("!TYPE") or nom.lower().endswith(".qif"):
        fmt, (lignes, solde) = "qif", _qif(texte)
    else:
        fmt = "csv"
        premiere = next(csv.reader(io.StringIO(texte.lstrip("\ufeff").split("\n", 1)[0])), [])
        if not colonnes and _est_detaille(premiere):
            lignes, solde, infos = _detaille(texte)
        else:
            lignes, solde, infos = _csv(texte, colonnes)
    rangs = {}
    for l in lignes:
        l["libelle"] = (l["libelle"] or "")[:200]
        l.setdefault("nature", "")
        l.setdefault("importer_defaut", True)
        if l.get("cle_fixe"):
            l["cle"] = l.pop("cle_fixe")[:80]
        elif l["fitid"]:
            l["cle"] = "ofx:" + l["fitid"][:70]
        else:
            base = f"{l['date'].isoformat()}|{l['montant']:.2f}|{norm(l['libelle'])}"
            rangs[base] = rangs.get(base, 0) + 1
            l["cle"] = "h:" + hashlib.sha1(f"{base}|{rangs[base]}".encode()).hexdigest()[:24]
        l.pop("cle_fixe", None)
        del l["fitid"]
    return {"format": fmt, "lignes": lignes, "solde": solde, "infos": infos}


# ---------------------------------------------------------------------------
# Apercu puis import
# ---------------------------------------------------------------------------
def _statuts(cur, compte_id, lignes):
    """Ajoute statut, rapprocher_id et categorie_id proposee a chaque ligne (sans rien ecrire)."""
    regles = _regles(cur)
    cles = [l["cle"] for l in lignes]
    cur.execute("SELECT cle_import FROM finance_mouvement WHERE compte_id=%s AND cle_import = ANY(%s)",
                (compte_id, cles))
    connues = {r[0] for r in cur.fetchall()}
    cur.execute("SELECT cle FROM finance_cle_absorbee WHERE compte_id=%s AND cle = ANY(%s)", (compte_id, cles))
    connues |= {r[0] for r in cur.fetchall()}
    if lignes:
        d1 = min(l["date"] for l in lignes) - datetime.timedelta(days=JOURS_RAPPROCHEMENT)
        d2 = max(l["date"] for l in lignes) + datetime.timedelta(days=JOURS_RAPPROCHEMENT)
        cur.execute("""SELECT id, type, montant, date_op, libelle FROM finance_mouvement
                       WHERE compte_id=%s AND cle_import IS NULL AND date_op BETWEEN %s AND %s ORDER BY date_op, id""",
                    (compte_id, d1, d2))
        saisies = [list(r) for r in cur.fetchall()]
    else:
        saisies = []
    utilisees = set()
    for l in lignes:
        l["type"] = "revenu" if l["montant"] > 0 else "depense"
        l["rapprocher_id"], l["rapprocher_libelle"], l["categorie_id"] = None, None, None
        l["importer"] = l.get("importer_defaut", True)
        if l["cle"] in connues:
            l["statut"], l["importer"] = "doublon", False
            continue
        candidats = [s for s in saisies if s[0] not in utilisees and s[1] == l["type"]
                     and abs(float(s[2]) - abs(l["montant"])) < 0.005
                     and abs((s[3] - l["date"]).days) <= JOURS_RAPPROCHEMENT]
        if candidats:
            s = min(candidats, key=lambda s: abs((s[3] - l["date"]).days))
            utilisees.add(s[0])
            l["statut"], l["rapprocher_id"], l["rapprocher_libelle"] = "rapproche", s[0], s[4] or ""
            continue
        l["statut"] = "nouveau"
        if l["type"] == "depense":
            _, l["categorie_id"] = _categorie(regles, l["libelle"])
    return lignes


def _json_ligne(l):
    return dict(l, date=l["date"].isoformat())


@router.post("/api/finance/import/apercu")
async def import_apercu(fichier: UploadFile = File(...), compte_id: int = Form(...), colonnes: str = Form("")):
    brut = await fichier.read(TAILLE_MAX + 1)
    if len(brut) > TAILLE_MAX:
        raise HTTPException(400, "Fichier trop gros (5 Mo au plus)")
    if not brut.strip():
        raise HTTPException(400, "Fichier vide")
    try:
        choix = json.loads(colonnes) if colonnes else None
    except ValueError:
        raise HTTPException(400, "Choix des colonnes illisible")
    try:
        lu = lire_fichier(brut, fichier.filename or "", choix)
    except ValueError as e:
        raise HTTPException(400, str(e)[:200])
    with connexion() as conn, conn.cursor() as cur:
        finance._verifier_compte(cur, compte_id)
        lignes = _statuts(cur, compte_id, lu["lignes"])
        conn.rollback()        # les compteurs des regles ne bougent qu'a l'import reel
    resume = {s: sum(1 for l in lignes if l["statut"] == s) for s in ("nouveau", "rapproche", "doublon")}
    infos = lu["infos"]
    return {"format": lu["format"], "nom_fichier": (fichier.filename or "")[:200], "compte_id": compte_id,
            "lignes": [_json_ligne(l) for l in lignes], "resume": resume,
            "du": min(l["date"] for l in lignes).isoformat() if lignes else None,
            "au": max(l["date"] for l in lignes).isoformat() if lignes else None,
            "solde": {"le": lu["solde"]["le"].isoformat(), "solde": lu["solde"]["solde"]} if lu["solde"] else None,
            "colonnes": infos.get("colonnes"), "entetes": infos.get("entetes"), "exemple": infos.get("exemple"),
            "inverser": infos.get("inverser", False), "ignorees": infos.get("ignorees", 0),
            "profil": infos.get("profil")}


@router.post("/api/finance/import")
def importer(payload: dict = Body(...)):
    compte_id = finance._id_ou_none(payload.get("compte_id"))
    if compte_id is None:
        raise HTTPException(400, "Choisis le compte du relevé")
    lignes = payload.get("lignes") or []
    if not isinstance(lignes, list) or len(lignes) > 5000:
        raise HTTPException(400, "Lignes invalides")
    with connexion() as conn, conn.cursor() as cur:
        finance._verifier_compte(cur, compte_id)
        cur.execute("SELECT id FROM finance_categorie")
        categories = {r[0] for r in cur.fetchall()}
        regles = _regles(cur)
        cur.execute("""INSERT INTO finance_import (compte_id, nom_fichier, format) VALUES (%s,%s,%s) RETURNING id""",
                    (compte_id, str(payload.get("nom_fichier") or "")[:200], str(payload.get("format") or "")[:10]))
        import_id = cur.fetchone()[0]
        n = {"lignes": 0, "ajoutees": 0, "rapprochees": 0, "doublons": 0}
        dates = []
        for l in lignes:
            if not isinstance(l, dict) or not l.get("importer", True):
                continue
            d = lire_date(l.get("date"))
            try:
                montant = round(float(l.get("montant")), 2)
            except (TypeError, ValueError):
                montant = 0
            if not d or not montant:
                raise HTTPException(400, "Ligne invalide (date ou montant)")
            n["lignes"] += 1
            libelle = " ".join(str(l.get("libelle") or "").split())[:200] or None
            cle = str(l.get("cle") or "")[:80] or ("h:" + hashlib.sha1(
                f"{d.isoformat()}|{montant:.2f}|{norm(libelle)}|1".encode()).hexdigest()[:24])
            type_ = "revenu" if montant > 0 else "depense"
            cur.execute("SELECT 1 FROM finance_cle_absorbee WHERE compte_id=%s AND cle=%s", (compte_id, cle))
            if cur.fetchone():
                n["doublons"] += 1
                continue
            rid = finance._id_ou_none(l.get("rapprocher_id"))
            if rid:
                cur.execute("""UPDATE finance_mouvement SET cle_import=%s WHERE id=%s AND compte_id=%s
                               AND cle_import IS NULL AND NOT EXISTS (SELECT 1 FROM finance_mouvement x
                               WHERE x.compte_id=%s AND x.cle_import=%s) RETURNING id""",
                            (cle, rid, compte_id, compte_id, cle))
                if cur.fetchone():
                    n["rapprochees"] += 1
                    dates.append(d)
                    continue
            cat = finance._id_ou_none(l.get("categorie_id")) if type_ == "depense" else None
            if cat is not None and cat not in categories:
                cat = None
            if cat is None and type_ == "depense" and libelle:
                cat = categorie_par_regle(cur, libelle, regles)
            cur.execute("""INSERT INTO finance_mouvement (type, montant, categorie_id, libelle, date_op, compte_id,
                                                          import_id, cle_import)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (compte_id, cle_import) WHERE cle_import IS NOT NULL DO NOTHING RETURNING id""",
                        (type_, abs(montant), cat, libelle, d, compte_id, import_id, cle))
            if cur.fetchone():
                n["ajoutees"] += 1
                dates.append(d)
            else:
                n["doublons"] += 1
        import finance_mois
        finance_mois.appliquer(cur)
        solde = payload.get("solde")
        if solde and payload.get("maj_solde", True):
            le, s = lire_date(solde.get("le")), lire_montant(solde.get("solde"))
            if le and s is not None:
                finance._ajouter_releve(cur, compte_id, round(s, 2), le, "import")
        cur.execute("""UPDATE finance_import SET lignes=%s, ajoutees=%s, rapprochees=%s, doublons=%s, du=%s, au=%s
                       WHERE id=%s""", (n["lignes"], n["ajoutees"], n["rapprochees"], n["doublons"],
                                        min(dates) if dates else None, max(dates) if dates else None, import_id))
        conn.commit()
    return dict(n, id=import_id)


@router.get("/api/finance/imports")
def imports_liste():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT i.id, i.compte_id, c.nom, i.nom_fichier, i.format, i.lignes, i.ajoutees, i.rapprochees,
                              i.doublons, i.du, i.au, i.importe_le,
                              (SELECT count(*) FROM finance_mouvement m WHERE m.import_id = i.id)
                       FROM finance_import i JOIN compte c ON c.id = i.compte_id ORDER BY i.importe_le DESC LIMIT 30""")
        return [{"id": r[0], "compte_id": r[1], "compte_nom": r[2], "nom_fichier": r[3], "format": r[4],
                 "lignes": r[5], "ajoutees": r[6], "rapprochees": r[7], "doublons": r[8],
                 "du": r[9].isoformat() if r[9] else None, "au": r[10].isoformat() if r[10] else None,
                 "importe_le": r[11].isoformat(), "restantes": r[12]} for r in cur.fetchall()]


@router.delete("/api/finance/imports/{import_id}")
def imports_annuler(import_id: int, request: Request):
    """Defait un import : les mouvements qu'il a ajoutes partent a la corbeille (les saisies
    rapprochees restent, elles etaient la avant)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT nom_fichier, importe_le FROM finance_import WHERE id=%s", (import_id,))
        r = cur.fetchone()
        if r is None:
            raise HTTPException(404, "Import introuvable")
        cur.execute("SELECT id FROM finance_mouvement WHERE import_id=%s", (import_id,))
        ids = [x[0] for x in cur.fetchall()]
        corbeille.mettre(cur, "finance", f"Import « {r[0] or 'relevé'} » du {r[1].strftime('%d/%m/%Y')} ({len(ids)} mouvement(s))",
                         [("finance_import", [import_id]), ("finance_mouvement", ids)],
                         acteur=corbeille.acteur_de(request))
        cur.execute("DELETE FROM finance_mouvement WHERE import_id=%s", (import_id,))
        cur.execute("DELETE FROM finance_import WHERE id=%s", (import_id,))
        conn.commit()
    return {"ok": True, "mouvements": len(ids)}
