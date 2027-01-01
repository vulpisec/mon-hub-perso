"""navi_direct.py — Ce que Navi ecrit directement, et le bouton « Annuler » (lot 72).

Choix de l'utilisateur : Navi agit sans demander, aussi pour ses propres idees, et previent apres. Une
suppression reste a valider, et une reponse qui a lu un texte venu de l'exterieur ne donne qu'une proposition.

Chaque ecriture est gardee dans navi_ecriture avec les valeurs d'avant et d'apres, colonne par colonne.
« Annuler » remet l'etat d'avant, tout ou rien, et seulement si rien n'a change depuis :
  - ligne modifiee   -> les colonnes changees reprennent leur ancienne valeur ;
  - ligne ajoutee    -> elle part a la corbeille (30 jours) ;
  - ligne disparue   -> elle revient (produit du frigo termine en mangeant).

Deux facons d'ecrire, pour les autres modules :
  faire(domaine, texte, [modifier(...), ajouter(...)], raison, ctx)   lignes ecrites ici, une seule transaction ;
  suivre(domaine, texte, fonction, avant, nouvelles, raison, ctx)     une fonction du hub fait l'ecriture (ses
                                                                      controles et ses calculs restent les siens).
« prudent(ctx) » dit s'il faut proposer au lieu d'ecrire : c'est a l'appelant de le demander avant.

Un seul avis par jour regroupe tout ce qu'elle a fait. Un domaine prive (l'argent) y est compte, jamais detaille.

Routes (session seulement, comme tout /api/navi) :
  GET  /api/navi/faits                 ce que Navi a ecrit, et l'heure de l'avis
  PUT  /api/navi/faits                 {avis: bool, heure: "HH:MM"}
  POST /api/navi/faits/{id}/annuler    remettre l'etat d'avant
"""
import datetime
import json
import re
import time

from fastapi import APIRouter, Body, HTTPException, Request

from db import connexion
import acces
import alertes
import corbeille
import navi
import rappels

router = APIRouter()

# Tables que Navi peut ecrire directement -> (colonne cle, module de la corbeille). Un autre module ajoute les
# siennes avec autoriser(). Une table absente d'ici est refusee, a l'ecriture comme a l'annulation.
TABLES = {}
# domaine -> (nom affiche, prive ?). Un domaine inconnu est traite comme prive.
DOMAINES = {"agenda": ("Agenda", False), "cuisine": ("Cuisine et courses", False), "sport": ("Sport", False)}
# table -> fonction(curseur, cle de la ligne) : message pour l'utilisateur si une ligne ajoutee par Navi sert deja ailleurs
# (l'annuler casserait ce qui s'y est rattache), ou None. Les autres modules ajoutent les leurs.
CONTROLES = {}
CLE_REGLAGE = "navi_faits"
DEFAUTS = {"avis": True, "heure": "19:00"}
RETARD_MAX = datetime.timedelta(hours=3)
AVIS_LIGNES = 8
GARDE_JOURS = 365
_RE_NOM = re.compile(r"[a-z_][a-z0-9_]*\Z")


def autoriser(table, module, cle="id"):
    """Ajoute une table a celles que Navi peut ecrire. module : cle de corbeille.MODULES."""
    if not _RE_NOM.match(table) or not _RE_NOM.match(cle) or module not in corbeille.MODULES:
        raise ValueError(f"table refusée : {table}")
    TABLES[table] = (cle, module)


for _t, _m in (("evenement", "agenda"), ("calendrier_silence", "agenda"), ("courses_article", "courses"), ("stock", "frigo"),
               ("journal_alim", "macros"), ("recette", "recettes"), ("recette_ingredient", "recettes"),
               ("menu_repas", "recettes"), ("fit_seance", "sport"), ("objectif_sport", "sport")):
    autoriser(_t, _m)
autoriser("eau_jour", "macros", "date")
autoriser("semaine_sport", "sport", "lundi")


