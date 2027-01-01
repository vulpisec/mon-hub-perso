/* animations.js — mouvements du hub, PC et téléphone (lot 44).
   Tout passe par ce fichier et par css/animations.css. Trois règles :
   - une animation part toujours d'un contenu déjà en place : si elle ne se joue pas, rien ne
     manque à l'écran (aucun élément n'attend la fin d'un mouvement pour devenir visible) ;
   - une donnée relue sans changement ne rejoue rien ;
   - html.sans-anim (posé par theme.js : bouton « Animations », ou réglage de l'appareil) coupe tout. */
(function () {
  "use strict";
  const DOUX = "cubic-bezier(.2,.7,.2,1)";
  const actives = () => !document.hidden && !document.documentElement.classList.contains("sans-anim") && typeof document.body.animate === "function";

  function jouer(el, images, options) {
    if (!el || !actives()) return null;
    return el.animate(images, Object.assign({ duration: 420, easing: DOUX, fill: "backwards" }, options));
  }

  // ---------------------------------------------------------------- Apparitions
  // Cartes qui montent l'une après l'autre. Seules celles qui se voient bougent.
  function entrer(elements) {
    if (!actives()) return;
    let rang = 0;
    elements.forEach((e) => {
      const r = e.getBoundingClientRect();
      if (!r.height || r.top > window.innerHeight || rang > 11) return;
      const retard = rang++ * 45;
      jouer(e, [{ opacity: 0, transform: "translateY(16px)" }, { opacity: 1, transform: "none" }], { delay: retard });
      dessiner(e, retard + 120);
    });
  }
  // Une vue remplace l'autre : elle arrive de la droite (sens 1), de la gauche (-1) ou d'en bas (0).
  function vue(el, sens) {
    jouer(el, [{ opacity: 0, transform: sens ? "translateX(" + sens * 34 + "px)" : "translateY(12px)" }, { opacity: 1, transform: "none" }], { duration: 280 });
  }
  function pop(el) { jouer(el, [{ transform: "scale(1)" }, { transform: "scale(1.28)" }, { transform: "scale(1)" }], { duration: 340 }); }

  // ---------------------------------------------------------------- Repère de l'onglet actif
  // Le fond de l'onglet actif (::before) glisse depuis la place de l'ancien.
  function place(el) { if (!el) return null; const r = el.getBoundingClientRect(); return { x: r.left, y: r.top, l: r.width, h: r.height }; }
  function glisser(el, avant) {
    if (!el || !avant || !avant.l) return;
    const r = place(el), dx = avant.x - r.x, dy = avant.y - r.y;
    if (!r.l || (!dx && !dy)) return;
    jouer(el, [{ transform: "translate(" + dx + "px," + dy + "px)", width: avant.l + "px" }, { transform: "none", width: r.l + "px" }], { duration: 300, pseudoElement: "::before" });
  }

  // ---------------------------------------------------------------- Graphiques
  const GRAPHES = ".an-part, .jg-p i, .fr-jauge i, .m-jauge span, .brs, .nuits, .hypnogramme, .m-courbe svg, .bl-cols, .bl-courbe svg";
  function tracer(g, retard) {
    const o = { duration: 700, delay: retard || 0 };
    if (g.matches(".an-part")) jouer(g, [{ strokeDasharray: "0 " + g.getAttribute("stroke-dasharray").split(" ")[1] }, { strokeDasharray: g.getAttribute("stroke-dasharray") }], Object.assign(o, { duration: 900 }));
    else if (g.matches(".brs, .nuits")) g.querySelectorAll("i").forEach((b, i) => jouer(b, [{ transform: "scaleY(0)" }, { transform: "none" }], { duration: 480, delay: (retard || 0) + i * (g.matches(".nuits") ? 45 : 14) }));
    else if (g.matches(".bl-cols")) g.querySelectorAll(".bl-pile").forEach((b, i) => jouer(b, [{ transform: "scaleY(0)" }, { transform: "none" }], { duration: 480, delay: (retard || 0) + i * 14 }));
    else if (g.matches("svg")) jouer(g, [{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], Object.assign(o, { duration: 900 }));
    else jouer(g, [{ transform: "scaleX(0)" }, { transform: "none" }], o);
  }
  function dessiner(zone, retard) {
    if (!zone || !actives()) return;
    if (zone.matches(GRAPHES)) tracer(zone, retard);
    zone.querySelectorAll(GRAPHES).forEach((g) => tracer(g, retard));
  }

  // ---------------------------------------------------------------- Contenu relu
  /* Remplace le contenu d'un bloc. Même contenu : on ne touche à rien. Premier affichage : les
     graphiques se dessinent. Ensuite, seul ce qui a changé bouge, depuis son ancienne valeur. */
  const connus = new WeakMap();              // bloc -> { html demandé, html tel que le navigateur l'a rangé }
  const DE_VALEUR = { ".an-part": (e) => e.getAttribute("stroke-dasharray"), ".jg-p i": (e) => e.style.width };
  function releve(zone) {
    const v = {};
    Object.keys(DE_VALEUR).forEach((s) => { v[s] = Array.from(zone.querySelectorAll(s), DE_VALEUR[s]); });
    v.dessins = Array.from(zone.querySelectorAll(".brs, .hypnogramme, .m-courbe svg"), (e) => e.outerHTML);
    v.pleins = zone.querySelectorAll(".plein").length;
    return v;
  }
  function remplacer(zone, html) {
    if (!zone) return;
    const c = connus.get(zone);
    if (c && c.html === html && c.range === zone.innerHTML) return;
    const avant = c && actives() ? releve(zone) : null;
    zone.innerHTML = html;
    connus.set(zone, { html: html, range: zone.innerHTML });
    if (!avant) { dessiner(zone); return; }
    const apres = releve(zone);
    zone.querySelectorAll(".an-part").forEach((e, i) => {
      const a = avant[".an-part"][i], b = apres[".an-part"][i];
      if (!a) tracer(e); else if (a !== b) jouer(e, [{ strokeDasharray: a }, { strokeDasharray: b }], { duration: 700 });
    });
    zone.querySelectorAll(".jg-p i").forEach((e, i) => {
      const a = avant[".jg-p i"][i], b = apres[".jg-p i"][i];
      if (a == null) tracer(e); else if (a !== b) jouer(e, [{ width: a }, { width: b }], { duration: 700 });
    });
    zone.querySelectorAll(".brs, .hypnogramme, .m-courbe svg").forEach((e, i) => { if (avant.dessins[i] !== apres.dessins[i]) tracer(e); });
    zone.querySelectorAll(".plein").forEach((e, i) => { if (i >= avant.pleins) jouer(e, [{ clipPath: "inset(100% 0 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { duration: 480, delay: (i - avant.pleins) * 60 }); });
  }

  // Case cochée : petit rebond, partout.
  document.addEventListener("change", (e) => { if (e.target.matches && e.target.matches('input[type="checkbox"]')) pop(e.target); });

  window.Anim = { entrer: entrer, vue: vue, pop: pop, place: place, glisser: glisser, dessiner: dessiner, remplacer: remplacer };
})();
