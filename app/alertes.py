"""alertes.py — Alertes du hub, et depart de toutes les notifications.

Toutes les 30 minutes (et a la demande), le hub verifie une liste de
conditions. Chacune a une cle stable :
  - condition nouvelle   -> alerte creee (et notifiee si elle est importante) ;
  - condition toujours la -> l'alerte reste, sans nouvelle notification ;
  - condition disparue   -> l'alerte est marquee resolue.

Niveaux : info (affichee seulement), attention et urgent (affichees + notifiees).

Conditions verifiees
  - Frigo : produit perime (urgent), perime aujourd'hui ou demain (attention),
    dans 2 ou 3 jours (info).
  - Montre : synchronisation en retard de plus de 12 h alors que la montre est connectee.
  - Sport : materiel ou piece a remplacer (attention), bientot use (info), entretien du (attention, lot 32).
  - Sport : charge des 7 derniers jours trop au-dessus de l'habitude, seuil abaisse quand le ressenti
    est moins bon (attention, une fois par semaine au plus, lot 61, charge.py).
  - Maison : garantie d'un objet qui se termine dans 30 jours (attention, lot 32).
  - Finance : budget d'une categorie a 80 % puis depasse, abonnement a renouveler (attention, lot 33).
  - Compteurs : pas de releve depuis plus de 45 jours (info).
  - IA : propositions d'ecriture en attente de validation (attention).
  - Obsidian : conflit de synchronisation Syncthing sur une note (attention).
  - Reseau (lots 31 et 52) : appareil inconnu arrive sur le reseau (urgent si l'utilisateur n'est pas
    chez lui, attention sinon), jusqu'a son depart ou jusqu'a ce qu'il recoive une fiche (presence.py).
  - TrueNAS (lot 31) : pool ZFS pas en bon etat (urgent), erreurs disque ou disque a
    55 degres et plus (attention), etat illisible (info) (truenas.py).
  - Nom de domaine : expiration dans 60 jours (attention), puis 30 et moins (urgent) (domaine.py, lot 92).
  - Sauvegarde : derniere tentative en echec, ou aucune sauvegarde reussie
    depuis plus de 26 h (urgent). Le script de sauvegarde (sur le serveur, en root)
    ecrit son etat dans ETAT_SAUVEGARDE (.env), monte en lecture seule ici.

Notifications (lot 58) : gardees par le hub et envoyees a l'appli du telephone (notifications.py).
C'est le seul chemin depuis le lot 68, qui a retire le serveur ntfy : rien ne passe par un autre serveur.
"""
import datetime
import json
import os
import threading
import time

from fastapi import APIRouter, HTTPException

from db import connexion
import acces
import notifications

router = APIRouter()

NIVEAUX = ("info", "attention", "urgent")
NIVEAUX_NOTIFIES = ("attention", "urgent")
MONTRE_RETARD_H = 12
SAUVEGARDE_RETARD_H = 26          # une sauvegarde par nuit : 26 h laisse une marge
SAUVEGARDE_BLOQUEE_H = 4          # « en cours » depuis plus longtemps = interrompue
SAUVEGARDE_DIR = os.environ.get("SAUVEGARDE_ETAT_DIR", "/app/etat-sauvegarde")
COMPTEUR_RETARD_J = 45
INTERVALLE_S = 30 * 60


# ---------------------------------------------------------------------------
# Envoi des notifications a l'appli du telephone (notifications.py)
# ---------------------------------------------------------------------------
PRIORITES = {"discret": 2, "info": 2, "normal": 3, "attention": 4, "urgent": 5}


def notifier(titre, message, niveau="attention", tags=None, sujet=None):
    """Envoie une notification au telephone. Renvoie (ok, explication). Ne leve jamais d'exception.
    ok : gardee pour l'appli, qui la recevra, meme plus tard.
    sujet : « hub » par defaut (alertes), ou celui des rappels du quotidien (« rappels »)."""
    if notifications.garder(titre, message, PRIORITES.get(niveau, 3), tags, sujet or "hub"):
        return True, "gardée pour l'appli"
    return False, "aucun téléphone relié, ou base injoignable"


