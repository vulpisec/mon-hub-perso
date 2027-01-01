/* telephone.js — le hub complet sur le téléphone (lot 91) : barre du bas, page « Tout », en-tête d'une ligne,
   longs formulaires repliés. Les éléments ajoutés restent cachés au-dessus de 760 px et sans la classe
   « tel » (css/telephone.css) ; navigation.js garde la main sur les pages.
   Boutons [data-ecran] : écrans de l'appli Android, ouverts par son script (pont.js). */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id), racine = document.documentElement;
  const ic = (n, t) => Dessins.icone(n, t || 22);
  const BARRE = [["finance", "Finance"], ["navi", "Navi"], ["sante", "Sport"], ["cuisine", "Cuisine"]];
  const CATS = window.HubNav.categories;
  const h = (t) => t.replace(/&/g, "&amp;");

  // ---- Barre du bas
  const barre = document.createElement("nav");
  barre.className = "tb"; barre.setAttribute("aria-label", "Navigation");
  barre.innerHTML = BARRE.map(([c, n]) => '<a href="#' + c + '" data-tb="' + c + '"><span>' + ic(c) + '<i hidden></i></span>' + n + "</a>").join("") +
    '<button type="button" data-tb="tout" aria-expanded="false"><span>' + ic("tout") + "</span>Tout</button>";
  document.body.appendChild(barre);

  // ---- Page « Tout »
  const tout = document.createElement("section");
  tout.className = "tout"; tout.setAttribute("aria-label", "Toutes les pages");
  const bloc = (c) => '<div class="to-bloc' + (CATS[c].pages.length < 2 ? " seul" : "") + '" data-secteur="' + c + '"><a class="to-titre" href="#' + c + '"><span class="to-ic">' + ic(c, 20) + "</span>" + h(CATS[c].nom) + "</a>" +
    (CATS[c].pages.length < 2 ? "" : '<div class="to-pages">' + CATS[c].pages.map((p) => '<a href="#' + c + "/" + p.id + '">' + h(p.nom) + "</a>").join("") + "</div>") + "</div>";
  // Tout ce que la barre du bas ne montre pas déjà (demande de l'utilisateur). Une catégorie ajoutée arrive ici toute seule.
  const autres = Object.keys(CATS).filter((c) => !BARRE.some((b) => b[0] === c));
  // Écrans de l'appli Android : proposés seulement quand elle affiche la page. Le texte sous le nom vient d'elle.
  const TEL = !window.HubAppli ? [] : [["seance", "sante", "Enregistrer une séance"], ["horsligne", "telephone", "Hors ligne"], ["notifications", "cloche", "Notifications"], ["photos", "photos", "Photos du téléphone"]];
  const outils = TEL.map((t) => '<button type="button" data-ecran="' + t[0] + '"><span class="to-ic">' + ic(t[1], 20) + "</span><span>" + t[2] + "<small></small></span></button>").join("") +
    '<a href="' + $("btn-coffre").href + '" target="_blank" rel="noopener"><span class="to-ic">' + ic("coffre", 20) + "</span>Mots de passe</a>";
  tout.innerHTML = "<h1>Tout</h1>" + autres.map(bloc).join("") + "<h2>" + (TEL.length ? "Sur ce téléphone" : "À côté") + '</h2><div class="to-tel" id="to-tel">' + outils + "</div>";
  document.body.appendChild(tout);
  function montrer(oui) {
    racine.classList.toggle("montre-tout", oui);
    barre.lastChild.setAttribute("aria-expanded", oui ? "true" : "false");
    if (oui) tout.scrollTop = 0;
    marquer();
  }
  function marquer() {
    const l = window.HubNav.lieu(), t = racine.classList.contains("montre-tout");
    racine.dataset.page = l.page || "";
    barre.querySelectorAll("[data-tb]").forEach((b) => {
      const la = t ? b.dataset.tb === "tout" : b.dataset.tb === l.cat;
      if (la) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    $("cat-tete").classList.toggle("sans-sous", !$("cat-sous").textContent && $("cat-action").hidden);
  }
  // « Tout » ouvert compte comme une page : le bouton Retour du téléphone le ferme.
  barre.lastChild.addEventListener("click", () => {
    if (racine.classList.contains("montre-tout")) { history.back(); return; }
    history.pushState(null, "", location.href);
    montrer(true);
  });
  document.addEventListener("click", (e) => { if (e.target.closest(".tout a, .tb a, .tel-accueil")) montrer(false); }, true);
  document.addEventListener("hub:page", () => { montrer(false); compterFiltres(); });
  new MutationObserver(marquer).observe($("cat-sous"), { childList: true, characterData: true, subtree: true });

  // ---- En-tête : logo (accueil), loupe
  const logo = document.createElement("a");
  logo.className = "tel-accueil"; logo.href = "#jour"; logo.setAttribute("aria-label", "Aujourd'hui");
  logo.innerHTML = '<img src="/logo.svg" alt="">';
  document.querySelector(".barre").prepend(logo);
  const loupe = document.createElement("button");
  loupe.type = "button"; loupe.className = "bt-rond grand tel-loupe"; loupe.setAttribute("aria-label", "Rechercher"); loupe.innerHTML = ic("loupe");
  document.querySelector(".barre-droite").prepend(loupe);
  loupe.addEventListener("click", () => { racine.classList.add("cherche"); $("rq-champ").focus(); });
  $("rq-champ").addEventListener("blur", () => setTimeout(() => racine.classList.remove("cherche"), 250));
  $("btn-ajouter").setAttribute("aria-label", "Ajouter");

  // ---- Clavier ouvert : la barre du bas laisse la place. Clavier refermé sans quitter le champ : elle revient.
  const saisie = (e) => !!e && e.matches("input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=file]):not([type=date]):not([type=time]),textarea");
  const vue = window.visualViewport;
  let haut = 0, large = 0;
  function clavier() {
    if (large !== window.innerWidth) { large = window.innerWidth; haut = 0; }     // téléphone tourné
    const h_ = Math.min(window.innerHeight, vue ? vue.height * vue.scale : window.innerHeight);
    haut = Math.max(haut, h_);
    racine.classList.toggle("ecrit", saisie(document.activeElement) && h_ < haut * 0.8);
  }
  (vue || window).addEventListener("resize", clavier);
  document.addEventListener("focusin", clavier);
  document.addEventListener("focusout", () => setTimeout(clavier, 0));
  clavier();

  // ---- Formulaires repliés derrière un bouton
  function plier(texte, elements) {
    const l = elements.filter(Boolean);
    if (!l.length) return null;
    const b = document.createElement("button");
    b.type = "button"; b.className = "bt-vide tel-pli"; b.textContent = texte; b.setAttribute("aria-expanded", "false");
    l[0].before(b);
    l.forEach((e) => e.classList.add("tel-plie"));
    const ouvrir = (oui) => {
      l.forEach((e) => e.classList.toggle("tel-plie", !oui));
      b.setAttribute("aria-expanded", oui ? "true" : "false"); b.textContent = oui ? "Refermer" : texte;
    };
    b.addEventListener("click", () => ouvrir(l[0].classList.contains("tel-plie")));
    return { bouton: b, ouvrir: ouvrir };
  }
  const forme = (sel) => document.querySelector(sel);
  const titreAvant = (e) => (e && e.previousElementSibling && e.previousElementSibling.classList.contains("eyebrow") ? e.previousElementSibling : null);
  const f1 = forme(".fin-forms"); plier("Ajouter une dépense ou un revenu", [f1, titreAvant(f1)].reverse());
  const f2 = forme(".ag-form"); plier("Ajouter un événement en détail", [titreAvant(f2), f2]);
  const FILTRES = ["fm-compte", "fm-cat", "fm-type", "fm-du", "fm-au"];
  const filtres = plier("Filtrer", FILTRES.map($));
  // Un filtre posé reste visible, même replié (Finance en pose un en ouvrant les mouvements d'un compte).
  function compterFiltres() {
    const n = FILTRES.filter((id) => $(id).value).length;
    if (filtres.bouton.getAttribute("aria-expanded") === "false") filtres.bouton.textContent = n ? "Filtrer (" + n + ")" : "Filtrer";
  }
  filtres.bouton.addEventListener("click", compterFiltres);
  const recette = plier("Nouvelle recette", [forme(".rec-form"), $("rec-photo-nom"), $("rec-ing-rech") && $("rec-ing-rech").parentElement, $("rec-ing-resultats"), $("rec-ing-liste"), $("rec-totaux"), $("rec-prep"), $("rec-save")]);

  // Modifier une recette remplit ce formulaire : il s'ouvre tout seul.
  new MutationObserver(() => { if ($("rec-annuler").style.display !== "none") recette.ouvrir(true); }).observe($("rec-annuler"), { attributes: true, attributeFilter: ["style"] });

  // ---- Navi : choix de la conversation en une ligne
  const carte = $("navi-card"), convs = document.createElement("button");
  convs.type = "button"; convs.className = "tel-convs tel-pli"; convs.innerHTML = "<b>Conversations</b>" + ic("droite", 18);
  carte.querySelector(".card-head").prepend(convs);
  convs.addEventListener("click", () => carte.classList.toggle("liste"));
  $("navi-liste").addEventListener("click", () => carte.classList.remove("liste"));
  $("navi-nouvelle").addEventListener("click", () => carte.classList.remove("liste"));
  new MutationObserver(() => { const a = $("navi-liste").querySelector(".navi-conv.actif .navi-conv-titre"); convs.firstChild.textContent = a ? a.textContent : "Nouvelle conversation"; }).observe($("navi-liste"), { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });

  if (racine.classList.contains("tel") && window.matchMedia("(max-width:760px)").matches) $("navi-texte").placeholder = "Write to Navi…";
  // ---- Pastilles : les mêmes que dans le menu de gauche
  const menu = $("menu-liens");
  const pastilles = () => BARRE.forEach(([c]) => {
    const a = menu.querySelector('[data-cat="' + c + '"] .menu-nb'), b = barre.querySelector('[data-tb="' + c + '"] i');
    if (a && b.textContent !== a.textContent) b.textContent = a.textContent;
    if (a && b.hidden !== a.hidden) b.hidden = a.hidden;
  });
  new MutationObserver(pastilles).observe(menu, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
  pastilles(); marquer();
})();
