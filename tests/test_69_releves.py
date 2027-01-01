"""test_69_releves.py — releves de n'importe quelle banque : CAMT, MT940, Excel, et CSV d'autres langues.

Tous les fichiers sont inventes, a la forme que decrivent les normes."""
import io
import zipfile

import pytest

import finance_import as fi
from test_17_finance import _apercu, _compte, _importer

CAMT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt><Stmt>
<Acct><Id><IBAN>{iban}</IBAN></Id><Ccy>CHF</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="CHF">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-11-01</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="CHF">1957.50</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-11-30</Dt></Dt></Bal>
<Ntry><Amt Ccy="CHF">42.50</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>2026-11-03</Dt></BookgDt><AcctSvcrRef>R1</AcctSvcrRef>
 <NtryDtls><TxDtls><RltdPties><Cdtr><Pty><Nm>Boulangerie Test</Nm></Pty></Cdtr></RltdPties><RmtInf><Ustrd>Facture 12</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="CHF">1000</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><DtTm>2026-11-25T08:00:00</DtTm></BookgDt><AcctSvcrRef>R2</AcctSvcrRef>
 <AddtlNtryInf>Salaire   novembre</AddtlNtryInf></Ntry>
<Ntry><Amt Ccy="CHF">9</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>PDNG</Cd></Sts><BookgDt><Dt>2026-11-30</Dt></BookgDt></Ntry>
</Stmt>{suite}</BkToCstmrStmt></Document>"""

MT940 = """{1:F01BANKXXXX}{4:
:20:RELEVE
:25:12345678/0001
:28C:11/1
:60F:C261101EUR1000,00
:61:2611031103D42,50NMSCNONREF//B100
:86:177?00PAIEMENT?20Facture 12?21 du 3?32Boulangerie?33 Test
:61:2612310101C1000,NTRFNONREF//B101
:86:Salaire
novembre
:61:261104RD10,00NMSCNONREF
:86:Retour
:62F:C261130EUR1967,50
-}
"""


def lu(octets, nom="releve"):
    r = fi.lire_fichier(octets, nom)
    return r, [(str(l["date"]), l["montant"], l["libelle"], l["cle"] if not l["cle"].startswith("h:") else "h") for l in r["lignes"]]


def test_camt():
    r, lignes = lu(CAMT.format(iban="CH00", suite="").encode())
    assert r["format"] == "camt" and lignes == [("2026-11-03", -42.5, "Boulangerie Test Facture 12", "ofx:R1"), ("2026-11-25", 1000.0, "Salaire novembre", "ofx:R2")]
    assert (str(r["solde"]["le"]), r["solde"]["solde"]) == ("2026-11-30", 1957.5)


def test_camt_importe_sans_doublon(connecte):
    compte, octets = _compte(connecte, "Banque", 0), CAMT.format(iban="CH00", suite="").encode()
    assert _importer(connecte, _apercu(connecte, octets, compte, "releve.xml"))["ajoutees"] == 2
    assert {x["statut"] for x in _apercu(connecte, octets, compte, "releve.xml")["lignes"]} == {"doublon"}


def test_mt940():
    r, lignes = lu(MT940.replace("\n", "\r\n").encode())
    assert r["format"] == "mt940" and lignes == [
        ("2026-11-03", -42.5, "Boulangerie Test Facture 12 du 3", "ofx:B100"),
        ("2027-01-01", 1000.0, "Salaire novembre", "ofx:B101"),              # valeur au 31/12, ecriture au 01/01
        ("2026-11-04", 10.0, "Retour", "h")]
    assert r["solde"]["solde"] == 1967.5


def classeur(lignes, partagees=(), styles=True):
    b = io.BytesIO()
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", f"<workbook {ns}/>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><r><t>{t[:2]}</t></r><r><t>{t[2:]}</t></r></si>" for t in partagees) + "</sst>")
        z.writestr("xl/styles.xml", f'<styleSheet {ns}><numFmts><numFmt numFmtId="170" formatCode="dd/mm/yyyy"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="170"/></cellXfs></styleSheet>')
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>" + "".join(f"<row>{l}</row>" for l in lignes) + "</sheetData></worksheet>")
    return b.getvalue()


def test_excel():
    t = lambda ref, i: f'<c r="{ref}" t="s"><v>{i}</v></c>'
    octets = classeur([t("A1", 0) + t("C1", 1) + t("D1", 2), '<c r="A2" s="1"><v>46329</v></c>' + t("C2", 3) + '<c r="D2"><v>-42.500000000000001</v></c>'],
                      ("Date", "Libellé", "Montant", "Boulangerie"))
    r, lignes = lu(octets, "releve.xlsx")
    assert r["format"] == "xlsx" and lignes == [("2026-11-03", -42.5, "Boulangerie", "h")]


@pytest.mark.parametrize("texte, attendu", [
    ("Buchungstag;Valutadatum;Auftraggeber/Empfänger;Verwendungszweck;Betrag\n03.11.2026;04.11.2026;Bäckerei;Rechnung;-1.042,50\n", ("2026-11-03", -1042.5, "Bäckerei Rechnung")),
    ("Date,Merchant,Paid out,Paid in\n03 Nov 2026,Bakery,42.50,\n", ("2026-11-03", -42.5, "Bakery")),
    ("Transaction Date,Description,Amount\n11/03/2026,Bakery,-42.50\n11/25/2026,Salary,1000\n", ("2026-11-03", -42.5, "Bakery")),
    ("Data,Descrizione,Uscite,Entrate\n03/11/2026,Panetteria,\"42,50\",\n", ("2026-11-03", -42.5, "Panetteria")),
    ("Fecha operación;Concepto;Importe\n03/11/2026;Panadería;-42,50\n", ("2026-11-03", -42.5, "Panadería")),
])
def test_csv_d_autres_pays(texte, attendu):
    for octets in (texte.encode(), texte.encode("utf-16")):
        assert lu(octets, "releve.csv")[1][0][:3] == attendu


@pytest.mark.parametrize("octets, mot", [
    (CAMT.format(iban="CH00", suite="<Stmt><Acct><Id><IBAN>CH99</IBAN></Id></Acct></Stmt>").encode(), "plusieurs comptes"),
    (b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "b">]><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">&x;</Document>', "entit"),
    (b"\xd0\xcf\x11\xe0" + b"\0" * 20, "xlsx"), (b"PK\x03\x04casse", "ab"),
])
def test_fichier_refuse_avec_une_raison(connecte, octets, mot):
    compte = _compte(connecte, "Banque", 0)
    r = connecte.post("/api/finance/import/apercu", files={"fichier": ("f", octets)}, data={"compte_id": compte})
    assert r.status_code == 400 and mot in r.json()["detail"]
