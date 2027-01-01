/* =========================================================
   MODULE OBJETS DE VALEUR — nom, quantité, prix (facultatif), utile ;
   lot 32 : achat, garantie (fin calculée, rappel 30 jours avant), facture rangée dans le coffre
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);

  function euro(v) {
    return v.toLocaleString("fr-FR", { maximumFractionDigits: 2 }) + " €";
  }
  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function message(texte, type) {
    const z = $("inv-msg");
    z.textContent = texte || "";
    z.className = "doc-msg" + (type ? " " + type : "");
  }

  function dateFr(iso) { return new Date(iso + "T00:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }); }
  function escA(s) { return esc(s).replace(/"/g, "&quot;"); }

  // Badges d'achat, de garantie et de facture (lot 32).
  function badges(o) {
    const b = [];
    if (o.garantie_fin) {
      const txt = o.garantie_etat === "expiree" ? "garantie finie le " + dateFr(o.garantie_fin)
        : "garantie jusqu'au " + dateFr(o.garantie_fin);
      b.push('<span class="inv-badge ' + o.garantie_etat + '">' + (o.garantie_etat === "bientot" ? "⚠ " : "🛡 ") + txt + "</span>");
    } else if (o.date_achat) b.push('<span class="inv-badge">acheté le ' + dateFr(o.date_achat) + "</span>");
    if (o.facture) b.push('<a class="inv-badge" href="/api/fichiers/' + Number(o.facture.id) + '/apercu" target="_blank" rel="noopener" title="Ouvrir la facture">🧾 facture</a>');
    if (o.magasin) b.push('<span class="inv-badge">' + esc(o.magasin) + "</span>");
    return b.length ? '<div class="inv-badges">' + b.join("") + "</div>" : "";
  }

  let objetsActuels = [];
  // La facture d'un objet est cachée de Documents tant que le lien existe (lot 75) : la page suit chaque changement.
  function rafraichirDocuments() {
    if (window.HubDocuments && window.HubDocuments.rafraichir) window.HubDocuments.rafraichir();
  }

  async function charger() {
    try {
      const rep = await fetch("/api/objets");
      const objets = await rep.json();
      objetsActuels = objets;
      const zone = $("inv-list");

      if (objets.length === 0) {
        zone.innerHTML =
          '<div class="empty">Aucun objet pour l\'instant. Ajoute-en un ci-dessus.</div>';
        $("inv-sub").textContent = "0 objet";
        return;
      }

      let total = 0;
      let html = '<div class="list">';
      objets.forEach((o) => {
        let meta;
        if (o.prix != null) {
          const t = o.prix * o.quantite;
          total += t;
          meta = euro(o.prix) + " l'unité" + (o.quantite > 1 ? " · total " + euro(t) : "");
        } else {
          meta = "prix non renseigné";
        }
        const cls = o.utile ? "ok" : "off";
        const lib = o.utile ? "Utile" : "Pas utile";
        html +=
          '<div class="row inv-ligne" data-objet="' + o.id + '">' +
            "<div>" +
              '<div class="name">' + esc(o.nom) + "</div>" +
              '<div class="meta">' + meta + "</div>" + badges(o) +
            "</div>" +
            '<div class="inv-right">' +
              '<div class="qte-step">' +
                '<button data-dec="' + o.id + '" title="Diminuer">−</button>' +
                '<span class="q">' + o.quantite + "</span>" +
                '<button data-inc="' + o.id + '" title="Augmenter">+</button>' +
              "</div>" +
              '<span class="pill toggle ' + cls + '" data-toggle="' + o.id + '">' + lib + "</span>" +
              '<button class="icon-btn" data-detail="' + o.id + '" title="Achat, garantie, facture" aria-label="Achat, garantie et facture de ' + escA(o.nom) + '">✎</button>' +
              '<button class="icon-btn danger" data-del="' + o.id + '" title="Supprimer">✕</button>' +
            "</div>" +
          "</div>";
      });
      html += "</div>";
      zone.innerHTML = html;

      $("inv-sub").textContent =
        objets.length + (objets.length > 1 ? " objets" : " objet") +
        (total > 0 ? " · " + euro(total) : "");

      zone.querySelectorAll("[data-del]").forEach((b) =>
        b.addEventListener("click", () => supprimer(b.getAttribute("data-del"))));
      zone.querySelectorAll("[data-toggle]").forEach((b) =>
        b.addEventListener("click", () =>
          basculerUtile(b.getAttribute("data-toggle"), b.classList.contains("off"))));
      zone.querySelectorAll("[data-inc]").forEach((b) =>
        b.addEventListener("click", () => changerQte(b.getAttribute("data-inc"), +1)));
      zone.querySelectorAll("[data-dec]").forEach((b) =>
        b.addEventListener("click", () => changerQte(b.getAttribute("data-dec"), -1)));
      zone.querySelectorAll("[data-detail]").forEach((b) =>
        b.addEventListener("click", () => detail(Number(b.getAttribute("data-detail")))));
      if (ouvert) detail(ouvert, true);
    } catch (e) {
      message("Impossible de charger les objets.", "err");
    }
  }

  // ---- Fiche d'un objet : achat, garantie, note, facture (lot 32) ----
  let ouvert = null;
  function detail(id, rouvrir) {
    const o = objetsActuels.find((x) => x.id === id);
    const ligne = document.querySelector('[data-objet="' + id + '"]');
    if (!o || !ligne) { ouvert = null; return; }
    const deja = ligne.querySelector(".inv-detail");
    if (deja && !rouvrir) { deja.remove(); ouvert = null; return; }
    if (deja) deja.remove();
    document.querySelectorAll(".inv-detail").forEach((x) => x.remove());
    ouvert = id;
    const f = document.createElement("div");
    f.className = "inv-detail";
    f.innerHTML =
      '<label>Nom<input class="inv-input" data-c="nom" value="' + escA(o.nom) + '" maxlength="200"></label>' +
      '<label>Prix unitaire (€)<input class="inv-input" data-c="prix" type="number" min="0" step="0.01" value="' + (o.prix != null ? o.prix : "") + '"></label>' +
      '<label>Date d\'achat<input class="inv-input" data-c="date_achat" type="date" value="' + (o.date_achat || "") + '"></label>' +
      '<label>Garantie (mois)<input class="inv-input" data-c="garantie_mois" type="number" min="0" max="600" step="1" placeholder="24" value="' + (o.garantie_mois != null ? o.garantie_mois : "") + '"></label>' +
      '<label>Magasin<input class="inv-input" data-c="magasin" value="' + escA(o.magasin) + '" maxlength="120"></label>' +
      '<label>N° de série<input class="inv-input" data-c="numero_serie" value="' + escA(o.numero_serie) + '" maxlength="120"></label>' +
      '<label class="large">Note<textarea class="inv-input" data-c="note" maxlength="2000">' + esc(o.note) + "</textarea></label>" +
      '<div class="inv-facture">🧾 ' + (o.facture
        ? '<a href="/api/fichiers/' + Number(o.facture.id) + '/apercu" target="_blank" rel="noopener">' + esc(o.facture.nom) + "</a>" +
          '<button type="button" class="sys-lien" data-a="detacher" title="Le fichier réapparaîtra dans Documents">Retirer le lien</button>'
        : "Pas de facture") +
        '<button type="button" class="sys-lien" data-a="facture">' + (o.facture ? "Remplacer" : "Joindre la facture") + " (PDF ou photo)</button>" +
        '<input type="file" data-c="fichier" accept=".pdf,application/pdf,image/*" hidden></div>' +
      '<div class="inv-actions"><button type="button" class="inv-add" data-a="ok">Enregistrer</button>' +
        '<button type="button" class="sys-lien" data-a="fermer">Fermer</button>' +
        '<span class="meta">' + (o.garantie_fin ? "Fin de garantie : " + dateFr(o.garantie_fin) + " (rappel sur le téléphone 30 jours avant)." : "Avec une date d'achat et une durée, le hub calcule la fin de garantie et te prévient 30 jours avant.") + "</span></div>";
    ligne.appendChild(f);
    const champ = (c) => f.querySelector('[data-c="' + c + '"]');
    f.querySelector('[data-a="fermer"]').addEventListener("click", () => { f.remove(); ouvert = null; });
    f.querySelector('[data-a="ok"]').addEventListener("click", async () => {
      const corps = {};
      ["nom", "date_achat", "garantie_mois", "magasin", "numero_serie", "note"].forEach((c) => { corps[c] = champ(c).value; });
      corps.prix = champ("prix").value === "" ? null : parseFloat(champ("prix").value);
      if (corps.date_achat && corps.garantie_mois === "" && !o.date_achat) corps.garantie_mois = 24;
      try {
        const r = await fetch("/api/objets/" + id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
        message("Objet enregistré.", "ok");
        charger();
      } catch (e) { message("Refusé." + (e.message ? " " + e.message : ""), "err"); }
    });
    f.querySelector('[data-a="facture"]').addEventListener("click", () => champ("fichier").click());
    champ("fichier").addEventListener("change", async () => {
      const fic = champ("fichier").files[0];
      if (!fic) return;
      const fd = new FormData(); fd.append("file", fic);
      message("Envoi de la facture…");
      try {
        const r = await fetch("/api/objets/" + id + "/facture", { method: "POST", body: fd });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
        message("Facture jointe à l'objet.", "ok");
        rafraichirDocuments();
        charger();
      } catch (e) { message("Facture refusée." + (e.message ? " " + e.message : ""), "err"); }
    });
    const det = f.querySelector('[data-a="detacher"]');
    if (det) det.addEventListener("click", async () => {
      if (!confirm("Retirer le lien vers la facture ? Le fichier réapparaîtra dans la page Documents, dossier Factures.")) return;
      try {
        const r = await fetch("/api/objets/" + id + "/facture/detacher", { method: "POST" });
        if (!r.ok) throw new Error();
        rafraichirDocuments();
        charger();
      } catch (e) { message("Échec.", "err"); }
    });
    if (!rouvrir) champ("date_achat").focus();
  }

  async function changerQte(id, delta) {
    const btn = document.querySelector('[data-inc="' + id + '"]');
    const span = btn.parentElement.querySelector(".q");
    let q = parseInt(span.textContent, 10) + delta;
    if (q < 1) q = 1;
    try {
      const rep = await fetch("/api/objets/" + id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quantite: q }),
      });
      if (!rep.ok) throw new Error();
      charger();
    } catch (e) {
      message("Échec de la mise à jour.", "err");
    }
  }

  async function basculerUtile(id, versUtile) {
    try {
      const rep = await fetch("/api/objets/" + id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ utile: versUtile }),
      });
      if (!rep.ok) throw new Error();
      charger();
    } catch (e) {
      message("Échec de la mise à jour.", "err");
    }
  }

  async function supprimer(id) {
    if (!confirm("Supprimer cet objet ?")) return;
    try {
      const rep = await fetch("/api/objets/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      rafraichirDocuments();
      charger();
      message("Objet supprimé.", "ok");
    } catch (e) {
      message("Échec de la suppression.", "err");
    }
  }

  async function ajouter() {
    const nom = $("inv-nom").value.trim();
    if (!nom) {
      message("Donne un nom à l'objet.", "err");
      $("inv-nom").focus();
      return;
    }
    const quantite = parseInt($("inv-qte").value, 10) || 1;
    const prixBrut = $("inv-prix").value;
    const prix = prixBrut === "" ? null : parseFloat(prixBrut);
    const utile = $("inv-utile").checked;
    const date_achat = $("inv-achat").value || null;
    try {
      const rep = await fetch("/api/objets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom, quantite, prix, utile, date_achat }),
      });
      if (!rep.ok) throw new Error();
      const cree = await rep.json().catch(() => ({}));
      if (cree.id) ouvert = cree.id;      // la fiche s'ouvre : garantie, magasin, facture…
      $("inv-achat").value = "";
      $("inv-nom").value = "";
      $("inv-prix").value = "";
      $("inv-qte").value = "1";
      $("inv-utile").checked = true;
      $("inv-nom").focus();
      charger();
      message("« " + nom + " » ajouté.", "ok");
    } catch (e) {
      message("Échec de l'ajout.", "err");
    }
  }

  $("inv-add").addEventListener("click", ajouter);
  // Touche Entrée dans un champ = ajouter directement
  ["inv-nom", "inv-qte", "inv-prix"].forEach((id) =>
    $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") ajouter(); }));

  Hub.auChargement("maison", charger);
})();
