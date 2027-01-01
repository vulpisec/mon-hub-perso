"""obsidian.py — Tes notes Obsidian dans le hub.

Le hub garde une copie de ton coffre Obsidian (dossiers et fichiers .md) dans
le volume hub-obsidian. Pas de synchronisation automatique : le PC ou tourne
Obsidian est un poste de travail ou rien ne peut etre installe. On fait donc
des allers-retours par fichier .zip :
  - IMPORT : tu deposes le .zip de ton coffre ; le hub ajoute les nouvelles
    notes, met a jour celles qui ont change (l'ancienne version part dans
    l'historique) et ne touche pas a celles qui sont identiques. Un apercu
    montre tout avant d'appliquer. Les notes creees dans le hub ne sont jamais
    supprimees par un import ; celles qui ont disparu du coffre ne partent a
    la corbeille que si tu le demandes.
  - EXPORT : le hub te rend un .zip de toutes les notes (avec ce que tu as
    modifie ou cree dans le hub), a decompresser dans ton coffre Obsidian.
  - DEUX PARTIES (lot 67) : « miennes » (tes notes) et « navi » (dossiers Navi
    et Hub). Chacune a son import et son export ; un import dans l'une ne cree,
    ne remplace et ne supprime jamais rien dans l'autre.
  - FICHES DE CONTACT (lot 65) : cachees de la carte Notes et jamais exportees.
    Elles se lisent et se modifient depuis la page Contacts. Un import ne les
    remplace pas et ne les supprime pas : le hub garde la seule version a jour.

  - Les fichiers .md restent la reference. La base ne garde qu'un index
    (recherche, etiquettes, retroliens) et l'historique des versions.
  - Une version precedente est gardee a chaque modification espacee de plus de
    5 minutes (50 par note), et a chaque mise a jour par un import.
  - Enregistrement protege : si la note a change entre-temps (autre onglet,
    import), le hub refuse d'ecraser et te montre la version actuelle.
  - Supprimer = deplacer dans le dossier .trash du coffre (la corbeille
    d'Obsidian), restaurable depuis le hub.
  - Renommer ou deplacer une note met a jour les [[liens]] qui pointent vers
    elle, comme le fait Obsidian.
"""
import datetime
import hashlib
import io
import os
import re
import tempfile
import threading
import time
import uuid
import zipfile

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from db import connexion

router = APIRouter()

COFFRE = os.environ.get("OBSIDIAN_DIR", "/app/obsidian")
CORBEILLE = ".trash"                 # corbeille d'Obsidian (dans le coffre)
TEMPORAIRE = ".hub-tmp"              # ecriture atomique
INDEX_S = 30
VERSION_INTERVALLE_MIN = 5
VERSIONS_MAX = 50
TAILLE_MAX = 5 * 1024 * 1024         # une note de plus de 5 Mo n'est pas ouverte dans le hub
INTERDITS_NOM = set('\\/:*?"<>|#^[]')
ZIP_MAX = 300 * 1024 * 1024          # taille maximale du .zip envoye
ZIP_DECOMPRESSE_MAX = 500 * 1024 * 1024
ZIP_FICHIERS_MAX = 20000

_verrou_index = threading.Lock()
_verrou_ecriture = threading.Lock()
_etat = {"dernier_index": None, "erreur": None}


# ---------------------------------------------------------------------------
# Chemins
# ---------------------------------------------------------------------------
def actif():
    return os.path.isdir(COFFRE)


def _racine():
    return os.path.realpath(COFFRE)


def _chemin(rel, doit_exister=False):
    """Chemin relatif propre (« Dossier/Note.md ») -> (chemin absolu, relatif).
    Refuse ce qui sortirait du coffre et les dossiers caches (.obsidian, .trash...)."""
    if not actif():
        raise HTTPException(503, "Coffre Obsidian absent : le volume hub-obsidian n'est pas monté.")
    rel = (rel or "").replace("\\", "/")
    morceaux = [m for m in rel.split("/") if m not in ("", ".")]
    if any(m == ".." or m.startswith(".") for m in morceaux):
        raise HTTPException(400, "Chemin invalide.")
    complet = os.path.join(COFFRE, *morceaux) if morceaux else COFFRE
    reel = os.path.realpath(complet)
    racine = _racine()
    if reel != racine and not reel.startswith(racine + os.sep):
        raise HTTPException(400, "Chemin invalide.")
    if doit_exister and not os.path.exists(complet):
        raise HTTPException(404, "Introuvable (supprimé ou renommé entre-temps ?).")
    return complet, "/".join(morceaux)


def _nom_valide(nom, quoi="note"):
    nom = " ".join((nom or "").split())
    if quoi == "note" and nom.lower().endswith(".md"):
        nom = nom[:-3].rstrip()
    if not nom:
        raise HTTPException(400, "Donne un nom.")
    if nom.startswith(".") or any(c in INTERDITS_NOM for c in nom) or len(nom) > 150:
        raise HTTPException(400, "Nom invalide : pas de point au début, ni de \\ / : * ? \" < > | # ^ [ ].")
    return nom


def _rel_md(rel):
    return rel if rel.lower().endswith(".md") else rel + ".md"


def _titre(rel):
    return os.path.basename(rel)[:-3] if rel.lower().endswith(".md") else os.path.basename(rel)


# Quand une note change des deux cotes, Syncthing garde l'autre version a cote de la note :
# « Note.sync-conflict-20261223-101530-ABCDEFG.md ».
CONFLIT = re.compile(r"\.sync-conflict-\d{8}-\d{6}(?:-[A-Z0-9]+)?(?=\.md$)", re.I)


def conflits():
    """Chemins des versions en conflit presentes dans le coffre (lues dans l'index, a jour a 30 s pres)."""
    if not actif():
        return []
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT chemin FROM obsidian_note WHERE chemin LIKE %s ORDER BY chemin", ("%.sync-conflict-%",))
        return [r[0] for r in cur.fetchall() if CONFLIT.search(r[0])]


def _original_de(rel):
    """Note a laquelle appartient une version en conflit."""
    return CONFLIT.sub("", rel)


