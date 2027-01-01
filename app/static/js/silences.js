/* =========================================================
   SILENCE DES NOTIFICATIONS DE L'AGENDA (lot 32) — /api/agenda/silences (silences.py)
   Par calendrier : jours où les rappels partent, silence pendant les congés.
   Périodes de silence (un calendrier ou tous). Les événements restent affichés :
   seuls les rappels sur le téléphone sont coupés.
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const JOURS = ["L", "M", "M", "J", "V", "S", "D"];
  const NOMS_JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("ags-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function dateFr(iso) { return new Date(iso + "T00:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }); }
  function couleurSure(c) { return /^#[0-9a-fA-F]{6}$/.test(c || "") ? c : "#9D8CFF"; }

  let etat = { calendriers: [], periodes: [] };

  async function appel(url, methode, corps) {
    const r = await fetch(url, { method: methode || "GET", headers: corps ? { "Content-Type": "application/json" } : {}, body: corps ? JSON.stringify(corps) : undefined });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "échec");
    if (d.calendriers) { etat = d; rendre(); }
    return d;
  }

  async function charger() {
    try { await appel("/api/agenda/silences"); } catch (e) { message("Impossible de lire le silence des notifications.", "err"); }
  }

  function rendre() {
    const coupes = etat.calendriers.filter((c) => c.rappels && c.aujourd_hui);
    $("ags-resume").textContent = coupes.length ? "· aujourd'hui : " + coupes.map((c) => c.nom).join(", ") + " en silence" : "";
    $("ags-cals").innerHTML = etat.calendriers.map((c) => {
      const jours = JOURS.map((j, i) => '<button type="button" data-jour="' + (i + 1) + '" class="' + (c.rappels_jours.indexOf(i + 1) >= 0 ? "on" : "") +
        '" title="Rappels le ' + NOMS_JOURS[i] + '" aria-pressed="' + (c.rappels_jours.indexOf(i + 1) >= 0) + '">' + j + "</button>").join("");
      const statut = !c.rappels ? "rappels coupés (Gérer les calendriers)" : c.aujourd_hui ? "silence aujourd'hui : " + c.aujourd_hui : "rappels actifs aujourd'hui";
      return '<div class="ags-ligne" data-cal="' + Number(c.id) + '">' +
        '<span class="nom"><span class="pastille" style="background:' + couleurSure(c.couleur) + '"></span>' + esc(c.nom) + "</span>" +
        '<span class="ags-jours" role="group" aria-label="Jours des rappels de ' + esc(c.nom) + '">' + jours + "</span>" +
        '<label class="inv-check" title="Pas de rappels les jours couverts par un événement « Congés », « Absence », « RTT » ou « Vacances » de ce calendrier">' +
        '<input type="checkbox" data-conges' + (c.rappels_conges ? " checked" : "") + ">Silence pendant mes congés</label>" +
        '<span class="ags-etat' + (c.aujourd_hui || !c.rappels ? " coupe" : "") + '">' + esc(statut) + "</span></div>";
    }).join("");
    $("ags-cals").querySelectorAll("[data-cal]").forEach((l) => {
      const id = Number(l.getAttribute("data-cal"));
      const c = etat.calendriers.find((x) => x.id === id);
      l.querySelectorAll("[data-jour]").forEach((b) => b.addEventListener("click", () => {
        const j = Number(b.getAttribute("data-jour"));
        const set = new Set(c.rappels_jours);
        if (set.has(j)) set.delete(j); else set.add(j);
        modifier(id, { rappels_jours: [...set] });
      }));
      l.querySelector("[data-conges]").addEventListener("change", (e) => modifier(id, { rappels_conges: e.target.checked }));
    });

    const sel = $("ags-cal"), avant = sel.value;
    sel.innerHTML = '<option value="">Tous les calendriers</option>' + etat.calendriers.map((c) =>
      '<option value="' + Number(c.id) + '">' + esc(c.nom) + "</option>").join("");
    sel.value = avant;

    $("ags-periodes").innerHTML = etat.periodes.length ? etat.periodes.map((p) =>
      '<div class="ags-ligne"><span class="nom">' + esc(p.calendrier) + '</span><span class="ags-etat">du ' + dateFr(p.debut) + " au " + dateFr(p.fin) +
      (p.motif ? " · " + esc(p.motif) : "") + '</span><button type="button" class="icon-btn danger" data-suppr="' + Number(p.id) +
      '" title="Supprimer cette période (corbeille)" aria-label="Supprimer cette période" style="margin-left:auto">✕</button></div>').join("")
      : '<div class="ags-etat">Aucune période à venir.</div>';
    $("ags-periodes").querySelectorAll("[data-suppr]").forEach((b) => b.addEventListener("click", async () => {
      try { await appel("/api/agenda/silences/periodes/" + b.getAttribute("data-suppr"), "DELETE"); message("Période supprimée (récupérable 30 jours dans la corbeille).", "ok"); }
      catch (e) { message(e.message, "err"); }
    }));
  }

  async function modifier(id, champs) {
    try { await appel("/api/agenda/silences/calendriers/" + id, "PATCH", champs); message("Enregistré.", "ok"); }
    catch (e) { message(e.message, "err"); }
  }

  async function ajouter() {
    const debut = $("ags-debut").value, fin = $("ags-fin").value || debut;
    if (!debut) { message("Choisis la date de début.", "err"); $("ags-debut").focus(); return; }
    try {
      await appel("/api/agenda/silences/periodes", "POST", { debut: debut, fin: fin, motif: $("ags-motif").value,
        calendrier_id: $("ags-cal").value ? Number($("ags-cal").value) : null });
      $("ags-debut").value = ""; $("ags-fin").value = ""; $("ags-motif").value = "";
      message("Période de silence ajoutée.", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  $("ags-ajouter").addEventListener("click", ajouter);
  document.addEventListener("hub:page", (e) => { if (e.detail.page === "silence") charger(); });
  // Les calendriers peuvent changer dans « Gérer les calendriers » : relecture à chaque visite de la page.
  Hub.auChargement("agenda", charger);
})();
