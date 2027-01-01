"""auth.py — Authentification : mot de passe (PBKDF2), sessions, page de login, portier.

Lot 21 (securite) :
  - les jetons de session ne sont plus gardes en clair en base : seule leur empreinte
    SHA-256 y est (comme les jetons d'API) ;
  - PBKDF2 passe a 600 000 iterations (recommandation OWASP actuelle) : le hachage du
    mot de passe est refait automatiquement a la prochaine connexion reussie ;
  - les ecritures faites avec le cookie de session doivent venir du hub lui-meme
    (controle de l'en-tete Origin) : un autre site ne peut rien modifier a ta place ;
  - le script de la page de connexion est un fichier a part (/login.js), ce qui permettra
    d'interdire tout script ecrit dans les pages (politique CSP stricte).

Lot 46 (securite) :
  - la conversion des sessions d'avant le lot 21 est retiree (elles sont toutes expirees) :
    elle acceptait comme cookie une empreinte lue dans la base ou dans une sauvegarde ;
  - un essai de connexion est compte AVANT la verification du mot de passe : des essais
    envoyes en meme temps ne passent plus entre les mailles ;
  - le blocage general (30 echecs) ne ferme plus la porte a une adresse qui s'est deja
    connectee avec succes ces 30 derniers jours.

Lot 59 (securite) :
  - le mot de passe se change dans Reglages, page Acces ; les autres appareils sont alors deconnectes ;
  - la liste des appareils connectes, et « tout deconnecter » (telephones relies compris) ;
  - une notification part apres plusieurs essais rates ;
  - la tablette a son propre code : le mot de passe du hub ne s'y tape plus. Ce code n'ouvre que les
    reglages de la Freebox et les choix sensibles d'une fiche d'appareil (exiger_code_tablette).

Lot 69 (securite) :
  - quand la double authentification est allumee (double_auth.py), le bon mot de passe n'ouvre plus de
    session : il ouvre une demande, a valider sur le telephone, sur la tablette ou avec un code papier ;
  - « ordinateur de passage » : la session dure 4 heures au plus, et se ferme avec le navigateur.
"""
import re, time, datetime, threading, secrets, hashlib
from urllib.parse import urlsplit
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from db import connexion
from starlette.concurrency import run_in_threadpool
import acces
import alertes
import propositions

router = APIRouter()


AUTH_COOKIE = "hub_session"        # nom du cookie de session
SESSION_JOURS = 30                 # duree de connexion sans redemander le mot de passe
PASSAGE_HEURES = 4                 # la meme, sur un « ordinateur de passage » (lot 69)
MDP_MIN = 12                       # longueur minimale du mot de passe
MDP_MAX = 1024
PBKDF2_ITER = 600000               # iterations PBKDF2 (cout du hachage) — OWASP 2023

# Chemins accessibles SANS etre connecte (page de login + endpoints d'auth).
CHEMINS_PUBLICS = {
    "/login", "/login.js",
    # Lot 22 : icone d'onglet (fichier fixe, sans donnee), aussi pour la page de connexion.
    "/favicon.svg",
    "/api/auth/status", "/api/auth/setup",
    "/api/auth/login", "/api/auth/logout",
    # Lot 69 : le navigateur qui attend une validation n'a pas encore de session. Ces trois adresses ne
    # servent qu'a celui qui a donne le bon mot de passe (cookie « hub_attente »).
    "/api/auth/attente", "/api/auth/attente/telephone", "/api/auth/attente/papier",
    # Appli telephone installable (lot 19) : le navigateur charge le manifeste, les icones
    # et le service worker sans toujours envoyer le cookie. Fichiers fixes, sans aucune donnee.
    "/m/manifest.webmanifest", "/m/sw.js",
    "/m/icone-192.png", "/m/icone-512.png", "/m/icone-masquable-512.png", "/m/icone-apple-180.png",
    # Lot 30 : ecran reseau de la tablette. La page et ses fichiers sont fixes, sans aucune donnee :
    # les donnees (/api/reseau/) demandent un jeton « kiosque » ou ta session.
    "/tablette/", "/tablette/tablette.js", "/tablette/tablette.css",
    # Habillage de ces deux pages : polices (licence OFL), fond et personnage dessines, fichiers fixes.
    "/fonts/ile/roboto-latin-wght-normal.woff2", "/fonts/ile/roboto-latin-ext-wght-normal.woff2",
    "/fonts/ile/jetbrains-mono-latin-wght-normal.woff2", "/fonds/courbes.webp", "/hermes.png",
}


def _hacher_mdp(mdp, salt_hex=None, iterations=PBKDF2_ITER):
    """Retourne (salt_hex, hash_hex, iterations) pour un mot de passe."""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", mdp.encode("utf-8"), salt, iterations)
    return salt.hex(), h.hex(), iterations