def envoi_possible():
    """Vrai si une notification a une chance d'arriver : au moins un telephone est relie au hub."""
    return notifications.telephone_relie()


# ---------------------------------------------------------------------------
# Etat des sauvegardes (fichiers ecrits par sauvegarder.sh)
# ---------------------------------------------------------------------------
def _lire_json(nom):
    try:
        with open(os.path.join(SAUVEGARDE_DIR, nom), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _date(v):
    try:
        d = datetime.datetime.fromisoformat(str(v))
        return d if d.tzinfo else d.astimezone()
    except (TypeError, ValueError):
        return None


def etat_sauvegarde():
    """{suivi, derniere_reussie, derniere_tentative, statut, age_h, probleme}.
    suivi=False : le dossier d'etat n'est pas monte ou aucune sauvegarde n'a encore tourne."""
    reussie = _lire_json("derniere-reussie.json")
    tentative = _lire_json("derniere-tentative.json")
    if not reussie and not tentative:
        return {"suivi": False, "probleme": None}
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    fin_ok = _date((reussie or {}).get("fin"))
    age_h = round((maintenant - fin_ok).total_seconds() / 3600, 1) if fin_ok else None
    statut = (tentative or {}).get("statut")
    probleme = None
    en_cours_min = None
    if statut == "en_cours":
        debut = _date((tentative or {}).get("debut"))
        if debut:
            en_cours_min = max(0, int((maintenant - debut).total_seconds() // 60))
    if statut == "echec":
        probleme = "La dernière sauvegarde a échoué" + (f" : {tentative.get('message')}" if tentative.get("message") else ".")
    elif statut == "en_cours":
        debut = _date(tentative.get("debut"))
        if debut and maintenant - debut > datetime.timedelta(hours=SAUVEGARDE_BLOQUEE_H):
            probleme = "La dernière sauvegarde s'est interrompue (toujours « en cours » après 4 h)."
            en_cours_min = None
    # Une sauvegarde en cours depuis moins de 4 h : on attend son resultat avant de juger.
    if not probleme and en_cours_min is None and (age_h is None or age_h > SAUVEGARDE_RETARD_H):
        probleme = ("Aucune sauvegarde réussie enregistrée." if age_h is None
                    else f"Aucune sauvegarde réussie depuis {age_h:.0f} h.")
    return {"suivi": True, "derniere_reussie": reussie, "derniere_tentative": tentative,
            "statut": statut, "age_h": age_h, "probleme": probleme, "en_cours_min": en_cours_min}


# ---------------------------------------------------------------------------
# Conditions
# ---------------------------------------------------------------------------
def _conditions():
    """Liste des alertes qui devraient etre actives maintenant : dicts
    {cle, niveau, module, titre, detail}."""
    out = []
    auj = datetime.date.today()
    with connexion() as conn, conn.cursor() as cur:
        # --- Frigo : peremptions ---
        cur.execute("SELECT id, nom, date_peremption FROM stock "
                    "WHERE date_peremption IS NOT NULL AND date_peremption <= %s",
                    (auj + datetime.timedelta(days=3),))
        for sid, nom, d in cur.fetchall():
            j = (d - auj).days
            if j < 0:
                niv, txt = "urgent", f"périmé depuis {-j} jour{'s' if j < -1 else ''}"
            elif j == 0:
                niv, txt = "attention", "périme aujourd'hui"
            elif j == 1:
                niv, txt = "attention", "périme demain"
            else:
                niv, txt = "info", f"périme dans {j} jours"
            out.append({"cle": f"frigo:peremption:{sid}:{d.isoformat()}:{niv}", "niveau": niv,
                        "module": "frigo", "titre": f"{nom} : {txt}",
                        "detail": f"Date de péremption : {d.strftime('%d/%m/%Y')}"})

        # --- Montre : synchronisation en retard ---
        cur.execute("SELECT access_token, derniere_synchro, derniere_erreur, updated_at FROM montre_compte WHERE id=1")
        r = cur.fetchone()
        if r and r[0]:
            if (r[1] or r[3]) < datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=MONTRE_RETARD_H):
                quand = r[1].astimezone().strftime("%d/%m %H:%M") if r[1] else "jamais"
                out.append({"cle": "montre:synchro-retard", "niveau": "attention", "module": "montre",
                            "titre": "Synchronisation de la montre en retard",
                            "detail": f"Dernière synchro réussie : {quand}. " + (f"Raison : {r[2]}." if r[2] else "Vérifie l'accès Internet du serveur ou les journaux.")})

        # --- Sport : usure du materiel et de ses pieces, entretiens dus (lot 32) ---
        cur.execute("SELECT to_regclass('sport_entretien')")
        if cur.fetchone()[0]:
            import sport_fit
            for m in sport_fit._liste_materiel(cur, actifs_seulement=True):
                nom = f"{m['nom']} ({m['parent_nom']})" if m["piece"] else m["nom"]
                if m["etat"] == "a_changer":
                    out.append({"cle": f"sport:materiel:{m['id']}:a_changer", "niveau": "attention", "module": "sport",
                                "titre": f"{nom} : usure atteinte",
                                "detail": f"{m['km_total']:.0f} km pour une alerte à {m['alerte_km']:.0f} km : "
                                          "pense à le remplacer."})
                elif m["etat"] == "bientot":
                    out.append({"cle": f"sport:materiel:{m['id']}:bientot", "niveau": "info", "module": "sport",
                                "titre": f"{nom} : bientôt en fin de vie",
                                "detail": f"{m['km_total']:.0f} km sur {m['alerte_km']:.0f} km."})
                for e in m["entretiens"]:
                    if e["etat"] == "du":
                        # Cle liee a la derniere fois : chaque echeance est notifiee une fois.
                        out.append({"cle": f"sport:entretien:{e['id']}:{e['fait_le']}", "niveau": "attention",
                                    "module": "sport", "titre": f"Entretien à faire : {e['nom']} ({nom})",
                                    "detail": f"{e['km_depuis']:g} km et {e['jours_depuis']} jour(s) depuis la dernière "
                                              "fois. Bouton « Fait » dans Sport › Matériel."})

        # --- Maison : fin de garantie d'un objet dans 30 jours ou moins (lot 32) ---
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='objet' AND column_name='garantie_mois'")
        if cur.fetchone():
            import objets
            for g in objets.garanties_a_signaler(cur):
                out.append({"cle": f"objets:garantie:{g['id']}:{g['fin'].isoformat()}", "niveau": "attention",
                            "module": "objets", "titre": f"Garantie bientôt finie : {g['nom']}",
                            "detail": f"Fin de la garantie le {g['fin'].strftime('%d/%m/%Y')} : c'est le moment de "
                                      "signaler un défaut au vendeur. La facture est dans Maison › Objets de valeur."})

        # --- Finance (lot 33) : budgets a 80 % / depasses, abonnements a renouveler ---
        cur.execute("SELECT to_regclass('finance_abonnement')")
        if cur.fetchone()[0]:
            import finance_suivi
            for a in finance_suivi.alertes(cur, auj):
                out.append(dict(a, module="finance"))

        # --- IA : propositions en attente de validation ---
        cur.execute("SELECT to_regclass('proposition')")
        if cur.fetchone()[0]:
            cur.execute("SELECT count(*), string_agg(DISTINCT jeton_nom, ', '), max(id) FROM proposition "
                        "WHERE statut='en_attente'")
            n, noms, dernier = cur.fetchone()
            if n:
                # Cle liee a la derniere proposition : chaque nouvelle proposition est notifiee.
                out.append({"cle": f"ia:propositions:{dernier}", "niveau": "attention", "module": "ia",
                            "titre": f"{n} proposition{'s' if n > 1 else ''} à valider ({noms})",
                            "detail": "Ouvre Navi, page Propositions, pour accepter ou refuser."})

        # --- Compteurs : releve oublie ---
        cur.execute("SELECT t.type, t.libelle, max(r.date_releve) FROM compteur_tarif t "
                    "JOIN compteur_releve r ON r.type = t.type GROUP BY t.type, t.libelle")
        for typ, lib, der in cur.fetchall():
            if der and (auj - der).days > COMPTEUR_RETARD_J:
                out.append({"cle": f"compteurs:releve:{typ}", "niveau": "info", "module": "compteurs",
                            "titre": f"Relevé {lib.lower()} à faire",
                            "detail": f"Dernier relevé le {der.strftime('%d/%m/%Y')} ({(auj - der).days} jours)."})
    # --- Notes Obsidian : conflit de synchronisation (note modifiee des deux cotes) ---
    try:
        import obsidian
        for c in obsidian.conflits():
            out.append({"cle": f"obsidian:conflit:{c}", "niveau": "attention", "module": "notes",
                        "titre": f"Conflit de synchronisation : « {obsidian._titre(obsidian._original_de(c))} »",
                        "detail": "La note a été modifiée en même temps dans Obsidian et ailleurs. "
                                  "Ouvre Notes, Notes Obsidian : l'autre version est à côté de la note, avec "
                                  "« sync-conflict » dans son nom. Garde la bonne et supprime l'autre."})
    except Exception as ex:
        print("Alertes : conflits Obsidian illisibles :", ex)
    # --- Reseau : appareil inconnu arrive (lot 31) ---
    try:
        import presence
        out.extend(presence.conditions_alertes())
    except Exception as ex:
        print("Alertes : presence reseau illisible :", ex)
    # --- Agenda : deux evenements sur le meme creneau (lot 72) ---
    try:
        import chevauchements
        out.extend(chevauchements.conditions_alertes())
    except Exception as ex:
        print("Alertes : chevauchements de l'agenda illisibles :", ex)
    # --- Sport : charge qui monte trop vite, ressenti compris (lot 61) ---
    try:
        import charge
        out.extend(charge.conditions_alertes())
    except Exception as ex:
        print("Alertes : charge d'entrainement illisible :", ex)
    # --- TrueNAS : pool ZFS et disques (lot 31, si la cle en lecture seule est installee) ---
    try:
        import truenas
        out.extend(truenas.conditions_alertes())
    except Exception as ex:
        print("Alertes : etat TrueNAS illisible :", ex)
    # --- Nom de domaine bientot expire (lot 92) ---
    try:
        import domaine
        out.extend(domaine.conditions_alertes())
    except Exception as ex:
        print("Alertes : expiration du nom de domaine illisible :", ex)
    # --- Sauvegarde (hors base : fichiers d'etat) ---
    try:
        e = etat_sauvegarde()
        if e["suivi"] and e["probleme"]:
            tent = e.get("derniere_tentative") or {}
            # Cle liee a la tentative : un nouvel echec, une nuit plus tard, est notifie a nouveau.
            out.append({"cle": f"sauvegarde:{tent.get('debut') or 'aucune'}:{tent.get('statut')}", "niveau": "urgent",
                        "module": "sauvegarde", "titre": "Sauvegarde du hub : à vérifier",
                        "detail": e["probleme"] + " Le détail est dans journal.log, à côté des archives."})
    except Exception as ex:
        print("Alertes : etat des sauvegardes illisible :", ex)
    return out


# ---------------------------------------------------------------------------
# Verification : creation / resolution / notification
# ---------------------------------------------------------------------------
_verrou = threading.Lock()


def verifier():
    """Met les alertes a jour. Renvoie le nombre d'alertes creees et resolues."""
    with _verrou:
        voulues = {a["cle"]: a for a in _conditions()}
        nouvelles = []
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, cle FROM alerte WHERE resolue_le IS NULL")
            actives = {cle: aid for aid, cle in cur.fetchall()}
            # Resolues : conditions disparues
            resolues = [aid for cle, aid in actives.items() if cle not in voulues]
            if resolues:
                cur.execute("UPDATE alerte SET resolue_le = now() WHERE id = ANY(%s)", (resolues,))
            for cle, a in voulues.items():
                if cle in actives:
                    cur.execute("UPDATE alerte SET titre=%s, detail=%s, maj_le=now() WHERE id=%s",
                                (a["titre"], a["detail"], actives[cle]))
                else:
                    cur.execute("INSERT INTO alerte (cle, niveau, module, titre, detail) "
                                "VALUES (%s,%s,%s,%s,%s) RETURNING id",
                                (cle, a["niveau"], a["module"], a["titre"], a["detail"]))
                    nouvelles.append((cur.fetchone()[0], a))
            conn.commit()
        # Notifications : hors transaction, chacune est enregistree a part
        for aid, a in nouvelles:
            if a["niveau"] not in NIVEAUX_NOTIFIES:
                continue
            ok, info = notifier(a["titre"], a["detail"], a["niveau"], tags=[a["module"]])
            if ok:
                with connexion() as conn, conn.cursor() as cur:
                    cur.execute("UPDATE alerte SET notifiee_le = now() WHERE id=%s", (aid,))
                    conn.commit()
                acces.noter("systeme:alertes", "NOTIF", "notification : " + a["titre"][:200], 200)
        return {"creees": len(nouvelles), "resolues": len(resolues)}


def boucle():
    """Tache de fond : premiere verification 60 s apres le demarrage, puis toutes les 30 min."""
    attente = 60
    while True:
        time.sleep(attente)
        attente = INTERVALLE_S
        try:
            verifier()
        except Exception as e:
            print("Alertes : verification impossible :", e)


def _actives():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, niveau, module, titre, detail, creee_le, vue_le, notifiee_le, cle
            FROM alerte WHERE resolue_le IS NULL
            ORDER BY CASE niveau WHEN 'urgent' THEN 0 WHEN 'attention' THEN 1 ELSE 2 END, creee_le DESC
        """)
        rows = cur.fetchall()
    iso = lambda d: d.isoformat() if d else None
    liste = [{"id": r[0], "niveau": r[1], "module": r[2], "titre": r[3], "detail": r[4],
              "creee_le": iso(r[5]), "vue_le": iso(r[6]), "notifiee_le": iso(r[7]), "cle": r[8]} for r in rows]
    return {"alertes": liste, "nb_non_vues": sum(1 for a in liste if not a["vue_le"])}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/api/alertes")
def alertes_liste():
    return _actives()


@router.post("/api/alertes/verifier")
def alertes_verifier():
    res = verifier()
    out = _actives()
    out.update(res)
    return out


@router.post("/api/alertes/{alerte_id}/vue")
def alerte_vue(alerte_id: int):
    """Marque une alerte comme vue : elle reste listee (grisee) jusqu'a sa resolution."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE alerte SET vue_le = now() WHERE id=%s AND vue_le IS NULL RETURNING id", (alerte_id,))
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(404, "Alerte introuvable ou deja vue.")
    return {"ok": True}


@router.get("/api/sauvegarde/etat")
def sauvegarde_etat():
    return etat_sauvegarde()


@router.get("/api/notifications/etat")
def notifications_etat():
    return {"configure": envoi_possible(), **notifications.etat()}


@router.post("/api/notifications/test")
def notifications_test():
    ok, info = notifier("Test du hub", "Si tu lis ceci, les notifications du hub fonctionnent.", "attention",
                        tags=["white_check_mark"])
    return {"ok": ok, "info": info}
