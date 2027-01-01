"""navi_quotidien.py — Outils d'ecriture de Navi pour l'agenda, la cuisine et le sport (lot 72).

Chaque outil verifie, trouve lui-meme ce dont on parle (evenement, produit, recette) et ecrit par les fonctions du
hub : Navi n'a pas a lire l'agenda ou le frigo avant, et une lecture ferait de son ecriture une proposition.
Une ecriture directe passe par navi_direct.py : elle s'annule d'un bouton et figure dans l'avis du jour.

Restent des PROPOSITIONS, quoi que dise le modele :
  - toute suppression (evenement annule, article retire de la liste, produit jete ou termine) ;
  - une reponse qui a lu un texte venu de l'exterieur (navi_direct.prudent) ;
  - une seance ajoutee au calendrier Sport tant que le sport est suspendu.
Une idee de Navi (argument « raison ») ne prend jamais un creneau deja occupe, et n'ajoute aucune seance quand le
sport est suspendu.
"""
import datetime
import re

from fastapi import HTTPException

from db import connexion
import agenda
import chevauchements
import courses
import cuisine
import cuisine_auto
import menu
import navi
import navi_direct
import navi_pause
import nutrition
import nutrition_notes
import objectifs
import rappels
import silences

LISTE_MAX = 15                   # articles, aliments ou ingredients par appel
NOM_CITE = 40                    # un nom de produit peut venir d'un code-barres : cite court
UNITES_DITES = {"g": "g", "gr": "g", "gramme": "g", "gram": "g", "kg": "kg", "ml": "mL", "l": "L", "litre": "L", "liter": "L",
                "unite": "unité", "unit": "unité", "piece": "unité"}


# ---------------------------------------------------------------------------
# Communs
# ---------------------------------------------------------------------------
class _Refus(Exception):
    """Argument a corriger : le message est pour le modele."""


def _outil(f):
    """Une erreur de saisie ou un refus du hub devient {"erreur": ...}, lisible par le modele."""
    def appel(args, ctx):
        try:
            return f(args, ctx)
        except _Refus as e:
            return {"erreur": str(e)}
        except HTTPException as e:
            return {"erreur": str(e.detail)}
    appel.__name__, appel.__doc__ = f.__name__, f.__doc__
    return appel


def _nombre(valeur, nom, maxi=100000):
    if valeur in (None, ""):
        return None
    try:
        n = float(re.sub(r"[^\d.,-]", "", str(valeur)).replace(",", "."))
    except ValueError:
        raise _Refus(f"{nom}: a number")
    if not 0 <= n <= maxi:
        raise _Refus(f"{nom}: between 0 and {maxi}")
    return n


def _jour(args, cle, defaut=None):
    """Date dite -> date. Sans valeur : defaut."""
    if args.get(cle) in (None, ""):
        return defaut
    j = navi._date_dite(args[cle])
    if j is None:
        raise _Refus(navi._erreur_date(cle))
    return j


def _heure(valeur, nom):
    """« 9:00 », « 9h », « 9h30 » -> « 09:30 » ; vide -> None."""
    if valeur in (None, ""):
        return None
    m = re.match(r"^\s*(\d{1,2})\s*[:hH]\s*(\d{2})?\s*$", str(valeur))
    if not m or int(m[1]) > 23 or int(m[2] or 0) > 59:
        raise _Refus(f"{nom}: HH:MM")
    return f"{int(m[1]):02d}:{m[2] or '00'}"


def _raison(args):
    return navi._propre(args.get("raison"), 160)


def _liste(brut, cle="nom"):
    """Le modele envoie une liste, un seul objet ou du texte : -> liste de dictionnaires."""
    if isinstance(brut, dict):
        brut = [brut]
    if isinstance(brut, str):
        brut = brut.split(",")
    l = [{cle: x} if isinstance(x, str) else x for x in (brut or []) if isinstance(x, (str, dict))][:LISTE_MAX]
    return [x for x in l if navi._propre(x.get(cle), 120)]


def _court(nom):
    return navi._propre(nom, NOM_CITE)


def _propose(ctx, methode, chemin, corps, quoi, pourquoi="", raison="", apercu=None):
    pid = navi._proposer(ctx, methode, chemin, corps, f"Navi : {quoi}" + (f" ({raison})" if raison else ""), apercu or quoi)
    return {"resultat": f"proposé (n°{pid}), en attente de l'accord de l'utilisateur, PAS encore fait : {quoi}." + (f" {pourquoi}" if pourquoi else "")}


def _pourquoi_exterieur(ctx):
    return f"This reply read outside content ({', '.join(ctx['sources'])}), so the hub asks the user first."


def _ecrire(ctx, domaine, quoi, methode, chemin, corps, fonction, avant=(), nouvelles=None, raison="", apercu=None, proposer=""):
    """Ecrit, ou propose la route equivalente. proposer : pourquoi il faut l'accord de l'utilisateur (vide = non)."""
    if navi_direct.prudent(ctx):
        proposer = proposer or _pourquoi_exterieur(ctx)
    if proposer:
        return _propose(ctx, methode, chemin, corps, quoi, proposer, raison, apercu)
    _, aid = navi_direct.suivre(domaine, quoi, fonction, avant, nouvelles, raison, ctx)
    return {"resultat": f"fait : {quoi}"} if aid else {"resultat": f"nothing changed: already so ({quoi})"}