def _mdp_configure():
    """Vrai si un mot de passe a deja ete defini."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM auth WHERE id=1")
        return cur.fetchone() is not None


def _definir_mdp(mdp):
    salt_hex, hash_hex, iters = _hacher_mdp(mdp)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO auth (id, algo, salt, hash, iterations) "
            "VALUES (1, 'pbkdf2_sha256', %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET "
            "algo=EXCLUDED.algo, salt=EXCLUDED.salt, hash=EXCLUDED.hash, "
            "iterations=EXCLUDED.iterations, maj=now()",
            (salt_hex, hash_hex, iters),
        )
        conn.commit()


def _verifier_mdp(mdp):
    """Vrai si le mot de passe est bon. Refait le hachage s'il date d'un reglage plus faible."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT salt, hash, iterations FROM auth WHERE id=1")
        r = cur.fetchone()
    if not r:
        return False
    salt_hex, hash_hex, iters = r
    _, calc, _ = _hacher_mdp(mdp, salt_hex, iters)
    # Comparaison a temps constant pour eviter les attaques temporelles.
    ok = secrets.compare_digest(calc, hash_hex)
    if ok and iters < PBKDF2_ITER:
        try:
            _definir_mdp(mdp)
            print(f"Mot de passe : hachage renforce ({iters} -> {PBKDF2_ITER} iterations)")
        except Exception as e:
            print("Mot de passe : renforcement du hachage impossible :", e)
    return ok


