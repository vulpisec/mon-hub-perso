"""presence.py — Arrivées et départs des appareils du réseau, alerte « appareil inconnu » (lot 31).

Toutes les minutes, le hub lit la liste des appareils de la Freebox (lecture seule, freebox.py)
et la compare à ce qu'il avait vu la fois précédente (table reseau_presence, migration 20) :

  - un appareil qui (re)devient connecté      -> « arrivée », datée de maintenant ;
  - un appareil absent depuis DEPART_S (10 min) -> « départ », daté du dernier passage vu.
    Le délai évite de compter un départ à chaque mise en veille du Wi-Fi d'un téléphone.

L'historique (table reseau_evenement) est gardé un an. Si la box ne répond pas, rien n'est
conclu : on ne crée jamais de départ parce que la box est injoignable.

Premier passage (table vide, juste après le déploiement) : l'état est enregistré tel quel,
sans arrivée ni alerte, pour ne pas signaler d'un coup tous les appareils déjà là.

Chaque arrivée est ensuite « jugée » une fois (juger(), lot 52) : es-tu chez toi ? La réponse vient
de l'appareil « moi » et reste attachée à cette arrivée. Si tu n'es pas là, le hub attend DELAI_ABSENT_S
avant de conclure : quand tu rentres accompagné, le téléphone de l'autre se connecte parfois avant le tien.

Appareil inconnu (sans fiche dans appareil_reseau) : alerte créée par alertes.py (donc notifiée sur
ntfy), « urgent » si tu n'es pas chez toi, « attention » si tu y es ou si le hub ne peut pas le savoir.
Elle se résout seule quand l'appareil repart ou quand tu lui donnes un nom sur l'écran de la tablette.

Appareil associé à une fiche de contact (lot 52) : une notification annonce la personne, selon le
réglage « prevenir » de l'appareil (toujours, seulement en ton absence, jamais).

Appareil « moi » (case « C'est mon téléphone » de la fiche) : ses arrivées et départs
déclenchent les automatisations (automatismes()).
"""
import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request

from db import connexion
import reseau

router = APIRouter()

INTERVALLE_S = 60               # lecture de la box toutes les minutes
DEPART_S = 10 * 60              # absent depuis 10 min = parti
DELAI_ABSENT_S = 2 * 60         # ton téléphone a 2 min pour arriver avant de te dire absent
RETOUR_S = 3 * 3600             # quelqu'un revenu en moins de 3 h n'est pas annoncé à nouveau
GARDE_JOURS = 365               # historique gardé un an
KIOSQUE_JOURS = 30              # ce que la tablette peut en lire (lot 59)
HISTORIQUE_MAX = 500            # lignes renvoyées au plus par l'API

_verrou = threading.Lock()


def _maintenant():
    return datetime.now(timezone.utc)


def mac_aleatoire(mac):
    """Adresse « administrée localement » (bit 2 du premier octet) : MAC aléatoire d'un
    téléphone en mode confidentialité. Elle peut changer : l'appareil paraîtra nouveau."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except (ValueError, AttributeError, IndexError):
        return False


def vus_par_la_box(hotes):
    """{mac: {"actif", "ip", "nom_box", "fabricant"}} d'après la liste lan/browser/pub/ de la box."""
    out = {}
    for h in hotes or []:
        if not isinstance(h, dict):
            continue
        mac = reseau.normaliser_mac((h.get("l2ident") or {}).get("id"))
        if not mac or mac in out:
            continue
        l3 = [c for c in (h.get("l3connectivities") or []) if isinstance(c, dict) and c.get("af") == "ipv4"]
        l3.sort(key=lambda c: (not c.get("active"), -(c.get("last_activity") or 0)))
        out[mac] = {"actif": bool(h.get("active")), "ip": l3[0].get("addr") if l3 else None,
                    "nom_box": reseau._texte(h.get("primary_name"), 80),
                    "fabricant": reseau._texte(h.get("vendor_name"), 80)}
    return out


