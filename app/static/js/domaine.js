/* =========================================================
   domaine.js — expiration du nom de domaine (lot 92) — /api/domaine (domaine.py)
   Bandeau rouge en tête de toutes les pages, hub complet et téléphone, à 30 jours ou moins.
   « Me le redire demain » le cache pour la journée sur cet appareil ; plus possible à 7 jours.
   Carte « Nom de domaine » dans Réglages (hub complet seulement).
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const CLE = "hub-domaine-report";
  let etat = null;

  function el(nom, texte, classe) {
    const e = document.createElement(nom);
    if (texte) e.textContent = texte;
    if (classe) e.className = classe;
    return e;
  }
  const dateFr = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
  const marque = () => new Date().toDateString() + " " + etat.nom + " " + etat.expire;
  function reporte() {
    try { return etat.report && localStorage.getItem(CLE) === marque(); } catch (e) { return false; }
  }

  function bandeau() {
    const ancien = $("dm-bandeau");
    if (ancien) ancien.remove();
    if (!etat.bandeau || reporte()) return;
    const z = el("section", "", "dm-bandeau"), txt = el("div"), act = el("div", "", "dm-actions");
    z.id = "dm-bandeau";
    z.setAttribute("role", "alert");
    txt.append(el("h2", etat.titre),
      el("p", "Date d'expiration : " + dateFr(etat.expire) + ". Sans renouvellement, tu peux perdre le nom, le site et les adresses mail."));
    const lien = el("a", "Renouvelé ? Changer la date");
    lien.href = "/#systeme/domaine";
    act.append(lien);
    if (etat.report) {
      const b = el("button", "Me le redire demain");
      b.type = "button";
      b.addEventListener("click", () => { try { localStorage.setItem(CLE, marque()); } catch (e) { /* le temps de la page */ } z.remove(); });
      act.append(b);
    }
    z.append(el("b", etat.jours < 0 ? "Expiré" : etat.jours === 0 ? "Jour J" : "J-" + etat.jours), txt, act);
    const page = $("contenu") || document.querySelector("main");
    if (page) page.prepend(z);
  }

  function carte() {
    if (!$("dm-card")) return;
    $("dm-sub").textContent = etat.nom ? etat.titre : "Aucun domaine suivi";
    if (!$("dm-form").contains(document.activeElement)) { $("dm-nom").value = etat.nom; $("dm-expire").value = etat.expire || ""; }
    $("dm-an").hidden = !etat.nom;
  }

  async function charger() {
    try {
      const r = await fetch("/api/domaine");
      if (r.ok) { etat = await r.json(); bandeau(); carte(); }
    } catch (e) { /* silencieux : redemandé dans une heure */ }
  }

  async function enregistrer(expire) {
    const m = $("dm-msg");
    m.className = "doc-msg";
    m.textContent = "";
    try {
      const r = await fetch("/api/domaine", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nom: $("dm-nom").value, expire: expire }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Enregistrement impossible.");
      etat = d;
      $("dm-nom").value = etat.nom;
      $("dm-expire").value = etat.expire || "";
      bandeau(); carte();
      if (window.HubAlertes) window.HubAlertes.charger();
      m.className = "doc-msg ok";
      m.textContent = etat.nom ? "Enregistré : " + etat.nom + ", jusqu'au " + dateFr(etat.expire) + "." : "Plus aucun domaine suivi.";
    } catch (e) { m.className = "doc-msg err"; m.textContent = e.message; }
  }

  if ($("dm-card")) {
    $("dm-form").addEventListener("submit", (e) => { e.preventDefault(); enregistrer($("dm-expire").value); });
    $("dm-an").addEventListener("click", () => {
      const d = new Date(etat.expire + "T12:00:00Z");
      d.setUTCFullYear(d.getUTCFullYear() + 1);
      enregistrer(d.toISOString().slice(0, 10));
    });
  }
  charger();
  setInterval(charger, 60 * 60 * 1000);
})();