# ---------------------------------------------------------------------------
# Agenda
# ---------------------------------------------------------------------------
_SUPPRIMER = "Deleting always needs the user's OK."


def _creneau_pris(jour, heure, heure_fin, titre, jour_fin=None, sauf=None):
    b = chevauchements.bornes({"titre": titre, "jour": jour.isoformat(), "heure": heure, "heure_fin": heure_fin,
                               "fin": jour_fin.isoformat() if jour_fin else None})
    return chevauchements.sur_le_creneau(b[0], b[1], sauf) if b else []


def _avec_alerte(res, pris):
    if pris:
        res["chevauchement"] = "tell the user: this slot overlaps " + ", ".join(pris)
    return res


def _dit_quand(jour, heure, heure_fin=None, jour_fin=None):
    return (navi._jour(jour) + (f" à {heure}" if heure else " (journée)") + (f" (fin {heure_fin})" if heure and heure_fin else "")
            + (f" → {navi._jour(jour_fin)}" if jour_fin else ""))


@_outil
def ajouter_evenement(args, ctx):
    titre, raison = navi._propre(args.get("titre"), 200), _raison(args)
    if not titre:
        return {"erreur": "titre obligatoire"}
    jour = _jour(args, "jour")
    if jour is None:
        return {"erreur": navi._erreur_date("jour")}
    heure, heure_fin = _heure(args.get("heure"), "heure"), _heure(args.get("heure_fin"), "heure_fin")
    fin = _jour(args, "jour_fin")
    fin = fin if fin and fin > jour else None
    if heure and not heure_fin and not fin and nutrition.duree_titre(titre):
        heure_fin = (datetime.datetime.combine(jour, datetime.time(*map(int, heure.split(":"))))
                     + datetime.timedelta(minutes=nutrition.duree_titre(titre))).strftime("%H:%M")
    if navi._requete("SELECT 1 FROM evenement WHERE lower(titre)=lower(%s) AND jour=%s AND heure IS NOT DISTINCT FROM %s::time LIMIT 1",
                     (titre, jour, heure)):
        return {"resultat": f"nothing changed: « {titre} » is already in the agenda that day"}
    corps = {"titre": titre, "jour": jour.isoformat()}
    corps.update({k: v for k, v in (("heure", heure), ("heure_fin", heure_fin if heure else None),
                                    ("jour_fin", fin.isoformat() if fin else None),
                                    ("lieu", navi._propre(args.get("lieu"), 200))) if v})
    cid, cnom = navi._calendrier_id(args.get("calendrier"))
    if cid:
        corps["calendrier_id"] = cid
    suspendu = "sport" in navi._sans_accents(cnom or "") and navi_pause.sport_suspendu()
    pris = _creneau_pris(jour, heure, heure_fin, titre, fin)
    if raison and suspendu:
        return {"erreur": "training is suspended by the user: add no session on your own"}
    if raison and pris:
        return {"erreur": "this slot is taken (" + ", ".join(pris) + "): choose a free one, or ask the user"}
    quand = _dit_quand(jour, heure, corps.get("heure_fin"), fin)
    quoi = f"agenda : « {titre} » le {quand}" + (f" ({cnom})" if cnom else "")
    apercu = "\n".join([f"Événement : {titre}", f"Quand : {quand}"] + ([f"Lieu : {corps['lieu']}"] if corps.get("lieu") else [])
                       + [f"Calendrier : {cnom or 'par défaut'}"])
    return _avec_alerte(_ecrire(ctx, "agenda", quoi, "POST", "/api/agenda", corps, lambda: agenda.create_evenement(corps),
                                nouvelles=lambda r: [("evenement", r["id"])], raison=raison, apercu=apercu,
                                proposer="Training is suspended, so the hub asks the user first." if suspendu else ""), pris)


def _trouver_evenement(cherche, jour_actuel):
    """Evenement du hub, a venir, dont le titre contient ces mots."""
    auj = navi._aujourd_hui()
    lignes = navi._requete("""SELECT e.id, e.titre, e.jour, e.heure, e.heure_fin, e.lieu, e.recurrence, e.jour_fin, c.nom
                              FROM evenement e LEFT JOIN calendrier c ON c.id = e.calendrier_id
                              WHERE e.titre ILIKE %s AND (e.jour >= %s OR e.recurrence IS NOT NULL OR e.jour_fin >= %s)
                              ORDER BY e.jour LIMIT 20""",
                           ("%" + cherche.replace("%", "").replace("_", "\\_") + "%", auj - datetime.timedelta(days=1), auj))
    if jour_actuel:
        lignes = [l for l in lignes if l[2] == jour_actuel or (l[7] and l[2] <= jour_actuel <= l[7])]
    if not lignes:
        externe = navi._requete("SELECT x.titre, x.jour, c.nom FROM evenement_externe x JOIN calendrier c ON c.id = x.calendrier_id "
                                "WHERE x.titre ILIKE %s AND x.jour >= %s ORDER BY x.jour LIMIT 3",
                                ("%" + cherche.replace("%", "") + "%", auj))
        if externe:
            raise _Refus(f"« {externe[0][0]} » est dans le calendrier externe « {externe[0][2]} » (lecture seule, "
                         "par lien ICS) : il se modifie dans Outlook, pas dans le hub.")
        raise _Refus(f"aucun événement à venir du hub ne contient « {cherche} »")
    if len(lignes) > 1:
        raise _Refus("plusieurs événements correspondent : " + "; ".join(
            f"« {l[1]} » le {navi._jour(l[2])}" + (f" à {l[3].strftime('%H:%M')}" if l[3] else "") for l in lignes[:6])
            + ". Demande à l'utilisateur lequel (ou passe jour_actuel).")
    if lignes[0][6]:
        raise _Refus(f"« {lignes[0][1]} » est récurrent ({lignes[0][6]}) : le modifier changerait toute la série. "
                     "Pas pris en charge par Navi : l'utilisateur le fait dans l'agenda.")
    return lignes[0]


