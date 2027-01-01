/* =========================================================
   ajouter.js — bouton « ＋ Ajouter », présent sur toutes les pages (lot 42).
   Un choix, puis un petit formulaire (course, dépense, événement), ou la bonne page
   avec le curseur déjà placé (repas, frigo, note, document).
   Tout élément [data-ajout] ouvre directement son formulaire.
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const boite = $("aj-boite");
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const CHOIX = [["repas", "cuisine", "Repas"], ["eau", "eau", "Verre d'eau"], ["frigo", "frigo", "Au frigo"], ["course", "courses", "Course"],
                 ["depense", "finance", "Dépense"], ["evenement", "agenda", "Événement"], ["note", "notes", "Note"], ["document", "docs", "Document"]];

  async function appel(url, methode, corps) {
    const r = await fetch(url, methode ? { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) } : undefined);
    let d = null;
    try { d = await r.json(); } catch (e) { /* réponse sans JSON */ }
    if (!r.ok) throw new Error(d && typeof d.detail === "string" ? d.detail : "Enregistrement impossible.");
    return d;
  }
  function fermer() { if (boite.open) boite.close(); }
  function montrer(titre, html, retour) {
    boite.innerHTML = '<div class="aj-tete">' + (retour ? '<button type="button" class="aj-rond" data-aj-retour aria-label="Retour aux choix">' + Dessins.icone("gauche") + "</button>" : "") +
      '<h2 id="aj-titre">' + esc(titre) + '</h2><button type="button" class="aj-rond" data-aj-fermer aria-label="Fermer">' + Dessins.icone("fermer") + "</button></div>" + html +
      '<p class="aj-err" id="aj-err" role="alert" hidden></p>';
    if (!boite.open) boite.showModal();
    const f = boite.querySelector("form input");
    if (f) f.focus();
  }
  function accueil() {
    montrer("Ajouter", '<div class="aj-choix">' + CHOIX.map((c) => '<button type="button" data-ajout="' + c[0] + '"><span class="aj-ic aj-' + c[1] + '">' + Dessins.icone(c[1], 22) + "</span>" + esc(c[2]) + "</button>").join("") + "</div>");
  }

  // Formulaires : titre, HTML des champs, envoi -> message de réussite
  const pied = (t) => '<div class="aj-pied"><button type="button" class="bt-vide" data-aj-fermer>Annuler</button><button type="submit" class="bt-plein">' + t + "</button></div>";
  const FORMES = {
    course: {
      titre: "Ajouter une course",
      html: () => '<label>Article<input name="nom" required maxlength="120" autocomplete="off"></label><div class="aj-deux"><label>Quantité (facultatif)<input name="quantite" type="number" min="0" step="any"></label>' +
        '<label>Unité<select name="unite"><option value="unité">unité(s)</option><option>g</option><option>kg</option><option>mL</option><option>L</option></select></label></div>' + pied("Ajouter"),
      envoyer: async (v) => {
        await appel("/api/courses", "POST", { nom: v.nom.trim(), quantite: v.quantite || null, unite: v.quantite ? v.unite : null });
        if (window.HubCourses) window.HubCourses.rafraichir();
        return "« " + v.nom.trim() + " » est sur la liste de courses.";
      },
    },
    depense: {
      titre: "Ajouter une dépense",
      html: () => '<div class="aj-deux"><label>Montant (€)<input name="montant" inputmode="decimal" required autocomplete="off"></label><label>Date<input name="date" type="date" required value="' + iso(new Date()) + '"></label></div>' +
        '<label>Catégorie<select name="cat"><option value="">Rangement automatique</option></select></label><label>Libellé (facultatif)<input name="libelle" maxlength="120" autocomplete="off"></label>' + pied("Enregistrer"),
      apres: async (f) => { (await appel("/api/finance/categories")).forEach((c) => f.cat.add(new Option(c.nom, c.id))); },
      envoyer: async (v) => {
        const m = parseFloat(v.montant.replace(/\s/g, "").replace(",", "."));
        if (!(m > 0)) throw new Error("Indique un montant, par exemple 12,50.");
        await appel("/api/finance/mouvements", "POST", { type: "depense", montant: m, categorie_id: v.cat || null, libelle: v.libelle.trim(), date_op: v.date });
        if (window.HubFinance && HubNav.lieu().cat === "finance") window.HubFinance.rafraichir();
        return "Dépense de " + m.toLocaleString("fr-FR", { minimumFractionDigits: 2 }) + " € enregistrée.";
      },
    },
    evenement: {
      titre: "Ajouter un événement",
      html: () => '<label>Titre<input name="titre" required maxlength="200" autocomplete="off"></label><label>Jour<input name="jour" type="date" required value="' + iso(new Date()) + '"></label><div class="aj-deux">' +
        '<label>Heure (facultatif)<input name="heure" type="time"></label><label>Fin (facultatif)<input name="heure_fin" type="time"></label></div><label>Calendrier<select name="cal"></select></label><label>Lieu (facultatif)<input name="lieu" maxlength="200" autocomplete="off"></label>' +
        '<p class="aj-aide">Répétition ou plusieurs jours : <a href="#agenda/mois" data-aj-fermer>Agenda, page Mois</a>.</p>' + pied("Ajouter"),
      apres: async (f) => { (await appel("/api/agenda/calendriers")).filter((c) => c.type === "local").forEach((c) => f.cal.add(new Option(c.nom, c.id))); },
      envoyer: async (v) => {
        const corps = { titre: v.titre.trim(), jour: v.jour, heure: v.heure, heure_fin: v.heure ? v.heure_fin : "", lieu: v.lieu.trim() };
        if (v.cal) corps.calendrier_id = Number(v.cal);
        await appel("/api/agenda", "POST", corps);
        document.dispatchEvent(new CustomEvent("hub:agenda"));
        return "« " + corps.titre + " » ajouté à l'agenda.";
      },
    },
  };
  function formulaire(type) {
    const F = FORMES[type];
    montrer(F.titre, '<form class="aj-forme" data-type="' + type + '">' + F.html() + "</form>", true);
    const f = boite.querySelector("form");
    if (F.apres) F.apres(f).catch(() => { /* la liste reste vide : l'enregistrement marche quand même */ });
  }

  // Page déjà faite pour cela : on y va, curseur au bon endroit.
  function page(cat, p, champ) {
    fermer();
    HubNav.aller(cat, p);
    const c = champ && $(champ);
    if (c) setTimeout(() => { c.focus(); c.scrollIntoView({ block: "center" }); }, 60);
  }
  async function choisir(type) {
    if (FORMES[type]) { formulaire(type); return; }
    if (type === "repas") page("cuisine", "macros", "mj-rech");
    else if (type === "frigo") { const d = $("frigo-ajout"); if (d) d.open = true; page("cuisine", "frigo", "stock-recherche"); }
    else if (type === "document") page("notes", "documents", "btn-depot");
    else if (type === "note") { page("notes", "notes"); setTimeout(() => $("obs-nouvelle").click(), 80); }
    else if (type === "eau") {
      fermer();
      try {
        const e = await appel("/api/eau", "POST", { delta: 1 });
        Hub.message("Un verre de plus : " + e.verres + " sur " + e.objectif + ".");
        if (window.HubJour) window.HubJour.rafraichir();
      } catch (err) { Hub.message(err.message, true); }
    } else accueil();
  }

  boite.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, b = f.querySelector('[type="submit"]'), z = $("aj-err");
    b.disabled = true; z.hidden = true;
    try {
      const texte = await FORMES[f.dataset.type].envoyer(Object.fromEntries(new FormData(f)));
      fermer();
      Hub.message(texte);
      if (window.HubJour) window.HubJour.rafraichir();
    } catch (err) { z.textContent = err.message; z.hidden = false; b.disabled = false; }
  });
  boite.addEventListener("click", (e) => {
    if (e.target === boite) { fermer(); return; }               // clic à côté de la fenêtre
    if (e.target.closest("[data-aj-fermer]")) fermer();
    else if (e.target.closest("[data-aj-retour]")) accueil();
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest ? e.target.closest("[data-ajout]") : null;
    if (b) choisir(b.dataset.ajout);
  });
  window.HubAjouter = { ouvrir: choisir };
})();
