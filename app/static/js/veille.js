/* =========================================================
   VEILLE TECH — carte « Veille tech » du secteur Navi.
   API : /api/navi/veille (articles retenus d'un jour), /api/navi/veille/reglages,
         /api/navi/veille/sources (liste, ajout, modification), /api/navi/veille/lancer.
   Les titres et résumés viennent de sites extérieurs : toujours insérés en texte
   (textContent), liens limités à http(s) et ouverts sans transmettre l'adresse du hub.
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (!$("veille-card")) return;

  const CATS = { tech: "Tech", ia: "IA", cyber: "Cybersécurité", stack: "Tes technos" };
  let suivi = 0;

  function message(t, type) { const z = $("veille-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function jourFr(iso) {
    const d = new Date(iso + "T12:00:00");
    return d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short" });
  }
  async function api(url, options) {
    const r = await fetch(url, options);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }
  const json = (m, c) => ({ method: m, headers: { "Content-Type": "application/json" }, body: JSON.stringify(c) });

  // ------------------------------------------------------------------ articles
  function afficherEtat(e, r) {
    let t = "";
    if (e.en_cours) t = "En cours : " + (e.etape || "…");
    else if (e.bilan && e.bilan.erreur) t = "Dernière veille en échec : " + e.bilan.erreur;
    else if (e.bilan) t = "Dernière veille : " + e.bilan.retenus + " article(s), " + e.bilan.resumes_navi + " résumé(s) par Navi" +
      (e.bilan.sources_en_erreur ? ", " + e.bilan.sources_en_erreur + " source(s) en erreur" : "") +
      (e.bilan.navi_joignable === false ? " (Navi injoignable : chapôs des sites)" : "");
    $("veille-etat").textContent = t;
    $("veille-sub").textContent = r.actif ? "chaque nuit à " + r.heure : "désactivée";
    $("veille-lancer").disabled = !!e.en_cours;
  }

  function afficherArticles(d) {
    const z = $("veille-liste");
    z.textContent = "";
    if (!d.articles.length) { z.appendChild(el("div", "veille-vide", "Aucun article retenu pour ce jour.")); return; }
    let cat = null;
    d.articles.forEach((a) => {
      if (a.categorie !== cat) { cat = a.categorie; z.appendChild(el("div", "veille-cat", CATS[cat] || cat)); }
      const b = el("div", "veille-art");
      const h = el("div");
      if (/^https?:\/\//i.test(a.url)) {
        const l = el("a", null, a.titre);
        l.href = a.url; l.target = "_blank"; l.rel = "noopener noreferrer";
        h.appendChild(l);
      } else h.textContent = a.titre;
      b.appendChild(h);
      b.appendChild(el("div", "meta", a.source + (a.ma_stack && a.categorie !== "stack" ? " · 🔧 ta stack" : "") +
        (a.resume ? " · résumé de Navi" : a.chapo ? " · chapô du site" : "")));
      b.appendChild(el("p", null, a.resume || a.chapo || "(pas de résumé)"));
      z.appendChild(b);
    });
  }

  async function charger(jour) {
    try {
      const d = await api("/api/navi/veille" + (jour ? "?jour=" + encodeURIComponent(jour) : ""));
      const sel = $("veille-jour");
      const jours = d.jours.length ? d.jours : [d.jour];
      sel.textContent = "";
      jours.forEach((j) => { const o = el("option", null, jourFr(j)); o.value = j; sel.appendChild(o); });
      sel.value = d.jour;
      afficherArticles(d);
      afficherEtat(d.etat, d.reglages);
      remplirReglages(d.reglages);
      if (d.etat.en_cours) suivre();
    } catch (e) { message("Veille : " + e.message, "err"); }
  }

  function suivre() {
    clearTimeout(suivi);
    suivi = setTimeout(async () => {
      try {
        const d = await api("/api/navi/veille?jour=" + encodeURIComponent($("veille-jour").value || ""));
        afficherEtat(d.etat, d.reglages);
        if (d.etat.en_cours) suivre(); else charger("");
      } catch (e) { suivre(); }
    }, 5000);
  }

  async function lancer() {
    try {
      await api("/api/navi/veille/lancer", { method: "POST" });
      message("Veille lancée : lecture des sources, puis résumés par Navi (plusieurs minutes si Navi est joignable).", "ok");
      $("veille-lancer").disabled = true;
      suivre();
    } catch (e) { message(e.message, "err"); }
  }

  // ------------------------------------------------------------------ réglages et sources
  function remplirReglages(r) {
    if ($("veille-reglages").dataset.rempli) return;
    $("veille-actif").checked = !!r.actif;
    $("veille-heure").value = r.heure;
    $("veille-nombre").value = r.nombre;
    $("veille-resumes").checked = !!r.resumes;
    $("veille-reglages").dataset.rempli = "1";
  }

  async function enregistrer() {
    try {
      const r = await api("/api/navi/veille/reglages", json("PUT", {
        actif: $("veille-actif").checked, heure: $("veille-heure").value,
        nombre: Number($("veille-nombre").value), resumes: $("veille-resumes").checked,
      }));
      $("veille-sub").textContent = r.actif ? "chaque nuit à " + r.heure : "désactivée";
      message("Réglages de la veille enregistrés.", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  async function chargerSources() {
    let l = [];
    try { l = await api("/api/navi/veille/sources"); } catch (e) { message(e.message, "err"); return; }
    const z = $("veille-sources");
    z.textContent = "";
    l.forEach((s) => {
      const ligne = el("div", "veille-src");
      const coche = el("input"); coche.type = "checkbox"; coche.checked = s.actif; coche.title = "Source active";
      coche.addEventListener("change", () => modifier(s.id, { actif: coche.checked }));
      const nom = el("div", "veille-src-nom", s.nom);
      const info = el("small", s.derniere_erreur ? "ko" : null,
        s.derniere_erreur ? "erreur : " + s.derniere_erreur
          : s.derniere_lecture ? "lue le " + new Date(s.derniere_lecture).toLocaleString("fr-FR") + " · " + (s.nb == null ? "?" : s.nb) + " article(s)"
            : "jamais lue");
      nom.appendChild(info);
      const cat = el("select", "inv-input");
      Object.keys(CATS).forEach((k) => { const o = el("option", null, CATS[k]); o.value = k; cat.appendChild(o); });
      cat.value = s.categorie;
      cat.addEventListener("change", () => modifier(s.id, { categorie: cat.value }));
      ligne.append(coche, nom, cat);
      z.appendChild(ligne);
    });
  }

  async function modifier(id, corps) {
    try { await api("/api/navi/veille/sources/" + id, json("PATCH", corps)); message("Source modifiée.", "ok"); }
    catch (e) { message(e.message, "err"); chargerSources(); }
  }

  async function ajouter() {
    const b = $("veille-src-ajouter");
    b.disabled = true;
    message("Lecture du flux pour vérifier qu'il fonctionne…", "");
    try {
      const d = await api("/api/navi/veille/sources", json("POST", {
        nom: $("veille-src-nom").value, url: $("veille-src-url").value.trim(), categorie: $("veille-src-cat").value,
      }));
      $("veille-src-nom").value = ""; $("veille-src-url").value = "";
      message("Source ajoutée : " + d.nb_articles + " article(s) dans le flux, par exemple « " + d.exemple + " ».", "ok");
      chargerSources();
    } catch (e) { message(e.message, "err"); }
    b.disabled = false;
  }

  $("veille-reglages-btn").addEventListener("click", () => {
    const z = $("veille-reglages");
    z.hidden = !z.hidden;
    $("veille-reglages-btn").setAttribute("aria-expanded", String(!z.hidden));
    if (!z.hidden) chargerSources();
  });
  $("veille-enregistrer").addEventListener("click", enregistrer);
  $("veille-src-ajouter").addEventListener("click", ajouter);
  $("veille-lancer").addEventListener("click", lancer);
  $("veille-jour").addEventListener("change", () => charger($("veille-jour").value));

  Hub.auChargement("navi", () => charger(""));
})();
