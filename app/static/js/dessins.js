/* =========================================================
   dessins.js — dessins communs au hub complet et à l'appli téléphone (lot 42).
   Icônes au trait, phases de sommeil, anneau et barres :
   tout est dessiné en SVG ici, sans image ni bibliothèque extérieure.
   Les couleurs viennent des feuilles de style (variables CSS).
   ========================================================= */
(function () {
  "use strict";
  const TRAITS = {
    jour: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4",
    navi: "M12 3l2 7 7 2-7 2-2 7-2-7-7-2 7-2z",
    sante: "M3 12h4l2.5-6 5 12L17 12h4",
    cuisine: "M7 3v8M4.500 3v5a2.500 2.500 0 0 0 5 0V3M7 11v10M17 3c-2 1.500-3 4-3 7h3M17 3v18",
    agenda: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
    finance: "M4 7h16v11H4zM4 11h16M8 15h3",
    maison: "M4 11l8-7 8 7M6 10v10h12V10M10 20v-6h4v6",
    bilan: "M4 20h16M6 20v-7h3v7M11 20V5h3v15M16 20v-10h3v10",
    contacts: "M9 5a3.500 3.500 0 1 0 0 7 3.500 3.500 0 0 0 0-7zM3 20c0-3.500 2.500-5.500 6-5.500s6 2 6 5.500M16 5.500a3.200 3.200 0 0 1 0 6.200M17.500 14.800c2.200.6 3.500 2.400 3.500 5.200",
    messages: "M4 5h16v11h-9l-4 4v-4H4zM8 9h8M8 12h5",
    mails: "M3 6h18v12H3zM3 7l9 6 9-6",
    notes: "M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h5",
    photos: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.500 8.500h.01",
    systeme: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
    eau: "M12 3c3.500 4.500 6 7.500 6 11a6 6 0 0 1-12 0c0-3.500 2.500-6.500 6-11z",
    courses: "M3 5h3l2 10h10l2-7H7M9 20h.01M17 20h.01",
    frigo: "M6 3h12v18H6zM6 10h12M9 6v2M9 13v3",
    docs: "M3 6h7l2 3h9v11H3z",
    livres: "M12 6c-2-1.500-5-2-8-1.500v13c3-.5 6 0 8 1.500 2-1.500 5-2 8-1.500v-13c-3-.5-6 0-8 1.500zM12 6v13",
    plus: "M12 5v14M5 12h14",
    tout: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
    coche: "M5 12.500l4.500 4.500L19 7.500",
    lune: "M20 14.500A8.500 8.500 0 0 1 9.500 4a8.500 8.500 0 1 0 10.500 10.500z",
    droite: "M9 5l7 7-7 7",
    gauche: "M15 5l-7 7 7 7",
    loupe: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l4.500 4.500",
    replier: "M4 5h16v14H4zM10 5v14M16 10l-2 2 2 2",
    menu: "M4 7h16M4 12h16M4 17h16",
    cloche: "M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 21h4",
    coffre: "M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0v3M12 15v2",
    sortir: "M10 4H5v16h5M14 8l4 4-4 4M18 12H9",
    telephone: "M8 3h8v18H8zM11 18h2",
    fermer: "M6 6l12 12M18 6L6 18",
    alerte: "M12 4l9 16H3zM12 10v4M12 17h.01",
  };
  function icone(nom, taille, classe) {
    const t = taille || 20;
    return '<svg class="' + (classe || "ic") + '" width="' + t + '" height="' + t + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + (TRAITS[nom] || TRAITS.jour) + '"/></svg>';
  }

  /* Phases de sommeil en escalier : éveillé en haut, profond en bas. Chaîne vide si la nuit
     n'a pas de détail (on n'affiche jamais les phases d'une autre nuit). */
  const NIVEAUX = { SLEEP_STATE_WAKE: 0, SLEEP_STATE_REM: 1, SLEEP_STATE_LIGHT: 2, SLEEP_STATE_NON_REM1: 2, SLEEP_STATE_NON_REM2: 2,
                    SLEEP_STATE_DEEP: 3, SLEEP_STATE_NON_REM3: 3 };
  function hypnogramme(nuit, hauteur) {
    if (!nuit || !nuit.debut || !nuit.fin) return "";
    const total = (new Date(nuit.fin) - new Date(nuit.debut)) / 1000;
    const pts = (nuit.hypnogram || []).filter((p) => p.offset != null).sort((a, b) => a.offset - b.offset);
    if (!pts.length || !(total > 0)) return "";
    // Phases identiques qui se suivent : une seule barre
    const seg = [];
    pts.forEach((p, i) => {
      const n = NIVEAUX[p.etat] == null ? 2 : NIVEAUX[p.etat];
      const fin = Math.min(total, i + 1 < pts.length ? pts[i + 1].offset : total);
      if (fin <= p.offset) return;
      const der = seg[seg.length - 1];
      if (der && der.n === n) der.fin = fin; else seg.push({ n: n, deb: p.offset, fin: fin });
    });
    const H = hauteur || 100, pas = H / 4;
    let barres = "", traits = "", avant = null;
    seg.forEach((s) => {
      const x = s.deb / total * 1000, w = Math.max(2, (s.fin - s.deb) / total * 1000), y = s.n * pas + 3;
      if (avant != null) {
        const a = Math.min(avant, y), b = Math.max(avant, y);
        traits += '<path class="hy-trait" d="M' + x.toFixed(1) + " " + (a + 4).toFixed(0) + "V" + (b + pas - 10).toFixed(0) + '" vector-effect="non-scaling-stroke"/>';
      }
      barres += '<rect class="hy-' + s.n + '" x="' + x.toFixed(1) + '" y="' + y.toFixed(0) + '" width="' + w.toFixed(1) + '" height="' + (pas - 6).toFixed(0) + '" rx="4"/>';
      avant = y;
    });
    return '<svg class="hypnogramme" viewBox="0 0 1000 ' + H + '" preserveAspectRatio="none" style="height:' + H + 'px" role="img" aria-label="Phases de sommeil de la nuit">' +
      traits + barres + "</svg>";
  }

  /* Anneau de progression ; valeur et légende sont du HTML déjà échappé. */
  function anneau(part, taille, valeur, legende, epaisseur) {
    const w = epaisseur || 10, r = (taille - w) / 2, C = 2 * Math.PI * r, p = Math.max(0, Math.min(1, part || 0)), m = taille / 2;
    return '<div class="anneau" style="width:' + taille + "px;height:" + taille + 'px"><svg width="' + taille + '" height="' + taille + '" aria-hidden="true">' +
      '<circle class="an-fond" cx="' + m + '" cy="' + m + '" r="' + r + '" stroke-width="' + w + '"/>' +
      (p > 0 ? '<circle class="an-part" cx="' + m + '" cy="' + m + '" r="' + r + '" stroke-width="' + w + '" stroke-dasharray="' + (C * p).toFixed(1) + " " + C.toFixed(1) +
        '" transform="rotate(-90 ' + m + " " + m + ')"/>' : "") +
      '</svg><div class="an-texte"><b style="font-size:' + Math.round(taille * 0.19) + 'px">' + valeur + "</b><span>" + legende + "</span></div></div>";
  }

  /* Une ligne « libellé, valeur, jauge ». Texte déjà échappé. */
  function jauge(libelle, valeur, part, couleur) {
    return '<div class="jg"><div class="jg-t"><span>' + libelle + "</span><b>" + valeur + '</b></div><div class="jg-p"><i style="width:' +
      Math.round(Math.max(0, Math.min(1, part || 0)) * 100) + "%" + (couleur ? ";background:" + couleur : "") + '"></i></div></div>';
  }

  /* Dépenses par jour : montants = tableau indexé par jour du mois (0 = le 1er). */
  function barres(montants, actuel, hauteur) {
    const max = Math.max.apply(null, montants.concat([1]));
    return '<div class="brs" style="height:' + (hauteur || 110) + 'px" role="img" aria-label="Dépenses par jour">' + montants.map((v, i) =>
      '<i class="' + (i === actuel ? "auj" : "") + (v ? "" : " vide") + '" style="height:' + Math.max(3, v / max * 100).toFixed(0) + '%" title="Le ' + (i + 1) + " : " +
      Math.round(v).toLocaleString("fr-FR") + ' €"></i>').join("") + "</div>";
  }

  window.Dessins = { icone: icone, hypnogramme: hypnogramme, anneau: anneau, jauge: jauge, barres: barres };
})();
