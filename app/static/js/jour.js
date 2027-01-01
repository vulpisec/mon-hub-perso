/* =========================================================
   ACCUEIL « AUJOURD'HUI » (refait au lot 42)
   Chaque bloc de l'accueil est un élément [data-bloc="…"] de la page ; le même bloc peut
   servir ailleurs (courses et repas, à côté du frigo). Tout se lit en parallèle :
     /api/resume/jour (tout l'essentiel), /api/meteo, /api/montre/nuit, /api/nutrition/jour,
     /api/journal, /api/agenda/mois, /api/courses, /api/finance/mois, /api/stock, /api/alertes.
   Un bloc qui ne répond pas n'empêche pas les autres de s'afficher.
   Relu toutes les 5 minutes et au retour sur l'onglet ; hors de l'accueil, seul le résumé
   est relu (nombres du menu et sous-titres des catégories).
   window.HubJour.rafraichir() : à appeler après une action qui change le résumé.
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (!$("jour")) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  const nb = (v) => Math.round(v || 0).toLocaleString("fr-FR");
  const euros = (v) => (v < 0 ? "−" : "") + Math.abs(Math.round(v || 0)).toLocaleString("fr-FR") + " €";
  const ok = (x) => x && typeof x === "object" && !x.erreur;
  const pl = (n, mot) => n + " " + mot + (n > 1 ? "s" : "");
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const majuscule = (t) => t.charAt(0).toUpperCase() + t.slice(1);
  function hm(s) { const m = Math.round((s || 0) / 60); return m < 60 ? m + " min" : Math.floor(m / 60) + " h " + String(m % 60).padStart(2, "0"); }
  const heureDe = (dt) => new Date(dt).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  const couleur = (c) => (/^#[0-9a-fA-F]{6}$/.test(c || "") ? c : "#8A7A67");
  function jourCourt(j) { return new Date(j + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "short", day: "numeric" }).replace(".", ""); }
  function quandJour(j) {
    const auj = new Date();
    if (j === iso(auj)) return "Aujourd'hui";
    if (j === iso(new Date(auj.getFullYear(), auj.getMonth(), auj.getDate() + 1))) return "Demain";
    return majuscule(new Date(j + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }));
  }
  function ilYa(h) { return h == null ? "" : h < 1 ? "il y a moins d'1 h" : h < 48 ? "il y a " + Math.round(h) + " h" : "il y a " + Math.round(h / 24) + " jours"; }

  const D = {};               // dernières réponses : resume, meteo, nuit, nutri, journal, mois, courses, finance, stock, alertes
  let meteoForm = false;      // formulaire « changer de lieu » ouvert ?

  async function lire(url) {
    const r = await fetch(url);
    let d = null;
    try { d = await r.json(); } catch (e) { /* réponse sans JSON */ }
    if (!r.ok) throw new Error(d && typeof d.detail === "string" ? d.detail : "indisponible");
    return d;
  }
  async function envoyer(url, methode, corps) {
    const r = await fetch(url, { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps || {}) });
    let d = null;
    try { d = await r.json(); } catch (e) { /* réponse sans JSON */ }
    if (!r.ok) throw new Error(d && typeof d.detail === "string" ? d.detail : "Action impossible pour l'instant.");
    return d;
  }

  // ---------------------------------------------------------------- Morceaux
  const lien = (texte, adresse) => '<a class="ac-lien" href="#' + adresse + '">' + texte + Dessins.icone("droite", 15) + "</a>";
  const tete = (titre, droite) => '<div class="ac-tete"><h2>' + titre + "</h2>" + (droite || "") + "</div>";
  const vide = (t) => '<p class="ac-vide">' + t + "</p>";
  const gros = (v, s) => '<div class="ac-gros"><b>' + v + "</b><span>" + s + "</span></div>";
  function bloc(nom, html) { document.querySelectorAll('[data-bloc="' + nom + '"]').forEach((z) => { Anim.remplacer(z, html); }); }

  // ---------------------------------------------------------------- En-tête : météo, fil de la journée
  function texteMeteo() {
    const m = D.meteo;
    if (!m) return "";
    if (m.erreur) return "Météo : " + m.erreur;
    const a = m.aujourd_hui, t = m.maintenant;
    return [t ? nb(t.temperature) + " °C, " + t.libelle.toLowerCase() : "", a ? nb(a.t_min) + " à " + nb(a.t_max) + " °C" : "", a && a.pluie_proba ? "pluie " + a.pluie_proba + " %" : "",
            a ? "vent " + nb(a.vent_max) + " km/h" : ""].filter(Boolean).join(" · ");
  }
  // Course du soleil : des points du lever au coucher, comme le widget du bureau « Île ».
  const minutes = (t) => Number(t.slice(0, 2)) * 60 + Number(t.slice(3));
  function soleil(a) {
    if (!a || !a.lever || !a.coucher) return "";
    const d = new Date(), part = (d.getHours() * 60 + d.getMinutes() - minutes(a.lever)) / (minutes(a.coucher) - minutes(a.lever));
    const x = (t) => 6 + t * 228, y = (t) => 34 - 24 * Math.sin(t * Math.PI);
    let s = "";
    for (let i = 0; i <= 22; i++) s += '<rect x="' + (x(i / 22) - 1) + '" y="' + (y(i / 22) - 1).toFixed(1) + '" width="2" height="2" fill="var(--' + (i / 22 <= part ? "or" : "trait") + ')"/>';
    if (part >= 0 && part <= 1) s += '<circle cx="' + x(part).toFixed(1) + '" cy="' + y(part).toFixed(1) + '" r="6" fill="var(--or)"/>';
    return '<svg viewBox="0 0 240 40" aria-hidden="true">' + s + "</svg><p><span>Lever " + esc(a.lever) + "</span><span>Coucher " + esc(a.coucher) + "</span></p>";
  }
  function horloge() {
    $("jour-heure").textContent = new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    $("jour-soleil").innerHTML = soleil(ok(D.meteo) ? D.meteo.aujourd_hui : null);
  }
  function afficherHaut() {
    const m = ok(D.meteo) ? D.meteo : null, a = m && m.aujourd_hui;
    const h = new Date().getHours();
    horloge();
    $("jour-date").textContent = majuscule(new Date().toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }));
    if (!meteoForm) {
      const jours = ((m && m.jours) || []).slice(0, 5).map((j, i) => "<span><em>" + (i ? esc(new Date(j.jour + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "short" })) : "auj.") + "</em><i>" + esc(j.icone) + "</i>" +
        nb(j.t_max) + "/" + nb(j.t_min) + "</span>").join("");
      $("jour-meteo").innerHTML = "<div>" + esc(texteMeteo() || "Météo en cours de lecture…") + "</div>" +
        (jours ? '<div class="ac-jours">' + jours + "</div>" : "") +
        '<button type="button" class="ac-mini" data-meteo-lieu>' + esc(m ? m.lieu.nom : "Lieu") + (m && m.ancienne ? " (prévision de " + esc(heureDe(m.lu_le)) + ")" : "") + ", changer</button>";
    }
    // Fil de la journée : réveil, événements à heure fixe, prochain rappel
    const r = D.resume || {}, maint = String(h).padStart(2, "0") + ":" + String(new Date().getMinutes()).padStart(2, "0"), l = [];
    if (ok(r.sommeil) && r.sommeil.de_cette_nuit && r.sommeil.lever) l.push([/^\d\d:\d\d$/.test(r.sommeil.lever) ? r.sommeil.lever : heureDe(r.sommeil.lever), "Réveil"]);
    if (ok(r.agenda)) (r.agenda.aujourd_hui || []).forEach((e) => l.push([e.heure || "", e.titre]));
    const p = r.prochain_rappel;
    if (ok(p) && p.heure && p.type !== "agenda") l.push([p.heure, { coucher: "Coucher", eau: "Boire un verre" }[p.type] || p.titre]);
    l.sort((x, y) => x[0].localeCompare(y[0]));
    $("jour-fil").innerHTML = l.length ? l.slice(0, 7).map((x) => '<div class="' + (x[0] && x[0] < maint ? "passe" : "") + '"><b>' + esc(x[0] || "Journée") + "</b><span>" + esc(x[1]) + "</span></div>").join("")
      : '<div class="seul"><span>Rien de prévu aujourd\'hui.</span></div>';
    $("jour-fil").hidden = !D.resume;
  }

  // ---------------------------------------------------------------- À traiter
  // Chaque alerte mène à la page où elle se règle.
  const PAGES = { montre: ["sante", "sommeil"], sport: ["sante", "materiel"], compteurs: ["maison", "energie"], ia: ["navi", "propositions"], sauvegarde: ["systeme", "sauvegarde"],
                  notes: ["notes", "notes"], objets: ["maison", "objets"], finance: ["finance", "budgets"], reseau: ["systeme", "affichage"], truenas: ["systeme", "sauvegarde"], systeme: ["systeme", "affichage"] };
  const SANS_PAGE = new Set(["reseau", "truenas"]);       // rien à régler dans le hub : lecture dans le panneau des alertes
  function jours(date) { const a = new Date(); a.setHours(12, 0, 0, 0); return Math.round((new Date(date + "T12:00:00") - a) / 86400000); }
  const peremption = (j) => j < -1 ? "Périmé depuis " + -j + " jours" : j === -1 ? "Périmé depuis hier" : j === 0 ? "À finir aujourd'hui" : j === 1 ? "À finir demain" : "Encore " + j + " jours";
  function aTraiter() {
    const l = [];
    const st = (Array.isArray(D.stock) ? D.stock : []).filter((o) => o.date_peremption && jours(o.date_peremption) <= 2)
      .sort((a, b) => a.date_peremption.localeCompare(b.date_peremption));
    st.slice(0, 3).forEach((o) => { const j = jours(o.date_peremption); l.push({ c: "cuisine", urgent: j < 0, t: o.nom, s: peremption(j), b: '<button type="button" class="bt-vide" data-manger="' + Number(o.id) + '">' + (j < 0 ? "Voir" : "Je mange") + "</button>" }); });
    if (st.length > 3) l.push({ c: "cuisine", t: pl(st.length - 3, "autre produit").replace("autre produits", "autres produits") + " à finir", s: st.slice(3, 6).map((o) => o.nom).join(", "), b: '<a class="bt-vide" href="#cuisine/frigo">Voir</a>' });
    ((D.ressenti && D.ressenti.a_noter) || []).slice(0, 2).forEach((s) => l.push({ c: "sante", t: "Comment c'était ?", s: s.texte, b: '<a class="bt-vide" href="#sante/ressenti">Noter</a>' }));
    const p = D.resume && D.resume.propositions;
    if (ok(p) && p.en_attente) l.push({ c: "navi", t: pl(p.en_attente, "proposition") + " à valider", s: "Rien n'est écrit sans ton accord", b: '<a class="bt-vide" href="#navi/propositions">Examiner</a>' });
    ((D.alertes && D.alertes.alertes) || []).filter((a) => !a.vue_le && a.module !== "frigo" && a.module !== "ia").forEach((a) => {
      const v = (a.cle || "").startsWith("sport:charge:") ? ["sante", "ressenti"] : PAGES[a.module] || ["systeme", "affichage"];   // lot 61
      l.push({ c: v[0], urgent: a.niveau === "urgent", t: a.titre, s: a.detail, b: (SANS_PAGE.has(a.module) ? "" : '<a class="bt-vide" href="#' + v.join("/") + '">Voir</a>') +
        '<button type="button" class="bt-rond" data-vue="' + Number(a.id) + '" title="C\'est vu : retirer de cette liste" aria-label="C\'est vu : retirer « ' + esc(a.titre).replace(/"/g, "&quot;") + ' » de cette liste">' + Dessins.icone("coche", 18) + "</button>" });
    });
    return l;
  }
  function afficherTraiter() {
    const l = aTraiter(), sv = D.resume && D.resume.sauvegarde;
    const pied = ok(sv) && sv.suivi && !sv.probleme ? (sv.en_cours_min != null ? "Sauvegarde en cours." : "Dernière sauvegarde " + ilYa(sv.age_h) + ".") : "";
    bloc("traiter", tete("À traiter") + (l.length ? '<div class="ac-liste">' + l.slice(0, 6).map((x) =>
      '<div class="ac-ligne' + (x.urgent ? " urgent" : "") + '" data-secteur="' + x.c + '"><span class="ac-pastille">' + Dessins.icone(x.c) + '</span><span class="ac-txt"><b>' + esc(x.t) + "</b><span>" + esc(x.s || "") +
      '</span></span><span class="ac-actions">' + x.b + "</span></div>").join("") + "</div>" + (l.length > 6 ? '<p class="ac-pied">Et ' + pl(l.length - 6, "autre") + ", dans la cloche en haut de la page.</p>" : "")
      : vide("Rien à traiter, tout est en ordre.")) + (pied ? '<p class="ac-pied bas">' + pied + "</p>" : ""));
    HubNav.badge("jour", l.length, l.some((x) => x.urgent));
  }

  // ---------------------------------------------------------------- Nuit, repas, semaine, eau, courses, finance
  function afficherNuit() {
    const n = D.nuit && D.nuit.nuit, r = D.resume || {};
    let h = tete(ok(r.sommeil) && !r.sommeil.de_cette_nuit ? "Dernière nuit" : "Cette nuit", lien("Sommeil", "sante/sommeil"));
    if (n) {
      const hy = Dessins.hypnogramme(n, 104);
      h += gros(hm(n.duree_s), n.score != null ? "score " + nb(n.score) : "") + hy + (hy ? '<div class="hy-leg">' + [["Éveillé", n.wake_s], ["Paradoxal", n.rem_s], ["Léger", n.light_s], ["Profond", n.deep_s]].map((x, i) =>
        '<span><i class="hy-' + i + '"></i>' + x[0] + " " + (x[1] != null ? hm(x[1]) : "") + "</span>").join("") + "</div>" : "");
    } else h += vide("Pas encore de nuit synchronisée.");
    const a = r.activite, s = ok(r.sport) && r.sport.derniere_seance, l = [];
    if (ok(a) && a.pas) l.push(nb(a.pas.nombre) + " pas");
    if (s) l.push('<a href="#sante/seances">' + esc("Dernière séance : " + s.sport + (s.distance_km ? " " + s.distance_km.toLocaleString("fr-FR") + " km" : "") + ", " + jourCourt(s.debut.slice(0, 10))) + "</a>");
    bloc("nuit", h + (l.length ? '<p class="ac-pied bas">' + l.join(" · ") + "</p>" : ""));
  }

  function macros(n) {
    const c = n.cibles || {}, a = n.apport;
    return [["Protéines", "proteines", "var(--mac-p)"], ["Glucides", "glucides", "var(--mac-g)"], ["Lipides", "lipides", "var(--mac-l)"]].map((m) =>
      Dessins.jauge(m[0], nb(a[m[1]]) + (c[m[1]] ? " / " + nb(c[m[1]]) : "") + " g", c[m[1]] ? a[m[1]] / c[m[1]] : 0, m[2])).join("");
  }
  function afficherRepas() {
    const n = D.nutri;
    let h = tete("Repas", lien("Macros", "cuisine/macros"));
    if (ok(n)) {
      const o = n.objectif && n.objectif.kcal, reste = o ? o - n.apport.kcal : null;
      h += '<div class="ac-repas">' + Dessins.anneau(o ? n.apport.kcal / o : 0, 128, nb(n.apport.kcal), o ? "sur " + nb(o) : "kcal") + '<div class="ac-macros">' + macros(n) + "</div></div>" +
        (reste != null ? '<p class="ac-pied">' + (reste >= 0 ? "Il reste " + nb(reste) + " kcal aujourd'hui." : nb(-reste) + " kcal au-dessus de l'objectif.") + "</p>" : "");
    } else h += vide("Calories indisponibles.");
    const e = (D.journal && D.journal.entrees) || [];
    // Lot 62 : ce qui est prévu au menu aujourd'hui.
    const m = (D.resume && Array.isArray(D.resume.menu)) ? D.resume.menu : [];
    if (m.length) h += '<p class="ac-pied"><a href="#cuisine/menu">Au menu</a> : ' + m.map((x) => esc(x.libelle.toLowerCase()) + ", " + esc(x.nom)).join(" · ") + "</p>";
    h += '<div class="ac-liste">' + e.slice(-3).reverse().map((x) => '<div class="ac-ligne simple"><span class="ac-txt"><b>' + esc(x.nom) + "</b><span>" + esc(x.detail) + '</span></span><b class="ac-val">' + (x.kcal != null ? nb(x.kcal) + " kcal" : "") + "</b></div>").join("") +
      (e.length ? "" : vide("Aucun repas noté aujourd'hui.")) + "</div>";
    bloc("repas", h + '<button type="button" class="bt-vide large bas" data-ajout="repas">Noter un repas</button>');
  }

  function semaineCourante() {
    const a = new Date(), l = new Date(a.getFullYear(), a.getMonth(), a.getDate() - (a.getDay() + 6) % 7);
    return Array.from({ length: 7 }, (_, i) => new Date(l.getFullYear(), l.getMonth(), l.getDate() + i));
  }
  function afficherSemaine() {
    const evs = Array.isArray(D.mois) ? D.mois : [], auj = iso(new Date());
    let h = tete("Ma semaine", lien("Agenda", "agenda/semaine")) + '<div class="ac-sem">' + semaineCourante().map((d) => {
      const j = iso(d), l = evs.filter((e) => e.jour === j), cs = [...new Set(l.map((e) => couleur(e.couleur)))].slice(0, 3);
      return '<a href="#agenda/semaine" class="' + (j === auj ? "auj" : j < auj ? "passe" : "") + '" aria-label="' + esc(quandJour(j)) + ", " + pl(l.length, "événement") + '"><span>' + majuscule(d.toLocaleDateString("fr-FR", { weekday: "short" }).replace(".", "")) + "</span><b>" + d.getDate() +
        '</b><i class="pts">' + cs.map((c) => '<i style="background:' + c + '"></i>').join("") + "</i></a>";
    }).join("") + "</div>";
    const av = ok(D.resume && D.resume.agenda) ? (D.resume.agenda.a_venir || []) : [];
    const sc = ok(D.meteo) ? D.meteo.seances || [] : [];
    h += '<div class="ac-liste">' + (av.slice(0, 3).map((e) => {
      const ev = evs.find((x) => x.jour === e.jour && x.titre === e.titre), s = sc.find((x) => x.jour === e.jour && x.titre === e.titre), m = s && s.meteo;
      const temps = m ? nb(m.t_min) + " °C, vent " + nb(m.vent_max) + " km/h" + (m.pluie_proba ? ", pluie " + m.pluie_proba + " %" : "") : "";
      const att = m && m.attention && m.attention.length ? '<span class="ac-att">' + esc(majuscule(m.attention.join(", "))) + "</span>" : "";
      return '<div class="ac-ligne simple"><i class="ac-trait" style="background:' + couleur(ev && ev.couleur) + '"></i><span class="ac-txt"><b>' + esc(e.titre) + "</b><span>" + esc([quandJour(e.jour), temps || e.lieu].filter(Boolean).join(" · ")) + "</span>" + att +
        '</span><b class="ac-val">' + esc(e.heure || "") + "</b></div>";
    }).join("") || vide("Aucun événement à venir.")) + "</div>";
    bloc("semaine", h);
  }

  function afficherEau() {
    const e = D.resume && D.resume.eau;
    let h = tete("Eau");
    if (ok(e)) {
      const n = Math.min(12, Math.max(e.objectif || 1, 1)), pleins = Math.round(Math.min(1, e.verres / (e.objectif || 1)) * n);
      h += '<div class="ac-verres" aria-hidden="true">' + Array.from({ length: n }, (_, i) => '<i class="' + (i < pleins ? "plein" : "") + '"></i>').join("") + "</div>" +
        '<div class="ac-eau"><button type="button" class="bt-rond grand" data-eau="-1" aria-label="Retirer un verre">−</button><span><b>' + e.verres + "</b> / " + pl(e.objectif, "verre") +
        '</span><button type="button" class="bt-rond grand eau" data-eau="1" aria-label="Ajouter un verre">+</button></div>';
      const p = D.resume.prochain_rappel;
      if (ok(p) && p.type === "eau") h += '<p class="ac-pied bas">Prochain rappel à ' + esc(p.heure) + ".</p>";
    } else h += vide("Indisponible.");
    bloc("eau", h);
  }

  function quantite(a) {
    if (a.quantite == null) return "";
    const k = { g: "kg", mL: "L" }[a.unite], grand = k && a.quantite >= 1000, q = (grand ? a.quantite / 1000 : a.quantite).toLocaleString("fr-FR", { maximumFractionDigits: 2 });
    return a.unite === "unité" || !a.unite ? q : q + " " + (grand ? k : a.unite);
  }
  function afficherCourses() {
    const l = (D.courses && D.courses.articles) || [];
    const tri = l.filter((a) => !a.coche).concat(l.filter((a) => a.coche));
    bloc("courses", tete("Liste de courses", lien("Courses", "cuisine/courses")) + (l.length ? '<div class="ac-liste">' + tri.slice(0, 6).map((a) =>
      '<label class="ac-course' + (a.coche ? " pris" : "") + '"><input type="checkbox" data-course="' + Number(a.id) + '"' + (a.coche ? " checked" : "") + "><span>" + esc(a.nom) + "</span><em>" + esc(quantite(a)) + "</em></label>").join("") +
      "</div>" + (l.length > 6 ? '<p class="ac-pied">Et ' + pl(l.length - 6, "autre") + " sur la liste.</p>" : "") : vide("La liste est vide.")) +
      '<button type="button" class="bt-vide large bas" data-ajout="course">Ajouter une course</button>');
  }

  function afficherFinance() {
    const f = D.finance, d = new Date(), mois = d.toLocaleDateString("fr-FR", { month: "long" });
    let h = tete("Finance, " + mois, lien("Bilan", "finance/bilan"));
    if (ok(f)) {
      const parJour = Array(new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()).fill(0);
      (f.depenses || []).forEach((x) => { const j = x.mois_compte ? 1 : +String(x.date_op).slice(8, 10); if (j) parJour[j - 1] += x.montant; });
      h += gros(euros(f.solde), (f.solde >= 0 ? "de reste, " : "de solde, ") + euros(f.depenses_total) + " dépensés") + Dessins.barres(parJour, d.getDate() - 1, 112) +
        '<div class="brs-axe"><span>1er</span><span>' + Math.round(parJour.length / 2) + "</span><span>" + parJour.length + "</span></div>";
    } else h += vide("Indisponible.");
    bloc("finance", h);
  }

  // ---------------------------------------------------------------- Sous-titres des catégories et nombres du menu
  function resumes(r) {
    const v = {}, s = r.sommeil, act = r.activite, sante = [];
    if (ok(s)) sante.push("Nuit de " + hm(s.duree_s) + (s.score != null ? ", score " + nb(s.score) : ""));
    if (ok(act) && act.pas) sante.push(nb(act.pas.nombre) + " pas");
    v.sante = sante.join(" · ");
    const cu = [], f = r.frigo, c = r.courses, n = r.nutrition;
    if (ok(f) && f.perimes.length) cu.push(pl(f.perimes.length, "produit périmé").replace("produit périmés", "produits périmés"));
    else if (ok(f) && f.a_consommer_vite.length) cu.push(f.a_consommer_vite.length + " à finir vite");
    if (ok(c) && c.nb_restants) cu.push(c.nb_restants + " à acheter");
    if (ok(n)) cu.push(nb(n.kcal) + (n.objectif_kcal ? " sur " + nb(n.objectif_kcal) : "") + " kcal");
    v.cuisine = cu.join(" · ");
    const a = r.agenda;
    if (ok(a)) {
      const auj = a.aujourd_hui || [], p = (a.a_venir || [])[0];
      v.agenda = auj.length ? "Aujourd'hui : " + auj.map((x) => (x.heure ? x.heure + " " : "") + x.titre).slice(0, 2).join(", ") : "Rien aujourd'hui" + (p ? ", ensuite " + p.titre + " " + jourCourt(p.jour) : "");
    }
    const fi = r.finance;
    if (ok(fi)) v.finance = euros(fi.solde) + (fi.solde >= 0 ? " de reste, " : " de solde, ") + euros(fi.depenses) + " dépensés ce mois-ci";
    const no = r.notes_recentes;
    if (Array.isArray(no) && no.length) v.notes = "Dernière note : « " + no[0].titre + " »";
    const prop = r.propositions, sv = r.sauvegarde;
    v.navi = ok(prop) && prop.en_attente ? pl(prop.en_attente, "proposition") + " à valider" : "";
    v.systeme = ok(sv) && sv.suivi ? (sv.en_cours_min != null ? "Sauvegarde en cours" : sv.probleme ? "Sauvegarde à vérifier" : "Sauvegarde " + ilYa(sv.age_h)) : "";
    return v;
  }
  function afficherResumes() {
    const r = D.resume, v = resumes(r), f = r.frigo;
    Object.keys(v).forEach((c) => HubNav.sousTitre(c, v[c]));
    HubNav.badge("navi", ok(r.propositions) ? r.propositions.en_attente : 0);
    HubNav.badge("cuisine", ok(f) ? f.perimes.length + f.a_consommer_vite.length : 0, ok(f) && f.perimes.length > 0);
    HubNav.badge("systeme", ok(r.sauvegarde) && r.sauvegarde.probleme ? "!" : 0, true);
  }

  // ---------------------------------------------------------------- Chargement
  async function chargerMeteo(relire) {
    try {
      D.meteo = await lire("/api/meteo");
      // Le hub répond d'abord avec la dernière prévision connue ; la nouvelle arrive juste après.
      if (relire && D.meteo.a_relire) setTimeout(() => chargerMeteo(false), 4000);
    } catch (e) { if (!ok(D.meteo)) D.meteo = { erreur: e.message }; }
    afficherHaut(); afficherSemaine();
  }
  const visible = (nom) => Array.from(document.querySelectorAll('[data-bloc="' + nom + '"]')).some((z) => (z.checkVisibility ? z.checkVisibility() : z.offsetParent));
  async function partie(cle, url, noms, rendre) {
    if (!noms.some(visible)) return;
    try { D[cle] = await lire(url); } catch (e) { if (!D[cle]) D[cle] = { erreur: e.message }; }
    rendre();
  }
  async function lireMois() {
    const s = semaineCourante(), m = [s[0]];
    if (s[6].getMonth() !== s[0].getMonth()) m.push(s[6]);
    const r = await Promise.all(m.map((d) => lire("/api/agenda/mois?annee=" + d.getFullYear() + "&mois=" + (d.getMonth() + 1))));
    D.mois = [].concat(...r);
  }

  setInterval(horloge, 15000);
  let dernierJour = iso(new Date());
  async function rafraichir() {
    const d = new Date(), accueil = HubNav.lieu().cat === "jour";
    if (iso(d) !== dernierJour) { dernierJour = iso(d); ["nuit", "nutri", "journal", "mois"].forEach((k) => { delete D[k]; }); }
    const taches = [lire("/api/resume/jour").then((r) => {
      D.resume = r;
      if (D.nutri) afficherRepas();
      afficherResumes();
      if (accueil) { afficherHaut(); afficherEau(); afficherTraiter(); afficherSemaine(); afficherNuit(); }
    }).catch(() => { if (!D.resume) { bloc("traiter", tete("À traiter") + vide("Résumé indisponible pour l'instant.")); bloc("eau", tete("Eau") + vide("Indisponible.")); } }),
      partie("courses", "/api/courses", ["courses"], afficherCourses),
      partie("nutri", "/api/nutrition/jour", ["repas"], afficherRepas),
      partie("journal", "/api/journal", ["repas"], afficherRepas)];
    if (accueil) {
      taches.push(chargerMeteo(true),
        partie("nuit", "/api/montre/nuit", ["nuit"], afficherNuit),
        partie("stock", "/api/stock", ["traiter"], afficherTraiter),
        partie("alertes", "/api/alertes", ["traiter"], afficherTraiter),
        partie("ressenti", "/api/ressenti/a-noter", ["traiter"], afficherTraiter),
        partie("finance", "/api/finance/mois?annee=" + d.getFullYear() + "&mois=" + (d.getMonth() + 1), ["finance"], afficherFinance),
        lireMois().then(afficherSemaine).catch(() => { /* la liste des prochains événements reste affichée */ }));
    }
    await Promise.all(taches);
  }

  // ---------------------------------------------------------------- Actions
  async function changerLieu() {
    const champ = $("jt-me-lieu");
    if (!champ) return;
    try {
      await envoyer("/api/meteo/reglages", "PUT", { lieu: champ.value.trim() });
      meteoForm = false;
      D.meteo = null;
      afficherHaut();
      await chargerMeteo(true);
    } catch (e) { Hub.message(e.message, true); }
  }
  document.addEventListener("click", async (ev) => {
    if (!ev.target.closest) return;
    const e = ev.target.closest("[data-bloc] [data-eau]");
    if (e) {
      try { const r = await envoyer("/api/eau", "POST", { delta: +e.dataset.eau }); if (D.resume) D.resume.eau = r; afficherEau(); }
      catch (err) { Hub.message(err.message, true); }
      const b = document.querySelector('[data-bloc="eau"] [data-eau="' + e.dataset.eau + '"]');
      if (b) b.focus();
      return;
    }
    const m = ev.target.closest("[data-bloc] [data-manger]");
    if (m) { HubNav.aller("cuisine", "frigo"); if (window.HubFrigo) window.HubFrigo.manger(+m.dataset.manger); return; }
    const v = ev.target.closest("[data-bloc] [data-vue]");
    if (v) {
      try {
        await envoyer("/api/alertes/" + v.dataset.vue + "/vue", "POST");
        D.alertes = await lire("/api/alertes");
        afficherTraiter();
        if (window.HubAlertes) window.HubAlertes.charger();
      } catch (err) { Hub.message(err.message, true); }
      return;
    }
    if (ev.target.closest("[data-meteo-lieu]")) {
      meteoForm = true;
      $("jour-meteo").innerHTML = '<form class="ac-lieu" id="jt-me-form"><input id="jt-me-lieu" maxlength="120" placeholder="Ville (vide : Paris)" aria-label="Lieu de la météo"><button type="submit" class="bt-plein">OK</button><button type="button" class="bt-vide" data-meteo-annuler>Annuler</button></form>';
      $("jt-me-lieu").focus();
    } else if (ev.target.closest("[data-meteo-annuler]")) { meteoForm = false; afficherHaut(); }
  });
  document.addEventListener("submit", (ev) => { if (ev.target.id === "jt-me-form") { ev.preventDefault(); changerLieu(); } });
  document.addEventListener("change", async (ev) => {
    const c = ev.target.closest && ev.target.closest("[data-course]");
    if (!c) return;
    try {
      await envoyer("/api/courses/" + c.dataset.course, "PATCH", { coche: c.checked });
      const a = D.courses.articles.find((x) => x.id === +c.dataset.course);
      if (a) a.coche = c.checked;
      c.closest(".ac-course").classList.toggle("pris", c.checked);
      if (window.HubCourses) window.HubCourses.rafraichir();
    } catch (e) { c.checked = !c.checked; Hub.message(e.message, true); }
  });

  // Retour à l'accueil (ou au frigo, qui montre courses et repas) : données fraîches.
  document.addEventListener("hub:page", (e) => { if (e.detail.cat === "jour" || e.detail.page === "frigo") rafraichir(); });
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") rafraichir(); });
  setInterval(() => { if (document.visibilityState === "visible") rafraichir(); }, 5 * 60 * 1000);
  window.HubJour = { rafraichir: rafraichir };
  afficherHaut();
  // Premier chargement : l'évènement « hub:page » envoyé quand toute la page est prête s'en charge
  // pour l'accueil et le frigo ; ailleurs, le résumé suffit.
  const l = HubNav.lieu();
  if (l.cat !== "jour" && l.page !== "frigo") rafraichir();
})();