@_outil
def modifier_evenement(args, ctx):
    """Deplacer ou renommer un evenement du hub ; l'annuler reste une proposition."""
    cherche, raison = navi._propre(args.get("titre"), 120), _raison(args)
    if not cherche:
        return {"erreur": "titre (ou mots du titre) de l'événement à modifier obligatoire"}
    eid, titre, jour, heure, heure_fin, lieu, _, jour_fin, cal = _trouver_evenement(cherche, _jour(args, "jour_actuel"))
    texte = lambda h: h.strftime("%H:%M") if h else None
    avant = f"« {titre} » le {_dit_quand(jour, texte(heure), texte(heure_fin))}"
    if args.get("annuler") in (True, "true", "oui", "yes", 1):
        return _propose(ctx, "DELETE", f"/api/agenda/{eid}", {}, f"annuler {avant}", _SUPPRIMER, raison,
                        f"Annuler (corbeille 30 jours) : {avant}" + (f" · {lieu}" if lieu else "") + f" · {cal or ''}")
    corps, apres = {}, []
    nj = _jour(args, "nouveau_jour")
    if nj:
        corps["jour"] = nj.isoformat(); apres.append(f"le {navi._jour(nj)}")
    if args.get("nouvelle_heure") is not None:
        corps["heure"] = _heure(args["nouvelle_heure"], "nouvelle_heure") or ""
        apres.append(f"à {corps['heure']}" if corps["heure"] else "toute la journée")
    if args.get("nouvelle_heure_fin"):
        corps["heure_fin"] = _heure(args["nouvelle_heure_fin"], "nouvelle_heure_fin"); apres.append(f"fin {corps['heure_fin']}")
    if args.get("nouveau_titre"):
        corps["titre"] = navi._propre(args["nouveau_titre"], 200); apres.append(f"titre « {corps['titre']} »")
    if args.get("nouveau_lieu") is not None:
        corps["lieu"] = navi._propre(args["nouveau_lieu"], 200); apres.append(f"lieu « {corps['lieu'] or '—'} »")
    if not corps:
        return {"erreur": "rien à changer : nouveau_jour, nouvelle_heure, nouvelle_heure_fin, nouveau_titre, nouveau_lieu ou annuler"}
    pris = []
    if {"jour", "heure", "heure_fin"} & set(corps):
        h = corps.get("heure", texte(heure)) or None
        f = corps.get("heure_fin") or (texte(agenda._decaler_fin(heure, heure_fin, datetime.time(*map(int, h.split(":")))))
                                       if h and heure and heure_fin else texte(heure_fin))
        j = nj or jour
        pris = _creneau_pris(j, h, f, corps.get("titre", titre), jour_fin + (j - jour) if jour_fin else None, eid)
    if raison and pris:
        return {"erreur": "this slot is taken (" + ", ".join(pris) + "): choose a free one, or ask the user"}
    quoi = f"agenda : {avant} → " + ", ".join(apres)
    return _avec_alerte(_ecrire(ctx, "agenda", quoi, "PATCH", f"/api/agenda/{eid}", corps, lambda: agenda.modifier_evenement(eid, corps),
                                [("evenement", eid)], raison=raison,
                                apercu=f"Avant : {avant}" + (f" · {lieu}" if lieu else "") + f" ({cal or 'calendrier par défaut'})\nAprès : "
                                       + ", ".join(apres)), pris)


@_outil
def silence_rappels(args, ctx):
    """Aucun rappel d'agenda pendant une periode (conges, voyage)."""
    debut = _jour(args, "debut")
    if debut is None:
        return {"erreur": navi._erreur_date("debut")}
    fin = _jour(args, "fin", debut)
    corps = {"debut": debut.isoformat(), "fin": fin.isoformat(), "motif": navi._propre(args.get("motif"), 80)}
    nom = navi._propre(args.get("calendrier"), 60)
    if nom:
        c = next((c for c in navi._requete("SELECT id, nom FROM calendrier ORDER BY ordre, id")
                  if navi._sans_accents(nom) in navi._sans_accents(c[1])), None)
        if not c:
            return {"erreur": f"no calendar is called « {nom} »; omit 'calendrier' for all of them"}
        corps["calendrier_id"], nom = c
    quoi = f"rappels d'agenda coupés du {navi._jour(debut)} au {navi._jour(fin)}" + (f" ({nom})" if nom else "")
    return _ecrire(ctx, "agenda", quoi, "POST", "/api/agenda/silences/periodes", corps, lambda: silences.silences_ajouter(corps),
                   nouvelles=lambda r: [("calendrier_silence", r["id"])], raison=_raison(args))


