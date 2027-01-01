"""double_auth.py — Une connexion se valide sur le telephone, sur la tablette ou avec un code papier (lot 69).

Le mot de passe seul n'ouvre plus de session : il ouvre une demande de deux minutes, avec un numero a deux
chiffres affiche par le navigateur qui attend. Trois moyens de la valider :
  - le telephone : l'appli demande l'empreinte digitale et le numero, puis signe avec une cle gardee dans la
    puce de securite. Le hub n'a que la cle publique : ni la base ni le jeton de notifications ne suffisent ;
  - la tablette (jeton « kiosque ») : elle affiche le numero et demande son code ;
  - un code papier, a usage unique.
L'appli se connecte elle-meme de la meme facon : mot de passe, puis empreinte, sans attendre de notification.

Rien de cela ne joue tant que la protection est eteinte. Elle ne s'allume qu'apres un essai reussi de chaque
moyen. Dernier recours, en root sur le serveur :
    docker exec hub-app python double_auth.py eteindre
"""
import base64
import hashlib
import secrets
import threading

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

import acces
import alertes
import auth
from db import connexion

router = APIRouter()

COOKIE = "hub_attente"
DEMANDE_S = 120                  # duree d'une demande
RETRAIT_S = 180                  # une fois validee, temps laisse au navigateur pour ouvrir sa session
DEMANDES_MAX = 10                # par adresse, en 15 minutes
NUMEROS_RATES_MAX = 3            # mauvais numeros sur le telephone, ou mauvais codes papier : la demande tombe
CODES_PAPIER = 10
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"     # sans I, L, O, 0 ni 1
LIEN_S = 300
LIEN_ESSAIS_MAX = 5
MOYENS = ("telephone", "tablette", "papier")

_creation = threading.Lock()


