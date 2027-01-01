/* =========================================================
   MODULE COURSES — liste de courses (/api/courses)
   Ajout à la main, cases à cocher en magasin, « Terminer » retire les
   articles cochés (et peut les ranger au frigo). Les recettes ajoutent
   leurs ingrédients via window.HubCourses (voir recettes.js).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  if (!$("crs-card")) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("crs-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  let charge = false;

  function quantite(a) {
    if (a.quantite == null) return "";
    let q = a.quantite, u = a.unite || "";
    if (u === "g" && q >= 1000) { q = q / 1000; u = "kg"; }
    if (u === "mL" && q >= 1000) { q = q / 1000; u = "L"; }
    const t = (Math.round(q * 100) / 100).toLocaleString("fr-FR");
    return u === "unité" ? t + (q > 1 ? " unités" : " unité") : t + " " + u;
  }

  function rendre(d) {
    const arts = d.articles || [];
    const coches = arts.filter((a) => a.coche).length;
    $("crs-sub").textContent = d.nb_restants ? d.nb_restants + " à acheter" : (arts.length ? "tout est pris" : "vide");
    $("crs-actions").hidden = coches === 0;
    $("crs-terminer").textContent = "✓ Terminer les courses (" + coches + ")";
    const z = $("crs-liste");
    if (!arts.length) { z.innerHTML = '<div class="empty">Rien à acheter pour l\'instant.</div>'; return; }
    z.innerHTML = '<div class="list">' + arts.map((a) =>
      '<div class="row crs-row' + (a.coche ? " coche" : "") + '">' +
        '<input type="checkbox" class="crs-case" data-coche="' + a.id + '"' + (a.coche ? " checked" : "") +
          ' aria-label="Pris : ' + esc(a.nom) + '">' +
        '<div class="crs-texte">' +
          '<div class="name">' + esc(a.nom) + (a.quantite != null ? ' <span class="crs-q">' + esc(quantite(a)) + "</span>" : "") + "</div>" +
          (a.note ? '<div class="meta">' + esc(a.note) + "</div>" : "") +
        "</div>" +
        '<button class="icon-btn danger" title="Retirer de la liste" aria-label="Retirer ' + esc(a.nom) + '" data-del="' + a.id + '">✕</button>' +
      "</div>").join("") + "</div>";
    z.querySelectorAll("[data-coche]").forEach((c) => c.addEventListener("change", () => cocher(c.getAttribute("data-coche"), c.checked)));
    z.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => retirer(b.getAttribute("data-del"))));
  }

  async function charger() {
    charge = true;
    try {
      const r = await fetch("/api/courses");
      if (!r.ok) throw new Error();
      rendre(await r.json());
    } catch (e) { message("Impossible de charger la liste.", "err"); }
  }

  async function ajouter() {
    const nom = $("crs-nom").value.trim();
    if (!nom) { $("crs-nom").focus(); return; }
    const q = $("crs-qte").value;
    try {
      const r = await fetch("/api/courses", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom: nom, quantite: q || null, unite: q ? ($("crs-unite").value || "unité") : null }),
      });
      if (!r.ok) throw new Error();
      $("crs-nom").value = ""; $("crs-qte").value = ""; $("crs-unite").value = "";
      $("crs-nom").focus();
      message("");
      charger();
    } catch (e) { message("Échec de l'ajout.", "err"); }
  }

  async function cocher(id, oui) {
    try {
      const r = await fetch("/api/courses/" + id, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ coche: oui }),
      });
      if (!r.ok) throw new Error();
    } catch (e) { message("Échec.", "err"); }
    charger();
  }

  async function retirer(id) {
    try {
      const r = await fetch("/api/courses/" + id, { method: "DELETE" });
      if (!r.ok) throw new Error();
      charger();
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  async function terminer() {
    const ranger = $("crs-ranger").checked;
    try {
      const r = await fetch("/api/courses/terminer", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ranger: ranger }),
      });
      if (!r.ok) throw new Error();
      const d = await r.json();
      message(d.retires + " article(s) retiré(s) de la liste" +
        (d.ranges ? ", rangé(s) au frigo — pense à corriger les quantités et dates de péremption." : "."), "ok");
      if (d.ranges && window.HubFrigo) window.HubFrigo.rafraichir();
      charger();
    } catch (e) { message("Échec.", "err"); }
  }

  $("crs-add").addEventListener("click", ajouter);
  $("crs-nom").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouter(); });
  $("crs-qte").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouter(); });
  $("crs-terminer").addEventListener("click", terminer);

  // Utilisé par les recettes : n'actualise que si la carte a déjà été chargée.
  window.HubCourses = { rafraichir: function () { if (charge) charger(); } };

  Hub.auChargement("cuisine", charger);
})();
