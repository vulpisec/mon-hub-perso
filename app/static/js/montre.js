/* =========================================================
   MODULE MONTRE — branche le tableau de bord sur les vraies données
   + courbes de la nuit (FC, VFC, respiration) sous l'hypnogramme
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);

  function secEnHHMM(s) {
    if (s == null) return "—";
    const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
    return h + "h" + String(m).padStart(2, "0");
  }
  function frNum(n) { return n == null ? "—" : n.toLocaleString("fr-FR"); }
  function ilYa(iso) {
    if (!iso) return "";
    const min = Math.round((Date.now() - new Date(iso)) / 60000);
    if (min < 1) return "à l'instant";
    if (min < 60) return "il y a " + min + " min";
    const h = Math.round(min / 60);
    if (h < 24) return "il y a " + h + " h";
    return "il y a " + Math.round(h / 24) + " j";
  }

  // ---------- Courbes de la nuit : styles et bloc (créés ici, préfixe pc-) ----------
  const COURBES = {
    fc:   { lib: "FC",          unite: "bpm",  coul: "#d95926", dec: 0 },
    hrv:  { lib: "VFC",         unite: "ms",   coul: "#199e70", dec: 0 },
    resp: { lib: "Respiration", unite: "/min", coul: "#3987e5", dec: 1 },
  };
  const NOTES = {
    fc: "FC moyenne par tranche de 5 min, sur toute la nuit (suivi FC continu de la montre).",
    hrv: "VFC (RMSSD) par tranche de 5 min. Selon la marque, toute la nuit ou seulement les premières heures.",
    resp: "Fréquence respiratoire par tranche de 5 min, déduite des intervalles entre battements. Mesurée sur ~4 h après l'endormissement.",
  };
  const VIDE = {
    fc: "Pas de courbe de FC pour cette nuit. Le suivi FC continu doit être activé sur la montre (« Activé » ou « Nuit seulement »).",
    hrv: "Pas de courbe de VFC pour cette nuit (recharge nocturne absente : nuit de moins de 4 h, montre mal portée ou sommeil trop agité).",
    resp: "Pas de courbe de respiration pour cette nuit (recharge nocturne absente).",
  };
  const css = `
  .pc{margin-top:18px;padding-top:14px;border-top:1px solid var(--line-2)}
  .pc-tete{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px}
  .pc-titre{font-family:var(--mono);font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--faint)}
  .pc-choix{margin-left:auto}
  .pc-choix button{font-size:12px}
  .pc-stats{font-family:var(--mono);font-size:12px;color:var(--muted);margin-bottom:6px;min-height:16px}
  .pc-stats b{color:var(--txt);font-weight:700}
  .pc-graphe{position:relative;height:130px;background:var(--bg-2);border-radius:3px;overflow:hidden;touch-action:pan-y}
  .pc-graphe svg{position:absolute;inset:0;width:100%;height:100%;display:block}
  .pc-y{position:absolute;right:6px;font-family:var(--mono);font-size:10px;color:var(--faint);pointer-events:none}
  .pc-y.haut{top:4px}.pc-y.bas{bottom:4px}
  .pc-vide{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center;padding:0 16px;font-size:12px;color:var(--faint);line-height:1.5}
  .pc-bulle{position:absolute;top:6px;transform:translateX(-50%);background:var(--card-hi);border:1px solid var(--line-2);border-radius:3px;padding:3px 7px;font-family:var(--mono);font-size:11px;color:var(--txt);white-space:nowrap;pointer-events:none}
  .pc-axe{display:flex;justify-content:space-between;font-family:var(--mono);font-size:10.5px;color:var(--faint);margin-top:4px}
  .pc-note{font-size:11.5px;color:var(--faint);line-height:1.5;margin-top:6px}
  `;
  const style = document.createElement("style");
  style.id = "pc-style";
  style.textContent = css;
  document.head.appendChild(style);

  const bloc = document.createElement("div");
  bloc.className = "pc";
  bloc.id = "pc";
  bloc.innerHTML =
    '<div class="pc-tete">' +
      '<span class="pc-titre">Courbes de la nuit</span>' +
      '<div class="seg-toggle pc-choix" id="pc-choix" role="tablist" aria-label="Courbe affichée">' +
        '<button type="button" data-c="fc" class="actif">FC</button>' +
        '<button type="button" data-c="hrv">VFC</button>' +
        '<button type="button" data-c="resp">Resp.</button>' +
      "</div>" +
    "</div>" +
    '<div class="pc-stats" id="pc-stats"></div>' +
    '<div class="pc-graphe" id="pc-graphe" role="img" aria-label="Courbe de la nuit"></div>' +
    '<div class="pc-axe" id="pc-axe"><span>—</span><span>—</span><span>—</span><span>—</span></div>' +
    '<div class="pc-note" id="pc-note"></div>';
  const readouts = document.querySelector(".hero .readouts");
  if (readouts && readouts.parentNode) readouts.parentNode.insertBefore(bloc, readouts.nextSibling);

  const courbesEtat = { choix: "fc", nuit: null };
  try { const c = localStorage.getItem("hub.montre.courbe"); if (c && COURBES[c]) courbesEtat.choix = c; } catch (e) { /* stockage indisponible */ }

  function fmt(v, dec) {
    return v == null ? "—" : Number(v).toLocaleString("fr-FR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  }

  function majCourbes(n) {
    courbesEtat.nuit = n || null;
    const g = $("pc-graphe"), st = $("pc-stats"), note = $("pc-note"), axe = $("pc-axe");
    if (!g) return;
    document.querySelectorAll("#pc-choix button").forEach((b) =>
      b.classList.toggle("actif", b.getAttribute("data-c") === courbesEtat.choix));
    const def = COURBES[courbesEtat.choix];
    const total = (n && n.debut && n.fin) ? (new Date(n.fin) - new Date(n.debut)) / 1000 : 0;
    const pts = (n && n.courbes && n.courbes[courbesEtat.choix] || [])
      .filter((p) => p[0] >= 0 && p[0] <= total);
    // Axe horaire identique à celui de l'hypnogramme : les deux se lisent l'un sous l'autre.
    if (total > 0) {
      const o = { hour: "2-digit", minute: "2-digit" };
      const d0 = new Date(n.debut).getTime(), d1 = new Date(n.fin).getTime();
      const t = (f) => new Date(d0 + (d1 - d0) * f).toLocaleTimeString("fr-FR", o);
      axe.innerHTML = "<span>" + t(0) + "</span><span>" + t(1 / 3) + "</span><span>" + t(2 / 3) + "</span><span>" + t(1) + "</span>";
    } else {
      axe.innerHTML = "<span>—</span><span>—</span><span>—</span><span>—</span>";
    }
    if (!n || total <= 0 || pts.length < 2) {
      g.innerHTML = '<div class="pc-vide">' + (n ? VIDE[courbesEtat.choix] : "En attente de synchronisation.") + "</div>";
      st.textContent = "";
      note.textContent = "";
      return;
    }
    const s = (n.stats && n.stats[courbesEtat.choix]) || null;
    st.innerHTML = s
      ? "min <b>" + fmt(s.min, def.dec) + "</b> · moy <b>" + fmt(s.moy, def.dec) + "</b> · max <b>" + fmt(s.max, def.dec) + "</b> " + def.unite
      : "";
    note.textContent = NOTES[courbesEtat.choix];

    const vals = pts.map((p) => p[1]);
    let vmin = Math.min.apply(null, vals), vmax = Math.max.apply(null, vals);
    const marge = Math.max((vmax - vmin) * 0.12, def.dec ? 0.5 : 2);
    vmin -= marge; vmax += marge;
    const W = 1000, H = 130;
    const x = (sec) => sec / total * W;
    const y = (v) => H - (v - vmin) / (vmax - vmin) * H;
    // Trou de plus de 15 min entre deux mesures : la ligne s'interrompt (pas de valeur inventée).
    let d = "";
    pts.forEach((p, i) => {
      const saut = i === 0 || (p[0] - pts[i - 1][0]) > 900;
      d += (saut ? "M" : "L") + x(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1) + " ";
    });
    const moyY = s ? y(s.moy).toFixed(1) : null;
    g.innerHTML =
      '<svg viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none" aria-hidden="true">' +
        (moyY ? '<line x1="0" x2="' + W + '" y1="' + moyY + '" y2="' + moyY + '" stroke="var(--faint)" stroke-dasharray="4 5" stroke-width="1" vector-effect="non-scaling-stroke" opacity=".55"/>' : "") +
        '<path d="' + d + '" fill="none" stroke="' + def.coul + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>' +
        '<line id="pc-curseur" x1="0" x2="0" y1="0" y2="' + H + '" stroke="var(--muted)" stroke-width="1" vector-effect="non-scaling-stroke" visibility="hidden"/>' +
      "</svg>" +
      '<span class="pc-y haut">' + fmt(vmax - marge, def.dec) + "</span>" +
      '<span class="pc-y bas">' + fmt(vmin + marge, def.dec) + "</span>" +
      '<div class="pc-bulle" id="pc-bulle" hidden></div>';
    g.setAttribute("aria-label", def.lib + " pendant la nuit : de " + fmt(s && s.min, def.dec) + " à " + fmt(s && s.max, def.dec) + " " + def.unite);
  }

  // Lecture au doigt ou à la souris : valeur et heure du point le plus proche.
  function survol(ev) {
    const n = courbesEtat.nuit, g = $("pc-graphe");
    if (!n || !n.debut || !n.fin || !g) return;
    const total = (new Date(n.fin) - new Date(n.debut)) / 1000;
    const pts = (n.courbes && n.courbes[courbesEtat.choix] || []).filter((p) => p[0] >= 0 && p[0] <= total);
    const bulle = $("pc-bulle"), curseur = $("pc-curseur");
    if (!pts.length || !bulle || !curseur) return;
    const r = g.getBoundingClientRect();
    const f = Math.min(Math.max((ev.clientX - r.left) / r.width, 0), 1);
    const cible = f * total;
    let p = pts[0];
    for (const q of pts) if (Math.abs(q[0] - cible) < Math.abs(p[0] - cible)) p = q;
    const def = COURBES[courbesEtat.choix];
    const heure = new Date(new Date(n.debut).getTime() + p[0] * 1000)
      .toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    const px = p[0] / total;
    curseur.setAttribute("x1", (px * 1000).toFixed(1));
    curseur.setAttribute("x2", (px * 1000).toFixed(1));
    curseur.setAttribute("visibility", "visible");
    bulle.textContent = heure + " · " + fmt(p[1], def.dec) + " " + def.unite;
    bulle.style.left = Math.min(Math.max(px * 100, 12), 88) + "%";
    bulle.hidden = false;
  }
  function finSurvol() {
    const bulle = $("pc-bulle"), curseur = $("pc-curseur");
    if (bulle) bulle.hidden = true;
    if (curseur) curseur.setAttribute("visibility", "hidden");
  }

  function majTopbar(label, vert) {
    const l = $("topbar-sync-label"), dot = $("topbar-dot");
    if (l) { l.textContent = label; $("topbar-sync").title = label; }
    if (dot) {
      dot.style.background = vert ? "var(--frigo)" : "var(--faint)";
      dot.style.boxShadow = vert ? "0 0 0 3px color-mix(in srgb,var(--frigo) 18%,transparent)" : "none";
    }
  }

  let marques = [];

  // Sous le titre : ce qui manque pour la marque choisie, ou ce que fait la connexion.
  function expliquer() {
    const m = marques.find((x) => x.cle === $("montre-marque").value);
    $("montre-connect").hidden = !m || !m.configure;
    $("montre-sub").textContent = !m
      ? "Importe un fichier : export d'Apple Santé, ou tableau d'une ligne par jour. Les séances se déposent dans Séances (.fit, .gpx, .tcx)."
      : m.configure ? "Sommeil, pas et séances arriveront toutes les 3 heures, en lecture seule." : m.aide;
  }

  async function statut(complet) {
    let s;
    try { s = await (await fetch("/api/montre/status")).json(); }
    catch (e) { majTopbar("Montre hors ligne", false); return; }
    const etat = $("montre-etat"), sub = $("montre-sub"), choix = $("montre-marque");
    choix.hidden = s.connecte; $("montre-syncbtn").hidden = !s.connecte; $("montre-deco").hidden = !s.connecte;
    etat.classList.toggle("ok", s.connecte && !s.erreur);
    if (!s.connecte) {
      const avant = choix.value;
      marques = s.marques;
      choix.replaceChildren(...marques.concat([{ cle: "", nom: "Autre marque" }]).map((m) => new Option(m.nom, m.cle)));
      const prete = marques.find((m) => m.configure);
      choix.value = avant || (prete ? prete.cle : marques[0].cle);
      etat.textContent = "non connectée";
      expliquer();
      majTopbar("Montre non connectée", false);
      if (complet) await resume();            // des nuits ont pu arriver par fichier
      return;
    }
    $("montre-connect").hidden = true;
    etat.textContent = (s.erreur ? "à vérifier · " : "connectée · ") + (s.nom || "");
    sub.textContent = (s.erreur ? "⚠ " + s.erreur + " · " : "") + "Dernière synchro " + (ilYa(s.derniere_synchro) || "—");
    majTopbar("Montre · " + (ilYa(s.derniere_synchro) || "jamais"), !s.erreur);
    if (complet) await resume();
  }

  let _navPrec = null, _navSuiv = null;
  async function chargerNuit(date) {
    let d;
    try {
      const url = "/api/montre/nuit" + (date ? "?date=" + encodeURIComponent(date) : "");
      d = await (await fetch(url)).json();
    } catch (e) { return; }
    const n = d.nuit;
    const prev = $("h-prev"), next = $("h-next");
    if (!n) {
      $("h-sub").textContent = "— · en attente de synchronisation";
      prev.disabled = true; next.disabled = true;
      majCourbes(null);
      return;
    }
    const dObj = new Date(n.date + "T00:00:00");
    const court = dObj.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric" });
    const longue = dObj.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    // Titre : "Cette nuit" pour la plus récente, sinon la date courte
    $("h-lead").textContent = d.date_suivante ? court : "Cette nuit";
    // Sous-titre : heures de coucher/lever + date
    const o = { hour: "2-digit", minute: "2-digit" };
    let plage = "";
    if (n.debut && n.fin) {
      plage = new Date(n.debut).toLocaleTimeString("fr-FR", o) + " → "
            + new Date(n.fin).toLocaleTimeString("fr-FR", o) + " · ";
    }
    $("h-sub").textContent = plage + longue;
    // Score, durée, mesures
    $("h-score").innerHTML = (n.score != null ? Math.round(n.score) : "—") + "<small>/100</small>";
    $("h-duree").textContent = secEnHHMM(n.duree_s);
    $("h-hrv").innerHTML = (n.hrv_ms != null ? Math.round(n.hrv_ms) : "—") + "<small> ms</small>";
    $("h-fc").innerHTML = (n.fc_nocturne != null ? n.fc_nocturne : "—") + "<small> bpm</small>";
    $("h-resp").innerHTML = (n.freq_resp != null ? n.freq_resp.toLocaleString("fr-FR") : "—") + "<small> /min</small>";
    majHypno(n);
    majCourbes(n);
    // Durées par stade, à côté de la légende
    const dStade = (s) => {
      if (s == null) return "—";
      const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
      return h > 0 ? h + "h" + String(m).padStart(2, "0") : m + " min";
    };
    $("h-t-wake").textContent = dStade(n.wake_s);
    $("h-t-rem").textContent = dStade(n.rem_s);
    $("h-t-light").textContent = dStade(n.light_s);
    $("h-t-deep").textContent = dStade(n.deep_s);
    // Flèches : on mémorise les dates voisines réelles
    _navPrec = d.date_precedente; _navSuiv = d.date_suivante;
    prev.disabled = !_navPrec; next.disabled = !_navSuiv;
    document.querySelectorAll("#h-nuits button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.nuit === n.date ? "true" : "false"));
  }

  // Lot 42 : les sept dernières nuits en barres ; toucher une nuit l'affiche au-dessus.
  function nuits(sem) {
    const z = $("h-nuits"), max = Math.max.apply(null, sem.map((x) => x.duree_s || 0).concat([1]));
    if (!z) return;
    z.innerHTML = sem.map((x) => {
      const j = new Date(x.date + "T12:00:00");
      return '<button type="button" data-nuit="' + x.date + '" aria-pressed="false" aria-label="' + j.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }) + " : " + secEnHHMM(x.duree_s) +
        (x.score != null ? ", score " + Math.round(x.score) : "") + '"><b>' + secEnHHMM(x.duree_s) + '</b><i style="height:' + Math.round((x.duree_s || 0) / max * 96) + 'px"></i><span>' +
        j.toLocaleDateString("fr-FR", { weekday: "short" }).replace(".", "") + "</span><small>" + (x.score != null ? Math.round(x.score) : "—") + "</small></button>";
    }).join("");
    Anim.dessiner(z);
  }

  async function resume() {
    let d;
    try { d = await (await fetch("/api/montre/resume")).json(); } catch (e) { return; }

    if (d.sommeil_semaine) nuits(d.sommeil_semaine);
    await chargerNuit(null);

    // Lot 32 : moyenne des 7 dernières nuits sous le bandeau (la carte de la semaine est retirée).
    const z = $("h-semaine");
    if (z && d.sommeil_semaine && d.sommeil_semaine.length) {
      const sem = d.sommeil_semaine;
      const durs = sem.map((x) => (x.wake_s || 0) + (x.rem_s || 0) + (x.light_s || 0) + (x.deep_s || 0)).filter((v) => v > 0);
      const scores = sem.map((x) => x.score).filter((v) => v != null);
      if (durs.length) {
        const moy = Math.round(durs.reduce((a, v) => a + v, 0) / durs.length);
        const courte = Math.min.apply(null, durs);
        z.textContent = "7 dernières nuits : moyenne " + secEnHHMM(moy) + " · la plus courte " + secEnHHMM(courte) +
          (scores.length ? " · score moyen " + Math.round(scores.reduce((a, v) => a + v, 0) / scores.length) + "/100" : "");
        z.hidden = false;
      }
    }

    if (d.pas_jour != null) {
      $("montre-sub").textContent += " · " + frNum(d.pas_jour) + " pas aujourd'hui";
    }
  }

  function majHypno(n) {
    const bar = $("h-hypno"), axe = $("h-axis");
    if (!bar) return;
    const total = (n.debut && n.fin) ? (new Date(n.fin) - new Date(n.debut)) / 1000 : 0;
    if (!n.hypnogram || !n.hypnogram.length || total <= 0) {
      // Pas d'hypnogramme pour cette nuit : on n'affiche pas celui d'une autre nuit.
      bar.innerHTML = "";
      if (axe) axe.innerHTML = "<span>—</span><span>—</span><span>—</span><span>—</span>";
      return;
    }
    // Lot 42 : phases en escalier (éveillé en haut, profond en bas), dessin partagé avec l'accueil.
    Anim.remplacer(bar, Dessins.hypnogramme(n, window.innerWidth < 700 ? 120 : 180));
    // Axe horaire : début, 1/3, 2/3, fin
    if (axe) {
      const o = { hour: "2-digit", minute: "2-digit" };
      const d0 = new Date(n.debut).getTime(), d1 = new Date(n.fin).getTime();
      const t = (f) => new Date(d0 + (d1 - d0) * f).toLocaleTimeString("fr-FR", o);
      axe.innerHTML = "<span>" + t(0) + "</span><span>" + t(1 / 3) + "</span><span>" + t(2 / 3) + "</span><span>" + t(1) + "</span>";
    }
  }

  async function connecter() {
    try {
      const r = await fetch("/api/montre/connecter?marque=" + encodeURIComponent($("montre-marque").value));
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      if (d.url) window.location.href = d.url;
      else statut(false);
    } catch (e) { $("montre-sub").textContent = "Connexion impossible : " + e.message; }
  }

  async function synchroniser() {
    const b = $("montre-syncbtn"); const t = b.textContent;
    b.textContent = "Synchro…"; b.disabled = true;
    try { await fetch("/api/montre/sync", { method: "POST" }); } catch (e) { /* ignore */ }
    b.textContent = t; b.disabled = false;
    statut(true);
  }

  async function deconnecter() {
    if (!confirm("Déconnecter la montre ? Les données déjà reçues restent dans le hub.")) return;
    try { await fetch("/api/montre", { method: "DELETE" }); } catch (e) { /* silencieux */ }
    statut(false);
  }

  const nb = (n, un, plusieurs) => n + " " + (n > 1 ? plusieurs || un + "s" : un);

  async function importer() {
    const champ = $("montre-fichier"), b = $("montre-importer");
    if (!champ.files.length) return;
    const corps = new FormData(); corps.append("fichier", champ.files[0]);
    b.disabled = true; $("montre-sub").textContent = "Lecture du fichier…";
    let message;
    try {
      const r = await fetch("/api/montre/fichier", { method: "POST", body: corps });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      message = "Importé : " + [d.nuits != null ? nb(d.nuits, "nuit") : "", nb(d.jours, "jour"), d.seances != null ? nb(d.seances, "séance") : ""].filter(Boolean).join(", ") +
        (d.nb_refusees ? " · " + nb(d.nb_refusees, "ligne refusée", "lignes refusées") + ", la première : " + d.refusees[0].raison : "") + ".";
      await statut(true);
    } catch (e) { message = "Import impossible : " + e.message; }
    b.disabled = false; champ.value = ""; $("montre-sub").textContent = message;
  }

  $("montre-marque").addEventListener("change", expliquer);
  $("montre-connect").addEventListener("click", connecter);
  $("montre-syncbtn").addEventListener("click", synchroniser);
  $("montre-deco").addEventListener("click", deconnecter);
  $("montre-importer").addEventListener("click", () => $("montre-fichier").click());
  $("montre-fichier").addEventListener("change", importer);
  $("h-prev").addEventListener("click", () => { if (_navPrec) chargerNuit(_navPrec); });
  $("h-next").addEventListener("click", () => { if (_navSuiv) chargerNuit(_navSuiv); });
  if ($("h-nuits")) $("h-nuits").addEventListener("click", (ev) => { const b = ev.target.closest("[data-nuit]"); if (b) chargerNuit(b.dataset.nuit); });
  if ($("pc-choix")) {
    $("pc-choix").addEventListener("click", (ev) => {
      const b = ev.target.closest("button[data-c]");
      if (!b) return;
      courbesEtat.choix = b.getAttribute("data-c");
      try { localStorage.setItem("hub.montre.courbe", courbesEtat.choix); } catch (e) { /* stockage indisponible */ }
      majCourbes(courbesEtat.nuit);
    });
    $("pc-graphe").addEventListener("pointermove", survol);
    $("pc-graphe").addEventListener("pointerdown", survol);
    $("pc-graphe").addEventListener("pointerleave", finSurvol);
  }
  // Pastille de la barre du haut : tout de suite (léger).
  // Données complètes : à la première ouverture du secteur Santé.
  statut(false);
  Hub.auChargement("sante", () => statut(true));
})();