# ---------------------------------------------------------------------------
# Comparaison avec le passage précédent
# ---------------------------------------------------------------------------
def suivre(hotes, maintenant=None):
    """Met à jour la présence d'après la liste de la box. Renvoie les événements créés :
    [{"mac", "type", "quand", "ip", "nom", "connu", "moi"}]."""
    maintenant = maintenant or _maintenant()
    vus = vus_par_la_box(hotes)
    evenements = []
    with _verrou, connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT mac, actif, depuis, vu_le, ip, nom_box FROM reseau_presence")
        avant = {r[0]: {"actif": r[1], "depuis": r[2], "vu_le": r[3], "ip": r[4], "nom_box": r[5]} for r in cur.fetchall()}
        cur.execute("SELECT mac, nom, moi FROM appareil_reseau")
        fiches = {r[0]: {"nom": r[1], "moi": r[2]} for r in cur.fetchall()}
        premier_passage = not avant

        def evenement(mac, type_, quand, ip, nom_box):
            fiche = fiches.get(mac)
            nom = (fiche or {}).get("nom") or nom_box or mac
            cur.execute("INSERT INTO reseau_evenement (mac, type, quand, ip, nom, connu) VALUES (%s,%s,%s,%s,%s,%s)",
                        (mac, type_, quand, ip, nom, fiche is not None))
            evenements.append({"mac": mac, "type": type_, "quand": quand, "ip": ip, "nom": nom,
                               "connu": fiche is not None, "moi": bool((fiche or {}).get("moi"))})

        for mac, v in vus.items():
            a = avant.get(mac)
            if v["actif"]:
                if a is None or not a["actif"]:
                    # Arrivée (sauf au tout premier passage : état initial, sans événement).
                    if not premier_passage:
                        evenement(mac, "arrivee", maintenant, v["ip"], v["nom_box"])
                    depuis = maintenant
                else:
                    depuis = a["depuis"]
                cur.execute("""
                    INSERT INTO reseau_presence (mac, actif, depuis, vu_le, ip, nom_box, fabricant, maj_le)
                    VALUES (%s, true, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (mac) DO UPDATE SET actif=true, vu_le=EXCLUDED.vu_le,
                        contexte=CASE WHEN reseau_presence.actif THEN reseau_presence.contexte ELSE '' END,
                        depuis=EXCLUDED.depuis,
                        ip=COALESCE(EXCLUDED.ip, reseau_presence.ip), nom_box=EXCLUDED.nom_box,
                        fabricant=EXCLUDED.fabricant, maj_le=now()
                """, (mac, depuis, maintenant, v["ip"], v["nom_box"], v["fabricant"]))
            elif a is None:
                # Appareil jamais vu connecté par le hub : noté comme absent, sans événement.
                cur.execute("""
                    INSERT INTO reseau_presence (mac, actif, depuis, vu_le, ip, nom_box, fabricant)
                    VALUES (%s, false, %s, NULL, %s, %s, %s)
                """, (mac, maintenant, v["ip"], v["nom_box"], v["fabricant"]))

        # Départs : connecté au passage précédent, plus vu connecté depuis DEPART_S.
        for mac, a in avant.items():
            if not a["actif"] or (vus.get(mac) or {}).get("actif"):
                continue
            dernier = a["vu_le"] or a["depuis"]
            if maintenant - dernier >= timedelta(seconds=DEPART_S):
                evenement(mac, "depart", dernier, a["ip"], a["nom_box"])
                cur.execute("UPDATE reseau_presence SET actif=false, depuis=%s, maj_le=now() WHERE mac=%s",
                            (dernier, mac))
        conn.commit()
    return evenements


# ---------------------------------------------------------------------------
# Jugement d'une arrivée : étais-tu chez toi ? (lot 52)
# ---------------------------------------------------------------------------
def _ou_est_utilisateur(cur):
    """« chez_moi », « absent », ou « inconnu » (aucun appareil « moi », ou jamais vu par la box)."""
    cur.execute("""SELECT bool_or(p.actif) FROM appareil_reseau f JOIN reseau_presence p ON p.mac = f.mac
                   WHERE f.moi""")
    present = cur.fetchone()[0]
    return "inconnu" if present is None else ("chez_moi" if present else "absent")


def juger(maintenant=None):
    """Fixe le contexte des arrivées qui n'en ont pas encore. Renvoie les arrivées jugées à ce
    passage : [{"mac", "depuis", "contexte", "connu"}]."""
    maintenant = maintenant or _maintenant()
    juges = []
    with _verrou, connexion() as conn, conn.cursor() as cur:
        ou = _ou_est_utilisateur(cur)
        cur.execute("""
            SELECT p.mac, p.depuis, f.mac IS NOT NULL
            FROM reseau_presence p LEFT JOIN appareil_reseau f ON f.mac = p.mac
            WHERE p.actif AND p.contexte = '' AND NOT COALESCE(f.moi, false)
              AND EXISTS (SELECT 1 FROM reseau_evenement e
                          WHERE e.mac = p.mac AND e.type = 'arrivee' AND e.quand = p.depuis)
            ORDER BY p.depuis, p.mac
        """)
        for mac, depuis, connu in cur.fetchall():
            if ou == "absent" and maintenant - depuis < timedelta(seconds=DELAI_ABSENT_S):
                continue                    # jugé à un prochain passage
            cur.execute("UPDATE reseau_presence SET contexte=%s WHERE mac=%s", (ou, mac))
            juges.append({"mac": mac, "depuis": depuis, "contexte": ou, "connu": connu})
        conn.commit()
    return juges