def _dossier_de(rel):
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _lire(complet):
    with open(complet, "r", encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def _ecrire(complet, texte):
    """Ecriture atomique : fichier temporaire dans le coffre puis renommage."""
    tmp_dir = os.path.join(COFFRE, TEMPORAIRE)
    os.makedirs(tmp_dir, exist_ok=True)
    tmp = os.path.join(tmp_dir, uuid.uuid4().hex + ".md")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(texte)
    os.makedirs(os.path.dirname(complet), exist_ok=True)
    os.replace(tmp, complet)
    return os.stat(complet).st_mtime


def _libre(complet):
    """Chemin libre : « Note.md », sinon « Note (2).md », « Note (3).md »..."""
    if not os.path.exists(complet):
        return complet
    base, ext = os.path.splitext(complet)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


# ---------------------------------------------------------------------------
# Lecture du Markdown d'Obsidian : en-tete YAML, etiquettes, liens
# ---------------------------------------------------------------------------
_RE_CODE_BLOC = re.compile(r"(^|\n)(```|~~~).*?(\n\2[^\n]*(?=\n|$)|$)", re.S)
_RE_CODE_LIGNE = re.compile(r"`[^`\n]*`")
_RE_LIEN = re.compile(r"(!?)\[\[([^\]\|#\^\n]*)([#\^][^\]\|\n]*)?(\|[^\]\n]*)?\]\]")
_RE_TAG = re.compile(r"(?:(?<=\s)|^)#([^\s#!\"$%&'()*+,.:;<=>?@\[\]^`{|}~\\]+)", re.M)


def _entete(texte):
    """En-tete YAML simple (--- ... ---) -> (dict cle -> liste de valeurs, corps)."""
    if not texte.startswith("---"):
        return {}, texte
    lignes = texte.split("\n")
    if lignes[0].strip() != "---":
        return {}, texte
    fin = next((i for i in range(1, len(lignes)) if lignes[i].strip() in ("---", "...")), None)
    if fin is None:
        return {}, texte
    out, cle = {}, None
    for l in lignes[1:fin]:
        if not l.strip() or l.lstrip().startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9_\-]+)\s*:\s*(.*)$", l)
        if m and not l.startswith((" ", "\t", "-")):
            cle, val = m.group(1).lower(), m.group(2).strip()
            out[cle] = []
            if val.startswith("[") and val.endswith("]"):
                out[cle] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
            elif val:
                out[cle] = [v.strip().strip("'\"") for v in val.split(",")] if cle in ("tags", "tag", "aliases", "alias") else [val.strip("'\"")]
        elif cle and l.strip().startswith("- "):
            out[cle].append(l.strip()[2:].strip().strip("'\""))
    return out, "\n".join(lignes[fin + 1:])


def _sans_code(texte):
    return _RE_CODE_LIGNE.sub(" ", _RE_CODE_BLOC.sub("\n", texte))


def analyser(texte):
    """-> (etiquettes, cibles des liens, alias)."""
    entete, corps = _entete(texte)
    tags = []
    for t in entete.get("tags", []) + entete.get("tag", []):
        t = t.lstrip("#").strip()
        if t and t.lower() not in tags:
            tags.append(t.lower())
    propre = _sans_code(corps)
    for m in _RE_TAG.finditer(propre):
        t = m.group(1).strip("/")
        if t and not t.isdigit() and t.lower() not in tags:
            tags.append(t.lower())
    liens = []
    for m in _RE_LIEN.finditer(propre):
        c = m.group(2).strip()
        if c and c not in liens:
            liens.append(c)
    alias = [a for a in entete.get("aliases", []) + entete.get("alias", []) if a]
    return tags[:50], liens[:500], alias[:20]


class Resolveur:
    """Trouve la note visee par [[cible]], avec les regles d'Obsidian : nom de
    fichier n'importe ou dans le coffre (le plus proche si plusieurs), chemin
    « Dossier/Note », ou alias declare dans l'en-tete."""

    def __init__(self, notes):              # notes : [(chemin, alias)]
        self.par_nom, self.par_chemin, self.par_alias = {}, {}, {}
        for chemin, alias in notes:
            sans = chemin[:-3].lower()
            self.par_chemin[sans] = chemin
            self.par_nom.setdefault(os.path.basename(sans), []).append(chemin)
            for a in alias or []:
                self.par_alias.setdefault(a.lower(), []).append(chemin)

    def __call__(self, cible, source=None):
        c = (cible or "").strip().replace("\\", "/").lstrip("/")
        if c.lower().endswith(".md"):
            c = c[:-3]
        cl = c.lower()
        if not cl:
            return source              # [[#Titre]] : lien dans la meme note
        if "/" in cl:
            if cl in self.par_chemin:
                return self.par_chemin[cl]
            cands = [ch for k, ch in self.par_chemin.items() if k.endswith("/" + cl)]
            return min(cands, key=len) if cands else None
        cands = self.par_nom.get(cl) or self.par_alias.get(cl) or []
        if not cands:
            return None
        if len(cands) > 1 and source:
            meme = [x for x in cands if _dossier_de(x) == _dossier_de(source)]
            if meme:
                return meme[0]
        return min(cands, key=lambda x: (x.count("/"), len(x)))


def _resolveur(cur):
    cur.execute("SELECT chemin, alias FROM obsidian_note")
    return Resolveur(cur.fetchall())


# ---------------------------------------------------------------------------
# Parties du coffre (lot 67) : les notes de l'utilisateur, et celles qui font fonctionner Navi et le hub
# ---------------------------------------------------------------------------
PARTIES = {"miennes": "Mes notes", "navi": "Navi et hub"}
DOSSIERS_NAVI = ("navi", "hub")              # memes dossiers que FONCTIONNEMENT dans js/obsidian.js


def partie_de(rel, dossier=False):
    """« navi » pour ce qui est dans Navi/ ou Hub/, sinon « miennes » (une note « Navi.md » a la racine aussi)."""
    tete, _, reste = rel.partition("/")
    return "navi" if tete.lower() in DOSSIERS_NAVI and (reste or dossier) else "miennes"


def _partie_valide(partie):
    if partie and partie not in PARTIES:
        raise HTTPException(400, "Partie inconnue : « miennes » ou « navi ».")
    return partie or None                    # None : tout le coffre


# ---------------------------------------------------------------------------
# Fiches de contact (lot 65) : cachees des notes, jamais dans un export
# ---------------------------------------------------------------------------
def est_fiche(chemin, contenu):
    """Une note « type: contact » du dossier Contact/, comme dans contacts.py. Une autre note de ce dossier
    reste une note ordinaire : sinon elle ne serait plus visible nulle part."""
    return chemin.lower().startswith("contact/") and \
        ", ".join(_entete((contenu or "").replace("\r\n", "\n"))[0].get("type", [])) == "contact"


def fiches(cur):
    """Chemins des fiches de contact, d'apres l'index."""
    cur.execute("SELECT chemin, contenu FROM obsidian_note WHERE chemin ILIKE 'Contact/%'")
    return {c for c, contenu in cur.fetchall() if est_fiche(c, contenu)}


def _visibles():
    """-> (notes sans les fiches, dossiers sans ceux qui ne contiennent que des fiches, chemins des fiches)."""
    indexer()
    notes, dossiers = _parcourir()
    with connexion() as conn, conn.cursor() as cur:
        cachees = fiches(cur)
    notes = {c: v for c, v in notes.items() if c not in cachees}
    vide = lambda d: (d + "/").lower().startswith("contact/") and not any(c.startswith(d + "/") for c in notes)
    return notes, [d for d in dossiers if not vide(d)], cachees


def _refuser_dossier_de_fiches(rel):
    with connexion() as conn, conn.cursor() as cur:
        if any(c.startswith(rel + "/") for c in fiches(cur)):
            raise HTTPException(400, "Ce dossier contient tes fiches de contact, cachées ici : il ne peut être ni "
                                     "supprimé, ni renommé, ni déplacé. Une fiche se supprime depuis la page Contacts.")


