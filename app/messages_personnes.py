"""messages_personnes.py — Remplir les fiches sans tout saisir : le carnet d'adresses, et une seule liste oui / non (lot 78).

Demande de l'utilisateur : renseigner chaque personne a la main est trop long. Il exporte son carnet d'adresses
(.vcf), et touche les personnes voulues dans une liste. Le hub cree la fiche avec le nom, le numero, le mail,
l'anniversaire et l'entreprise, et surtout le nom exact que le telephone affiche dans les notifications.

  - rien n'est cree ni change sans etre coche ; le « oui » de chaque personne vient toujours de l'utilisateur ;
  - une fiche existante n'est que completee : ce qui est deja ecrit n'est jamais remplace ;
  - le carnet importe est efface apres un jour, ou des que l'utilisateur a fini. Aucun modele ne le lit.

Le carnet attend dans message_import (source « carnet », hors de la relecture par Navi).
Routes (session de l'utilisateur), sous /api/navi/messages/personnes :
  GET ""   la liste ;  PUT ""  {fiche: [cles], oui: [cles], non: [cles]} ;
  POST /completer   les fiches deja la ;  POST /oublier   effacer le carnet importe.
"""
import base64
import json
import quopri
import re

from fastapi import APIRouter, Body, HTTPException

import contacts
import contacts_photos
import messages
import navi
import obsidian
from db import connexion

router = APIRouter()

CARNET_MAX = 3000
PHOTO_MAX = 700_000                  # caracteres d'une photo dans le carnet (base64)
PHOTO_COTE = 256                     # le carnet entier attend en base : photos plus petites
_CHAMPS = ("telephone", "email", "instagram", "organisation", "nom_telephone")


# ---------------------------------------------------------------------------
# Lire un carnet d'adresses (.vcf, versions 2.1 a 4.0)
# ---------------------------------------------------------------------------
def _deplier(lignes):
    """Une propriete peut tenir sur plusieurs lignes : suite decalee d'un espace, ou « = » final en quoted-printable."""
    en_cours, suite, vu, maxi = None, [], 0, 4000
    for l in lignes:
        if en_cours is not None and l[:1] in (" ", "\t"):
            vu += len(l)
            if vu < maxi:
                suite.append(l[1:])
            continue
        if suite:
            en_cours, suite = en_cours + "".join(suite), []
        if en_cours is not None and en_cours.endswith("=") and "QUOTED-PRINTABLE" in en_cours.split(":", 1)[0].upper():
            en_cours = en_cours[:-1] + l
        else:
            if en_cours is not None:
                yield en_cours
            en_cours, vu = l, 0
            maxi = PHOTO_MAX if re.match(r"(\w+\.)?PHOTO[;:]", l[:40], re.I) else 4000
    if en_cours is not None:
        yield en_cours + "".join(suite)


def _valeur(entete, brut):
    if "QUOTED-PRINTABLE" in entete.upper():
        m = re.search(r"CHARSET=([\w-]+)", entete, re.I)
        try:
            return quopri.decodestring(brut.encode("utf-8")).decode(m.group(1) if m else "utf-8", "replace")
        except LookupError:
            return quopri.decodestring(brut.encode("utf-8")).decode("utf-8", "replace")
    return brut


_morceaux = lambda v: [re.sub(r"\\(.)", lambda m: " " if m.group(1) in "nN" else m.group(1), x).strip() for x in re.split(r"(?<!\\);", v)]


def _anniversaire(v):
    m = re.match(r"(\d{4}|--)-?(\d{2})-?(\d{2})", v.strip())
    if not m or not (1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(3)) <= 31):
        return None
    annee = "" if m.group(1) == "--" or int(m.group(1)) < 1900 or "1604" in v else "/" + m.group(1)
    return f"anniversaire {m.group(3)}/{m.group(2)}{annee}"