# ---------------------------------------------------------------------------
# Courses et frigo
# ---------------------------------------------------------------------------
def _unite(valeur, nom="unite"):
    if valeur in (None, ""):
        return None
    u = navi._sans_accents(str(valeur)).strip().rstrip("s.")
    if u not in UNITES_DITES:
        raise _Refus(f"{nom}: g, kg, mL, L or unité")
    return UNITES_DITES[u]


def _quantite(q, u):
    return f"{q:g}" + (f" {u}" if u and u != "unité" else "")


def _dans_la_liste():
    return navi._requete("SELECT id, nom FROM courses_article WHERE NOT coche ORDER BY id")


@_outil
def ajouter_courses(args, ctx):
    raison = _raison(args)
    deja = {courses._principal(n) for _, n in _dans_la_liste()}
    corps, presents = [], []
    for a in _liste(args.get("articles")):
        nom, q = navi._propre(a["nom"], 120), _nombre(a.get("quantite"), "quantite")
        cle = courses._principal(nom)
        if cle in deja:
            presents.append(nom)
            continue
        deja.add(cle)
        corps.append({"nom": nom, **({"quantite": q, "unite": _unite(a.get("unite")) or "unité"} if q else {})})
    if not corps:
        return {"resultat": "nothing changed: already on the list: " + ", ".join(presents)} if presents else {
            "erreur": "articles : liste de {nom, quantite?, unite?}"}
    dit = [c["nom"] + (f" ({_quantite(c['quantite'], c['unite'])})" if c.get("quantite") else "") for c in corps]
    if navi_direct.prudent(ctx):
        for c, d in zip(corps, dit):
            res = _propose(ctx, "POST", "/api/courses", c, f"ajouter « {d} » à la liste de courses", _pourquoi_exterieur(ctx), raison)
        return res if len(corps) == 1 else {"resultat": f"proposé ({len(corps)} propositions), en attente de l'accord de l'utilisateur, PAS encore "
                                                        f"fait : {', '.join(dit)}. {_pourquoi_exterieur(ctx)}"}
    navi_direct.faire("cuisine", "courses : " + ", ".join(dit), [navi_direct.ajouter("courses_article", c) for c in corps], raison, ctx)
    return {"resultat": "fait : ajouté à la liste de courses : " + ", ".join(dit)
                        + (f" ; already there: {', '.join(presents)}" if presents else "")}


@_outil
def cocher_courses(args, ctx):
    """Cocher ce qui est achete ; retirer un article sans l'acheter reste une proposition."""
    voulus = _liste(args.get("articles"))
    if not voulus:
        return {"erreur": "articles : noms des articles achetés"}
    liste, trouves, absents = _dans_la_liste(), {}, []
    for a in voulus:
        cle = courses._principal(a["nom"])
        l = [x for x in liste if courses._principal(x[1]) == cle] or [x for x in liste if nutrition_notes.contient(x[1], a["nom"])]
        if l:
            trouves.update({l[0][0]: _court(l[0][1])})
        else:
            absents.append(_court(a["nom"]))
    if not trouves:
        return {"erreur": "not on the shopping list: " + ", ".join(absents)}
    noms = ", ".join(trouves.values())
    if args.get("retirer") in (True, "true"):
        for i, n in trouves.items():
            _propose(ctx, "DELETE", f"/api/courses/{i}", {}, f"retirer « {n} » de la liste de courses")
        return {"resultat": f"proposé, en attente de l'accord de l'utilisateur, PAS encore fait : retirer {noms}. {_SUPPRIMER}"}
    if navi_direct.prudent(ctx):
        for i, n in trouves.items():
            _propose(ctx, "PATCH", f"/api/courses/{i}", {"coche": True}, f"cocher « {n} » dans la liste de courses")
        return {"resultat": f"proposé, en attente de l'accord de l'utilisateur, PAS encore fait : cocher {noms}. {_pourquoi_exterieur(ctx)}"}
    maintenant = datetime.datetime.now(navi.FUSEAU)
    navi_direct.faire("cuisine", f"courses, acheté : {noms}",
                      [navi_direct.modifier("courses_article", i, {"coche": True, "coche_le": maintenant}) for i in trouves], _raison(args), ctx)
    return {"resultat": f"fait : coché {noms}" + (f" ; not on the list: {', '.join(absents)}" if absents else "")}


