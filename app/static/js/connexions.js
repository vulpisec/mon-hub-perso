/* =========================================================
   MOT DE PASSE ET APPAREILS CONNECTÉS (lot 59) — Réglages, page Accès (/api/auth/…).
   Aucun mot de passe ni code n'est gardé.
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(zone, t, type) { const z = $(zone); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  const pluriel = (n, mot) => n + " " + mot + (n > 1 ? "s" : "");
  function dateHeure(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " " + d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  async function demander(methode, chemin, corps) {
    const r = await fetch("/api/auth/" + chemin, { method: methode, headers: corps ? { "Content-Type": "application/json" } : {},
      body: corps ? JSON.stringify(corps) : undefined });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "erreur " + r.status);
    return d;
  }

  let telephones = 0;
  async function charger() {
    let d;
    try { d = await demander("GET", "connexions"); }
    catch (e) { message("cx-msg", "Impossible de lire les appareils connectés. " + e.message, "err"); return; }
    telephones = d.telephones;
    $("cx-sub").textContent = pluriel(d.sessions.length, "appareil") + (d.sessions.length > 1 ? " connectés" : " connecté");
    $("cx-code-etat").textContent = d.code.bloque ? "bloqué, choisis-en un autre" : d.code.defini ? "choisi le " + dateHeure(d.code.depuis) : "pas encore choisi";
    $("cx-liste").innerHTML = '<div class="list">' + d.sessions.map((s) =>
      '<div class="row"><div><div class="name">' + esc(s.appareil || "Appareil inconnu") + '</div><div class="meta">' +
        (s.passage ? "de passage · " : "") + "connecté le " + dateHeure(s.cree) + (s.vue_le ? " · vu le " + dateHeure(s.vue_le) : "") + (s.ip ? " · " + esc(s.ip) : "") + "</div></div>" +
      '<div class="inv-right">' + (s.ici ? '<span class="pill ok">cet appareil</span>' :
        '<button class="icon-btn danger" data-fermer="' + s.id + '" title="Déconnecter" aria-label="Déconnecter ' + esc(s.appareil || "cet appareil inconnu") + '">✕</button>') +
      "</div></div>").join("") + "</div>";
    $("cx-liste").querySelectorAll("[data-fermer]").forEach((b) => b.addEventListener("click", () => fermer(b.getAttribute("data-fermer"))));
  }

  async function fermer(id) {
    try { await demander("DELETE", "connexions/" + id); message("cx-msg", "Appareil déconnecté.", "ok"); }
    catch (e) { message("cx-msg", e.message, "err"); }
    charger();
  }

  async function toutDeconnecter() {
    if (!confirm("Déconnecter tous les autres appareils ?" + (telephones ? " Le téléphone ne recevra plus de notifications tant que tu ne les auras pas réactivées dans l'appli." : "") +
        " La tablette et les jetons d'API ne sont pas touchés.")) return;
    try {
      const d = await demander("POST", "tout-deconnecter");
      message("cx-msg", pluriel(d.sessions, "session") + (d.sessions > 1 ? " fermées" : " fermée") +
        (d.telephones ? ", notifications coupées sur " + pluriel(d.telephones, "téléphone") : "") + ".", "ok");
    } catch (e) { message("cx-msg", "Impossible : " + e.message, "err"); }
    charger();
  }

  // Un formulaire à trois champs : le secret actuel, puis le nouveau tapé deux fois.
  function brancher(form, zone, champs, inegaux, envoyer) {
    $(form).addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const bouton = $(form).querySelector("button"), [actuel, nouveau, encore] = champs.map((c) => $(c).value);
      if (nouveau !== encore) { message(zone, inegaux, "err"); return; }
      bouton.disabled = true;
      message(zone, "Vérification…");
      try {
        const texte = await envoyer(actuel, nouveau);
        champs.forEach((c) => { $(c).value = ""; });
        message(zone, texte, "ok");
        charger();
      } catch (e) {
        $(champs[0]).value = "";
        message(zone, e.message, "err");
      }
      bouton.disabled = false;
    });
  }

  $("cx-tout").addEventListener("click", toutDeconnecter);
  brancher("cx-mdp-form", "cx-mdp-msg", ["cx-actuel", "cx-nouveau", "cx-nouveau2"], "Les deux nouveaux mots de passe sont différents.", async (actuel, nouveau) => {
    const d = await demander("POST", "mot-de-passe", { actuel, nouveau });
    return "Mot de passe changé" + (d.sessions ? ", " + (d.sessions > 1 ? d.sessions + " autres sessions fermées" : "1 autre session fermée") : "") + ". Pense à le changer aussi dans Vaultwarden.";
  });
  brancher("cx-code-form", "cx-code-msg", ["cx-code-mdp", "cx-code-valeur", "cx-code-valeur2"], "Les deux codes sont différents.", async (mot_de_passe, code) => {
    await demander("POST", "code-tablette", { mot_de_passe, code });
    document.dispatchEvent(new CustomEvent("hub:double"));
    return "Code enregistré. Il marche tout de suite sur la tablette.";
  });

  Hub.auChargement("systeme", charger);
  document.addEventListener("hub:connexions", charger);
  document.addEventListener("hub:page", (e) => { if (e.detail.page === "acces") charger(); });
})();
