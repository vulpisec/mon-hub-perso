/* login.js — page de connexion (servie sans être connecté : fichier fixe, sans aucune donnée).
   Sorti de la page elle-même au lot 21 pour pouvoir interdire tout script écrit dans les pages. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let mode = "login";           // login, setup, attente (lot 69)
  let tour = null, secondes = 0;

  function horloge() {
    const d = new Date();
    $("heure").textContent = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    $("date").textContent = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
  }
  horloge();
  setInterval(horloge, 5000);

  // Page à ouvrir après la connexion : l'appli téléphone (/m/), l'écran de la tablette
  // (/tablette/, lot 30) ou le dashboard.
  // Liste fermée : aucune autre adresse n'est acceptée (pas de redirection ouverte).
  function suite() {
    const s = new URLSearchParams(location.search).get("suite") || "";
    return (s === "/m/" || s === "/tablette/") ? s : "/";
  }

  async function init() {
    try {
      const r = await fetch("/api/auth/status");
      const s = await r.json();
      if (s.authentifie) { location.href = suite(); return; }
      mode = s.configure ? "login" : "setup";
    } catch (e) { mode = "login"; }
    appliquer();
  }

  function appliquer() {
    if (mode === "setup") {
      $("sous").textContent = "Première connexion — choisis un mot de passe";
      $("confirm-ligne").hidden = false;
      $("mdp").setAttribute("autocomplete", "new-password");
      $("btn").textContent = "Créer le mot de passe";
    } else {
      $("sous").textContent = "Entre ton mot de passe";
      $("confirm-ligne").hidden = true;
      $("passage-ligne").hidden = false;
      $("btn").textContent = "Se connecter";
    }
    $("mdp").focus();
  }

  function erreur(msg) {
    const e = $("err");
    e.textContent = msg || "";
    e.style.display = msg ? "block" : "none";
  }

  // ---- Lot 69 : le mot de passe est bon, la connexion se valide sur le téléphone, la tablette ou avec un code papier.
  function attendre(d) {
    mode = "attente";
    $("mdp").value = "";
    ["mdp", "passage-ligne", "btn", "papier"].forEach((id) => { $(id).hidden = true; });
    ["attente", "annuler", "papier-ouvrir"].forEach((id) => { $(id).hidden = false; });
    $("numero").textContent = d.numero;
    $("attente-aide").textContent = "Valide sur ton téléphone et tape ce numéro. Sans lui, touche « Valider une connexion » sur la tablette.";
    secondes = d.reste_s;
    clearInterval(tour);
    tour = setInterval(suivre, 1500);
    compter();
    // L'appli du téléphone se valide elle-même, avec l'empreinte.
    document.dispatchEvent(new CustomEvent("hub:attente", { detail: { id: d.id, numero: d.numero } }));
  }
  function compter() {
    $("sous").textContent = "Il reste " + Math.floor(secondes / 60) + " min " + String(secondes % 60).padStart(2, "0");
  }
  let enCours = false;
  async function suivre() {
    if (enCours) return;
    enCours = true;
    try {
      const r = await fetch("/api/auth/attente", { method: "POST" });
      if (r.ok) recu(await r.json());
    } catch (e) { /* réseau coupé un instant : on redemande au tour suivant */ }
    enCours = false;
  }
  function recu(d) {
    if (mode !== "attente") return;
    if (d.etat === "ouverte") { clearInterval(tour); location.href = suite(); return; }
    if (d.etat === "refusee") { recommencer("La connexion a été refusée."); return; }
    if (d.etat === "expiree") { recommencer("Personne n'a validé à temps. Recommence."); return; }
    secondes = Math.max(0, d.reste_s || 0);
    compter();
  }
  function recommencer(msg) {
    clearInterval(tour);
    mode = "login";
    ["attente", "annuler"].forEach((id) => { $(id).hidden = true; });
    ["mdp", "btn"].forEach((id) => { $(id).hidden = false; });
    $("papier-code").value = "";
    $("btn").disabled = false;
    document.dispatchEvent(new CustomEvent("hub:attente", { detail: null }));
    appliquer();
    erreur(msg);
  }
  function montrerPapier() {
    $("papier").hidden = false;
    $("papier-ouvrir").hidden = true;
    $("btn").hidden = false;
    $("btn").textContent = "Utiliser ce code";
    $("papier-code").focus();
  }
  async function envoyerPapier() {
    const code = $("papier-code").value.trim();
    if (!code) { erreur("Tape un de tes codes papier."); return; }
    $("btn").disabled = true;
    try {
      const r = await fetch("/api/auth/attente/papier", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: code }) });
      const d = await r.json().catch(() => ({}));
      if (r.ok) { recu(d); return; }
      if (r.status === 410) { recommencer(d.detail); return; }
      erreur(d.detail || "Une erreur est survenue.");
    } catch (e) { erreur("Connexion impossible."); }
    $("btn").disabled = false;
  }

  async function valider() {
    erreur("");
    if (mode === "attente") { if (!$("papier").hidden) envoyerPapier(); return; }
    const mdp = $("mdp").value;
    if (mode === "setup") {
      if (mdp.length < 12) { erreur("12 caractères minimum (privilégie une phrase de passe)."); return; }
      if (mdp !== $("mdp2").value) { erreur("Les deux mots de passe ne correspondent pas."); return; }
    } else if (!mdp) {
      erreur("Entre ton mot de passe."); return;
    }
    $("btn").disabled = true;
    try {
      const url = mode === "setup" ? "/api/auth/setup" : "/api/auth/login";
      const r = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mot_de_passe: mdp, passage: $("passage").checked }),
      });
      if (r.status === 202) { const a = await r.json(); $("btn").disabled = false; attendre(a); return; }
      if (r.ok) { location.href = suite(); return; }
      const d = await r.json().catch(() => ({}));
      erreur(d.detail || "Une erreur est survenue.");
    } catch (e) {
      erreur("Connexion impossible.");
    }
    $("btn").disabled = false;
  }

  function demarrer() {
    init();
    $("btn").addEventListener("click", valider);
    $("papier-ouvrir").addEventListener("click", montrerPapier);
    $("annuler").addEventListener("click", () => recommencer(""));
    document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName !== "BUTTON" && !$("btn").disabled) valider(); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer);
  else demarrer();
})();
