"""freebox_reglages.py — Réglages de la Freebox sur l'écran de la tablette (lot 54).

GET  /api/reseau/freebox            adresses IP des appareils (réservées ou non), DNS, DHCP, VPN
PUT  /api/reseau/freebox/ip/{mac}   {"ip": "192.168.1.50" ou null, "code"}
PUT  /api/reseau/freebox/dns        {"serveurs": ["9.9.9.9", ...], "code"}

L'écran affiche tout sans rien demander (jeton kiosque). Chaque modification demande le code de la
tablette (lot 59 ; avant, le mot de passe du hub) : il est vérifié à chaque fois, avec un freinage des
essais, puis oublié. Il n'ouvre rien d'autre, donc la tablette n'a pas plus d'accès après qu'avant.

Ce qui est vérifié avant d'écrire sur la box :
- une adresse fixe est dans le réseau de la maison, libre, et ce n'est pas celle du serveur ;
- un serveur DNS répond vraiment : un mauvais DNS couperait Internet dans toute la maison.

Le VPN est seulement affiché : l'API de Free est annoncée comme instable, et couper le serveur VPN
de la box peut couper l'accès au hub depuis l'extérieur.
"""
import ipaddress
import secrets
import socket
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request

import auth
import freebox
import presence
import reseau

router = APIRouter()

CACHE_S = 10
DNS_MAX = 5                      # nombre de serveurs gardés par la box
DNS_ESSAI = "free.fr"            # nom demandé à un serveur DNS pour savoir s'il répond
DNS_DELAI_S = 2
NOMS_VPN = {"openvpn_routed": "OpenVPN", "openvpn_bridge": "OpenVPN (pont)", "pptp": "PPTP",
            "ipsec": "IPsec", "wireguard": "WireGuard"}
AIDE_DROIT = ("La box refuse : le hub n'a pas encore le droit de modifier ses réglages. Dans Freebox OS, "
              "Paramètres de la Freebox, Gestion des accès, Applications, donne à « " + freebox.APP_NOM +
              " » le droit « Modification des réglages de la Freebox ».")

_cache = {"quand": 0.0, "valeur": None}
_verrou = threading.Lock()
_ecriture = threading.Lock()     # une modification à la fois : contrôles et écriture ne se croisent pas