def _empreinte(token):
    """Empreinte SHA-256 d'un jeton de session : c'est elle, et elle seule, qui va en base."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _nom_appareil(request):
    """Nom lisible de l'appareil, d'apres ce que le navigateur annonce (« Chrome, Windows »)."""
    ua = request.headers.get("user-agent", "")[:400] if request else ""
    systeme = next((nom for motif, nom in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                           ("Windows", "Windows"), ("Mac OS X", "Mac"), ("Linux", "Linux")) if motif in ua), "")
    if "; wv)" in ua:
        logiciel = "Appli"
    else:
        logiciel = next((nom for motif, nom in (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                                ("Chrome/", "Chrome"), ("Safari/", "Safari")) if motif in ua), "")
    modele = re.search(r"Android [\d.]+; ([\w .+-]{2,30}?)(?: Build/|\))", ua)
    return ", ".join(x for x in (logiciel, systeme, modele.group(1) if modele else "") if x)[:80]


def _creer_session(request=None, passage=False, telephone_id=None):
    token = secrets.token_urlsafe(32)
    duree = datetime.timedelta(hours=PASSAGE_HEURES) if passage else datetime.timedelta(days=SESSION_JOURS)
    expire = datetime.datetime.now(datetime.timezone.utc) + duree
    with connexion() as conn, conn.cursor() as cur:
        # Au passage, on purge les sessions expirees.
        cur.execute("DELETE FROM session WHERE expire < now()")
        cur.execute("INSERT INTO session (token, expire, appareil, ip, passage, telephone_id, vue_le) "
                    "VALUES (%s, %s, %s, %s, %s, %s, now())",
                    (_empreinte(token), expire, _nom_appareil(request), _ip_client(request)[:64] if request else "",
                     passage, telephone_id))
        conn.commit()
    return token


# Cache des sessions valides : evite une requete en base a chaque fichier
# demande par la page. Une session reste « connue valide » 60 s au plus ;
# la deconnexion la retire immediatement.
_SESSIONS_CACHE_S = 60
_sessions_cache = {}          # empreinte -> instant (monotonic) de la derniere verification
_sessions_verrou = threading.Lock()
_sessions_retraits = 0        # change a chaque deconnexion : une verification commencee avant n'est pas gardee


def _oublier_sessions():
    global _sessions_retraits
    with _sessions_verrou:
        _sessions_retraits += 1
        _sessions_cache.clear()


def _session_valide(token, request=None):
    if not token or len(token) > 200:
        return False
    emp = _empreinte(token)
    maintenant = time.monotonic()
    with _sessions_verrou:
        vu = _sessions_cache.get(emp)
        retraits = _sessions_retraits
    if vu is not None and maintenant - vu < _SESSIONS_CACHE_S:
        return True
    with connexion() as conn, conn.cursor() as cur:
        # Lot 59 : derniere utilisation, au plus une fois par minute. Le nom de l'appareil est garde tel
        # qu'a la connexion ; une session d'avant ce lot recoit le sien ici.
        cur.execute("""
            UPDATE session SET vue_le = now(), ip = COALESCE(NULLIF(%s, ''), ip),
                               appareil = CASE WHEN appareil = '' THEN %s ELSE appareil END
            WHERE token=%s AND expire > now() RETURNING 1
        """, (_ip_client(request)[:64] if request else "", _nom_appareil(request), emp))
        ok = cur.fetchone() is not None
        conn.commit()
    with _sessions_verrou:
        if ok and retraits != _sessions_retraits:
            pass                                  # deconnectee entre-temps, peut-etre : revue a la prochaine demande
        elif ok:
            if len(_sessions_cache) > 1000:
                _sessions_cache.clear()
            _sessions_cache[emp] = maintenant
        else:
            _sessions_cache.pop(emp, None)
    return ok


def _supprimer_session(token):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM session WHERE token=%s", (_empreinte(token),))
        conn.commit()
    _oublier_sessions()


def _poser_cookie(resp, token, passage=False):
    # secure=True : le hub est desormais servi exclusivement en HTTPS (Caddy).
    resp.set_cookie(
        AUTH_COOKIE, token,
        max_age=None if passage else SESSION_JOURS * 86400,      # sans duree : oublie en fermant le navigateur
        httponly=True, secure=True, samesite="lax", path="/",
    )


METHODES_ECRITURE = ("POST", "PUT", "PATCH", "DELETE")
# Lot 39 : la page lue d'un livre est enregistree toutes les quelques secondes de lecture.
# La noter noierait le journal des actions ; un refus, lui, est note.
SANS_JOURNAL = re.compile(r"/api/livres/\d+/position")


def _meme_origine(request):
    """Vrai si une ecriture vient bien d'une page du hub.

    Les navigateurs ajoutent l'en-tete Origin aux requetes POST/PUT/PATCH/DELETE : on le
    compare a l'adresse demandee (en-tete Host, transmis tel quel par Caddy). Sans en-tete
    Origin (programme, ancien navigateur), on accepte : le cookie SameSite=Lax protege deja.
    """
    origine = request.headers.get("origin")
    if not origine:
        return True
    if origine == "null":
        return False
    hote = request.headers.get("host", "")
    try:
        return urlsplit(origine).netloc.lower() == hote.lower()
    except ValueError:
        return False


def _alertes_a_jour():
    """Une nouvelle proposition doit se voir tout de suite (cloche + notification)."""
    try:
        alertes.verifier()
    except Exception as e:
        print("Alertes : mise a jour impossible :", e)


async def portier(request: Request, call_next):
    """Bloque tout acces non authentifie, sauf la page de login et ses endpoints.

    Deux facons d'etre authentifie :
      - le cookie de session (toi, dans le navigateur) -> acteur « moi » ;
      - un jeton d'API (en-tete Authorization: Bearer hub_...) -> acteur « jeton:<nom> » ;
        les ecritures d'un jeton « proposition » sont mises en attente de validation.
    Les ecritures, les appels par jeton et les echecs sont notes au journal des actions.
    """
    chemin = request.url.path
    methode = request.method

    # Rejeu interne d'une proposition acceptee (propositions.py) : cette cle du
    # scope ASGI ne peut pas etre fournie par une requete venue du reseau.
    rejeu = request.scope.get("hub_rejeu")
    if rejeu:
        request.state.acteur = rejeu
        reponse = await call_next(request)
        await run_in_threadpool(acces.noter, rejeu, methode, chemin, reponse.status_code, "interne")
        return reponse

    ip = _ip_client(request)

    # « /m » sans barre finale : redirection RELATIVE vers « /m/ ». Celle que ferait le serveur
    # de fichiers serait absolue et en http (l'application ne voit pas le HTTPS de Caddy).
    if chemin == "/m":
        return RedirectResponse("/m/", status_code=302)
    if chemin == "/tablette":
        return RedirectResponse("/tablette/", status_code=302)

    if chemin in CHEMINS_PUBLICS:
        if methode in METHODES_ECRITURE and not _meme_origine(request):
            await run_in_threadpool(acces.noter, "origine refusee", methode, chemin, 403, ip)
            return JSONResponse({"detail": "Requête refusée : elle ne vient pas du hub."}, status_code=403)
        reponse = await call_next(request)
        # Les tentatives de connexion (reussies ou non) sont tracees, sans le mot de passe.
        if chemin in ("/api/auth/login", "/api/auth/setup") and methode == "POST":
            await run_in_threadpool(acces.noter, "connexion", methode, chemin, reponse.status_code, ip)
        return reponse

    entete = request.headers.get("authorization", "")
    if entete[:7].lower() == "bearer ":
        # --- Acces par jeton d'API ---
        infos = await run_in_threadpool(acces.verifier_jeton, entete[7:].strip())
        if not infos:
            await run_in_threadpool(acces.noter, "jeton invalide", methode, chemin, 401, ip)
            return JSONResponse({"detail": "Jeton invalide ou revoque"}, status_code=401)
        acteur = "jeton:" + infos["nom"]
        decision, motif = acces.jeton_autorise(infos, methode, chemin)
        if decision == "refus":
            await run_in_threadpool(acces.noter, acteur, methode, chemin, 403, ip)
            return JSONResponse({"detail": motif}, status_code=403)
        if decision == "proposer":
            # Ecriture d'un jeton « proposition » : enregistree, pas executee.
            corps = await request.body()
            try:
                pid, resume = await run_in_threadpool(
                    propositions.creer, infos, methode, chemin, request.url.query,
                    request.headers.get("content-type", ""), corps)
            except ValueError as e:
                await run_in_threadpool(acces.noter, acteur, methode, chemin, 413, ip)
                return JSONResponse({"detail": str(e)}, status_code=413)
            await run_in_threadpool(acces.noter, acteur, methode, chemin, 202, ip)
            await run_in_threadpool(_alertes_a_jour)
            return JSONResponse({"proposition_id": pid, "statut": "en_attente", "resume": resume,
                                 "detail": "Écriture enregistrée : elle attend la validation de l'utilisateur. "
                                           "Suivi : GET /api/propositions/" + str(pid)}, status_code=202)
        request.state.acteur = acteur
        request.state.jeton_id = infos["id"]
        request.state.jeton_droits = infos["droits"]
        reponse = await call_next(request)
        # Lot 30 : les lectures de l'ecran kiosque (toutes les 30 s) ne sont pas notees ; ses
        # ecritures (fiches d'appareils) et ses refus, si.
        # Lot 41 : meme chose pour la prise de Navi, qui note elle-meme chaque outil appele.
        silencieux = ((infos["droits"] == "kiosque" and methode in acces.METHODES_LECTURE)
                      or (infos["droits"] == "notifications" and methode in acces.METHODES_LECTURE)      # lot 58
                      or (infos["droits"] == "navi" and chemin.startswith((acces.CHEMIN_PRISE, acces.CHEMIN_RELAIS))))
        if not (silencieux and reponse.status_code < 400):
            await run_in_threadpool(acces.noter, acteur, methode, chemin, reponse.status_code, ip)
        return reponse

    # --- Acces par la session du navigateur ---
    token = request.cookies.get(AUTH_COOKIE)
    # La verification touche la base : on la fait hors de la boucle async.
    if await run_in_threadpool(_session_valide, token, request):
        if methode in METHODES_ECRITURE and not _meme_origine(request):
            await run_in_threadpool(acces.noter, "origine refusee", methode, chemin, 403, ip)
            return JSONResponse({"detail": "Requête refusée : elle ne vient pas du hub."}, status_code=403)
        request.state.acteur = "moi"
        reponse = await call_next(request)
        if (methode in METHODES_ECRITURE and chemin.startswith("/api/")
                and not (SANS_JOURNAL.fullmatch(chemin) and reponse.status_code < 400)):
            await run_in_threadpool(acces.noter, "moi", methode, chemin, reponse.status_code, ip)
        return reponse
    if chemin.startswith("/api/"):
        return JSONResponse({"detail": "Non authentifie"}, status_code=401)
    # Appli telephone : apres la connexion, on y revient (et pas sur le dashboard).
    if chemin.startswith("/m/"):
        return RedirectResponse("/login?suite=/m/", status_code=302)
    return RedirectResponse("/login", status_code=302)


# ============================================================
#  AUTHENTIFICATION — page de login + endpoints
# ============================================================
# Style « Ile » de css/theme.css, comme l'ecran de connexion du bureau. Aucun script dans la page : il est dans /login.js.
_PAGE_LOGIN = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#11171D">
<title>Connexion — Mon Hub Perso</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<style>
  @font-face{font-family:Roboto; src:url(/fonts/ile/roboto-latin-wght-normal.woff2) format("woff2"); font-weight:100 900; font-display:swap}
  @font-face{font-family:"JetBrains Mono"; src:url(/fonts/ile/jetbrains-mono-latin-wght-normal.woff2) format("woff2"); font-weight:100 800; font-display:swap}
  :root{
    color-scheme:dark; --bg:#11171D; --card:#1A222B; --line-2:#3A4856; --txt:#E4EBF1; --muted:#9DABB9;
    --accent:#4FC3A1; --accent-txt:#11171D; --err:#FF8A8A; --chiffres:"JetBrains Mono",ui-monospace,monospace;
  }
  *{box-sizing:border-box}
  html,body{height:100%}
  body{
    margin:0; color:var(--txt); font-family:Roboto,system-ui,sans-serif; display:grid; place-items:center; padding:24px;
    background:linear-gradient(rgba(13,18,23,.45),rgba(13,18,23,.45)),var(--bg) url(/fonds/courbes.webp) center/cover;
  }
  .carte{position:relative; width:100%; max-width:320px; text-align:center}
  #heure{font:400 clamp(72px,20vw,96px)/1.1 var(--chiffres); letter-spacing:-.03em; margin:0 -40px}
  #date{font:400 18px/1.4 var(--chiffres); margin:0 0 26px}
  h1{margin:0; font-weight:500; font-size:17px}
  #sous{margin:4px 0 16px; color:var(--muted); font-size:14px; min-height:18px}
  input{
    width:100%; margin-bottom:10px; padding:12px 14px; min-height:48px; text-align:center;
    background:var(--bg); border:1px solid var(--line-2); border-radius:3px;
    color:var(--txt); font:inherit; font-size:16px; outline:none;
  }
  input::placeholder{color:var(--muted)}
  input:focus{border-color:var(--accent); box-shadow:0 0 0 1px var(--accent)}
  #err{display:none; color:var(--err); font-size:14px; margin:2px 0 10px}
  button{
    width:100%; margin-top:4px; padding:12px; min-height:46px; border:none; border-radius:3px;
    background:var(--accent); color:var(--accent-txt); font:inherit; font-weight:500; font-size:15px; cursor:pointer;
  }
  button:disabled{opacity:.55; cursor:default}
  .hermes{position:absolute; left:calc(100% + 24px); top:212px; width:80px; height:64px; background:url(/hermes.png) 0 0/320px 64px;
    image-rendering:pixelated; animation:vole .5s steps(4) infinite}
  @keyframes vole{to{background-position:-320px 0}}
  @media (prefers-reduced-motion:reduce){.hermes{animation:none}}
  @media (max-width:560px){.hermes{display:none}}
  [hidden]{display:none !important}
  .case{display:flex; align-items:center; gap:9px; margin:2px 0 12px; color:var(--muted); font-size:14px; text-align:left}
  .case input{width:20px; min-height:20px; margin:0; flex:none; accent-color:var(--accent)}
  .numero{font:500 64px/1.1 var(--chiffres); color:var(--accent); letter-spacing:.06em}
  .aide{margin:10px 0 14px; color:var(--muted); font-size:14px; line-height:1.45}
  button.lien{min-height:40px; padding:6px; background:none; color:var(--muted); font-weight:400; font-size:13px; text-decoration:underline}
  .vpn{margin-top:18px; color:var(--muted); font-size:12px}
</style>
</head>
<body>
  <main class="carte">
    <div id="heure" aria-hidden="true">&nbsp;</div>
    <p id="date" aria-hidden="true">&nbsp;</p>
    <h1>Mon Hub Perso</h1>
    <p id="sous">Chargement…</p>
    <input id="mdp" type="password" placeholder="Mot de passe" aria-label="Mot de passe" autocomplete="current-password">
    <div id="confirm-ligne" hidden>
      <input id="mdp2" type="password" placeholder="Confirmer le mot de passe" aria-label="Confirmer le mot de passe" autocomplete="new-password">
    </div>
    <label id="passage-ligne" class="case" hidden><input id="passage" type="checkbox"> Ordinateur de passage (4 heures au plus)</label>
    <div id="attente" hidden>
      <div id="numero" class="numero" aria-live="polite"></div>
      <p id="attente-aide" class="aide"></p>
      <div id="attente-appli"></div>
      <button id="papier-ouvrir" class="lien" type="button">Je n'ai ni mon téléphone, ni la tablette</button>
      <div id="papier" hidden>
        <input id="papier-code" maxlength="20" placeholder="Code papier" aria-label="Code papier" autocomplete="off" autocapitalize="characters" spellcheck="false">
      </div>
    </div>
    <div id="err" role="alert"></div>
    <button id="btn" type="button">…</button>
    <button id="annuler" class="lien" type="button" hidden>Annuler</button>
    <div class="hermes" aria-hidden="true"></div>
    <div class="vpn">Accès protégé · derrière ton VPN</div>
  </main>
<script src="/login.js"></script>
</body>
</html>"""


