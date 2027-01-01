/* =========================================================
   RAPPELS + SAUVEGARDES — cartes du secteur « Réglages »
   Rappels : /api/rappels (réglages enregistrés à chaque modification),
   liste des rappels du jour, bouton de test. Sauvegardes : /api/sauvegarde/etat.
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (!$("rp-card")) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("rp-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }

  // Champ de la page -> clé des réglages (type : case, nombre, texte/heure).
  const CHAMPS = [
    ["rp-lever", "lever", "t"], ["rp-coucher", "coucher", "t"],
    ["rp-coucher-actif", "coucher_actif", "c"], ["rp-coucher-avance", "coucher_avance_min", "n"],
    ["rp-coucher-adaptatif", "coucher_adaptatif", "c"],
    ["rp-eau-actif", "eau_actif", "c"], ["rp-eau-nb", "eau_nb", "n"], ["rp-eau-objectif", "eau_objectif_verres", "n"],
    ["rp-eau-sport", "eau_apres_sport", "c"],
    ["rp-agenda-actif", "agenda_actif", "c"], ["rp-agenda-avance", "agenda_avance_min", "n"],
    ["rp-agenda-journee", "agenda_journee_heure", "t"], ["rp-sujet", "sujet", "t"],
  ];
  const ICONES = { coucher: "🌙", eau: "💧", agenda: "📅" };

  function rendre(d) {
    const r = d.reglages;
    CHAMPS.forEach(([id, cle, type]) => {
      const el = $(id);
      if (type === "c") el.checked = !!r[cle]; else el.value = r[cle];
    });
    $("rp-sujet-aff").textContent = r.sujet;
    const actifs = [r.coucher_actif && "coucher", r.eau_actif && "eau", r.agenda_actif && "agenda"].filter(Boolean);
    $("rp-sub").textContent = d.envoi_possible ? (actifs.length ? actifs.length + " type(s) actif(s)" : "tous coupés") : "aucun téléphone relié";
    const z = $("rp-auj");
    if (!d.aujourd_hui.length) { z.innerHTML = '<div class="sys-aide">Aucun rappel prévu aujourd\'hui.</div>'; return; }
    z.innerHTML = '<div class="list">' + d.aujourd_hui.map((p) =>
      '<div class="row rp-ligne ' + p.etat.replace(/\s/g, "-").normalize("NFD").replace(/[̀-ͯ]/g, "") + '">' +
        '<span class="rp-h">' + p.heure + "</span>" +
        '<div style="flex:1;min-width:0"><div class="name">' + (ICONES[p.type] || "⏰") + " " + esc(p.titre) + "</div>" +
        '<div class="meta">' + esc(p.message) + "</div></div>" +
        '<span class="pill' + (p.etat === "envoyé" ? " ok" : p.etat === "à venir" ? " warn" : "") + '">' + esc(p.etat) + "</span>" +
      "</div>").join("") + "</div>";
  }

  async function charger() {
    try {
      const r = await fetch("/api/rappels");
      if (!r.ok) throw new Error();
      rendre(await r.json());
    } catch (e) { message("Impossible de charger les rappels.", "err"); }
  }

  async function enregistrer() {
    const corps = {};
    CHAMPS.forEach(([id, cle, type]) => {
      const el = $(id);
      corps[cle] = type === "c" ? el.checked : el.value;
    });
    try {
      const r = await fetch("/api/rappels", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
      if (!r.ok) throw new Error();
      rendre(await r.json());
      message("Réglages enregistrés.", "ok");
      if (window.HubJour) window.HubJour.rafraichir();
    } catch (e) { message("Échec de l'enregistrement.", "err"); }
  }

  async function tester() {
    message("Envoi…");
    try {
      const r = await fetch("/api/rappels/test", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      message("Rappel de test envoyé sur le sujet « " + d.sujet + " ».", "ok");
    } catch (e) { message(e.message || "Envoi impossible.", "err"); }
  }

  CHAMPS.forEach(([id]) => $(id).addEventListener("change", enregistrer));
  $("rp-test").addEventListener("click", tester);

  // ---------------------------------------------------------------- Sauvegardes
  function dateLongue(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }) + " à " +
      d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  async function chargerSauvegarde() {
    let e;
    try { e = await (await fetch("/api/sauvegarde/etat")).json(); } catch (x) { return; }
    const z = $("sv-corps");
    if (!e.suivi) {
      $("sv-sub").textContent = "non suivie";
      z.innerHTML = "Le hub n'a encore reçu aucun état de sauvegarde. Il apparaîtra après la prochaine sauvegarde " +
        "(tâche planifiée, ou lancement manuel : <code>sudo outils/sauvegarder.sh</code>).";
      return;
    }
    const ok = e.derniere_reussie, t = e.derniere_tentative || {};
    $("sv-sub").textContent = e.en_cours_min != null ? "en cours" : e.probleme ? "à vérifier" : "OK";
    $("sv-sub").style.color = e.en_cours_min != null ? "var(--inventaire)" : e.probleme ? "var(--danger)" : "var(--frigo)";
    let h = "";
    if (e.probleme) h += '<div class="sv-probleme">⚠ ' + esc(e.probleme) + "</div>";
    if (ok) {
      h += "<div>Dernière réussie : <b>" + esc(dateLongue(ok.fin)) + "</b> (" + esc(ok.mode) +
        (ok.taille_octets ? ", " + (ok.taille_octets / 1e9).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " Go" : "") + ")</div>";
    }
    if (t.statut && t.statut !== "ok") {
      h += "<div>Dernière tentative : " + esc(t.statut === "en_cours" ? "en cours depuis " : "échec le ") +
        esc(dateLongue(t.fin || t.debut)) + (t.message ? " — " + esc(t.message) : "") + "</div>";
    }
    h += '<div class="sv-aide">Une alerte urgente part sur le téléphone si une sauvegarde échoue ou si aucune n\'a réussi depuis 26 h.</div>';
    z.innerHTML = h;
  }

  Hub.auChargement("systeme", function () { charger(); chargerSauvegarde(); });
})();
