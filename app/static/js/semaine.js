/* =========================================================
   semaine.js — Agenda, page « Semaine » (lot 42).
   Grille des sept jours, chaque événement à la couleur de son calendrier.
   Lit /api/agenda/mois (un ou deux mois selon la semaine) ; les calendriers masqués
   sur la page « Mois » le sont ici aussi. La hauteur d'un bloc suit sa durée ;
   une heure de fin inconnue compte pour une heure (lot 72). Au-dessus de la grille :
   les événements qui se chevauchent (/api/agenda/conflits).
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (!$("sem-card")) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  const attr = (s) => esc(s).replace(/"/g, "&quot;");
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const plus = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  const lundi = (d) => plus(d, -((d.getDay() + 6) % 7));
  const couleur = (c) => (/^#[0-9a-fA-F]{6}$/.test(c || "") ? c : "#8A7A67");
  const PAS = 44;                                     // hauteur d'une heure, en pixels
  let debut = lundi(new Date()), charge = false, numero = 0;

  function masques() { try { return new Set(JSON.parse(localStorage.getItem("hub-agenda-masques") || "[]")); } catch (e) { return new Set(); } }

  // Début et fin d'un événement ce jour-là, en heures ; plusieurs jours : jusqu'à minuit, puis depuis minuit.
  const heures = (t) => +t.slice(0, 2) + t.slice(3, 5) / 60;
  function placer(e) {
    let h = heures(e.heure), f = e.heure_fin ? heures(e.heure_fin) : null;
    if (e.fin && f != null) { if (e.jour > e.debut) h = 0; if (e.jour < e.fin) f = 24; }
    if (f == null) f = h + 1;
    else if (f <= h) f = 24;
    return Object.assign({}, e, { h: h, f: Math.min(24, Math.max(f, h + 0.5)) });
  }
  // Événements qui se chevauchent : côte à côte.
  function colonnes(l) {
    const groupes = [];
    l.forEach((e) => {
      const g = groupes[groupes.length - 1];
      if (g && e.h < g.fin) { g.l.push(e); g.fin = Math.max(g.fin, e.f); } else groupes.push({ l: [e], fin: e.f });
    });
    groupes.forEach((g) => {
      const fins = [];
      g.l.forEach((e) => { let c = fins.findIndex((f) => f <= e.h); if (c < 0) c = fins.length; fins[c] = e.f; e.col = c; });
      g.l.forEach((e) => { e.nb = fins.length; });
    });
  }

  const quand = (e) => e.heure + (e.heure_fin ? "–" + e.heure_fin : "");
  // Chevauchements des 7 prochains jours : « C'est normal » les fait taire, une fois ou toujours pour ces deux titres.
  function rendreConflits(d) {
    const z = $("sem-conflits");
    z.textContent = "";
    z.hidden = !d.conflits.length && !d.normaux;
    d.conflits.forEach((c) => {
      const b = document.createElement("div"), t = document.createElement("div");
      b.className = "navi-alerte sem-conflit";
      const dit = (x) => "« " + x.titre + " » (" + x.calendrier + ", " + x.debut + "–" + x.fin + (x.fin_supposee ? ", fin supposée" : "") + ")";
      t.textContent = "⚠ " + new Date(c.jour + "T12:00:00").toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }) + " : " + dit(c.a) + " et " + dit(c.b);
      b.appendChild(t);
      [["C'est normal", false], ["Toujours normal pour ces deux-là", true]].forEach((x) => {
        const n = document.createElement("button");
        n.type = "button"; n.className = "sys-lien"; n.textContent = x[0];
        n.addEventListener("click", () => conflits("POST", { cle: c.cle, toujours: x[1] }));
        b.appendChild(n);
      });
      z.appendChild(b);
    });
    if (d.normaux) {
      const n = document.createElement("button");
      n.type = "button"; n.className = "sys-lien"; n.textContent = "Surveiller de nouveau " + (d.normaux > 1 ? "les " + d.normaux + " chevauchements jugés normaux" : "le chevauchement jugé normal");
      n.addEventListener("click", () => conflits("DELETE"));
      z.appendChild(n);
    }
  }
  async function conflits(methode, corps) {
    try {
      const r = await fetch("/api/agenda/conflits" + (methode ? "/normal" : ""), methode ? { method: methode, headers: { "Content-Type": "application/json" }, body: corps ? JSON.stringify(corps) : undefined } : undefined);
      const d = await r.json();
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Échec.");
      rendreConflits(d);
    } catch (e) { if (methode) { $("sem-msg").textContent = e.message; $("sem-msg").className = "doc-msg err"; } }
  }

  function rendre(evs) {
    const jours = Array.from({ length: 7 }, (_, i) => plus(debut, i)), auj = iso(new Date());
    const o = { day: "numeric", month: "long" };
    const f = jours[6];
    $("sem-titre").textContent = (debut.getMonth() === f.getMonth() ? debut.getDate() : debut.toLocaleDateString("fr-FR", o)) + " au " + f.toLocaleDateString("fr-FR", o);
    const places = evs.filter((e) => e.heure).map(placer);
    const de = Math.min(8, ...places.map((e) => Math.floor(e.h))), a = Math.min(24, Math.max(20, ...places.map((e) => Math.ceil(e.f))));
    const cals = new Map();
    evs.forEach((e) => { if (e.calendrier) cals.set(e.calendrier, couleur(e.couleur)); });
    $("sem-legende").innerHTML = Array.from(cals, ([n, c]) => '<span><i style="background:' + c + '"></i>' + esc(n) + "</span>").join("");
    let html = '<div class="sem-coin"></div>' + jours.map((d) => {
      const j = iso(d);
      return '<button type="button" class="sem-jour' + (j === auj ? " auj" : "") + '" data-jour="' + j + '" title="Voir ou ajouter dans la page Mois">' +
        esc(d.toLocaleDateString("fr-FR", { weekday: "short" }).replace(".", "")) + " <b>" + d.getDate() + "</b></button>";
    }).join("");
    const entiers = jours.map((d) => evs.filter((e) => e.jour === iso(d) && !e.heure));
    if (entiers.some((l) => l.length)) {
      html += '<div class="sem-h">Journée</div>' + entiers.map((l) => '<div class="sem-entier">' + l.map((e) =>
        '<span class="sem-ev" style="--ev:' + couleur(e.couleur) + '" title="' + attr(e.titre + (e.lieu ? ", " + e.lieu : "")) + '"><b>' + esc(e.titre) + "</b></span>").join("") + "</div>").join("");
    }
    html += '<div class="sem-heures" style="height:' + (a - de) * PAS + 'px">' + Array.from({ length: a - de }, (_, i) => '<span style="top:' + i * PAS + 'px">' + (de + i) + ":00</span>").join("") + "</div>";
    jours.forEach((d) => {
      const l = places.filter((e) => e.jour === iso(d)).sort((x, y) => x.h - y.h || y.f - x.f);
      colonnes(l);
      html += '<div class="sem-col' + (iso(d) === auj ? " auj" : "") + '" style="--pas:' + PAS + 'px">' + l.map((e) =>
        '<div class="sem-ev" style="--ev:' + couleur(e.couleur) + ";top:" + ((e.h - de) * PAS + 2).toFixed(0) + "px;height:" + ((e.f - e.h) * PAS - 4).toFixed(0) + "px;left:" + (e.col / e.nb * 100).toFixed(1) + "%;width:" + (100 / e.nb).toFixed(1) +
        '%" title="' + attr(quand(e) + " " + e.titre + (e.lieu ? ", " + e.lieu : "") + (e.calendrier ? " (" + e.calendrier + ")" : "")) + '"><b>' + esc(e.titre) + "</b><span>" + esc(quand(e) + (e.lieu ? ", " + e.lieu : "")) + "</span></div>").join("") + "</div>";
    });
    $("sem-grille").innerHTML = html;
    rendreListe(evs, jours, auj);
  }
  // Lot 91 : la même semaine, jour par jour, pour le téléphone (css/telephone.css montre l'une ou l'autre).
  function rendreListe(evs, jours, auj) {
    const titre = (d) => { const t = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }); return t[0].toUpperCase() + t.slice(1); };
    const jour = (d) => {
      const j = iso(d), l = evs.filter((e) => e.jour === j).sort((x, y) => (x.heure || "").localeCompare(y.heure || ""));
      return '<section class="sl-jour"><button type="button" class="sl-tete" data-jour="' + j + '" title="Voir ou ajouter dans la page Mois">' + esc(titre(d)) +
        (j === auj ? "<em>Aujourd'hui</em>" : "") + "</button>" + (l.map((e) => {
          const p = e.heure ? placer(e) : null, suite = p && e.fin && e.jour > e.debut, dure = p && e.fin && e.jour < e.fin;
          return '<div class="sl-ev" style="--ev:' + couleur(e.couleur) + '"><time>' + (!p ? "Jour" : (suite ? "Suite" : esc(e.heure)) + (e.heure_fin && !dure ? "<span>" + esc(e.heure_fin) + "</span>" : "")) + "</time><i></i><div><b>" + esc(e.titre) + "</b><small>" +
            esc([e.lieu, e.calendrier].filter(Boolean).join(" · ")) + "</small></div></div>";
        }).join("") || '<p class="sl-rien">Rien de prévu</p>') + "</section>";
    };
    const passes = jours.filter((d) => iso(d) < auj), suite = jours.filter((d) => iso(d) >= auj);
    $("sem-liste").innerHTML = !suite.length || !passes.length ? jours.map(jour).join("") :
      '<details class="sl-passes"><summary>' + (passes.length > 1 ? "Les " + passes.length + " jours passés" : "Le jour passé") + "</summary>" + passes.map(jour).join("") + "</details>" + suite.map(jour).join("");
  }

  async function charger() {
    charge = true;
    conflits();
    const n = ++numero, fin = plus(debut, 6), mois = [debut];
    if (fin.getMonth() !== debut.getMonth()) mois.push(fin);
    try {
      const r = await Promise.all(mois.map(async (d) => {
        const x = await fetch("/api/agenda/mois?annee=" + d.getFullYear() + "&mois=" + (d.getMonth() + 1));
        if (!x.ok) throw new Error();
        return x.json();
      }));
      if (n !== numero) return;                       // une autre semaine a été demandée entre-temps
      const a = iso(debut), b = iso(fin), m = masques();
      rendre([].concat(...r).filter((e) => e.jour >= a && e.jour <= b && !m.has(String(e.calendrier_id))));
      $("sem-msg").textContent = "";
    } catch (e) { $("sem-msg").textContent = "Impossible de charger la semaine."; $("sem-msg").className = "doc-msg err"; }
  }
  const bouger = (n) => { debut = n ? plus(debut, n * 7) : lundi(new Date()); charger(); };
  $("sem-prec").addEventListener("click", () => bouger(-1));
  $("sem-suiv").addEventListener("click", () => bouger(1));
  $("sem-auj").addEventListener("click", () => bouger(0));
  ["sem-grille", "sem-liste"].forEach((id) => $(id).addEventListener("click", (e) => {
    const b = e.target.closest("[data-jour]");
    if (!b) return;
    HubNav.aller("agenda", "mois");
    if (window.HubAgenda) window.HubAgenda.voirJour(b.dataset.jour);
  }));
  document.addEventListener("hub:page", (e) => { if (e.detail.cat === "agenda" && e.detail.page === "semaine") charger(); });
  document.addEventListener("hub:agenda", () => { if (charge) charger(); });
  if (HubNav.lieu().page === "semaine") charger();
})();