# ---------------------------------------------------------------------------
# Index et versions
# ---------------------------------------------------------------------------
def _garder_version(cur, chemin, contenu, source="hub", forcer=False):
    if not (contenu or "").strip():
        return
    if not forcer:
        cur.execute("SELECT max(enregistre_le) FROM obsidian_version WHERE chemin=%s", (chemin,))
        der = cur.fetchone()[0]
        if der and der > datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=VERSION_INTERVALLE_MIN):
            return
    cur.execute("SELECT contenu FROM obsidian_version WHERE chemin=%s ORDER BY enregistre_le DESC LIMIT 1", (chemin,))
    der = cur.fetchone()
    if der and der[0] == contenu:
        return
    cur.execute("INSERT INTO obsidian_version (chemin, contenu, source) VALUES (%s,%s,%s)", (chemin, contenu, source))
    cur.execute("""DELETE FROM obsidian_version WHERE chemin=%s AND id NOT IN (
                     SELECT id FROM obsidian_version WHERE chemin=%s ORDER BY enregistre_le DESC LIMIT %s)""",
                (chemin, chemin, VERSIONS_MAX))


def _sha(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _indexer_fichier(cur, rel, texte, mtime):
    tags, liens, alias = analyser(texte)
    cur.execute("""INSERT INTO obsidian_note (chemin, titre, contenu, etiquettes, liens, alias, mtime, taille, sha, indexe_le)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
                   ON CONFLICT (chemin) DO UPDATE SET titre=EXCLUDED.titre, contenu=EXCLUDED.contenu,
                     etiquettes=EXCLUDED.etiquettes, liens=EXCLUDED.liens, alias=EXCLUDED.alias,
                     mtime=EXCLUDED.mtime, taille=EXCLUDED.taille, sha=EXCLUDED.sha, indexe_le=now()""",
                (rel, _titre(rel), texte, tags, liens, alias, mtime, len(texte.encode("utf-8")), _sha(texte)))


def _parcourir():
    """-> (notes {rel: (mtime, taille)}, dossiers [rel])."""
    notes, dossiers = {}, []
    for racine, sous, fichiers in os.walk(COFFRE):
        sous[:] = sorted(d for d in sous if not d.startswith("."))
        rel_racine = os.path.relpath(racine, COFFRE).replace(os.sep, "/")
        rel_racine = "" if rel_racine == "." else rel_racine
        for d in sous:
            dossiers.append(f"{rel_racine}/{d}" if rel_racine else d)
        for f in fichiers:
            if f.startswith(".") or not f.lower().endswith(".md"):
                continue
            rel = f"{rel_racine}/{f}" if rel_racine else f
            try:
                st = os.stat(os.path.join(racine, f))
            except OSError:
                continue
            notes[rel] = (st.st_mtime, st.st_size)
    return notes, dossiers


def indexer():
    """Met l'index a jour d'apres les fichiers. Renvoie le nombre de notes modifiees."""
    if not actif():
        return 0
    with _verrou_index:
        notes, _ = _parcourir()
        changees = 0
        with connexion() as conn, conn.cursor() as cur:
            # Lot 40 : le contenu n'est lu que pour les notes modifiees (avant : tout le coffre, toutes les 30 s).
            cur.execute("SELECT chemin, mtime, taille FROM obsidian_note")
            connues = {r[0]: r for r in cur.fetchall()}
            for rel, (mtime, taille) in notes.items():
                k = connues.get(rel)
                if k and abs(k[1] - mtime) < 1e-6 and k[2] == taille:
                    continue
                if taille > TAILLE_MAX:
                    continue
                try:
                    texte = _lire(os.path.join(COFFRE, *rel.split("/")))
                except OSError:
                    continue
                if k:
                    cur.execute("SELECT contenu FROM obsidian_note WHERE chemin=%s", (rel,))
                    ancien = cur.fetchone()
                    if ancien and ancien[0] != texte:
                        _garder_version(cur, rel, ancien[0], source="externe")     # modifiee hors du hub
                _indexer_fichier(cur, rel, texte, mtime)
                changees += 1
            disparues = [c for c in connues if c not in notes]
            if disparues:
                cur.execute("DELETE FROM obsidian_note WHERE chemin = ANY(%s)", (disparues,))
            conn.commit()
        _etat.update(dernier_index=datetime.datetime.now().astimezone().isoformat(), erreur=None)
        return changees


def boucle():
    time.sleep(20)
    tour = 0
    while True:
        try:
            if actif():
                if tour == 0:
                    copier_notes_rapides()
                indexer()
                if tour % 720 == 0:          # ~ toutes les 6 h : versions des notes disparues depuis 90 jours
                    with connexion() as conn, conn.cursor() as cur:
                        cur.execute("""DELETE FROM obsidian_version WHERE enregistre_le < now() - interval '90 days'
                                       AND chemin NOT IN (SELECT chemin FROM obsidian_note)""")
                        conn.commit()
        except Exception as e:
            _etat["erreur"] = str(e)[:200]
            print("Obsidian : erreur d'indexation :", e)
        tour += 1
        time.sleep(INDEX_S)


# ---------------------------------------------------------------------------
# Mise a jour des [[liens]] apres un renommage / deplacement
# ---------------------------------------------------------------------------
def _reecrire_liens(texte, source, resoudre, correspondance):
    """Remplace les cibles des liens qui visent une note deplacee. -> (texte, nb)."""
    nb = 0

    def remplacer(m):
        nonlocal nb
        cible = m.group(2).strip()
        visee = resoudre(cible, source) if cible else None
        if not visee or visee not in correspondance:
            return m.group(0)
        ancien, nouveau = visee, correspondance[visee]
        if "/" in cible:
            nouvelle = nouveau[:-3]
        else:
            if os.path.basename(ancien) == os.path.basename(nouveau):
                return m.group(0)                  # meme nom : le lien court reste valable
            nouvelle = _titre(nouveau)
        nb += 1
        return m.group(1) + "[[" + nouvelle + (m.group(3) or "") + (m.group(4) or "") + "]]"

    # On ne touche pas aux blocs de code.
    morceaux, pos, out = list(_RE_CODE_BLOC.finditer(texte)), 0, []
    for c in morceaux:
        out.append(_RE_LIEN.sub(remplacer, texte[pos:c.start()]))
        out.append(c.group(0))
        pos = c.end()
    out.append(_RE_LIEN.sub(remplacer, texte[pos:]))
    return "".join(out), nb


def _appliquer_deplacements(correspondance):
    """correspondance {ancien chemin: nouveau} (fichiers deja deplaces). Met a jour liens, versions, index."""
    with connexion() as conn, conn.cursor() as cur:
        resoudre = _resolveur(cur)                  # index d'AVANT le deplacement
        cur.execute("SELECT chemin FROM obsidian_note WHERE cardinality(liens) > 0")
        sources = [r[0] for r in cur.fetchall()]
        total = 0
        for src in sources:
            actuel = correspondance.get(src, src)
            complet = os.path.join(COFFRE, *actuel.split("/"))
            try:
                texte = _lire(complet)
            except OSError:
                continue
            nouveau, nb = _reecrire_liens(texte, src, resoudre, correspondance)
            if nb:
                _ecrire(complet, nouveau)
                total += nb
        for ancien, nouveau in correspondance.items():
            cur.execute("UPDATE obsidian_version SET chemin=%s WHERE chemin=%s", (nouveau, ancien))
            cur.execute("UPDATE contact_photo SET contact=%s WHERE contact=%s AND NOT EXISTS (SELECT 1 FROM contact_photo WHERE contact=%s)", (nouveau, ancien, nouveau))
        cur.execute("DELETE FROM obsidian_note WHERE chemin = ANY(%s)", (list(correspondance),))
        conn.commit()
    indexer()
    return total


# ---------------------------------------------------------------------------
# Endpoints : arbre, note, recherche
# ---------------------------------------------------------------------------
@router.get("/api/obsidian/arbre")
def obsidian_arbre():
    if not actif():
        return {"actif": False, "dossiers": [], "notes": [], "fiches": [], "import": None}
    notes, dossiers, cachees = _visibles()
    return {"actif": True, "dossiers": dossiers,
            "notes": sorted(({"chemin": c, "titre": _titre(c), "maj": m}
                             for c, (m, _) in notes.items()), key=lambda n: n["chemin"].lower()),
            # Fiches de contact : jamais affichees dans la carte, seulement pour qu'un [[lien]] vers quelqu'un marche.
            "fiches": sorted(cachees),
            "import": _etat_import(), "dernier_index": _etat["dernier_index"]}


@router.get("/api/obsidian/note")
def obsidian_lire(chemin: str):
    complet, rel = _chemin(chemin, doit_exister=True)
    if not rel.lower().endswith(".md") or os.path.isdir(complet):
        raise HTTPException(400, "Ce n'est pas une note.")
    st = os.stat(complet)
    if st.st_size > TAILLE_MAX:
        raise HTTPException(413, "Note trop volumineuse pour le hub (plus de 5 Mo).")
    texte = _lire(complet)
    tags, liens, _ = analyser(texte)
    with connexion() as conn, conn.cursor() as cur:
        resoudre = _resolveur(cur)
        cur.execute("SELECT chemin, contenu, liens FROM obsidian_note WHERE cardinality(liens) > 0 AND chemin <> %s", (rel,))
        retro, lignes = [], cur.fetchall()
        cachees = set() if est_fiche(rel, texte) else fiches(cur)
        for src, contenu, ls in lignes:
            if src in cachees:
                continue
            if any(resoudre(l, src) == rel for l in ls):
                retro.append({"chemin": src, "titre": _titre(src), "extrait": _extrait_lien(contenu, rel, src, resoudre)})
        cur.execute("SELECT count(*) FROM obsidian_version WHERE chemin=%s", (rel,))
        nb = cur.fetchone()[0]
    sortants = [{"cible": l, "chemin": resoudre(l, rel)} for l in liens]
    return {"chemin": rel, "titre": _titre(rel), "dossier": _dossier_de(rel), "contenu": texte,
            "mtime": st.st_mtime, "maj_le": datetime.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(),
            "etiquettes": tags, "liens": sortants, "retroliens": sorted(retro, key=lambda x: x["titre"].lower()),
            "nb_versions": nb}


def _extrait_lien(contenu, cible, source, resoudre):
    """La ligne ou se trouve le lien (contexte du retrolien)."""
    for ligne in (contenu or "").split("\n"):
        for m in _RE_LIEN.finditer(ligne):
            if resoudre(m.group(2).strip(), source) == cible:
                l = " ".join(ligne.split())
                return l[:180] + ("…" if len(l) > 180 else "")
    return ""


@router.put("/api/obsidian/note")
def obsidian_enregistrer(payload: dict = Body(...)):
    """{chemin, contenu, mtime, forcer?} : mtime = date du fichier quand tu l'as ouvert.
    Si le fichier a change depuis (Obsidian), refus 409 avec la version actuelle
    (sauf forcer=true : on ecrase, l'autre version part dans l'historique)."""
    complet, rel = _chemin(payload.get("chemin"), doit_exister=True)
    contenu = payload.get("contenu")
    if not isinstance(contenu, str) or not rel.lower().endswith(".md"):
        raise HTTPException(400, "Contenu invalide.")
    if len(contenu.encode("utf-8")) > TAILLE_MAX:
        raise HTTPException(413, "Note trop volumineuse (5 Mo maximum).")
    with _verrou_ecriture:
        actuel = _lire(complet)
        mtime = os.stat(complet).st_mtime
        attendu = payload.get("mtime")
        if actuel == contenu:
            return {"chemin": rel, "mtime": mtime, "inchange": True}
        forcer = bool(payload.get("forcer"))
        if not forcer and attendu is not None and abs(float(attendu) - mtime) > 1e-3:
            # Rien n'est perdu : ta saisie refusee est gardee dans l'historique.
            with connexion() as conn, conn.cursor() as cur:
                _garder_version(cur, rel, contenu, source="hub-refuse", forcer=True)
                conn.commit()
            raise HTTPException(409, {"message": "Cette note a été modifiée ailleurs (autre onglet ou import) depuis que tu l'as ouverte.",
                                      "contenu": actuel, "mtime": mtime})
        with connexion() as conn, conn.cursor() as cur:
            _garder_version(cur, rel, actuel, source="hub", forcer=forcer)
            mtime = _ecrire(complet, contenu)
            _indexer_fichier(cur, rel, contenu, mtime)
            conn.commit()
    return {"chemin": rel, "mtime": mtime,
            "maj_le": datetime.datetime.fromtimestamp(mtime).astimezone().isoformat()}


@router.post("/api/obsidian/note")
def obsidian_creer(payload: dict = Body(...)):
    """{dossier, titre, contenu?} -> nouvelle note « dossier/titre.md »."""
    titre = _nom_valide(payload.get("titre"))
    dossier_abs, dossier = _chemin(payload.get("dossier") or "")
    if os.path.exists(dossier_abs) and not os.path.isdir(dossier_abs):
        raise HTTPException(400, "Dossier invalide.")
    complet, rel = _chemin(f"{dossier}/{titre}.md" if dossier else f"{titre}.md")
    if os.path.exists(complet):
        raise HTTPException(409, f"Une note « {titre} » existe déjà dans ce dossier.")
    contenu = payload.get("contenu") or ""
    with _verrou_ecriture, connexion() as conn, conn.cursor() as cur:
        mtime = _ecrire(complet, contenu)
        _indexer_fichier(cur, rel, contenu, mtime)
        conn.commit()
    return obsidian_lire(rel)


@router.post("/api/obsidian/dossier")
def obsidian_dossier(payload: dict = Body(...)):
    """{parent, nom} -> nouveau dossier."""
    nom = _nom_valide(payload.get("nom"), "dossier")
    _, parent = _chemin(payload.get("parent") or "")
    complet, rel = _chemin(f"{parent}/{nom}" if parent else nom)
    if os.path.exists(complet):
        raise HTTPException(409, "Ce dossier existe déjà.")
    os.makedirs(complet)
    return {"chemin": rel}


@router.post("/api/obsidian/deplacer")
def obsidian_deplacer(payload: dict = Body(...)):
    """Renomme ou deplace une note ou un dossier : {chemin, dossier, nom}.
    Les [[liens]] qui visent les notes deplacees sont mis a jour."""
    src_abs, src = _chemin(payload.get("chemin"), doit_exister=True)
    if not src:
        raise HTTPException(400, "Impossible de déplacer la racine du coffre.")
    indexer()                      # index a jour : il sert a retrouver les liens a corriger
    est_dossier = os.path.isdir(src_abs)
    if est_dossier:
        _refuser_dossier_de_fiches(src)
    nom = _nom_valide(payload.get("nom") or _titre(src), "dossier" if est_dossier else "note")
    dest_dossier_abs, dest_dossier = _chemin(payload.get("dossier") if "dossier" in payload else _dossier_de(src))
    if not os.path.isdir(dest_dossier_abs):
        raise HTTPException(400, "Le dossier de destination n'existe pas.")
    cible_rel = (f"{dest_dossier}/" if dest_dossier else "") + (nom if est_dossier else nom + ".md")
    dest_abs, dest = _chemin(cible_rel)
    if dest == src:
        return {"chemin": src, "liens_mis_a_jour": 0}
    if est_dossier and (dest + "/").startswith(src + "/"):
        raise HTTPException(400, "Impossible de déplacer un dossier dans lui-même.")
    if os.path.exists(dest_abs) and dest.lower() != src.lower():
        raise HTTPException(409, "Un élément porte déjà ce nom à cet endroit.")
    with _verrou_ecriture:
        if est_dossier:
            correspondance = {}
            for racine, sous, fichiers in os.walk(src_abs):
                sous[:] = [d for d in sous if not d.startswith(".")]
                for f in fichiers:
                    if f.lower().endswith(".md") and not f.startswith("."):
                        r = os.path.relpath(os.path.join(racine, f), COFFRE).replace(os.sep, "/")
                        correspondance[r] = dest + r[len(src):]
        else:
            correspondance = {src: dest}
        os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
        os.rename(src_abs, dest_abs)
        nb = _appliquer_deplacements(correspondance)
    return {"chemin": dest, "liens_mis_a_jour": nb, "dossier": est_dossier}


def _vers_corbeille(complet, rel):
    dest = _libre(os.path.join(COFFRE, CORBEILLE, *rel.split("/")))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.rename(complet, dest)
    return os.path.relpath(dest, os.path.join(COFFRE, CORBEILLE)).replace(os.sep, "/")


@router.delete("/api/obsidian/note")
def obsidian_supprimer(chemin: str):
    """Deplace la note (ou le dossier) dans .trash, la corbeille d'Obsidian."""
    complet, rel = _chemin(chemin, doit_exister=True)
    if not rel:
        raise HTTPException(400, "Impossible de supprimer le coffre.")
    if os.path.isdir(complet):
        indexer()
        _refuser_dossier_de_fiches(rel)
    with _verrou_ecriture:
        dans = _vers_corbeille(complet, rel)
    indexer()
    return {"ok": True, "corbeille": dans}


def _fiche_jetee(complet, rel):
    """Vrai pour une fiche de contact qui est dans la corbeille."""
    if not rel.lower().startswith("contact/") or not rel.lower().endswith(".md"):
        return False
    try:
        return est_fiche(rel, _lire(complet))
    except OSError:
        return False


@router.get("/api/obsidian/corbeille")
def obsidian_corbeille(contacts: int = 0):
    """Corbeille des notes, ou celle des fiches de contact avec contacts=1 (page Contacts)."""
    base = os.path.join(COFFRE, CORBEILLE)
    out = []
    if os.path.isdir(base):
        for racine, sous, fichiers in os.walk(base):
            for f in fichiers:
                if f.startswith("."):
                    continue
                p = os.path.join(racine, f)
                rel = os.path.relpath(p, base).replace(os.sep, "/")
                if _fiche_jetee(p, rel) != bool(contacts):
                    continue
                st = os.stat(p)
                out.append({"chemin": rel, "taille": st.st_size,
                            "supprime_le": datetime.datetime.fromtimestamp(st.st_ctime).astimezone().isoformat()})
    return sorted(out, key=lambda x: x["supprime_le"], reverse=True)


def _dans_corbeille(rel):
    rel = (rel or "").replace("\\", "/")
    morceaux = [m for m in rel.split("/") if m not in ("", ".")]
    if not morceaux or any(m == ".." for m in morceaux):
        raise HTTPException(400, "Chemin invalide.")
    p = os.path.join(COFFRE, CORBEILLE, *morceaux)
    if not os.path.isfile(p):
        raise HTTPException(404, "Introuvable dans la corbeille.")
    return p, "/".join(morceaux)


@router.post("/api/obsidian/corbeille/restaurer")
def obsidian_restaurer(payload: dict = Body(...)):
    p, rel = _dans_corbeille(payload.get("chemin"))
    dest_abs, _ = _chemin(rel)
    dest_abs = _libre(dest_abs)
    with _verrou_ecriture:
        os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
        os.rename(p, dest_abs)
    indexer()
    return {"chemin": os.path.relpath(dest_abs, COFFRE).replace(os.sep, "/")}


@router.delete("/api/obsidian/corbeille")
def obsidian_vider_corbeille(contacts: int = 0):
    """Vide la corbeille des notes, ou celle des fiches de contact (contacts=1) : jamais l'autre sans le dire."""
    base = os.path.join(COFFRE, CORBEILLE)
    n = 0
    for racine, _, fichiers in os.walk(base, topdown=False):
        for f in fichiers:
            p = os.path.join(racine, f)
            if _fiche_jetee(p, os.path.relpath(p, base).replace(os.sep, "/")) == bool(contacts):
                os.remove(p)
                n += 1
        if racine != base and not os.listdir(racine):
            os.rmdir(racine)
    return {"supprimes": n}


@router.get("/api/obsidian/recherche")
def obsidian_recherche(q: str = "", etiquette: str = ""):
    """Notes de la carte Notes : les fiches de contact n'y sont pas (elles se cherchent dans la page Contacts)."""
    cond, params = [], []
    for mot in q.split()[:6]:
        cond.append("(titre ILIKE %s OR contenu ILIKE %s OR chemin ILIKE %s)")
        params += ["%" + mot.replace("%", "").replace("_", r"\_") + "%"] * 3
    if etiquette.strip():
        cond.append("(%s = ANY(etiquettes) OR EXISTS (SELECT 1 FROM unnest(etiquettes) e WHERE e LIKE %s))")
        e = etiquette.strip().lower().lstrip("#")
        params += [e, e + "/%"]
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    with connexion() as conn, conn.cursor() as cur:
        notes, cachees = [], list(fiches(cur))
        if cond:
            where += " AND chemin <> ALL(%s)"
            params.append(cachees)
            cur.execute(f"SELECT chemin, titre, contenu, mtime FROM obsidian_note {where} "
                        "ORDER BY (titre ILIKE %s) DESC, mtime DESC LIMIT 100", params + ["%" + q.strip() + "%"])
            mot = (q.split() or [""])[0].lower()
            for c, t, contenu, m in cur.fetchall():
                plat = " ".join((contenu or "").split())
                i = plat.lower().find(mot) if mot else -1
                d = max(0, i - 60)
                ext = (("…" if d else "") + plat[d:d + 160] + ("…" if d + 160 < len(plat) else "")) if i >= 0 else plat[:160]
                notes.append({"chemin": c, "titre": t, "extrait": ext, "maj": m})
        cur.execute("SELECT e, count(*) FROM obsidian_note, unnest(etiquettes) e WHERE chemin <> ALL(%s) "
                    "GROUP BY e ORDER BY count(*) DESC, e LIMIT 60", (cachees,))
        etiquettes = [{"nom": r[0], "nb": r[1]} for r in cur.fetchall()]
    return {"notes": notes, "etiquettes": etiquettes}


# ---------------------------------------------------------------------------
# Historique des versions
# ---------------------------------------------------------------------------
@router.get("/api/obsidian/versions")
def obsidian_versions(chemin: str):
    _, rel = _chemin(chemin)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, contenu, source, enregistre_le FROM obsidian_version WHERE chemin=%s "
                    "ORDER BY enregistre_le DESC", (rel,))
        return [{"id": r[0], "contenu": r[1], "source": r[2], "taille": len(r[1]),
                 "enregistre_le": r[3].isoformat()} for r in cur.fetchall()]