def annoncer(juges):
    """Notifie l'arrivée des personnes connues. Une personne avec deux appareils, déjà là ou revenue
    en moins de RETOUR_S, n'est annoncée qu'une fois. Renvoie les noms annoncés."""
    import acces
    import alertes
    annonces, vus, fiches = [], set(), reseau.lire_fiches()
    for j in juges:
        fiche = fiches.get(j["mac"]) or {}
        contact = fiche.get("contact")
        if not contact or contact in vus:
            continue
        if fiche["prevenir"] == "jamais" or (fiche["prevenir"] == "absent" and j["contexte"] == "chez_moi"):
            continue
        vus.add(contact)
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS (SELECT 1 FROM appareil_reseau f JOIN reseau_presence p ON p.mac = f.mac
                               WHERE f.contact = %(c)s AND p.actif AND p.depuis < %(d)s)
                    OR EXISTS (SELECT 1 FROM appareil_reseau f JOIN reseau_evenement e ON e.mac = f.mac
                               WHERE f.contact = %(c)s AND e.type = 'depart'
                                 AND e.quand > %(d)s - %(r)s::interval AND e.quand <= %(d)s)
            """, {"c": contact, "d": j["depuis"], "r": f"{RETOUR_S} seconds"})
            if cur.fetchone()[0]:
                continue
        nom, absent = fiche["contact_nom"], j["contexte"] == "absent"
        texte = (("Tu n'es pas à la maison. " if absent else "")
                 + f"Appareil reconnu : {fiche['nom']}, connecté à {_heure(j['depuis'])}.")
        ok, _ = alertes.notifier(f"{nom} est chez toi" if absent else f"{nom} arrive", texte,
                                 "attention" if absent else "normal", tags=["house"])
        if ok:
            acces.noter("systeme:presence", "NOTIF", "notification : arrivée d'un contact", 200)
        annonces.append(nom)
    return annonces


def _heure(d):
    return d.astimezone().strftime("%H:%M")


def purger():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM reseau_evenement WHERE quand < now() - %s::interval", (f"{GARDE_JOURS} days",))
        conn.commit()


# ---------------------------------------------------------------------------
# Automatisations (appareil « moi ») — contenu à fixer avec l'utilisateur (lot 31)
# ---------------------------------------------------------------------------
def automatismes(evenements):
    """Réagit aux arrivées et départs de l'appareil « moi »."""
    return []


