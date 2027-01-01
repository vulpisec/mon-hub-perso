/* =========================================================
   MODULE FRIGO / STOCK — aliments, unités, scan, macros (OFF)
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);

  // Produit sélectionné via recherche/scan (porte les macros à enregistrer).
  let produit = null;
  // Outils de scan caméra.
  let scanStream = null, scanLoop = null, detector = null;

  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("stock-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function num(v) { return (Math.round(v * 100) / 100).toLocaleString("fr-FR"); }

  function quantiteLisible(q, u) {
    return num(q) + " " + (u === "unité" ? (q > 1 ? "unités" : "unité") : u);
  }

  function macrosTexte(o, prefixe) {
    if (o.kcal == null && o.proteines == null && o.glucides == null && o.lipides == null) return "";
    const bouts = [];
    if (o.kcal != null) bouts.push("<b>" + num(o.kcal) + "</b> kcal");
    if (o.proteines != null) bouts.push(num(o.proteines) + " g prot.");
    if (o.glucides != null) bouts.push(num(o.glucides) + " g gluc.");
    if (o.lipides != null) bouts.push(num(o.lipides) + " g lip.");
    return (prefixe || "") + bouts.join(" · ");
  }

  // ---- Rayons et tuiles (lot 42) ----
  const RAYONS = [["vite", "À finir vite"], ["frais", "À garder à l'œil"], ["placard", "Longue conservation et sans date"]];
  function joursRestants(o) {
    if (!o.date_peremption) return null;
    const auj = new Date(); auj.setHours(12, 0, 0, 0);
    return Math.round((new Date(o.date_peremption + "T12:00:00") - auj) / 86400000);
  }
  function rayon(o) { const j = joursRestants(o); return j == null || j > 60 ? "placard" : j <= 3 ? "vite" : "frais"; }
  function tuileProduit(o) {
    const j = joursRestants(o), macros = macrosTexte(o, "");
    const etat = j == null ? "Sans date" : j < -1 ? "Périmé depuis " + -j + " jours" : j === -1 ? "Périmé depuis hier" : j === 0 ? "À finir aujourd'hui" : j === 1 ? "À finir demain"
      : j <= 60 ? "Encore " + j + " jours" : "Jusqu'au " + new Date(o.date_peremption + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" });
    // Jauge : pleine à 14 jours et plus, vide le jour de la péremption.
    const part = j == null ? null : Math.max(4, Math.min(100, j / 14 * 100));
    return '<div class="fr-tuile stock-ligne' + (j != null && j <= 3 ? " vite" : "") + (j != null && j < 0 ? " perime" : "") + '" data-ligne="' + o.id + '">' +
      '<div class="fr-haut"><b class="name">' + esc(o.nom) + '</b><button type="button" class="stock-qte-disp" data-qte="' + o.id + '" title="Changer la quantité">' + quantiteLisible(o.quantite, o.unite) + "</button></div>" +
      '<div class="fr-etat">' + etat + "</div>" + (part != null ? '<div class="fr-jauge"><i style="width:' + part.toFixed(0) + '%"></i></div>' : "") +
      '<div class="meta">' + (o.marque ? esc(o.marque) + " · " : "") + (macros ? macros.replace(/<\/?b>/g, "") + " pour 100 g" : "macros non renseignées") + "</div>" +
      '<div class="fr-actions"><button type="button" class="bt-vide" data-manger="' + o.id + '">Je mange</button>' +
      '<button type="button" class="icon-btn danger" data-del="' + o.id + '" title="Retirer du stock" aria-label="Retirer ' + esc(o.nom).replace(/"/g, "&quot;") + ' du stock">✕</button></div></div>';
  }

  // ---- Liste du stock ----
  async function charger() {
    try {
      const rep = await fetch("/api/stock");
      const items = await rep.json();
      const zone = $("stock-list");
      if (items.length === 0) {
        zone.innerHTML = '<div class="empty">Frigo vide. Ouvre « Ajouter ou scanner un produit » pour commencer.</div>';
        $("stock-sub").textContent = "0 produit";
        return;
      }
      // Lot 42 : produits rangés par urgence, en tuiles, avec une jauge de fraîcheur.
      zone.innerHTML = RAYONS.map((r) => {
        const l = items.filter((o) => rayon(o) === r[0]);
        return l.length ? '<h4 class="fr-rayon">' + r[1] + " <span>" + l.length + (l.length > 1 ? " produits" : " produit") + '</span></h4><div class="fr-tuiles">' + l.map(tuileProduit).join("") + "</div>" : "";
      }).join("");
      stockActuel = items;

      $("stock-sub").textContent = items.length + (items.length > 1 ? " produits" : " produit");

      zone.querySelectorAll("[data-del]").forEach((b) =>
        b.addEventListener("click", () => supprimer(b.getAttribute("data-del"))));
      zone.querySelectorAll("[data-qte]").forEach((b) =>
        b.addEventListener("click", () => modifierQuantite(b.getAttribute("data-qte"))));
      zone.querySelectorAll("[data-manger]").forEach((b) =>
        b.addEventListener("click", () => formulaireManger(Number(b.getAttribute("data-manger")))));
    } catch (e) { message("Impossible de charger le stock.", "err"); }
  }

  // ---- Manger un produit du stock (lot 32) ----
  // Petit formulaire sous la ligne : grammes (ou unités pour un produit compté en unités).
  // Le hub ajoute la ligne au journal du jour (macros pour 100 g × quantité) et retire la quantité du stock.
  let stockActuel = [];
  function formulaireManger(id) {
    const o = stockActuel.find((x) => x.id === id);
    const ligne = document.querySelector('[data-ligne="' + id + '"]');
    if (!o || !ligne) return;
    const deja = ligne.querySelector(".stock-manger-form");
    if (deja) { deja.remove(); return; }
    const enUnites = ["g", "kg", "mL", "L"].indexOf(o.unite) < 0;
    const f = document.createElement("div");
    f.className = "stock-manger-form";
    f.innerHTML = '<input class="inv-input" type="number" min="0" step="any" value="' + (enUnites ? "1" : "100") + '" aria-label="Quantité mangée">' +
      '<select class="inv-input" aria-label="Unité">' + (enUnites ? '<option value="u">' + esc(o.unite) + "(s)</option>" : "") + '<option value="g">g</option></select>' +
      (enUnites && !o.poids_unite_g ? '<input class="inv-input" type="number" min="1" step="any" placeholder="1 ' + esc(o.unite) + ' = … g" aria-label="Poids d\'une unité en grammes" data-poids>' : "") +
      '<button class="inv-add" type="button" style="background:var(--recettes)">Manger</button>' +
      '<span class="aide">' + (o.kcal == null ? "macros inconnues : la ligne sera ajoutée sans calories" :
        enUnites && o.poids_unite_g ? "1 " + esc(o.unite) + " = " + o.poids_unite_g + " g" : "") + "</span>";
    ligne.appendChild(f);
    f.querySelector("input").focus();
    const valider = async () => {
      const q = parseFloat(String(f.querySelector("input").value).replace(",", "."));
      if (!(q > 0)) { message("Quantité invalide.", "err"); return; }
      const corps = f.querySelector("select").value === "u" ? { quantite: q } : { grammes: q };
      const p = f.querySelector("[data-poids]");
      if (p && p.value) corps.poids_unite_g = parseFloat(String(p.value).replace(",", "."));
      try {
        const r = await fetch("/api/stock/" + id + "/manger", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
        const d = await r.json();
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
        message("« " + o.nom + " » : " + d.grammes + " g ajoutés au journal" + (d.kcal != null ? " (" + Math.round(d.kcal) + " kcal)" : "") +
          (d.stock_inchange ? " ; stock inchangé (poids d'une unité inconnu)." : d.reste === 0 ? " ; produit épuisé (corbeille)." : "."), "ok");
        charger();
        if (window.HubMacros) window.HubMacros.rafraichir();
        if (window.HubJour) window.HubJour.rafraichir();
      } catch (e) { message("Refusé." + (e.message ? " " + e.message : ""), "err"); }
    };
    f.querySelector("button").addEventListener("click", valider);
    f.querySelectorAll("input").forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") valider(); }));
  }

  // ---- « Je mange » : le produit choisi (scan ou recherche) va au journal du jour, sans passer par le stock ----
  async function mangerProduit() {
    const nom = $("stock-nom").value.trim();
    if (!nom) { message("Scanne ou cherche un produit, ou donne un nom.", "err"); $("stock-nom").focus(); return; }
    const p = (produit && (!produit.nom || produit.nom === nom)) ? produit : {};
    const q = parseFloat($("stock-qte").value) || 1, u = $("stock-unite").value;
    const facteurs = { g: 1, kg: 1000, mL: 1, L: 1000 };
    let g = facteurs[u] ? q * facteurs[u] : null, detail;
    if (g == null) {
      const pu = p.portion_g || p.poids_g;
      const rep = prompt("Combien de grammes as-tu mangé ?" + (pu ? " (1 unité ≈ " + pu + " g d'après Open Food Facts)" : ""), pu ? String(Math.round(q * pu)) : "");
      if (rep === null) return;
      g = parseFloat(rep.replace(",", "."));
      if (!(g > 0)) { message("Quantité invalide.", "err"); return; }
      detail = Math.round(g) + " g (" + q + " unité" + (q > 1 ? "s" : "") + ")";
    } else detail = Math.round(g) + " g";
    const f = g / 100, v = (x) => x != null ? Math.round(x * f * 10) / 10 : null;
    try {
      const r = await fetch("/api/journal", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom: nom + (p.marque ? " (" + p.marque + ")" : ""), detail: detail,
          kcal: v(p.kcal), proteines: v(p.proteines), glucides: v(p.glucides), lipides: v(p.lipides) }) });
      if (!r.ok) throw new Error();
      $("stock-nom").value = ""; $("stock-qte").value = "1"; $("stock-date").value = "";
      $("stock-macros-apercu").innerHTML = ""; produit = null;
      message("« " + nom + " » ajouté au journal du jour" + (p.kcal != null ? " (" + Math.round(p.kcal * f) + " kcal)." : " (sans macros connues)."), "ok");
      if (window.HubMacros) window.HubMacros.rafraichir();
      if (window.HubJour) window.HubJour.rafraichir();
    } catch (e) { message("Échec de l'ajout au journal.", "err"); }
  }

  async function modifierQuantite(id) {
    const v = prompt("Nouvelle quantité :");
    if (v === null) return;
    const q = parseFloat(v.replace(",", "."));
    if (isNaN(q) || q < 0) { message("Quantité invalide.", "err"); return; }
    try {
      const rep = await fetch("/api/stock/" + id, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quantite: q }),
      });
      if (!rep.ok) throw new Error();
      charger();
    } catch (e) { message("Échec de la mise à jour.", "err"); }
  }

  async function supprimer(id) {
    if (!confirm("Retirer cet aliment du stock ?")) return;
    try {
      const rep = await fetch("/api/stock/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      charger(); message("Aliment retiré.", "ok");
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  // ---- Sélection d'un produit (depuis recherche ou scan) ----
  function choisirProduit(p) {
    produit = p;
    if (p.nom) $("stock-nom").value = p.nom;
    rechNum++;                       // une recherche encore en cours n'est plus attendue
    $("stock-resultats").innerHTML = "";
    $("stock-recherche").value = "";
    const m = macrosTexte(p, "Macros pour 100 g/mL : ");
    $("stock-macros-apercu").innerHTML = m
      ? '<div class="macros-apercu">' + m +
        (p.code_barres ? '<br><span style="color:var(--faint)">code-barres ' + esc(p.code_barres) + "</span>" : "") +
        "</div>"
      : '<div class="macros-apercu" style="color:var(--faint)">Aucune macro trouvée pour ce produit. Tu peux quand même l\'ajouter.</div>';
    $("stock-qte").focus();
  }

  // ---- Recherche par nom (Open Food Facts) ----
  let rechNum = 0;                   // numéro de la dernière recherche
  async function rechercher() {
    const q = $("stock-recherche").value.trim();
    if (!q) { $("stock-nom").focus(); return; }
    message("Recherche « " + q + " »…");
    const n = ++rechNum;
    try {
      // Aliments de base tout de suite, produits du commerce ensuite (lot 40).
      await Hub.chercherAliments(q, (liste, fini) => { if (n === rechNum) rendreResultats(liste, fini); });
    } catch (e) { if (n === rechNum) message("Recherche impossible (le serveur a-t-il Internet ?).", "err"); }
  }

  function rendreResultats(liste, fini) {
    const zone = $("stock-resultats");
    if (liste.length === 0) {
      zone.innerHTML = '<div class="empty">Aucun résultat. Tu peux saisir l\'aliment à la main ci-dessous.</div>';
      message("");
      return;
    }
    zone.innerHTML = liste.map((p, i) => {
      const macros = macrosTexte(p, "");
      return '<div class="stock-result"><div class="info">' +
          '<div class="n">' + esc(p.nom) + (p.marque ? ' <span style="color:var(--faint)">· ' + esc(p.marque) + "</span>" : "") + "</div>" +
          '<div class="m">' + (macros || "macros non renseignées") + "</div>" +
        "</div>" +
        '<button class="inv-add" data-pick="' + i + '" style="background:var(--frigo)">Choisir</button></div>';
    }).join("");
    zone.querySelectorAll("[data-pick]").forEach((b) =>
      b.addEventListener("click", () => choisirProduit(liste[parseInt(b.getAttribute("data-pick"), 10)])));
    message(fini ? "" : "Produits du commerce : recherche…");
  }

  // ---- Lookup par code-barres ----
  async function lookupCode(code) {
    code = (code || "").trim();
    if (!code) return;
    message("Recherche du produit " + code + "…");
    try {
      const rep = await fetch("/api/aliments/code-barres/" + encodeURIComponent(code));
      if (rep.status === 404) {
        $("stock-nom").value = "";
        produit = { code_barres: code };
        $("stock-macros-apercu").innerHTML = '<div class="macros-apercu" style="color:var(--faint)">Produit inconnu d\'Open Food Facts (code ' + esc(code) + "). Saisis le nom à la main.</div>";
        $("stock-nom").focus();
        message("Produit inconnu, à saisir manuellement.", "err");
        return;
      }
      if (!rep.ok) throw new Error();
      const p = await rep.json();
      choisirProduit(p);
      message("Produit trouvé : " + (p.nom || code), "ok");
    } catch (e) { message("Recherche impossible (le serveur a-t-il Internet ?).", "err"); }
  }

  // ---- Scan caméra ----
  async function ouvrirScan() {
    if (!("BarcodeDetector" in window)) {
      const code = prompt("Le scan caméra n'est pas géré par ce navigateur (essaie Chrome sur Android). Saisis le code-barres à la main :");
      if (code) lookupCode(code);
      return;
    }
    try {
      detector = detector || new window.BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a", "upc_e", "code_128"] });
      scanStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      const v = $("scan-video");
      v.srcObject = scanStream;
      await v.play();
      $("scan-modal").style.display = "flex";
      $("scan-status").textContent = "Vise un code-barres…";
      scanLoop = setInterval(async () => {
        try {
          const codes = await detector.detect(v);
          if (codes && codes.length) {
            const code = codes[0].rawValue;
            fermerScan();
            lookupCode(code);
          }
        } catch (e) { /* image non prête, on réessaie */ }
      }, 400);
    } catch (e) {
      fermerScan();
      const code = prompt("Caméra inaccessible. Saisis le code-barres à la main :");
      if (code) lookupCode(code);
    }
  }

  function fermerScan() {
    if (scanLoop) { clearInterval(scanLoop); scanLoop = null; }
    if (scanStream) { scanStream.getTracks().forEach((t) => t.stop()); scanStream = null; }
    $("scan-modal").style.display = "none";
  }

  // ---- Ajout au stock ----
  async function ajouter() {
    const nom = $("stock-nom").value.trim();
    if (!nom) { message("Donne un nom à l'aliment.", "err"); $("stock-nom").focus(); return; }
    const quantite = parseFloat($("stock-qte").value) || 1;
    const unite = $("stock-unite").value;
    const date_peremption = $("stock-date").value || null;
    const p = (produit && (!produit.nom || produit.nom === nom)) ? produit : {};
    const payload = {
      nom, quantite, unite, date_peremption,
      code_barres: p.code_barres || null, marque: p.marque || null,
      kcal: p.kcal, proteines: p.proteines, glucides: p.glucides, lipides: p.lipides,
      poids_unite_g: unite === "unité" ? (p.poids_g || p.portion_g || null) : null,
    };
    try {
      const rep = await fetch("/api/stock", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      if (!rep.ok) throw new Error();
      $("stock-nom").value = ""; $("stock-qte").value = "1"; $("stock-date").value = "";
      $("stock-macros-apercu").innerHTML = ""; produit = null;
      charger(); message("« " + nom + " » ajouté au stock.", "ok");
    } catch (e) { message("Échec de l'ajout.", "err"); }
  }

  // ---- Base CIQUAL (aliments bruts ANSES) ----
  async function ciqualStatus() {
    try {
      const s = await (await fetch("/api/ciqual/status")).json();
      $("ciqual-status").textContent = s.nb > 0
        ? "Base CIQUAL : " + s.nb.toLocaleString("fr-FR") + " aliments"
        : "Base CIQUAL : vide (importe le ZIP XML)";
    } catch (e) { $("ciqual-status").textContent = "Base CIQUAL : ?"; }
  }

  async function ciqualImporter(fichier) {
    if (!fichier) return;
    $("ciqual-btn").disabled = true;
    $("ciqual-btn").textContent = "Import en cours…";
    try {
      const fd = new FormData();
      fd.append("file", fichier);
      const rep = await fetch("/api/ciqual/importer", { method: "POST", body: fd });
      const data = await rep.json();
      if (!rep.ok) throw new Error(data.detail || "");
      message(data.importes.toLocaleString("fr-FR") + " aliments CIQUAL importés.", "ok");
      await ciqualStatus();
    } catch (e) {
      message("Échec de l'import CIQUAL." + (e.message ? " " + e.message : ""), "err");
    } finally {
      $("ciqual-btn").disabled = false;
      $("ciqual-btn").textContent = "Importer CIQUAL";
      $("ciqual-fichier").value = "";
    }
  }

  // ---- Branchements ----
  $("stock-add").addEventListener("click", ajouter);
  $("stock-manger").addEventListener("click", mangerProduit);
  $("stock-btn-recherche").addEventListener("click", rechercher);
  $("stock-recherche").addEventListener("keydown", (e) => { if (e.key === "Enter") rechercher(); });
  $("stock-nom").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouter(); });
  $("stock-btn-scan").addEventListener("click", ouvrirScan);
  $("scan-close").addEventListener("click", fermerScan);
  $("ciqual-btn").addEventListener("click", () => $("ciqual-fichier").click());
  $("ciqual-fichier").addEventListener("change", () => ciqualImporter($("ciqual-fichier").files[0]));

  // Utilisé par la liste de courses (« Terminer » avec rangement au frigo).
  // manger(id) : ouvre le petit formulaire d'un produit (bouton « Je mange » de l'accueil, lot 42).
  window.HubFrigo = { rafraichir: charger, manger: async function (id) {
    await charger();
    const l = document.querySelector('[data-ligne="' + id + '"]');
    if (!l) return;
    if (!l.querySelector(".stock-manger-form")) formulaireManger(id);
    l.scrollIntoView({ block: "center" });
  } };

  Hub.auChargement("cuisine", function () { charger(); ciqualStatus(); });
})();
