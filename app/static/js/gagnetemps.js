/* =========================================================
   GAGNE-TEMPS — automatismes réunis dans un seul fichier :
   - Finance : opérations récurrentes
   - Courses : produits essentiels
   - Documents : dépôt intelligent et règles de rangement
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function msg(id, t, type) { const z = $(id); if (!z) return; z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  const euros = (v) => (Math.round(v * 100) / 100).toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €";
  function quand(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " à " + d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  async function appel(url, methode, corps) {
    const r = await fetch(url, { method: methode || "GET", headers: corps ? { "Content-Type": "application/json" } : {}, body: corps ? JSON.stringify(corps) : undefined });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "échec");
    return d;
  }

  // ---------------------------------------------------------------- Finance
  async function chargerRecurrences() {
    let d, cats = [];
    try { d = await appel("/api/finance/recurrences"); cats = await appel("/api/finance/categories"); } catch (x) { return; }
    const sel = $("recf-cat"), avant = sel.value;
    sel.innerHTML = '<option value="">Sans catégorie</option>' + cats.map((c) => '<option value="' + c.id + '">' + esc(c.nom) + "</option>").join("");
    sel.value = avant;
    const l = d.recurrences || [];
    $("recf-resume").textContent = l.length ? "Solde des opérations récurrentes actives : " + (d.solde_mensuel >= 0 ? "+" : "") + euros(d.solde_mensuel) + " par mois" : "";
    $("recf-liste").innerHTML = l.length ? l.map((x) =>
      '<div class="gt-ligne' + (x.actif ? "" : " inactif") + '">' +
        '<span class="gt-montant ' + x.type + '">' + (x.type === "revenu" ? "+" : "−") + euros(x.montant) + "</span>" +
        '<div class="gt-texte"><b>' + esc(x.libelle) + "</b><div class=\"gt-infos\">le " + x.jour_du_mois + " de chaque mois" +
          (x.categorie_nom ? " · " + esc(x.categorie_nom) : "") + (x.prochaine ? " · prochaine le " + new Date(x.prochaine + "T00:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) : (x.actif ? "" : " · en pause")) + "</div></div>" +
        '<button type="button" class="sys-lien" data-pause="' + x.id + '" data-actif="' + (x.actif ? "1" : "") + '">' + (x.actif ? "Pause" : "Reprendre") + "</button>" +
        '<button type="button" class="icon-btn danger" data-suppr-rec="' + x.id + '" title="Arrêter cette opération récurrente">✕</button>' +
      "</div>").join("") : '<div class="gt-vide">Aucune opération récurrente. Ajoute ton loyer, tes abonnements, ton salaire…</div>';
    $("recf-liste").querySelectorAll("[data-pause]").forEach((b) => b.addEventListener("click", async () => {
      try { await appel("/api/finance/recurrences/" + b.getAttribute("data-pause"), "PATCH", { actif: !b.getAttribute("data-actif") }); chargerRecurrences(); } catch (x) { msg("recf-msg", x.message, "err"); }
    }));
    $("recf-liste").querySelectorAll("[data-suppr-rec]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("Arrêter cette opération récurrente ? Les mouvements déjà créés restent. (Récupérable 30 jours dans la corbeille.)")) return;
      try { await appel("/api/finance/recurrences/" + b.getAttribute("data-suppr-rec"), "DELETE"); chargerRecurrences(); } catch (x) { msg("recf-msg", x.message, "err"); }
    }));
  }
  $("recf-type").addEventListener("change", () => { $("recf-cat").disabled = $("recf-type").value === "revenu"; });
  $("recf-ajouter").addEventListener("click", async () => {
    const corps = { type: $("recf-type").value, libelle: $("recf-libelle").value.trim(), montant: $("recf-montant").value,
      jour_du_mois: $("recf-jour").value, categorie_id: $("recf-cat").value || null, debut: $("recf-debut").value || null };
    try {
      const d = await appel("/api/finance/recurrences", "POST", corps);
      $("recf-libelle").value = ""; $("recf-montant").value = ""; $("recf-jour").value = "";
      msg("recf-msg", "Opération récurrente ajoutée" + (d.crees ? " (" + d.crees + " mouvement(s) déjà créé(s) pour ce mois)." : "."), "ok");
      chargerRecurrences();
      if (d.crees && window.HubFinance) window.HubFinance.rafraichir();
    } catch (x) { msg("recf-msg", x.message, "err"); }
  });
  Hub.auChargement("finance", chargerRecurrences);

  // ---------------------------------------------------------------- Essentiels
  async function chargerEssentiels() {
    let l;
    try { l = await appel("/api/essentiels"); } catch (x) { return; }
    $("ess-liste").innerHTML = l.length ? l.map((e) =>
      '<div class="gt-ligne"><div class="gt-texte"><b>' + esc(e.nom) + '</b><div class="gt-infos">au frigo : ' +
        (e.au_frigo ? e.au_frigo.toLocaleString("fr-FR") + " " + esc(e.unite || "") : "aucun") +
        " · ajouté aux courses à " + (e.seuil ? e.seuil.toLocaleString("fr-FR") + " " + esc(e.unite || "") + " ou moins" : "zéro") +
        (e.a_acheter ? " · acheter " + e.a_acheter.toLocaleString("fr-FR") + " " + esc(e.unite || "") : "") + "</div></div>" +
        '<button type="button" class="icon-btn danger" data-suppr-ess="' + e.id + '" title="Retirer des essentiels">✕</button></div>').join("")
      : '<div class="gt-vide">Aucun produit essentiel. Ajoute ce que tu ne veux jamais manquer (lait, œufs, café…).</div>';
    $("ess-liste").querySelectorAll("[data-suppr-ess]").forEach((b) => b.addEventListener("click", async () => {
      try { await appel("/api/essentiels/" + b.getAttribute("data-suppr-ess"), "DELETE"); msg("ess-msg", "Retiré des essentiels (récupérable 30 jours dans la corbeille).", "ok"); chargerEssentiels(); } catch (x) { msg("ess-msg", x.message, "err"); }
    }));
  }
  $("ess-ajouter").addEventListener("click", async () => {
    try {
      const d = await appel("/api/essentiels", "POST", { nom: $("ess-nom").value, seuil: $("ess-seuil").value || 0,
        a_acheter: $("ess-achat").value || null, unite: $("ess-unite").value });
      $("ess-nom").value = ""; $("ess-seuil").value = ""; $("ess-achat").value = "";
      msg("ess-msg", d.ajoutes_aux_courses && d.ajoutes_aux_courses.length ? "Ajouté — et mis sur la liste (il n'y en a plus au frigo)." : "Ajouté aux essentiels.", "ok");
      chargerEssentiels();
      if (window.HubCourses) window.HubCourses.rafraichir();
    } catch (x) { msg("ess-msg", x.message, "err"); }
  });
  window.HubEssentiels = { rafraichir: chargerEssentiels };
  Hub.auChargement("cuisine", chargerEssentiels);

  // ---------------------------------------------------------------- Documents
  const STATUTS = { range: "✅ rangé", a_classer: "📂 à classer", doublon: "↺ déjà présent", erreur: "⚠ erreur" };
  async function deposer(fichiers) {
    if (!fichiers || !fichiers.length) return;
    const form = new FormData();
    for (const f of fichiers) form.append("files", f);
    msg("doc-msg", "Analyse et rangement de " + fichiers.length + " document(s)…");
    try {
      const r = await fetch("/api/documents/depot", { method: "POST", body: form });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      $("depot-resultats").innerHTML = d.resultats.map((x) =>
        '<div class="gt-res ' + x.statut + '"><span>' + (STATUTS[x.statut] || x.statut) + "</span> " + esc(x.fichier) +
        (x.nom && x.statut !== "doublon" ? " → <b>" + esc(x.dossier + "/" + x.nom) + "</b>" : "") +
        (x.message ? ' <em>' + esc(x.message) + "</em>" : "") + "</div>").join("");
      msg("doc-msg", "");
      chargerRegles();
      if (window.HubDocuments && window.HubDocuments.rafraichir) window.HubDocuments.rafraichir();
    } catch (x) { msg("doc-msg", "Dépôt impossible" + (x.message ? " : " + x.message : "."), "err"); }
  }
  $("btn-depot").addEventListener("click", () => $("depot-fichiers").click());
  $("depot-fichiers").addEventListener("change", (e) => { deposer(e.target.files); e.target.value = ""; });

  async function chargerRegles() {
    let l;
    try { l = await appel("/api/documents/regles"); } catch (x) { return; }
    $("regles-liste").innerHTML = l.map((r) =>
      '<div class="gt-ligne' + (r.actif ? "" : " inactif") + '"><div class="gt-texte"><b>' + esc(r.nom) + "</b>" +
        '<div class="gt-infos">mots-clés : ' + r.mots_cles.map(esc).join(", ") + "<br>→ " + esc(r.dossier) + "/" + esc(r.nom_fichier) +
        " · " + r.nb_ranges + " document(s) rangé(s)</div></div>" +
        '<button type="button" class="sys-lien" data-regle-actif="' + r.id + '" data-actif="' + (r.actif ? "1" : "") + '">' + (r.actif ? "Désactiver" : "Activer") + "</button>" +
        '<button type="button" class="icon-btn danger" data-suppr-regle="' + r.id + '" title="Supprimer la règle">✕</button></div>').join("")
      || '<div class="gt-vide">Aucune règle.</div>';
    $("regles-liste").querySelectorAll("[data-regle-actif]").forEach((b) => b.addEventListener("click", async () => {
      try { await appel("/api/documents/regles/" + b.getAttribute("data-regle-actif"), "PATCH", { actif: !b.getAttribute("data-actif") }); chargerRegles(); } catch (x) { msg("regles-msg", x.message, "err"); }
    }));
    $("regles-liste").querySelectorAll("[data-suppr-regle]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("Supprimer cette règle ? Les documents déjà rangés ne bougent pas. (Récupérable 30 jours dans la corbeille.)")) return;
      try { await appel("/api/documents/regles/" + b.getAttribute("data-suppr-regle"), "DELETE"); chargerRegles(); } catch (x) { msg("regles-msg", x.message, "err"); }
    }));
  }
  $("regle-ajouter").addEventListener("click", async () => {
    try {
      await appel("/api/documents/regles", "POST", { nom: $("regle-nom").value, mots_cles: $("regle-mots").value,
        dossier: $("regle-dossier").value, nom_fichier: $("regle-fichier").value });
      ["regle-nom", "regle-mots", "regle-dossier", "regle-fichier"].forEach((i) => { $(i).value = ""; });
      msg("regles-msg", "Règle ajoutée.", "ok");
      chargerRegles();
    } catch (x) { msg("regles-msg", x.message, "err"); }
  });
  Hub.auChargement("notes", chargerRegles);
})();