@router.get("/login")
def page_login():
    return HTMLResponse(_PAGE_LOGIN)


@router.get("/api/auth/status")
def auth_status(request: Request):
    token = request.cookies.get(AUTH_COOKIE)
    return {"configure": _mdp_configure(), "authentifie": _session_valide(token, request)}


@router.post("/api/auth/setup")
def auth_setup(request: Request, data: dict = Body(...)):
    if _mdp_configure():
        raise HTTPException(400, "Un mot de passe est deja defini")
    mdp = (data.get("mot_de_passe") or "").strip()
    if len(mdp) < MDP_MIN:
        raise HTTPException(400, "Mot de passe trop court (12 caracteres minimum, privilegie une phrase de passe)")
    _definir_mdp(mdp)
    resp = JSONResponse({"ok": True})
    _poser_cookie(resp, _creer_session(request))
    return resp


# Freinage des essais de mot de passe (en memoire, remis a zero au redemarrage).
# Par adresse IP du client et globalement ("*"), sur une fenetre de 15 minutes :
#  - a partir du 5e echec, chaque reponse est retardee (2 s, 4 s, 8 s... 30 s max) ;
#  - au-dela de 10 echecs pour une IP (30 au total), refus net jusqu'a la fin de la fenetre.
# Une connexion reussie efface le compteur de l'IP.
# Lot 46 : l'essai est compte des son arrivee (et retire s'il reussit) ; le refus general des
# 30 echecs ne vise pas une adresse deja connue (voir _adresse_connue), qui garde sa limite de 10.
ESSAIS_FENETRE_S = 15 * 60
ESSAIS_LIBRES = 4
ESSAIS_MAX_IP = 10
ESSAIS_MAX_TOTAL = 30
# Lot 59 : a partir du 5e echec, une notification part (une par heure au plus et par sorte d'essai).
ESSAIS_PREVENIR = 5
PREVENIR_S = 3600
_prevenu = {}                 # sorte d'essai -> instant (monotonic) de la derniere notification
_echecs = {}                  # cle -> liste d'instants (monotonic) d'echec
_echecs_verrou = threading.Lock()


