/* =========================================================
   MODULE ALERTES — cloche de la barre du haut (/api/alertes).
   Chargé dès l'ouverture de la page (la cloche est toujours visible),
   puis actualisé toutes les 5 minutes.
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  const MODULES = { frigo: "Frigo", montre: "Montre", sport: "Sport", compteurs: "Compteurs", ia: "Propositions de l'IA", sauvegarde: "Sauvegarde", notes: "Notes Obsidian", objets: "Objets de valeur", finance: "Finance", reseau: "Réseau", truenas: "TrueNAS", agenda: "Agenda", systeme: "Système" };
  let alertes = [];

  function quand(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " " +
      d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }

  function rendre(data) {
    alertes = data.alertes || [];
    const b = $("btn-alertes");
    const nonVues = data.nb_non_vues || 0;
    b.hidden = alertes.length === 0;
    $("alertes-nb").textContent = nonVues || alertes.length;
    b.classList.toggle("actif", nonVues > 0);
    b.classList.toggle("urgent", alertes.some((a) => a.niveau === "urgent" && !a.vue_le));
    b.title = nonVues ? nonVues + " alerte(s) non vue(s)" : "Alertes (toutes vues)";
    const z = $("al-liste");
    if (!alertes.length) { z.innerHTML = '<div class="al-vide">Aucune alerte en cours.</div>'; return; }
    z.innerHTML = alertes.map((a) =>
      '<div class="al-item' + (a.vue_le ? " vue" : "") + '">' +
        '<span class="al-pt ' + a.niveau + '"></span>' +
        "<div>" +
          '<div class="al-t">' + esc(a.titre) + "</div>" +
          (a.detail ? '<div class="al-d">' + esc(a.detail) + "</div>" : "") +
          '<div class="al-m">' + esc(MODULES[a.module] || a.module) + " · depuis le " + quand(a.creee_le) +
            (a.notifiee_le ? " · notifiée" : "") + "</div>" +
          (a.vue_le ? "" : '<button type="button" class="sys-lien" data-vue="' + a.id + '">Marquer comme vue</button>') +
        "</div>" +
      "</div>").join("");
    z.querySelectorAll("[data-vue]").forEach((x) => x.addEventListener("click", () => marquerVue(x.getAttribute("data-vue"))));
  }

  async function charger() {
    try {
      const r = await fetch("/api/alertes");
      if (r.ok) rendre(await r.json());
    } catch (e) { /* silencieux : la cloche reste dans son dernier état */ }
  }

  async function verifier() {
    const l = $("al-verifier"); l.textContent = "Vérification…";
    try {
      const r = await fetch("/api/alertes/verifier", { method: "POST" });
      if (r.ok) rendre(await r.json());
    } catch (e) { /* silencieux */ }
    l.textContent = "Vérifier maintenant";
  }

  async function marquerVue(id) {
    try { await fetch("/api/alertes/" + id + "/vue", { method: "POST" }); } catch (e) { /* silencieux */ }
    charger();
  }

  function basculer(ouvrir) {
    const p = $("al-panneau");
    const o = ouvrir == null ? p.hidden : ouvrir;
    p.hidden = !o;
    $("btn-alertes").setAttribute("aria-expanded", o ? "true" : "false");
  }

  $("btn-alertes").addEventListener("click", (e) => { e.stopPropagation(); basculer(); });
  $("al-verifier").addEventListener("click", verifier);
  // Un clic dans le panneau ne le ferme pas ; un clic ailleurs, si.
  $("al-panneau").addEventListener("click", (e) => e.stopPropagation());
  document.addEventListener("click", () => { if (!$("al-panneau").hidden) basculer(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") basculer(false); });

  window.HubAlertes = { verifier: verifier, charger: charger };
  charger();
  setInterval(charger, 5 * 60 * 1000);
})();