@router.post("/api/obsidian/versions/{version_id}/restaurer")
def obsidian_restaurer_version(version_id: int):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT chemin, contenu FROM obsidian_version WHERE id=%s", (version_id,))
        v = cur.fetchone()
    if not v:
        raise HTTPException(404, "Version introuvable.")
    complet, rel = _chemin(v[0])
    with _verrou_ecriture, connexion() as conn, conn.cursor() as cur:
        if os.path.exists(complet):
            _garder_version(cur, rel, _lire(complet), source="hub", forcer=True)   # la version actuelle n'est pas perdue
        mtime = _ecrire(complet, v[1])
        _indexer_fichier(cur, rel, v[1], mtime)
        conn.commit()
    return obsidian_lire(rel)


# ---------------------------------------------------------------------------
# Notes rapides du hub -> coffre Obsidian
# ---------------------------------------------------------------------------
DOSSIER_NOTES_RAPIDES = "Notes rapides"


def copier_notes_rapides():
    """Lot 32 : la carte « Notes rapides » est retiree. Au premier demarrage, chaque note rapide
    est copiee dans le coffre (dossier « Notes rapides », etiquettes en en-tete). Une seule fois
    (reglage « notes_rapides_copiees ») ; les notes restent aussi dans la base (rien n'est efface).
    Renvoie le nombre de notes copiees, ou None si c'etait deja fait."""
    if not actif() or _lire_reglage("notes_rapides_copiees"):
        return None
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('note')")
        lignes = []
        if cur.fetchone()[0]:
            cur.execute("SELECT id, titre, contenu, etiquettes, cree_le FROM note ORDER BY id")
            lignes = cur.fetchall()
    n = 0
    with _verrou_ecriture, connexion() as conn, conn.cursor() as cur:
        for nid, titre, contenu, etiquettes, cree in lignes:
            if not (titre or "").strip() and not (contenu or "").strip():
                continue
            nom = "".join("-" if c in INTERDITS_NOM else c for c in (titre or "").strip()).strip(" .")[:150] \
                or "Note du " + cree.astimezone().strftime("%d-%m-%Y %Hh%M")
            entete = ("---\ntags:\n" + "".join(f"  - {e}\n" for e in etiquettes) + "---\n") if etiquettes else ""
            complet, _ = _chemin(f"{DOSSIER_NOTES_RAPIDES}/{nom}.md")
            complet = _libre(complet)
            rel = os.path.relpath(complet, COFFRE).replace(os.sep, "/")
            texte = entete + (contenu or "")
            mtime = _ecrire(complet, texte)
            _indexer_fichier(cur, rel, texte, mtime)
            n += 1
        _ecrire_reglage(cur, "notes_rapides_copiees", {"date": datetime.datetime.now().isoformat(timespec="seconds"),
                                                       "notes": n})
        conn.commit()
    if n:
        print(f"Obsidian : {n} note(s) rapide(s) copiée(s) dans « {DOSSIER_NOTES_RAPIDES} »")
    return n