def _ip_client(request):
    # Caddy transmet l'adresse reelle du client dans X-Forwarded-For.
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "?"


def _echecs_recents(cle, maintenant):
    liste = [t for t in _echecs.get(cle, []) if maintenant - t < ESSAIS_FENETRE_S]
    if liste:
        _echecs[cle] = liste
    else:
        _echecs.pop(cle, None)
    return len(liste)


def _adresse_connue(ip):
    """Vrai si cette adresse s'est deja connectee avec le bon mot de passe ces 30 derniers jours (journal)."""
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM journal_action WHERE acteur='connexion' AND chemin='/api/auth/login' "
                    "AND statut=200 AND ip=%s AND quand > now() - make_interval(days => %s) LIMIT 1",
                    (ip[:64], SESSION_JOURS))
        return cur.fetchone() is not None


def _retirer_essai(cles, instant, reussi=False):
    """Retire l'essai compte a l'arrivee ; une reussite remet aussi le compteur de l'adresse a zero."""
    with _echecs_verrou:
        for cle in cles:
            if instant in _echecs.get(cle, []):
                _echecs[cle].remove(instant)
        if reussi:
            _echecs.pop(cles[0], None)


def _prevenir(sorte, titre, texte):
    """Notification sur le telephone, une par heure au plus pour une meme sorte. Ne leve jamais d'exception."""
    maintenant = time.monotonic()
    with _echecs_verrou:
        if sorte in _prevenu and maintenant - _prevenu[sorte] < PREVENIR_S:
            return
        _prevenu[sorte] = maintenant
    ok, _ = alertes.notifier(titre, texte, "attention", tags=["lock"])
    if ok:
        acces.noter("systeme:connexion", "NOTIF", "notification : " + titre.lower(), 200)


