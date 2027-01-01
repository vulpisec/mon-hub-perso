/* sw.js — service worker de l'appli téléphone (/m).
   Garde UNIQUEMENT la « coquille » de l'appli (page, styles, scripts, polices, icônes) pour
   qu'elle s'ouvre même sans VPN. Les données (/api/...) ne sont JAMAIS mises en cache :
   rien de personnel n'est stocké sur le téléphone.
   La page elle-même : « réseau d'abord », 3 secondes au plus ; sans réponse (VPN coupé, réseau
   lent), la copie gardée s'affiche et la page dit que le hub est injoignable.
   Les scripts et styles (lot 40) portent l'empreinte de leur contenu dans leur adresse
   (« ?v=… », voir pages.py) : la copie gardée sert tout de suite, sans rien demander au hub.
   Un fichier modifié change d'adresse, donc la nouvelle version est prise aussitôt. */
"use strict";
const ATTENTE_PAGE_MS = 3000;
const VERSION = "hub-m-25";             // à changer pour forcer le renouvellement de la copie
const COQUILLE = [
  "/m/", "/m/m.css", "/m/theme.css", "/m/m.js", "/m/manifest.webmanifest",
  "/m/icone-192.png", "/m/icone-512.png",
  "/js/theme.js", "/js/dessins.js", "/js/animations.js", "/css/animations.css", "/js/ressenti.js", "/css/ressenti.css", "/js/bilan.js", "/css/bilan.css", "/js/contacts.js", "/css/contacts.css", "/js/mails.js", "/css/mails.css", "/js/navi_tout.js", "/css/navi_tout.css", "/js/messages.js", "/css/messages.css", "/js/objectifs.js", "/css/objectifs.css", "/js/menu.js", "/css/menu.css", "/js/domaine.js", "/css/domaine.css", "/js/liseuse.js", "/css/liseuse.css", "/logo.svg", "/favicon.svg", "/js/vendor/marked.min.js", "/js/vendor/purify.min.js",
  "/fonts/ile/roboto-latin-wght-normal.woff2", "/fonts/ile/jetbrains-mono-latin-wght-normal.woff2",
];

self.addEventListener("install", (ev) => {
  ev.waitUntil(
    caches.open(VERSION)
      // Une ressource absente (session expirée...) ne doit pas bloquer l'installation.
      .then((c) => Promise.all(COQUILLE.map((u) => c.add(new Request(u, { credentials: "same-origin" })).catch(() => null))))
      .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (ev) => {
  ev.waitUntil(
    caches.keys()
      .then((cles) => Promise.all(cles.filter((k) => k.startsWith("hub-m-") && k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

function aGarder(url) {
  if (url.origin !== self.location.origin) return false;
  if (url.pathname.startsWith("/api/")) return false;          // données : jamais
  return COQUILLE.includes(url.pathname);
}

const HORS_LIGNE = "<!DOCTYPE html><html lang=\"fr\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">" +
  "<title>Hub hors ligne</title></head><body style=\"margin:0;min-height:100vh;display:grid;place-items:center;background:#11171D;" +
  "color:#E4EBF1;font-family:system-ui;text-align:center;padding:24px\"><div><div style=\"font-size:40px\">📡</div>" +
  "<h1 style=\"font-size:20px;\">Hub injoignable</h1><p style=\"color:#8C9BAB\">Active le VPN, puis réessaie.</p>" +
  "<p><a href=\"/m/\" style=\"color:#E4EBF1\">Réessayer</a></p></div></body></html>";

// Page : la réponse du hub, ou une erreur après 3 s si une copie de la page est gardée
// (sans copie, on attend le hub aussi longtemps qu'il faut).
async function avecDelai(req) {
  const demande = fetch(req);
  if (!(await caches.match("/m/"))) return demande;
  demande.catch(() => {});
  return Promise.race([demande, new Promise((_, non) => setTimeout(() => non(new Error("trop long")), ATTENTE_PAGE_MS))]);
}

// Script ou style numéroté : la copie gardée d'abord ; sinon le hub, et l'ancienne version est jetée.
async function numerote(req, url) {
  const adresse = url.pathname + url.search;
  const garde = await caches.match(adresse);
  if (garde) return garde;
  try {
    const rep = await fetch(req);
    if (rep.ok && rep.type === "basic" && !rep.redirected) {
      const copie = rep.clone();
      caches.open(VERSION).then(async (c) => {
        await c.delete(url.pathname, { ignoreSearch: true });
        await c.put(adresse, copie);
      }).catch(() => {});
    }
    return rep;
  } catch (e) {
    return (await caches.match(url.pathname, { ignoreSearch: true })) || Response.error();
  }
}

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  const navigation = req.mode === "navigate";
  if (!aGarder(url) && !(navigation && url.pathname.startsWith("/m"))) return;   // le navigateur gère seul
  if (url.searchParams.has("v") && aGarder(url)) { ev.respondWith(numerote(req, url)); return; }
  ev.respondWith((async () => {
    try {
      const rep = await (navigation ? avecDelai(req) : fetch(req));
      // On ne garde que les vraies réponses (pas une redirection vers la page de connexion).
      if (aGarder(url) && rep.ok && rep.type === "basic" && !rep.redirected) {
        const copie = rep.clone();
        caches.open(VERSION).then((c) => c.put(url.pathname, copie)).catch(() => {});
      }
      return rep;
    } catch (e) {
      const garde = await caches.match(navigation ? "/m/" : url.pathname, { ignoreSearch: true });
      if (garde) return garde;
      if (navigation) return new Response(HORS_LIGNE, { headers: { "Content-Type": "text/html; charset=utf-8" } });
      return Response.error();
    }
  })());
});