@router.post("/api/obsidian/depuis-note/{note_id}")
def obsidian_depuis_note(note_id: int, request: Request, payload: dict = Body(default={})):
    """Copie une note rapide du hub dans le coffre (« dossier/titre.md », etiquettes
    en en-tete), puis met la note rapide a la corbeille du hub."""
    import notes as notes_hub
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT titre, contenu, etiquettes, cree_le FROM note WHERE id=%s", (note_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Note introuvable.")
    titre = "".join("-" if c in INTERDITS_NOM else c for c in (r[0] or "").strip()).strip(" .") \
        or "Note du " + r[3].astimezone().strftime("%d-%m-%Y %Hh%M")
    titre = _nom_valide(titre[:150])
    entete = ""
    if r[2]:
        entete = "---\ntags:\n" + "".join(f"  - {e}\n" for e in r[2]) + "---\n"
    dossier_abs, dossier = _chemin(payload.get("dossier") or "")
    os.makedirs(dossier_abs, exist_ok=True)
    complet, _ = _chemin(f"{dossier}/{titre}.md" if dossier else f"{titre}.md")
    complet = _libre(complet)
    rel = os.path.relpath(complet, COFFRE).replace(os.sep, "/")
    contenu = entete + (r[1] or "")
    with _verrou_ecriture, connexion() as conn, conn.cursor() as cur:
        mtime = _ecrire(complet, contenu)
        _indexer_fichier(cur, rel, contenu, mtime)
        conn.commit()
    notes_hub.notes_supprimer(note_id, request)
    return {"chemin": rel}