def _recette_utilisee(cur, rid):
    cur.execute("SELECT count(*) FROM menu_repas WHERE recette_id=%s", (rid,))
    return "Cette recette est déjà dans ton menu : retire-la du menu d'abord." if cur.fetchone()[0] else None


CONTROLES["recette"] = _recette_utilisee


class Conflit(Exception):
    """L'annulation ecraserait un changement plus recent. Le message est pour l'utilisateur."""


# ---------------------------------------------------------------------------
# Lignes
# ---------------------------------------------------------------------------
def modifier(table, ident, valeurs):
    """Operation : changer des colonnes d'une ligne. ident : valeur de la cle declaree par autoriser()."""
    return ("modifier", table, ident, dict(valeurs))


def ajouter(table, valeurs):
    """Operation : ajouter une ligne."""
    return ("ajouter", table, None, dict(valeurs))


def _cle(table):
    if table not in TABLES:
        raise ValueError(f"Navi ne peut pas écrire directement dans « {table} »")
    return TABLES[table][0]


def _colonnes(valeurs):
    for c in valeurs:
        if not _RE_NOM.match(c):
            raise ValueError(f"colonne refusée : {c}")
    return list(valeurs)


def _lire(cur, table, ident, verrou=False):
    """Ligne complete en JSON, ou None. L'heure est en UTC : la comparaison ne depend pas de l'heure d'ete."""
    cur.execute("SET LOCAL timezone = 'UTC'")
    cur.execute(f"SELECT to_jsonb(t) FROM {table} t WHERE {_cle(table)} = %s" + (" FOR UPDATE" if verrou else ""), (ident,))
    r = cur.fetchone()
    cur.execute("SET LOCAL timezone TO DEFAULT")
    return r[0] if r else None


def _ident(valeur):
    """Cle lue en JSON -> valeur pour la base : une date y est du texte."""
    try:
        return datetime.date.fromisoformat(valeur) if isinstance(valeur, str) else valeur
    except ValueError:
        return valeur


def _changement(table, ident, avant, apres):
    """-> {table, id, avant, apres} ; pour une modification, seulement les colonnes changees. None si rien n'a bouge."""
    if avant == apres:
        return None
    if avant is not None and apres is not None:
        cles = [c for c in apres if avant.get(c) != apres[c]]
        avant, apres = {c: avant.get(c) for c in cles}, {c: apres[c] for c in cles}
    return {"table": table, "id": str(ident), "avant": avant, "apres": apres}


def _noter(cur, domaine, texte, lignes, raison):
    cur.execute("INSERT INTO navi_ecriture (domaine, texte, raison, lignes) VALUES (%s,%s,%s,%s::jsonb) RETURNING id",
                (domaine, texte[:500], (raison or "")[:300], json.dumps(lignes)))
    return cur.fetchone()[0]


def _pour_journal(domaine, texte):
    """Le journal est une note, lisible un jour par un modele en ligne : rien de prive n'y est ecrit."""
    nom, prive = DOMAINES.get(domaine, (domaine.capitalize(), True))
    return f"{nom} : 1 action, détail dans le hub" if prive else texte


def _annoncer(ctx, aid, domaine, texte):
    acces.noter((ctx or {}).get("acteur") or "navi", "ECRIT", f"/navi/{domaine}/{aid}", 200, None)
    if ctx is not None:
        ctx["evenements"].append({"type": "ecriture", "texte": texte, "chemin": "", "action": aid})
    navi._journal(f"✎ {_pour_journal(domaine, texte)}")


def prudent(ctx):
    """Vrai : cette reponse a lu un texte venu de l'exterieur, il faut proposer au lieu d'ecrire."""
    return bool(ctx and ctx.get("exterieur"))


