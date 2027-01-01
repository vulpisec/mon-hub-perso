/* =========================================================
   MODULE APPLI DE SPORT — import automatique des séances .fit (/api/appli-sport)
   Connexion OAuth une fois, puis le serveur récupère les nouvelles
   séances toutes les 30 minutes. Ici : état, connexion, synchro manuelle.
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  if (!$("appli-sport-panel")) return;

  function quand(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " à " +
      d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }

  // Séances refusées : laquelle, et pourquoi (sous la ligne d'état).
  function refusees(liste) {
    let z = $("appli-sport-refusees");
    if (!z) {
      z = document.createElement("div");
      z.id = "appli-sport-refusees"; z.className = "pp-sub";
      $("appli-sport-sub").after(z);
    }
    z.replaceChildren(...(liste || []).map((x) => {
      const l = document.createElement("div");
      l.textContent = "⚠ " + (x.nom || "Séance") + (x.debut ? " du " + quand(x.debut) : "") + " non importée : " + x.message;
      return l;
    }));
    z.hidden = !z.childElementCount;
  }

  async function etat() {
    let s;
    try { s = await (await fetch("/api/appli-sport/status")).json(); } catch (e) { return; }
    const e = $("appli-sport-etat"), sub = $("appli-sport-sub");
    $("appli-sport-connect").hidden = !s.configure || s.connecte;
    $("appli-sport-sync").hidden = !s.connecte;
    $("appli-sport-deco").hidden = !s.connecte;
    if (!s.configure) {
      e.textContent = "non configuré";
      sub.textContent = s.aide + " Pour les autres applis, dépose leurs fichiers .fit, .gpx ou .tcx ci-dessous.";
    } else if (!s.connecte) {
      e.textContent = "non connecté";
      sub.textContent = "Connecte ton compte " + s.nom + " : les nouvelles séances (.fit) arriveront toutes seules.";
    } else {
      e.textContent = (s.erreur ? "erreur" : "connecté") + " · " + s.nom;
      sub.textContent = s.erreur ? "⚠ " + s.erreur
        : (s.importees + " séance(s) importée(s)" + (s.derniere_synchro ? " · dernière vérification le " + quand(s.derniere_synchro) : "") +
           " · toutes les 30 min");
    }
    refusees(s.connecte ? s.refusees : []);
    e.classList.toggle("ok", s.connecte && !s.erreur);
  }

  async function connecter() {
    try {
      const r = await fetch("/api/appli-sport/connecter");
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      window.open(d.url, "_blank", "noopener");
      $("appli-sport-sub").textContent = "Autorise le hub dans l'onglet ouvert, puis reviens ici et rafraîchis la page.";
    } catch (e) { $("appli-sport-sub").textContent = "Connexion impossible : " + e.message; }
  }

  async function synchroniser() {
    const b = $("appli-sport-sync"); b.disabled = true; b.textContent = "Synchronisation…";
    try {
      const d = await (await fetch("/api/appli-sport/sync", { method: "POST" })).json();
      $("appli-sport-sub").textContent = d.message || "Terminé.";
      if (d.importees && d.importees.length && window.HubSport) window.HubSport.rafraichir();
      setTimeout(etat, 4000);
    } catch (e) { $("appli-sport-sub").textContent = "Synchronisation impossible."; }
    b.disabled = false; b.textContent = "Synchroniser";
  }

  async function deconnecter() {
    if (!confirm("Déconnecter le compte ? Les séances déjà importées restent dans le hub.")) return;
    try { await fetch("/api/appli-sport", { method: "DELETE" }); } catch (e) { /* silencieux */ }
    etat();
  }

  $("appli-sport-connect").addEventListener("click", connecter);
  $("appli-sport-sync").addEventListener("click", synchroniser);
  $("appli-sport-deco").addEventListener("click", deconnecter);
  Hub.auChargement("sante", etat);
})();