def oublier_cache():
    with _verrou:
        _cache["quand"], _cache["valeur"] = 0.0, None


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def _liste(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _dict(v):
    return v if isinstance(v, dict) else {}


def _baux(lus):
    """{mac: {"id", "ip"}} d'après dhcp/static_lease/."""
    out = {}
    for b in _liste(lus):
        mac = reseau.normaliser_mac(b.get("mac"))
        if mac:
            out[mac] = {"id": b.get("id") or b.get("mac"), "ip": b.get("ip")}
    return out


def _dns(config):
    return [s for s in (_dict(config).get("dns") or []) if s]


def _appareils(hotes, baux):
    fiches = reseau.lire_fiches()
    liste = reseau.appareils(hotes, fiches)
    connus = {a["mac"] for a in liste}
    # Adresse réservée à un appareil que la box a oublié : à montrer aussi, elle occupe l'adresse.
    liste += [{"mac": m, "nom": m, "ip": None, "actif": False, "connu": False} for m in baux if m not in connus]
    return [{"mac": a["mac"], "nom": a["nom"], "ip": a["ip"], "actif": a["actif"], "connu": a["connu"],
             "fixe": (baux.get(a["mac"]) or {}).get("ip"), "aleatoire": presence.mac_aleatoire(a["mac"])}
            for a in liste if a["ip"] or a["mac"] in baux]


def lire_reglages():
    fb = reseau._client_box()
    res = {"configure": fb is not None, "ok": None, "erreurs": [], "lien": freebox.url_box() + "/", "modifiable": None,
           "dns": None, "dhcp": None, "appareils": None, "vpn_serveurs": None, "vpn_connexions": [], "vpn_client": None}
    if fb is None:
        return res
    lu = {}
    for cle, nom, chemin in (("config", "DHCP et DNS", "dhcp/config/"), ("baux", "adresses fixes", "dhcp/static_lease/"),
                             ("hotes", "appareils", "lan/browser/pub/"), ("vpn", "serveur VPN", "vpn/"),
                             ("vpn_connexions", "connexions VPN", "vpn/connection/"),
                             ("vpn_client", "client VPN", "vpn_client/status")):
        try:
            lu[cle] = fb.lire(chemin)
            if cle == "baux" and lu[cle] is not None and not isinstance(lu[cle], list):
                del lu[cle]                       # lot 57 : ne pas annoncer « 0 fixe » sur une réponse mal comprise
                raise freebox.FreeboxErreur("réponse inattendue de la box")
            res["ok"] = True
        except freebox.FreeboxErreur as e:
            res["erreurs"].append(f"{nom} : {e}")
            if "injoignable" in str(e):
                res["ok"] = False
                return res
    try:
        res["modifiable"] = fb.peut_modifier()
    except freebox.FreeboxErreur:
        pass                                      # inconnu : la box tranchera au moment d'écrire
    if "config" in lu:
        c = _dict(lu["config"])
        res["dns"] = _dns(c)
        res["dhcp"] = {"actif": bool(c.get("enabled")), "debut": c.get("ip_range_start"), "fin": c.get("ip_range_end"),
                       "passerelle": c.get("gateway"), "masque": c.get("netmask")}
    if "hotes" in lu and "baux" in lu:            # sans les deux, « fixe » ou « automatique » serait inventé
        res["appareils"] = _appareils(lu["hotes"], _baux(lu["baux"]))
    if "vpn" in lu:
        res["vpn_serveurs"] = [{"nom": NOMS_VPN.get(v.get("name"), str(v.get("name") or v.get("type") or "VPN")),
                                "etat": v.get("state"), "connexions": v.get("connection_count") or 0}
                               for v in _liste(lu["vpn"])]
    res["vpn_connexions"] = [str(v.get("user") or "?") for v in _liste(lu.get("vpn_connexions")) if v.get("authenticated")]
    if "vpn_client" in lu:
        v = _dict(lu["vpn_client"])
        res["vpn_client"] = {"actif": bool(v.get("enabled")), "nom": v.get("active_vpn_description") or "", "etat": v.get("state")}
    return res


@router.get("/api/reseau/freebox")
def reglages():
    with _verrou:
        if _cache["valeur"] is None or time.monotonic() - _cache["quand"] >= CACHE_S:
            _cache["valeur"], _cache["quand"] = lire_reglages(), time.monotonic()
        return _cache["valeur"]


# ---------------------------------------------------------------------------
# Contrôles
# ---------------------------------------------------------------------------
def _ipv4(texte, quoi):
    try:
        return ipaddress.IPv4Address((texte if isinstance(texte, str) else "").strip())
    except ValueError:
        raise HTTPException(400, f"{quoi} : quatre nombres de 0 à 255 séparés par des points (ex. 192.168.1.50).") from None


def _controler_ip(ip, mac, config, baux, hotes, dynamiques):
    """Lève une erreur 400 si cette adresse ne peut pas être réservée à cet appareil."""
    try:
        reseau_local = ipaddress.IPv4Network(f"{config['gateway']}/{config['netmask']}", strict=False)
    except (KeyError, ValueError, TypeError):
        raise HTTPException(502, "La box n'a pas donné l'adresse du réseau : rien n'a été changé.") from None
    if ip not in reseau_local or ip in (reseau_local.network_address, reseau_local.broadcast_address):
        raise HTTPException(400, f"Cette adresse n'est pas dans le réseau de la maison ({reseau_local}).")
    if str(ip) == config["gateway"]:
        raise HTTPException(400, "C'est l'adresse de la box.")
    if str(ip) == reseau.HOTE_SERVEUR:
        raise HTTPException(400, "C'est l'adresse du serveur.")
    for autre, bail in baux.items():
        if autre != mac and bail["ip"] == str(ip):
            raise HTTPException(400, f"Cette adresse est déjà réservée à un autre appareil ({autre}).")
    for a in reseau.appareils(hotes, reseau.lire_fiches()):
        if a["mac"] != mac and a["actif"] and a["ip"] == str(ip):
            raise HTTPException(400, f"Cette adresse est utilisée en ce moment par « {a['nom']} ».")
    for b in _liste(dynamiques):
        if reseau.normaliser_mac(b.get("mac")) != mac and b.get("ip") == str(ip) and (b.get("lease_remaining") or 0) > 0:
            raise HTTPException(400, f"Cette adresse est encore prêtée à « {b.get('hostname') or b.get('mac')} » : choisis-en une autre.")


def dns_repond(serveur, port=53):
    """Vrai si ce serveur DNS sait donner l'adresse de DNS_ESSAI (deux essais)."""
    question = b"".join(bytes([len(m)]) + m.encode("ascii") for m in DNS_ESSAI.split(".")) + b"\0\0\1\0\1"
    for _ in range(2):
        numero = secrets.token_bytes(2)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(DNS_DELAI_S)
                s.connect((serveur, port))
                s.send(numero + b"\x01\x00\0\1\0\0\0\0\0\0" + question)
                r = s.recv(2048)
        except OSError:
            continue
        # Même numéro, c'est une réponse, sans erreur, avec au moins une adresse.
        if len(r) >= 12 and r[:2] == numero and r[2] & 0x80 and r[3] & 0x0F == 0 and r[6:8] != b"\0\0":
            return True
    return False


# ---------------------------------------------------------------------------
# Modification (code de la tablette à chaque fois)
# ---------------------------------------------------------------------------
def _box():
    fb = reseau._client_box()
    if fb is None:
        raise HTTPException(409, "Le hub n'est pas encore autorisé par la box.")
    return fb


def _erreur_box(e):
    if e.code == "insufficient_rights":
        return HTTPException(409, AIDE_DROIT)
    if e.code:
        return HTTPException(502, f"La box a refusé ({e}).")
    return HTTPException(502, f"Pas de réponse claire de la box ({e}). Vérifie sur l'écran si le changement a été fait.")


@router.put("/api/reseau/freebox/ip/{mac}")
def changer_ip(mac: str, request: Request, payload: dict = Body(...)):
    """Réserve une adresse IP à un appareil, ou la libère (ip vide : adresse automatique)."""
    auth.exiger_code_tablette(request, payload.get("code"))
    m = reseau.normaliser_mac(mac)
    if not m:
        raise HTTPException(400, "Adresse MAC invalide.")
    if "ip" not in payload:
        raise HTTPException(400, "Il manque l'adresse IP.")
    ip = _ipv4(payload["ip"], "Adresse IP invalide") if payload["ip"] else None
    fb = _box()
    try:
        with _ecriture:
            baux, hotes = _baux(fb.lire("dhcp/static_lease/")), fb.lire("lan/browser/pub/")
            actuel = baux.get(m)
            ici = next((a["ip"] for a in reseau.appareils(hotes, {}) if a["mac"] == m), None)
            if reseau.HOTE_SERVEUR in (ici, (actuel or {}).get("ip")):
                raise HTTPException(400, "C'est le serveur : changer son adresse couperait le hub.")
            if ip:
                _controler_ip(ip, m, _dict(fb.lire("dhcp/config/")), baux, hotes, fb.lire("dhcp/dynamic_lease/"))
            if ip and not actuel:
                fb.ecrire("POST", "dhcp/static_lease/", {"mac": m, "ip": str(ip)})
            elif ip and actuel["ip"] != str(ip):
                fb.ecrire("PUT", f"dhcp/static_lease/{actuel['id']}", {"ip": str(ip)})
            elif actuel and not ip:
                fb.ecrire("DELETE", f"dhcp/static_lease/{actuel['id']}")
    except freebox.FreeboxErreur as e:
        raise _erreur_box(e) from None
    finally:
        oublier_cache()
        reseau.oublier_cache()
    if ip and ici == str(ip):
        return {"message": f"Cet appareil gardera toujours l'adresse {ip}."}
    if ip:
        return {"message": f"Adresse {ip} réservée. L'appareil la prendra à sa prochaine connexion : coupe et rallume son Wi-Fi."}
    if actuel:
        return {"message": f"L'adresse {actuel['ip']} n'est plus réservée à cet appareil."}
    return {"message": "Aucune adresse n'était réservée à cet appareil."}


@router.put("/api/reseau/freebox/dns")
def changer_dns(request: Request, payload: dict = Body(...)):
    """Change les serveurs DNS que la box donne à toute la maison."""
    auth.exiger_code_tablette(request, payload.get("code"))
    demandes = payload.get("serveurs")
    if not isinstance(demandes, list) or len(demandes) > DNS_MAX:
        raise HTTPException(400, f"Donne entre 1 et {DNS_MAX} serveurs DNS.")
    serveurs = []
    for texte in demandes:
        if texte in (None, ""):
            continue
        ip = _ipv4(texte, "Serveur DNS invalide")
        if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_reserved or ip.is_link_local:
            raise HTTPException(400, f"{ip} ne peut pas être un serveur DNS.")
        if str(ip) not in serveurs:
            serveurs.append(str(ip))
    if not serveurs:
        raise HTTPException(400, "Donne au moins un serveur DNS.")
    fb = _box()
    for s in serveurs:
        if not dns_repond(s):
            raise HTTPException(400, f"Le serveur DNS {s} ne répond pas : rien n'a été changé.")
    try:
        with _ecriture:
            avant = _dict(fb.lire("dhcp/config/"))
            # La box garde une liste de longueur fixe, complétée par des cases vides : on lui rend la même forme.
            vides = max(0, len(avant.get("dns") or []) - len(serveurs))
            fb.ecrire("PUT", "dhcp/config/", {"dns": serveurs + [""] * vides})
            apres = _dns(fb.lire("dhcp/config/"))
    except freebox.FreeboxErreur as e:
        raise _erreur_box(e) from None
    finally:
        oublier_cache()
    if apres != serveurs:
        raise HTTPException(502, "La box n'a pas gardé ce réglage. DNS en place : " + (", ".join(apres) or "aucun") + ".")
    return {"message": "DNS changé. Chaque appareil le prendra à sa prochaine connexion.", "avant": _dns(avant)}