def faire(domaine, texte, operations, raison="", ctx=None):
    """Ecrit toutes les operations dans UNE transaction. -> identifiant de l'action, ou None si rien n'a change.
    texte : phrase en francais, montree a l'utilisateur. raison : pourquoi, si l'idee vient de Navi. Leve LookupError si
    une ligne a modifier n'existe pas : rien n'est alors ecrit."""
    lignes = []
    with connexion() as conn, conn.cursor() as cur:
        for genre, table, ident, valeurs in operations:
            cle, cols = _cle(table), _colonnes(valeurs)
            if genre == "ajouter":
                cur.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING {cle}",
                            [valeurs[c] for c in cols])
                ident, avant = cur.fetchone()[0], None
            else:
                avant = _lire(cur, table, ident, verrou=True)
                if avant is None:
                    raise LookupError(f"ligne introuvable : {table} {ident}")
                cur.execute(f"UPDATE {table} SET {', '.join(c + '=%s' for c in cols)} WHERE {cle}=%s",
                            [valeurs[c] for c in cols] + [ident])
            c = _changement(table, ident, avant, _lire(cur, table, ident))
            if c:
                lignes.append(c)
        if not lignes:
            return None
        aid = _noter(cur, domaine, texte, lignes, raison)
        conn.commit()
    _annoncer(ctx, aid, domaine, texte)
    return aid


def suivre(domaine, texte, fonction, avant=(), nouvelles=None, raison="", ctx=None):
    """Appelle « fonction » (une fonction du hub, qui valide elle-meme) et garde de quoi annuler.
    avant : [(table, id)] des lignes qu'elle va changer. nouvelles(resultat) -> [(table, id)] des lignes ajoutees.
    texte : une phrase, ou une fonction du resultat. -> (resultat, identifiant de l'action ou None)."""
    with connexion() as conn, conn.cursor() as cur:
        etats = [(t, i, _lire(cur, t, i)) for t, i in avant]
    res = fonction()
    texte = texte(res) if callable(texte) else texte
    with connexion() as conn, conn.cursor() as cur:
        etats += [(t, i, None) for t, i in (nouvelles(res) if nouvelles else [])]
        lignes = [c for c in (_changement(t, i, a, _lire(cur, t, i)) for t, i, a in etats) if c]
        if not lignes:
            return res, None
        aid = _noter(cur, domaine, texte, lignes, raison)
        conn.commit()
    _annoncer(ctx, aid, domaine, texte)
    return res, aid


def deja_fait(domaine, texte):
    """Navi a deja ecrit exactement cela, meme si l'utilisateur l'a annule depuis : une tache de fond ne recommence pas."""
    return bool(navi._requete("SELECT 1 FROM navi_ecriture WHERE domaine=%s AND texte=%s LIMIT 1", (domaine, texte[:500])))


# ---------------------------------------------------------------------------
# Annuler
# ---------------------------------------------------------------------------
_CHANGE = "Cela a changé depuis : annule d'abord ce qui est plus récent, ou corrige à la main."


def _remettre(cur, l):
    """Une ligne changee ou disparue reprend son etat d'avant."""
    table, ident, avant, apres = l["table"], l["id"], l["avant"], l["apres"]
    cle, actuel = _cle(table), _lire(cur, table, ident, verrou=True)
    if apres is None:                                   # disparue en meme temps que l'ecriture de Navi
        if actuel is not None:
            raise Conflit(_CHANGE)
        cur.execute(f"INSERT INTO {table} SELECT * FROM jsonb_populate_record(NULL::{table}, %s::jsonb)", (json.dumps(avant),))
        return
    if actuel is None or any(actuel.get(c) != v for c, v in apres.items()):
        raise Conflit(_CHANGE)
    cols = _colonnes(avant)
    cur.execute(f"UPDATE {table} t SET {', '.join(f'{c}=r.{c}' for c in cols)} "
                f"FROM jsonb_populate_record(NULL::{table}, %s::jsonb) r WHERE t.{cle}=%s", (json.dumps(avant), ident))