def _hache(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _une(sql, params=()):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        r = cur.fetchone() if cur.description else None
        conn.commit()
    return r


def active():
    r = _une("SELECT active FROM double_auth WHERE id=1")
    return bool(r and r[0])


# ---------------------------------------------------------------------------
# Demandes
# ---------------------------------------------------------------------------
def _creer_demande(request, sorte, passage=False):
    """Une demande par adresse et par sorte : la nouvelle remplace la precedente. Renvoie (id, numero, secret)."""
    ip, appareil = auth._ip_client(request)[:64], auth._nom_appareil(request) or "Appareil inconnu"
    did, secret = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
    with _creation, connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM connexion_demande WHERE ip=%s AND cree_le > now() - interval '15 minutes'", (ip,))
        if cur.fetchone()[0] >= DEMANDES_MAX:
            raise HTTPException(429, "Trop de demandes de connexion. Réessaie dans 15 minutes.")
        cur.execute("UPDATE connexion_demande SET etat='refusee' WHERE ip=%s AND sorte=%s AND etat='attente'", (ip, sorte))
        cur.execute("SELECT numero FROM connexion_demande WHERE etat='attente' AND expire > now()")
        pris = {n for (n,) in cur.fetchall()}
        numero = secrets.choice([n for n in range(10, 100) if n not in pris] or range(10, 100))
        cur.execute("INSERT INTO connexion_demande (id, attente, sorte, numero, appareil, ip, passage, expire) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s, now() + make_interval(secs => %s))",
                    (did, _hache(secret), sorte, numero, appareil, ip, passage, DEMANDE_S))
        conn.commit()
    # Le numero n'est jamais dans la notification : il se lit sur l'ordinateur.
    alertes.notifier("Essai de validation" if sorte == "essai" else "Valider une connexion ?",
                     f"{appareil}, depuis {ip}. Le bon mot de passe a été donné. Touche pour valider ou refuser."
                     if sorte == "connexion" else "Touche, puis tape le numéro affiché dans les réglages du hub.",
                     "attention", tags=["connexion", "connexion:" + did])
    return did, numero, secret


def attendre(request, passage):
    """Suite de /api/auth/login quand la protection est allumee : pas de session, une demande."""
    did, numero, secret = _creer_demande(request, "connexion", passage)
    resp = JSONResponse({"attente": True, "id": did, "numero": numero, "reste_s": DEMANDE_S}, status_code=202)
    resp.set_cookie(COOKIE, secret, max_age=DEMANDE_S + RETRAIT_S, httponly=True, secure=True, samesite="strict", path="/")
    return resp


def _demande_du_cookie(request):
    """(id, etat, numero, reste_s) de la demande de ce navigateur, ou None."""
    secret = request.cookies.get(COOKIE) or ""
    if not 20 < len(secret) < 200:
        return None
    return _une("SELECT id, etat, numero, ceil(extract(epoch FROM expire - now()))::int FROM connexion_demande "
                "WHERE attente=%s AND sorte='connexion' AND expire > now()", (_hache(secret),))


def _valider(did, par, telephone_id=None):
    """Valide une demande encore en attente. Renvoie (sorte, appareil, ip), ou leve 410."""
    r = _une("UPDATE connexion_demande SET etat='validee', par=%s, telephone_id=%s, expire = now() + make_interval(secs => %s) "
             "WHERE id=%s AND etat='attente' AND expire > now() RETURNING sorte, appareil, ip",
             (par, telephone_id, RETRAIT_S, did))
    if not r:
        raise HTTPException(410, "Cette demande n'est plus valable. Recommence la connexion.")
    if r[0] == "essai":
        _noter_essai(par)
    return r


def _noter_essai(moyen):
    assert moyen in MOYENS
    _une(f"INSERT INTO double_auth (id, essai_{moyen}) VALUES (1, now()) ON CONFLICT (id) DO UPDATE SET essai_{moyen}=now()")


def _oublier_essai(moyen):
    assert moyen in MOYENS
    _une(f"UPDATE double_auth SET essai_{moyen}=NULL WHERE id=1 AND NOT active")


def _rater(did):
    """Un mauvais numero ou un mauvais code de plus. Renvoie le nombre d'essais qui restent."""
    r = _une("UPDATE connexion_demande SET rates = rates + 1, etat = CASE WHEN rates + 1 >= %s THEN 'refusee' ELSE etat END "
             "WHERE id=%s AND etat='attente' RETURNING rates", (NUMEROS_RATES_MAX, did))
    return max(0, NUMEROS_RATES_MAX - r[0]) if r else 0


def _refuser(did):
    r = _une("UPDATE connexion_demande SET etat='refusee' WHERE id=%s AND etat='attente' RETURNING sorte, appareil, ip", (did,))
    if not r:
        raise HTTPException(410, "Cette demande n'est plus valable.")
    return r


def _en_attente(numeros=False):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, sorte, appareil, ip, numero, ceil(extract(epoch FROM expire - now()))::int FROM connexion_demande "
                    "WHERE etat='attente' AND expire > now() ORDER BY cree_le DESC LIMIT 5")
        lignes = cur.fetchall()
    return [{"id": r[0], "sorte": r[1], "appareil": r[2], "ip": r[3], "reste_s": r[5], **({"numero": r[4]} if numeros else {})}
            for r in lignes]


def purger():
    try:
        _une("DELETE FROM connexion_demande WHERE cree_le < now() - interval '1 day'")
    except Exception as e:
        print("Connexions a valider : purge impossible :", e)


# ---------------------------------------------------------------------------
# Le navigateur qui attend (adresses publiques : le cookie « hub_attente » tient lieu de preuve)
# ---------------------------------------------------------------------------
def _ouvrir(request, did):
    """Ouvre la session d'une demande validee. Une seule fois."""
    r = _une("UPDATE connexion_demande SET etat='utilisee' WHERE id=%s AND etat='validee' AND expire > now() "
             "RETURNING passage, telephone_id, par", (did,))
    if not r:
        return JSONResponse({"etat": "expiree"})
    passage, telephone_id, par = r
    # Le telephone n'est lie a la session que s'il l'a ouverte pour lui-meme (voir attente_telephone).
    resp = auth.ouvrir_session(request, passage, telephone_id if par == "soi" else None)
    resp.delete_cookie(COOKIE, path="/")
    acces.noter("connexion", "POST", "/api/auth/login", 200, auth._ip_client(request))   # sert aussi a _adresse_connue
    return resp