def _photo(entete, brut):
    """Photo ecrite dans le carnet, reduite, en base64. Une adresse Internet n'est jamais ouverte."""
    if brut.lower().startswith("data:image/"):
        brut = brut.partition(",")[2]
    elif not re.search(r"ENCODING=(B|BASE64)\b|;BASE64\b", entete, re.I):
        return None
    try:
        return base64.b64encode(contacts_photos.reduire(base64.b64decode(re.sub(r"\s", "", brut)), PHOTO_COTE)).decode()
    except ValueError:                                                 # coupee, abimee, ou format inconnu
        return None


def lire_carnet(lignes):
    """-> [{nom, prenom, famille, telephone, email, organisation, anniversaire}], sans doublon ni fiche vide."""
    out, vus, p = [], set(), None
    for l in _deplier(lignes):
        entete, sep, brut = l.partition(":")
        cle = entete.split(";")[0].split(".")[-1].strip().upper()
        if cle == "BEGIN":
            p = {}
        elif p is None or not sep:
            continue
        elif cle == "END":
            nom = p.get("nom") or " ".join(x for x in (p.get("prenom"), p.get("famille")) if x)
            if nom and (p.get("telephone") or p.get("email")) and (nom, p.get("telephone"), p.get("email")) not in vus:
                vus.add((nom, p.get("telephone"), p.get("email")))
                out.append({**p, "nom": nom})
            p = None
            if len(out) >= CARNET_MAX:
                break
        elif cle == "PHOTO":
            p["photo"] = p.get("photo") or _photo(entete, brut)
        elif cle in ("FN", "N", "TEL", "EMAIL", "ORG", "BDAY"):
            m = _morceaux(_valeur(entete, brut))
            if cle == "FN":
                p["nom"] = navi._propre(" ".join(m), 120)              # tel quel, emoji compris : c'est ce nom qu'affichent les notifications
            elif cle == "N":
                p["famille"], p["prenom"] = navi._propre(m[0], 60), navi._propre(m[1] if len(m) > 1 else "", 60)
            elif cle == "ORG":
                p["organisation"] = navi._propre(m[0], 120)
            elif cle == "BDAY":
                p["anniversaire"] = _anniversaire(m[0])
            else:
                champ = "telephone" if cle == "TEL" else "email"
                try:
                    v = contacts.IDENTIFIANTS[champ](m[0].removeprefix("tel:"))
                except ValueError:                                     # numero court, code de service
                    continue
                if champ == "telephone" and not re.match(r"\+33[67]", p.get(champ) or "") and re.match(r"\+33[67]", v):
                    p[champ] = v                                       # le portable passe devant le fixe
                p.setdefault(champ, v)
    return [{k: v for k, v in x.items() if v} for x in out]


def garder(personnes):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM message_import WHERE source='carnet'")
        cur.execute("INSERT INTO message_import (source, nom, messages, total) VALUES ('carnet', 'carnet', %s::jsonb, %s)",
                    (json.dumps(personnes), len(personnes)))
        conn.commit()


def _carnet():
    r = navi._requete("SELECT id, messages FROM message_import WHERE source='carnet' ORDER BY id DESC LIMIT 1")
    return r[0] if r else (0, [])


# ---------------------------------------------------------------------------
# Fiches
# ---------------------------------------------------------------------------
def _index(fiches):
    """Reperes -> chemin, pour retrouver la fiche d'une personne. Numero et mail d'abord, nom ensuite ; un repere double est ignore."""
    out = {}
    for f in fiches:
        e, cles = f["entete"], {"n:" + messages.cle_nom(n) for n in messages._noms(f) + [f["nom"], f["titre"]]}
        for c in ("telephone", "email", "instagram"):
            try:
                cles.add(c + ":" + contacts.IDENTIFIANTS[c](e.get(c) or ""))
            except ValueError:
                pass
        for c in cles - {"n:"}:
            out.setdefault(c, set()).add(f["chemin"])
    return {c: next(iter(v)) for c, v in out.items() if len(v) == 1}


