"""finance_formats.py — formats de releve normalises, communs a la plupart des banques.

  - CAMT (ISO 20022 : camt.052, .053 et .054), le releve XML des banques europeennes et suisses ;
  - MT940, l'ancien releve SWIFT, encore donne par beaucoup de banques ;
  - XLSX, le classeur Excel que certaines banques donnent a la place d'un CSV.

Fonctions pures : des octets en entree, des lignes en sortie, au format de finance_import.py
({date, montant signe, libelle, fitid}, solde de fin). OFX, QIF et CSV restent dans finance_import.py.
"""
import collections
import datetime
import io
import re
import zipfile

from commun import lire_xml

XLSX_MAX = 60 * 1024 * 1024          # une fois decompresse : un releve de 5 Mo n'a pas de raison d'etre plus gros
LIGNES_MAX = 20000


def _date(v):
    try:
        return datetime.date.fromisoformat((v or "")[:10])
    except ValueError:
        return None


def _enfant(e, *chemin):
    for nom in chemin:
        e = next((x for x in e if x.tag == nom), None) if e is not None else None
    return e


def _texte(e, *chemin):
    e = _enfant(e, *chemin)
    return " ".join((e.text or "").split()) if e is not None else ""


def _references_uniques(lignes):
    """Une reference qui sert deux fois dans le fichier n'identifie rien : l'empreinte de la ligne la remplace."""
    vues = collections.Counter(l["fitid"] for l in lignes if l["fitid"])
    for l in lignes:
        if vues[l["fitid"]] > 1 or l["fitid"].upper() in ("NONREF", "NOTPROVIDED"):
            l["fitid"] = ""
    return lignes


# ---------------------------------------------------------------------------
# CAMT
# ---------------------------------------------------------------------------
def _signe(e):
    """CRDT = argent recu ; une ecriture annulee (RvslInd) garde son propre sens, comme le veut la norme."""
    return -1 if _texte(e, "cdtdbtind").upper() == "DBIT" else 1


def _libelle_camt(ecriture):
    morceaux = []
    for t in ecriture.iter("txdtls"):
        tiers = _enfant(t, "rltdpties")
        if tiers is not None:
            autre = _enfant(tiers, "cdtr" if _signe(ecriture) < 0 else "dbtr")
            morceaux.append(_texte(autre, "nm") or _texte(autre, "pty", "nm"))
        morceaux += [" ".join((u.text or "").split()) for u in t.iter("ustrd")]
    if not any(morceaux):
        morceaux = [_texte(ecriture, "addtlntryinf")]
    return " ".join(dict.fromkeys(m for m in morceaux if m))


def camt(brut):
    racine = lire_xml(brut)
    releves = [e for e in racine.iter() if e.tag in ("stmt", "rpt", "ntfctn")]
    if not releves:
        raise ValueError("Ce fichier XML n'est pas un relevé CAMT.")
    if len({_texte(r, "acct", "id", "iban") or _texte(r, "acct", "id", "othr", "id") for r in releves}) > 1:
        raise ValueError("Ce fichier contient plusieurs comptes : exporte-les un par un.")
    lignes, solde = [], None
    for r in releves:
        for e in (x for x in r if x.tag == "ntry"):
            etat = (_texte(e, "sts", "cd") or _texte(e, "sts")).upper()
            if etat in ("PDNG", "INFO", "FUTR"):
                continue                      # pas encore passee : elle reviendra avec sa vraie date
            d = next((x for x in (_date(_texte(e, *c)) for c in (("bookgdt", "dt"), ("bookgdt", "dttm"), ("valdt", "dt"), ("valdt", "dttm"))) if x), None)
            try:
                montant = float(_texte(e, "amt")) * _signe(e)
            except ValueError:
                continue
            if d and montant:
                lignes.append({"date": d, "montant": montant, "libelle": _libelle_camt(e), "fitid": _texte(e, "acctsvcrref")})
        for b in (x for x in r if x.tag == "bal"):
            if _texte(b, "tp", "cdorprtry", "cd").upper() == "CLBD":
                d = _date(_texte(b, "dt", "dt") or _texte(b, "dt", "dttm"))
                if d and (solde is None or d >= solde["le"]):
                    solde = {"le": d, "solde": float(_texte(b, "amt")) * _signe(b)}
    return _references_uniques(lignes), solde


# ---------------------------------------------------------------------------
# MT940
# ---------------------------------------------------------------------------
def est_mt940(texte):
    return bool(re.search(r"(?m)^:20:", texte) and re.search(r"(?m)^:60[FM]:", texte))


def _date_mt(v):
    try:
        return datetime.datetime.strptime(v, "%y%m%d").date()
    except ValueError:
        return None


def _libelle_mt(v):
    """Le champ :86: est libre, ou decoupe en sous-champs « ?20texte » (?32 et ?33 : l'autre partie)."""
    sous = re.findall(r"\?(\d\d)([^?]*)", v.replace("\n", ""))
    if sous:
        tiers = "".join(t for n, t in sous if n in ("32", "33"))
        motif = "".join(t for n, t in sous if "20" <= n <= "29" or "60" <= n <= "63")
        v = f"{tiers} {motif}".strip() or "".join(t for n, t in sous if n == "00")
    return " ".join(v.split())