@router.post("/api/auth/attente")
def attente(request: Request):
    """Ou en est la demande de ce navigateur. Validee : la session s'ouvre avec cette reponse."""
    d = _demande_du_cookie(request)
    if not d or d[1] == "utilisee":
        return {"etat": "expiree"}
    if d[1] == "validee":
        return _ouvrir(request, d[0])
    return {"etat": d[1], "reste_s": d[3]}


@router.post("/api/auth/attente/telephone")
def attente_telephone(request: Request, data: dict = Body(...)):
    """L'appli se connecte elle-meme : sa page attend, et sa cle signe. Pas besoin de notification."""
    d = _demande_du_cookie(request)
    if not d or d[1] != "attente":
        raise HTTPException(410, "Cette demande n'est plus valable. Recommence la connexion.")
    tid = _verifier_signature(data, _texte(d[0], d[2]))
    _valider(d[0], "soi", tid)
    return {"ok": True}


@router.post("/api/auth/attente/papier")
def attente_papier(request: Request, data: dict = Body(...)):
    d = _demande_du_cookie(request)
    if not d or d[1] != "attente":
        raise HTTPException(410, "Cette demande n'est plus valable. Recommence la connexion.")
    r = _une("UPDATE code_secours SET utilise_le=now() WHERE empreinte=%s AND utilise_le IS NULL RETURNING id",
             (_hache(_code_net(data.get("code"))),))
    if not r:
        reste = _rater(d[0])
        raise HTTPException(400 if reste else 410, "Ce code n'est pas bon, ou il a déjà servi." if reste
                            else "Trop d'essais. Recommence la connexion.")
    _, appareil, ip = _valider(d[0], "papier")
    restants = _une("SELECT count(*) FROM code_secours WHERE utilise_le IS NULL")[0]
    alertes.notifier("Connexion avec un code papier",
                     f"{appareil}, depuis {ip}. Codes restants : {restants}. Si ce n'est pas toi, change ton mot de passe "
                     "et refais des codes : Réglages, page Accès.", "attention", tags=["lock"])
    return _ouvrir(request, d[0])


# ---------------------------------------------------------------------------
# Le telephone
# ---------------------------------------------------------------------------
def _texte(did, numero):
    """Ce que le telephone signe : cette demande et ce numero, rien d'autre. Une signature ne resert jamais."""
    return f"hub-connexion-v1\n{did}\n{numero}"


def _octets(valeur, maximum):
    if not isinstance(valeur, str) or not 0 < len(valeur) <= maximum:
        raise HTTPException(400, "Demande illisible. Mets l'appli à jour.")
    try:
        return base64.b64decode(valeur, validate=True)
    except ValueError:
        raise HTTPException(400, "Demande illisible. Mets l'appli à jour.")


