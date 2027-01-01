/* =========================================================
   theme.js — choix de l'affichage (lot 21), hub complet ET appli téléphone (/m).
   Une seule couleur à choisir, l'accent (Réglages, Affichage) : tout le reste suit, voir css/theme.css.
   Le choix est gardé dans ce navigateur (localStorage), le même pour le hub et l'appli téléphone.

   Chargé SANS defer dans <head> : la couleur est posée avant le premier affichage,
   ce qui évite un éclair de l'autre. Le reste attend que la page soit prête.
   Lot 42 : les pastilles de navigation sont remplacées par le menu (navigation.js).
   ========================================================= */
(function () {
  "use strict";
  var CLE = "hub-accent", ACCENT = "#4FC3A1", CLE_ANIM = "hub-anim";
  var racine = document.documentElement;

  // Lot 91 : sur un téléphone, le hub complet avec la barre du bas (css/telephone.css), ou l'ancienne page /m/ si
  // tu l'as choisie (Réglages, Affichage). Une appli d'avant la barre pose la sienne et ne dit pas HubAppli : rien n'y change.
  var CLE_TEL = "hub-tel", etroit = window.matchMedia ? window.matchMedia("(max-width:760px)") : null;
  var ancienneAppli = !!window.HubNatif && !window.HubAppli, accueil = location.pathname === "/";
  racine.classList.toggle("tel", accueil && !ancienneAppli);
  racine.classList.toggle("vieille-appli", ancienneAppli);
  function ancienChoisi() { try { return localStorage.getItem(CLE_TEL) === "ancien"; } catch (e) { return false; } }
  if (accueil && !ancienneAppli && !location.hash && etroit && etroit.matches && ancienChoisi()) location.replace("/m/");
  function choisirTel(e) {
    var ancien = e.currentTarget.getAttribute("data-affichage-tel") === "ancien";
    try { if (ancien) localStorage.setItem(CLE_TEL, "ancien"); else localStorage.removeItem(CLE_TEL); } catch (x) { /* stockage indisponible : le temps de la page */ }
    location.href = ancien ? "/m/" : "/#jour";
  }

  // Seule une couleur à six chiffres est acceptée ; sinon, le vert d'origine.
  function lire() {
    var choix = null;
    try { choix = localStorage.getItem(CLE); } catch (e) { /* stockage indisponible */ }
    return /^#[0-9A-F]{6}$/.test(choix || "") ? choix : ACCENT;
  }

  function appliquer(accent) {
    racine.style.setProperty("--accent", accent);
    var boutons = document.querySelectorAll("[data-accent]");
    for (var i = 0; i < boutons.length; i++) boutons[i].setAttribute("aria-pressed", String(boutons[i].getAttribute("data-accent") === accent));
  }

  // Lot 44 : animations. Sans choix fait ici, le réglage de l'appareil (« réduire les animations ») décide.
  var calme = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  function animer() {
    var choix = null;
    try { choix = localStorage.getItem(CLE_ANIM); } catch (e) { /* stockage indisponible */ }
    return choix ? choix === "oui" : !(calme && calme.matches);
  }
  function appliquerAnim() {
    var oui = animer();
    racine.classList.toggle("sans-anim", !oui);
    var boutons = document.querySelectorAll("[data-bascule-anim]");
    for (var i = 0; i < boutons.length; i++) {
      boutons[i].textContent = oui ? "Couper les animations" : "Activer les animations";
    }
  }
  function basculerAnim() {
    try { localStorage.setItem(CLE_ANIM, animer() ? "non" : "oui"); } catch (e) { /* stockage indisponible */ }
    appliquerAnim();
  }

  appliquer(lire());
  appliquerAnim();
  if (calme && calme.addEventListener) calme.addEventListener("change", appliquerAnim);

  function pret() {
    appliquer(lire());
    var boutons = document.querySelectorAll("[data-accent]");
    for (var i = 0; i < boutons.length; i++) {
      boutons[i].addEventListener("click", function (e) {
        var choix = e.currentTarget.getAttribute("data-accent");
        try { localStorage.setItem(CLE, choix); } catch (x) { /* stockage indisponible : le temps de la page */ }
        appliquer(choix);
      });
    }
    appliquerAnim();
    var anim = document.querySelectorAll("[data-bascule-anim]");
    for (var j = 0; j < anim.length; j++) anim[j].addEventListener("click", basculerAnim);
    var tel = document.querySelectorAll("[data-affichage-tel]");
    for (var k = 0; k < tel.length; k++) tel[k].addEventListener("click", choisirTel);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", pret);
  else pret();

  // Choix fait dans un autre onglet (ou dans l'appli téléphone ouverte à côté) : suivi.
  window.addEventListener("storage", function (e) { if (e.key === CLE) appliquer(lire()); if (e.key === CLE_ANIM) appliquerAnim(); });
})();
