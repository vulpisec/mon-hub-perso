/* =========================================================
   MODULE AGENDA — calendrier + événements (/api/agenda)
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  const MOIS = ["janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre"];

  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  // Dans un attribut HTML : les guillemets aussi (titres venant d'un calendrier externe).
  function escA(s) { return esc(s).replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("ag-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }

  const REC_LABEL = {
    quotidien: "chaque jour", hebdomadaire: "chaque semaine",
    mensuel: "chaque mois", annuel: "chaque année",
  };

  // Date du jour en heure LOCALE (toISOString partirait en UTC et pourrait décaler d'un jour).
  function isoLocal(d) {
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }
  const ISO_AUJ = isoLocal(new Date());
  const moisCle = () => etat.annee + "-" + String(etat.mois).padStart(2, "0");

  const etat = { annee: new Date().getFullYear(), mois: new Date().getMonth() + 1, sel: null, evMois: [] };

  // ---- Calendriers (couleurs) ----
  let calendriers = [];
  const CLE_MASQUES = "hub-agenda-masques";
  let masques = new Set();
  try { masques = new Set(JSON.parse(localStorage.getItem(CLE_MASQUES) || "[]")); } catch (e) { masques = new Set(); }
  function memoriserMasques() { try { localStorage.setItem(CLE_MASQUES, JSON.stringify([...masques])); } catch (e) { /* navigation privée */ } }
  const visible = (ev) => !masques.has(String(ev.calendrier_id));
  const couleurSure = (c) => (/^#[0-9a-fA-F]{6}$/.test(c || "") ? c : "#9D8CFF");

  // Texte de la période d'un événement multi-jours : « du 3 au 9 août · jour 2/7 »
  function periodeTxt(ev) {
    const opts = { day: "numeric", month: "short" };
    const d1 = new Date(ev.debut + "T00:00:00").toLocaleDateString("fr-FR", opts);
    const d2 = new Date(ev.fin + "T00:00:00").toLocaleDateString("fr-FR", opts);
    let t = "du " + d1 + " au " + d2;
    if (ev.jour_index) t += " · jour " + ev.jour_index + "/" + ev.jour_total;
    return t;
  }

  // « quand » : 2 lignes (date courte + heure)
  function quand(ev) {
    const d = new Date(ev.jour + "T00:00:00");
    const jourTxt = ev.jour === ISO_AUJ ? "Auj."
      : d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric" }).replace(".", "");
    return jourTxt + "<br>" + (ev.heure ? ev.heure + (ev.heure_fin ? "–" + ev.heure_fin : "") : "—");
  }

  function renderListe(evs, vide) {
    const z = $("ag-list");
    if (!evs.length) {
      z.innerHTML = '<div class="ev-row"><div class="ev-mid" style="color:var(--faint)">' + vide + "</div></div>";
      return;
    }
    const locaux = calendriers.filter((c) => c.type === "local");
    z.innerHTML = evs.map((ev) => {
      const bas = [];
      if (ev.calendrier) bas.push('<span class="ev-cal-nom">' + esc(ev.calendrier) + (ev.externe ? " · lecture seule" : "") + "</span>");
      if (ev.lieu) bas.push(esc(ev.lieu));
      if (ev.recurrence) bas.push('<span class="ev-recur">↻ ' + (REC_LABEL[ev.recurrence] || "récurrent") + "</span>");
      if (ev.jour_total) bas.push('<span class="ev-recur">▬ ' + periodeTxt(ev) + "</span>");
      const choix = (!ev.externe && locaux.length > 1)
        ? '<select class="ev-cal-choix" data-cal-ev="' + ev.id + '" title="Changer de calendrier" aria-label="Calendrier de « ' + escA(ev.titre) + ' »">' +
            locaux.map((c) => '<option value="' + c.id + '"' + (c.id === ev.calendrier_id ? " selected" : "") + ">" + esc(c.nom) + "</option>").join("") +
          "</select>" : "";
      const action = ev.externe ? '<span class="ev-externe" title="Calendrier externe : à modifier dans son application d\'origine">↗</span>'
        : '<button class="icon-btn danger" data-del="' + ev.id + '" data-recur="' + (ev.recurrence ? "1" : "") + '" data-multi="' + (ev.jour_total ? "1" : "") + '" title="Supprimer">✕</button>';
      return '<div class="ev-row" style="--ev-couleur:' + couleurSure(ev.couleur) + '">' +
        '<span class="ev-pastille" aria-hidden="true"></span>' +
        '<div class="when">' + quand(ev) + "</div>" +
        '<div class="ev-mid">' +
          '<div class="what">' + esc(ev.titre) + "</div>" +
          (bas.length ? '<div class="where">' + bas.join(" · ") + "</div>" : "") +
        "</div>" + choix + action +
      "</div>";
    }).join("");
    z.querySelectorAll("[data-cal-ev]").forEach((sel) =>
      sel.addEventListener("change", () => changerCalendrier(sel.getAttribute("data-cal-ev"), sel.value)));
    z.querySelectorAll("[data-del]").forEach((b) =>
      b.addEventListener("click", () => supprimer(b.getAttribute("data-del"),
        b.getAttribute("data-recur") === "1", b.getAttribute("data-multi") === "1")));
  }

  async function chargerProchains() {
    $("ag-titre").textContent = "À venir";
    try {
      const evs = await (await fetch("/api/agenda/prochains?limite=30")).json();
      renderListe(evs.filter(visible).slice(0, 12), "Aucun événement à venir.");
    } catch (e) { message("Impossible de charger les événements.", "err"); }
  }

  function afficherJourSel() {
    const d = new Date(etat.sel + "T00:00:00");
    $("ag-titre").textContent = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    renderListe(etat.evMois.filter((e) => e.jour === etat.sel && visible(e)),
      "Aucun événement ce jour. Ajoute-en un ci-dessous.");
  }

  function renderCal() {
    const nomMois = MOIS[etat.mois - 1];
    $("ag-mois").textContent = nomMois.charAt(0).toUpperCase() + nomMois.slice(1) + " " + etat.annee;
    // Jusqu'a 3 pastilles par jour, une par calendrier, a sa couleur.
    const parJour = {};
    etat.evMois.filter(visible).forEach((e) => {
      const l = parJour[e.jour] = parJour[e.jour] || [];
      const c = couleurSure(e.couleur);
      if (!l.includes(c)) l.push(c);
    });
    const decalage = (new Date(etat.annee, etat.mois - 1, 1).getDay() + 6) % 7; // 0 = lundi
    const nbJours = new Date(etat.annee, etat.mois, 0).getDate();
    const finPrec = new Date(etat.annee, etat.mois - 1, 0).getDate();
    let c = '<div class="wd">L</div><div class="wd">M</div><div class="wd">M</div>' +
            '<div class="wd">J</div><div class="wd">V</div><div class="wd">S</div><div class="wd">D</div>';
    for (let i = decalage - 1; i >= 0; i--) c += '<div class="d muted">' + (finPrec - i) + "</div>";
    for (let n = 1; n <= nbJours; n++) {
      const iso = moisCle() + "-" + String(n).padStart(2, "0");
      let cl = "d clic";
      if (iso === ISO_AUJ) cl += " today";
      if (iso === etat.sel) cl += " sel";
      const cs = parJour[iso] || [];
      const dot = cs.length ? '<span class="evs">' + cs.slice(0, 3).map((c) => '<i style="background:' + c + '"></i>').join("") + "</span>" : "";
      c += '<div class="' + cl + '" data-jour="' + iso + '">' + n + dot + "</div>";
    }
    const reste = (7 - ((decalage + nbJours) % 7)) % 7;
    for (let n = 1; n <= reste; n++) c += '<div class="d muted">' + n + "</div>";
    $("ag-cal").innerHTML = c;
    $("ag-cal").querySelectorAll("[data-jour]").forEach((cell) =>
      cell.addEventListener("click", () => selectionner(cell.getAttribute("data-jour"))));
  }

  function selectionner(iso) {
    etat.sel = iso;
    $("ag-date").value = iso;
    renderCal();
    afficherJourSel();
  }

  // ---- Légende (cliquer = masquer / afficher) et gestion des calendriers ----
  function renderLegende() {
    const z = $("ag-legende");
    z.innerHTML = calendriers.map((c) =>
      '<button type="button" class="ag-chip' + (masques.has(String(c.id)) ? " masque" : "") + '" data-chip="' + c.id + '" style="--ev-couleur:' + couleurSure(c.couleur) + '"' +
        ' title="' + (masques.has(String(c.id)) ? "Afficher" : "Masquer") + " « " + escA(c.nom) + ' »"><i></i>' + esc(c.nom) + "</button>").join("");
    z.querySelectorAll("[data-chip]").forEach((b) => b.addEventListener("click", () => {
      const id = b.getAttribute("data-chip");
      if (masques.has(id)) masques.delete(id); else masques.add(id);
      memoriserMasques(); renderLegende(); renderCal();
      if (etat.sel) afficherJourSel(); else chargerProchains();
    }));
    // Formulaire : calendriers du hub seulement (un calendrier externe est en lecture seule).
    const sel = $("ag-cal-in"), avant = sel.value;
    const locaux = calendriers.filter((c) => c.type === "local");
    sel.innerHTML = locaux.map((c) => '<option value="' + c.id + '">' + esc(c.nom) + "</option>").join("");
    if (avant && locaux.some((c) => String(c.id) === avant)) sel.value = avant;
  }

  function quandSynchro(iso) {
    if (!iso) return "jamais synchronisé";
    const d = new Date(iso);
    return "synchronisé " + d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " à " +
      d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }

  function renderGestion() {
    const z = $("ag-cals");
    z.innerHTML = calendriers.map((c) => {
      const infos = c.type === "ics"
        ? "Externe · " + esc(c.lien || "") + " · " + c.nb_evenements + " occurrence(s) · " + quandSynchro(c.derniere_synchro) +
          (c.derniere_erreur ? '<br><span class="agc-err">⚠ ' + esc(c.derniere_erreur) + "</span>" : "")
        : "Saisi dans le hub · " + c.nb_locaux + " événement(s)";
      return '<div class="agc-ligne" data-cal="' + c.id + '">' +
        '<input type="color" class="ag-couleur" value="' + couleurSure(c.couleur) + '" data-champ="couleur" aria-label="Couleur de « ' + escA(c.nom) + ' »">' +
        '<div class="agc-texte">' +
          '<input class="inv-input agc-nom" value="' + escA(c.nom) + '" data-champ="nom" maxlength="60" aria-label="Nom du calendrier">' +
          '<div class="agc-infos">' + infos + "</div>" +
        "</div>" +
        '<label class="inv-check" title="Rappels sur le téléphone pour ce calendrier"><input type="checkbox" data-champ="rappels"' + (c.rappels ? " checked" : "") + ">Rappels</label>" +
        (c.type === "ics" ? '<button type="button" class="sys-lien" data-action="sync">Synchroniser</button>' +
          '<button type="button" class="sys-lien" data-action="lien">Changer le lien</button>' : "") +
        '<button type="button" class="icon-btn danger" data-action="suppr" title="Supprimer ce calendrier">✕</button>' +
      "</div>";
    }).join("");
    z.querySelectorAll("[data-cal]").forEach((l) => {
      const id = l.getAttribute("data-cal");
      l.querySelector('[data-champ="couleur"]').addEventListener("change", (e) => modifierCal(id, { couleur: e.target.value }));
      l.querySelector('[data-champ="nom"]').addEventListener("change", (e) => modifierCal(id, { nom: e.target.value }));
      l.querySelector('[data-champ="rappels"]').addEventListener("change", (e) => modifierCal(id, { rappels: e.target.checked }));
      l.querySelectorAll("[data-action]").forEach((b) => b.addEventListener("click", () => {
        const a = b.getAttribute("data-action");
        if (a === "sync") synchroCal(id, b);
        else if (a === "lien") { const u = prompt("Nouveau lien ICS :"); if (u) modifierCal(id, { url_ics: u.trim() }); }
        else supprimerCal(id);
      }));
    });
  }

  function msgCal(t, type) { const z = $("agc-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }

  async function appelCal(url, methode, corps) {
    const r = await fetch(url, { method: methode, headers: corps ? { "Content-Type": "application/json" } : {}, body: corps ? JSON.stringify(corps) : undefined });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "échec");
    if (d.calendriers) { calendriers = d.calendriers; renderLegende(); renderGestion(); }
    return d;
  }

  async function chargerCalendriers() {
    try { calendriers = await (await fetch("/api/agenda/calendriers")).json(); } catch (e) { calendriers = []; }
    renderLegende(); renderGestion();
  }

  async function modifierCal(id, champs) {
    try { await appelCal("/api/agenda/calendriers/" + id, "PATCH", champs); msgCal("Calendrier mis à jour.", "ok"); await chargerMois(); }
    catch (e) { msgCal(e.message, "err"); renderGestion(); }
  }

  async function synchroCal(id, bouton) {
    bouton.textContent = "Synchronisation…";
    try { const d = await appelCal("/api/agenda/calendriers/" + id + "/synchroniser", "POST"); msgCal(d.message, "ok"); await chargerMois(); }
    catch (e) { msgCal(e.message, "err"); renderGestion(); }
  }

  async function supprimerCal(id) {
    const c = calendriers.find((x) => String(x.id) === String(id));
    if (!c || !confirm("Supprimer le calendrier « " + c.nom + " » ?" + (c.type === "ics" ? " Ses occurrences disparaîtront du hub (le calendrier d'origine n'est pas touché)." : "") + " (Récupérable 30 jours dans la corbeille.)")) return;
    try { await appelCal("/api/agenda/calendriers/" + id, "DELETE"); masques.delete(String(id)); memoriserMasques(); msgCal("Calendrier supprimé (corbeille).", "ok"); await chargerMois(); }
    catch (e) { msgCal(e.message, "err"); }
  }

  async function ajouterCal() {
    const nom = $("agc-nom").value.trim();
    if (!nom) { msgCal("Donne un nom au calendrier.", "err"); $("agc-nom").focus(); return; }
    const type = $("agc-type").value;
    const corps = { nom: nom, couleur: $("agc-couleur").value, type: type };
    if (type === "ics") {
      corps.url_ics = $("agc-url").value.trim();
      if (!corps.url_ics) { msgCal("Colle le lien ICS du calendrier.", "err"); $("agc-url").focus(); return; }
      msgCal("Ajout et première synchronisation…");
    }
    try {
      const d = await appelCal("/api/agenda/calendriers", "POST", corps);
      $("agc-nom").value = ""; $("agc-url").value = "";
      msgCal("« " + nom + " » ajouté." + (d.synchro ? " " + d.synchro : ""), "ok");
      await chargerMois();
    } catch (e) { msgCal(e.message, "err"); }
  }

  async function changerCalendrier(id, calId) {
    try {
      const r = await fetch("/api/agenda/" + id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ calendrier_id: +calId }) });
      if (!r.ok) throw new Error();
      await chargerMois(); await chargerCalendriers();
    } catch (e) { message("Impossible de changer le calendrier.", "err"); }
  }

  async function chargerMois() {
    try {
      etat.evMois = await (await fetch("/api/agenda/mois?annee=" + etat.annee + "&mois=" + etat.mois)).json();
    } catch (e) { etat.evMois = []; }
    const n = etat.evMois.length;
    $("ag-sub").textContent = n + (n > 1 ? " événements" : " événement") + " ce mois";
    renderCal();
    if (etat.sel && etat.sel.slice(0, 7) === moisCle()) afficherJourSel();
    else { etat.sel = null; renderCal(); chargerProchains(); }
  }

  function naviguer(delta) {
    etat.mois += delta;
    if (etat.mois < 1) { etat.mois = 12; etat.annee--; }
    if (etat.mois > 12) { etat.mois = 1; etat.annee++; }
    etat.sel = null;
    chargerMois();
  }

  async function ajouter() {
    const titre = $("ag-titre-in").value.trim();
    if (!titre) { message("Donne un titre à l'événement.", "err"); $("ag-titre-in").focus(); return; }
    const jour = $("ag-date").value;
    if (!jour) { message("Choisis une date.", "err"); return; }
    const jourFin = $("ag-date-fin").value || null;
    if (jourFin && jourFin <= jour) {
      message("La date de fin doit être après la date de début.", "err");
      $("ag-date-fin").focus(); return;
    }
    const recur = $("ag-recur").value;
    const payload = {
      titre, jour,
      jour_fin: jourFin,
      heure: $("ag-heure").value || null,
      heure_fin: ($("ag-heure").value && $("ag-heure-fin").value) || null,
      lieu: $("ag-lieu").value.trim(),
      recurrence: recur === "aucune" ? null : recur,
      recurrence_fin: (recur !== "aucune" && $("ag-recur-fin").value) ? $("ag-recur-fin").value : null,
      calendrier_id: $("ag-cal-in").value ? +$("ag-cal-in").value : null,
    };
    try {
      const rep = await fetch("/api/agenda", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      if (!rep.ok) throw new Error();
      $("ag-titre-in").value = ""; $("ag-heure").value = ""; $("ag-heure-fin").value = ""; $("ag-lieu").value = "";
      $("ag-date-fin").value = ""; $("ag-recur").disabled = false;
      $("ag-recur").value = "aucune"; $("ag-recur-fin").value = ""; $("ag-recur-fin").style.display = "none";
      $("ag-date-fin").disabled = false;
      // On se place sur le mois de l'événement et on sélectionne son jour.
      etat.annee = parseInt(jour.slice(0, 4), 10);
      etat.mois = parseInt(jour.slice(5, 7), 10);
      etat.sel = jour;
      await chargerMois();
      message("« " + titre + " » ajouté.", "ok");
    } catch (e) { message("Échec de l'ajout.", "err"); }
  }

  async function supprimer(id, recurrent, multi) {
    const txt = recurrent
      ? "Cet événement est récurrent : le supprimer effacera TOUTE la série. Continuer ?"
      : (multi
        ? "Cet événement s'étend sur plusieurs jours : le supprimer l'effacera sur TOUTE la période. Continuer ?"
        : "Supprimer cet événement ?");
    if (!confirm(txt)) return;
    try {
      const rep = await fetch("/api/agenda/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      await chargerMois();
      message(recurrent ? "Série supprimée." : "Événement supprimé.", "ok");
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  $("ag-prev").addEventListener("click", () => naviguer(-1));
  $("ag-next").addEventListener("click", () => naviguer(1));
  $("ag-add").addEventListener("click", ajouter);
  $("ag-titre-in").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouter(); });
  $("ag-lieu").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouter(); });
  // La date de fin n'a de sens que pour une récurrence : on l'affiche au besoin.
  // Multi-jours et récurrence sont exclusifs : choisir l'un désactive l'autre.
  $("ag-recur").addEventListener("change", () => {
    const actif = $("ag-recur").value !== "aucune";
    $("ag-recur-fin").style.display = actif ? "" : "none";
    if (!actif) $("ag-recur-fin").value = "";
    $("ag-date-fin").disabled = actif;
    if (actif) $("ag-date-fin").value = "";
  });
  $("ag-date-fin").addEventListener("change", () => {
    const multi = !!$("ag-date-fin").value;
    $("ag-recur").disabled = multi;
    if (multi) {
      $("ag-recur").value = "aucune";
      $("ag-recur-fin").value = "";
      $("ag-recur-fin").style.display = "none";
    }
  });

  $("agc-ajouter").addEventListener("click", ajouterCal);
  $("agc-type").addEventListener("change", () => {
    const ics = $("agc-type").value === "ics";
    $("agc-url").hidden = !ics; $("agc-aide").hidden = !ics;
  });

  $("ag-date").value = ISO_AUJ;
  // Lot 42 : la page « Semaine » (semaine.js) ouvre un jour ici ; un ajout fait ailleurs relit le mois.
  window.HubAgenda = { voirJour: async function (iso) {
    etat.annee = +iso.slice(0, 4); etat.mois = +iso.slice(5, 7);
    await chargerMois();
    selectionner(iso);
  } };
  let charge = false;
  document.addEventListener("hub:agenda", () => { if (charge) chargerMois(); });
  Hub.auChargement("agenda", async function () { charge = true; await chargerCalendriers(); await chargerMois(); });
})();
