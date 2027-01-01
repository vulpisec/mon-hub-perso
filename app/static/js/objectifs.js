/* =========================================================
   objectifs.js — événements sportifs, semaines et garde-fou de charge (lot 61), partagé par le hub et le téléphone.
   window.Objectifs :
     afficher(zone)          → compte à rebours, événements à saisir et modifier, semaines (prévu et réalisé).
     charge(zone, reglages)  → garde-fou de charge ; avec ses réglages si « reglages » est vrai.
   API : /api/objectifs et /api/charge. Tout est calculé par le hub (objectifs.py, charge.py).
   Styles : css/objectifs.css. Aucun texte reçu n'est inséré comme du HTML.
   ========================================================= */
(function () {
  "use strict";
  const { el } = window.Ressenti;
  const DEBUT_SEMAINES = 9;                      // 4 passées, celle-ci et 4 à venir ; le reste sur demande
  const jourDe = (j) => new Date(j + "T12:00:00");
  const date = (j, annee) => jourDe(j).toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short", year: annee ? "numeric" : undefined });
  const court = (j) => jourDe(j).toLocaleDateString("fr-FR", { day: "numeric", month: "short" }).replace(/^1 /, "1er ");
  const pl = (n, mot) => n + " " + mot + (n > 1 ? "s" : "");
  const duree = (m) => m < 60 ? m + " min" : Math.floor(m / 60) + " h" + (m % 60 ? " " + String(m % 60).padStart(2, "0") : "");
  const dates = (e) => (e.jour_fin ? "du " + date(e.jour) + " au " + date(e.jour_fin, true) : date(e.jour, true));

  async function appel(url, methode, corps) {
    let r;
    try { r = await fetch(url, methode && { method: methode, headers: { "Content-Type": "application/json" }, body: corps === undefined ? undefined : JSON.stringify(corps) }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }
  function bouton(texte, cls, faire) { const b = el("button", cls, texte); b.type = "button"; b.addEventListener("click", faire); return b; }

  // ------------------------------------------------------------------ Événements
  function rebours(e) {
    if (e.etat === "en_cours") return ["En cours", "jour " + (1 - e.jours)];
    if (e.jours === 1) return ["Demain", ""];
    const s = Math.floor(e.jours / 7), j = e.jours % 7;
    return [pl(e.jours, "jour"), s ? pl(s, "semaine") + (j ? " et " + pl(j, "jour") : "") : ""];
  }

  function formulaire(e, d, fini, fermer) {
    const f = el("form", "ob-form"), champs = {};
    const champ = (cle, titre, type, attrs) => {
      const l = el("label", type === "checkbox" ? "ob-coche" : null, type === "checkbox" ? null : titre);
      const i = el(type === "select" ? "select" : "input", "ob-champ");
      if (type === "select") Object.keys(d.types).forEach((k) => { const o = el("option", null, d.types[k]); o.value = k; i.appendChild(o); });
      else i.type = type;
      Object.assign(i, attrs || {});
      if (type === "checkbox") { i.className = ""; i.checked = !!e[cle]; } else i.value = e[cle] || (type === "select" ? "competition" : "");
      l.appendChild(i);
      if (type === "checkbox") l.appendChild(el("span", null, titre));
      champs[cle] = i; f.appendChild(l);
    };
    champ("nom", "Nom", "text", { maxLength: 120, required: true });
    champ("type", "Type", "select");
    champ("jour", "Date", "date", { required: true });
    champ("jour_fin", "Jusqu'au (si plusieurs jours)", "date");
    champ("prepa_debut", "Début de la préparation (facultatif)", "date");
    champ("lieu", "Lieu (facultatif)", "text", { maxLength: 120 });
    champ("details", "Détails (distance, dénivelé…)", "text", { maxLength: 300 });
    champ("principal", "Objectif principal : affiché en grand, les semaines comptent jusqu'à lui", "checkbox");
    const msg = el("p", "ob-msg"), bas = el("div", "ob-actions"), envoi = el("button", "ob-btn", e.id ? "Enregistrer" : "Ajouter");
    msg.setAttribute("role", "alert");
    envoi.type = "submit";
    bas.appendChild(envoi);
    bas.appendChild(bouton("Annuler", "ob-lien", fermer));
    if (e.id) bas.appendChild(bouton("Supprimer", "ob-lien danger", async (ev) => {
      ev.target.disabled = true;
      try { await appel("/api/objectifs/" + e.id, "DELETE"); fini("« " + e.nom + " » supprimé. Tu peux le reprendre dans la corbeille pendant 30 jours."); }
      catch (x) { msg.textContent = x.message; ev.target.disabled = false; }
    }));
    f.appendChild(msg); f.appendChild(bas);
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const corps = {};
      Object.keys(champs).forEach((k) => { corps[k] = champs[k].type === "checkbox" ? champs[k].checked : champs[k].value; });
      envoi.disabled = true;
      try { await appel("/api/objectifs" + (e.id ? "/" + e.id : ""), e.id ? "PATCH" : "POST", corps); fini(e.id ? "Événement modifié." : "Événement ajouté."); }
      catch (x) { msg.textContent = x.message; envoi.disabled = false; }
    });
    return f;
  }

  function evenement(e, d, recharger) {
    const c = el("div", "ob-ev" + (e.principal && e.etat !== "passe" ? " principal" : "")), t = el("div", "ob-ev-txt"), r = el("div", "ob-rebours");
    if (e.etat === "passe") r.appendChild(el("b", null, "Passé"));
    else { const x = rebours(e); r.appendChild(el("b", null, x[0])); if (x[1]) r.appendChild(el("span", null, x[1])); }
    t.appendChild(el("b", null, e.nom));
    t.appendChild(el("span", null, [d.types[e.type], dates(e), e.lieu].filter(Boolean).join(" · ")));
    if (e.details) t.appendChild(el("span", null, e.details));
    if (e.preparation) {
      const p = el("div", "ob-prepa"), b = el("i");
      b.style.width = e.preparation.pct + "%";
      p.appendChild(b); t.appendChild(p);
      t.appendChild(el("span", null, "Préparation : semaine " + e.preparation.semaine + " sur " + e.preparation.semaines));
    }
    c.appendChild(r); c.appendChild(t);
    const m = bouton("Modifier", "ob-lien", () => { const f = formulaire(e, d, recharger, () => f.replaceWith(c)); c.replaceWith(f); f.querySelector("input").focus(); });
    m.setAttribute("aria-label", "Modifier « " + e.nom + " »");
    c.appendChild(m);
    return c;
  }

  // ------------------------------------------------------------------ Semaines
  function semaine(s, d, maxi, recharger) {
    const g = el("div", "ob-sem" + (s.en_cours ? " cette" : "")), tete = el("div", "ob-sem-tete");
    tete.appendChild(el("b", null, s.en_cours ? "Cette semaine" : "Du " + court(s.lundi)));
    if (s.avant != null) tete.appendChild(el("span", null, s.avant ? "S-" + s.avant : "Jour J"));
    const choix = el("select", "ob-type" + (s.type ? " t-" + s.type : ""));
    choix.setAttribute("aria-label", "Type de la semaine du " + court(s.lundi));
    const auto = el("option", null, s.type_note ? d.types_semaine[s.type_note] + " (note)" : "Type…"); auto.value = "";
    choix.appendChild(auto);
    Object.keys(d.types_semaine).forEach((k) => { const o = el("option", null, d.types_semaine[k]); o.value = k; choix.appendChild(o); });
    choix.value = s.type_choisi || "";
    choix.addEventListener("change", async () => {
      choix.disabled = true;
      try { await appel("/api/objectifs/semaines/" + s.lundi, "PUT", { type: choix.value }); recharger(""); }
      catch (x) { choix.value = s.type_choisi || ""; choix.disabled = false; recharger.message(x.message, true); }
    });
    tete.appendChild(choix);
    g.appendChild(tete);
    s.evenements.forEach((id) => { const e = d.evenements.find((x) => x.id === id); if (e) g.appendChild(el("div", "ob-sem-ev", "⚑ " + e.nom)); });
    const barre = (cls, minutes, texte) => {
      const l = el("div", "ob-barre " + cls), piste = el("span", "ob-piste"), b = el("i");
      b.style.width = (minutes / maxi * 100).toFixed(1) + "%";
      piste.appendChild(b); l.appendChild(piste); l.appendChild(el("span", "ob-val", texte));
      g.appendChild(l);
    };
    const p = s.prevu, f = s.fait;
    if (p && p.seances) barre("prevu", p.minutes, "Prévu : " + (p.minutes ? duree(p.minutes) + ", " : "") + pl(p.seances, "séance") + (p.sans_duree ? " (" + p.sans_duree + " sans durée)" : ""));
    else g.appendChild(el("div", "ob-vide", p ? "Aucune natation, course ou vélo au plan." : "Pas de plan lu pour cette semaine."));
    if (f && (f.seances || (p && p.seances) || f.charge)) barre("fait", f.minutes, (s.en_cours ? "Fait pour l'instant : " : "Fait : ") + (f.minutes ? duree(f.minutes) + ", " : "") + pl(f.seances, "séance") + (f.charge ? " · charge " + f.charge : ""));
    if (p && p.autres) g.appendChild(el("div", "ob-vide", "Calisthénie et escalade : " + (f ? p.autres_cochees + " cochée" + (p.autres_cochees > 1 ? "s" : "") + " sur " + p.autres : p.autres + " prévue" + (p.autres > 1 ? "s" : ""))));
    return g;
  }

  async function afficher(zone, info) {
    const tour = (zone.obTour = (zone.obTour || 0) + 1);
    let d;
    try { d = await appel("/api/objectifs"); }
    catch (e) { if (tour === zone.obTour && !zone.querySelector(".ob-form")) { zone.textContent = ""; zone.appendChild(el("p", "ob-msg", e.message)); } return; }
    // Seule la dernière lecture s'affiche, et jamais par-dessus une saisie en cours (sauf si elle vient de finir).
    if (tour !== zone.obTour || (info === undefined && zone.querySelector(".ob-form"))) return;
    zone.textContent = "";
    const msg = el("p", "ob-info", info || "");
    msg.setAttribute("role", "status");
    const recharger = (t) => afficher(zone, t || "");
    recharger.message = (t, err) => { msg.textContent = t; msg.classList.toggle("err", !!err); };

    zone.appendChild(el("div", "ob-titre", "Mes événements"));
    zone.appendChild(msg);
    const avenir = d.evenements.filter((e) => e.etat !== "passe"), passes = d.evenements.filter((e) => e.etat === "passe").reverse();
    if (!avenir.length) zone.appendChild(el("p", "ob-aide", "Aucun événement à venir. Ajoute une compétition, un test ou un voyage : le hub compte les jours et les semaines."));
    avenir.sort((a, b) => (b.principal - a.principal) || a.jour.localeCompare(b.jour)).forEach((e) => zone.appendChild(evenement(e, d, recharger)));
    const plus = bouton("Ajouter un événement", "ob-btn", () => { const f = formulaire({}, d, recharger, () => f.replaceWith(plus)); plus.replaceWith(f); f.querySelector("input").focus(); });
    zone.appendChild(plus);

    if (d.suggestions.length) {
      zone.appendChild(el("div", "ob-sous", "Échéances écrites dans ta note"));
      d.suggestions.forEach((s) => {
        const l = el("div", "ob-ev"), t = el("div", "ob-ev-txt");
        t.appendChild(el("b", null, s.nom)); t.appendChild(el("span", null, dates(s) + (s.details ? " · " + s.details : "")));
        l.appendChild(t);
        const b = bouton("Ajouter", "ob-lien", async () => { b.disabled = true; try { await appel("/api/objectifs", "POST", s); recharger("« " + s.nom + " » ajouté."); } catch (x) { b.disabled = false; recharger.message(x.message, true); } });
        b.setAttribute("aria-label", "Ajouter « " + s.nom + " »");
        l.appendChild(b); zone.appendChild(l);
      });
    }
    if (passes.length) {
      const x = el("details", "ob-passes");
      x.appendChild(el("summary", null, "Événements passés (" + passes.length + ")"));
      passes.forEach((e) => x.appendChild(evenement(e, d, recharger)));
      zone.appendChild(x);
    }

    zone.appendChild(el("div", "ob-titre", "Mes semaines"));
    if (d.suspendu) zone.appendChild(el("p", "ob-aide", "Le sport est suspendu : le plan ci-dessous est celui de ta note, rien n'est proposé ni rappelé."));
    const maxi = Math.max(60, ...d.semaines.map((s) => Math.max(s.prevu ? s.prevu.minutes : 0, s.fait ? s.fait.minutes : 0)));
    const lignes = d.semaines.map((s) => semaine(s, d, maxi, recharger));
    lignes.forEach((l, i) => { if (i >= DEBUT_SEMAINES && !zone.dataset.tout) l.hidden = true; zone.appendChild(l); });
    if (lignes.length > DEBUT_SEMAINES && !zone.dataset.tout) {
      const b = bouton("Voir les " + pl(lignes.length - DEBUT_SEMAINES, "semaine") + " suivantes", "ob-btn", () => { zone.dataset.tout = "1"; lignes.forEach((l) => { l.hidden = false; }); b.remove(); });
      if (lignes.length - DEBUT_SEMAINES === 1) b.textContent = "Voir la semaine suivante";
      zone.appendChild(b);
    }
    zone.appendChild(el("p", "ob-aide", "Natation, course et vélo, hors trajets. " + (d.note ? "Prévu : ta note " + d.note + ", telle qu'elle est aujourd'hui. " : "Note Sport/calendrier.md absente du coffre : pas de prévu. ") +
      "Fait : tes séances enregistrées. La charge compte aussi les trajets. Le type que tu choisis passe avant celui de ta note ; il ne change aucune séance."));
  }

  // ------------------------------------------------------------------ Garde-fou de charge
  const REGLES = [["hausse_pct", "Prévenir dès (%)"], ["hausse_ressenti_pct", "Dès (%) quand ton ressenti est mauvais"]];
  async function charge(zone, reglages, info) {
    const tour = (zone.cgTour = (zone.cgTour || 0) + 1);
    let d;
    try { d = await appel("/api/charge"); }
    catch (e) { if (tour === zone.cgTour) { zone.textContent = ""; zone.appendChild(el("p", "ob-msg", e.message)); } return; }
    if (tour !== zone.cgTour) return;
    const ouvert = !!zone.querySelector("details[open]");
    zone.textContent = "";
    zone.appendChild(el("div", "ob-titre", "Garde-fou de charge"));
    const lues = d.comparaisons.filter((c) => !c.manque);
    zone.appendChild(el("p", "ob-etat" + (d.alerte ? " haut" : lues.length ? " bon" : ""), d.alerte ? "⚠ " + d.titre + "." : lues.length ? "✓ Ta charge ne monte pas trop vite." : "Pas encore assez de recul pour comparer."));
    const t = { hub: "Charge (cœur)", ressentie: "Charge ressentie" };
    d.comparaisons.forEach((c) => {
      const l = el("div", "cg-ligne");
      l.appendChild(el("b", null, t[c.cle]));
      l.appendChild(el("span", null, c.manque ? c.manque.charAt(0).toUpperCase() + c.manque.slice(1) + "." : c.recent + " sur 7 jours, contre " + c.moyenne + " par semaine d'habitude"));
      if (!c.manque) l.appendChild(el("em", c.depasse ? "haut" : null, (c.pct > 0 ? "+" : "") + c.pct + " %"));
      zone.appendChild(l);
    });
    // Dans le hub, la carte Ressenti juste au-dessus donne déjà ces repères.
    if (!reglages) d.signes.forEach((s) => zone.appendChild(el("p", "cg-signe", "⚠ " + s.charAt(0).toUpperCase() + s.slice(1) + ".")));
    zone.appendChild(el("p", "ob-aide", "Alerte à partir de +" + d.seuil + " %" + (d.abaisse ? ", seuil abaissé à cause de ton ressenti" : "") + ". L'habitude est la moyenne des 4 semaines d'avant. " +
      "Le garde-fou prévient, il ne change pas ton plan." + (d.muette ? " Pas de notification en ce moment : sport suspendu ou Navi en pause." : "")));
    if (!reglages) return;
    const r = el("details", "ob-reglages"), g = el("div", "ob-form"), msg = el("p", "ob-info", info || ""), champs = {};
    r.open = ouvert;
    r.appendChild(el("summary", null, "Réglages"));
    const coche = el("label", "ob-coche"), c = el("input"); c.type = "checkbox"; c.checked = d.reglages.alerte;
    coche.appendChild(c); coche.appendChild(el("span", null, "Me prévenir sur le téléphone, une fois par semaine au plus"));
    g.appendChild(coche);
    REGLES.forEach((x) => { const l = el("label", null, x[1]), i = el("input", "ob-champ"); i.type = "number"; i.step = "1"; i.value = d.reglages[x[0]]; i.min = d.bornes[x[0]][0]; i.max = d.bornes[x[0]][1]; champs[x[0]] = i; l.appendChild(i); g.appendChild(l); });
    msg.setAttribute("role", "status");
    const bas = el("div", "ob-actions");
    bas.appendChild(bouton("Enregistrer", "ob-btn", async (ev) => {
      const corps = { alerte: c.checked };
      REGLES.forEach((x) => { corps[x[0]] = champs[x[0]].value === "" ? null : Number(champs[x[0]].value); });
      ev.target.disabled = true;
      try { await appel("/api/charge/reglages", "PUT", corps); charge(zone, true, "Réglages enregistrés."); }
      catch (x) { msg.textContent = x.message; msg.classList.add("err"); ev.target.disabled = false; }
    }));
    g.appendChild(msg); g.appendChild(bas); r.appendChild(g); zone.appendChild(r);
  }

  window.Objectifs = { afficher, charge };
  // Hub complet : relus à chaque visite de la page (une séance a pu arriver, une note changer).
  document.addEventListener("hub:page", (e) => {
    if (!e.detail || e.detail.cat !== "sante") return;
    if (e.detail.page === "objectifs") afficher(document.getElementById("ob-zone"));
    if (e.detail.page === "ressenti") charge(document.getElementById("cg-zone"), true);
  });
})();