@router.get("/api/obsidian/etat")
def obsidian_etat():
    if not actif():
        return {"actif": False}
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM obsidian_note")
        n = cur.fetchone()[0]
    return {"actif": True, "nb_notes": n, "import": _etat_import(), "dernier_index": _etat["dernier_index"],
            "erreur": _etat["erreur"]}


# ---------------------------------------------------------------------------
# Import / export par fichier .zip
# ---------------------------------------------------------------------------
def _lire_reglage(cle):
    import json
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT valeur FROM reglage WHERE cle=%s", (cle,))
        r = cur.fetchone()
    try:
        return json.loads(r[0]) if r else None
    except ValueError:
        return None


def _ecrire_reglage(cur, cle, valeur):
    import json
    cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s, %s) "
                "ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur", (cle, json.dumps(valeur)))


def _cle_reglage(base, partie):
    return f"{base}_{partie}" if partie else base


def _etat_import():
    """Par partie : dernier import, dernier export, et notes modifiees ou creees dans le hub depuis.
    Un import ou un export de tout le coffre (avant le lot 67) compte pour les deux."""
    tout = {b: _lire_reglage(b) or {} for b in ("obsidian_import", "obsidian_export")}

    def dernier(base, partie):
        return max(tout[base], _lire_reglage(_cle_reglage(base, partie)) or {}, key=lambda d: d.get("date") or "")
    out = {}
    for p in PARTIES:
        out[p] = {**dernier("obsidian_import", p), "modifiees_hub": 0, "dernier_export": dernier("obsidian_export", p).get("date")}
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""SELECT n.chemin FROM obsidian_note n LEFT JOIN obsidian_import i ON i.chemin = n.chemin
                       WHERE (i.sha IS NULL OR i.sha <> n.sha) AND n.chemin <> ALL(%s)""", (list(fiches(cur)),))
        for (chemin,) in cur.fetchall():
            out[partie_de(chemin)]["modifiees_hub"] += 1
    return out


def _nom_dans_zip(info):
    """Nom d'un fichier du zip. Le zip integre a Windows n'indique pas l'encodage :
    on essaie UTF-8, puis la page de code des Windows francais (cp850)."""
    nom = info.filename
    if not info.flag_bits & 0x800:
        try:
            brut = nom.encode("cp437")
        except UnicodeEncodeError:
            brut = None
        if brut is not None:
            try:
                nom = brut.decode("utf-8")
            except UnicodeDecodeError:
                nom = brut.decode("cp850")
    return nom.replace("\\", "/")


def _dossier_du_coffre(nom, chemins):
    """Zip avec un seul dossier en tete : est-ce un dossier du coffre (« Navi/… » seul, comme dans un export de Navi)
    ou le coffre lui-meme (« MonCoffre/… ») ? On regarde quels chemins existent deja dans le hub."""
    existe = lambda m: bool(m) and os.path.isfile(os.path.join(COFFRE, *m))
    tels_quels, sans = sum(existe(m) for m in chemins), sum(existe(m[1:]) for m in chemins)
    if tels_quels != sans:
        return tels_quels > sans
    return nom.lower() in DOSSIERS_NAVI or os.path.isdir(os.path.join(COFFRE, nom))


def _lire_zip(chemin_zip):
    """-> (notes {chemin: texte}, dossiers [chemin], nb fichiers ignores, dossier racine retire)."""
    try:
        z = zipfile.ZipFile(chemin_zip)
    except zipfile.BadZipFile:
        raise HTTPException(400, "Ce fichier n'est pas un .zip valide.")
    with z:
        infos = z.infolist()
        if len(infos) > ZIP_FICHIERS_MAX:
            raise HTTPException(400, f"Trop de fichiers dans le zip (plus de {ZIP_FICHIERS_MAX}).")
        if sum(i.file_size for i in infos) > ZIP_DECOMPRESSE_MAX:
            raise HTTPException(400, "Zip trop volumineux une fois décompressé (500 Mo maximum).")
        entrees = []
        for info in infos:
            morceaux = [m for m in _nom_dans_zip(info).split("/") if m not in ("", ".")]
            if not morceaux or morceaux[0] == "__MACOSX":
                continue
            if any(m == ".." for m in morceaux) or any(ord(c) < 32 for m in morceaux for c in m):
                raise HTTPException(400, "Zip refusé : il contient un chemin invalide.")
            entrees.append((morceaux, info))
        # Zip fait sur le dossier du coffre (« MonCoffre/… ») : on retire ce dossier racine.
        racine = None
        premiers = {m[0] for m, _ in entrees}
        if len(premiers) == 1 and all(len(m) > 1 or i.is_dir() for m, i in entrees) \
                and not _dossier_du_coffre(min(premiers), [m for m, i in entrees if not i.is_dir()]):
            racine = premiers.pop()
            entrees = [(m[1:], i) for m, i in entrees if len(m) > 1]
        notes, dossiers, ignores = {}, set(), 0
        for morceaux, info in entrees:
            if any(m.startswith(".") for m in morceaux):          # .obsidian, .trash, fichiers caches
                continue
            if info.is_dir():
                dossiers.add("/".join(morceaux))
                continue
            if not morceaux[-1].lower().endswith(".md") or info.file_size > TAILLE_MAX:
                ignores += 1                                       # images, PDF, canvas... (seules les notes .md sont importees)
                continue
            try:
                texte = z.read(info).decode("utf-8", errors="replace")
            except NotImplementedError:
                raise HTTPException(400, "Ce zip utilise une compression non prise en charge (Deflate64). "
                                         "Refais-le avec « Envoyer vers → Dossier compressé » sur un dossier plus petit, ou avec 7-Zip.")
            except RuntimeError:
                raise HTTPException(400, "Ce zip est protégé par un mot de passe : refais-le sans mot de passe.")
            if texte.startswith("﻿"):
                texte = texte[1:]
            notes["/".join(morceaux)] = texte.replace("\r\n", "\n")
            for k in range(1, len(morceaux)):
                dossiers.add("/".join(morceaux[:k]))
    return notes, sorted(dossiers), ignores, racine


def _plan_import(notes_zip, partie=None):
    indexer()
    existantes, _ = _parcourir()
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT chemin, sha FROM obsidian_import")
        importees = dict(cur.fetchall())
        cachees = fiches(cur)
    plan = {"nouvelles": [], "modifiees": [], "modifiees_aussi_hub": [], "identiques": [],
            "absentes": [], "creees_hub": [], "contacts": []}
    for rel, texte in sorted(notes_zip.items()):
        if rel not in existantes:
            plan["nouvelles"].append(rel)
            continue
        actuel = _lire(os.path.join(COFFRE, *rel.split("/"))).replace("\r\n", "\n")
        if actuel == texte:
            plan["identiques"].append(rel)
        elif rel in cachees:
            plan["contacts"].append(rel)                  # fiche de contact : celle du hub est gardee (lot 65)
        elif importees.get(rel) == _sha(actuel):
            plan["modifiees"].append(rel)                 # changee dans Obsidian seulement
        else:
            plan["modifiees_aussi_hub"].append(rel)       # changee dans le hub depuis le dernier import
    for rel in sorted(existantes):
        if partie and partie_de(rel) != partie:
            continue                                      # l'autre partie n'est jamais « absente » du zip
        if rel not in notes_zip and rel not in cachees:   # une fiche n'est jamais « absente » : elle n'est pas exportee
            (plan["absentes"] if rel in importees else plan["creees_hub"]).append(rel)
    return plan


@router.post("/api/obsidian/import")
def obsidian_import(fichier: UploadFile = File(...), apercu: str = Form("1"), supprimer_absentes: str = Form("0"),
                    partie: str = Form("")):
    """Importe le .zip du coffre. apercu=1 : ne change rien, decrit ce qui serait fait.
    apercu=0 : applique. supprimer_absentes=1 : les notes deja importees qui ont disparu
    du zip (supprimees ou renommees dans Obsidian) partent dans la corbeille du coffre.
    partie=miennes ou navi (lot 67) : le reste du zip est ignore, l'autre partie du coffre n'est jamais touchee."""
    partie = _partie_valide(partie)
    if not actif():
        raise HTTPException(503, "Coffre Obsidian absent : le volume hub-obsidian n'est pas monté.")
    with tempfile.TemporaryFile() as tmp:
        taille = 0
        while True:
            bloc = fichier.file.read(1024 * 1024)
            if not bloc:
                break
            taille += len(bloc)
            if taille > ZIP_MAX:
                raise HTTPException(413, "Zip trop volumineux (300 Mo maximum).")
            tmp.write(bloc)
        tmp.seek(0)
        notes_zip, dossiers_zip, ignores, racine = _lire_zip(tmp)
    if not notes_zip:
        raise HTTPException(400, "Aucune note .md trouvée dans ce zip.")
    autres = 0
    if partie:
        gardees = {r: t for r, t in notes_zip.items() if partie_de(r) == partie}
        autres, notes_zip = len(notes_zip) - len(gardees), gardees
        dossiers_zip = [d for d in dossiers_zip if partie_de(d, dossier=True) == partie]
        if not notes_zip:
            autre = PARTIES["navi" if partie == "miennes" else "miennes"]
            raise HTTPException(400, f"Ce zip ne contient aucune note de « {PARTIES[partie]} ». Pour importer ses {autres} "
                                     f"note(s), passe dans l'onglet « {autre} »."
                                     + (" Les notes de Navi et du hub doivent être dans un dossier « Navi » ou « Hub » du zip."
                                        if partie == "navi" else ""))
    try:
        return {**_importer(fichier.filename, notes_zip, dossiers_zip, ignores, racine,
                            apercu in ("0", "false", "non"), supprimer_absentes in ("1", "true", "oui"), partie),
                "autre_partie": autres}
    except PermissionError as e:
        print("Obsidian : import, ecriture refusee :", e)
        raise HTTPException(500, "Écriture refusée dans le dossier des notes : il doit appartenir au compte de l'app "
                                 "(commande chown de la notice d'installation).")


def _importer(nom_fichier, notes_zip, dossiers_zip, ignores, racine, appliquer, supprimer_absentes, partie=None):
    with _verrou_ecriture:
        plan = _plan_import(notes_zip, partie)
        supprimees = 0
        if appliquer:
            with connexion() as conn, conn.cursor() as cur:
                for rel in plan["nouvelles"] + plan["modifiees"] + plan["modifiees_aussi_hub"]:
                    complet, rel = _chemin(rel)
                    if os.path.exists(complet):
                        _garder_version(cur, rel, _lire(complet), source="avant-import", forcer=True)
                    mtime = _ecrire(complet, notes_zip[rel])
                    _indexer_fichier(cur, rel, notes_zip[rel], mtime)
                for d in dossiers_zip:
                    complet, _ = _chemin(d)
                    os.makedirs(complet, exist_ok=True)
                if supprimer_absentes:
                    for rel in plan["absentes"]:
                        complet, rel = _chemin(rel)
                        if os.path.exists(complet):
                            _vers_corbeille(complet, rel)
                            supprimees += 1
                    cur.execute("DELETE FROM obsidian_import WHERE chemin = ANY(%s)", (plan["absentes"],))
                gardees = set(plan["contacts"])
                for rel, texte in ((r, t) for r, t in notes_zip.items() if r not in gardees):
                    cur.execute("""INSERT INTO obsidian_import (chemin, sha, importe_le) VALUES (%s,%s,now())
                                   ON CONFLICT (chemin) DO UPDATE SET sha=EXCLUDED.sha, importe_le=now()""",
                                (rel, _sha(texte)))
                bilan = {k: len(v) for k, v in plan.items()}
                _ecrire_reglage(cur, _cle_reglage("obsidian_import", partie), {
                    "date": datetime.datetime.now().astimezone().isoformat(), "fichier": nom_fichier,
                    "notes": len(notes_zip), "supprimees": supprimees, **bilan})
                conn.commit()
            indexer()
    resume = {k: len(v) for k, v in plan.items()}
    return {"applique": appliquer, "racine_retiree": racine, "ignores": ignores, "nb_notes_zip": len(notes_zip),
            "resume": resume, "supprimees": supprimees,
            "details": {k: v[:300] for k, v in plan.items() if k != "identiques"}}


@router.get("/api/obsidian/export")
def obsidian_export(modifiees: int = 0, partie: str = ""):
    """.zip du coffre (notes .md et dossiers), a decompresser dans le dossier du coffre Obsidian.
    modifiees=1 : seulement les notes modifiees ou creees dans le hub depuis le dernier import.
    partie=miennes ou navi : seulement cette partie du coffre (lot 67).
    Les fiches de contact n'y sont jamais (lot 65)."""
    partie = _partie_valide(partie)
    if not actif():
        raise HTTPException(503, "Coffre Obsidian absent.")
    notes, dossiers, _ = _visibles()
    if partie:
        notes = {c: v for c, v in notes.items() if partie_de(c) == partie}
        dossiers = [d for d in dossiers if partie_de(d, dossier=True) == partie]
    if modifiees:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("""SELECT n.chemin FROM obsidian_note n LEFT JOIN obsidian_import i ON i.chemin = n.chemin
                           WHERE i.sha IS NULL OR i.sha <> n.sha""")
            garder = {r[0] for r in cur.fetchall()}
        notes = {c: v for c, v in notes.items() if c in garder}
        dossiers = []
    if not notes:
        raise HTTPException(404, "Aucune note à exporter.")
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        for d in dossiers:
            z.writestr(d + "/", b"")
        for rel in sorted(notes):
            z.write(os.path.join(COFFRE, *rel.split("/")), rel)
    with connexion() as conn, conn.cursor() as cur:
        _ecrire_reglage(cur, _cle_reglage("obsidian_export", partie), {"date": datetime.datetime.now().astimezone().isoformat(),
                                                 "notes": len(notes), "modifiees_seulement": bool(modifiees)})
        conn.commit()
    nom = "Obsidian-" + {"miennes": "mes-notes-", "navi": "navi-et-hub-"}.get(partie, "") + ("modifiees-" if modifiees else "") + datetime.date.today().isoformat() + ".zip"
    return Response(tampon.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{nom}"'})
