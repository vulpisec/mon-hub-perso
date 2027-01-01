/* =========================================================
   MODULE RECETTES — plats + macros calculées (/api/recettes)
   Ingrédients cherchés dans la même base que le frigo (Open Food Facts).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("rec-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function r1(v) { return (Math.round((v || 0) * 10) / 10).toLocaleString("fr-FR"); }
  function gEnt(v) { return Math.round(v || 0).toLocaleString("fr-FR"); }

  let ingredients = [];   // brouillon : {nom, grammes, kcal, proteines, glucides, lipides} (macros / 100 g)
  let resultats = [];     // derniers résultats de recherche
  let rechNum = 0;        // numéro de la dernière recherche
  let photo = null;       // File sélectionné
  let editionId = null;   // id de la recette en cours de modification (null = création)
  let recettes = [];      // dernière liste chargée (pour remplir le formulaire en édition)

  function macros100(p) {
    const b = [];
    if (p.kcal != null) b.push("<b>" + gEnt(p.kcal) + "</b> kcal");
    if (p.proteines != null) b.push(r1(p.proteines) + " g P");
    if (p.glucides != null) b.push(r1(p.glucides) + " g G");
    if (p.lipides != null) b.push(r1(p.lipides) + " g L");
    return b.length ? b.join(" · ") + " / 100 g" : "macros non renseignées";
  }

  function totaux() {
    const t = { kcal: 0, proteines: 0, glucides: 0, lipides: 0 };
    ingredients.forEach((i) => {
      const f = (parseFloat(i.grammes) || 0) / 100;
      ["kcal", "proteines", "glucides", "lipides"].forEach((k) => { if (i[k] != null) t[k] += i[k] * f; });
    });
    return t;
  }

  // ---- Recherche d'ingrédient ----
  async function rechercher() {
    const q = $("rec-ing-rech").value.trim();
    if (!q) return;
    const zone = $("rec-ing-resultats");
    zone.innerHTML = '<div class="rec-totaux" style="margin:6px 0">Recherche…</div>';
    const n = ++rechNum;
    try {
      await Hub.chercherAliments(q, (liste, fini) => { if (n === rechNum) rendreResultats(zone, liste, fini); });
    } catch (e) { if (n !== rechNum) return; zone.innerHTML = ""; message("Recherche impossible (le serveur a-t-il Internet ?).", "err"); return; }
  }

  // Appelée une ou deux fois (lot 40) : aliments de base d'abord, puis produits du commerce en dessous,
  // sans toucher aux lignes déjà affichées (un grammage en cours de saisie reste en place).
  function rendreResultats(zone, liste, fini) {
    const debut = zone.querySelector("[data-add]") ? resultats.length : 0;
    resultats = liste;
    if (!debut) zone.innerHTML = "";
    const attente = zone.querySelector("[data-attente]");
    if (attente) attente.remove();
    if (!resultats.length) { zone.innerHTML = '<div class="rec-totaux" style="margin:6px 0">Aucun produit trouvé.</div>'; return; }
    zone.insertAdjacentHTML("beforeend", resultats.slice(debut).map((p, k) => { const i = debut + k; return (
      '<div class="stock-result">' +
        '<div class="info">' +
          '<div class="n">' + esc(p.nom) + (p.marque ? ' <span style="color:var(--faint)">· ' + esc(p.marque) + "</span>" : "") + "</div>" +
          '<div class="m">' + macros100(p) + "</div>" +
        "</div>" +
        '<input class="inv-input rec-gram" type="number" min="0" step="1" value="100" data-g="' + i + '" title="grammes" aria-label="grammes">' +
        '<button class="inv-add" data-add="' + i + '" style="background:var(--recettes);flex:none">Ajouter</button>' +
      "</div>"
    ); }).join("") + (fini ? "" : '<div data-attente class="rec-totaux" style="margin:6px 0">Produits du commerce : recherche…</div>'));
    Array.from(zone.querySelectorAll("[data-add]")).slice(debut).forEach((b) => b.addEventListener("click", () => {
      const i = +b.getAttribute("data-add");
      const inp = zone.querySelector('[data-g="' + i + '"]');
      const g = parseFloat(inp && inp.value) || 100;
      ajouterIngredient(resultats[i], g);
    }));
  }

  function ajouterIngredient(p, grammes) {
    ingredients.push({
      nom: p.nom, grammes: grammes,
      kcal: p.kcal, proteines: p.proteines, glucides: p.glucides, lipides: p.lipides,
    });
    rechNum++;                       // la suite de la recherche n'est plus attendue
    $("rec-ing-rech").value = "";
    $("rec-ing-resultats").innerHTML = "";
    resultats = [];
    renderBrouillon();
  }

  function renderBrouillon() {
    const liste = $("rec-ing-liste");
    if (!ingredients.length) {
      liste.innerHTML = "";
    } else {
      liste.innerHTML = '<div class="list">' + ingredients.map((i, idx) => {
        const f = (parseFloat(i.grammes) || 0) / 100;
        const kc = i.kcal != null ? gEnt(i.kcal * f) + " kcal" : "—";
        return '<div class="rec-ing-row">' +
          '<div class="nm">' + esc(i.nom) + ' <span class="gr">' + gEnt(i.grammes) + " g</span></div>" +
          '<span class="kc">' + kc + "</span>" +
          '<button class="icon-btn danger" data-rem="' + idx + '" title="Retirer">✕</button>' +
        "</div>";
      }).join("") + "</div>";
      liste.querySelectorAll("[data-rem]").forEach((b) => b.addEventListener("click", () => {
        ingredients.splice(+b.getAttribute("data-rem"), 1);
        renderBrouillon();
      }));
    }
    renderTotaux();
  }

  function renderTotaux() {
    const z = $("rec-totaux");
    if (!ingredients.length) { z.innerHTML = "Ajoute des ingrédients pour voir les macros se calculer."; return; }
    const t = totaux();
    const port = parseInt($("rec-portions").value, 10) || 1;
    let html = "Total : <b>" + gEnt(t.kcal) + "</b> kcal · " + r1(t.proteines) + " g prot. · " +
               r1(t.glucides) + " g gluc. · " + r1(t.lipides) + " g lip.";
    if (port > 1) {
      html += "<br>Par portion (" + port + ") : <b>" + gEnt(t.kcal / port) + "</b> kcal · " +
              r1(t.proteines / port) + " / " + r1(t.glucides / port) + " / " + r1(t.lipides / port) + " g P/G/L";
    }
    z.innerHTML = html;
  }

  // ---- Photo ----
  $("rec-photo-btn").addEventListener("click", () => $("rec-photo").click());
  $("rec-photo").addEventListener("change", () => {
    photo = $("rec-photo").files[0] || null;
    $("rec-photo-nom").textContent = photo ? "📷 " + photo.name : "";
  });

  // ---- Enregistrement (création OU modification selon editionId) ----
  function resetFormulaire() {
    $("rec-nom").value = ""; $("rec-portions").value = "1"; $("rec-prep").value = "";
    ingredients = []; photo = null; $("rec-photo").value = ""; $("rec-photo-nom").textContent = "";
    $("rec-ing-resultats").innerHTML = "";
    editionId = null;
    $("rec-save").textContent = "Enregistrer la recette";
    $("rec-annuler").style.display = "none";
    renderBrouillon();
  }

  async function enregistrer() {
    const nom = $("rec-nom").value.trim();
    if (!nom) { message("Donne un nom au plat.", "err"); $("rec-nom").focus(); return; }
    if (!ingredients.length && !confirm("Aucun ingrédient ajouté. Enregistrer quand même ?")) return;
    const portions = parseInt($("rec-portions").value, 10) || 1;
    const preparation = $("rec-prep").value.trim();
    const btn = $("rec-save"); btn.disabled = true; btn.textContent = "Enregistrement…";
    try {
      let id = editionId;
      if (editionId) {
        const rep = await fetch("/api/recettes/" + editionId, {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ nom, portions, preparation, ingredients }),
        });
        if (!rep.ok) throw new Error();
      } else {
        const rep = await fetch("/api/recettes", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ nom, portions, preparation, ingredients }),
        });
        if (!rep.ok) throw new Error();
        id = (await rep.json()).id;
      }
      if (photo) {
        const form = new FormData(); form.append("file", photo);
        await fetch("/api/recettes/" + id + "/photo", { method: "POST", body: form });
      }
      const modif = !!editionId;
      resetFormulaire();
      await chargerGrille();
      message(modif ? "Recette « " + nom + " » modifiée." : "Recette « " + nom + " » enregistrée.", "ok");
    } catch (e) { message("Échec de l'enregistrement.", "err"); }
    finally { btn.disabled = false; btn.textContent = editionId ? "Enregistrer les modifications" : "Enregistrer la recette"; }
  }

  // ---- Passage en mode édition : recharge la recette dans le formulaire ----
  function editer(id) {
    const r = recettes.find((x) => String(x.id) === String(id));
    if (!r) return;
    editionId = r.id;
    $("rec-nom").value = r.nom;
    $("rec-portions").value = r.portions || 1;
    $("rec-prep").value = r.preparation || "";
    // Copie des ingrédients (macros déjà pour 100 g, comme dans le brouillon)
    ingredients = (r.ingredients || []).map((i) => ({
      nom: i.nom, grammes: i.grammes,
      kcal: i.kcal, proteines: i.proteines, glucides: i.glucides, lipides: i.lipides,
    }));
    photo = null; $("rec-photo").value = "";
    $("rec-photo-nom").textContent = r.a_photo ? "📷 photo actuelle conservée (choisis-en une pour la remplacer)" : "";
    $("rec-save").textContent = "Enregistrer les modifications";
    $("rec-annuler").style.display = "";
    renderBrouillon();
    message("Modification de « " + r.nom + " » — pense à enregistrer.", "ok");
    document.getElementById("rec-card").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ---- Grille des recettes enregistrées ----
  async function chargerGrille() {
    let recs;
    try { recs = await (await fetch("/api/recettes")).json(); }
    catch (e) { return; }
    recettes = recs;
    $("rec-sub").textContent = recs.length + (recs.length > 1 ? " recettes" : " recette");
    if (!recs.length) {
      $("rec-grille").innerHTML = '<div class="empty" style="grid-column:1/-1">Aucune recette pour l\'instant. Compose ton premier plat ci-dessus.</div>';
      return;
    }
    $("rec-grille").innerHTML = recs.map((r) => {
      const t = r.totaux || {};
      const port = r.portions || 1;
      const pgl = (t.proteines || 0) + (t.glucides || 0) + (t.lipides || 0);
      const w = (v) => (pgl > 0 ? (v || 0) / pgl * 100 : 0);
      const head = r.a_photo
        ? '<div class="rec-photo" style="background-image:url(/api/recettes/' + r.id + '/photo)">'
        : '<div class="rec-photo">✶';
      const ings = (r.ingredients && r.ingredients.length)
        ? '<div class="rec-ings">↳ ' + r.ingredients.map((i) => esc(i.nom)).join(", ") + "</div>" : "";
      // Préparation : menu dépliable natif <details>, fermé par défaut
      const prep = r.preparation
        ? '<details class="rec-prep-det"><summary>Préparation</summary>' +
          '<div class="steps">' + esc(r.preparation) + "</div></details>" : "";
      return '<div class="rec-card">' +
        head +
        '<button class="icon-btn rec-edit" data-edit="' + r.id + '" title="Modifier la recette">✎</button>' +
        '<button class="icon-btn danger rec-del" data-del="' + r.id + '" title="Supprimer">✕</button></div>' +
        '<div class="rec-info">' +
          '<div class="rec-nom">' + esc(r.nom) + " <span>· " + port + " port.</span></div>" +
          '<div class="rec-kcal">' + gEnt(t.kcal) + " kcal" +
            (port > 1 ? ' <small>· ' + gEnt((t.kcal || 0) / port) + " / portion</small>" : "") + "</div>" +
          '<div class="macro-track">' +
            '<div style="width:' + w(t.proteines) + '%;background:var(--frigo)"></div>' +
            '<div style="width:' + w(t.glucides) + '%;background:var(--inventaire)"></div>' +
            '<div style="width:' + w(t.lipides) + '%;background:var(--sport)"></div>' +
          "</div>" +
          '<div class="macro-list">' +
            '<div class="m"><i class="sw" style="background:var(--frigo)"></i>Protéines<span class="g">' + r1(t.proteines) + " g</span></div>" +
            '<div class="m"><i class="sw" style="background:var(--inventaire)"></i>Glucides<span class="g">' + r1(t.glucides) + " g</span></div>" +
            '<div class="m"><i class="sw" style="background:var(--sport)"></i>Lipides<span class="g">' + r1(t.lipides) + " g</span></div>" +
          "</div>" +
          ings +
          prep +
          '<div class="rec-actions">' +
            '<button type="button" class="sys-lien rec-cuisine" data-cuisine="' + r.id + '">🍳 J\'ai cuisiné</button>' +
            '<button type="button" class="sys-lien rec-courses" data-courses="' + r.id + '">🛒 Ajouter aux courses</button>' +
          "</div>" +
        "</div>" +
      "</div>";
    }).join("");
    $("rec-grille").querySelectorAll("[data-del]").forEach((b) =>
      b.addEventListener("click", () => supprimer(b.getAttribute("data-del"))));
    $("rec-grille").querySelectorAll("[data-edit]").forEach((b) =>
      b.addEventListener("click", () => editer(b.getAttribute("data-edit"))));
    $("rec-grille").querySelectorAll("[data-courses]").forEach((b) =>
      b.addEventListener("click", () => versCourses(b.getAttribute("data-courses"))));
    $("rec-grille").querySelectorAll("[data-cuisine]").forEach((b) =>
      b.addEventListener("click", () => cuisinee(b.getAttribute("data-cuisine"))));
  }

  // « J'ai cuisiné » : ingrédients retirés du frigo + portion ajoutée aux macros du jour.
  async function cuisinee(id) {
    const r = recettes.find((x) => String(x.id) === String(id));
    if (!r) return;
    const c = prompt("« " + r.nom + " » : combien de portions as-tu cuisinées ?", String(r.portions || 1));
    if (c === null) return;
    const m = prompt("Combien de portions as-tu mangées maintenant ? (0 = aucune, le reste se garde)", "1");
    if (m === null) return;
    const cuisinees = parseFloat(c.replace(",", ".")), mangees = parseFloat(m.replace(",", "."));
    if (!(cuisinees > 0) || !(mangees >= 0)) { message("Nombre de portions invalide.", "err"); return; }
    try {
      const x = await fetch("/api/recettes/" + r.id + "/cuisinee", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ portions_cuisinees: cuisinees, portions_mangees: mangees }),
      });
      const d = await x.json();
      if (!x.ok) throw new Error(d.detail || "");
      let t = "« " + d.recette + " » : ";
      t += d.retires.length ? "retiré du frigo — " + d.retires.join(" ; ") + "." : "rien à retirer du frigo.";
      if (d.a_verifier.length) t += " À ajuster à la main (compté en unités) : " + d.a_verifier.join(", ") + ".";
      if (d.journal) t += " Ajouté aux macros : " + Math.round(d.journal.kcal) + " kcal.";
      if (d.ajoutes_aux_courses && d.ajoutes_aux_courses.length) t += " Ajouté aux courses : " + d.ajoutes_aux_courses.join(", ") + ".";
      message(t, "ok");
      if (window.HubFrigo) window.HubFrigo.rafraichir();
      if (window.HubCourses) window.HubCourses.rafraichir();
      if (window.HubMacros) window.HubMacros.rafraichir();
      if (window.HubJour) window.HubJour.rafraichir();
    } catch (e) { message("Impossible d'enregistrer : " + (e.message || "erreur"), "err"); }
  }

  // Ingrédients de la recette -> liste de courses (moins ce qui est déjà au frigo).
  async function versCourses(id) {
    const r = recettes.find((x) => String(x.id) === String(id));
    if (!r) return;
    const rep = prompt("« " + r.nom + " » : pour combien de portions ?", String(r.portions || 1));
    if (rep === null) return;
    const portions = parseFloat(rep.replace(",", "."));
    if (!(portions > 0)) { message("Nombre de portions invalide.", "err"); return; }
    try {
      const x = await fetch("/api/courses/depuis-recette", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ recette_id: r.id, portions: portions }),
      });
      const d = await x.json();
      if (!x.ok) throw new Error(d.detail || "");
      const parts = [];
      if (d.ajoutes) parts.push(d.ajoutes + " ajouté(s)");
      if (d.regroupes) parts.push(d.regroupes + " regroupé(s) avec la liste");
      let t = "Courses — " + d.recette + " (" + portions.toLocaleString("fr-FR") + " port.) : " + (parts.join(", ") || "rien à acheter") + ".";
      if (d.deduits.length) t += " Déduit : " + d.deduits.join(" ; ") + ".";
      if (d.deja_au_frigo.length) t += " Déjà au frigo : " + d.deja_au_frigo.join(", ") + ".";
      message(t, "ok");
      if (window.HubCourses) window.HubCourses.rafraichir();
    } catch (e) { message("Ajout aux courses impossible" + (e.message ? " : " + e.message : "."), "err"); }
  }

  async function supprimer(id) {
    if (!confirm("Supprimer cette recette ?")) return;
    try {
      const rep = await fetch("/api/recettes/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      if (String(editionId) === String(id)) resetFormulaire();
      await chargerGrille();
      message("Recette supprimée.", "ok");
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  $("rec-ing-btn").addEventListener("click", rechercher);
  $("rec-ing-rech").addEventListener("keydown", (e) => { if (e.key === "Enter") rechercher(); });
  $("rec-portions").addEventListener("input", renderTotaux);
  $("rec-save").addEventListener("click", enregistrer);
  $("rec-annuler").addEventListener("click", () => { resetFormulaire(); message("Modification annulée.", "ok"); });

  Hub.auChargement("cuisine", chargerGrille);
})();
