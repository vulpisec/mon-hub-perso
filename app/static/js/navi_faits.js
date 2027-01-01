/* navi_faits.js — carte « Ce que Navi a fait » (lot 72). API : /api/navi/faits.
   Chaque écriture directe de Navi, avec « Annuler », et l'heure de l'avis du jour.
   Le hub vérifie tout (navi_direct.py) : la page affiche et transmet. */
(function () {
  "use strict";
  const carte = document.getElementById("navi-faits-card");
  if (!carte) return;
  const API = "/api/navi/faits";
  const el = (id) => document.getElementById("nf-" + id);

  carte.innerHTML =
    '<div class="card-head">' +
      '<div class="tag" style="background:color-mix(in srgb,var(--navi) 15%,transparent);color:var(--navi)">✎</div>' +
      '<h3>Ce que Navi a fait</h3><span class="sub" id="nf-sub">…</span>' +
    '</div>' +
    '<p class="sys-aide navi-diag">Navi écrit directement dans ton agenda, ta cuisine, ton sport et ton argent. « Annuler » remet tout comme avant. ' +
      'Pour supprimer quelque chose, elle te demande toujours.</p>' +
    '<div class="navi-reglages"><div class="navi-recap"><div class="navi-recap-titre">Avis du jour</div>' +
      '<label class="navi-coche"><input type="checkbox" id="nf-avis"> Un seul avis par jour sur mon téléphone, s\'il y a quelque chose à dire</label>' +
      '<label class="court">Heure<input class="inv-input" id="nf-heure" type="time"></label>' +
      '<button type="button" class="inv-add" id="nf-enregistrer">Enregistrer</button></div></div>' +
    '<div class="doc-msg" id="nf-msg" role="status"></div>' +
    '<div id="nf-liste"></div>';

  function message(texte, genre) {
    el("msg").textContent = texte || "";
    el("msg").className = "doc-msg" + (genre ? " " + genre : "");
  }
  async function appel(methode, chemin, corps) {
    const r = await fetch(API + (chemin || ""), corps === undefined ? { method: methode } :
      { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Le hub a répondu " + r.status + ".");
    return d;
  }
  function ligne(classe, texte) { const d = document.createElement("div"); d.className = classe; d.textContent = texte; return d; }

  function afficher(d) {
    el("avis").checked = d.reglages.avis;
    el("heure").value = d.reglages.heure;
    const n = d.faits.filter((f) => !f.annulee).length;
    el("sub").textContent = n ? n + (n > 1 ? " actions" : " action") : "rien pour l'instant";
    const z = el("liste");
    z.textContent = "";
    if (!d.faits.length) z.appendChild(ligne("sys-aide", "Rien pour l'instant. Ce qu'elle écrira apparaîtra ici."));
    d.faits.forEach((f) => {
      const b = document.createElement("div");
      b.className = "ns-item" + (f.annulee ? " nf-annulee" : "");
      b.appendChild(ligne("ns-t", f.texte));
      if (f.raison) b.appendChild(ligne("ns-l", "Son idée : " + f.raison));
      b.appendChild(ligne("ns-n", f.domaine + " · le " + f.quand + (f.annulee ? " · annulé" : "")));
      if (!f.annulee) {
        const x = document.createElement("button");
        x.type = "button"; x.className = "sys-lien"; x.textContent = "Annuler"; x.dataset.annuler = f.id;
        x.setAttribute("aria-label", "Annuler : " + f.texte);
        b.appendChild(x);
      }
      z.appendChild(b);
    });
  }
  async function charger() {
    try { afficher(await appel("GET")); } catch (e) { el("sub").textContent = "illisible"; message(e.message, "err"); }
  }
  el("liste").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-annuler]");
    if (!b) return;
    b.disabled = true;
    try {
      const d = await appel("POST", "/" + b.dataset.annuler + "/annuler");
      await charger();
      message("Annulé : " + d.texte, "ok");
      document.dispatchEvent(new CustomEvent("hub:agenda"));
    } catch (e) { b.disabled = false; message(e.message, "err"); }
  });
  el("enregistrer").addEventListener("click", async () => {
    try { afficher(await appel("PUT", "", { avis: el("avis").checked, heure: el("heure").value })); message("Enregistré.", "ok"); }
    catch (e) { message(e.message, "err"); }
  });
  Hub.auChargement("navi", charger);
  // Relue à chaque visite : Navi a pu écrire depuis le chargement.
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "navi" && e.detail.page === "faits") charger(); });
})();
