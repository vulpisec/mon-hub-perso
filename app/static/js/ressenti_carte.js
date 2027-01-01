/* ressenti_carte.js — carte « Ressenti » du hub (Santé & Sport, page Ressenti), lot 60.
   API : /api/ressenti. Les repères et les moyennes sont calculés par le hub (ressenti.py). */
(function () {
  "use strict";
  const carte = document.getElementById("rs-card");
  if (!carte) return;
  const { el, aNoter } = window.Ressenti;
  const $ = (id) => document.getElementById(id);
  const NOMBRES = [["delai_min", "Question après (min)"], ["ecart_pct", "Écart signalé dès (%)"], ["effort_facile_max", "Séance facile : effort max"],
    ["forme_basse", "Forme basse jusqu'à"], ["suite", "Séances de suite"]];
  carte.innerHTML =
    '<div class="card-head"><div class="tag" style="background:color-mix(in srgb,var(--sport) 15%,transparent);color:var(--sport)">◐</div><h3>Ressenti</h3><span class="sub" id="rs-sub">…</span></div>' +
    '<div class="rs-a-noter" id="rs-a-noter" hidden></div>' +
    '<div class="rs-partie">Ce que tes notes montrent</div><div id="rs-signaux"></div>' +
    '<div class="rs-partie">Charge ressentie par semaine</div><div id="rs-semaines"></div>' +
    '<p class="sys-aide rs-aide">Charge ressentie : effort × minutes. Elle reste à part de la charge calculée avec ta fréquence cardiaque et ne change ni ta forme, ni ton plan.</p>' +
    '<details class="rs-reglages"><summary>Réglages</summary>' +
      '<label class="inv-check"><input type="checkbox" id="rs-notification"> Me poser la question sur le téléphone après une séance (jamais pour un trajet)</label>' +
      '<div class="rs-grille">' + NOMBRES.map((n) => '<label>' + n[1] + '<input class="inv-input" type="number" step="1" id="rs-' + n[0] + '"></label>').join("") + "</div>" +
      '<button type="button" class="inv-add" id="rs-enregistrer" style="background:var(--sport)">Enregistrer</button></details>' +
    '<div class="doc-msg" id="rs-msg" role="status"></div>';

  function message(t, genre) { $("rs-msg").textContent = t || ""; $("rs-msg").className = "doc-msg" + (genre ? " " + genre : ""); }
  function regles(r) {
    $("rs-notification").checked = r.notification;
    NOMBRES.forEach((n) => { $("rs-" + n[0]).value = r[n[0]]; });
  }
  const un = (v) => v == null ? "—" : v.toLocaleString("fr-FR");
  function semaines(l) {
    const z = $("rs-semaines"), maxi = Math.max(1, ...l.map((s) => s.charge_ressentie));
    z.textContent = "";
    if (!l.length) { z.appendChild(el("p", "sys-aide", "Aucune séance notée pour l'instant.")); return; }
    l.forEach((s, i) => {
      const d = new Date(s.lundi + "T12:00:00"), g = el("div", "rs-semaine");
      g.appendChild(el("span", "rs-date", i === 0 && d > Date.now() - 7 * 86400000 ? "Cette semaine" : "Du " + d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" })));
      const piste = el("span", "rs-piste"), b = el("i");
      b.style.width = (s.charge_ressentie / maxi * 100).toFixed(1) + "%";
      piste.appendChild(b); g.appendChild(piste);
      g.appendChild(el("b", null, un(s.charge_ressentie)));
      g.appendChild(el("small", null, s.notees + " séance" + (s.notees > 1 ? "s" : "") + " notée" + (s.notees > 1 ? "s" : "") + " sur " + s.seances +
        " · effort moyen " + un(s.effort) + " · forme moyenne " + un(s.forme)));
      z.appendChild(g);
    });
  }
  async function charger(tout) {
    let d;
    try {
      const r = await fetch("/api/ressenti");
      d = await r.json();
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    } catch (e) { $("rs-sub").textContent = "illisible"; message(e.message, "err"); return; }
    const n = d.a_noter.length;
    $("rs-sub").textContent = n ? n + " séance" + (n > 1 ? "s" : "") + " à noter" : "à jour";
    const z = $("rs-signaux");
    z.textContent = "";
    if (!d.signaux.length) z.appendChild(el("p", "sys-aide", "Rien de particulier ces 7 derniers jours. La comparaison à tes habitudes commence après 4 séances notées dans un même sport."));
    d.signaux.forEach((s) => z.appendChild(el("p", "rs-signal" + (s.bon ? " bon" : ""), (s.bon ? "✓ " : "⚠ ") + s.fr.charAt(0).toUpperCase() + s.fr.slice(1) + ".")));
    semaines(d.semaines);
    if (tout) {
      regles(d.reglages);
      NOMBRES.forEach((x) => { $("rs-" + x[0]).min = d.bornes[x[0]][0]; $("rs-" + x[0]).max = d.bornes[x[0]][1]; });
      aNoter($("rs-a-noter"), () => charger(false));
    }
  }
  $("rs-enregistrer").addEventListener("click", async () => {
    const b = $("rs-enregistrer"), corps = { notification: $("rs-notification").checked };
    NOMBRES.forEach((n) => { const v = $("rs-" + n[0]).value; corps[n[0]] = v === "" ? null : Number(v); });
    b.disabled = true;
    try {
      const r = await fetch("/api/ressenti/reglages", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
      regles(d.reglages);
      message("Réglages enregistrés.", "ok");
      charger(false);
    } catch (e) { message(e.message, "err"); }
    b.disabled = false;
  });
  // La page est relue à chaque visite : une séance a pu arriver ou être notée sur le téléphone.
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "sante" && e.detail.page === "ressenti") charger(true); });
})();