# ---------------------------------------------------------------------------
# Alertes (appelé par alertes._conditions)
# ---------------------------------------------------------------------------
def conditions_alertes():
    """Appareils inconnus connectés, dont l'arrivée a été observée puis jugée par le hub."""
    out = []
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT p.mac, p.depuis, p.ip, p.nom_box, p.fabricant, p.contexte
            FROM reseau_presence p
            WHERE p.actif AND p.contexte <> '' AND NOT EXISTS (SELECT 1 FROM appareil_reseau f WHERE f.mac = p.mac)
              AND EXISTS (SELECT 1 FROM reseau_evenement e
                          WHERE e.mac = p.mac AND e.type = 'arrivee' AND e.quand = p.depuis)
            ORDER BY p.depuis
        """)
        for mac, depuis, ip, nom_box, fabricant, contexte in cur.fetchall():
            qui = nom_box or fabricant or "sans nom"
            detail = [f"MAC {mac}", f"IP {ip}" if ip else "", f"fabricant : {fabricant}" if fabricant else "",
                      f"arrivé à {_heure(depuis)}"]
            texte = {"absent": "Tu n'étais pas à la maison à son arrivée. ",
                     "chez_moi": "Tu étais à la maison à son arrivée. "}.get(contexte, "")
            texte += " · ".join(x for x in detail if x) + "."
            if mac_aleatoire(mac):
                texte += " Adresse MAC aléatoire (téléphone en mode confidentialité ?)."
            texte += " Si tu le connais, donne-lui un nom ou associe-le à un contact sur l'écran réseau (tablette) : l'alerte disparaîtra."
            out.append({"cle": f"reseau:inconnu:{mac}:{depuis.isoformat()}", "module": "reseau",
                        "niveau": "urgent" if contexte == "absent" else "attention",
                        "titre": ("Appareil inconnu en ton absence : " if contexte == "absent"
                                  else "Appareil inconnu sur le réseau : ") + qui + (f" ({ip})" if ip else ""),
                        "detail": texte})
    return out


# ---------------------------------------------------------------------------
# Tâche de fond
# ---------------------------------------------------------------------------
def passage():
    """Un passage : lecture de la box, présence, alertes et automatisations. Renvoie les événements."""
    fb = reseau._client_box()
    if fb is None:
        return []
    try:
        hotes = fb.lire("lan/browser/pub/")
    except Exception as e:          # box injoignable, refus... : on ne conclut rien
        print("Présence : box illisible :", e)
        return []
    evenements = suivre(hotes)
    juges = juger()                 # aussi les arrivées des passages précédents, restées en attente
    if evenements:
        reseau.oublier_cache()
    if any(not j["connu"] for j in juges):
        try:
            import alertes
            alertes.verifier()
        except Exception as e:
            print("Présence : alertes non vérifiées :", e)
    if any(j["connu"] for j in juges):
        try:
            annoncer(juges)
        except Exception as e:
            print("Présence : arrivée non annoncée :", e)
    if not evenements:
        return evenements
    try:
        automatismes(evenements)
    except Exception as e:
        print("Présence : automatisations en erreur :", e)
    return evenements


def boucle():
    """Première lecture 90 s après le démarrage, puis toutes les minutes ; purge une fois par jour."""
    time.sleep(90)
    derniere_purge = 0.0
    while True:
        try:
            if time.monotonic() - derniere_purge > 86400:
                purger()
                derniere_purge = time.monotonic()
            passage()
        except Exception as e:
            print("Présence : passage impossible :", e)
        time.sleep(INTERVALLE_S)


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def historique(jours=7, mac=None, limite=HISTORIQUE_MAX):
    """Arrivées et départs, du plus récent au plus ancien, avec le nom actuel de la fiche."""
    jours = max(1, min(int(jours), GARDE_JOURS))
    limite = max(1, min(int(limite), HISTORIQUE_MAX))
    params = [f"{jours} days"]
    filtre = ""
    if mac:
        filtre = " AND e.mac = %s"
        params.append(mac)
    params.append(limite)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT e.mac, e.type, e.quand, e.ip, COALESCE(f.nom, e.nom), f.mac IS NOT NULL, COALESCE(f.moi, false),
                   COALESCE(f.contact_nom, '')
            FROM reseau_evenement e LEFT JOIN appareil_reseau f ON f.mac = e.mac
            WHERE e.quand >= now() - %s::interval{filtre}
            ORDER BY e.quand DESC, e.id DESC LIMIT %s
        """, params)
        return [{"mac": r[0], "type": r[1], "quand": r[2].isoformat(), "ip": r[3], "nom": r[4],
                 "connu": r[5], "moi": r[6], "contact_nom": r[7]} for r in cur.fetchall()]


def presence_moi():
    """Présence de l'appareil « moi » : {"configure", "present", "depuis", "nom"}."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT f.nom, p.actif, p.depuis FROM appareil_reseau f
            LEFT JOIN reseau_presence p ON p.mac = f.mac
            WHERE f.moi ORDER BY p.actif IS TRUE DESC, p.depuis DESC NULLS LAST
        """)
        lignes = cur.fetchall()
    if not lignes:
        return {"configure": False, "present": None, "depuis": None, "nom": None}
    nom, actif, depuis = lignes[0]
    return {"configure": True, "present": None if actif is None else bool(actif),
            "depuis": depuis.isoformat() if depuis else None, "nom": nom}


def personnes_presentes():
    """Contacts dont un appareil est connecté : [{"nom", "depuis"}], une ligne par personne."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT max(f.contact_nom), min(p.depuis) FROM appareil_reseau f JOIN reseau_presence p ON p.mac = f.mac
            WHERE f.contact <> '' AND p.actif GROUP BY f.contact ORDER BY 2, 1
        """)
        return [{"nom": r[0], "depuis": r[1].isoformat()} for r in cur.fetchall()]


@router.get("/api/reseau/historique")
def reseau_historique(request: Request, jours: int = 7, mac: str = "", limite: int = 200):
    if getattr(request.state, "acteur", None) != "moi":
        jours = min(jours, KIOSQUE_JOURS)          # lot 59 : la tablette n'a pas besoin de l'annee entiere
    m = None
    if mac:
        m = reseau.normaliser_mac(mac)
        if not m:
            raise HTTPException(400, "Adresse MAC invalide.")
    return {"evenements": historique(jours, m, limite), "depart_apres_min": DEPART_S // 60}


@router.get("/api/reseau/presence")
def reseau_presence():
    return presence_moi()
