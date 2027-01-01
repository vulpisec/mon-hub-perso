"""pages.py — pages et fichiers fixes du hub (dossier static), avec adresses numerotees (lot 40).

Avant, a chaque ouverture, le navigateur redemandait au hub si chacun des ~40 scripts et
styles avait change. Maintenant, quand le hub sert index.html ou m/index.html, il ajoute a
l'adresse de chaque script et style une empreinte de son contenu :
    /js/sport.js  ->  /js/sport.js?v=3f9a1c0b72
Le navigateur garde ce fichier sans plus rien demander. Des que le fichier change sur le
disque, son empreinte change, donc son adresse aussi : la nouvelle version est prise tout
de suite, sans Ctrl+Maj+R.

Les pages .html elles-memes restent verifiees a chaque ouverture (reponse 304 si rien n'a
change). Les fichiers sur le disque ne sont jamais modifies.
"""
import hashlib
import os
import re
import threading
from urllib.parse import parse_qs

from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from starlette.staticfiles import StaticFiles

PAGES = {".": "index.html", "index.html": "index.html", "m": "m/index.html", "m/index.html": "m/index.html"}
UN_AN = "private, max-age=31536000, immutable"
_RE_FICHIER = re.compile(r'((?:src|href)=")(/[^"?#]+\.(?:js|css))(")')

_empreintes = {}                  # chemin complet -> (signature du fichier, empreinte)
_verrou = threading.Lock()


class Pages(StaticFiles):
    def _empreinte(self, rel):
        """Empreinte du contenu (relue seulement si le fichier a change), ou None s'il n'existe pas."""
        complet, st = self.lookup_path(rel)
        if st is None or not os.path.isfile(complet):
            return None
        signature = (st.st_mtime_ns, st.st_ctime_ns, st.st_size)
        with _verrou:
            connu = _empreintes.get(complet)
        if connu and connu[0] == signature:
            return connu[1]
        with open(complet, "rb") as f:
            e = hashlib.sha256(f.read()).hexdigest()[:10]
        with _verrou:
            _empreintes[complet] = (signature, e)
        return e

    def _page(self, rel):
        complet, st = self.lookup_path(rel)
        if st is None:
            return None
        with open(complet, encoding="utf-8") as f:
            html = f.read()

        def numeroter(m):
            e = self._empreinte(m.group(2).lstrip("/"))
            return m.group(1) + m.group(2) + (f"?v={e}" if e else "") + m.group(3)
        return _RE_FICHIER.sub(numeroter, html).encode("utf-8")

    async def get_response(self, path, scope):
        entetes = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if path in PAGES and scope["method"] in ("GET", "HEAD"):
            corps = await run_in_threadpool(self._page, PAGES[path])
            if corps is not None:
                marque = hashlib.sha256(corps).hexdigest()[:20]
                h = {"ETag": f'"{marque}"', "Cache-Control": "no-cache"}
                # Caddy ajoute un suffixe a l'ETag quand il compresse : on cherche la marque dedans.
                if marque in entetes.get("if-none-match", ""):
                    return Response(status_code=304, headers=h)
                return Response(corps, media_type="text/html", headers=h)
        reponse = await super().get_response(path, scope)
        if path.endswith((".js", ".css")) and reponse.status_code in (200, 304):
            v = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("v", [None])[0]
            a_jour = v is not None and v == await run_in_threadpool(self._empreinte, path)
            reponse.headers["Cache-Control"] = UN_AN if a_jour else "no-cache"
        return reponse