def _au_frigo(nom):
    """Produit du frigo dont on parle -> (id, nom, quantite, unite, poids d'une unite), le plus presse d'abord ; None si absent."""
    l = navi._requete("SELECT id, nom, quantite, unite, poids_unite_g FROM stock ORDER BY date_peremption NULLS LAST, id")
    exacts = [x for x in l if courses._principal(x[1]) == courses._principal(nom)]
    if exacts:
        return exacts[0]
    proches = [x for x in l if nutrition_notes.contient(x[1], nom)]
    if len({courses._principal(x[1]) for x in proches}) > 1:
        raise _Refus("several products match: " + ", ".join(sorted({_court(x[1]) for x in proches})[:8]) + ". Pass the full name.")
    return proches[0] if proches else None


def _valeurs(nom):
    """Valeurs pour 100 g (frigo, sinon CIQUAL), ou None."""
    with connexion() as conn, conn.cursor() as cur:
        return menu._valeurs(cur, nom)


@_outil
def modifier_frigo(args, ctx):
    nom, raison = navi._propre(args.get("produit"), 120), _raison(args)
    if not nom:
        return {"erreur": "produit obligatoire"}
    q, u = _nombre(args.get("quantite"), "quantite"), _unite(args.get("unite"))
    peremption = _jour(args, "peremption")
    action = navi._sans_accents(str(args.get("action") or "ajouter")).strip()
    if action in ("ajouter", "add"):
        if not q:
            return {"erreur": "quantite obligatoire pour ajouter un produit (ex. 500 g, 6 unité). Ask l'utilisateur."}
        v = _valeurs(nom) or {}
        corps = {"nom": nom, "quantite": q, "unite": u or "unité", "date_peremption": peremption.isoformat() if peremption else None,
                 **{k: v.get(k) for k in ("kcal", "proteines", "glucides", "lipides")}}
        quoi = f"frigo : + {nom}, {_quantite(q, corps['unite'])}" + (f", à finir avant le {navi._jour(peremption)}" if peremption else "")
        return _ecrire(ctx, "cuisine", quoi, "POST", "/api/stock", corps, lambda: cuisine.create_stock(corps),
                       nouvelles=lambda r: [("stock", r["id"])], raison=raison)
    p = _au_frigo(nom)
    if not p:
        return {"erreur": f"« {nom} » is not in the fridge"}
    sid, pnom, pq, pu, _ = p
    etat = f"« {_court(pnom)} » ({_quantite(float(pq or 0), pu)})"
    if action in ("jeter", "terminer", "finir", "remove", "delete", "finished", "throw") or q == 0:
        return _propose(ctx, "DELETE", f"/api/stock/{sid}", {}, f"retirer du frigo {etat}", _SUPPRIMER, raison)
    corps, dits = {}, []
    if q:
        corps["quantite"] = q; dits.append(f"il en reste {_quantite(q, u or pu)}")
        if u and u != pu:
            corps["unite"] = u
    if peremption:
        corps["date_peremption"] = peremption.isoformat(); dits.append(f"à finir avant le {navi._jour(peremption)}")
    if not corps:
        return {"erreur": "nothing to change: quantite (what is left) or peremption"}
    return _ecrire(ctx, "cuisine", f"frigo : {etat} → " + ", ".join(dits), "PATCH", f"/api/stock/{sid}", corps,
                   lambda: cuisine.update_stock(sid, corps), [("stock", sid)], raison=raison)


# ---------------------------------------------------------------------------
# Repas, eau, recettes, menu
# ---------------------------------------------------------------------------
def _recette(nom):
    """Recette de ce nom -> dictionnaire de menu._recettes, ou None."""
    with connexion() as conn, conn.cursor() as cur:
        l = menu._recettes(cur, nutrition_notes.lire()).values()
    exactes = [r for r in l if nutrition_notes._mots(r["nom"]) == nutrition_notes._mots(nom)]
    return exactes[0] if exactes else None


