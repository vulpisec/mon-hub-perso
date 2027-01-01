/* =========================================================
   navigation.js — déplacement dans le hub complet (lot 42).
   Une seule catégorie est affichée à la fois, choisie dans le menu de gauche ;
   chaque catégorie est découpée en pages (onglets). L'adresse suit la page
   (« /#cuisine/courses ») : bouton Retour, favoris et liens de l'appli téléphone marchent.

   Les secteurs restent des <details> : ouvrir une catégorie « ouvre » son secteur, ce qui
   lance ses modules à la première visite seulement (voir Hub.auChargement dans commun.js).

   Une page montre des cartes (« cartes » : identifiants) ou appuie sur un onglet interne du
   module (« bouton » : sélecteur CSS, pour Sport, Finance et Photos). Une carte qui n'est
   citée nulle part s'affiche sur la première page de sa catégorie : rien ne peut disparaître.

   window.HubNav : aller(cat, page), badge(cat, n), sousTitre(cat, texte), chercher(q).
   Évènement « hub:page » sur document à chaque page affichée ({cat, page}).
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const GROUPES = [["Au quotidien", ["jour", "navi", "sante", "cuisine", "agenda", "contacts", "bilan"]], ["À gérer", ["finance", "maison", "notes", "photos"]], ["Le hub", ["systeme"]]];
  const CATS = {
    jour: { nom: "Aujourd'hui", pages: [] },
    navi: { nom: "Navi", pages: [
      { id: "discussion", nom: "Discussion", cartes: ["navi-card"] },
      { id: "propositions", nom: "Propositions", cartes: ["pr-card"] },
      { id: "mails", nom: "Mails", cartes: ["ml-card"] },
      { id: "faits", nom: "Ce qu'elle a fait", cartes: ["navi-faits-card"] },
      { id: "seule", nom: "Travail seule", cartes: ["navi-seule-card", "navi-argent-card"] },
      { id: "moteur", nom: "Moteur", cartes: ["navi-agent-card"] },
      { id: "sorties", nom: "Ce qui peut sortir", cartes: ["navi-prise-card"], deplier: "np-ouvrir" },
      { id: "veille", nom: "Veille tech", cartes: ["veille-card"] }] },
    sante: { nom: "Santé & Sport", pages: [
      { id: "sommeil", nom: "Sommeil", cartes: ["sommeil-card", "nuits-card", "montre-panel"] },
      { id: "seances", nom: "Séances", cartes: ["spt-card", "appli-sport-panel"], bouton: '#spt-onglets [data-v="seances"]' },
      { id: "ressenti", nom: "Ressenti & charge", cartes: ["rs-card", "cg-card"] },
      { id: "objectifs", nom: "Objectifs", cartes: ["ob-card"] },
      { id: "tendances", nom: "Tendances", cartes: ["spt-card"], bouton: '#spt-onglets [data-v="tendances"]' },
      { id: "records", nom: "Records", cartes: ["spt-card"], bouton: '#spt-onglets [data-v="records"]' },
      { id: "materiel", nom: "Matériel", cartes: ["spt-card"], bouton: '#spt-onglets [data-v="materiel"]' }] },
    cuisine: { nom: "Cuisine", pages: [
      { id: "frigo", nom: "Frigo", cartes: ["stock-card", "frigo-cote"], action: ["Ajouter au frigo", "frigo"] },
      { id: "menu", nom: "Menu", cartes: ["menu-card"] },
      { id: "courses", nom: "Courses", cartes: ["crs-card"] },
      { id: "macros", nom: "Macros", cartes: ["mj-card"], action: ["Noter un repas", "repas"] },
      { id: "recettes", nom: "Recettes", cartes: ["rec-card"] }] },
    agenda: { nom: "Agenda", pages: [
      { id: "semaine", nom: "Semaine", cartes: ["sem-card"], action: ["Ajouter un événement", "evenement"] },
      { id: "mois", nom: "Mois", cartes: ["ag-card"] },
      { id: "calendriers", nom: "Calendriers", cartes: ["ag-gestion"] },
      { id: "silence", nom: "Silence", cartes: ["ag-silence"] }] },
    contacts: { nom: "Contacts", pages: [
      { id: "fiches", nom: "Fiches", cartes: ["ct-card"] },
      { id: "messages", nom: "Messages", cartes: ["ms-card"] }] },
    bilan: { nom: "Bilan du mois", pages: [
      { id: "mois", nom: "Bilan du mois", cartes: ["bl-card"] }] },
    finance: { nom: "Finance", pages: [
      { id: "bilan", nom: "Bilan", cartes: ["fin-card"], bouton: '#fin-onglets [data-v="bilan"]', action: ["Ajouter une dépense", "depense"] },
      { id: "mouvements", nom: "Mouvements", cartes: ["fin-card"], bouton: '#fin-onglets [data-v="mouvements"]', action: ["Ajouter une dépense", "depense"] },
      { id: "comptes", nom: "Comptes & projets", cartes: ["fin-card"], bouton: '#fin-onglets [data-v="comptes"]' },
      { id: "budgets", nom: "Budgets", cartes: ["fin-card"], bouton: '#fin-onglets [data-v="budgets"]' },
      { id: "abonnements", nom: "Abonnements", cartes: ["fin-card"], bouton: '#fin-onglets [data-v="abonnements"]' },
      { id: "import", nom: "Importer", cartes: ["fin-card"], bouton: '#fin-onglets [data-v="import"]' }] },
    maison: { nom: "Maison", pages: [
      { id: "objets", nom: "Objets de valeur", cartes: ["inv-card"] },
      { id: "energie", nom: "Énergie & eau", cartes: ["cmpt-card"] }] },
    notes: { nom: "Notes & Documents", pages: [
      { id: "notes", nom: "Notes", cartes: ["obs-card"], action: ["Nouvelle note", "note"] },
      { id: "documents", nom: "Documents", cartes: ["doc-card"] },
      { id: "livres", nom: "Livres", cartes: ["lv-card"] }] },
    photos: { nom: "Photos", pages: [
      { id: "galerie", nom: "Galerie", cartes: ["ph-card"], bouton: "#ph-vue-date" },
      { id: "carte", nom: "Carte", cartes: ["ph-card"], bouton: "#ph-vue-carte" },
      { id: "albums", nom: "Albums", cartes: ["ph-card"], bouton: "#ph-vue-albums" }] },
    systeme: { nom: "Réglages", pages: [
      { id: "affichage", nom: "Affichage", cartes: ["af-card"] },
      { id: "rappels", nom: "Rappels", cartes: ["rp-card", "nt-card"] },
      { id: "sauvegarde", nom: "Sauvegarde", cartes: ["sv-card"] },
      { id: "corbeille", nom: "Corbeille", cartes: ["cb-card"] },
      { id: "domaine", nom: "Domaine", cartes: ["dm-card"] },
      { id: "acces", nom: "Accès", cartes: ["cx-card", "da-card", "jt-card", "ja-card"] }] },
  };
  // Mots en plus pour « Aller à… » (ce que l'on tape sans connaître le nom de la page).
  const MOTS = { "contacts/fiches": "personnes amis famille collegues clients numero telephone mail instagram relance anniversaire repertoire", "bilan/mois": "resume mensuel comparaison sommeil sport repas depenses evolution change", "cuisine/menu": "semaine plats prevoir composer gouts allergie preferences idees recettes navi", "cuisine/macros": "repas calories nutrition proteines", "cuisine/frigo": "stock aliments peremption", "sante/seances": "sport course velo natation fit",
    "sante/sommeil": "nuit montre bracelet recuperation", "sante/ressenti": "effort forme fatigue rpe note seance dur facile charge alerte garde-fou surcharge", "sante/objectifs": "evenement course competition triathlon trail date compte a rebours semaine repos affutage prevu realise plan preparation", "sante/materiel": "chaussures entretien usure", "finance/import": "releve banque", "finance/comptes": "patrimoine epargne virement",
    "finance/abonnements": "recurrentes loyer", "maison/energie": "compteurs electricite releve", "maison/objets": "garantie facture inventaire", "notes/notes": "obsidian coffre",
    "notes/documents": "papiers pdf fichiers", "notes/livres": "epub lecture", "systeme/acces": "double authentification validation connexion telephone perdu codes papier mot de passe code tablette appareils connectes sessions deconnecter securite jetons api journal", "systeme/domaine": "nom de domaine expiration renouvellement site adresse mail", "systeme/affichage": "theme classique papier couleur deconnexion",
    "systeme/rappels": "notifications coucher eau", "agenda/calendriers": "outlook ics couleurs", "agenda/silence": "conges week-end notifications", "navi/sorties": "prise agent hermes mcp confidentialite jeton", "navi/moteur": "modele hermes claude openrouter mistral ollama cle plafond depense", "navi/seule": "argent depenses categories abonnements autonomie automatique pause meteo seance deplacee annuler veille entrainement", "navi/mails": "mail gmail outlook hotmail email courrier boite repondre spam domaines newsletter tri", "contacts/fiches": "contacts personnes numero photo anniversaire relancer", "contacts/messages": "navi whatsapp instagram sms repondre reponse brouillon conversation envoyer", "navi/faits": "annuler actions ecritures directes avis du jour historique", "navi/discussion": "ia conversation chat" };

  const secteur = (cat) => document.querySelector('details.secteur[data-secteur="' + cat + '"]');
  const etat = { cat: null, page: null, dernieres: {} };
  const sous = {};

  // ---------------------------------------------------------------- Menu de gauche
  const menu = $("menu"), voile = $("menu-voile");
  $("menu-liens").innerHTML = GROUPES.map((g) => '<div class="menu-groupe"><div class="menu-gt">' + g[0] + "</div>" + g[1].map((c) =>
    '<a class="menu-lien" href="#' + c + '" data-cat="' + c + '" title="' + CATS[c].nom.replace("&", "&amp;") + '">' + Dessins.icone(c) + '<span class="menu-nom">' + CATS[c].nom.replace("&", "&amp;") +
    '</span><span class="menu-nb" hidden></span></a>').join("") + "</div>").join("");
  document.querySelectorAll("[data-ic]").forEach((e) => { e.insertAdjacentHTML("afterbegin", Dessins.icone(e.dataset.ic)); });

  const CLE_MENU = "hub-menu-replie";
  function replier(oui) {
    document.documentElement.classList.toggle("menu-replie", oui);
    $("menu-replier").setAttribute("aria-expanded", oui ? "false" : "true");
    $("menu-replier").title = oui ? "Agrandir le menu" : "Réduire le menu";
    $("menu-replier").setAttribute("aria-label", $("menu-replier").title);
  }
  let replie = false;
  try { replie = localStorage.getItem(CLE_MENU) === "1"; } catch (e) { /* stockage indisponible */ }
  replier(replie);
  $("menu-replier").addEventListener("click", () => {
    replie = !replie;
    replier(replie);
    try { localStorage.setItem(CLE_MENU, replie ? "1" : "0"); } catch (e) { /* le temps de la page */ }
  });
  // Écran étroit : le menu glisse par-dessus la page.
  function tiroir(ouvrir) {
    menu.classList.toggle("ouvert", ouvrir);
    voile.hidden = !ouvrir;
    $("menu-ouvrir").setAttribute("aria-expanded", ouvrir ? "true" : "false");
    if (ouvrir) { const a = menu.querySelector('[aria-current="page"]') || menu.querySelector("a"); if (a) a.focus(); }
  }
  $("menu-ouvrir").addEventListener("click", () => tiroir(!menu.classList.contains("ouvert")));
  voile.addEventListener("click", () => tiroir(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && menu.classList.contains("ouvert")) { tiroir(false); $("menu-ouvrir").focus(); } });

  // ---------------------------------------------------------------- Pages
  const DEMENAGES = { "#navi/messages": "#contacts/messages" };     // anciennes adresses : favoris, notifications (lot 84)
  function lireAdresse() {
    if (DEMENAGES[location.hash]) history.replaceState(null, "", DEMENAGES[location.hash]);
    const m = /^#([a-z]+)(?:\/([a-z]+))?$/.exec(location.hash || "");
    if (!m || !CATS[m[1]]) return { cat: "jour", page: null };
    const pages = CATS[m[1]].pages;
    const p = pages.find((x) => x.id === m[2]) || pages.find((x) => x.id === etat.dernieres[m[1]]) || pages[0];
    return { cat: m[1], page: p ? p.id : null };
  }
  const pageDe = (cat, page) => CATS[cat].pages.find((p) => p.id === page);

  // Montre les cartes de la page et cache les autres.
  function trier(cat, page) {
    const s = secteur(cat);
    if (!s) return;
    const pages = CATS[cat].pages, p = pageDe(cat, page), citees = new Set();
    pages.forEach((x) => x.cartes.forEach((id) => citees.add(id)));
    s.querySelectorAll(".secteur-corps > *, .secteur-corps > .grid > *").forEach((e) => {
      if (e.classList.contains("grid") || e.classList.contains("eyebrow")) return;
      e.classList.toggle("page-cachee", !(p.cartes.includes(e.id) || (!citees.has(e.id) && p === pages[0])));
    });
  }
  function onglets(cat, page) {
    const z = $("cat-onglets"), avant = z.dataset.cat === cat ? Anim.place(z.querySelector("[aria-current]")) : null;
    z.dataset.cat = cat;
    z.innerHTML = CATS[cat].pages.map((p) => '<a href="#' + cat + "/" + p.id + '"' + (p.id === page ? ' aria-current="page"' : "") + ">" + p.nom.replace("&", "&amp;") + "</a>").join("");
    const a = z.querySelector("[aria-current]");
    if (a && z.scrollWidth > z.clientWidth) z.scrollLeft = a.offsetLeft - 40;
    Anim.glisser(a, avant);
  }
  function entete(cat, page) {
    const p = pageDe(cat, page);
    $("cat-ic").innerHTML = Dessins.icone(cat, 27);
    $("cat-titre").textContent = CATS[cat].nom;
    $("cat-sous").textContent = sous[cat] || "";
    const b = $("cat-action");
    b.hidden = !(p && p.action);
    if (p && p.action) { b.textContent = p.action[0]; b.dataset.ajout = p.action[1]; }
    onglets(cat, page);
  }

  let pret = false, interne = false;
  function afficher(vers) {
    const change = vers.cat !== etat.cat || vers.page !== etat.page;
    const lienAvant = Anim.place(menu.querySelector(".menu-lien[aria-current]"));
    etat.cat = vers.cat; etat.page = vers.page;
    if (vers.page) etat.dernieres[vers.cat] = vers.page;
    document.documentElement.dataset.cat = vers.cat;
    $("jour").hidden = vers.cat !== "jour";
    $("cat-tete").hidden = vers.cat === "jour";
    $("cat-tete").dataset.secteur = vers.cat;
    document.querySelectorAll("details.secteur").forEach((d) => { const o = d.dataset.secteur === vers.cat; if (d.open !== o) d.open = o; });
    menu.querySelectorAll(".menu-lien").forEach((a) => { if (a.dataset.cat === vers.cat) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    Anim.glisser(menu.querySelector(".menu-lien[aria-current]"), lienAvant);
    const nom = CATS[vers.cat].nom, p = vers.page && pageDe(vers.cat, vers.page);
    document.title = (p && p.nom !== nom ? p.nom + " · " : "") + nom + " · Hub";
    $("barre-lieu").textContent = nom;
    if (vers.cat !== "jour") {
      entete(vers.cat, vers.page);
      trier(vers.cat, vers.page);
      const b = p.bouton && document.querySelector(p.bouton);
      if (b && pret && !b.classList.contains("actif")) { interne = true; b.click(); interne = false; }
      // Carte à réglages repliés (prise de Navi) : seule sur sa page, autant la montrer ouverte.
      const d = p.deplier && $(p.deplier);
      if (d && d.getAttribute("aria-expanded") === "false") d.click();
    }
    tiroir(false);
    if (change) window.scrollTo(0, 0);
    document.dispatchEvent(new CustomEvent("hub:page", { detail: { cat: vers.cat, page: vers.page } }));
    if (change) apparaitre(vers.cat);
  }
  // Lot 44 : les cartes de la page montent l'une après l'autre.
  function apparaitre(cat) {
    if (cat === "jour") { Anim.entrer(document.querySelectorAll("#jour .ac-haut, #jour .ac-bloc")); return; }
    const s = secteur(cat);
    if (s) Anim.entrer(Array.from(s.querySelectorAll(".secteur-corps > *, .secteur-corps > .grid > *")).filter((e) => !e.classList.contains("grid")));
  }

  // cible : identifiant d'une carte à faire voir ; elle choisit la page si « page » n'est pas donnée.
  function aller(cat, page, cible) {
    const el = cible && $(cible);
    if (el) {
      // La carte peut avoir changé de catégorie (les propositions sont passées chez Navi).
      const s = el.closest("details.secteur");
      if (s) cat = s.dataset.secteur;
      if (!page && CATS[cat]) {
        const actuelle = etat.cat === cat && pageDe(cat, etat.page);
        const p = actuelle && actuelle.cartes.includes(cible) ? actuelle : CATS[cat].pages.find((x) => x.cartes.includes(cible) || x.cartes.some((id) => $(id) && $(id).contains(el)));
        if (p) page = p.id;
      }
    }
    if (!CATS[cat]) return;
    const pages = CATS[cat].pages;
    const p = pages.find((x) => x.id === page) || pages.find((x) => x.id === etat.dernieres[cat]) || pages[0];
    const h = "#" + cat + (p ? "/" + p.id : "");
    if (location.hash !== h) history.pushState(null, "", h);
    afficher({ cat: cat, page: p ? p.id : null });
    if (el && el.offsetParent && el.getBoundingClientRect().top > window.innerHeight * 0.6) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  document.addEventListener("click", (e) => {
    const a = e.target.closest ? e.target.closest('a[href^="#"]') : null;
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    const m = /^#([a-z]+)(?:\/([a-z]+))?$/.exec(a.getAttribute("href"));
    if (!m || !CATS[m[1]]) return;
    e.preventDefault();
    aller(m[1], m[2]);
  });
  window.addEventListener("popstate", () => {
    const m = /^#([a-z]+)/.exec(location.hash);
    if (location.hash && !(m && CATS[m[1]])) return;     // ancre ordinaire (« Aller au contenu »)
    afficher(lireAdresse());
  });

  // Un module change lui-même d'onglet (ex. Finance ouvre Mouvements depuis un budget) : la page suit.
  function suivre(e) {
    if (interne) return;
    const b = e.target.closest ? e.target.closest("#spt-onglets button, #fin-onglets button, .ph-bascule button") : null;
    if (b) setTimeout(alignerOnglet, 0);
  }
  function alignerOnglet() {
    if (!etat.page) return;
    const p = CATS[etat.cat].pages.find((x) => { const b = x.bouton && document.querySelector(x.bouton); return b && b.classList.contains("actif"); });
    const ici = pageDe(etat.cat, etat.page);
    if (!p || !ici.bouton || p.id === etat.page) return;
    history.pushState(null, "", "#" + etat.cat + "/" + p.id);
    etat.page = p.id; etat.dernieres[etat.cat] = p.id;
    entete(etat.cat, p.id); trier(etat.cat, p.id);
    document.dispatchEvent(new CustomEvent("hub:page", { detail: { cat: etat.cat, page: p.id } }));
    apparaitre(etat.cat);
  }
  document.addEventListener("click", suivre);

  // ---------------------------------------------------------------- Pour les autres modules
  function badge(cat, n, urgent) {
    const z = menu.querySelector('[data-cat="' + cat + '"] .menu-nb');
    if (!z) return;
    const avant = z.textContent;
    z.hidden = !n;
    z.textContent = n || "";
    z.classList.toggle("urgent", !!urgent);
    if (n && avant !== z.textContent) Anim.pop(z);
  }
  function sousTitre(cat, texte) { sous[cat] = texte || ""; if (etat.cat === cat) $("cat-sous").textContent = sous[cat]; }
  const simple = (t) => t.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  function chercher(q) {
    const mots = simple(q).split(/\s+/).filter(Boolean), out = [];
    if (!mots.length) return out;
    Object.keys(CATS).forEach((c) => {
      const pages = CATS[c].pages.length ? CATS[c].pages : [{ id: "", nom: CATS[c].nom }];
      pages.forEach((p) => {
        const texte = simple(p.nom + " " + CATS[c].nom + " " + (MOTS[c + "/" + p.id] || "")).split(/[^a-z0-9]+/);
        if (!mots.every((m) => texte.some((t) => t.startsWith(m)))) return;
        const titre = simple(p.nom).split(/[^a-z0-9]+/);
        out.push({ cat: c, page: p.id || null, titre: p.nom, detail: p.id ? CATS[c].nom : "", rang: mots.some((m) => titre.some((t) => t.startsWith(m))) ? 0 : 1 });
      });
    });
    return out.sort((a, b) => a.rang - b.rang).slice(0, 5);
  }
  window.HubNav = { categories: CATS, aller: aller, badge: badge, sousTitre: sousTitre, chercher: chercher, lieu: () => ({ cat: etat.cat, page: etat.page }) };

  afficher(lireAdresse());                       // avant les modules : la bonne catégorie se charge seule
  // Quand tous les modules sont là (la carte Sport est créée par sport.js) : bon onglet interne.
  function quandPret() { pret = true; afficher(lireAdresse()); }
  if (document.readyState === "complete") quandPret();
  else document.addEventListener("DOMContentLoaded", quandPret);
})();
