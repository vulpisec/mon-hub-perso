/* =========================================================
   RECHERCHE GLOBALE — champ de la barre du haut (/api/recherche)
   Lot 42 : les pages du hub (« Aller à… ») sortent en premier, sans attendre le serveur.
   Touche « / » pour y aller, flèches pour choisir, Entrée pour ouvrir,
   Échap pour fermer. Actions rapides : ajouter le texte tapé à la liste
   de courses, ou créer une note avec ce titre.
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const champ = $("rq-champ"), panneau = $("rq-panneau");
  if (!champ) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  const ICONES = { note: "✎", contact: "☺", fichier: "▤", livre: "📖", dossier: "📁", objet: "◆", recette: "✶", stock: "❄", courses: "🛒",
                   evenement: "📅", mouvement: "💶", album: "🖼" };
  // Carte à atteindre dans la page pour chaque type de résultat.
  const CIBLES = { note: "no-card", contact: "ct-card", obsidian: "obs-card", fichier: "doc-card", livre: "lv-card", dossier: "doc-card", objet: "inv-card", recette: "rec-card",
                   stock: "stock-card", courses: "crs-card", evenement: "ag-card", mouvement: "fin-card", album: "ph-card" };
  let elements = [], actif = -1, minuteur = null, numero = 0;

  function ouvrirPanneau(oui) {
    panneau.hidden = !oui;
    champ.setAttribute("aria-expanded", oui ? "true" : "false");
  }

  function rendre(d, q) {
    elements = [];
    let html = "";
    const pages = HubNav.chercher(q);
    if (pages.length) html += '<div class="rq-groupe">Aller à</div>';
    pages.forEach((p) => {
      const i = elements.length;
      elements.push({ type: "page", p: p });
      html += '<div class="rq-item" role="option" data-i="' + i + '"><span class="rq-ic">' + Dessins.icone(p.cat, 18) + '</span><span class="rq-txt"><span class="rq-t">' + esc(p.titre) + "</span>" +
        (p.detail ? '<span class="rq-d">' + esc(p.detail) + "</span>" : "") + "</span></div>";
    });
    (d.groupes || []).forEach((g) => {
      html += '<div class="rq-groupe">' + esc(g.libelle) + "</div>";
      g.resultats.forEach((r) => {
        const i = elements.length;
        elements.push({ type: "resultat", r: r });
        html += '<div class="rq-item" role="option" data-i="' + i + '"><span class="rq-ic">' + (ICONES[r.type] || "•") + "</span>" +
          '<span class="rq-txt"><span class="rq-t">' + esc(r.titre) + "</span>" +
          (r.detail ? '<span class="rq-d">' + esc(r.detail) + "</span>" : "") + "</span></div>";
      });
    });
    if (d.attente) html += '<div class="rq-vide">Recherche…</div>';
    else if (d.echec) html += '<div class="rq-vide">Recherche impossible pour l\'instant.</div>';
    else if (!d.total) html += '<div class="rq-vide">Aucun résultat pour « ' + esc(q) + " ».</div>";
    html += '<div class="rq-groupe">Actions rapides</div>';
    [["courses", "🛒", "Ajouter « " + q + " » à la liste de courses"], ["note", "✎", "Nouvelle note Obsidian « " + q + " »"]].forEach((a) => {
      const i = elements.length;
      elements.push({ type: "action", action: a[0], q: q });
      html += '<div class="rq-item rq-action" role="option" data-i="' + i + '"><span class="rq-ic">' + a[1] + '</span><span class="rq-txt"><span class="rq-t">' + esc(a[2]) + "</span></span></div>";
    });
    panneau.innerHTML = html;
    actif = Math.min(Math.max(actif, 0), elements.length - 1);     // sans résultat, la première action rapide est présélectionnée
    marquer();
    ouvrirPanneau(true);
  }

  function marquer() {
    panneau.querySelectorAll(".rq-item").forEach((x) => {
      const oui = +x.dataset.i === actif;
      x.classList.toggle("actif", oui);
      x.setAttribute("aria-selected", oui ? "true" : "false");
      if (oui) x.scrollIntoView({ block: "nearest" });
    });
  }

  async function chercher() {
    const q = champ.value.trim();
    if (q.length < 2) { ouvrirPanneau(false); return; }
    const n = ++numero;
    rendre({ attente: true }, q);         // les pages et les actions, tout de suite
    try {
      const r = await fetch("/api/recherche?q=" + encodeURIComponent(q));
      if (!r.ok) throw new Error();
      const d = await r.json();
      if (n === numero) rendre(d, q);     // ignore les réponses dépassées
    } catch (e) {
      if (n === numero) rendre({ echec: true }, q);
    }
  }

  function fermer() { ouvrirPanneau(false); actif = -1; }

  async function choisir(i) {
    const el = elements[i];
    if (!el) return;
    fermer();
    if (el.type === "page") { champ.value = ""; champ.blur(); HubNav.aller(el.p.cat, el.p.page); return; }
    if (el.type === "action") {
      if (el.action === "note") {
        // Lot 32 : les notes rapides sont retirées ; la note est créée dans le coffre Obsidian.
        Hub.ouvrirSecteur("notes", "obs-card");
        if (window.HubObsidian) window.HubObsidian.nouvelle(el.q);
      } else {
        try {
          const r = await fetch("/api/courses", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nom: el.q }) });
          if (!r.ok) throw new Error();
          Hub.ouvrirSecteur("cuisine", "crs-card");
          if (window.HubCourses) window.HubCourses.rafraichir();
          if (window.HubJour) window.HubJour.rafraichir();
        } catch (e) { alert("Ajout à la liste de courses impossible."); }
      }
      champ.value = "";
      return;
    }
    const r = el.r;
    Hub.ouvrirSecteur(r.secteur, CIBLES[r.type]);
    if (r.type === "obsidian" && window.HubObsidian) window.HubObsidian.ouvrir(r.id);
    if (r.type === "contact" && window.Contacts) window.Contacts.ouvrir(r.id);
    if ((r.type === "fichier" || r.type === "dossier") && window.HubDocuments) {
      window.HubDocuments.ouvrir(r.dossier_id, r.type === "fichier" ? r.id : null);
    }
    champ.blur();
  }

  champ.addEventListener("input", () => { actif = 0; clearTimeout(minuteur); minuteur = setTimeout(chercher, 220); });
  champ.addEventListener("focus", () => { if (champ.value.trim().length >= 2 && panneau.innerHTML) ouvrirPanneau(true); });
  champ.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && elements.length) { e.preventDefault(); actif = (actif + 1) % elements.length; marquer(); }
    else if (e.key === "ArrowUp" && elements.length) { e.preventDefault(); actif = (actif - 1 + elements.length) % elements.length; marquer(); }
    else if (e.key === "Enter") { e.preventDefault(); if (panneau.hidden) chercher(); else if (actif >= 0) choisir(actif); }
    else if (e.key === "Escape") { fermer(); champ.blur(); }
  });
  panneau.addEventListener("mousedown", (e) => e.preventDefault());     // garde le focus dans le champ
  panneau.addEventListener("click", (e) => {
    const it = e.target.closest(".rq-item");
    if (it) choisir(+it.dataset.i);
  });
  document.addEventListener("click", (e) => { if (!e.target.closest("#rq")) fermer(); });
  // « / » n'importe où (hors champ de saisie) : aller à la recherche.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    e.preventDefault();
    champ.focus();
    champ.select();
  });
})();