def _noter_un_repas(a, jour, ctx):
    nom = navi._propre(a["nom"], 120)
    g, q, portions = (_nombre(a.get(k), k, 20000) for k in ("grammes", "quantite", "portions"))
    quand = "" if jour == navi._aujourd_hui() else f" ({navi._jour(jour)})"
    r = None if g else _recette(nom)
    if r and r["ingredients"]:
        p = portions or q or 1
        cles = {i["cle"] for i in r["ingredients"]}
        lots = [("stock", i) for i, n in navi._requete("SELECT id, nom FROM stock ORDER BY id") if courses._principal(n) in cles]
        corps = {"portions_cuisinees": p, "portions_mangees": p, "jour": jour.isoformat()}
        return _ecrire(ctx, "cuisine", f"repas : {r['nom']}, {p:g} portion(s), {round(r['kcal'] * p)} kcal{quand}", "POST",
                       f"/api/recettes/{r['id']}/cuisinee", corps, lambda: cuisine_auto.recette_cuisinee(r["id"], None, corps), lots,
                       lambda res: [("journal_alim", res["journal"]["id"])] if res["journal"] else [])
    p = _au_frigo(nom)
    if p:
        sid, pnom, _, pu, poids = p
        if not g and q and pu in courses.EN_GRAMMES:           # « 2 » d'un produit pese : on ne devine pas le poids
            raise _Refus(f"« {nom} »: how many grams? Ask the user.")
        if not g and not q:
            raise _Refus(f"« {nom} »: how much did he eat? Ask the user (grams, or a number of units).")
        if not g and not poids:
            raise _Refus(f"« {nom} »: the weight of one unit is unknown. Ask the user how many grams.")
        corps = {**({"grammes": g} if g else {"quantite": q}), "jour": jour.isoformat()}
        return _ecrire(ctx, "cuisine", f"repas : {_court(pnom)}, {f'{g:g} g' if g else f'{q:g}'}, pris au frigo{quand}", "POST",
                       f"/api/stock/{sid}/manger", corps, lambda: cuisine.manger_stock(sid, None, corps), [("stock", sid)],
                       lambda res: [("journal_alim", res["journal_id"])])
    if not g:
        raise _Refus(f"« {nom} » is neither a recipe nor in the fridge: grammes is needed. Ask the user.")
    v = _valeurs(nom)
    val = {k: round(v[k] * g / 100, 1) if v and v[k] is not None else None for k in ("kcal", "proteines", "glucides", "lipides")}
    corps = {"nom": nom, "detail": f"{g:g} g" + (f" · {v['nom']}" if v else ""), "jour": jour.isoformat(), **val}
    res = _ecrire(ctx, "cuisine", f"repas : {nom}, {g:g} g" + (f", {round(val['kcal'])} kcal" if v else ", valeurs inconnues") + quand,
                  "POST", "/api/journal", corps, lambda: cuisine.add_journal(corps), nouvelles=lambda r: [("journal_alim", r["id"])])
    if not v:
        res["a_savoir"] = "no nutrition values found: logged without calories. Tell the user."
    return res


@_outil
def noter_repas(args, ctx):
    """Ce que l'utilisateur dit avoir mange : une recette, un produit du frigo, ou un aliment pese (table CIQUAL)."""
    aliments = _liste(args.get("aliments"))
    if not aliments:
        return {"erreur": "aliments : liste de {nom, grammes ou quantite ou portions}"}
    jour = _jour(args, "jour", navi._aujourd_hui())
    if jour > navi._aujourd_hui():
        return {"erreur": "this day is not past: only what he already ate"}
    res = []
    for a in aliments:                       # chacun a part : une erreur n'empeche pas les autres
        try:
            res.append(_noter_un_repas(a, jour, ctx))
        except _Refus as e:
            res.append({"erreur": str(e)})
        except HTTPException as e:
            res.append({"erreur": str(e.detail)})
    if len(res) == 1:
        return res[0]
    bons, rates = [r for r in res if "resultat" in r], [r["erreur"] for r in res if "erreur" in r]
    if not bons:
        return {"erreur": " ; ".join(rates)}
    out = {"resultat": " ; ".join(r["resultat"] for r in bons)}
    if rates:
        out["pas_note"] = rates
    return out


@_outil
def noter_eau(args, ctx):
    n = int(_nombre(args.get("verres"), "verres", 5) or 1)
    jour = datetime.date.today()
    corps = {"delta": n}
    return _ecrire(ctx, "cuisine", f"eau : + {n} verre{'s' if n > 1 else ''} le {navi._jour(jour)}", "POST", "/api/eau", corps,
                   lambda: rappels.eau_ajouter(corps), [("eau_jour", jour)])


@_outil
def creer_recette(args, ctx):
    """Nouvelle recette : le hub cherche lui-meme les valeurs de chaque ingredient."""
    nom = navi._propre(args.get("nom"), 120)
    if not nom:
        return {"erreur": "nom obligatoire"}
    if _recette(nom):
        return {"erreur": f"a recipe called « {nom} » already exists: the user edits it in Cuisine > Recettes"}
    refuses = nutrition_notes.aliments(nutrition_notes.lire()["refuse"])
    ingredients, inconnus = [], []
    for i in _liste(args.get("ingredients")):
        inom, g = navi._propre(i["nom"], 120), _nombre(i.get("grammes"), "grammes", 20000)
        if not g:
            return {"erreur": f"« {inom} »: grammes is needed for each ingredient (grams, never units)"}
        refus = next((x for x in refuses if nutrition_notes.contient(inom, x)), None)
        if refus:
            return {"erreur": f"The user does not eat « {refus} » (his nutrition note): choose another ingredient"}
        v = _valeurs(inom)
        if not v:
            inconnus.append(inom)
        ingredients.append({"nom": inom, "grammes": g, **{k: (v or {}).get(k) for k in ("kcal", "proteines", "glucides", "lipides")}})
    if not ingredients:
        return {"erreur": "ingredients : liste de {nom, grammes}"}
    portions = int(_nombre(args.get("portions"), "portions", 20) or 1)
    corps = {"nom": nom, "portions": portions, "ingredients": ingredients, "preparation": str(args.get("preparation") or "")[:4000]}
    kcal = round(sum((i["kcal"] or 0) * i["grammes"] / 100 for i in ingredients) / portions)
    quoi = f"recette : {nom}, {portions} portion(s), {len(ingredients)} ingrédient(s), {kcal} kcal par portion"
    res = _ecrire(ctx, "cuisine", quoi, "POST", "/api/recettes", corps, lambda: cuisine.create_recette(corps),
                  nouvelles=lambda r: [("recette", r["id"])] + [("recette_ingredient", i) for (i,) in navi._requete(
                      "SELECT id FROM recette_ingredient WHERE recette_id=%s ORDER BY id", (r["id"],))],
                  raison=_raison(args), apercu="\n".join([quoi] + [f"- {i['nom']} : {i['grammes']:g} g" for i in ingredients]))
    if inconnus:
        res["a_savoir"] = "no nutrition values found for: " + ", ".join(inconnus) + ". The calories are too low. Tell the user."
    return res