def _retirer(cur, lignes, texte):
    """Lignes ajoutees par Navi : ensemble a la corbeille, puis effacees de la derniere a la premiere."""
    captures = []
    for l in lignes:
        actuel = _lire(cur, l["table"], l["id"], verrou=True)
        if actuel is None:
            continue                                    # l'utilisateur l'a deja retiree
        if actuel != l["apres"]:
            raise Conflit(_CHANGE)
        captures.append((l["table"], [_ident(actuel[_cle(l["table"])])], _cle(l["table"])))
    if not captures:
        return
    corbeille.mettre(cur, TABLES[captures[0][0]][1], f"Annulé : {texte}", captures, acteur="moi")
    for table, (ident,), cle in reversed(captures):
        occupe = CONTROLES[table](cur, ident) if table in CONTROLES else None
        if occupe:
            raise Conflit(occupe)
        cur.execute(f"DELETE FROM {table} WHERE {cle}=%s", (ident,))


def annuler(aid):
    """Remet l'etat d'avant. Leve LookupError (inconnue), ou Conflit (rien n'est alors change)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT texte, lignes, etat, domaine FROM navi_ecriture WHERE id=%s FOR UPDATE", (aid,))
        r = cur.fetchone()
        if not r:
            raise LookupError("Action introuvable.")
        texte, lignes, etat, domaine = r
        if etat != "faite":
            raise Conflit("C'est déjà annulé.")
        for l in reversed([l for l in lignes if l["avant"] is not None]):
            _remettre(cur, l)
        _retirer(cur, [l for l in lignes if l["avant"] is None], texte)
        cur.execute("UPDATE navi_ecriture SET etat='annulee', annulee_le=now() WHERE id=%s", (aid,))
        conn.commit()
    navi._journal(f"↩ Annulé par l'utilisateur : {_pour_journal(domaine, texte)}")
    return texte


# ---------------------------------------------------------------------------
# Un seul avis par jour
# ---------------------------------------------------------------------------
def lire_reglages():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_REGLAGE,))
    try:
        lu = json.loads(r[0][0]) if r else {}
    except (TypeError, ValueError):
        lu = {}
    lu = lu if isinstance(lu, dict) else {}
    return {"avis": lu.get("avis", DEFAUTS["avis"]) is not False, "heure": rappels._heure(lu.get("heure"), DEFAUTS["heure"])}


def rediger_avis(faits):
    """faits : [(domaine, texte, raison)] -> (titre, message). Rien de prive n'y est ecrit."""
    n, lignes, prives = len(faits), [], {}
    for domaine, texte, raison in faits:
        nom, prive = DOMAINES.get(domaine, (domaine.capitalize(), True))
        if prive:
            prives[nom] = prives.get(nom, 0) + 1
        else:
            lignes.append(f"• {navi._propre(texte, 90)}" + (f" ({navi._propre(raison, 60)})" if raison else ""))
    if len(lignes) > AVIS_LIGNES:
        lignes = lignes[:AVIS_LIGNES] + [f"• et {len(lignes) - AVIS_LIGNES} de plus"]
    lignes += [f"• {nom} : {k} action{'s' if k > 1 else ''}, détail dans le hub" for nom, k in prives.items()]
    return (f"Navi a fait {n} chose{'s' if n > 1 else ''} pour toi",
            "\n".join(lignes) + "\nPour annuler : hub, Navi, « Ce qu'elle a fait ».")


def envoyer_avis():
    """Tout ce qui n'a pas encore ete annonce et n'a pas ete annule. -> nombre d'actions annoncees."""
    faits = navi._requete("SELECT id, domaine, texte, raison FROM navi_ecriture WHERE avis_le IS NULL AND etat='faite' ORDER BY id")
    if not faits:
        return 0
    titre, message = rediger_avis([f[1:] for f in faits])
    ok, info = alertes.notifier(titre, message, "normal", tags=["pencil2"], sujet=rappels.lire_reglages()["sujet"])
    if not ok:
        print("Navi : avis du jour non envoyé :", info)
        return 0
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE navi_ecriture SET avis_le=now() WHERE id = ANY(%s)", ([f[0] for f in faits],))
        conn.commit()
    return len(faits)