def mt940(texte):
    texte = texte.replace("\r\n", "\n").replace("\r", "\n")
    if len(set(re.findall(r"(?m)^:25:(.+)$", texte))) > 1:
        raise ValueError("Ce fichier contient plusieurs comptes : exporte-les un par un.")
    lignes, solde = [], None
    for cle, v in re.findall(r"(?ms)^:(\w{2,3}):(.*?)(?=^:\w{2,3}:|^-\}?\s*$|\Z)", texte):
        if cle == "61":
            m = re.match(r"(\d{6})(\d{4})?(R?[CD])([A-Z])?(\d+,\d*)[A-Z]\w{3}([^\n]*)", v)
            d = _date_mt(m[1]) if m else None
            if not d:
                continue
            if m[2]:                          # date d'ecriture (mois et jour), a l'annee la plus proche
                for an in (d.year, d.year + 1, d.year - 1):
                    try:
                        e = datetime.date(an, int(m[2][:2]), int(m[2][2:]))
                    except ValueError:
                        continue
                    if abs((e - d).days) < 180:
                        d = e
                        break
            montant = float(m[5].replace(",", ".")) * (1 if m[3] in ("C", "RD") else -1)
            if montant:
                ref = m[6].split("//")[1].strip() if "//" in m[6] else ""
                lignes.append({"date": d, "montant": montant, "libelle": "", "fitid": ref})
        elif cle == "86" and lignes and not lignes[-1]["libelle"]:
            lignes[-1]["libelle"] = _libelle_mt(v)
        elif cle == "62F":
            m = re.match(r"([CD])(\d{6})[A-Z]{3}(\d+,\d*)", v)
            d = _date_mt(m[2]) if m else None
            if d:
                solde = {"le": d, "solde": float(m[3].replace(",", ".")) * (1 if m[1] == "C" else -1)}
    return _references_uniques(lignes), solde


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------
def _formats_de_date(z):
    """Numeros de style qui affichent une date : sans eux, un jour n'est qu'un nombre comme 46310."""
    if "xl/styles.xml" not in z.namelist():
        return set()
    r = lire_xml(z.read("xl/styles.xml"))
    perso = {f.get("numFmtId"): re.sub(r'"[^"]*"|\[[^\]]*\]', "", f.get("formatCode") or "").lower() for f in r.iter("numfmt")}
    dates = {str(n) for n in (*range(14, 18), 22)} | {n for n, c in perso.items() if "d" in c or "j" in c or "yy" in c}
    styles = _enfant(r, "cellxfs")
    return {str(i) for i, x in enumerate(styles if styles is not None else ()) if x.get("numFmtId") in dates}


def xlsx(brut):
    """Lignes de la feuille la plus remplie, en texte, comme un CSV deja decoupe."""
    try:
        z = zipfile.ZipFile(io.BytesIO(brut))
    except zipfile.BadZipFile:
        raise ValueError("Ce classeur est abîmé.")
    with z:
        if "xl/workbook.xml" not in z.namelist():
            raise ValueError("Ce fichier n'est pas un classeur Excel (.xlsx).")
        if sum(i.file_size for i in z.infolist()) > XLSX_MAX:
            raise ValueError("Ce classeur est trop gros.")
        textes = []
        if "xl/sharedStrings.xml" in z.namelist():
            textes = ["".join(t.text or "" for t in si.iter("t")) for si in lire_xml(z.read("xl/sharedStrings.xml")).iter("si")]
        dates, meilleure = _formats_de_date(z), []
        for nom in sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)):
            lignes = []
            for l in lire_xml(z.read(nom)).iter("row"):
                rang = {}
                for i, c in enumerate(x for x in l if x.tag == "c"):
                    lettres = re.match(r"[A-Z]{1,3}", c.get("r") or "")
                    col = i
                    if lettres:
                        col = 0
                        for x in lettres[0]:
                            col = col * 26 + ord(x) - 64
                        col -= 1
                    v, genre = _texte(c, "v"), c.get("t")
                    if genre == "s":
                        v = textes[int(v)] if v.isdigit() and int(v) < len(textes) else ""
                    elif genre == "inlineStr":
                        v = "".join(t.text or "" for t in c.iter("t"))
                    elif c.get("s") in dates and re.fullmatch(r"\d+(\.\d+)?", v) and 20000 < float(v) < 80000:
                        v = (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(float(v)))).isoformat()
                    elif re.fullmatch(r"-?\d+\.\d{3,}(E-?\d+)?", v):
                        v = f"{float(v):.2f}"        # Excel garde 12.300000000000001
                    if col < 200:
                        rang[col] = " ".join(v.split())
                lignes.append([rang.get(i, "") for i in range(max(rang, default=-1) + 1)])
                if len(lignes) > LIGNES_MAX:
                    raise ValueError("Ce classeur a trop de lignes.")
            lignes = [l for l in lignes if any(l)]
            if len(lignes) > len(meilleure):
                meilleure = lignes
    return meilleure