@_outil
def changer_menu(args, ctx):
    r = menu.lire_changement(args)
    if "erreur" in r:
        return r
    corps, quoi = r["corps"], r["quoi"]
    cle = (corps["jour"], corps["repas"])
    ligne = lambda: [("menu_repas", i) for (i,) in navi._requete("SELECT id FROM menu_repas WHERE jour=%s AND repas=%s", cle)]
    avant = ligne()
    return _ecrire(ctx, "cuisine", f"menu : {quoi}", "PUT", "/api/menu/repas", corps, lambda: menu.menu_changer(corps), avant,
                   lambda _: [] if avant else ligne(), _raison(args))


# ---------------------------------------------------------------------------
# Sport
# ---------------------------------------------------------------------------
@_outil
def objectif_sport(args, ctx):
    """Course, test ou voyage a preparer : ajoute, ou corrige celui du meme nom."""
    nom = navi._propre(args.get("nom"), 120)
    if not nom:
        return {"erreur": "nom obligatoire"}
    corps = {"nom": nom}
    for cle in ("jour", "jour_fin", "prepa_debut"):
        j = _jour(args, cle)
        if j:
            corps[cle] = j.isoformat()
    corps.update({k: navi._propre(args[k], 300) for k in ("lieu", "details") if args.get(k)})
    if args.get("type"):
        corps["type"] = next((k for k, v in objectifs.TYPES.items()
                              if navi._sans_accents(str(args["type"])).strip() in (k, navi._sans_accents(v))), args["type"])
    if isinstance(args.get("principal"), bool):
        corps["principal"] = args["principal"]
    actuel = navi._requete("SELECT id, nom FROM objectif_sport WHERE lower(nom)=lower(%s) ORDER BY jour DESC LIMIT 1", (nom,))
    dits = ", ".join(f"{k} {v}" for k, v in corps.items() if k != "nom")
    if actuel:
        return _ecrire(ctx, "sport", f"objectif « {nom} » : {dits}", "PATCH", f"/api/objectifs/{actuel[0][0]}", corps,
                       lambda: objectifs.objectifs_modifier(actuel[0][0], corps), [("objectif_sport", actuel[0][0])])
    if "jour" not in corps:
        return {"erreur": f"no goal is called « {nom} » yet: jour is needed to add it. Ask the user the date."}
    return _ecrire(ctx, "sport", f"nouvel objectif « {nom} » : {dits}", "POST", "/api/objectifs", corps,
                   lambda: objectifs.objectifs_ajouter(corps), nouvelles=lambda r: [("objectif_sport", r["id"])])


SEMAINES_DITES = {"easy": "allegee", "deload": "allegee", "light": "allegee", "rest": "repos", "off": "repos", "taper": "affutage",
                  "normal": "travail", "work": "travail", "training": "travail"}


@_outil
def type_semaine(args, ctx):
    jour = _jour(args, "semaine", navi._aujourd_hui())
    lundi = jour - datetime.timedelta(days=jour.weekday())
    t = navi._sans_accents(str(args.get("type") or "")).strip()
    t = SEMAINES_DITES.get(t, t)
    if t not in objectifs.TYPES_SEMAINE:
        return {"erreur": "type: travail, allegee, affutage or repos"}
    corps = {"type": t}
    return _ecrire(ctx, "sport", f"semaine du {navi._jour(lundi)} : {objectifs.TYPES_SEMAINE[t].lower()}", "PUT",
                   f"/api/objectifs/semaines/{lundi.isoformat()}", corps, lambda: objectifs.objectifs_semaine(lundi, corps),
                   [("semaine_sport", lundi)], raison=_raison(args))


# ---------------------------------------------------------------------------
# Definitions pour le modele
# ---------------------------------------------------------------------------
_S = lambda d="": {"type": "string", **({"description": d} if d else {})}
_N = lambda d="": {"type": "number", **({"description": d} if d else {})}
_JOUR = "YYYY-MM-DD, or 'today', 'tomorrow', 'yesterday', a weekday name"
_POURQUOI = {"raison": _S("ONLY if the idea is yours and not the user's: why, in a few French words")}


def _def(nom, description, proprietes, requis=()):
    return navi._outil(nom, "WRITE (direct, the user can undo): " + description, proprietes, requis)


def _articles(description, *plus):
    return {"type": "array", "description": description, "items": {"type": "object", "properties": {
        "nom": _S("Name in French"), **dict(plus)}, "required": ["nom"]}}


