/* =========================================================
   liseuse.js — livres EPUB (lot 39), appli téléphone (/m) ET hub complet.

   Liseuse.bibliotheque(zone, { pleinEcran }) : la liste des livres (ajout, reprise, corbeille).
   Liseuse.ouvrir(id, { pleinEcran, surFermeture }) : la lecture, par-dessus toute la page.

   Le contenu d'un livre n'est pas sûr : chaque chapitre est analysé hors de la page, nettoyé par
   DOMPurify, débarrassé de toute ressource extérieure, puis affiché dans un « shadow DOM » (ses
   styles ne débordent pas sur le hub, ceux du hub ne le déforment pas). De la mise en forme de
   l'éditeur, seules les propriétés de STYLES_GARDES sont reprises.

   Rien du livre n'est gardé sur l'appareil : les chapitres restent en mémoire, le temps de la
   lecture. Le navigateur retient seulement les réglages d'affichage et, si le hub est injoignable,
   la dernière page lue (numéro et date), envoyée dès que possible.
   ========================================================= */
(function () {
  "use strict";
  const CLE_REGLAGES = "hub-liseuse", CLE_ATTENTE = "hub-liseuse-attente";
  const VEILLE_MS = 10 * 60 * 1000;           // écran gardé allumé 10 min après la dernière page tournée
  const PRECHARGE_MAX = 8e6;                  // caractères : au-delà, le livre n'est pas chargé en entier d'avance

  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function lireStockage(cle) { try { return JSON.parse(localStorage.getItem(cle)) || {}; } catch (e) { return {}; } }
  function ecrireStockage(cle, v) { try { localStorage.setItem(cle, JSON.stringify(v)); } catch (e) { /* stockage indisponible */ } }

  async function api(url, options) {
    let r;
    try { r = await fetch(url, options); }
    catch (e) { const err = new Error("Hub injoignable (VPN actif ?)"); err.reseau = true; throw err; }
    if (r.status === 401) { location.href = "/login" + (location.pathname.startsWith("/m") ? "?suite=/m/" : ""); throw new Error("Session expirée"); }
    let d = null;
    try { d = await r.json(); } catch (e) { /* réponse sans JSON */ }
    if (!r.ok) { const err = new Error(d && typeof d.detail === "string" ? d.detail : "Erreur " + r.status); err.reseau = r.status >= 502; throw err; }
    return d;
  }
  const json = (methode, corps, plus) => Object.assign({ method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) }, plus);

  // ------------------------------------------------------------------ place dans le livre
  // La place est d'abord notée ici, puis effacée une fois reçue par le hub.
  function noterAttente(id, pos) { const a = lireStockage(CLE_ATTENTE); a[id] = pos; ecrireStockage(CLE_ATTENTE, a); }
  function oublierAttente(id, le) {
    const a = lireStockage(CLE_ATTENTE);
    if (a[id] && (!le || a[id].le === le)) { delete a[id]; ecrireStockage(CLE_ATTENTE, a); }
  }
  async function envoyerPosition(id, pos, differee) {
    const corps = { chapitre: pos.chapitre, caractere: pos.caractere, pourcent: pos.pourcent };
    if (differee) corps.le = pos.le;
    try {
      const r = await api("/api/livres/" + id + "/position", json("PUT", corps, { keepalive: true }));
      oublierAttente(id, pos.le);
      return r;
    } catch (e) {
      if (!e.reseau) oublierAttente(id, pos.le);     // livre supprimé entre-temps : inutile d'insister
      return null;
    }
  }
  async function viderAttente() {
    const a = lireStockage(CLE_ATTENTE);
    for (const id of Object.keys(a)) await envoyerPosition(id, a[id], true);
  }

  // ------------------------------------------------------------------ nettoyage d'un chapitre
  const STYLES_GARDES = ["font-style", "font-weight", "font-variant", "font-variant-caps", "text-align", "text-indent", "text-transform",
    "text-decoration-line", "vertical-align", "letter-spacing", "list-style-type", "white-space", "clear", "float", "display", "font-size",
    "margin-top", "margin-right", "margin-bottom", "margin-left", "padding-top", "padding-right", "padding-bottom", "padding-left", "width",
    "border-collapse", "border-top-style", "border-bottom-style", "border-top-width", "border-bottom-width"];
  const DISPLAY_GARDES = ["none", "block", "inline", "inline-block", "list-item", "table", "table-row", "table-cell"];

  function styleSur(style, racine) {
    const out = [];
    for (const p of STYLES_GARDES) {
      const v = style.getPropertyValue(p).trim();
      if (!v || /url\(|expression|var\(/i.test(v)) continue;
      if (p === "display" && !DISPLAY_GARDES.includes(v)) continue;
      if (p === "font-size" && (racine || !/^[\d.]+(em|%)$|^(smaller|larger)$/.test(v))) continue;   // la taille reste celle choisie
      if (/^(margin|padding|width)/.test(p) && (racine || /^-|vw|vh|rem/.test(v))) continue;
      if (p === "width" && !/%$/.test(v)) continue;
      if (/^(margin|padding)-(left|right)/.test(p) && parseFloat(v) > (/%$/.test(v) ? 25 : /em$/.test(v) ? 5 : 60)) continue;
      out.push(p + ":" + v);
    }
    return out.join(";");
  }

  function reglesSures(css) {
    let feuille;
    try { feuille = new CSSStyleSheet(); feuille.replaceSync(css); } catch (e) { return ""; }
    const out = [];
    for (const r of feuille.cssRules) {
      if (!(r instanceof CSSStyleRule)) continue;              // ni police, ni import, ni règle d'écran
      const sel = r.selectorText.replace(/(^|[\s,>+~])(html|body)(?![\w-])/gi, "$1.livre");
      if (/:host|::slotted|::part/i.test(sel)) continue;
      const corps = styleSur(r.style, /\.livre\s*(,|$)/.test(sel));
      if (corps) out.push(sel + "{" + corps + "}");
    }
    return out.join("\n");
  }

  function resoudre(base, lien) {
    const i = lien.indexOf("#");
    let chemin = i < 0 ? lien : lien.slice(0, i), ancre = i < 0 ? "" : lien.slice(i + 1);
    try { chemin = decodeURIComponent(chemin); } catch (e) { /* « % » isolé */ }
    try { ancre = decodeURIComponent(ancre); } catch (e) { /* idem */ }
    if (!chemin) return { chemin: base, ancre: ancre };
    const morceaux = chemin.startsWith("/") ? [] : base.split("/").slice(0, -1);
    for (const m of chemin.split("/")) {
      if (m === "..") morceaux.pop();
      else if (m && m !== ".") morceaux.push(m);
    }
    return { chemin: morceaux.join("/"), ancre: ancre };
  }
  const EXTERIEUR = /^[a-z][a-z0-9+.-]*:|^\/\//i;

  function analyserPage(texte) {
    let doc = new DOMParser().parseFromString(texte, "application/xhtml+xml");
    if (doc.getElementsByTagName("parsererror").length || !doc.querySelector("body")) {
      // XHTML imparfait : lu comme du HTML, où « <a id="x"/> » n'est pas une balise fermée.
      const ferme = texte.replace(/<\?xml[^>]*\?>/, "").replace(/<(a|title|script|style|p|div|span|i|b|em|strong|td|th|li|h[1-6]|section)(\s[^<>]*)?\/>/gi, "<$1$2></$1>");
      doc = new DOMParser().parseFromString(ferme, "text/html");
    }
    return doc;
  }

  // Renvoie { noeuds (fragment inerte), styles (adresses), css (blocs <style>), classe }.
  function nettoyer(texte, chemin, prefixe) {
    const doc = analyserPage(texte);
    const styles = [], css = [];
    doc.querySelectorAll("link[href]").forEach((l) => {
      const h = l.getAttribute("href");
      if (/stylesheet/i.test(l.getAttribute("rel") || "") && !EXTERIEUR.test(h)) styles.push(resoudre(chemin, h).chemin);
    });
    doc.querySelectorAll("style").forEach((s) => css.push(s.textContent));

    // Document HTML inerte : rien ne s'y charge ni ne s'y exécute.
    const inerte = document.implementation.createHTMLDocument("");
    const corps = inerte.createElement("div");
    Array.from(doc.body ? doc.body.childNodes : []).forEach((n) => corps.appendChild(inerte.importNode(n, true)));
    // Couvertures : <svg><image/></svg> devient une image simple.
    corps.querySelectorAll("svg").forEach((svg) => {
      const im = svg.querySelector("image");
      const h = im && (im.getAttribute("href") || im.getAttribute("xlink:href") || im.getAttributeNS("http://www.w3.org/1999/xlink", "href"));
      if (!h) return;
      const img = inerte.createElement("img");
      img.setAttribute("src", h);
      svg.replaceWith(img);
    });

    const propre = window.DOMPurify.sanitize(corps.innerHTML, {
      USE_PROFILES: { html: true, svg: true, mathMl: true }, SANITIZE_DOM: false, WHOLE_DOCUMENT: false,
      FORBID_TAGS: ["style", "form", "input", "button", "select", "textarea", "audio", "video", "source", "track", "dialog", "image", "map", "area"],
      FORBID_ATTR: ["srcset", "poster", "background", "contenteditable", "popover", "popovertarget", "tabindex", "autofocus"],
    });
    const net = new DOMParser().parseFromString("<body>" + propre, "text/html");
    net.body.querySelectorAll("*").forEach((el) => {
      if (el.hasAttribute("style")) {
        const s = styleSur(el.style, false);
        if (s) el.setAttribute("style", s); else el.removeAttribute("style");
      }
      for (const a of Array.from(el.attributes)) {
        const n = a.name.toLowerCase();
        if (n.startsWith("data-")) el.removeAttribute(a.name);
        else if (/url\(/i.test(a.value) && !/url\(\s*['"]?#/i.test(a.value)) el.removeAttribute(a.name);
        else if ((n === "href" || n === "xlink:href") && el.tagName.toLowerCase() !== "a" && !a.value.startsWith("#")) el.removeAttribute(a.name);
      }
      if (el.tagName === "IMG") {
        const src = el.getAttribute("src") || "";
        el.removeAttribute("src");
        if (/^data:image\/(png|jpe?g|gif|webp);/i.test(src)) el.setAttribute("src", src);
        else if (src && !EXTERIEUR.test(src)) el.setAttribute("src", prefixe + resoudre(chemin, src).chemin.split("/").map(encodeURIComponent).join("/"));
        else el.remove();
      } else if (el.hasAttribute("src")) el.removeAttribute("src");
      if (el.tagName === "A") {
        const h = el.getAttribute("href");
        el.removeAttribute("target");
        if (h == null) return;
        if (!EXTERIEUR.test(h)) {
          const c = resoudre(chemin, h);
          el.setAttribute("href", "#");
          el.setAttribute("data-chemin", c.chemin);
          el.setAttribute("data-ancre", c.ancre);
        } else if (/^(https?|mailto):/i.test(h)) { el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer"); }
        else el.removeAttribute("href");
      }
    });
    return { corps: net.body, styles: styles, css: css, classe: (doc.body && doc.body.getAttribute("class")) || "" };
  }

  // ------------------------------------------------------------------ réglages d'affichage
  const TAILLES = [14, 15, 16, 17, 18, 19, 20, 22, 24, 26, 29, 32];
  const THEMES = { sepia: { nom: "Sépia", barre: "#EDE3D1" }, blanc: { nom: "Blanc", barre: "#FFFFFF" }, nuit: { nom: "Nuit", barre: "#121212" } };
  const POLICES = { livre: { nom: "Livre", css: 'Georgia,"Noto Serif","Times New Roman",serif' }, simple: { nom: "Simple", css: '"Segoe UI",system-ui,sans-serif' } };
  const INTERLIGNES = { serre: { nom: "Serré", v: 1.35 }, normal: { nom: "Normal", v: 1.55 }, large: { nom: "Large", v: 1.8 } };
  const MARGES = { fines: { nom: "Fines", v: 14 }, normales: { nom: "Normales", v: 24 }, larges: { nom: "Larges", v: 40 } };
  function reglages() {
    const r = lireStockage(CLE_REGLAGES);
    const sur = (t, v, d) => Object.prototype.hasOwnProperty.call(t, v) ? v : d;
    return { taille: TAILLES.includes(r.taille) ? r.taille : 18,
             theme: sur(THEMES, r.theme, "nuit"),
             police: sur(POLICES, r.police, "livre"), interligne: sur(INTERLIGNES, r.interligne, "normal"), marge: sur(MARGES, r.marge, "normales") };
  }

  // « :where » : ces styles de base cèdent toujours devant ceux du livre.
  const STYLE_PAGE = `
    :host{display:block;position:absolute;inset:0;overflow:hidden}
    .vue{position:absolute;inset:0;overflow:hidden}
    .flux{height:100%;column-fill:auto;will-change:transform}
    .flux.anime{transition:transform .2s ease-out}
    @media (prefers-reduced-motion:reduce){.flux.anime{transition:none}}
    .livre{overflow-wrap:break-word;hyphens:auto;-webkit-hyphens:auto;text-align:justify}
    :where(.livre) *{max-width:100%;box-sizing:border-box}
    :where(.livre) p{margin:0 0 .35em;text-indent:1.2em;orphans:2;widows:2}
    :where(.livre) h1,:where(.livre) h2,:where(.livre) h3,:where(.livre) h4,:where(.livre) h5,:where(.livre) h6{line-height:1.25;text-align:left;hyphens:none;-webkit-hyphens:none;break-after:avoid;margin:1.2em 0 .7em}
    :where(.livre) h1{font-size:1.6em}:where(.livre) h2{font-size:1.4em}:where(.livre) h3{font-size:1.2em}:where(.livre) h4,:where(.livre) h5,:where(.livre) h6{font-size:1.05em}
    :where(.livre) blockquote{margin:1em 1.4em}
    :where(.livre) ul,:where(.livre) ol{padding-left:1.4em;margin:.6em 0}
    :where(.livre) hr{border:0;border-top:1px solid currentColor;opacity:.35;width:30%;margin:1.4em auto}
    :where(.livre) pre{white-space:pre-wrap;font-size:.85em}
    :where(.livre) table{border-collapse:collapse;font-size:.85em}
    :where(.livre) td,:where(.livre) th{border:1px solid color-mix(in srgb,currentColor 30%,transparent);padding:.25em .5em;text-align:left}
    :where(.livre) sup,:where(.livre) sub{line-height:0}`;
  const STYLE_FIN = `
    .livre img,.livre svg{max-width:100% !important;max-height:var(--h) !important;height:auto;object-fit:contain;break-inside:avoid}
    .livre p:has(> img){text-indent:0}
    .livre a{color:inherit;text-decoration:underline;text-decoration-color:color-mix(in srgb,currentColor 45%,transparent);text-underline-offset:.15em}
    .livre a:not([href]){text-decoration:none}
    .fin{display:inline-block;width:0;height:0}`;

  // ================================================================== LECTURE
  let ouverte = null;                         // la lecture en cours (une seule à la fois)

  function ouvrir(id, options) {
    options = options || {};
    if (ouverte) return;
    const L = { id: id, opt: options, r: reglages(), chapitre: 0, page: 0, pages: 1, car: 0, textes: new Map(), feuilles: new Map(), tour: 0, noeuds: [], total: 0 };
    ouverte = L;
    const focusAvant = document.activeElement;

    const z = document.createElement("div");
    z.className = "lz";
    z.setAttribute("role", "dialog"); z.setAttribute("aria-modal", "true"); z.setAttribute("aria-label", "Lecture");
    z.tabIndex = -1;
    z.innerHTML =
      '<div class="lz-zone"><div class="lz-hote"></div></div>' +
      '<div class="lz-attente" role="status">Ouverture du livre…</div>' +
      '<div class="lz-ligne"><span class="lz-ou"></span><span class="lz-pc"></span></div>' +
      '<header class="lz-barre haut"><button type="button" data-a="fermer" aria-label="Fermer le livre">‹</button><b class="lz-titre"></b>' +
        '<button type="button" data-a="sommaire" aria-label="Sommaire">☰</button><button type="button" data-a="reglages" aria-label="Affichage du texte">Aa</button>' +
        '<button type="button" data-a="ecran" aria-label="Plein écran">⛶</button></header>' +
      '<footer class="lz-barre bas"><div class="lz-chap"></div><div class="lz-nav"><button type="button" data-a="avant" aria-label="Page précédente">‹</button>' +
        '<input type="range" class="lz-curseur" min="0" max="1000" step="1" value="0" aria-label="Avancement dans le livre">' +
        '<button type="button" data-a="apres" aria-label="Page suivante">›</button></div></footer>' +
      '<button type="button" class="lz-revenir" data-a="revenir" hidden>↩ Revenir où j\'étais</button>' +
      '<div class="lz-panneau" hidden></div>';
    document.body.appendChild(z);
    const q = (s) => z.querySelector(s);
    const zone = q(".lz-zone"), attente = q(".lz-attente"), panneau = q(".lz-panneau");
    const racine = q(".lz-hote").attachShadow({ mode: "open" });
    racine.innerHTML = "<style>" + STYLE_PAGE + '</style><style class="editeur"></style><style>' + STYLE_FIN + '</style><div class="vue"><div class="flux"><div class="livre"></div></div></div>';
    const flux = racine.querySelector(".flux");
    let livre = racine.querySelector(".livre");
    document.documentElement.classList.add("lz-ouverte");
    z.focus({ preventScroll: true });

    // ---------- plein écran, écran allumé, bouton retour du téléphone
    const enPleinEcran = () => document.fullscreenElement === z;
    const possible = !!z.requestFullscreen;
    q('[data-a="ecran"]').hidden = !possible;
    function pleinEcran() { if (possible) z.requestFullscreen({ navigationUI: "hide" }).catch(() => {}); }
    if (options.pleinEcran) pleinEcran();     // tout de suite : le navigateur l'exige pendant l'appui
    let verrou = null, minuterieVeille = null;
    async function garderAllume() {
      clearTimeout(minuterieVeille);
      minuterieVeille = setTimeout(relacher, VEILLE_MS);
      if (verrou || !navigator.wakeLock) return;
      try {
        const v = await navigator.wakeLock.request("screen");
        if (ouverte !== L || verrou) { v.release(); return; }
        verrou = v; v.addEventListener("release", () => { if (verrou === v) verrou = null; });
      } catch (e) { /* batterie faible ou refus : l'écran s'éteindra normalement */ }
    }
    function relacher() { clearTimeout(minuterieVeille); if (verrou) { const v = verrou; verrou = null; v.release().catch(() => {}); } }
    history.pushState({ liseuse: true }, "");

    // ---------- barres
    const barres = (v) => z.classList.toggle("barres", v);
    function theme() {
      z.dataset.theme = L.r.theme;
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) { if (L.couleurAvant == null) L.couleurAvant = meta.content; meta.content = THEMES[L.r.theme].barre; }
    }
    theme();
    // À l'ouverture, les barres se montrent un instant : on sait qu'elles existent.
    barres(true);
    L.minuterieBarres = setTimeout(() => { if (panneau.hidden) barres(false); }, 3500);

    // ---------- mise en page (colonnes)
    function disposer() {
      const l = zone.clientWidth, h = zone.clientHeight;
      const colonnes = l >= 1000 && l > h ? 2 : 1;
      let marge = MARGES[L.r.marge].v * (l >= 700 ? 1.5 : 1);
      marge = Math.round(Math.max(marge, (l / colonnes - L.r.taille * 38) / 2));    // ligne de 38 fois la taille au plus
      L.largeur = l; L.marge = marge; L.ecart = 2 * marge;
      flux.style.cssText = "margin-left:" + marge + "px;width:" + (l - 2 * marge) + "px;column-count:" + colonnes + ";column-gap:" + L.ecart + "px;--h:" + h + "px;" +
        "font-family:" + POLICES[L.r.police].css + ";font-size:" + L.r.taille + "px;line-height:" + INTERLIGNES[L.r.interligne].v;
      L.pages = Math.max(1, pageDe(racine.querySelector(".fin")) + 1);
    }
    const pageX = (x) => Math.max(0, Math.floor((x - flux.getBoundingClientRect().left + 1) / L.largeur));
    function pageDe(el) { return el ? pageX(el.getBoundingClientRect().left) : 0; }
    function placer(anime) {
      flux.classList.toggle("anime", !!anime);
      flux.style.transform = "translateX(" + (-L.page * L.largeur) + "px)";
      afficherPlace();
    }

    // ---------- texte <-> page
    function listerTexte() {
      L.noeuds = []; L.total = 0;
      const w = document.createTreeWalker(livre, NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode()) {
        if (!n.data.trim()) continue;
        L.noeuds.push({ n: n, debut: L.total });
        L.total += n.data.length;
      }
    }
    const plage = document.createRange();
    function pageCaractere(n, i) {            // page du caractère i, ou du premier visible après lui
      plage.setStart(n, i); plage.setEnd(n, n.data.length);
      const r = plage.getClientRects();
      return r.length ? pageX(r[0].left) : null;
    }
    function pageDuTexte(car) {
      let k = 0;
      for (let a = 0, b = L.noeuds.length - 1; a <= b;) { const m = (a + b) >> 1; if (L.noeuds[m].debut <= car) { k = m; a = m + 1; } else b = m - 1; }
      for (let i = k; i < L.noeuds.length; i++) {
        const p = pageCaractere(L.noeuds[i].n, i === k ? Math.min(Math.max(car - L.noeuds[i].debut, 0), L.noeuds[i].n.data.length - 1) : 0);
        if (p != null) return Math.min(p, L.pages - 1);
      }
      return 0;
    }
    function texteDeLaPage(page) {            // premier caractère affiché sur la page
      if (page <= 0) return 0;
      let a = 0, b = L.noeuds.length - 1, k = -1;
      const derniere = (e) => { const t = e.n.data.replace(/\s+$/, "").length - 1; const p = pageCaractere(e.n, Math.max(t, 0)); return p == null ? -1 : p; };
      while (a <= b) { const m = (a + b) >> 1; if (derniere(L.noeuds[m]) >= page) { k = m; b = m - 1; } else a = m + 1; }
      if (k < 0) return Math.max(0, L.total - 1);
      const n = L.noeuds[k].n;
      let i = 0, j = n.data.length - 1;
      while (i < j) { const m = (i + j) >> 1, p = pageCaractere(n, m); if (p != null && p >= page) j = m; else i = m + 1; }
      return L.noeuds[k].debut + i;
    }

    // ---------- chapitres
    function texteChapitre(n) {
      if (!L.textes.has(n)) {
        const p = api("/api/livres/" + id + "/chapitres/" + n);
        L.textes.set(n, p);
        p.catch(() => L.textes.delete(n));
      }
      return L.textes.get(n);
    }
    function feuille(chemin) {
      if (!L.feuilles.has(chemin)) L.feuilles.set(chemin, fetch("/api/livres/" + id + "/ressources/" + chemin.split("/").map(encodeURIComponent).join("/"))
        .then((r) => r.ok ? r.text() : "").then(reglesSures).catch(() => { L.feuilles.delete(chemin); return ""; }));
      return L.feuilles.get(chemin);
    }

    // cible : { car } | { ancre } | { page: "fin" } ; sans rien : début du chapitre
    async function montrerChapitre(n, cible) {
      const tour = ++L.tour;
      const lent = setTimeout(() => { attente.textContent = "Chargement…"; attente.hidden = false; }, 250);
      try {
        const d = await texteChapitre(n);
        const p = nettoyer(d.html, d.chemin, "/api/livres/" + id + "/ressources/");
        const css = (await Promise.all(p.styles.map(feuille))).concat(p.css.map(reglesSures));
        if (tour !== L.tour || ouverte !== L) return false;
        const neuf = document.createElement("div");
        neuf.className = ("livre " + p.classe).trim();
        if (L.fiche.langue) neuf.lang = L.fiche.langue;
        Array.from(p.corps.childNodes).forEach((x) => neuf.appendChild(document.importNode(x, true)));
        const fin = document.createElement("span"); fin.className = "fin"; neuf.appendChild(fin);
        racine.querySelector("style.editeur").textContent = css.join("\n");
        livre.replaceWith(neuf); livre = neuf;
        L.chapitre = n;
        flux.classList.remove("anime"); flux.style.transform = "none";
        listerTexte();
        disposer();
        viser(cible || {});
        // Une image qui arrive décale le texte : on se remet sur la même phrase.
        neuf.querySelectorAll("img").forEach((im) => { im.addEventListener("error", () => im.remove(), { once: true }); if (!im.complete) im.addEventListener("load", () => { if (livre === neuf) redisposer(); }, { once: true }); });
        attente.hidden = true;
        precharger(n);
        return true;
      } catch (e) {
        if (tour === L.tour && ouverte === L) {
          attente.innerHTML = esc(e.message) + '<br><button type="button">Réessayer</button> <button type="button" data-a="fermer">Fermer</button>';
          attente.hidden = false;
          attente.querySelector("button").onclick = () => montrerChapitre(n, cible);
        }
        return false;
      } finally { clearTimeout(lent); }
    }
    function viser(cible) {
      L.versFin = cible.page === "fin";
      L.ancre = null;
      if (L.versFin) L.page = L.pages - 1;
      else if (cible.ancre) {
        const el = racine.querySelector('.livre [id="' + CSS.escape(cible.ancre) + '"], .livre a[name="' + CSS.escape(cible.ancre) + '"]');
        L.ancre = el; L.page = Math.min(pageDe(el), L.pages - 1);
      } else L.page = pageDuTexte(cible.car || 0);
      L.car = L.ancre || L.versFin ? texteDeLaPage(L.page) : (cible.car || 0);
      placer(false);
    }
    let minuterieDispo = null;
    function redisposer() {
      clearTimeout(minuterieDispo);
      minuterieDispo = setTimeout(() => {
        if (ouverte !== L || !L.fiche) return;
        flux.classList.remove("anime");
        disposer();
        L.page = L.versFin ? L.pages - 1 : L.ancre && L.ancre.isConnected ? Math.min(pageDe(L.ancre), L.pages - 1) : pageDuTexte(L.car);
        if (L.versFin || L.ancre) L.car = texteDeLaPage(L.page);
        placer(false);
      }, 60);
    }
    // Le texte du livre arrive d'avance, en mémoire : une coupure du VPN n'arrête pas la lecture.
    async function precharger(n) {
      if (L.precharge) return;
      L.precharge = true;
      const tout = L.poidsTotal <= PRECHARGE_MAX;
      const nb = L.fiche.chapitres.length;
      try {
        for (let i = 1; i < nb && ouverte === L; i++) {
          if (!tout && i > 2) break;
          const d = await texteChapitre((n + i) % nb);
          for (const m of d.html.matchAll(/href\s*=\s*["']([^"']+\.css)["']/gi)) if (!EXTERIEUR.test(m[1])) await feuille(resoudre(d.chemin, m[1]).chemin);
        }
      } catch (e) { L.precharge = false; return; }
      if (!tout) L.precharge = false;
    }

    // ---------- avancement
    function pourcent() {
      if (L.chapitre === L.fiche.chapitres.length - 1 && L.page >= L.pages - 1) return 100;
      let avant = 0;
      for (let i = 0; i < L.chapitre; i++) avant += L.fiche.chapitres[i].poids;
      const dans = L.total ? L.car / L.total : L.page / L.pages;
      return Math.min(99.9, 100 * (avant + dans * L.fiche.chapitres[L.chapitre].poids) / L.poidsTotal);
    }
    // Entrée du sommaire où l'on se trouve : la première de ce chapitre, sinon la dernière d'avant.
    function entreeActuelle(n) {
      const s = L.fiche.sommaire;
      let k = s.findIndex((e) => e.chapitre === n);
      if (k < 0) s.forEach((e, i) => { if (e.chapitre < n) k = i; });
      return k;
    }
    function titreChapitre(n) { const k = entreeActuelle(n); return k < 0 ? "" : L.fiche.sommaire[k].titre; }
    function afficherPlace() {
      const pc = pourcent();
      q(".lz-ou").textContent = "Page " + (L.page + 1) + " sur " + L.pages + " du chapitre";
      q(".lz-pc").textContent = Math.floor(pc) + " %";
      q(".lz-chap").textContent = titreChapitre(L.chapitre) || "Partie " + (L.chapitre + 1) + " sur " + L.fiche.chapitres.length;
      const c = q(".lz-curseur");
      if (!L.glisse) c.value = Math.round(pc * 10);
      c.setAttribute("aria-valuetext", Math.floor(pc) + " %");
    }
    let minuterieEnvoi = null, aEnvoyer = null;
    // Le livre n'est « lu » (100 %) que si la dernière page est atteinte en tournant les pages,
    // pas par le curseur, le sommaire ou une note de fin.
    function retenir(enTournant) {
      const pc = enTournant ? pourcent() : Math.min(99.9, pourcent());
      L.avantLien = null; q(".lz-revenir").hidden = true;
      aEnvoyer = { chapitre: L.chapitre, caractere: L.car, pourcent: Math.round(pc * 100) / 100, le: new Date().toISOString() };
      noterAttente(id, aEnvoyer);
      clearTimeout(minuterieEnvoi);
      minuterieEnvoi = setTimeout(envoyer, 2500);
      garderAllume();
    }
    async function envoyer() {
      clearTimeout(minuterieEnvoi);
      if (!aEnvoyer) return;
      const p = aEnvoyer; aEnvoyer = null;
      const r = await envoyerPosition(id, p, false);
      if (r && r.position_le) L.connue = r.position_le;
    }

    async function tourner(sens) {
      if (!L.fiche || L.occupe) return;
      const p = L.page + sens;
      if (p >= 0 && p < L.pages) {
        L.page = p; L.versFin = false; L.ancre = null; L.car = texteDeLaPage(p);
        placer(true); retenir(true);
        return;
      }
      const n = L.chapitre + sens;
      if (n < 0) return;
      if (n >= L.fiche.chapitres.length) { barres(true); return; }
      await aller(n, sens < 0 ? { page: "fin" } : {}, true);
    }
    async function aller(n, cible, enTournant) {
      L.occupe = true;
      try { if (await montrerChapitre(n, cible)) retenir(enTournant); } finally { L.occupe = false; }
    }
    // Un lien (note, renvoi) est un détour : la place retenue ne change que si l'on y tourne une page.
    async function suivreLien(n, ancre) {
      const d = L.avantLien || { chapitre: L.chapitre, car: L.car };
      if (!await montrerChapitre(n, ancre ? { ancre: ancre } : {})) return;
      L.avantLien = d;
      q(".lz-revenir").hidden = false;
    }

    // ---------- panneaux
    function fermerPanneau() { panneau.hidden = true; panneau.innerHTML = ""; }
    function panneauSommaire() {
      let actuel = entreeActuelle(L.chapitre);
      const entrees = L.fiche.sommaire.length ? L.fiche.sommaire : L.fiche.chapitres.map((c, i) => ({ titre: "Partie " + (i + 1), chapitre: i, niveau: 0, ancre: "" }));
      if (!L.fiche.sommaire.length) actuel = L.chapitre;
      L.entrees = entrees;
      panneau.innerHTML = '<div class="lz-ptete"><b>Sommaire</b><button type="button" data-a="panneau" aria-label="Fermer">✕</button></div><div class="lz-toc">' +
        entrees.map((e, i) => '<button type="button" data-toc="' + i + '" style="padding-left:' + (14 + Math.min(e.niveau, 4) * 16) + 'px"' + (i === actuel ? ' class="actif" aria-current="true"' : "") + ">" + esc(e.titre) + "</button>").join("") + "</div>";
      panneau.hidden = false;
      const a = panneau.querySelector(".actif");
      if (a) a.scrollIntoView({ block: "center" });
    }
    function panneauReglages() {
      const choix = (cle, table, titre) => '<div class="lz-rl"><span>' + titre + '</span><div class="lz-choix" role="group" aria-label="' + titre + '">' + Object.keys(table).map((k) =>
        '<button type="button" data-r="' + cle + '" data-v="' + k + '" aria-pressed="' + (L.r[cle] === k) + '"' + (cle === "theme" ? ' data-pastille="' + k + '"' : "") + ">" + table[k].nom + "</button>").join("") + "</div></div>";
      panneau.innerHTML = '<div class="lz-ptete"><b>Affichage du texte</b><button type="button" data-a="panneau" aria-label="Fermer">✕</button></div>' +
        '<div class="lz-rl"><span>Taille</span><div class="lz-choix"><button type="button" data-t="-1" aria-label="Texte plus petit" style="font-size:14px">A−</button>' +
        '<output>' + L.r.taille + '</output><button type="button" data-t="1" aria-label="Texte plus grand" style="font-size:19px">A+</button></div></div>' +
        choix("theme", THEMES, "Fond") + choix("police", POLICES, "Police") + choix("interligne", INTERLIGNES, "Interligne") + choix("marge", MARGES, "Marges");
      panneau.hidden = false;
    }
    panneau.addEventListener("click", (e) => {
      const t = e.target.closest("[data-toc]"), r = e.target.closest("[data-r]"), s = e.target.closest("[data-t]");
      if (t) { const x = L.entrees[Number(t.dataset.toc)]; fermerPanneau(); barres(false); aller(x.chapitre, x.ancre ? { ancre: x.ancre } : {}); return; }
      if (r) L.r[r.dataset.r] = r.dataset.v;
      else if (s) L.r.taille = TAILLES[Math.min(TAILLES.length - 1, Math.max(0, TAILLES.indexOf(L.r.taille) + Number(s.dataset.t)))];
      else return;
      ecrireStockage(CLE_REGLAGES, L.r);
      theme(); panneauReglages(); redisposer();
    });

    // ---------- gestes, clavier
    const ACTIONS = {
      fermer: () => history.back(), avant: () => tourner(-1), apres: () => tourner(1), panneau: fermerPanneau,
      sommaire: () => { if (L.fiche) panneauSommaire(); }, reglages: () => { if (L.fiche) panneauReglages(); },
      ecran: () => { if (enPleinEcran()) document.exitFullscreen(); else pleinEcran(); },
      revenir: () => { const d = L.avantLien; if (d) aller(d.chapitre, { car: d.car }); },
    };
    z.addEventListener("click", (e) => { const b = e.target.closest("[data-a]"); if (b && z.contains(b)) clearTimeout(L.minuterieBarres), ACTIONS[b.dataset.a](); });
    let appui = null;
    zone.addEventListener("pointerdown", (e) => { appui = e.isPrimary && e.button === 0 ? { x: e.clientX, y: e.clientY, t: Date.now() } : null; });
    zone.addEventListener("pointercancel", () => { appui = null; });
    zone.addEventListener("pointerup", (e) => {
      const a = appui; appui = null;
      if (!a) return;
      const s = racine.getSelection ? racine.getSelection() : getSelection();
      if (s && !s.isCollapsed && String(s).trim()) return;              // texte en cours de sélection
      const dx = e.clientX - a.x, dy = e.clientY - a.y;
      if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy) * 1.3) { fermerPanneau(); barres(false); tourner(dx < 0 ? 1 : -1); return; }
      if (Math.abs(dx) > 10 || Math.abs(dy) > 10 || Date.now() - a.t > 500) return;
      if (!panneau.hidden) { fermerPanneau(); return; }
      if (e.composedPath().some((x) => x.tagName === "A" && x.hasAttribute("href"))) return;     // géré au clic
      const x = e.clientX / L.largeur;
      clearTimeout(L.minuterieBarres);
      if (x < .28) { barres(false); tourner(-1); } else if (x > .72) { barres(false); tourner(1); } else barres(!z.classList.contains("barres"));
    });
    racine.addEventListener("click", (e) => {
      const a = e.target.closest("a[data-chemin]");
      if (!a) return;
      e.preventDefault();
      const n = L.fiche.chapitres.findIndex((c) => c.chemin === a.dataset.chemin);
      if (n >= 0) suivreLien(n, a.dataset.ancre);
    });
    let molette = 0;
    zone.addEventListener("wheel", (e) => {
      if (e.ctrlKey || Date.now() - molette < 350 || Math.abs(e.deltaY) < 8) return;
      molette = Date.now(); tourner(e.deltaY > 0 ? 1 : -1);
    }, { passive: true });
    function clavier(e) {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      if (e.key === "Escape") { if (!panneau.hidden) fermerPanneau(); else if (!enPleinEcran()) history.back(); e.preventDefault(); return; }
      if (e.target.closest && e.target.closest("input,button,.lz-panneau") && e.key !== "PageDown" && e.key !== "PageUp") return;
      const sens = { ArrowRight: 1, PageDown: 1, " ": e.shiftKey ? -1 : 1, ArrowLeft: -1, PageUp: -1 }[e.key];
      if (sens) { e.preventDefault(); tourner(sens); }
    }
    const curseur = q(".lz-curseur");
    curseur.addEventListener("input", () => { L.glisse = true; q(".lz-pc").textContent = Math.floor(curseur.value / 10) + " %"; });
    curseur.addEventListener("change", () => {
      L.glisse = false;
      if (!L.fiche) return;
      let reste = curseur.value / 1000 * L.poidsTotal, n = 0;
      while (n < L.fiche.chapitres.length - 1 && reste >= L.fiche.chapitres[n].poids) reste -= L.fiche.chapitres[n++].poids;
      const part = Math.min(1, reste / L.fiche.chapitres[n].poids);
      if (curseur.value >= 1000) aller(n, { page: "fin" });
      else montrerChapitre(n, {}).then((ok) => { if (ok) { viser({ car: Math.floor(part * L.total) }); retenir(); } });
    });

    // ---------- vie de la page
    const observateur = new ResizeObserver(redisposer);
    observateur.observe(zone);
    function surPleinEcran() { if (!enPleinEcran()) barres(true); redisposer(); }
    async function surVisibilite() {
      if (document.visibilityState !== "visible") { envoyer(); relacher(); return; }
      if (!L.fiche || aEnvoyer) return;
      garderAllume();
      try {                                   // lu ailleurs entre-temps : on reprend à la bonne page
        const f = await api("/api/livres/" + id);
        if (ouverte === L && !aEnvoyer && f.position_le && f.position_le !== L.connue) { L.connue = f.position_le; montrerChapitre(f.chapitre, { car: f.caractere }); }
      } catch (e) { /* hub injoignable : on continue la lecture */ }
    }
    function fermer() {
      if (ouverte !== L) return;
      const fini = envoyer();
      ouverte = null;
      window.removeEventListener("popstate", fermer);
      window.removeEventListener("pagehide", envoyer);
      document.removeEventListener("keydown", clavier);
      document.removeEventListener("fullscreenchange", surPleinEcran);
      document.removeEventListener("visibilitychange", surVisibilite);
      clearTimeout(L.minuterieBarres);
      observateur.disconnect(); relacher();
      if (enPleinEcran()) document.exitFullscreen().catch(() => {});
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta && L.couleurAvant != null) meta.content = L.couleurAvant;
      document.documentElement.classList.remove("lz-ouverte");
      z.remove();
      if (focusAvant && focusAvant.isConnected) focusAvant.focus({ preventScroll: true });
      Promise.resolve(fini).then(() => { if (options.surFermeture) options.surFermeture(); });
    }
    window.addEventListener("popstate", fermer);
    window.addEventListener("pagehide", envoyer);
    document.addEventListener("keydown", clavier);
    document.addEventListener("fullscreenchange", surPleinEcran);
    document.addEventListener("visibilitychange", surVisibilite);

    (async function demarrer() {
      try {
        await viderAttente();
        const f = await api("/api/livres/" + id);
        if (ouverte !== L) return;
        L.connue = f.position_le;
        L.poidsTotal = f.chapitres.reduce((s, c) => s + c.poids, 0);
        L.fiche = f;
        q(".lz-titre").textContent = f.titre;
        await montrerChapitre(Math.min(f.chapitre, f.chapitres.length - 1), { car: f.caractere });
        garderAllume();
      } catch (e) {
        if (ouverte === L) attente.innerHTML = esc(e.message) + '<br><button type="button" data-a="fermer">Fermer</button>';
      }
    })();
  }

  // ================================================================== BIBLIOTHÈQUE
  const TEINTES = ["#4D5A80", "#8A4A30", "#4E6640", "#7A5B26", "#6A4F72", "#3F6A72", "#8A4A5E"];
  const tailleFichier = (o) => o < 1048576 ? Math.max(1, Math.round(o / 1024)) + " Ko" : (o / 1048576).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " Mo";
  function couverture(l) {
    if (l.couverture) return '<img class="lv-couv" src="/api/livres/' + Number(l.id) + '/couverture" alt="" loading="lazy">';
    return '<span class="lv-couv lv-sans" style="background:' + TEINTES[l.id % TEINTES.length] + '" aria-hidden="true"><b>' + esc(l.titre) + "</b><small>" + esc(l.auteur) + "</small></span>";
  }
  const etatLivre = (l) => l.termine_le ? "Lu" : l.pourcent > 0 ? Math.floor(l.pourcent) + " %" : "Non lu";

  function bibliotheque(zone, options) {
    options = options || {};
    if (!zone.lvEtat) {
      zone.lvEtat = { livres: [], filtre: "" };
      zone.classList.add("lv");
      zone.innerHTML =
        '<div class="lv-actions"><button type="button" class="lv-btn" data-lv="ajouter">＋ Ajouter un EPUB</button>' +
          '<input type="search" class="lv-filtre" placeholder="Titre ou auteur…" aria-label="Chercher un livre" hidden></div>' +
        '<input type="file" accept=".epub,application/epub+zip" multiple hidden aria-label="Livres EPUB à ajouter">' +
        '<div class="lv-msg" role="status"></div><div class="lv-corps"></div><dialog class="lv-fiche"></dialog>';
      const champ = zone.querySelector('input[type="file"]');
      champ.addEventListener("change", () => { const f = Array.from(champ.files || []); champ.value = ""; ajouter(f); });
      zone.querySelector(".lv-filtre").addEventListener("input", (e) => { zone.lvEtat.filtre = e.target.value; rendre(); });
      zone.addEventListener("click", (e) => {
        const lire = e.target.closest("[data-lire]"), plus = e.target.closest("[data-plus]");
        if (e.target.closest('[data-lv="ajouter"]')) champ.click();
        else if (lire) { zone.querySelector("dialog").close(); ouvrirLivre(Number(lire.dataset.lire)); }
        else if (plus) fiche(Number(plus.dataset.plus));
      });
    }
    const etat = zone.lvEtat, msg = zone.querySelector(".lv-msg"), dialogue = zone.querySelector("dialog");
    const dire = (t, err) => { msg.textContent = t || ""; msg.classList.toggle("err", !!err); };
    const ouvrirLivre = (id) => ouvrir(id, { pleinEcran: options.pleinEcran, surFermeture: charger });

    async function ajouter(fichiers) {
      let ok = 0; const soucis = [];
      for (let i = 0; i < fichiers.length; i++) {
        const f = fichiers[i], fd = new FormData();
        fd.append("file", f, f.name);
        dire("Envoi de « " + f.name + " »" + (fichiers.length > 1 ? " (" + (i + 1) + " sur " + fichiers.length + ")" : "") + "…");
        try { const r = await api("/api/livres", { method: "POST", body: fd }); if (r.deja) soucis.push("« " + r.titre + " » est déjà là."); else ok++; }
        catch (e) { soucis.push("« " + f.name + " » : " + e.message); }
      }
      await charger();
      dire([ok ? ok + (ok > 1 ? " livres ajoutés." : " livre ajouté.") : ""].concat(soucis).filter(Boolean).join(" "), soucis.length > 0);
    }

    function rendre() {
      const n = (s) => (s || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      const mots = n(etat.filtre).split(/\s+/).filter(Boolean);
      const vus = etat.livres.filter((l) => mots.every((m) => n(l.titre + " " + l.auteur).includes(m)));
      zone.querySelector(".lv-filtre").hidden = etat.livres.length < 7 && !etat.filtre;
      const corps = zone.querySelector(".lv-corps");
      if (!etat.livres.length) { corps.innerHTML = '<div class="lv-vide">Aucun livre pour l\'instant. Ajoute un fichier .epub sans protection (DRM).</div>'; return; }
      if (!vus.length) { corps.innerHTML = '<div class="lv-vide">Aucun livre ne correspond.</div>'; return; }
      const carte = (l) => '<div class="lv-livre"><button type="button" class="lv-ouvrir" data-lire="' + l.id + '" aria-label="Lire ' + esc(l.titre) + '">' + couverture(l) +
        '<span class="lv-t">' + esc(l.titre) + '</span><span class="lv-a">' + esc(l.auteur) + "</span></button>" +
        '<div class="lv-pied"><span>' + etatLivre(l) + '</span><button type="button" data-plus="' + l.id + '" aria-label="Options de ' + esc(l.titre) + '">⋯</button></div></div>';
      const encours = vus.filter((l) => !l.termine_le && l.pourcent > 0), alire = vus.filter((l) => !l.termine_le && !(l.pourcent > 0)), lus = vus.filter((l) => l.termine_le);
      let h = "";
      if (encours.length) {
        const l = encours.shift();
        h += '<div class="lv-reprendre"><button type="button" class="lv-ouvrir" data-lire="' + l.id + '">' + couverture(l) + '<span class="lv-infos"><span class="lv-t">' + esc(l.titre) + '</span><span class="lv-a">' + esc(l.auteur) +
          '</span><span class="lv-jauge"><i style="width:' + l.pourcent + '%"></i></span><span class="lv-pc">' + etatLivre(l) + '</span><span class="lv-btn">Reprendre</span></span></button><button type="button" class="lv-plus" data-plus="' + l.id + '" aria-label="Options de ' + esc(l.titre) + '">⋯</button></div>';
      }
      for (const [titre, liste] of [["En cours", encours], ["À lire", alire], ["Lus", lus]])
        if (liste.length) h += '<h4 class="lv-section">' + titre + '</h4><div class="lv-grille">' + liste.map(carte).join("") + "</div>";
      corps.innerHTML = h;
    }

    function fiche(id) {
      const l = etat.livres.find((x) => x.id === id);
      if (!l) return;
      dialogue.innerHTML = '<div class="lv-ftete"><b>' + esc(l.titre) + '</b><button type="button" data-f="fermer" aria-label="Fermer">✕</button></div>' +
        '<label>Titre<input name="titre" maxlength="300" value="' + esc(l.titre) + '"></label><label>Auteur<input name="auteur" maxlength="300" value="' + esc(l.auteur) + '"></label>' +
        '<div class="lv-faction"><button type="button" class="lv-btn" data-f="enregistrer">Enregistrer</button>' +
        '<button type="button" class="lv-btn second" data-f="termine">' + (l.termine_le ? "Marquer non lu" : "Marquer comme lu") + "</button>" +
        (l.pourcent > 0 ? '<button type="button" class="lv-btn second" data-f="recommencer">Repartir du début</button>' : "") +
        '<a class="lv-btn second" href="/api/livres/' + l.id + '/fichier" download>Télécharger (' + tailleFichier(l.taille) + ")</a>" +
        '<button type="button" class="lv-btn danger" data-f="supprimer">Mettre à la corbeille</button></div><div class="lv-msg" role="status">Un livre à la corbeille est restaurable 30 jours, avec ta page.</div>';
      let confirmer = false;
      dialogue.onclick = async (e) => {
        if (e.target === dialogue) { dialogue.close(); return; }
        const b = e.target.closest("[data-f]");
        if (!b) return;
        const url = "/api/livres/" + l.id, a = b.dataset.f, val = (n) => dialogue.querySelector('[name="' + n + '"]').value;
        if (a === "fermer") { dialogue.close(); return; }
        if (a === "supprimer" && !confirmer) { confirmer = true; b.textContent = "Confirmer : mettre à la corbeille ?"; return; }
        b.disabled = true;
        try {
          if (a === "enregistrer") await api(url, json("PATCH", { titre: val("titre"), auteur: val("auteur") }));
          if (a === "termine") await api(url, json("PATCH", { termine: !l.termine_le }));
          if (a === "recommencer") { oublierAttente(l.id); await api(url, json("PATCH", { recommencer: true })); }
          if (a === "supprimer") { oublierAttente(l.id); await api(url, { method: "DELETE" }); }
          dialogue.close();
          dire(a === "supprimer" ? "« " + l.titre + " » mis à la corbeille." : "");
          charger();
        } catch (err) { const m = dialogue.querySelector(".lv-msg"); m.textContent = err.message; m.classList.add("err"); b.disabled = false; }
      };
      dialogue.showModal();
    }

    async function charger() {
      try { await viderAttente(); etat.livres = await api("/api/livres"); rendre(); }
      catch (e) { dire(e.message, true); }
      if (options.surListe) options.surListe(etat.livres);
    }
    return charger();
  }

  window.Liseuse = { ouvrir: ouvrir, bibliotheque: bibliotheque, estOuverte: () => !!ouverte };

  // Hub complet : la carte « Livres » du secteur Notes & Documents.
  const carte = document.getElementById("lv-zone");
  if (carte && window.Hub) {
    window.Hub.auChargement("notes", () => bibliotheque(carte, {
      surListe: (l) => { const n = l.filter((x) => !x.termine_le && x.pourcent > 0).length; document.getElementById("lv-sub").textContent = l.length ? l.length + (l.length > 1 ? " livres" : " livre") + (n ? " · " + n + " en cours" : "") : "aucun livre"; },
    }));
  }
})();
