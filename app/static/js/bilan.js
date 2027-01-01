/* =========================================================
   bilan.js — bilan du mois (lot 63), partagé par le hub et le téléphone.
   window.Bilan.afficher(zone) : remplit la zone ; elle garde le mois choisi d'une visite à l'autre.
   API : /api/bilan. Chiffres, écarts et phrases viennent tout faits de bilan.py : ici, on ne calcule rien
   d'autre que la place des traits et des barres. Styles : css/bilan.css. Aucun texte reçu n'est inséré comme du HTML.
   ========================================================= */
(function () {
  "use strict";
  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }

  function ecart(l) {
    const z = el("span", "bl-ecart" + (l.change ? " net" : ""));
    if (l.avant != null) { z.appendChild(el("b", null, l.ecart)); z.appendChild(el("small", null, "avant : " + l.avant)); }
    return z;
  }
  function rangee(l) {
    const z = el("div", "bl-ligne");
    z.appendChild(el("span", "bl-nom", l.nom));
    z.appendChild(el("b", "bl-val", l.valeur));
    z.appendChild(ecart(l));
    return z;
  }
  // ---------------------------------------------------------------- Graphiques (lot 66)
  const SVG = "http://www.w3.org/2000/svg";
  function trace(tag, attributs) { const e = document.createElementNS(SVG, tag); Object.keys(attributs).forEach((k) => e.setAttribute(k, attributs[k])); return e; }
  const teinte = (x) => x.cle ? "var(--bl-" + x.cle + ")" : x.couleur;

  // Titre à gauche, lecture à droite : la valeur du jour touché ou survolé, sinon « repos ».
  function cadre(titre, repos) {
    const f = el("figure", "bl-graphe"), t = el("figcaption"), lu = el("span", "bl-lu", repos);
    t.appendChild(el("b", null, titre)); t.appendChild(lu);
    f.appendChild(t);
    f.lire = (texte) => { lu.textContent = texte || repos; lu.classList.toggle("actif", !!texte); };
    return f;
  }
  /* Doigt, souris ou clavier (flèches) : choisit une case parmi n, au plus près. */
  function pointer(zone, n, resume, choisir) {
    let i = -1;
    const aller = (k) => { if (k === i) return; i = k; choisir(k); };
    zone.tabIndex = 0;
    zone.setAttribute("role", "img");
    zone.setAttribute("aria-label", resume);
    const viser = (e) => { const r = zone.getBoundingClientRect(); aller(Math.max(0, Math.min(n - 1, Math.floor((e.clientX - r.left) / r.width * n)))); };
    zone.addEventListener("pointermove", viser);
    zone.addEventListener("pointerdown", viser);
    zone.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") aller(-1); });
    zone.addEventListener("blur", () => aller(-1));
    zone.addEventListener("keydown", (e) => {
      const pas = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (!pas) return;
      e.preventDefault();
      aller(i < 0 ? (pas > 0 ? 0 : n - 1) : Math.max(0, Math.min(n - 1, i + pas)));
    });
  }
  function axe(zone, g) {
    g.axe.forEach((a) => { const l = el("span", "bl-axe"); l.style.bottom = (a[0] / g.max * 100) + "%"; l.appendChild(el("small", null, a[1])); zone.appendChild(l); });
  }

  function camembert(g) {
    const f = el("figure", "bl-graphe bl-camembert"), t = el("figcaption");
    t.appendChild(el("b", null, g.titre));
    f.appendChild(t);
    const corps = el("div", "bl-cam"), rond = el("div", "bl-rond"), R = 66, E = 26, C = 2 * Math.PI * R;
    const svg = trace("svg", { viewBox: "0 0 160 160", "aria-hidden": "true" }), centre = el("div", "bl-centre"), val = el("b", null, g.centre), leg = el("span", null, g.legende);
    centre.appendChild(val); centre.appendChild(leg);
    const liste = el("ul", "bl-parts"), arcs = [], lignes = [];
    const montrer = (i) => {
      const p = g.parts[i];
      val.textContent = p ? p.pourcent : g.centre;
      leg.textContent = p ? p.nom : g.legende;
      arcs.forEach((a, k) => a.classList.toggle("estompe", i >= 0 && k !== i));
      lignes.forEach((l, k) => l.classList.toggle("vise", k === i));
    };
    let debut = 0;
    g.parts.forEach((p, i) => {
      const long = p.part * C, vide = g.parts.length > 1 ? Math.min(2, long / 3) : 0;
      const a = trace("circle", { class: "an-part", cx: 80, cy: 80, r: R, "stroke-width": E, "stroke-dasharray": (long - vide).toFixed(1) + " " + C.toFixed(1), transform: "rotate(" + (debut * 360 - 90).toFixed(2) + " 80 80)" });
      a.style.stroke = teinte(p);
      a.addEventListener("pointerenter", () => montrer(i));
      svg.appendChild(a); arcs.push(a);
      debut += p.part;
      const l = el("li"), puce = el("i");
      puce.style.background = teinte(p);
      l.appendChild(puce); l.appendChild(el("span", "bl-nom", p.nom));
      l.appendChild(el("b", null, p.pourcent));
      l.appendChild(el("small", null, p.texte + (p.ecart ? " (" + p.ecart + ")" : "")));
      l.addEventListener("pointerenter", () => montrer(i));
      liste.appendChild(l); lignes.push(l);
    });
    corps.addEventListener("pointerleave", () => montrer(-1));
    rond.appendChild(svg); rond.appendChild(centre);
    corps.appendChild(rond); corps.appendChild(liste);
    f.appendChild(corps);
    return f;
  }

  function colonnes(g) {
    const f = cadre(g.titre, g.moyenne ? g.moyenne[1] : ""), z = el("div", "bl-trace"), cols = el("div", "bl-cols"), noms = el("div", "bl-noms"), n = g.colonnes.length;
    axe(z, g);
    g.colonnes.forEach((c, i) => {
      const col = el("div", "bl-colonne"), pile = el("div", "bl-pile");
      pile.style.height = (c.piles.reduce((t, p) => t + p[1], 0) / g.max * 100).toFixed(2) + "%";
      c.piles.slice().reverse().forEach((p) => { const b = el("i"); b.style.flexGrow = p[1]; b.style.background = "var(--bl-" + p[0] + ")"; pile.appendChild(b); });
      col.appendChild(pile); cols.appendChild(col);
      // Un jour sur sept suffit pour se repérer ; les semaines sont toutes nommées.
      noms.appendChild(el("span", null, n <= 7 || i % 7 === 0 ? c.nom : ""));
    });
    z.appendChild(cols);
    if (g.moyenne) { const m = el("span", "bl-moy"); m.style.bottom = (g.moyenne[0] / g.max * 100) + "%"; z.appendChild(m); }
    pointer(cols, n, g.titre + (g.moyenne ? ", " + g.moyenne[1] : "") + ". Flèches gauche et droite pour lire chaque valeur.", (i) => {
      Array.from(cols.children).forEach((c, k) => c.classList.toggle("estompe", i >= 0 && k !== i));
      f.lire(i < 0 ? "" : g.colonnes[i].titre + " : " + g.colonnes[i].texte);
    });
    f.appendChild(z); f.appendChild(noms);
    return f;
  }

  function cumul(g) {
    const f = cadre(g.titre, ""), z = el("div", "bl-trace bl-courbe"), svg = trace("svg", { viewBox: "0 0 1000 100", preserveAspectRatio: "none", "aria-hidden": "true" });
    const x = (i) => (i + 0.5) / g.jours * 1000, y = (v) => 100 - v / g.max * 100;
    const chemin = (l) => l.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p[0]).toFixed(2)).join("");
    axe(z, g);
    if (g.avant) svg.appendChild(trace("path", { class: "bl-l-avant", d: chemin(g.avant), "vector-effect": "non-scaling-stroke" }));
    svg.appendChild(trace("path", { class: "bl-aire", d: chemin(g.ici) + "L" + x(g.ici.length - 1).toFixed(1) + " 100L" + x(0).toFixed(1) + " 100Z" }));
    svg.appendChild(trace("path", { class: "bl-l-ici", d: chemin(g.ici), "vector-effect": "non-scaling-stroke" }));
    z.appendChild(svg);
    const bout = el("i", "bl-bout"), poser = (i) => { const k = Math.min(i < 0 ? g.ici.length - 1 : i, g.ici.length - 1); bout.style.left = x(k) / 10 + "%"; bout.style.bottom = (100 - y(g.ici[k][0])) + "%"; };
    const viseur = el("span", "bl-viseur");
    viseur.hidden = true;
    poser(-1);
    const toucher = el("div", "bl-toucher");
    toucher.appendChild(viseur); toucher.appendChild(bout);
    pointer(toucher, g.jours, g.titre + " : " + g.ici[g.ici.length - 1][1] + ". Flèches gauche et droite pour lire chaque jour.", (i) => {
      poser(i);
      viseur.hidden = i < 0;
      if (i >= 0) viseur.style.left = x(i) / 10 + "%";
      f.lire(i < 0 ? "" : "Le " + (i ? i + 1 : "1er") + " : " + [g.ici[i] && g.ici[i][1], g.avant && g.avant[i] && g.avant[i][1] + " en " + g.nom_avant.toLowerCase()].filter(Boolean).join(", "));
    });
    z.appendChild(toucher);
    f.appendChild(z);
    const noms = el("div", "bl-noms");
    for (let i = 0; i < g.jours; i++) noms.appendChild(el("span", null, i % 7 ? "" : String(i + 1)));
    f.appendChild(noms);
    if (g.avant) {
      const l = el("div", "bl-cles");
      l.appendChild(el("span", "ici", g.nom)); l.appendChild(el("span", "avant", g.nom_avant));
      f.appendChild(l);
    }
    return f;
  }
  const FORMES = { parts: camembert, colonnes: colonnes, cumul: cumul };

  function domaine(d, zone) {
    const z = el("section", "bl-dom d-" + d.cle), t = el("div", "bl-tete");
    t.appendChild(el("h4", null, d.nom));
    t.appendChild(el("span", null, d.resume));
    z.appendChild(t);
    const reperes = d.reperes.map((n) => d.lignes.find((l) => l.nom === n)).filter(Boolean);
    if (reperes.length) {
      const r = el("div", "bl-reperes");
      reperes.forEach((l) => { const c = el("div"); c.appendChild(el("span", null, l.nom)); c.appendChild(el("b", null, l.valeur)); if (l.ecart) c.appendChild(el("small", l.change ? "net" : null, l.ecart)); r.appendChild(c); });
      z.appendChild(r);
    }
    d.graphes.forEach((g) => z.appendChild(FORMES[g.type](g)));
    const depasses = (d.categories || []).filter((c) => c.depasse);
    depasses.forEach((c) => z.appendChild(el("p", "bl-depasse", "⚠ " + c.nom + " : " + c.depasse + " (" + c.valeur + ")")));
    d.notes.forEach((n) => z.appendChild(el("p", "bl-note", n)));
    if (!d.lignes.length && !(d.sports || []).length) return z;
    // Tous les chiffres, à côté de ceux d'avant : repliés, et gardés ouverts d'un mois à l'autre.
    const tout = el("details", "bl-tout");
    tout.open = zone.blOuverts.has(d.cle);
    tout.addEventListener("toggle", () => { if (tout.open) zone.blOuverts.add(d.cle); else if (tout.isConnected) zone.blOuverts.delete(d.cle); });
    tout.appendChild(el("summary", null, "Tous les chiffres"));
    d.lignes.forEach((l) => tout.appendChild(rangee(l)));
    if (d.sports && d.sports.length) {
      tout.appendChild(el("div", "bl-partie", "Par sport"));
      d.sports.forEach((s) => { const r = rangee(s); r.querySelector(".bl-nom").appendChild(el("small", null, s.detail)); tout.appendChild(r); });
    }
    if (d.categories && d.categories.length) {
      tout.appendChild(el("div", "bl-partie", "Par catégorie"));
      d.categories.forEach((c) => tout.appendChild(rangee(c)));
    }
    z.appendChild(tout);
    return z;
  }

  function dessiner(zone, d) {
    zone.textContent = "";
    const nav = el("div", "bl-nav");
    const fleche = (signe, nom, mois) => {
      const b = el("button", null, signe);
      b.type = "button"; b.setAttribute("aria-label", nom); b.title = nom; b.disabled = !mois;
      b.addEventListener("click", () => { zone.blMois = mois; afficher(zone); });
      return b;
    };
    const titre = el("div", "bl-mois");
    titre.setAttribute("role", "status");
    titre.appendChild(el("b", null, d.titre));
    titre.appendChild(el("span", null, d.periode + ", comparé " + d.compare));
    nav.appendChild(fleche("‹", "Mois précédent", d.precedent)); nav.appendChild(titre); nav.appendChild(fleche("›", "Mois suivant", d.suivant));
    zone.appendChild(nav);
    const c = el("section", "bl-change");
    c.appendChild(el("h4", null, "Ce qui a changé"));
    if (d.changements.length) {
      const l = el("ul");
      d.changements.forEach((x) => l.appendChild(el("li", "d-" + x.domaine, x.texte)));
      c.appendChild(l);
    } else {
      const compare = d.domaines.some((x) => x.lignes.some((l) => l.avant != null));
      c.appendChild(el("p", "bl-note", compare ? "Rien de net : tes chiffres sont proches de ceux de la période comparée." : "Pas encore assez de données pour comparer."));
    }
    zone.appendChild(c);
    const g = el("div", "bl-grille");
    // Deux colonnes sur grand écran, une seule sur le téléphone.
    [["sommeil", "repas"], ["sport", "finance"]].forEach((cles) => {
      const col = el("div", "bl-col");
      d.domaines.filter((x) => cles.includes(x.cle)).forEach((x) => col.appendChild(domaine(x, zone)));
      g.appendChild(col);
    });
    zone.appendChild(g);
    if (window.Anim) window.Anim.dessiner(zone);       // les graphiques se dessinent (animations.js, coupables)
  }

  async function afficher(zone) {
    const tour = (zone.blTour = (zone.blTour || 0) + 1);
    let d, erreur = "";
    zone.setAttribute("aria-busy", "true");
    try {
      const r = await fetch("/api/bilan" + (zone.blMois ? "?mois=" + zone.blMois : ""));
      d = await r.json().catch(() => ({}));
      if (!r.ok) erreur = typeof d.detail === "string" ? d.detail : "Erreur " + r.status;
    } catch (e) { erreur = "Hub injoignable (VPN actif ?)"; }
    if (tour !== zone.blTour) return;                 // un autre mois a été demandé entre-temps
    zone.removeAttribute("aria-busy");
    if (!erreur) {
      const lu = JSON.stringify(d);
      if (lu === zone.blLu) return;                   // relu sans changement : rien ne rebouge
      zone.blOuverts = zone.blOuverts || new Set();
      dessiner(zone, d); zone.blLu = lu;
      return;
    }
    zone.blLu = null;
    zone.textContent = "";
    zone.appendChild(el("p", "bl-note", "Bilan illisible : " + erreur));
    const b = el("button", "bl-reessayer", "Réessayer");
    b.type = "button"; b.addEventListener("click", () => afficher(zone));
    zone.appendChild(b);
  }

  window.Bilan = { afficher };
  // Hub complet : la page est relue à chaque visite.
  const carte = document.getElementById("bl-card");
  if (carte) document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "bilan") afficher(carte); });
})();