def _trouver(index, fiches, p):
    """Fiche de cette personne, ou None. Meme nom mais autre numero : c'est quelqu'un d'autre."""
    for c in ("telephone", "email", "instagram"):
        if p.get(c) and c + ":" + p[c] in index:
            return index[c + ":" + p[c]]
    chemin = index.get("n:" + messages.cle_nom(p["nom"]))
    f = next((f for f in fiches if f["chemin"] == chemin), None)
    if not f:
        return None
    try:
        autre = p.get("telephone") and contacts.telephone(f["entete"].get("telephone") or "") != p["telephone"]
    except ValueError:                               # pas de numero sur la fiche
        autre = False
    return None if autre else chemin


def _manque(entete, p):
    """{champ: valeur YAML} a ajouter : seulement ce que la fiche ne dit pas encore."""
    out = {c: p[c] for c in _CHAMPS if p.get(c) and not entete.get(c)}
    if p.get("anniversaire") and not any("anniv" in navi._sans_accents(d) for d in entete.get("dates_cles") or []):
        out["dates_cles"] = [*(entete.get("dates_cles") or []), p["anniversaire"]]
    autres = [n for n in [p.get("nom_telephone"), *(p.get("nom_messages") or [])] if n]
    connus = {messages.cle_nom(x) for x in [entete.get("nom_telephone") or out.get("nom_telephone"), *(entete.get("nom_messages") or [])] if x}
    neufs = [n for n in dict.fromkeys(autres) if messages.cle_nom(n) not in connus]
    if neufs:
        out["nom_messages"] = [*(entete.get("nom_messages") or []), *neufs]
    return {c: contacts.yaml(v) for c, v in out.items()}


def _ecrire(chemin, champs):
    rel, texte, mtime = contacts._note(chemin)
    apres = texte
    for c, v in champs.items():
        apres = navi._yaml_maj(apres, c, v)
    if apres == texte:
        return False
    contacts._enregistrer(rel, navi._yaml_maj(apres, "maj", navi._aujourd_hui().isoformat()), mtime)
    return True


def _poser_photo(chemin, p, photos):
    """Seulement si la fiche n'en a pas. -> vrai si elle vient d'en recevoir une."""
    if not p.get("photo") or chemin in photos:
        return False
    contacts_photos.poser(chemin, base64.b64decode(p["photo"]))
    return True


def fiche_pour(p, oui=None):
    """Complete la fiche de cette personne, ou la cree. p : {nom, telephone?, email?…}. oui : vrai, faux, ou None pour ne rien changer. -> (chemin, creee ?)"""
    fiches = contacts.lire()
    perso = [f for f in fiches if not f["travail"]]
    chemin = _trouver(_index(perso), perso, p)
    repond = {} if oui is None else {"navi_repond": "oui" if oui else "non"}
    if chemin:
        entete = next(f["entete"] for f in perso if f["chemin"] == chemin)
        _ecrire(chemin, {**_manque(entete, p), **repond})
        _poser_photo(chemin, p, contacts_photos.adresses())
        return chemin, False
    propre = " ".join(re.sub(r"[^\w .'’-]", " ", p["nom"]).split())    # le nom de fichier et d'affichage, sans emoji
    prenom, famille = p.get("prenom") or "", p.get("famille") or ""
    if not prenom:
        prenom, _, famille = (propre or p["nom"]).partition(" ")
    titre = navi._nom_fichier(propre) or navi._nom_fichier(f"{prenom} {famille}")
    if not titre:
        raise HTTPException(400, f"« {p['nom']} » : ce nom ne peut pas servir de titre à une fiche.")
    pris = {navi._sans_accents(f["titre"]) for f in fiches}
    base, n = titre, 2
    while navi._sans_accents(titre) in pris or navi._lire_note_coffre(f"{contacts.DOSSIER}/{titre}.md")[2] is not None:
        titre, n = f"{base} {n}", n + 1
    champs = {"prenom": contacts.yaml(prenom), **({"nom": contacts.yaml(famille)} if famille else {}), **_manque({}, p), **repond}
    rel, texte = contacts.nouvelle(titre, champs)
    contacts_photos.oublier(rel)
    obsidian.obsidian_creer({"dossier": contacts.DOSSIER, "titre": titre, "contenu": texte})
    _poser_photo(rel, p, {})
    return rel, True


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _du_carnet():
    iid, brut = _carnet()
    return iid, [{**p, "nom_telephone": p["nom"]} for p in brut]