def _exiger(request, secret, verifier, tablette=False):
    """Freinage commun aux deux secrets (mot de passe du hub, code de la tablette), comptes a part.
    Leve 401 (faux) ou 429 (trop d'essais)."""
    ip = _ip_client(request)
    cles = ("tablette:" + ip, "tablette:*") if tablette else (ip, "*")
    quoi = "Code de la tablette" if tablette else "Mot de passe"
    maintenant = time.monotonic()
    with _echecs_verrou:
        n_ip = _echecs_recents(cles[0], maintenant)
        n_total = _echecs_recents(cles[1], maintenant)
        # Compte tout de suite : un essai envoye en meme temps voit deja celui-ci.
        if n_ip < ESSAIS_MAX_IP:
            for cle in cles:
                _echecs.setdefault(cle, []).append(maintenant)
    if n_ip >= ESSAIS_MAX_IP:
        print(f"{quoi} refuse (trop d'essais) depuis {ip}")
        raise HTTPException(429, "Trop d'essais infructueux. Réessaie dans 15 minutes.")
    try:
        if n_total >= ESSAIS_MAX_TOTAL and not _adresse_connue(ip):
            print(f"{quoi} refuse (trop d'essais au total) depuis {ip}")
            raise HTTPException(429, "Trop d'essais infructueux. Réessaie dans 15 minutes.")
        if not isinstance(secret, str) or len(secret) > MDP_MAX:
            secret = ""
        bon = verifier(secret)
    except Exception:
        # Refus sans verification, ou base injoignable : ce n'est pas un mauvais mot de passe.
        _retirer_essai(cles, maintenant)
        raise
    if not bon:
        n = max(n_ip, n_total) + 1
        print(f"{quoi} faux depuis {ip} ({n_ip + 1} echec(s) en 15 min)")
        if n >= ESSAIS_PREVENIR:
            _prevenir("tablette" if tablette else "connexion",
                      "Essais ratés sur la tablette" if tablette else "Essais de connexion ratés",
                      f"{quoi} : {n} essais ratés en 15 minutes, le dernier depuis {ip}. Si ce n'est pas toi, "
                      "regarde Réglages, page Accès : le journal, et les appareils connectés.")
        if n > ESSAIS_LIBRES:
            time.sleep(min(30, 2 ** (n - ESSAIS_LIBRES)))
        raise HTTPException(401, "Code de la tablette incorrect" if tablette else "Mot de passe incorrect")
    _retirer_essai(cles, maintenant, reussi=True)