def _signature_bonne(cle, signature, texte):
    try:
        publique = load_der_public_key(cle)
        if not isinstance(publique, ec.EllipticCurvePublicKey) or publique.curve.name != "secp256r1":
            return False
        publique.verify(signature, texte.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
    except Exception as e:                   # cle d'une sorte inconnue de la bibliotheque
        print("Telephone : cle illisible :", type(e).__name__)
        return False


def _verifier_signature(data, texte):
    """Numero du telephone si la signature vient bien d'un telephone relie. Leve 403 sinon."""
    tid = data.get("telephone")
    r = _une("SELECT cle FROM telephone_cle WHERE id=%s AND revoque_le IS NULL", (tid,)) if type(tid) is int and 0 < tid < 2**31 else None
    if not r:
        raise HTTPException(403, "Ce téléphone n'est plus relié pour valider les connexions.")
    if not _signature_bonne(base64.b64decode(r[0]), _octets(data.get("signature"), 400), texte):
        raise HTTPException(403, "Signature du téléphone refusée. Relie-le de nouveau dans l'appli.")
    _une("UPDATE telephone_cle SET vue_le=now() WHERE id=%s", (tid,))
    return tid


def _reserve_telephone(request):
    if getattr(request.state, "jeton_droits", None) != "notifications":
        raise HTTPException(403, "Réservé à l'appli du téléphone.")


@router.get("/api/connexions/demandes")
def telephone_demandes(request: Request, telephone: int = 0):
    """Demandes en attente, sans leur numero : il se lit sur l'ordinateur."""
    _reserve_telephone(request)
    relie = 0 < telephone < 2**31 and _une("SELECT 1 FROM telephone_cle WHERE id=%s AND revoque_le IS NULL", (telephone,)) is not None
    return {"relie": relie, "active": active(), "demandes": _en_attente()}


@router.post("/api/connexions/demandes/{demande_id}/valider")
def telephone_valider(demande_id: str, request: Request, data: dict = Body(...)):
    _reserve_telephone(request)
    numero = data.get("numero")
    if type(numero) is not int:
        raise HTTPException(400, "Tape le numéro affiché sur l'ordinateur.")
    tid = _verifier_signature(data, _texte(demande_id, numero))
    r = _une("SELECT numero FROM connexion_demande WHERE id=%s AND etat='attente' AND expire > now()", (demande_id,))
    if not r:
        raise HTTPException(410, "Cette demande n'est plus valable. Recommence la connexion sur l'ordinateur.")
    if r[0] != numero:
        if _rater(demande_id):
            raise HTTPException(400, "Ce n'est pas le numéro affiché sur l'ordinateur.")
        raise HTTPException(410, "Trop de mauvais numéros : la connexion est refusée.")
    _, appareil, _ = _valider(demande_id, "telephone", tid)
    return {"ok": True, "appareil": appareil}


@router.post("/api/connexions/demandes/{demande_id}/refuser")
def telephone_refuser(demande_id: str, request: Request):
    _reserve_telephone(request)
    _refuser(demande_id)
    return {"ok": True}


@router.post("/api/connexions/telephone")
def telephone_relier(request: Request, data: dict = Body(...)):
    """L'appli relie ce telephone, avec le code affiche dans les Reglages du hub, et envoie sa cle publique."""
    _reserve_telephone(request)
    code = "".join(str(data.get("code") or "").split())
    cle = _octets(data.get("cle"), 400)
    if not _signature_bonne(cle, _octets(data.get("signature"), 400), "hub-telephone-v1\n" + code):
        raise HTTPException(400, "Clé du téléphone illisible. Mets l'appli à jour.")
    r = _une("UPDATE double_auth SET lien_essais = lien_essais + 1 WHERE id=1 AND lien_expire > now() AND lien_essais < %s "
             "RETURNING lien_empreinte", (LIEN_ESSAIS_MAX,))
    if not r or not secrets.compare_digest(r[0], _hache(code)):
        raise HTTPException(400, "Code faux ou expiré. Demande-en un autre dans le hub : Réglages, page Accès.")
    # Une seule fois, meme si deux telephones l'envoient en meme temps.
    if not _une("UPDATE double_auth SET lien_empreinte=NULL, lien_expire=NULL WHERE id=1 AND lien_empreinte=%s RETURNING 1", (r[0],)):
        raise HTTPException(400, "Ce code vient de servir. Demande-en un autre dans le hub.")
    nom = " ".join(str(data.get("nom") or "").split())[:40] or "Téléphone"
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("UPDATE telephone_cle SET revoque_le=now() WHERE nom=%s AND revoque_le IS NULL", (nom,))
        cur.execute("INSERT INTO telephone_cle (nom, cle) VALUES (%s,%s) RETURNING id", (nom, base64.b64encode(cle).decode()))
        tid = cur.fetchone()[0]
        conn.commit()
    _oublier_essai("telephone")
    alertes.notifier("Téléphone relié", f"« {nom} » peut maintenant valider les connexions au hub. Si ce n'est pas toi, "
                     "retire-le : Réglages, page Accès.", "attention", tags=["lock"])
    return {"id": tid, "nom": nom}


# ---------------------------------------------------------------------------
# La tablette
# ---------------------------------------------------------------------------
def _reserve_tablette(request):
    if getattr(request.state, "jeton_droits", None) != "kiosque":
        raise HTTPException(403, "Réservé à la tablette associée.")


@router.get("/api/reseau/connexions")
def tablette_demandes(request: Request):
    _reserve_tablette(request)
    return {"demandes": _en_attente(numeros=True)}


@router.put("/api/reseau/connexions/{demande_id}")
def tablette_repondre(demande_id: str, request: Request, data: dict = Body(...)):
    """{"accepter": true, "code": "…"} ou {"accepter": false}. Refuser ne demande pas le code."""
    _reserve_tablette(request)
    if data.get("accepter") is not True:
        sorte, appareil, ip = _refuser(demande_id)
        if sorte == "connexion":
            alertes.notifier("Connexion refusée sur la tablette", f"{appareil}, depuis {ip}. Si ce n'était pas toi, quelqu'un "
                             "connaît ton mot de passe : change-le dans Réglages, page Accès.", "attention", tags=["lock"])
        return {"ok": True, "message": "Connexion refusée."}
    auth.exiger_code_tablette(request, data.get("code"))
    sorte, appareil, ip = _valider(demande_id, "tablette")
    if sorte == "connexion":
        alertes.notifier("Connexion validée sur la tablette", f"{appareil}, depuis {ip}. Si ce n'est pas toi, ferme-la : "
                         "Réglages, page Accès, appareils connectés.", "attention", tags=["lock"])
    return {"ok": True, "message": "Connexion validée : " + appareil + "."}


# ---------------------------------------------------------------------------
# Reglages (session, page Acces). /api/auth/ est ferme a tous les jetons.
# ---------------------------------------------------------------------------
def _code_net(code):
    return "".join(c for c in str(code or "").upper()[:40] if c.isalnum())


def _etat():
    iso = lambda d: d.isoformat() if d else None
    r = _une("SELECT active, activee_le, essai_telephone, essai_tablette, essai_papier FROM double_auth WHERE id=1") or (False,) + (None,) * 4
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, nom, cree_le, vue_le FROM telephone_cle WHERE revoque_le IS NULL ORDER BY cree_le")
        telephones = [{"id": i, "nom": n, "cree_le": iso(c), "vue_le": iso(v)} for i, n, c, v in cur.fetchall()]
        cur.execute("SELECT count(*) FILTER (WHERE utilise_le IS NULL), count(*), max(cree_le) FROM code_secours")
        restants, total, cree = cur.fetchone()
    code = auth._etat_code()
    essais = {m: iso(d) for m, d in zip(MOYENS, r[2:])}
    manque = []
    if not telephones or not essais["telephone"]:
        manque.append("le téléphone")
    if not code["defini"] or code["bloque"] or not essais["tablette"]:
        manque.append("la tablette")
    if not restants or not essais["papier"]:
        manque.append("un code papier")
    return {"active": r[0], "activee_le": iso(r[1]), "essais": essais, "telephones": telephones, "manque": manque,
            "codes": {"restants": restants, "total": total, "cree_le": iso(cree)}, "code_tablette": code}


@router.get("/api/auth/double")
def etat(request: Request):
    acces._reserve_session(request)
    return _etat()


@router.post("/api/auth/double/lien")
def lien_telephone(request: Request, data: dict = Body(...)):
    """Code a taper dans l'appli pour relier un telephone : 5 minutes, une seule fois."""
    acces._reserve_session(request)
    auth.exiger_mot_de_passe(request, data.get("mot_de_passe") or "")
    code = f"{secrets.randbelow(10**8):08d}"
    _une("INSERT INTO double_auth (id, lien_empreinte, lien_expire) VALUES (1, %s, now() + make_interval(secs => %s)) "
         "ON CONFLICT (id) DO UPDATE SET lien_empreinte=EXCLUDED.lien_empreinte, lien_expire=EXCLUDED.lien_expire, lien_essais=0",
         (_hache(code), LIEN_S))
    return {"code": code, "minutes": LIEN_S // 60}


@router.post("/api/auth/double/codes")
def codes_papier(request: Request, data: dict = Body(...)):
    """Dix nouveaux codes, montres une seule fois. Les anciens ne marchent plus."""
    acces._reserve_session(request)
    auth.exiger_mot_de_passe(request, data.get("mot_de_passe") or "")
    codes = ["".join(secrets.choice(ALPHABET) for _ in range(12)) for _ in range(CODES_PAPIER)]
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM code_secours")
        cur.executemany("INSERT INTO code_secours (empreinte) VALUES (%s)", [(_hache(c),) for c in codes])
        conn.commit()
    _oublier_essai("papier")
    return {"codes": ["-".join((c[:4], c[4:8], c[8:])) for c in codes]}


@router.post("/api/auth/double/essai")
def essai(request: Request):
    """Demande d'essai : elle se valide comme une vraie, mais n'ouvre rien."""
    acces._reserve_session(request)
    did, numero, _ = _creer_demande(request, "essai")
    return {"id": did, "numero": numero, "reste_s": DEMANDE_S}


@router.get("/api/auth/double/essai/{demande_id}")
def essai_etat(demande_id: str, request: Request):
    acces._reserve_session(request)
    r = _une("SELECT etat, par FROM connexion_demande WHERE id=%s AND sorte='essai' AND expire > now()", (demande_id,))
    return {"etat": r[0] if r else "expiree", "par": r[1] if r else None}


@router.post("/api/auth/double/essai-papier")
def essai_papier(request: Request, data: dict = Body(...)):
    """Verifie un code recopie depuis le papier, sans l'user."""
    acces._reserve_session(request)
    if not _une("SELECT 1 FROM code_secours WHERE empreinte=%s AND utilise_le IS NULL", (_hache(_code_net(data.get("code"))),)):
        raise HTTPException(400, "Ce code n'est pas dans la dernière série, ou il a déjà servi.")
    _noter_essai("papier")
    return {"ok": True}


@router.post("/api/auth/double/activer")
def activer(request: Request, data: dict = Body(...)):
    actuelle = auth._session_actuelle(request)
    auth.exiger_mot_de_passe(request, data.get("mot_de_passe") or "")
    e = _etat()
    if e["manque"]:
        raise HTTPException(409, "À essayer d'abord : " + ", ".join(e["manque"]) + ".")
    _une("UPDATE double_auth SET active=true, activee_le=now() WHERE id=1")
    return {"ok": True, "sessions": auth._fermer_autres_sessions(actuelle)}


@router.post("/api/auth/double/eteindre")
def eteindre(request: Request, data: dict = Body(...)):
    acces._reserve_session(request)
    auth.exiger_mot_de_passe(request, data.get("mot_de_passe") or "")
    _une("UPDATE double_auth SET active=false WHERE id=1")
    alertes.notifier("Validation des connexions éteinte", "Le mot de passe suffit de nouveau pour ouvrir le hub. Si ce n'est pas "
                     "toi, change-le : Réglages, page Accès.", "attention", tags=["lock"])
    return {"ok": True}


@router.delete("/api/auth/double/telephones/{telephone_id}")
def telephone_perdu(telephone_id: int, request: Request):
    """Telephone perdu : sa cle ne valide plus rien, toutes les sessions ouvertes sur un Android et les
    notifications sont coupees. Seule la session d'ici reste."""
    actuelle = auth._session_actuelle(request)
    if not _une("UPDATE telephone_cle SET revoque_le=now() WHERE id=%s AND revoque_le IS NULL RETURNING 1", (telephone_id,)):
        raise HTTPException(404, "Ce téléphone n'est déjà plus relié.")
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM session WHERE token <> %s AND (telephone_id = %s OR appareil ILIKE '%%Android%%' OR appareil LIKE 'Appli%%')",
                    (actuelle, telephone_id))
        fermees = cur.rowcount
        cur.execute("SELECT id FROM jeton_api WHERE droits='notifications' AND revoque_le IS NULL")
        jetons = [j for (j,) in cur.fetchall()]
        conn.commit()
    auth._oublier_sessions()
    for j in jetons:
        acces.revoquer_par_id(j)
    import notifications
    notifications.reveiller()                # un telephone a l'ecoute est coupe tout de suite
    _oublier_essai("telephone")
    return {"ok": True, "sessions": fermees}


if __name__ == "__main__":
    import sys
    from db import fermer_pool, ouvrir_pool
    if sys.argv[1:] != ["eteindre"]:
        raise SystemExit("Usage : python double_auth.py eteindre")
    ouvrir_pool()
    _une("UPDATE double_auth SET active=false WHERE id=1")
    acces.noter("systeme:serveur", "CLI", "validation des connexions eteinte", 200)
    fermer_pool()
    print("Validation des connexions éteinte : le mot de passe suffit. Rallume-la dans Réglages, page Accès.")