OUTILS = [
    _def("ajouter_evenement", "add an agenda event. The hub itself checks what is already on that slot: do not read the agenda first.",
         {"titre": _S("Short title; for a training session: Swim, Bike or Run"), "jour": _S(_JOUR),
          "heure": _S("HH:MM, omit for an all-day event"), "heure_fin": _S("End HH:MM, if known"), "lieu": _S(),
          "jour_fin": _S("Last day, for several days"), "calendrier": _S("Perso, Travail, Sport, Santé or Famille & amis"), **_POURQUOI},
         ["titre", "jour"]),
    _def("modifier_evenement", "move, rename or cancel an EXISTING event of the hub agenda (cancelling becomes a proposal). The hub finds "
         "the event from words of its title; give only the changed fields. The length is kept when the time changes.",
         {"titre": _S("Words of the current title"), "jour_actuel": _S("Current date, if several events match"),
          "nouveau_jour": _S(_JOUR), "nouvelle_heure": _S("New start HH:MM ('' = all day)"), "nouvelle_heure_fin": _S("New end HH:MM"),
          "nouveau_titre": _S(), "nouveau_lieu": _S(), "annuler": {"type": "boolean", "description": "true to cancel the event"},
          **_POURQUOI}, ["titre"]),
    _def("silence_rappels", "no agenda reminder between two dates (holidays, trip). The events stay.",
         {"debut": _S(_JOUR), "fin": _S("Last day"), "calendrier": _S("Only this calendar; omit for all"), "motif": _S("In French")}, ["debut"]),
    _def("ajouter_courses", "add items to the shopping list.",
         {"articles": _articles("Items to buy", ("quantite", _N()), ("unite", _S("g, kg, mL, L or unité"))), **_POURQUOI}, ["articles"]),
    _def("cocher_courses", "tick items the user says he bought.",
         {"articles": _articles("Items bought"), "retirer": {"type": "boolean", "description": "true: remove without buying (proposal)"}},
         ["articles"]),
    _def("modifier_frigo", "add a product the user says he has, or correct what is left or its expiry date. Never for something he ate (noter_repas).",
         {"produit": _S("Name in French"), "action": _S("ajouter (default), corriger, or jeter (proposal)"),
          "quantite": _N("Quantity added, or what is left"), "unite": _S("g, kg, mL, L or unité"), "peremption": _S("Expiry date YYYY-MM-DD")},
         ["produit"]),
    _def("noter_repas", "log what the user says he ATE. The hub finds the recipe, the fridge product or the food table by itself, takes it out of "
         "the fridge and computes the calories. Only quantities he gave: if one is missing, ask him.",
         {"aliments": _articles("What he ate", ("grammes", _N()), ("quantite", _N("Number of units (2 eggs)")),
                                ("portions", _N("For one of his recipes"))), "jour": _S(_JOUR + " (default today)")}, ["aliments"]),
    _def("noter_eau", "log glasses of water the user drank today.", {"verres": {"type": "integer", "description": "1 to 5 (default 1)"}}),
    _def("creer_recette", "create a recipe; the hub computes its calories.",
         {"nom": _S("In French"), "portions": {"type": "integer"}, "ingredients": _articles("All of them", ("grammes", _N("Total for the recipe"))),
          "preparation": _S("Steps, in French"), **_POURQUOI}, ["nom", "ingredients"]),
    _def("changer_menu", "another dish for ONE planned meal.",
         {"jour": _S(_JOUR), "repas": _S("breakfast, lunch, snack or dinner"),
          "recette": _S("Exact name of one of his recipes, or a free meal ('Restaurant')"),
          "libre": {"type": "boolean", "description": "true for a free meal without recipe"}, **_POURQUOI}, ["jour", "repas", "recette"]),
    _def("objectif_sport", "add or correct a race, test or trip the user prepares for.",
         {"nom": _S(), "jour": _S(_JOUR), "type": _S("competition, test, voyage or autre"), "jour_fin": _S(), "lieu": _S(),
          "details": _S("In French"), "principal": {"type": "boolean", "description": "true: his main goal"},
          "prepa_debut": _S("First day of the preparation")}, ["nom"]),
    _def("type_semaine", "set the kind of one training week.",
         {"type": _S("travail, allegee (easy), affutage (taper) or repos (rest)"), "semaine": _S("Any day of that week (default: this week)"),
          **_POURQUOI}, ["type"]),
]
ECRIVAINS = {f.__name__: f for f in (ajouter_evenement, modifier_evenement, silence_rappels, ajouter_courses, cocher_courses, modifier_frigo,
                                     noter_repas, noter_eau, creer_recette, changer_menu, objectif_sport, type_semaine)}
LIBELLES = {"ajouter_evenement": "Agenda : ajout", "modifier_evenement": "Agenda : modification", "silence_rappels": "Rappels coupés",
            "ajouter_courses": "Courses", "cocher_courses": "Courses achetées", "modifier_frigo": "Frigo", "noter_repas": "Repas",
            "noter_eau": "Eau", "creer_recette": "Nouvelle recette", "changer_menu": "Menu", "objectif_sport": "Objectif sportif",
            "type_semaine": "Type de semaine"}
navi.declarer_outils(OUTILS, ECRIVAINS, LIBELLES)