def exiger_mot_de_passe(request, mdp):
    """Verifie le mot de passe du hub, avec le freinage des essais. Leve 401 (faux) ou 429 (trop d'essais).
    Sert a la connexion et aux reglages sensibles de la page Acces : leurs essais sont comptes ensemble."""
    _exiger(request, mdp, lambda m: _mdp_configure() and _verifier_mdp(m))


# ---------------------------------------------------------------------------
# Lot 59 : code de la tablette. Il ne connecte a rien : il confirme un reglage, une demande a la fois.
# Il est court, donc bloque apres 20 essais rates de suite, meme etales sur des mois ou apres un
# redemarrage (compteur en base) : il faut alors en choisir un autre dans les Reglages.
# ---------------------------------------------------------------------------
CODE_ESSAIS_MAX = 20
RE_CODE = re.compile(r"[0-9]{6,12}")
CODE_ABSENT = "Choisis d'abord un code pour la tablette : sur ton PC, dans Réglages, page Accès."
CODE_BLOQUE = "Code bloqué après trop d'essais ratés. Choisis-en un autre sur ton PC, dans Réglages, page Accès."


def _verifier_code(code):
    with connexion() as conn, conn.cursor() as cur:
        # Compte avant de verifier : des essais envoyes en meme temps ne passent pas entre les mailles.
        cur.execute("UPDATE code_tablette SET essais = essais + 1 WHERE id=1 AND essais < %s "
                    "RETURNING salt, hash, iterations, essais", (CODE_ESSAIS_MAX,))
        r = cur.fetchone()
        conn.commit()
    if not r:
        raise HTTPException(409, CODE_BLOQUE)
    salt, attendu, iterations, essais = r
    if secrets.compare_digest(_hacher_mdp(code, salt, iterations)[1], attendu):
        with connexion() as conn, conn.cursor() as cur:
            cur.execute("UPDATE code_tablette SET essais = 0 WHERE id=1 AND hash=%s", (attendu,))
            conn.commit()
        return True
    if essais == CODE_ESSAIS_MAX:
        _prevenir("code bloque", "Code de la tablette bloqué",
                  f"{CODE_ESSAIS_MAX} essais ratés de suite. Rien n'a été changé. Pour t'en servir à nouveau, "
                  "choisis un autre code dans Réglages, page Accès.")
    return False


def _etat_code():
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT maj, essais >= %s FROM code_tablette WHERE id=1", (CODE_ESSAIS_MAX,))
        r = cur.fetchone()
    return {"defini": bool(r), "bloque": bool(r and r[1]), "depuis": r[0].isoformat() if r else None}


def exiger_code_tablette(request, code):
    """Verifie le code de la tablette. Leve 409 (pas de code, ou bloque), 401 (faux ou absent) ou 429 (trop d'essais)."""
    etat = _etat_code()
    if not etat["defini"]:
        raise HTTPException(409, CODE_ABSENT)
    if etat["bloque"]:
        raise HTTPException(409, CODE_BLOQUE)
    if code in (None, ""):
        raise HTTPException(401, "Tape le code de la tablette.")       # rien de tape : pas un essai
    _exiger(request, code, _verifier_code, tablette=True)


@router.post("/api/auth/login")
def auth_login(request: Request, data: dict = Body(...)):
    exiger_mot_de_passe(request, data.get("mot_de_passe") or "")
    passage = data.get("passage") is True
    import double_auth                       # ici : double_auth importe ce module
    if double_auth.active():
        return double_auth.attendre(request, passage)
    return ouvrir_session(request, passage)


def ouvrir_session(request, passage=False, telephone_id=None):
    resp = JSONResponse({"ok": True, "etat": "ouverte"})
    _poser_cookie(resp, _creer_session(request, passage, telephone_id), passage)
    return resp


