/* =========================================================
   MODULE PHOTOS — galerie par date + carte du monde (/api/photos)
   Carte : Leaflet + fonds OpenStreetMap, chargés seulement à l'ouverture.
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("ph-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }

  const PAGE = 120;                 // médias chargés par page (défilement infini)
  const cacheMedia = new Map();     // id -> média (complet si prise_le !== undefined)
  let vueActive = "date";           // "date" | "carte" | "albums"
  let totalMedias = 0;
  let carte = null, calqueMarqueurs = null, leafletPret = null;
  let lbId = null, lbMedia = null;  // média affiché dans la visionneuse

  function montrerChargement(v) { $("ph-chargement").style.display = v ? "" : "none"; }
  function majSousTitre() {
    $("ph-sub").textContent = totalMedias ? totalMedias + " élément" + (totalMedias > 1 ? "s" : "") : "aucun média";
  }

  function formatDuree(s) {
    s = Math.round(s || 0);
    const m = Math.floor(s / 60), r = s % 60;
    return m + ":" + String(r).padStart(2, "0");
  }
  function vignette(p) {
    if (p.type === "video") {
      const d = p.duree_s ? '<span class="ph-duree">' + formatDuree(p.duree_s) + "</span>" : "";
      return '<div class="ph-vt" data-ph="' + p.id + '">' +
               '<img loading="lazy" decoding="async" src="/api/photos/' + p.id + '/miniature" alt="' + esc(p.nom || "vidéo") + '">' +
               '<span class="ph-play">▶</span>' + d +
             "</div>";
    }
    return '<img loading="lazy" decoding="async" src="/api/photos/' + p.id + '/miniature" alt="' + esc(p.nom || "photo") + '" data-ph="' + p.id + '">';
  }
  function brancherVignettes(zone) {
    zone.querySelectorAll("[data-ph]").forEach((im) =>
      im.addEventListener("click", () => ouvrirLightbox(+im.getAttribute("data-ph"))));
  }
  // Ajoute des médias à un conteneur en les groupant par mois (append incrémental).
  // Lot 45 : tout est préparé hors de la page puis posé en une fois, par mois ; les images se
  // décodent à côté (decoding="async"), sans retenir le défilement.
  function appendMedias(conteneur, items, etat) {
    const page = document.createDocumentFragment();
    let lot = document.createDocumentFragment(), cible = etat.grille;
    const poser = () => { if (cible) cible.appendChild(lot); lot = document.createDocumentFragment(); };
    items.forEach((p) => {
      cacheMedia.set(p.id, p);
      const d = p.prise_le ? new Date(p.prise_le) : null;
      const cle = d ? d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") : "0000-00";
      if (cle !== etat.mois) {
        poser();
        etat.mois = cle;
        const h = document.createElement("div");
        h.className = "ph-mois";
        h.textContent = d ? d.toLocaleDateString("fr-FR", { month: "long", year: "numeric" }) : "Sans date";
        page.appendChild(h);
        etat.grille = document.createElement("div");
        etat.grille.className = "ph-grille";
        cible = etat.grille;
        page.appendChild(cible);
      }
      const tmp = document.createElement("template");
      tmp.innerHTML = vignette(p);
      const el = tmp.content.firstElementChild;
      el.addEventListener("click", () => surClicMedia(p.id, el));
      lot.appendChild(el);
    });
    poser();
    conteneur.appendChild(page);
  }

  // ---- Défilement infini (sentinelle partagée date + album) ----
  const observateur = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) surSentinelle();
  }, { rootMargin: "500px" });
  observateur.observe($("ph-sentinelle"));

  function surSentinelle() {
    if (vueActive === "date") chargerPageDate();
    else if (vueActive === "albums" && albumCourant != null) chargerPageAlbum();
  }
  // Si la sentinelle est encore visible après un chargement (écran pas rempli), continuer.
  function verifierSentinelle() {
    const r = $("ph-sentinelle").getBoundingClientRect();
    if (r.top < window.innerHeight + 500) surSentinelle();
  }

  // ---- Vue « Par date » (paginée) ----
  let dOffset = 0, dTotal = 0, dFin = false, dCharge = false, dEtat = { mois: null, grille: null };

  function resetDate() {
    $("ph-galerie").innerHTML = "";
    dOffset = 0; dTotal = 0; dFin = false; dEtat = { mois: null, grille: null };
  }
  async function chargerPageDate() {
    if (dFin || dCharge) return;
    dCharge = true; montrerChargement(true);
    try {
      const d = await (await fetch("/api/photos?limit=" + PAGE + "&offset=" + dOffset)).json();
      dTotal = d.total; totalMedias = d.total; majSousTitre();
      if (!dOffset && !d.items.length) {
        $("ph-galerie").innerHTML = '<div class="empty">Aucune photo ni vidéo pour l\'instant. Ajoute tes premiers médias ci-dessus — la date et le lieu seront lus automatiquement.</div>';
      }
      appendMedias($("ph-galerie"), d.items, dEtat);
      dOffset += d.items.length;
      if (dOffset >= dTotal || !d.items.length) dFin = true;
    } catch (e) { /* silencieux */ }
    dCharge = false; montrerChargement(false);
    if (!dFin) verifierSentinelle();
  }
  async function charger() {
    resetDate();
    await chargerPageDate();
  }

  function ouvrirDate() {
    vueActive = "date";
    $("ph-vue-date").classList.add("actif");
    $("ph-vue-carte").classList.remove("actif");
    $("ph-vue-albums").classList.remove("actif");
    $("ph-carte-zone").style.display = "none";
    $("ph-albums-zone").style.display = "none";
    $("ph-galerie").style.display = "";
    verifierSentinelle();
  }

  // ---- Vue « Carte » (endpoint géo léger + bulles) ----
  function chargerLeaflet() {
    if (leafletPret) return leafletPret;
    leafletPret = new Promise((resolve, reject) => {
      const css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = "/vendor/leaflet/leaflet.min.css";
      document.head.appendChild(css);
      const js = document.createElement("script");
      js.src = "/vendor/leaflet/leaflet.min.js";
      js.onload = resolve;
      js.onerror = () => { leafletPret = null; reject(new Error("leaflet")); };
      document.head.appendChild(js);
    });
    return leafletPret;
  }

  async function ouvrirCarte() {
    vueActive = "carte";
    $("ph-vue-carte").classList.add("actif");
    $("ph-vue-date").classList.remove("actif");
    $("ph-vue-albums").classList.remove("actif");
    $("ph-galerie").style.display = "none";
    $("ph-albums-zone").style.display = "none";
    $("ph-carte-zone").style.display = "";
    try { await chargerLeaflet(); }
    catch (e) { message("Impossible de charger la carte (l'appareil a-t-il accès à Internet ?).", "err"); return; }
    if (!carte) {
      carte = L.map("ph-carte", { scrollWheelZoom: true });
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, attribution: "© OpenStreetMap", referrerPolicy: "strict-origin-when-cross-origin",
      }).addTo(carte);
    }
    await renderCarte();
    setTimeout(() => carte.invalidateSize(), 80);
  }

  async function renderCarte() {
    if (!carte) return;
    let geo = [];
    try { geo = await (await fetch("/api/photos/geo")).json(); }
    catch (e) { message("Impossible de charger les positions.", "err"); return; }
    if (calqueMarqueurs) calqueMarqueurs.remove();
    calqueMarqueurs = L.layerGroup().addTo(carte);
    $("ph-groupe").innerHTML = "";

    let stats = { a_geolocaliser: 0, lieu_ignore: 0 };
    try { stats = await (await fetch("/api/photos/stats")).json(); } catch (e) { /* silencieux */ }
    let hs = "";
    if (stats.a_geolocaliser) hs += '<div>' + stats.a_geolocaliser + " média" + (stats.a_geolocaliser > 1 ? "s" : "") + ' à géolocaliser — <button id="ph-voir-sans">les voir</button></div>';
    if (stats.lieu_ignore) hs += '<div>' + stats.lieu_ignore + " média" + (stats.lieu_ignore > 1 ? "s" : "") + ' sans lieu (volontaire) — <button id="ph-voir-ignore">les voir</button></div>';
    $("ph-sans-lieu").innerHTML = hs;
    if (stats.a_geolocaliser) $("ph-voir-sans").addEventListener("click", () => afficherSansLieu("geo"));
    if (stats.lieu_ignore) $("ph-voir-ignore").addEventListener("click", () => afficherSansLieu("ignore"));
    if (!geo.length) { carte.setView([46.6, 2.4], 5); return; } // France par défaut

    // Bulles : regroupement par ~1 km (2 décimales), position = moyenne du groupe
    const groupes = new Map();
    geo.forEach((p) => {
      const cle = p.latitude.toFixed(2) + "," + p.longitude.toFixed(2);
      if (!groupes.has(cle)) groupes.set(cle, []);
      groupes.get(cle).push(p);
    });
    const bornes = [];
    groupes.forEach((liste) => {
      const la = liste.reduce((s, p) => s + p.latitude, 0) / liste.length;
      const lo = liste.reduce((s, p) => s + p.longitude, 0) / liste.length;
      bornes.push([la, lo]);
      const taille = Math.min(52, 30 + liste.length * 2);
      const icone = L.divIcon({
        html: '<div class="ph-bulle" style="width:' + taille + "px;height:" + taille + 'px">' + liste.length + "</div>",
        className: "", iconSize: [taille, taille], iconAnchor: [taille / 2, taille / 2],
      });
      L.marker([la, lo], { icon: icone }).addTo(calqueMarqueurs)
        .on("click", () => renderGroupe(liste, liste.length + " média" + (liste.length > 1 ? "s" : "") + " à cet endroit"));
    });
    if (bornes.length === 1) carte.setView(bornes[0], 11);
    else carte.fitBounds(bornes, { padding: [36, 36] });
  }

  // ---- Casiers « à géolocaliser » et « sans lieu volontaire » (sélection + lot) ----
  let lotChoisis = new Set();
  let lotLieuCb = null;

  async function afficherSansLieu(kind) {
    lotChoisis = new Set();
    const param = kind === "ignore" ? "ignore=1" : "sans_lieu=1";
    let d;
    try { d = await (await fetch("/api/photos?" + param + "&limit=500&offset=0")).json(); }
    catch (e) { message("Impossible de charger la liste.", "err"); return; }
    const z = $("ph-groupe");
    if (!d.items.length) { z.innerHTML = ""; return; }
    d.items.forEach((p) => cacheMedia.set(p.id, p));
    const titre = (kind === "ignore" ? "Sans lieu (volontaire)" : "À géolocaliser") +
      " · " + d.total + (d.total > 500 ? " (500 affichés)" : "");
    const boutons = '<button class="lot-b" id="lot-lieu-btn">Attribuer un lieu</button>' +
      (kind === "ignore"
        ? '<button class="lot-b" id="lot-reactiver">Remettre à géolocaliser</button>'
        : '<button class="lot-b" id="lot-ignorer">Marquer sans lieu</button>');
    z.innerHTML =
      '<div class="ph-groupe-titre">📍 ' + esc(titre) + "</div>" +
      '<div class="lot-barre"><span class="lot-nb" id="lot-nb">0 sélectionné</span>' +
        '<button class="lot-b" id="lot-tout">Tout sélectionner</button>' + boutons +
        '<button class="lot-b" id="lot-dl">Télécharger</button></div>' +
      '<div class="ph-grille" id="lot-grille">' +
        d.items.map((p) => '<div class="alb-pick" data-lot="' + p.id + '">' + vignette(p) + "</div>").join("") +
      "</div>";
    const grille = $("lot-grille");
    grille.querySelectorAll("[data-lot]").forEach((el) => el.addEventListener("click", () => {
      const id = +el.getAttribute("data-lot");
      if (lotChoisis.has(id)) { lotChoisis.delete(id); el.classList.remove("choisi"); }
      else { lotChoisis.add(id); el.classList.add("choisi"); }
      majLotNb();
    }));
    $("lot-tout").addEventListener("click", () => {
      const tout = lotChoisis.size < d.items.length;
      lotChoisis = new Set(tout ? d.items.map((p) => p.id) : []);
      grille.querySelectorAll("[data-lot]").forEach((el) =>
        el.classList.toggle("choisi", lotChoisis.has(+el.getAttribute("data-lot"))));
      $("lot-tout").textContent = tout ? "Tout désélectionner" : "Tout sélectionner";
      majLotNb();
    });
    $("lot-lieu-btn").addEventListener("click", () => {
      if (!lotChoisis.size) { message("Sélectionne au moins un média.", "err"); return; }
      ouvrirLotLieu((lat, lon) => appliquerLot({ latitude: lat, longitude: lon }, kind));
    });
    if (kind === "ignore") $("lot-reactiver").addEventListener("click", () => appliquerLot({ lieu_ignore: false }, kind));
    else $("lot-ignorer").addEventListener("click", () => appliquerLot({ lieu_ignore: true }, kind));
    $("lot-dl").addEventListener("click", () => telechargerSelection([...lotChoisis]));
    majLotNb();
    z.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  function majLotNb() {
    const e = $("lot-nb"); if (e) e.textContent = lotChoisis.size + " sélectionné" + (lotChoisis.size > 1 ? "s" : "");
    const b = $("lot-dl"); if (b) b.textContent = "Télécharger" + (lotChoisis.size ? " (" + lotChoisis.size + ")" : "");
  }

  async function appliquerLot(champs, kind) {
    if (!lotChoisis.size) { message("Sélectionne au moins un média.", "err"); return; }
    try {
      const r = await fetch("/api/photos/lot", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.assign({ ids: [...lotChoisis] }, champs)),
      });
      if (!r.ok) throw new Error();
      lotChoisis.forEach((id) => { const p = cacheMedia.get(id); if (p) Object.assign(p, champs); });
      message("Mise à jour appliquée à " + lotChoisis.size + " média" + (lotChoisis.size > 1 ? "s" : "") + ".", "ok");
      await renderCarte();
      afficherSansLieu(kind);
    } catch (e) { message("Échec de la mise à jour.", "err"); }
  }

  // Petite modale de recherche de lieu, réutilisée pour l'attribution en lot.
  function ouvrirLotLieu(cb) {
    lotLieuCb = cb;
    $("lot-lieu-q").value = "";
    $("lot-lieu-res").innerHTML = "";
    $("lot-lieu").style.display = "flex";
    $("lot-lieu-q").focus();
  }
  function fermerLotLieu() { $("lot-lieu").style.display = "none"; lotLieuCb = null; }
  async function chercherLotLieu() {
    const q = $("lot-lieu-q").value.trim();
    const zone = $("lot-lieu-res");
    if (q.length < 2) { zone.innerHTML = '<div class="ph-lieu-vide">Tape au moins 2 caractères.</div>'; return; }
    zone.innerHTML = '<div class="ph-lieu-vide">Recherche…</div>';
    try {
      const rep = await fetch("/api/photos/geocoder?q=" + encodeURIComponent(q));
      if (!rep.ok) throw new Error();
      const d = await rep.json();
      if (!d.resultats.length) { zone.innerHTML = '<div class="ph-lieu-vide">Aucun lieu trouvé.</div>'; return; }
      zone.innerHTML = "";
      d.resultats.forEach((r) => {
        const b = document.createElement("button");
        b.type = "button"; b.textContent = r.nom;
        b.addEventListener("click", () => { const cb = lotLieuCb; fermerLotLieu(); if (cb) cb(r.latitude, r.longitude); });
        zone.appendChild(b);
      });
    } catch (e) { zone.innerHTML = '<div class="ph-lieu-vide">Recherche indisponible (accès Internet ?).</div>'; }
  }

  function renderGroupe(liste, titre) {
    liste.forEach((p) => { const ex = cacheMedia.get(p.id); if (!(ex && ex.prise_le !== undefined)) cacheMedia.set(p.id, p); });
    const z = $("ph-groupe");
    z.innerHTML = '<div class="ph-groupe-titre">📍 ' + esc(titre) + "</div>" +
      '<div class="ph-grille">' + liste.map(vignette).join("") + "</div>";
    brancherVignettes(z);
    z.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // ---- Vue « Albums » ----
  let albums = [];
  let albumCourant = null;          // id de l'album ouvert (null = racine)
  let albSel = false, albChoisis = new Set();   // mode sélection multiple dans l'album
  let aOffset = 0, aTotal = 0, aFin = false, aCharge = false, aEtat = { mois: null, grille: null };
  let pickerChoisis = new Set();
  let pkOffset = 0, pkTotal = 0, pkFin = false, pkCharge = false, pkObs = null;

  async function chargerAlbums() {
    try { albums = await (await fetch("/api/albums")).json(); }
    catch (e) { albums = []; }
    majSelectAlbum();
    if (vueActive === "albums") renderAlbums();
  }
  function albumParId(id) { return albums.find((a) => a.id === id) || null; }
  function albumsEnfants(parentId) {
    return albums.filter((a) => a.parent_id === parentId).sort((a, b) => a.nom.localeCompare(b.nom, "fr"));
  }
  function cheminAlbum(id) {
    const chemin = [];
    let cur = id != null ? albumParId(id) : null, garde = 0;
    while (cur && garde++ < 100) {
      chemin.unshift(cur);
      cur = cur.parent_id != null ? albumParId(cur.parent_id) : null;
    }
    return chemin;
  }

  async function ouvrirAlbums() {
    vueActive = "albums";
    $("ph-vue-albums").classList.add("actif");
    $("ph-vue-date").classList.remove("actif");
    $("ph-vue-carte").classList.remove("actif");
    $("ph-galerie").style.display = "none";
    $("ph-carte-zone").style.display = "none";
    $("ph-albums-zone").style.display = "";
    await chargerAlbums();
  }

  function renderAlbums() {
    // Fil d'Ariane
    const fil = $("alb-fil");
    let html = '<span class="crumb' + (albumCourant == null ? " current" : "") + '" data-alb="racine">Albums</span>';
    cheminAlbum(albumCourant).forEach((a, i, arr) => {
      html += '<span class="sep">›</span><span class="crumb' + (i === arr.length - 1 ? " current" : "") +
              '" data-alb="' + a.id + '">' + esc(a.nom) + "</span>";
    });
    fil.innerHTML = html;
    fil.querySelectorAll("[data-alb]").forEach((c) => c.addEventListener("click", () => {
      const v = c.getAttribute("data-alb");
      albumCourant = v === "racine" ? null : +v;
      renderAlbums();
    }));

    const dansAlbum = albumCourant != null;
    albSel = false; albChoisis = new Set();
    $("alb-ajouter").style.display = dansAlbum ? "" : "none";
    $("alb-selection").style.display = dansAlbum ? "" : "none";
    $("alb-selection").textContent = "Sélectionner";
    $("alb-dl").style.display = "none";
    $("alb-renommer").style.display = dansAlbum ? "" : "none";
    $("alb-supprimer").style.display = dansAlbum ? "" : "none";

    // Sous-albums (tuiles)
    const sous = albumsEnfants(albumCourant);
    $("alb-sous").innerHTML = sous.map((a) =>
      '<div class="folder" data-open="' + a.id + '">' +
        '<div class="fic"></div>' +
        '<div class="fname">' + esc(a.nom) + "</div>" +
        '<div class="fcount">' + a.nb_medias + " média" + (a.nb_medias > 1 ? "s" : "") +
          (a.nb_sous ? " · " + a.nb_sous + " album" + (a.nb_sous > 1 ? "s" : "") : "") + "</div>" +
        '<button class="fdel" data-del="' + a.id + '" title="Supprimer">✕</button>' +
      "</div>").join("");
    $("alb-sous").querySelectorAll("[data-open]").forEach((el) =>
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-del]")) return;
        albumCourant = +el.getAttribute("data-open");
        renderAlbums();
      }));
    $("alb-sous").querySelectorAll("[data-del]").forEach((b) =>
      b.addEventListener("click", (e) => { e.stopPropagation(); supprimerAlbum(+b.getAttribute("data-del")); }));

    // Médias de l'album courant (paginés)
    const z = $("alb-medias");
    resetAlbumMedias();
    if (albumCourant == null) {
      z.innerHTML = sous.length ? "" : '<div class="empty">Aucun album pour l\'instant. Crée ton premier album avec « ＋ Album ».</div>';
    } else {
      z.innerHTML = "";
      chargerPageAlbum();
    }
  }

  function resetAlbumMedias() { aOffset = 0; aTotal = 0; aFin = false; aEtat = { mois: null, grille: null }; }
  async function chargerPageAlbum() {
    if (albumCourant == null || aFin || aCharge) return;
    aCharge = true; montrerChargement(true);
    try {
      const d = await (await fetch("/api/photos?album_id=" + albumCourant + "&limit=" + PAGE + "&offset=" + aOffset)).json();
      aTotal = d.total;
      if (!aOffset && !d.items.length) {
        $("alb-medias").innerHTML = '<div class="empty">Cet album est vide. Ajoute des médias avec « Ajouter des médias ».</div>';
      }
      appendMedias($("alb-medias"), d.items, aEtat);
      aOffset += d.items.length;
      if (aOffset >= aTotal || !d.items.length) aFin = true;
    } catch (e) { /* silencieux */ }
    aCharge = false; montrerChargement(false);
    if (!aFin) verifierSentinelle();
  }

  async function creerAlbum() {
    const nom = (prompt("Nom du nouvel album :") || "").trim();
    if (!nom) return;
    try {
      const r = await fetch("/api/albums", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom, parent_id: albumCourant }),
      });
      if (!r.ok) throw new Error();
      await chargerAlbums();
      renderAlbums();
    } catch (e) { message("Impossible de créer l'album.", "err"); }
  }

  async function renommerAlbum() {
    if (albumCourant == null) return;
    const a = albumParId(albumCourant);
    const nom = (prompt("Renommer l'album :", a ? a.nom : "") || "").trim();
    if (!nom) return;
    try {
      const r = await fetch("/api/albums/" + albumCourant, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom }),
      });
      if (!r.ok) throw new Error();
      await chargerAlbums();
      renderAlbums();
    } catch (e) { message("Impossible de renommer l'album.", "err"); }
  }

  async function supprimerAlbum(id) {
    const a = albumParId(id);
    if (!confirm("Supprimer l'album « " + (a ? a.nom : "") + " » ?\nLes médias ne sont pas supprimés : ils repassent en « non classés », et les sous-albums remontent d'un cran.")) return;
    try {
      const r = await fetch("/api/albums/" + id, { method: "DELETE" });
      if (!r.ok) throw new Error();
      if (albumCourant === id) albumCourant = a && a.parent_id != null ? a.parent_id : null;
      await chargerAlbums();
      renderAlbums();
      message("Album supprimé.", "ok");
    } catch (e) { message("Impossible de supprimer l'album.", "err"); }
  }

  // ---- Sélecteur d'album dans la visionneuse ----
  function majSelectAlbum() {
    const sel = $("ph-lb-album");
    if (!sel) return;
    const opts = ['<option value="">— Aucun (non classé)</option>'];
    (function ajouter(parentId, prof) {
      albumsEnfants(parentId).forEach((a) => {
        opts.push('<option value="' + a.id + '">' + "　".repeat(prof) + esc(a.nom) + "</option>");
        ajouter(a.id, prof + 1);
      });
    })(null, 0);
    sel.innerHTML = opts.join("");
    if (lbMedia) sel.value = lbMedia.album_id != null ? String(lbMedia.album_id) : "";
  }

  async function changerAlbumMedia() {
    if (lbId == null) return;
    const v = $("ph-lb-album").value;
    try {
      const r = await fetch("/api/photos/" + lbId, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ album_id: v === "" ? null : +v }),
      });
      if (!r.ok) throw new Error();
      if (lbMedia) lbMedia.album_id = v === "" ? null : +v;
      await chargerAlbums();
      if (vueActive === "albums") renderAlbums();
      message("Rangé.", "ok");
    } catch (e) { message("Impossible de ranger le média.", "err"); }
  }

  // ---- Modale d'ajout multiple (médias NON classés seulement, paginée) ----
  function ouvrirPicker() {
    if (albumCourant == null) return;
    pickerChoisis = new Set();
    pkOffset = 0; pkTotal = 0; pkFin = false; pkCharge = false;
    const g = $("alb-picker-grille");
    g.innerHTML = '<div class="ph-grille" id="alb-picker-int"></div>';
    $("alb-picker-nb").textContent = "0 sélectionné";
    $("alb-picker").style.display = "flex";
    if (pkObs) pkObs.disconnect();
    pkObs = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) chargerPagePicker();
    }, { root: g, rootMargin: "300px" });
    chargerPagePicker();
  }
  async function chargerPagePicker() {
    if (pkFin || pkCharge) return;
    pkCharge = true;
    try {
      const d = await (await fetch("/api/photos?non_classe=1&limit=" + PAGE + "&offset=" + pkOffset)).json();
      pkTotal = d.total;
      const grille = $("alb-picker-int");
      if (!pkOffset && !d.items.length) {
        $("alb-picker-grille").innerHTML = '<div class="empty">Aucun média non classé à ajouter.</div>';
        pkFin = true; pkCharge = false; return;
      }
      d.items.forEach((p) => {
        const wrap = document.createElement("div");
        wrap.className = "alb-pick"; wrap.setAttribute("data-pick", p.id);
        const tmp = document.createElement("template"); tmp.innerHTML = vignette(p);
        wrap.appendChild(tmp.content.firstElementChild);
        wrap.addEventListener("click", () => {
          if (pickerChoisis.has(p.id)) { pickerChoisis.delete(p.id); wrap.classList.remove("choisi"); }
          else { pickerChoisis.add(p.id); wrap.classList.add("choisi"); }
          $("alb-picker-nb").textContent = pickerChoisis.size + " sélectionné" + (pickerChoisis.size > 1 ? "s" : "");
        });
        grille.appendChild(wrap);
      });
      pkOffset += d.items.length;
      if (pkOffset >= pkTotal || !d.items.length) pkFin = true;
      let sent = $("alb-picker-sent");
      if (!sent && !pkFin) {
        sent = document.createElement("div"); sent.id = "alb-picker-sent"; sent.style.height = "1px";
        $("alb-picker-grille").appendChild(sent);
        pkObs.observe(sent);
      }
    } catch (e) { /* silencieux */ }
    pkCharge = false;
  }
  function fermerPicker() {
    $("alb-picker").style.display = "none";
    if (pkObs) { pkObs.disconnect(); pkObs = null; }
  }
  async function validerPicker() {
    if (albumCourant == null || !pickerChoisis.size) { fermerPicker(); return; }
    try {
      const r = await fetch("/api/albums/" + albumCourant + "/medias", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: [...pickerChoisis] }),
      });
      if (!r.ok) throw new Error();
      fermerPicker();
      await chargerAlbums();
      renderAlbums();
      message("Médias ajoutés à l'album.", "ok");
    } catch (e) { message("Impossible d'ajouter les médias.", "err"); }
  }

  // ---- Visionneuse ----
  function metaLightbox() {
    const p = lbMedia;
    if (!p) { $("ph-lb-meta").innerHTML = ""; return; }
    const m = [];
    if (p.nom) m.push(esc(p.nom));
    if (p.type === "video") m.push("▶ vidéo" + (p.duree_s ? " " + formatDuree(p.duree_s) : ""));
    if (p.prise_le) m.push(new Date(p.prise_le).toLocaleDateString("fr-FR",
      { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" }));
    m.push(p.latitude != null ? p.latitude.toFixed(4) + ", " + p.longitude.toFixed(4) : "sans lieu");
    $("ph-lb-meta").innerHTML = m.join(" · ");
  }

  async function ouvrirLightbox(id) {
    const cached = cacheMedia.get(id);
    const type = cached ? cached.type : "photo";
    lbId = id;
    lbMedia = cached && cached.prise_le !== undefined ? cached : null;
    const img = $("ph-lb-img"), vid = $("ph-lb-video");
    if (type === "video") {
      img.style.display = "none"; img.removeAttribute("src");
      vid.src = "/api/photos/" + id + "/fichier";
      vid.style.display = "";
    } else {
      vid.pause(); vid.removeAttribute("src"); vid.load(); vid.style.display = "none";
      img.style.display = "";
      img.src = "/api/photos/" + id + "/fichier";
    }
    $("ph-lb-editlieu").style.display = "none";
    $("ph-lieu-res").innerHTML = "";
    $("ph-lieu-q").value = "";
    $("ph-lightbox").style.display = "flex";
    // Métadonnées complètes (depuis le cache, ou récupérées si tuile issue de la carte)
    if (!lbMedia) {
      try { lbMedia = await (await fetch("/api/photos/" + id)).json(); cacheMedia.set(id, lbMedia); }
      catch (e) { lbMedia = null; }
    }
    if (lbId !== id) return; // l'utilisateur a déjà changé de média
    metaLightbox();
    $("ph-lb-album").value = lbMedia && lbMedia.album_id != null ? String(lbMedia.album_id) : "";
  }
  function fermerLightbox() {
    $("ph-lightbox").style.display = "none";
    $("ph-lb-img").removeAttribute("src");
    const vid = $("ph-lb-video");
    vid.pause(); vid.removeAttribute("src"); vid.load(); vid.style.display = "none";
    lbId = null; lbMedia = null;
  }
  async function supprimerCourante() {
    if (lbId == null || !confirm("Supprimer ce média ? Il ira à la corbeille (restaurable 30 jours, dans Réglages, page Corbeille).")) return;
    const id = lbId;
    try {
      const rep = await fetch("/api/photos/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      fermerLightbox();
      document.querySelectorAll('[data-ph="' + id + '"]').forEach((el) => {
        (el.closest(".alb-pick") || el).remove();
      });
      cacheMedia.delete(id);
      totalMedias = Math.max(0, totalMedias - 1); dTotal = totalMedias; majSousTitre();
      await chargerAlbums();
      if (vueActive === "carte") renderCarte();
      else if (vueActive === "albums") renderAlbums();
      message("Média supprimé.", "ok");
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  function telechargerCourant() {
    if (lbId == null) return;
    const a = document.createElement("a");
    a.href = "/api/photos/" + lbId + "/fichier?dl=1";
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  // Télécharge chaque média sélectionné individuellement, dans son format d'origine.
  async function telechargerSelection(ids) {
    if (!ids.length) { message("Sélectionne au moins un média.", "err"); return; }
    message("Téléchargement de " + ids.length + " fichier" + (ids.length > 1 ? "s" : "") + "…", "");
    for (let i = 0; i < ids.length; i++) {
      const a = document.createElement("a");
      a.href = "/api/photos/" + ids[i] + "/fichier?dl=1";
      a.download = "";
      document.body.appendChild(a);
      a.click();
      a.remove();
      await new Promise((r) => setTimeout(r, 400)); // léger décalage : évite le blocage du navigateur
    }
    message(ids.length + " fichier" + (ids.length > 1 ? "s" : "") + " téléchargé" + (ids.length > 1 ? "s" : "") + ".", "ok");
  }

  // Clic sur une vignette : en mode sélection d'album -> (dé)sélectionne ; sinon -> visionneuse.
  function surClicMedia(id, el) {
    if (vueActive === "albums" && albSel) {
      if (albChoisis.has(id)) { albChoisis.delete(id); el.classList.remove("choisi"); }
      else { albChoisis.add(id); el.classList.add("choisi"); }
      majAlbDl();
    } else {
      ouvrirLightbox(id);
    }
  }
  function majAlbDl() {
    const b = $("alb-dl");
    if (b) b.textContent = "Télécharger" + (albChoisis.size ? " (" + albChoisis.size + ")" : "");
  }
  function basculerSelAlbum() {
    albSel = !albSel;
    albChoisis = new Set();
    $("alb-selection").textContent = albSel ? "Terminer la sélection" : "Sélectionner";
    $("alb-dl").style.display = albSel ? "" : "none";
    $("alb-medias").querySelectorAll(".choisi").forEach((el) => el.classList.remove("choisi"));
    majAlbDl();
  }

  // ---- Édition du lieu (recherche par nom via géocodage serveur) ----
  function basculerEditLieu() {
    const z = $("ph-lb-editlieu");
    const ouvert = z.style.display !== "none";
    z.style.display = ouvert ? "none" : "block";
    if (!ouvert) $("ph-lieu-q").focus();
  }
  async function chercherLieu() {
    const q = $("ph-lieu-q").value.trim();
    const zone = $("ph-lieu-res");
    if (q.length < 2) { zone.innerHTML = '<div class="ph-lieu-vide">Tape au moins 2 caractères.</div>'; return; }
    zone.innerHTML = '<div class="ph-lieu-vide">Recherche…</div>';
    try {
      const rep = await fetch("/api/photos/geocoder?q=" + encodeURIComponent(q));
      if (!rep.ok) throw new Error();
      const d = await rep.json();
      if (!d.resultats.length) { zone.innerHTML = '<div class="ph-lieu-vide">Aucun lieu trouvé.</div>'; return; }
      zone.innerHTML = "";
      d.resultats.forEach((r) => {
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = r.nom;
        b.addEventListener("click", () => definirLieu(r.latitude, r.longitude));
        zone.appendChild(b);
      });
    } catch (e) {
      zone.innerHTML = '<div class="ph-lieu-vide">Recherche indisponible (accès Internet ?).</div>';
    }
  }
  async function definirLieu(lat, lon) {
    if (lbId == null) return;
    try {
      const rep = await fetch("/api/photos/" + lbId, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ latitude: lat, longitude: lon }),
      });
      if (!rep.ok) throw new Error();
      if (lbMedia) { lbMedia.latitude = lat; lbMedia.longitude = lon; }
      metaLightbox();
      $("ph-lb-editlieu").style.display = "none";
      if (vueActive === "carte") renderCarte();
      message(lat == null ? "Lieu retiré." : "Lieu mis à jour.", "ok");
    } catch (e) { message("Échec de la mise à jour du lieu.", "err"); }
  }

  // ---- Régénération des aperçus vidéo (après installation de ffmpeg) ----
  async function regenererVideos() {
    const btn = $("ph-regen");
    const t = btn.textContent;
    btn.disabled = true; btn.textContent = "Régénération…";
    try {
      const d = await (await fetch("/api/photos/regenerer-videos", { method: "POST" })).json();
      if (!d.total) message("Aucune vidéo à traiter.", "ok");
      else if (d.echecs) message(d.faits + "/" + d.total + " aperçus régénérés · " + d.echecs + " échec" + (d.echecs > 1 ? "s" : "") + " (ffmpeg est-il installé ?).", d.faits ? "ok" : "err");
      else message(d.faits + " aperçu" + (d.faits > 1 ? "s" : "") + " vidéo régénéré" + (d.faits > 1 ? "s" : "") + ".", "ok");
      await charger();
    } catch (e) { message("Échec de la régénération.", "err"); }
    finally { btn.disabled = false; btn.textContent = t; }
  }

  // ---- Ajout de médias (upload) ----
  async function televerser(fichiers) {
    if (!fichiers || !fichiers.length) return;
    const btn = $("ph-upload");
    btn.disabled = true;
    btn.textContent = "Envoi de " + fichiers.length + " fichier" + (fichiers.length > 1 ? "s" : "") + "…";
    try {
      const fd = new FormData();
      [...fichiers].forEach((f) => fd.append("files", f));
      const rep = await fetch("/api/photos", { method: "POST", body: fd });
      const d = await rep.json();
      if (!rep.ok) throw new Error(d.detail || "");
      let txt = d.ajoutees + " média" + (d.ajoutees > 1 ? "s" : "") + " ajouté" + (d.ajoutees > 1 ? "s" : "") +
                " · " + d.avec_gps + " avec position GPS";
      if (d.ignorees) txt += " · " + d.ignorees + " fichier" + (d.ignorees > 1 ? "s" : "") + " ignoré" + (d.ignorees > 1 ? "s" : "");
      message(txt, "ok");
      await charger();
      await chargerAlbums();
    } catch (e) { message("Échec de l'envoi des fichiers.", "err"); }
    finally {
      btn.disabled = false;
      btn.textContent = "＋ Ajouter photos / vidéos";
      $("ph-fichiers").value = "";
    }
  }

  // ---- Branchements ----
  $("ph-upload").addEventListener("click", () => $("ph-fichiers").click());
  $("ph-fichiers").addEventListener("change", () => televerser($("ph-fichiers").files));
  $("ph-regen").addEventListener("click", regenererVideos);
  $("ph-vue-date").addEventListener("click", ouvrirDate);
  $("ph-vue-carte").addEventListener("click", ouvrirCarte);
  $("ph-vue-albums").addEventListener("click", ouvrirAlbums);
  $("alb-nouveau").addEventListener("click", creerAlbum);
  $("alb-ajouter").addEventListener("click", ouvrirPicker);
  $("alb-renommer").addEventListener("click", renommerAlbum);
  $("alb-supprimer").addEventListener("click", () => { if (albumCourant != null) supprimerAlbum(albumCourant); });
  $("alb-selection").addEventListener("click", basculerSelAlbum);
  $("alb-dl").addEventListener("click", () => telechargerSelection([...albChoisis]));
  $("alb-picker-annuler").addEventListener("click", fermerPicker);
  $("alb-picker-ok").addEventListener("click", validerPicker);
  $("alb-picker").addEventListener("click", (e) => { if (e.target === $("alb-picker")) fermerPicker(); });
  $("ph-lb-album").addEventListener("change", changerAlbumMedia);
  $("lot-lieu-chercher").addEventListener("click", chercherLotLieu);
  $("lot-lieu-q").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); chercherLotLieu(); } });
  $("lot-lieu-annuler").addEventListener("click", fermerLotLieu);
  $("lot-lieu").addEventListener("click", (e) => { if (e.target === $("lot-lieu")) fermerLotLieu(); });
  $("ph-lb-fermer").addEventListener("click", fermerLightbox);
  $("ph-lb-suppr").addEventListener("click", supprimerCourante);
  $("ph-lb-dl").addEventListener("click", telechargerCourant);
  $("ph-lb-lieu").addEventListener("click", basculerEditLieu);
  $("ph-lieu-chercher").addEventListener("click", chercherLieu);
  $("ph-lieu-retirer").addEventListener("click", () => definirLieu(null, null));
  $("ph-lieu-annuler").addEventListener("click", () => { $("ph-lb-editlieu").style.display = "none"; });
  $("ph-lieu-q").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); chercherLieu(); } });
  $("ph-lightbox").addEventListener("click", (e) => { if (e.target === $("ph-lightbox")) fermerLightbox(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && lbId != null) fermerLightbox(); });

  // La galerie se charge d'elle-même quand elle devient visible (défilement infini) ;
  // les albums, à la première ouverture du secteur.
  Hub.auChargement("photos", chargerAlbums);
})();