def verifier(maintenant=None):
    """Appelee chaque minute : l'avis part une fois par jour, a l'heure choisie, s'il y a quelque chose a dire."""
    maintenant = maintenant or datetime.datetime.now(navi.FUSEAU).replace(tzinfo=None)
    reg = lire_reglages()
    prevu = rappels._hm(reg["heure"], maintenant.date())
    if not reg["avis"] or not prevu <= maintenant < prevu + RETARD_MAX:
        return 0
    cle = f"navi-faits:{maintenant.date().isoformat()}"
    with connexion() as conn, conn.cursor() as cur:
        if rappels._deja(cur, cle):
            return 0
    rappels._marquer(cle)
    return envoyer_avis()


def purger():
    try:
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM navi_ecriture WHERE quand < now() - make_interval(days => %s)", (GARDE_JOURS,))
            conn.commit()
    except Exception as e:
        print("Navi : purge de l'historique impossible :", e)


def boucle():
    time.sleep(100)
    while True:
        try:
            verifier()
        except Exception as e:
            print("Navi : avis du jour impossible :", e)
        time.sleep(60 - datetime.datetime.now().second % 60 + 11)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def marquer_annulees(messages):
    """Conversation relue : chaque ecriture annulee depuis porte « annulee », pour que la page ne propose plus le bouton."""
    ecrits = [e for m in messages for o in m["outils"] for e in o.get("ecritures", []) if e.get("action")]
    if ecrits:
        defaites = {i for (i,) in navi._requete("SELECT id FROM navi_ecriture WHERE id = ANY(%s) AND etat='annulee'", ([e["action"] for e in ecrits],))}
        for e in ecrits:
            e["annulee"] = e["action"] in defaites
    return messages


def _etat(limite=60):
    debut = datetime.datetime.combine(navi._aujourd_hui(), datetime.time(), tzinfo=navi.FUSEAU)
    return {"reglages": lire_reglages(), "aujourd_hui": navi._requete(
        "SELECT count(*) FROM navi_ecriture WHERE etat='faite' AND quand >= %s", (debut,))[0][0], "faits": [
        {"id": i, "quand": q.astimezone(navi.FUSEAU).strftime("%d/%m à %H:%M"), "domaine": DOMAINES.get(d, (d.capitalize(), True))[0],
         "texte": t, "raison": r, "annulee": e != "faite"}
        for i, q, d, t, r, e in navi._requete(
            "SELECT id, quand, domaine, texte, raison, etat FROM navi_ecriture ORDER BY id DESC LIMIT %s", (limite,))]}


@router.get("/api/navi/faits")
def faits_etat(request: Request):
    navi._session(request)
    return _etat()


@router.put("/api/navi/faits")
def faits_regler(request: Request, payload: dict = Body(...)):
    navi._session(request)
    r = lire_reglages()
    if "avis" in payload:
        if not isinstance(payload["avis"], bool):
            raise HTTPException(400, "avis : vrai ou faux.")
        r["avis"] = payload["avis"]
    if "heure" in payload:
        r["heure"] = rappels._heure(payload["heure"], None)
        if not r["heure"]:
            raise HTTPException(400, "Heure au format HH:MM.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO reglage (cle, valeur) VALUES (%s,%s) ON CONFLICT (cle) DO UPDATE SET valeur=EXCLUDED.valeur",
                    (CLE_REGLAGE, json.dumps(r)))
        conn.commit()
    return _etat()


@router.post("/api/navi/faits/{aid}/annuler")
def faits_annuler(aid: int, request: Request):
    navi._session(request)
    try:
        texte = annuler(aid)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Conflit as e:
        raise HTTPException(409, str(e))
    return {"ok": True, "texte": texte}