@router.post("/api/auth/logout")
def auth_logout(request: Request):
    token = request.cookies.get(AUTH_COOKIE)
    if token:
        _supprimer_session(token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(AUTH_COOKIE, path="/")
    return resp


# ============================================================
#  Lot 59 : mot de passe, appareils connectes, code de la tablette
#  (page Acces des Reglages ; /api/auth/ est ferme a tous les jetons)
# ============================================================
def _session_actuelle(request):
    acces._reserve_session(request)          # le portier l'exige deja
    return _empreinte(request.cookies.get(AUTH_COOKIE) or "")


def _fermer_autres_sessions(actuelle):
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM session WHERE token <> %s AND expire > now()", (actuelle,))
        n = cur.rowcount
        conn.commit()
    _oublier_sessions()
    return n


@router.get("/api/auth/connexions")
def connexions_liste(request: Request):
    """Appareils connectes, le plus recemment utilise d'abord, et l'etat du code de la tablette."""
    actuelle = _session_actuelle(request)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, appareil, ip, cree, vue_le, token = %s, passage FROM session WHERE expire > now() "
                    "ORDER BY token = %s DESC, vue_le DESC NULLS LAST, cree DESC", (actuelle, actuelle))
        lignes = cur.fetchall()
        cur.execute("SELECT count(*) FROM jeton_api WHERE droits='notifications' AND revoque_le IS NULL")
        telephones = cur.fetchone()[0]
    return {"sessions": [{"id": r[0], "appareil": r[1], "ip": r[2], "cree": r[3].isoformat(),
                          "vue_le": r[4].isoformat() if r[4] else None, "ici": r[5], "passage": r[6]} for r in lignes],
            "telephones": telephones, "code": _etat_code()}


@router.delete("/api/auth/connexions/{session_id}")
def connexions_fermer(session_id: int, request: Request):
    actuelle = _session_actuelle(request)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM session WHERE id=%s AND token <> %s", (session_id, actuelle))
        n = cur.rowcount
        conn.commit()
    _oublier_sessions()
    if not n:
        raise HTTPException(404, "Cet appareil n'est plus connecté.")
    return {"ok": True}


@router.post("/api/auth/tout-deconnecter")
def tout_deconnecter(request: Request):
    """Ferme toutes les sessions sauf celle-ci et retire l'acces aux notifications des telephones.
    La tablette et les programmes ont leur jeton, a retirer un par un dans la carte des jetons."""
    fermees = _fermer_autres_sessions(_session_actuelle(request))
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM jeton_api WHERE droits='notifications' AND revoque_le IS NULL")
        jetons = [r[0] for r in cur.fetchall()]
    telephones = sum(1 for j in jetons if acces.revoquer_par_id(j))
    if telephones:
        import notifications
        notifications.reveiller()            # un telephone a l'ecoute est coupe tout de suite
    return {"sessions": fermees, "telephones": telephones}


@router.post("/api/auth/mot-de-passe")
def changer_mot_de_passe(request: Request, data: dict = Body(...)):
    actuelle = _session_actuelle(request)
    nouveau = data.get("nouveau")
    if not isinstance(nouveau, str) or not MDP_MIN <= len(nouveau) <= MDP_MAX:
        raise HTTPException(400, "Le nouveau mot de passe doit faire au moins 12 caractères (une phrase, par exemple).")
    if nouveau != nouveau.strip():
        raise HTTPException(400, "Le nouveau mot de passe ne peut pas commencer ou finir par une espace.")
    if nouveau.isdigit():
        raise HTTPException(400, "Le nouveau mot de passe ne peut pas être fait seulement de chiffres.")
    exiger_mot_de_passe(request, data.get("actuel") or "")
    if nouveau == data.get("actuel"):
        raise HTTPException(400, "C'est déjà ton mot de passe.")
    _definir_mdp(nouveau)
    return {"ok": True, "sessions": _fermer_autres_sessions(actuelle)}


@router.post("/api/auth/code-tablette")
def choisir_code_tablette(request: Request, data: dict = Body(...)):
    _session_actuelle(request)
    code = data.get("code")
    if not isinstance(code, str) or not RE_CODE.fullmatch(code):
        raise HTTPException(400, "Le code doit faire 6 à 12 chiffres.")
    if len(set(code)) < 3 or code in "01234567890123" or code in "98765432109876":
        raise HTTPException(400, "Ce code est trop facile à deviner : choisis-en un autre.")
    exiger_mot_de_passe(request, data.get("mot_de_passe") or "")
    if code == data.get("mot_de_passe"):
        raise HTTPException(400, "Le code doit être différent du mot de passe du hub.")
    sel, hache, iterations = _hacher_mdp(code)
    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO code_tablette (id, salt, hash, iterations) VALUES (1, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET salt=EXCLUDED.salt, hash=EXCLUDED.hash, iterations=EXCLUDED.iterations,
                                           essais=0, maj=now()
        """, (sel, hache, iterations))
        conn.commit()
    return {"ok": True, "code": _etat_code()}