def liste():
    """Les fiches d'abord, puis les personnes du carnet qui n'en ont pas."""
    fiches = [f for f in contacts.lire() if not f["travail"]]
    index, (iid, carnet), photos = _index(fiches), _du_carnet(), contacts_photos.adresses()
    out = [{"cle": "f:" + f["chemin"], "nom": f["nom"], "detail": f["entete"].get("relation") or "", "fiche": True, "oui": f["navi_repond"] == "oui"}
           for f in sorted(fiches, key=lambda f: navi._sans_accents(f["nom"]))]
    completables, sans = 0, []
    entetes = {f["chemin"]: f["entete"] for f in fiches}
    for i, p in enumerate(carnet):
        chemin = _trouver(index, fiches, p)
        if chemin:
            completables += bool(_manque(entetes[chemin], p) or p.get("photo") and chemin not in photos)
        else:
            sans.append({"cle": f"c:{iid}:{i}", "nom": p["nom"], "detail": p.get("telephone") or p.get("email") or "", "fiche": False, "oui": False})
    return {"personnes": out + sorted(sans, key=lambda p: navi._sans_accents(p["nom"])), "carnet": len(carnet), "completables": completables}


@router.get("/api/navi/messages/personnes")
def personnes_lire():
    return liste()


@router.put("/api/navi/messages/personnes")
def personnes_regler(payload: dict = Body(...)):
    lots = {k: payload.get(k) or [] for k in ("fiche", "oui", "non")}
    if any(not isinstance(l, list) or any(not isinstance(c, str) for c in l) for l in lots.values()):
        raise HTTPException(400, "Liste illisible.")
    choix = {**{c: None for c in lots["fiche"]}, **{c: False for c in lots["non"]}, **{c: True for c in lots["oui"]}}
    iid, carnet = _du_carnet()
    chemins = {f["chemin"] for f in contacts.lire() if not f["travail"]}
    for c in choix:
        m = re.fullmatch(r"c:(\d+):(\d+)", c)
        if not (c.startswith("f:") and c[2:] in chemins or m and int(m.group(1)) == iid and int(m.group(2)) < len(carnet)):
            raise HTTPException(409, "La liste a changé : recharge la page, puis recommence.")
    creees = 0
    for c, oui in choix.items():
        if c.startswith("f:"):
            if oui is not None:
                _ecrire(c[2:], {"navi_repond": "oui" if oui else "non"})
        else:
            creees += fiche_pour(carnet[int(c.rsplit(":", 1)[1])], oui)[1]
    messages.annoncer_liste()                        # le telephone apprend aussitot qui suivre
    return {**liste(), "creees": creees}


@router.post("/api/navi/messages/personnes/completer")
def personnes_completer():
    """Ajoute aux fiches deja la ce que le carnet sait et qu'elles ne disent pas."""
    fiches = [f for f in contacts.lire() if not f["travail"]]
    index, entetes, n = _index(fiches), {f["chemin"]: f["entete"] for f in fiches}, 0
    vues, photos = set(), contacts_photos.adresses()
    for p in _du_carnet()[1]:
        chemin = _trouver(index, fiches, p)
        if chemin and chemin not in vues:
            vues.add(chemin)
            ecrit = _ecrire(chemin, _manque(entetes[chemin], p))
            n += _poser_photo(chemin, p, photos) or ecrit
    messages.annoncer_liste()
    return {**liste(), "completees": n}


@router.post("/api/navi/messages/personnes/oublier")
def personnes_oublier():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM message_import WHERE source='carnet'")
        conn.commit()
    return liste()
