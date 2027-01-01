/* =========================================================
   m.js — version téléphone du hub (/m)
   Mêmes API que le dashboard, aucune donnée gardée sur le téléphone
   (seule la page ouverte est retenue). Lot 42 : cinq boutons en bas (Jour · Sport ·
   ＋ Ajouter · Navi · Tout) ; Agenda, Cuisine, Documents et Livres s'ouvrent depuis « Tout »,
   depuis l'accueil ou depuis « Ajouter ». Le bouton retour du téléphone revient en arrière. Tout texte venu des données est échappé ; les réponses
   de Navi passent par marked + DOMPurify (aucune image ni ressource externe).
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  const nb = (v, dec) => v == null || isNaN(v) ? "—" : Number(v).toLocaleString("fr-FR", { minimumFractionDigits: dec || 0, maximumFractionDigits: dec || 0 });
  const qte = (v) => v == null || isNaN(v) ? "—" : Number(v).toLocaleString("fr-FR", { maximumFractionDigits: 3 });
  const quantite = (o) => qte(o.quantite) + (o.unite ? " " + (o.unite === "unité" && o.quantite > 1 ? "unités" : o.unite) : "");
  const ICONES = { course: "🏃", velo: "🚴", natation: "🏊", autre: "⏱" };
  const LIB_SPORT = { course: "Course", velo: "Vélo", natation: "Natation", autre: "Autre" };
  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function hm(s) {
    if (s == null) return "—";
    const m = Math.round(s / 60);
    return m < 60 ? m + " min" : Math.floor(m / 60) + "h" + String(m % 60).padStart(2, "0");
  }
  function jourLong(isoJ) {
    const d = new Date(isoJ + "T12:00:00"), auj = iso(new Date()), dem = iso(new Date(Date.now() + 86400000));
    if (isoJ === auj) return "Aujourd'hui";
    if (isoJ === dem) return "Demain";
    const s = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  function heureDe(isoDT) { return new Date(isoDT).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }); }

  // ------------------------------------------------------------------ réseau
  async function api(url, options) {
    let r = null;
    const lecture = !options || !options.method || options.method === "GET";
    // Lot 45 : le hub redémarre, ou le réseau a coupé un instant : une lecture est redemandée une fois.
    const passagere = (x) => x.status === 502 || x.status === 504 || (x.status === 503 && x.headers.has("Retry-After"));
    try { r = await fetch(url, options); } catch (e) { /* redemandé ci-dessous si c'est une lecture */ }
    if (lecture && (!r || passagere(r))) {
      await new Promise((ok) => setTimeout(ok, 1500));
      try { r = await fetch(url, options); } catch (e) { r = null; }
    }
    if (!r) throw new Error("Hub injoignable (VPN actif ?)");
    if (r.status === 401) { location.href = "/login?suite=/m/"; throw new Error("Session expirée"); }
    let d = null;
    try { d = await r.json(); } catch (e) { /* réponse sans JSON */ }
    if (!r.ok) throw new Error(d && typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }
  const envoyerJSON = (url, methode, corps) =>
    api(url, { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps || {}) });

  let minuterieToast = null;
  function toast(t, err) {
    const z = $("m-toast");
    z.textContent = t; z.className = "m-toast" + (err ? " err" : ""); z.hidden = false;
    clearTimeout(minuterieToast);
    minuterieToast = setTimeout(() => { z.hidden = true; }, err ? 4500 : 2200);
  }

  // ------------------------------------------------------------------ courbe SVG simple
  function courbe(points, couleur, dec) {
    // points : [[x, y], ...] ; trous (> 3 fois l'écart médian) laissés vides
    const p = (points || []).filter((q) => q[1] != null && !isNaN(q[1]));
    if (p.length < 2) return '<div class="m-vide">Pas de données</div>';
    const xs = p.map((q) => q[0]), ys = p.map((q) => q[1]);
    const x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs);
    let y0 = Math.min.apply(null, ys), y1 = Math.max.apply(null, ys);
    const marge = Math.max((y1 - y0) * 0.1, 1);
    y0 -= marge; y1 += marge;
    const W = 1000, H = 110, X = (v) => (v - x0) / ((x1 - x0) || 1) * W, Y = (v) => H - (v - y0) / (y1 - y0) * H;
    const pas = xs.slice(1).map((v, i) => v - xs[i]).sort((a, b) => a - b);
    const trou = (pas[Math.floor(pas.length / 2)] || 1) * 3;
    let d = "";
    p.forEach((q, i) => { d += (i === 0 || q[0] - p[i - 1][0] > trou ? "M" : "L") + X(q[0]).toFixed(1) + " " + Y(q[1]).toFixed(1) + " "; });
    return '<div class="m-courbe"><svg viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<path d="' + d + '" fill="none" stroke="' + couleur + '" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>' +
      '<span class="y h">' + nb(y1 - marge, dec) + '</span><span class="y b">' + nb(y0 + marge, dec) + "</span></div>";
  }

  // ================================================================== SPORT
  const sport = { filtre: "", seances: [] };
  function allure(s) {
    const v = s.vitesse_moy;
    if (s.sport === "course" && v) { const sec = 1000 / v; return Math.floor(sec / 60) + "'" + String(Math.round(sec % 60)).padStart(2, "0") + '"/km'; }
    if (s.sport === "natation" && s.allure_100m_s) { const a = s.allure_100m_s; return Math.floor(a / 60) + "'" + String(Math.round(a % 60)).padStart(2, "0") + '"/100 m'; }
    return v ? nb(v * 3.6, 1) + " km/h" : "";
  }

  async function chargerSport() {
    const haut = $("sp-haut");
    Ressenti.aNoter($("sp-ressenti"), chargerSport);          // lot 60
    const [liste, nutri, meteo, tend] = await Promise.allSettled([
      api("/api/sport/seances?limite=60"), api("/api/nutrition/jour"), api("/api/meteo"), api("/api/sport/tendances?jours=42")]);
    // En-tête : forme, charge du jour, séances prévues avec leur météo
    let h = "";
    const f = tend.status === "fulfilled" && tend.value && tend.value.forme && tend.value.forme.dernier;
    const ch = nutri.status === "fulfilled" && nutri.value ? nutri.value.charge : null;
    h += '<div class="m-chiffres">' +
      '<div class="m-chiffre"><div class="k">Forme (CTL)</div><div class="v">' + (f ? nb(f.ctl) : "—") + "</div></div>" +
      '<div class="m-chiffre"><div class="k">Fatigue (ATL)</div><div class="v">' + (f ? nb(f.atl) : "—") + "</div></div>" +
      '<div class="m-chiffre"><div class="k">Fraîcheur</div><div class="v">' + (f && f.forme_pct != null ? nb(f.forme_pct) + "<small> %</small>" : "—") + "</div></div></div>";
    if (ch) h += '<div class="m-petit" style="margin-top:10px">Charge du jour : <b>' + esc(ch.libelle) + "</b> · " + hm(ch.minutes * 60) + " de séance</div>";
    const sc = meteo.status === "fulfilled" && meteo.value ? (meteo.value.seances || []).slice(0, 4) : [];
    if (sc.length) {
      h += '<div class="m-courbe-titre">Séances prévues</div>';
      h += sc.map((s) => {
        const m = s.meteo;
        return '<div class="sp-prevue">' + (ICONES[s.sport] || "⏱") + " <b>" + esc(jourLong(s.jour)) + (s.heure ? " " + esc(s.heure) : "") +
          "</b> · " + esc(s.titre) + "<br><span class=\"m-petit\">" +
          (m ? esc(m.icone + " " + nb(m.t_min) + (m.t_max !== m.t_min ? "–" + nb(m.t_max) : "") + " °C · vent " + nb(m.vent_max) + " km/h" +
                   (m.pluie_proba ? " · pluie " + m.pluie_proba + " %" : "")) : "météo indisponible") + "</span>" +
          (m && m.attention && m.attention.length ? ' <span class="att m-petit">⚠ ' + esc(m.attention.join(", ")) + "</span>" : "") + "</div>";
      }).join("");
    }
    haut.innerHTML = h;
    if (liste.status === "fulfilled") { sport.seances = liste.value.seances || []; afficherSeances(); }
    else $("sp-liste").innerHTML = '<div class="m-vide">' + esc(liste.reason.message) + "</div>";
  }

  function afficherSeances() {
    const l = sport.seances.filter((s) => !sport.filtre || s.sport === sport.filtre);
    if (!l.length) { $("sp-liste").innerHTML = '<div class="m-vide">Aucune séance.</div>'; return; }
    let jour = "", html = "";
    l.forEach((s) => {
      const j = s.debut ? iso(new Date(s.debut)) : "";
      if (j !== jour) { jour = j; html += '<div class="sp-jour">' + esc(j ? jourLong(j) : "Sans date") + "</div>"; }
      const morceaux = [s.debut ? heureDe(s.debut) : "", s.fc_moy ? "FC " + nb(s.fc_moy) : "", s.d_plus ? "D+ " + nb(s.d_plus) + " m" : "",
                        s.puissance_moy ? nb(s.puissance_moy) + " W" : "", s.kcal ? nb(s.kcal) + " kcal" : "", Ressenti.texte(s)].filter(Boolean);
      html += '<button type="button" class="sp-carte" data-seance="' + Number(s.id) + '">' +
        '<span class="sp-ic">' + (ICONES[s.sport] || "⏱") + "</span>" +
        '<span class="sp-info"><span class="sp-t">' + esc(s.sport_libelle || LIB_SPORT[s.sport] || "Séance") + (s.sous_sport ? " · " + esc(s.sous_sport) : "") + "</span>" +
        '<span class="sp-m" style="display:block">' + esc(morceaux.join(" · ")) + "</span></span>" +
        '<span class="sp-v"><b>' + (s.distance_m ? nb(s.distance_m / 1000, 1) + " km" : "—") + "</b><br>" + hm(s.duree_mouvement_s) +
        (allure(s) ? "<br>" + esc(allure(s)) : "") + "</span></button>";
    });
    $("sp-liste").innerHTML = html;
  }

  async function ouvrirSeance(id) {
    ouvrirFeuille("Séance", '<div class="m-vide">Chargement…</div>');
    let s;
    try { s = await api("/api/sport/seances/" + id); }
    catch (e) { $("m-feuille-corps").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    const r = s.resume || {};
    $("m-feuille-titre").textContent = (ICONES[s.sport] || "") + " " + (s.sport_libelle || "Séance") + (s.debut ? " · " + jourLong(iso(new Date(s.debut))) + " " + heureDe(s.debut) : "");
    const ch = (k, v) => '<div class="m-chiffre"><div class="k">' + k + '</div><div class="v">' + v + "</div></div>";
    let h = '<div class="m-chiffres">' +
      ch("Distance", s.distance_m ? nb(s.distance_m / 1000, 2) + "<small> km</small>" : "—") +
      ch("En mouvement", hm(s.duree_mouvement_s)) +
      ch(s.sport === "course" ? "Allure" : s.sport === "natation" ? "Allure" : "Vitesse", esc(allure(s) || "—")) +
      ch("FC moy / max", (r.fc_moy ? nb(r.fc_moy) : "—") + "<small> / " + (r.fc_max ? nb(r.fc_max) : "—") + "</small>") +
      ch("D+", r.d_plus != null ? nb(r.d_plus) + "<small> m</small>" : "—") +
      ch("Calories", s.kcal != null ? nb(s.kcal) : (r.kcal_calculees ? nb(r.kcal_calculees) + "<small> calc.</small>" : "—"));
    if (r.puissance_moy) h += ch("Puissance moy", nb(r.puissance_moy) + "<small> W</small>") + ch("NP", r.puissance_np ? nb(r.puissance_np) + "<small> W</small>" : "—") + ch("Cadence", r.cadence_moy ? nb(r.cadence_moy) : "—");
    if (s.charge_cardio != null) h += ch("Charge de la montre", nb(s.charge_cardio));
    h += "</div>";
    const c = s.courbes;
    if (c && c.tm) {
      const pts = (k) => c.tm.map((t, i) => [t, c[k] ? c[k][i] : null]);
      if (c.fc && c.fc.some((v) => v != null)) h += '<div class="m-courbe-titre">Fréquence cardiaque</div>' + courbe(pts("fc"), "#d95926", 0);
      if (c.pw) h += '<div class="m-courbe-titre">Puissance (W, lissée)</div>' + courbe(pts("pw"), "#199e70", 0);
      else if (c.vit && c.vit.some((v) => v != null)) {
        h += '<div class="m-courbe-titre">Vitesse (km/h)</div>' + courbe(c.tm.map((t, i) => [t, c.vit[i] != null ? c.vit[i] * 3.6 : null]), "#3987e5", 1);
      }
      if (c.alt) h += '<div class="m-courbe-titre">Altitude (m)</div>' + courbe(pts("alt"), "#8C9BAB", 0);
    }
    const tours = s.splits || s.tours;
    if (tours && tours.length) {
      h += '<div class="m-courbe-titre">' + (s.splits ? "Kilomètres" : "Tours") + "</div>" + tours.slice(0, 60).map((t, i) =>
        '<div class="sp-prevue m-mono">' + (i + 1) + " · " + (t.distance_m ? nb(t.distance_m / 1000, 2) + " km · " : "") + hm(t.duree_s) +
        (t.fc_moy ? " · FC " + nb(t.fc_moy) : "") + "</div>").join("");
    }
    if ((s.avertissements || []).length) h += '<div class="m-petit att" style="margin-top:10px">⚠ ' + s.avertissements.map(esc).join("<br>⚠ ") + "</div>";
    // Fichier .fit d'origine : téléchargement. (Pas de bouton « Partager » : Chrome n'autorise le partage
    // que d'une liste fermée de types — images, PDF, texte, audio, vidéo — et refuse les .fit.)
    h += '<div class="m-ligne" style="margin-top:14px"><a class="m-btn m-lien-btn" href="/api/sport/seances/' + Number(s.id) + '/fichier" download>Télécharger le fichier</a>' +
      "</div>";
    h += '<div class="m-petit" style="margin-top:12px"><a href="/#sante/seances" style="color:var(--muted)">Analyse complète (carte, records) dans le hub complet ↗</a></div>';
    $("m-feuille-corps").innerHTML = h;
    // Lot 60 : le ressenti, sous les chiffres. À la fermeture, la liste montre les nouvelles notes.
    const rs = Ressenti.choix(s, { efforts: s.efforts, formes: s.formes }, (v) => {
      const x = sport.seances.find((y) => y.id === s.id);
      if (x) { Object.assign(x, v); afficherSeances(); }
      Ressenti.aNoter($("sp-ressenti"), chargerSport);
    });
    rs.classList.add("sp-ressenti");
    $("m-feuille-corps").querySelector(".m-chiffres").after(rs);
  }

  // ================================================================== NAVI
  const navi = { moteur: null, conv: null, ctrl: null, maj: null, choisiNouvelle: false };
  const INTERDITS = ["img", "picture", "source", "video", "audio", "iframe", "frame", "object", "embed", "svg", "math",
    "form", "input", "button", "textarea", "select", "style", "link", "meta", "base"];
  function md(texte) {
    if (window.marked && window.DOMPurify) {
      try {
        const propre = window.DOMPurify.sanitize(window.marked.parse(String(texte || ""), { breaks: true, gfm: true }),
          { FORBID_TAGS: INTERDITS, FORBID_ATTR: ["style", "srcset", "src"] });
        const d = document.createElement("div");
        d.innerHTML = propre;
        d.querySelectorAll("a").forEach((a) => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
        return d.innerHTML;
      } catch (e) { /* texte brut ci-dessous */ }
    }
    return esc(texte).replace(/\n/g, "<br>");
  }
  const LIB_OUTILS = { resume_du_jour: "📋 Résumé", sante: "❤️ Santé", sport: "🏃 Sport", cuisine: "🍽 Cuisine", meteo: "🌤 Météo",
    finance: "💶 Finance", maison: "🏠 Maison", contacts: "👥 Contacts", agenda: "📅 Agenda", veille: "📰 Veille",
    rechercher: "🔎 Recherche", lire_note: "📄 Note", ouvrir_fiches: "📚 Fiches", verifier_notes: "🧹 Ses notes",
    noter_depense: "💶 Dépense", ranger_depense: "💶 Rangement", regler_budget: "💶 Budget", suivre_abonnement: "💶 Abonnement", creer_categorie: "💶 Catégorie", ajouter_courses: "🛒 Courses", cocher_courses: "🛒 Courses", modifier_frigo: "🧊 Frigo", noter_repas: "🍽 Repas", noter_eau: "💧 Eau", creer_recette: "📖 Recette",
    menu: "🍽 Menu", changer_menu: "🍽 Menu", ajouter_evenement: "📅 Agenda", modifier_evenement: "📅 Agenda", silence_rappels: "🔕 Rappels", objectif_sport: "🎯 Objectif",
    type_semaine: "🗓 Semaine", noter_seance: "🏁 Séance" };
  function fil() { return $("nv-fil"); }
  function descendre() { const f = fil(); f.scrollTop = f.scrollHeight; }
  function accueilNavi() {
    fil().innerHTML = '<div class="nv-accueil"><b>Navi</b> lit ton hub (sport, sommeil, agenda, calories, météo…) et te répond en anglais.<br>' +
      "Elle écrit aussi dans ton agenda, ta cuisine et ton sport : « Annuler » remet comme avant. Pour supprimer, elle te demande.</div>";
  }
  function bulle(role, html, erreur) {
    const b = document.createElement("div");
    b.className = "nv-bulle " + role + (erreur ? " erreur" : "");
    if (role === "user") b.textContent = html;
    else b.innerHTML = '<div class="nv-outils"></div><div class="md">' + (html || "") + '</div><div class="nv-props"></div><div class="nv-meta" hidden></div>';
    fil().appendChild(b);
    return b;
  }
  function puceOutil(b, nom, classe, texte) {
    const s = document.createElement("span");
    s.className = "nv-outil" + (classe ? " " + classe : "");
    s.textContent = texte || LIB_OUTILS[nom] || ("🔧 " + nom);
    b.querySelector(".nv-outils").appendChild(s);
  }
  // Ce que Navi a écrit directement, avec « Annuler » (lot 72).
  function fait(zone, e) {
    const l = document.createElement("div"), t = document.createElement("span"), x = document.createElement("button");
    l.className = "nv-fait"; t.textContent = "✎ " + e.texte;
    x.type = "button"; x.className = "m-btn petit secondaire"; x.textContent = "Annuler"; x.setAttribute("aria-label", "Annuler : " + e.texte);
    l.appendChild(t);
    const fini = () => { x.remove(); l.classList.add("annule"); t.textContent += " · annulé"; };
    if (e.annulee) fini(); else l.appendChild(x);
    x.addEventListener("click", async () => {
      x.disabled = true;
      try { await api("/api/navi/faits/" + e.action + "/annuler", { method: "POST" }); fini(); }
      catch (err) { x.disabled = false; toast(err.message, true); }
    });
    zone.appendChild(l);
  }
  function ecriture(b, e) {
    if (e.action) fait(b.querySelector(".nv-props"), e);
    else puceOutil(b, "", "ecrit", "✎ " + (e.texte || e.chemin || "écrit"));
  }
  const STATUTS = { en_attente: "en attente", acceptee: "✓ acceptée", refusee: "✗ refusée", echec: "⚠ échec", expiree: "expirée" };
  function proposition(b, p, verifier) {
    const c = document.createElement("div");
    c.className = "nv-prop";
    c.innerHTML = '<div class="t"></div><pre></pre><div class="m-ligne"><button type="button" class="m-btn petit ok">Accepter</button>' +
      '<button type="button" class="m-lien non">Refuser</button><span class="m-petit st"></span></div>';
    c.querySelector(".t").textContent = "📝 " + (p.resume || "Proposition n°" + p.id);
    c.querySelector("pre").textContent = p.apercu || "";
    if (!p.apercu) c.querySelector("pre").hidden = true;
    const st = c.querySelector(".st");
    const fixer = (s, detail) => { st.textContent = (STATUTS[s] || s) + (detail ? " · " + detail : ""); c.querySelectorAll("button").forEach((x) => { x.hidden = s !== "en_attente"; x.disabled = false; }); };
    const decider = async (action) => {
      c.querySelectorAll("button").forEach((x) => { x.disabled = true; });
      try {
        const d = await api("/api/propositions/" + p.id + "/" + action, { method: "POST" });
        if (action === "refuser") fixer("refusee"); else fixer(d.statut || "acceptee", d.ok === false ? (d.resultat || "").slice(0, 120) : "");
        if (vue === "jour") chargerJour();
      } catch (e) { st.textContent = e.message; c.querySelectorAll("button").forEach((x) => { x.disabled = false; }); }
    };
    c.querySelector(".ok").addEventListener("click", () => decider("accepter"));
    c.querySelector(".non").addEventListener("click", () => decider("refuser"));
    fixer("en_attente");
    b.querySelector(".nv-props").appendChild(c);
    if (verifier) api("/api/propositions/" + p.id).then((d) => { if (d && d.statut) fixer(d.statut); }).catch(() => fixer("expiree"));
  }

  async function chargerConversations(choix) {
    let l = [];
    try { l = await api("/api/navi/conversations"); } catch (e) { toast(e.message, true); }
    const sel = $("nv-convs");
    sel.innerHTML = '<option value="">— Nouvelle conversation —</option>' + l.slice(0, 40).map((c) =>
      '<option value="' + Number(c.id) + '">' + esc(c.titre) + "</option>").join("");
    sel.value = choix ? String(choix) : (navi.conv ? String(navi.conv) : "");
    return l;
  }
  // Lot 32 : l'onglet Navi suit ce qui a été écrit sur le PC. À l'ouverture de l'onglet (ou au
  // retour dans l'appli), la liste est relue ; la conversation ouverte est rechargée si elle a
  // changé ; sans conversation ouverte, la dernière active (moins de 12 h) est reprise.
  // Lot 43 : « Répondre avec » la Navi locale ou le modèle choisi dans le hub complet (Navi > Moteur).
  async function chargerMoteur() {
    let d;
    try { d = await api("/api/navi/agent"); } catch (e) { return; }
    const s = $("nv-moteur");
    s.textContent = "";
    s.add(new Option("Navi locale (PC de jeu)", "local"));
    s.add(new Option(d.modele + (d.en_ligne ? " (en ligne)" : " (chez moi)"), "agent"));
    s.value = navi.moteur = d.moteur;
    s.parentElement.hidden = !d.configure || d.tout;       // lot 79 : Claude gère tout, plus de choix à faire
  }
  document.addEventListener("hub:tout", chargerMoteur);
  async function suivreNavi() {
    if (navi.ctrl) return;
    chargerMoteur();
    window.HubTout.charger();
    const l = await chargerConversations();
    if (navi.ctrl) return;
    if (navi.conv) {
      const c = l.find((x) => x.id === navi.conv);
      if (!c) return;
      if (!navi.maj) navi.maj = c.maj_le;
      else if (c.maj_le !== navi.maj) ouvrirConversation(navi.conv, true);
      return;
    }
    if (navi.choisiNouvelle) return;          // « Nouvelle conversation » choisie à la main
    const recente = l[0];
    if (recente && Date.now() - new Date(recente.maj_le).getTime() < 12 * 3600 * 1000) {
      $("nv-convs").value = String(recente.id);
      ouvrirConversation(recente.id);
    }
  }
  async function ouvrirConversation(id, silencieux) {
    if (navi.ctrl) return;
    navi.conv = id || null;
    navi.maj = null;
    if (!id) { accueilNavi(); return; }
    let c;
    try { c = await api("/api/navi/conversations/" + id); } catch (e) { if (!silencieux) toast(e.message, true); return; }
    if (navi.ctrl || navi.conv !== c.id) return;
    navi.maj = c.maj_le || null;
    fil().innerHTML = "";
    c.messages.forEach((m) => {
      if (m.role === "user") { bulle("user", m.contenu); return; }
      const b = bulle("assistant", m.erreur ? esc(m.contenu) : md(m.contenu), m.erreur);
      (m.outils || []).forEach((o) => {
        if (LIB_OUTILS[o.nom]) puceOutil(b, o.nom);
        (o.ecritures || []).forEach((e) => ecriture(b, e));
        (o.propositions || []).forEach((p) => proposition(b, p, true));
      });
    });
    if (!c.messages.length) accueilNavi();
    descendre();
  }
  function boutonsNavi(occupe) { $("nv-envoyer").hidden = occupe; $("nv-stop").hidden = !occupe; }

  async function envoyerNavi() {
    const champ = $("nv-texte"), texte = champ.value.trim();
    if (!texte || navi.ctrl) return;
    if (fil().querySelector(".nv-accueil")) fil().innerHTML = "";
    bulle("user", texte);
    champ.value = ""; champ.style.height = "";
    const b = bulle("assistant", '<span class="nv-attente"><i></i><i></i><i></i></span>');
    const zone = b.querySelector(".md");
    descendre();
    navi.ctrl = new AbortController();
    boutonsNavi(true);
    let acc = "", fini = false;
    try {
      const r = await fetch("/api/navi/message", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation_id: navi.conv, texte: texte, moteur: navi.moteur || undefined }), signal: navi.ctrl.signal });
      if (r.status === 401) { location.href = "/login?suite=/m/"; return; }
      if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) { /* vide */ } throw new Error(d.detail || "Erreur " + r.status); }
      const lecteur = r.body.getReader(), dec = new TextDecoder();
      let tampon = "";
      for (;;) {
        const { value, done } = await lecteur.read();
        if (done) break;
        tampon += dec.decode(value, { stream: true });
        let i;
        while ((i = tampon.indexOf("\n")) >= 0) {
          const ligne = tampon.slice(0, i).trim();
          tampon = tampon.slice(i + 1);
          if (!ligne) continue;
          let ev; try { ev = JSON.parse(ligne); } catch (e) { continue; }
          if (ev.type === "conversation") { if (navi.conv !== ev.id) { navi.conv = ev.id; chargerConversations(ev.id); } }
          else if (ev.type === "outil") { if (LIB_OUTILS[ev.nom]) puceOutil(b, ev.nom); }
          else if (ev.type === "ecriture") { ecriture(b, ev); descendre(); }
          else if (ev.type === "proposition") { proposition(b, ev, false); descendre(); }
          else if (ev.type === "efface") { acc = ev.garde || ""; zone.innerHTML = acc ? md(acc) : '<span class="nv-attente"><i></i><i></i><i></i></span>'; }
          else if (ev.type === "texte") { acc += ev.t; zone.innerHTML = md(acc); descendre(); }
          else if (ev.type === "avertissement") toast(ev.message, true);
          else if (ev.type === "interrompu") { fini = true; acc += "\n\n…(interrompu)"; }
          else if (ev.type === "fin") {
            fini = true;
            const meta = b.querySelector(".nv-meta");
            meta.textContent = [(ev.en_ligne ? "☁ " : "") + (ev.modele || ""), ev.duree_ms ? nb(ev.duree_ms / 1000, 1) + " s" : ""].filter(Boolean).join(" · ");
            meta.hidden = false;
          } else if (ev.type === "erreur") {
            fini = true;
            if (!acc) { b.classList.add("erreur"); zone.textContent = ev.message; } else toast(ev.message, true);
          }
        }
      }
      if (acc) zone.innerHTML = md(acc);
      if (!fini && !acc) { b.classList.add("erreur"); zone.textContent = "Réponse interrompue."; }
    } catch (e) {
      if (e.name === "AbortError") zone.innerHTML = acc ? md(acc + "\n\n…(interrompu)") : "<em>(interrompu)</em>";
      else { b.classList.add("erreur"); zone.textContent = e.message; if (!acc) champ.value = texte; }
    } finally {
      navi.ctrl = null;
      navi.maj = null;          // à jour : la nouvelle date sera relevée au prochain suivi
      boutonsNavi(false);
      descendre();
    }
  }

  // ================================================================== AGENDA
  // Deux événements sur le même créneau, 7 prochains jours (lot 72).
  async function conflits(corps) {
    let d;
    try { d = corps ? await envoyerJSON("/api/agenda/conflits/normal", "POST", corps) : await api("/api/agenda/conflits"); }
    catch (e) { if (corps) toast(e.message, true); return; }
    const dit = (x) => "« " + x.titre + " » (" + x.calendrier + ", " + x.debut + "–" + x.fin + (x.fin_supposee ? ", fin supposée" : "") + ")";
    $("ag-conflits").innerHTML = d.conflits.map((c) => '<div class="m-bloc ag-conflit"><div class="ag-t">⚠ ' + esc(jourLong(c.jour)) + '</div><div class="ag-d">' + esc(dit(c.a) + " et " + dit(c.b)) + "</div>" +
      '<div class="m-ligne"><button type="button" class="m-btn petit secondaire" data-normal="' + esc(c.cle) + '">C\'est normal</button>' +
      '<button type="button" class="m-btn petit secondaire" data-normal="' + esc(c.cle) + '" data-toujours>Toujours normal</button></div></div>').join("");
  }
  async function chargerAgenda() {
    conflits();
    const auj = new Date(), fin = new Date(Date.now() + 21 * 86400000);
    const mois = [[auj.getFullYear(), auj.getMonth() + 1]];
    if (fin.getMonth() !== auj.getMonth()) mois.push([fin.getFullYear(), fin.getMonth() + 1]);
    let evs = [], meteo = null;
    const attenteMeteo = api("/api/meteo").catch(() => null);        // en même temps que l'agenda
    try {
      const res = await Promise.all(mois.map(([a, m]) => api("/api/agenda/mois?annee=" + a + "&mois=" + m)));
      evs = [].concat.apply([], res);
    } catch (e) { $("ag-liste").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    meteo = await attenteMeteo;
    const deb = iso(auj), lim = iso(fin);
    evs = evs.filter((e) => e.jour >= deb && e.jour <= lim);
    const vus = new Set();
    evs = evs.filter((e) => { const k = e.id + "|" + e.jour; if (vus.has(k)) return false; vus.add(k); return true; });
    evs.sort((a, b) => (a.jour + (a.heure || "")).localeCompare(b.jour + (b.heure || "")));
    const meteoJour = {}, meteoSeance = {};
    if (meteo) {
      (meteo.jours || []).forEach((j) => { meteoJour[j.jour] = j; });
      (meteo.seances || []).forEach((s) => { meteoSeance[s.jour + "|" + (s.heure || "") + "|" + s.titre] = s.meteo; });
    }
    if (!evs.length) { $("ag-liste").innerHTML = '<div class="m-vide">Rien dans les 3 prochaines semaines.</div>'; return; }
    let jour = "", html = "";
    evs.forEach((e) => {
      if (e.jour !== jour) {
        jour = e.jour;
        const mj = meteoJour[jour];
        html += '<div class="ag-jour">' + esc(jourLong(jour)) + (mj ? "<small>" + esc(mj.icone + " " + nb(mj.t_min) + "–" + nb(mj.t_max) + " °C") + "</small>" : "") + "</div>";
      }
      const ms = meteoSeance[e.jour + "|" + (e.heure || "") + "|" + e.titre];
      const couleur = /^#[0-9a-fA-F]{6}$/.test(e.couleur || "") ? e.couleur : "#4FC3A1";
      const details = [e.lieu, e.calendrier, e.debut && e.fin ? "jour " + e.jour_index + "/" + e.jour_total : ""].filter(Boolean).join(" · ");
      html += '<div class="ag-ev" style="--ev:' + couleur + '"><span class="ag-h">' + esc(e.heure || "journée") + (e.heure && e.heure_fin ? "<small>" + esc(e.heure_fin) + "</small>" : "") + "</span>" +
        '<div><div class="ag-t">' + esc(e.titre) + "</div>" + (details ? '<div class="ag-d">' + esc(details) + "</div>" : "") +
        (ms ? '<div class="ag-d">' + esc(ms.icone + " " + nb(ms.t_min) + " °C · vent " + nb(ms.vent_max) + " km/h" + (ms.pluie_proba ? " · pluie " + ms.pluie_proba + " %" : "")) +
              (ms.attention && ms.attention.length ? ' <span class="att">⚠ ' + esc(ms.attention.join(", ")) + "</span>" : "") + "</div>" : "") +
        "</div></div>";
    });
    $("ag-liste").innerHTML = html;
  }

  async function ouvrirFormAgenda() {
    $("ag-form").hidden = false;
    $("ag-jour").value = iso(new Date());
    try {
      const cals = (await api("/api/agenda/calendriers")).filter((c) => c.type === "local");
      $("ag-cal").innerHTML = cals.map((c) => '<option value="' + Number(c.id) + '">' + esc(c.nom) + "</option>").join("");
    } catch (e) { $("ag-cal").innerHTML = '<option value="">Calendrier par défaut</option>'; }
    $("ag-titre").focus();
  }
  async function ajouterEvenement() {
    const titre = $("ag-titre").value.trim();
    if (!titre) { toast("Donne un titre.", true); return; }
    const corps = { titre: titre, jour: $("ag-jour").value, heure: $("ag-heure").value, heure_fin: $("ag-heure").value ? $("ag-heure-fin").value : "", lieu: $("ag-lieu").value.trim() };
    if ($("ag-cal").value) corps.calendrier_id = Number($("ag-cal").value);
    try {
      await envoyerJSON("/api/agenda", "POST", corps);
      ["ag-titre", "ag-heure", "ag-heure-fin", "ag-lieu"].forEach((id) => { $(id).value = ""; });
      $("ag-form").hidden = true;
      toast("Événement ajouté.");
      chargerAgenda();
    } catch (e) { toast(e.message, true); }
  }

  // ================================================================== JOUR (refait au lot 42)
  const titreBloc = (t, droite) => '<div class="m-bloc-titre">' + t + (droite ? '<span class="m-sous">' + droite + "</span>" : "") + "</div>";
  const versVue = (t, v, p) => '<button type="button" class="m-voir" data-aller="' + v + (p ? "/" + p : "") + '">' + t + Dessins.icone("droite", 14) + "</button>";
  const ok = (x) => x && typeof x === "object" && !x.erreur;
  const heureCourte = (t) => /^\d\d:\d\d$/.test(t || "") ? t : t ? heureDe(t) : "";
  function joursAvant(j) { const a = new Date(); a.setHours(12, 0, 0, 0); return Math.round((new Date(j + "T12:00:00") - a) / 86400000); }
  const peremption = (j) => j < -1 ? "périmé depuis " + -j + " jours" : j === -1 ? "périmé depuis hier" : j === 0 ? "à finir aujourd'hui" : j === 1 ? "à finir demain" : "encore " + j + " jours";
  function pastille(v, n) { const z = $("nb-" + v); const avant = z.textContent; z.textContent = n; z.hidden = !n; if (n && avant !== z.textContent) Anim.pop(z); }

  async function chargerJour() {
    $("jr-date").textContent = new Date().toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" }).replace(/^./, (c) => c.toUpperCase());
    Ressenti.aNoter($("jr-ressenti"));                        // lot 60 : séances à noter, rien d'affiché sinon
    const val = (x) => x.status === "fulfilled" ? x.value : null;
    // Chaque bloc s'affiche dès que ses données arrivent : le plus lent ne retient pas les autres.
    const meteo = api("/api/meteo").then(jourMeteo, (e) => { $("jr-meteo").textContent = e.message; });
    const nuit = api("/api/montre/nuit").then(jourNuit, (e) => { $("jr-sommeil").innerHTML = titreBloc("Cette nuit") + '<div class="m-vide">' + esc(e.message) + "</div>"; });
    const nutri = api("/api/nutrition/jour").then(jourCalories, (e) => { $("jr-calories").innerHTML = titreBloc("Repas") + '<div class="m-vide">' + esc(e.message) + "</div>"; });
    const eauJ = api("/api/eau").then(afficherEau, () => { /* le bloc garde son tiret */ });
    const reste = Promise.allSettled([api("/api/resume/jour"), api("/api/stock"), api("/api/alertes")]).then(([r, st, al]) => { jourResume(val(r), val(st), val(al)); });
    await Promise.all([meteo, nuit, nutri, eauJ, reste]);
  }
  function jourMeteo(m) {
    const a = m.aujourd_hui, t = m.maintenant;
    $("jr-meteo").textContent = [t ? nb(t.temperature) + " °C, " + t.libelle.toLowerCase() : "", a ? nb(a.t_min) + " à " + nb(a.t_max) + " °C" : "",
      a && a.pluie_proba ? "pluie " + a.pluie_proba + " %" : "", a ? "vent " + nb(a.vent_max) + " km/h" : ""].filter(Boolean).join(" · ") + " (" + m.lieu.nom + ")";
  }
  function jourNuit(d) {
    const n = d.nuit;
    if (!n) { $("jr-sommeil").innerHTML = titreBloc("Cette nuit") + '<div class="m-vide">Pas encore de nuit synchronisée.</div>'; return; }
    const hy = Dessins.hypnogramme(n, 88);
    Anim.remplacer($("jr-sommeil"), '<div class="m-bloc-titre">Cette nuit' + versVue("Sommeil", "sport", "sommeil") + "</div>" +
      '<div class="jr-grand">' + hm(n.duree_s).replace("h", " h ") + (n.score != null ? "<small> score " + nb(n.score) + "</small>" : "") + "</div>" + hy + (hy ? legendeNuit(n) : ""));
  }
  const legendeNuit = (n) => '<div class="hy-leg">' + [["Éveillé", n.wake_s], ["Paradoxal", n.rem_s], ["Léger", n.light_s], ["Profond", n.deep_s]].map((x, i) =>
    '<span><i class="hy-' + i + '"></i>' + x[0] + " " + hm(x[1]) + "</span>").join("") + "</div>";
  function jourCalories(n) {
    const o = n.objectif && n.objectif.kcal, a = n.apport, c = n.cibles || {};
    const l = (t, k, coul) => Dessins.jauge(t, nb(a[k]) + (c[k] ? " / " + nb(c[k]) : "") + " g", c[k] ? a[k] / c[k] : 0, coul);
    Anim.remplacer($("jr-calories"), '<div class="m-bloc-titre">Repas' + versVue("Noter un repas", "cuisine", "repas") + "</div>" +
      '<div class="jr-repas">' + Dessins.anneau(o ? a.kcal / o : 0, 118, nb(a.kcal), o ? "sur " + nb(o) : "kcal") +
      '<div class="jr-macros">' + l("Protéines", "proteines", "var(--mac-p)") + l("Glucides", "glucides", "var(--mac-g)") + l("Lipides", "lipides", "var(--mac-l)") + "</div></div>" +
      '<div class="m-petit" style="margin-top:12px">' + [o ? (n.reste >= 0 ? "Il reste " + nb(n.reste) + " kcal" : "Dépassé de " + nb(-n.reste) + " kcal") : "", "charge : " + esc(n.charge.libelle),
        n.depense ? "dépense de la montre " + nb(n.depense.kcal) + " kcal" : ""].filter(Boolean).join(" · ") + "</div>");
  }
  // À venir et à traiter
  function jourResume(r, stock, al) {
    r = r || {};
    const maint = new Date().toTimeString().slice(0, 5), suite = [];
    if (ok(r.agenda)) (r.agenda.aujourd_hui || []).filter((e) => !e.heure || e.heure >= maint).forEach((e) => suite.push([e.heure || "Journée", e.titre]));
    const p = r.prochain_rappel;
    if (ok(p) && p.heure && p.type !== "agenda") suite.push([heureCourte(p.heure), { coucher: "Coucher", eau: "Boire un verre" }[p.type] || p.titre]);
    suite.sort((x, y) => x[0].localeCompare(y[0]));
    $("jr-suite").innerHTML = '<button type="button" class="jr-suite" data-aller="agenda">' + (suite.length ? suite.slice(0, 3).map((x) => "<span><b>" + esc(x[0]) + "</b>" + esc(x[1]) + "</span>").join("")
      : "<span>Rien d'autre de prévu aujourd'hui.</span>") + "</button>";
    const l = [], st = (stock || []).filter((o) => o.date_peremption && joursAvant(o.date_peremption) <= 2).sort((a, b) => a.date_peremption.localeCompare(b.date_peremption));
    stockM = stock || stockM;
    st.slice(0, 3).forEach((o) => { const j = joursAvant(o.date_peremption); l.push(["cuisine", o.nom, peremption(j), j < 0, '<button type="button" class="m-btn petit secondaire" data-manger="' + Number(o.id) + '">Je mange</button>']); });
    if (st.length > 3) l.push(["cuisine", "Et " + (st.length - 3) + " autre(s) produit(s)", "à finir vite", false, '<button type="button" class="m-btn petit secondaire" data-aller="cuisine/frigo">Voir</button>']);
    const np = ok(r.propositions) ? r.propositions.en_attente : 0;
    if (np) l.push(["navi", np + (np > 1 ? " propositions" : " proposition") + " à valider", "Rien n'est écrit sans ton accord", false, '<button type="button" class="m-btn petit secondaire" data-propositions>Examiner</button>']);
    ((al && al.alertes) || []).filter((a) => !a.vue_le && a.module !== "frigo" && a.module !== "ia").slice(0, 4).forEach((a) =>
      l.push(["systeme", a.titre, a.detail, a.niveau === "urgent", '<button type="button" class="m-btn petit secondaire" data-alerte-vue="' + Number(a.id) + '">Vu</button>']));
    $("jr-traiter").innerHTML = titreBloc("À traiter") + (l.length ? l.map((x) => '<div class="jr-tache' + (x[3] ? " urgent" : "") + '"><span class="jr-ic c-' + x[0] + '">' + Dessins.icone(x[0], 19) +
      '</span><span class="info"><b>' + esc(x[1]) + "</b><small>" + esc(x[2] || "") + "</small></span>" + x[4] + "</div>").join("") : '<div class="m-vide">Rien à traiter, tout est en ordre.</div>');
    pastille("jour", l.length); pastille("navi", np);
    jourFaits();
  }
  // Ce que Navi a fait elle-même (lot 72).
  async function jourFaits() {
    let n;
    try { n = (await api("/api/navi/faits")).aujourd_hui; } catch (e) { return; }
    const vieux = $("jr-traiter").querySelector("[data-faits]");
    if (vieux) vieux.remove();
    if (n) $("jr-traiter").insertAdjacentHTML("beforeend", '<button type="button" class="m-lien" data-faits>✎ Navi a fait ' + Number(n) + (n > 1 ? " choses" : " chose") + " aujourd'hui : voir ou annuler</button>");
  }
  async function feuilleFaits() {
    ouvrirFeuille("Ce que Navi a fait", '<div class="m-vide">Chargement…</div>');
    let l;
    try { l = (await api("/api/navi/faits")).faits; }
    catch (e) { $("m-feuille-corps").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    $("m-feuille-corps").innerHTML = l.length ? "" : '<div class="m-vide">Rien pour l\'instant.</div>';
    l.forEach((f) => fait($("m-feuille-corps"), { action: f.id, annulee: f.annulee, texte: f.texte + (f.raison ? " (" + f.raison + ")" : "") + " · " + f.quand }));
  }
  // Propositions en attente (de Navi ou d'un autre programme) : les accepter ou les refuser ici.
  async function feuillePropositions() {
    ouvrirFeuille("Propositions à valider", '<div class="m-vide">Chargement…</div>');
    let l;
    try { l = (await api("/api/propositions")).en_attente || []; }
    catch (e) { $("m-feuille-corps").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    const b = document.createElement("div"); b.innerHTML = '<div class="nv-props"></div>';
    $("m-feuille-corps").innerHTML = l.length ? "" : '<div class="m-vide">Aucune proposition en attente.</div>';
    $("m-feuille-corps").appendChild(b);
    l.forEach((p) => proposition(b, p, false));
  }

  // Onglet Sport, page Sommeil
  async function chargerNuit() {
    const nuit = (await Promise.allSettled([api("/api/montre/nuit")]))[0];
    if (nuit.status === "fulfilled" && nuit.value.nuit) {
      const n = nuit.value.nuit;
      const ch = (k, v) => '<div class="m-chiffre"><div class="k">' + k + '</div><div class="v">' + v + "</div></div>";
      Anim.remplacer($("jr-nuit"), '<div class="m-bloc-titre">Nuit<span class="m-sous">' + esc(n.debut && n.fin ? heureDe(n.debut) + " → " + heureDe(n.fin) : n.date) + "</span></div>" +
        '<div class="m-chiffres">' + ch("Score", n.score != null ? nb(n.score) + "<small>/100</small>" : "—") + ch("Durée", hm(n.duree_s)) +
        ch("VFC", n.hrv_ms != null ? nb(n.hrv_ms) + "<small> ms</small>" : "—") + ch("FC", n.fc_nocturne != null ? nb(n.fc_nocturne) + "<small> bpm</small>" : "—") +
        ch("Resp.", n.freq_resp != null ? nb(n.freq_resp, 1) + "<small> /min</small>" : "—") + ch("Profond", hm(n.deep_s)) + "</div>" + Dessins.hypnogramme(n, 110) + legendeNuit(n) +
        (n.courbes && n.courbes.fc && n.courbes.fc.length > 1 ? '<div class="m-courbe-titre">FC pendant la nuit</div>' + courbe(n.courbes.fc, "#d95926", 0) : ""));
    } else $("jr-nuit").innerHTML = titreBloc("Nuit") + '<div class="m-vide">' + esc(nuit.status === "fulfilled" ? "Pas encore de nuit synchronisée." : nuit.reason.message) + "</div>";
  }

  // ================================================================== TOUT (lot 42)
  async function chargerTout() {
    const tuile = (c, n, d, attr) => "<" + (attr[0] === "h" ? "a" : 'button type="button"') + ' class="tt" ' + attr + '><span class="jr-ic c-' + c + '">' + Dessins.icone(c, 21) + "</span><b>" + n + "</b><small>" + esc(d || "") + "</small></" + (attr[0] === "h" ? "a" : "button") + ">";
    const dessiner = (r, f) => {
      const o = (k) => ok(r[k]) ? r[k] : {}, ag = o("agenda").aujourd_hui || [], cr = o("courses").nb_restants;
      $("tt-appli").innerHTML = tuile("agenda", "Agenda", ag.length ? ag.length + " aujourd'hui" : "3 semaines à venir", 'data-aller="agenda"') +
        tuile("cuisine", "Cuisine", cr ? cr + " à acheter" : "Frigo, courses, repas", 'data-aller="cuisine"') +
        tuile("sante", "Sport", "Séances, forme, sommeil", 'data-aller="sport"') + tuile("navi", "Navi", "Discuter", 'data-aller="navi"') +
        tuile("contacts", "Contacts", "Fiches, photos, relances", 'data-aller="contacts"') + tuile("messages", "Messages", "Réponses à relire", 'data-aller="messages"') + tuile("mails", "Mails", "Triés par Navi", 'data-aller="mails"') + tuile("bilan", "Bilan du mois", "Ce qui a changé", 'data-aller="bilan"') +
        tuile("docs", "Documents", "Coffre, rangement auto", 'data-aller="docs"') + tuile("livres", "Livres", "Lire un EPUB", 'data-aller="livres"');
      $("tt-hub").innerHTML = tuile("finance", "Finance", f && f.solde != null ? nb(f.solde) + " € ce mois-ci" : "Bilan, budgets", 'href="/#finance/bilan"') + tuile("maison", "Maison", "Objets, énergie", 'href="/#maison/objets"') +
        tuile("navi", "Navi seule", "Séances, pause, annuler", 'href="/#navi/seule"') + tuile("notes", "Notes", "Coffre Obsidian", 'href="/#notes/notes"') + tuile("photos", "Photos", "Galerie, carte", 'href="/#photos/galerie"') +
        tuile("systeme", "Réglages", "Rappels, accès", 'href="/#systeme/affichage"') + tuile("jour", "Hub complet", "Accueil du hub", 'href="/#jour"');
    };
    if (!$("tt-appli").firstChild) dessiner({}, null);
    const d = new Date();
    const [r, f] = await Promise.allSettled([api("/api/resume/jour"), api("/api/finance/mois?annee=" + d.getFullYear() + "&mois=" + (d.getMonth() + 1))]);
    dessiner(r.status === "fulfilled" ? r.value : {}, f.status === "fulfilled" ? f.value : null);
  }

  // ================================================================== AJOUTER (bouton du milieu, lot 42)
  function feuilleAjouter() {
    ouvrirFeuille("Ajouter", '<div class="aj-choix">' + [["repas", "cuisine", "Repas"], ["scan", "frigo", "Scanner"], ["eau", "eau", "Verre d'eau"], ["course", "courses", "Course"],
      ["depense", "finance", "Dépense"], ["evenement", "agenda", "Événement"], ["document", "docs", "Document"]].map((c) =>
      '<button type="button" data-plus="' + c[0] + '"><span class="jr-ic c-' + c[1] + '">' + Dessins.icone(c[1], 23) + "</span>" + c[2] + "</button>").join("") + "</div>");
  }
  function choisirAjout(t) {
    fermerFeuille();
    if (t === "repas") { aller("cuisine/repas"); $("pl-rech").focus(); }
    else if (t === "scan") scanner();
    else if (t === "eau") eau(1, true);
    else if (t === "course") { aller("cuisine/courses"); $("pl-crs-nom").focus(); }
    else if (t === "depense") feuilleDepense();
    else if (t === "evenement") { aller("agenda"); ouvrirFormAgenda(); }
    else if (t === "document") aller("docs");
  }
  async function feuilleDepense() {
    ouvrirFeuille("Ajouter une dépense", '<div class="m-form"><input id="pl-montant" type="text" inputmode="decimal" autocomplete="off" placeholder="Montant €" aria-label="Montant">' +
      '<select id="pl-cat" aria-label="Catégorie"><option value="">Sans catégorie</option></select><input id="pl-libelle" type="text" maxlength="120" placeholder="Libellé (facultatif)" aria-label="Libellé">' +
      '<button type="button" class="m-btn large" id="pl-depense" style="margin:12px 0 0">Enregistrer la dépense</button></div>');
    $("pl-depense").addEventListener("click", ajouterDepense);
    $("pl-montant").focus();
    try { const l = await api("/api/finance/categories"); if ($("pl-cat")) l.forEach((c) => $("pl-cat").add(new Option(c.nom, c.id))); } catch (e) { /* sans catégorie */ }
  }

  // ================================================================== CUISINE
  let resultats = [], recettes = [];
  function afficherEau(e) {
    $("pl-eau").innerHTML = e ? nb(e.verres) + "<small>/ " + nb(e.objectif) + " verres</small>" : "—";
    if (e) Anim.remplacer($("jr-verres"), Array.from({ length: Math.min(12, Math.max(e.objectif, e.verres)) }, (_, i) => '<i class="' + (i < e.verres ? "plein" : "") + '"></i>').join(""));
  }
  async function chargerPlus() {
    if (vue === "jour") { chargerJour(); return; }           // « Je mange » depuis l'accueil
    chargerCourses();
    chargerFrigo();
    const [journal, rec] = await Promise.allSettled([api("/api/journal?jour=" + iso(new Date())), api("/api/recettes")]);
    if (journal.status === "fulfilled") $("pl-repas-sous").textContent = nb(journal.value.totaux.kcal) + " kcal aujourd'hui";
    if (rec.status === "fulfilled") {
      recettes = rec.value;
      $("pl-recette").innerHTML = '<option value="">— ou une recette —</option>' + recettes.map((r) => '<option value="' + Number(r.id) + '">' + esc(r.nom) + "</option>").join("");
    }
  }

  // ---- Menu de la semaine (lot 62) : même module que le hub complet ----
  let menuSemaine = null;
  function chargerMenu() {
    menuSemaine = menuSemaine || MenuSemaine.monter($("menu-semaine"));
    return menuSemaine.charger();
  }

  // ---- Frigo : manger un produit du stock (lot 32) ----
  let stockM = [];
  const EN_G = { g: 1, kg: 1000, mL: 1, L: 1000 };
  async function chargerFrigo() {
    try { stockM = await api("/api/stock"); } catch (e) { $("pl-frigo").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    $("pl-frigo-sous").textContent = stockM.length + " produit" + (stockM.length > 1 ? "s" : "");
    $("pl-frigo").innerHTML = stockM.length ? stockM.slice().sort((a, b) => (a.date_peremption || "9").localeCompare(b.date_peremption || "9")).map((o) =>
      '<div class="pl-res"><div class="info"><div class="n">' + esc(o.nom) + (o.marque ? ' <span class="m-petit">· ' + esc(o.marque) + "</span>" : "") +
      '</div><div class="m">' + esc(quantite(o)) + (o.date_peremption ? " · " + (joursAvant(o.date_peremption) <= 60 ? '<span class="' + (joursAvant(o.date_peremption) <= 3 ? "vite" : "") + '">' + peremption(joursAvant(o.date_peremption)) + "</span>" : "jusqu'au " + esc(new Date(o.date_peremption + "T00:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }))) : "") +
      '</div></div><button type="button" class="m-btn petit secondaire" data-manger="' + Number(o.id) + '">Je mange</button></div>').join("")
      : '<div class="m-vide">Frigo vide.</div>';
  }
  function feuilleManger(o) {
    const enUnites = !EN_G[o.unite];
    ouvrirFeuille("Manger : " + o.nom,
      '<div class="m-petit">' + esc(qte(o.quantite) + " " + o.unite + " en stock" + (o.kcal != null ? " · " + nb(o.kcal) + " kcal /100 g" : " · macros inconnues")) + "</div>" +
      '<div class="m-ligne" style="margin-top:12px"><input id="mg-q" type="number" inputmode="decimal" min="0" step="any" value="' + (enUnites ? "1" : "100") + '" aria-label="Quantité mangée">' +
      '<select id="mg-u" aria-label="Unité">' + (enUnites ? '<option value="u">' + esc(o.unite) + "(s)</option>" : "") + '<option value="g">g</option></select></div>' +
      (enUnites && !o.poids_unite_g ? '<div class="m-ligne"><input id="mg-p" type="number" inputmode="decimal" min="1" step="any" placeholder="Poids d\'une ' + esc(o.unite) + ' en g" aria-label="Poids d\'une unité en grammes"></div>' : "") +
      (enUnites && o.poids_unite_g ? '<div class="m-petit">1 ' + esc(o.unite) + " = " + nb(o.poids_unite_g) + " g</div>" : "") +
      '<button type="button" class="m-btn large" id="mg-ok" style="margin-top:10px">Manger</button>');
    $("mg-ok").addEventListener("click", async () => {
      const q = parseFloat(String($("mg-q").value).replace(",", "."));
      if (!(q > 0)) { toast("Quantité invalide.", true); return; }
      const corps = $("mg-u").value === "u" ? { quantite: q } : { grammes: q };
      if ($("mg-p") && $("mg-p").value) corps.poids_unite_g = parseFloat(String($("mg-p").value).replace(",", "."));
      try {
        const d = await envoyerJSON("/api/stock/" + o.id + "/manger", "POST", corps);
        fermerFeuille();
        toast(nb(d.grammes) + " g ajoutés au repas" + (d.kcal != null ? " (" + nb(d.kcal) + " kcal)" : "") + (d.reste === 0 ? " · produit épuisé" : "") + ".");
        chargerPlus();
      } catch (e) { toast(e.message, true); }
    });
  }

  async function eau(delta, dire) {
    try { const e = await envoyerJSON("/api/eau", "POST", { delta: delta }); afficherEau(e); if (dire) toast("Un verre de plus : " + e.verres + " sur " + e.objectif + "."); } catch (e) { toast(e.message, true); }
  }
  function macros100(p) {
    const b = [];
    if (p.kcal != null) b.push(nb(p.kcal) + " kcal");
    if (p.proteines != null) b.push(nb(p.proteines, 1) + " P");
    if (p.glucides != null) b.push(nb(p.glucides, 1) + " G");
    if (p.lipides != null) b.push(nb(p.lipides, 1) + " L");
    return b.length ? b.join(" · ") + " /100 g" : "macros inconnues";
  }
  async function ajouterRepas(p, g) {
    const f = g / 100;
    try {
      await envoyerJSON("/api/journal", "POST", { jour: iso(new Date()), nom: p.nom, detail: nb(g) + " g",
        kcal: p.kcal != null ? p.kcal * f : null, proteines: p.proteines != null ? p.proteines * f : null,
        glucides: p.glucides != null ? p.glucides * f : null, lipides: p.lipides != null ? p.lipides * f : null });
      toast("« " + p.nom + " » ajouté au repas.");
      chargerPlus();
    } catch (e) { toast(e.message, true); }
  }
  // Lot 40 : les aliments de base (CIQUAL, dans le hub) s'affichent tout de suite, les produits
  // du commerce (Open Food Facts, plusieurs secondes parfois) s'ajoutent en dessous.
  let rechAlim = 0;
  async function rechercherAliment() {
    const q = $("pl-rech").value.trim();
    if (!q) return;
    const n = ++rechAlim, zone = $("pl-resultats"), url = "/api/aliments/recherche?q=" + encodeURIComponent(q) + "&source=";
    zone.innerHTML = '<div class="m-vide">Recherche…</div>';
    const enLigne = api(url + "off").catch((e) => e);
    try { resultats = await api(url + "local"); } catch (e) { resultats = []; }
    if (n !== rechAlim) return;
    if (resultats.length) zone.innerHTML = lignesAliments(resultats, 0) + '<div class="m-petit" data-attente>Produits du commerce : recherche…</div>';
    const suite = await enLigne;
    const attente = zone.querySelector("[data-attente]");
    if (n !== rechAlim || (resultats.length && !attente)) return;      // autre recherche
    if (attente) attente.remove();
    if (!Array.isArray(suite)) { if (!resultats.length) zone.innerHTML = '<div class="m-vide">' + esc(suite.message) + "</div>"; return; }
    const debut = resultats.length;
    resultats = resultats.concat(suite.slice(0, Math.max(0, 12 - debut)));
    if (!resultats.length) { zone.innerHTML = '<div class="m-vide">Aucun aliment trouvé.</div>'; return; }
    if (!debut) zone.innerHTML = "";
    zone.insertAdjacentHTML("beforeend", lignesAliments(resultats.slice(debut), debut));
  }
  function lignesAliments(liste, debut) {
    return liste.map((p, k) => { const i = debut + k; return (
      '<div class="pl-res"><div class="info"><div class="n">' + esc(p.nom) + (p.marque ? ' <span class="m-petit">· ' + esc(p.marque) + "</span>" : "") +
      '</div><div class="m">' + esc(macros100(p)) + '</div></div><input type="number" inputmode="numeric" min="1" value="100" data-g="' + i + '" aria-label="Grammes">' +
      '<button type="button" class="m-btn petit" data-ajout="' + i + '">＋</button></div>'); }).join("");
  }
  async function ajouterRecette() {
    const r = recettes.find((x) => String(x.id) === $("pl-recette").value);
    if (!r) { toast("Choisis une recette.", true); return; }
    const port = parseFloat($("pl-portions").value) || 1, f = port / Math.max(r.portions || 1, 1), t = r.totaux || {};
    try {
      await envoyerJSON("/api/journal", "POST", { jour: iso(new Date()), nom: r.nom, detail: port === 1 ? "1 portion" : nb(port, 1) + " portions",
        kcal: (t.kcal || 0) * f, proteines: (t.proteines || 0) * f, glucides: (t.glucides || 0) * f, lipides: (t.lipides || 0) * f });
      toast("« " + r.nom + " » ajouté au repas.");
      $("pl-recette").value = "";
      chargerPlus();
    } catch (e) { toast(e.message, true); }
  }
  async function ajouterDepense() {
    const montant = parseFloat(String($("pl-montant").value).replace(",", "."));
    if (!(montant > 0)) { toast("Indique un montant.", true); return; }
    try {
      await envoyerJSON("/api/finance/mouvements", "POST", { type: "depense", montant: montant, categorie_id: $("pl-cat").value || null,
        libelle: $("pl-libelle").value.trim(), date_op: iso(new Date()) });
      fermerFeuille();
      toast("Dépense de " + nb(montant, 2) + " € enregistrée.");
    } catch (e) { toast(e.message, true); }
  }
  async function chargerCourses() {
    let d;
    try { d = await api("/api/courses"); } catch (e) { $("pl-crs-liste").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    $("pl-crs-sous").textContent = d.nb_restants + " à acheter";
    const l = d.articles;
    $("pl-crs-liste").innerHTML = l.length ? l.map((a) =>
      '<label class="crs' + (a.coche ? " coche" : "") + '"><input type="checkbox" data-crs="' + Number(a.id) + '"' + (a.coche ? " checked" : "") + ">" +
      '<span class="n">' + esc(a.nom) + "</span>" + (a.quantite ? '<span class="q">' + esc(quantite(a)) + "</span>" : "") + "</label>").join("")
      : '<div class="m-vide">Liste vide.</div>';
    $("pl-crs-terminer").hidden = !l.some((a) => a.coche);
  }
  async function ajouterCourse() {
    const nom = $("pl-crs-nom").value.trim();
    if (!nom) return;
    try { await envoyerJSON("/api/courses", "POST", { nom: nom }); $("pl-crs-nom").value = ""; chargerCourses(); }
    catch (e) { toast(e.message, true); }
  }
  async function terminerCourses() {
    try {
      const d = await envoyerJSON("/api/courses/terminer", "POST", { ranger: true });
      toast(d.retires + " article(s) retiré(s), rangé(s) au frigo.");
      chargerCourses();
    } catch (e) { toast(e.message, true); }
  }

  // ---- Scan de code-barres (caméra du téléphone ; rien n'est enregistré) ----
  let flux = null, boucleScan = null;
  function fermerScan() {
    if (boucleScan) { clearInterval(boucleScan); boucleScan = null; }
    if (flux) { flux.getTracks().forEach((t) => t.stop()); flux = null; }
    $("m-scan").hidden = true;
  }
  async function scanner() {
    if (!("BarcodeDetector" in window)) {
      const code = prompt("Scan non géré par ce navigateur. Code-barres :");
      if (code) produitScanne(code);
      return;
    }
    try {
      const detecteur = new window.BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a", "upc_e", "code_128"] });
      flux = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      const v = $("m-scan-video");
      v.srcObject = flux;
      $("m-scan").hidden = false;
      await v.play();
      boucleScan = setInterval(async () => {
        try {
          const codes = await detecteur.detect(v);
          if (codes && codes.length) { const c = codes[0].rawValue; fermerScan(); produitScanne(c); }
        } catch (e) { /* image pas prête */ }
      }, 400);
    } catch (e) {
      fermerScan();
      const code = prompt("Caméra inaccessible. Code-barres :");
      if (code) produitScanne(code);
    }
  }
  async function produitScanne(code) {
    code = String(code || "").trim();
    if (!code) return;
    ouvrirFeuille("Produit " + code, '<div class="m-vide">Recherche…</div>');
    let p;
    try { p = await api("/api/aliments/code-barres/" + encodeURIComponent(code)); }
    catch (e) { $("m-feuille-corps").innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return; }
    $("m-feuille-titre").textContent = p.nom || "Produit " + code;
    $("m-feuille-corps").innerHTML = '<div class="m-petit">' + esc((p.marque ? p.marque + " · " : "") + macros100(p)) + "</div>" +
      '<div class="m-bloc-titre" style="margin-top:14px">Ajouter au repas</div><div class="m-ligne">' +
      '<input id="sc-g" type="number" inputmode="numeric" min="1" value="100" aria-label="Grammes"><span class="m-petit">g</span>' +
      '<button type="button" class="m-btn" id="sc-repas">＋ Repas</button></div>' +
      '<div class="m-bloc-titre" style="margin-top:14px">…ou ranger au frigo</div><div class="m-ligne">' +
      '<input id="sc-q" type="number" inputmode="decimal" min="0" step="any" value="1" aria-label="Quantité">' +
      '<select id="sc-u" aria-label="Unité"><option value="unité">unité(s)</option><option value="g">g</option><option value="kg">kg</option><option value="mL">mL</option><option value="L">L</option></select>' +
      '<button type="button" class="m-btn" id="sc-frigo">＋ Frigo</button></div>' +
      '<div class="m-ligne"><input id="sc-per" type="date" aria-label="Date de péremption (facultative)"></div>';
    p.code_barres = p.code_barres || code;
    // Lot 32 : produit déjà au frigo -> le manger depuis le stock (journal + stock mis à jour).
    try {
      const st = (await api("/api/stock")).filter((s) => s.code_barres && s.code_barres === p.code_barres);
      if (st.length) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "m-btn large"; b.style.marginTop = "12px";
        b.textContent = "Manger celui du frigo (" + qte(st[0].quantite) + " " + st[0].unite + ")";
        b.addEventListener("click", () => feuilleManger(st[0]));
        $("m-feuille-corps").insertBefore(b, $("m-feuille-corps").children[1] || null);
      }
    } catch (e) { /* frigo illisible : on garde les autres choix */ }
    const pu = p.portion_g || p.poids_g;
    if (pu) $("sc-g").value = String(Math.round(pu));
    $("sc-repas").addEventListener("click", () => { fermerFeuille(); ajouterRepas(p, parseFloat($("sc-g").value) || 100); });
    $("sc-frigo").addEventListener("click", async () => {
      try {
        await envoyerJSON("/api/stock", "POST", { nom: p.nom || "Produit " + code, quantite: parseFloat($("sc-q").value) || 1, unite: $("sc-u").value,
          date_peremption: $("sc-per").value || null, code_barres: p.code_barres, marque: p.marque || null,
          kcal: p.kcal, proteines: p.proteines, glucides: p.glucides, lipides: p.lipides,
          poids_unite_g: $("sc-u").value === "unité" ? (p.poids_g || p.portion_g || null) : null });
        fermerFeuille();
        toast("Rangé au frigo.");
        chargerFrigo();
      } catch (e) { toast(e.message, true); }
    });
  }

  // ================================================================== DOCUMENTS
  // Coffre à documents : parcours des dossiers, aperçu, téléchargement, ajout, rangement automatique.
  // Supprimer un fichier l'envoie à la corbeille (30 jours), comme dans le hub complet.
  const docs = { dossier: null };          // null = racine du coffre
  function taille(o) {
    if (o == null) return "";
    if (o < 1024) return o + " o";
    if (o < 1048576) return nb(o / 1024) + " Ko";
    return nb(o / 1048576, 1) + " Mo";
  }
  function iconeFichier(f) {
    const t = (f.type_mime || "") + " " + (f.nom || "").toLowerCase();
    if (/pdf/.test(t)) return "📄";
    if (/image|\.(jpe?g|png|webp|heic)/.test(t)) return "🖼";
    if (/video|audio/.test(t)) return "🎞";
    if (/sheet|excel|\.(xlsx?|csv|ods)/.test(t)) return "📊";
    if (/word|\.(docx?|odt)/.test(t)) return "📝";
    if (/zip|\.(7z|rar|tar|gz)/.test(t)) return "🗜";
    return "📎";
  }
  const APERCU = /\.(pdf|jpe?g|png|webp|gif|bmp|mp3|m4a|ogg|wav|mp4|webm|mov|txt|md|csv|json|log|xml|ya?ml|ini|conf|cfg|py|sh|js|css|html?|svg|sql|toml)$/i;

  async function chargerDocs() {
    const liste = $("dc-liste");
    let d;
    try {
      d = docs.dossier == null ? { racine: true, sous_dossiers: await api("/api/dossiers"), fichiers: [], chemin: [] }
                               : await api("/api/dossiers/" + docs.dossier + "/contenu");
    } catch (e) {
      if (docs.dossier != null && /introuvable/i.test(e.message)) { docs.dossier = null; return chargerDocs(); }
      liste.innerHTML = '<div class="m-vide">' + esc(e.message) + "</div>"; return;
    }
    // Fil d'Ariane
    let fil = '<button type="button" data-dc-aller="">Coffre</button>';
    (d.chemin || []).forEach((c, i) => {
      fil += "<span>›</span>" + (i === d.chemin.length - 1 ? "<b>" + esc(c.nom) + "</b>"
        : '<button type="button" data-dc-aller="' + Number(c.id) + '">' + esc(c.nom) + "</button>");
    });
    $("dc-fil").innerHTML = fil;
    // Ajouter ici : seulement dans un dossier (pas à la racine)
    $("dc-televerser").disabled = docs.dossier == null;
    $("dc-televerser").title = docs.dossier == null ? "Ouvre d'abord un dossier" : "";
    const sous = d.sous_dossiers || [], fics = d.fichiers || [];
    if (!sous.length && !fics.length) { liste.innerHTML = '<div class="m-vide">Dossier vide.</div>'; return; }
    liste.innerHTML = sous.map((x) =>
      '<button type="button" class="dc-ligne" data-dc-aller="' + Number(x.id) + '"><span class="dc-ic">📁</span>' +
      '<span class="dc-n">' + esc(x.nom) + '</span><span class="dc-m">' + (x.nb_sous ? x.nb_sous + " dos. · " : "") + x.nb_fichiers + " fich.</span></button>").join("") +
      fics.map((f) =>
      '<button type="button" class="dc-ligne" data-dc-fichier="' + Number(f.id) + '"><span class="dc-ic">' + iconeFichier(f) + "</span>" +
      '<span class="dc-n">' + esc(f.nom) + '</span><span class="dc-m">' + taille(f.taille) + "<br>" +
      esc(new Date(f.created_at).toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "2-digit" })) + "</span></button>").join("");
    docs.fichiers = fics;
  }

  function ouvrirFichier(id) {
    const f = (docs.fichiers || []).find((x) => x.id === id);
    if (!f) return;
    const apercu = APERCU.test(f.nom || "");
    ouvrirFeuille(f.nom, '<div class="m-petit">' + esc(taille(f.taille) + " · ajouté le " +
        new Date(f.created_at).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" })) + "</div>" +
      '<div class="m-ligne" style="margin-top:14px">' +
        (apercu ? '<a class="m-btn m-lien-btn" href="/api/fichiers/' + Number(f.id) + '/apercu" target="_blank" rel="noopener">Aperçu</a>' : "") +
        '<a class="m-btn m-lien-btn" href="/api/fichiers/' + Number(f.id) + '/download" download>Télécharger</a></div>' +
      '<div class="m-ligne" style="margin-top:18px"><button type="button" class="m-btn danger" id="dc-suppr" style="flex:1">Mettre à la corbeille</button></div>' +
      '<div class="m-petit" style="margin-top:6px">Restaurable 30 jours depuis la corbeille du hub complet.</div>');
    let confirmer = false;
    $("dc-suppr").addEventListener("click", async () => {
      const b = $("dc-suppr");
      if (!confirmer) { confirmer = true; b.textContent = "Confirmer : mettre à la corbeille ?"; return; }
      b.disabled = true;
      try { await api("/api/fichiers/" + Number(f.id), { method: "DELETE" }); fermerFeuille(); toast("« " + f.nom + " » mis à la corbeille."); chargerDocs(); }
      catch (e) { toast(e.message, true); b.disabled = false; }
    });
  }

  async function televerser(fichiers) {
    if (docs.dossier == null || !fichiers.length) return;
    let ok = 0;
    for (const f of fichiers) {
      const fd = new FormData();
      fd.append("file", f, f.name);
      toast("Envoi de « " + f.name + " »…");
      try { await api("/api/dossiers/" + docs.dossier + "/fichiers", { method: "POST", body: fd }); ok++; }
      catch (e) { toast("« " + f.name + " » : " + e.message, true); }
    }
    if (ok) toast(ok + " fichier(s) ajouté(s).");
    chargerDocs();
  }

  async function rangerAuto(fichiers) {
    if (!fichiers.length) return;
    const fd = new FormData();
    for (const f of fichiers) fd.append("files", f, f.name);
    $("dc-resultats").innerHTML = '<div class="m-bloc"><div class="m-vide">Analyse et rangement…</div></div>';
    let d;
    try { d = await api("/api/documents/depot", { method: "POST", body: fd }); }
    catch (e) { $("dc-resultats").innerHTML = ""; toast(e.message, true); return; }
    const ICS = { range: "✓", a_classer: "📥", doublon: "≡", erreur: "⚠" };
    $("dc-resultats").innerHTML = '<div class="m-bloc"><div class="m-bloc-titre">Rangement automatique' +
      '<button type="button" class="m-lien" data-dc-fermer-res style="margin-left:auto;min-height:0">✕</button></div>' +
      (d.resultats || []).map((r) => '<div class="dc-res">' + (ICS[r.statut] || "·") + " <b>" + esc(r.fichier || "") + "</b>" +
        (r.dossier ? " → " + esc(r.dossier) + (r.nom ? " / " + esc(r.nom) : "") : "") +
        (r.message ? '<br><span class="m-petit">' + esc(r.message) + "</span>" : "") + "</div>").join("") + "</div>";
    chargerDocs();
  }

  async function creerDossier() {
    const nom = $("dc-nom-dossier").value.trim();
    if (!nom) return;
    try {
      await envoyerJSON("/api/dossiers", "POST", { nom: nom, parent_id: docs.dossier });
      $("dc-nom-dossier").value = ""; $("dc-form-dossier").hidden = true;
      chargerDocs();
    } catch (e) { toast(e.message, true); }
  }

  // ================================================================== feuille, onglets
  function ouvrirFeuille(titre, html) { $("m-feuille-titre").textContent = titre; $("m-feuille-corps").innerHTML = html; $("m-feuille").hidden = false; }
  function fermerFeuille() { $("m-feuille").hidden = true; }

  const PAGES = { sport: { defaut: "seances", charge: { seances: chargerSport, forme: () => { Objectifs.charge($("sp-charge")); return chargerSport(); }, sommeil: chargerNuit,
                             objectifs: () => Objectifs.afficher($("sp-objectifs")) } },
                  cuisine: { defaut: "frigo", charge: { frigo: chargerPlus, menu: chargerMenu, courses: chargerPlus, repas: chargerPlus } } };
  const CHARGEURS = { jour: chargerJour, navi: suivreNavi, tout: chargerTout, agenda: chargerAgenda, docs: chargerDocs,
                      // Lot 39 : bibliothèque et liseuse EPUB (/js/liseuse.js), lecture en plein écran
                      livres: () => window.Liseuse.bibliotheque($("lv-zone-m"), { pleinEcran: true }) };
  CHARGEURS.bilan = () => window.Bilan.afficher($("bl-zone-m"));   // lot 63
  let contactsM = null;                                             // lot 64 : même module que le hub complet
  CHARGEURS.contacts = () => { contactsM = contactsM || window.Contacts.monter($("ct-zone-m"), { historique: "#contacts", messages: (c) => { aller("messages"); messagesM.ouvrir(c); } }); return contactsM.charger(); };
  let messagesM = null;                                             // lot 74 : même module que le hub complet
  CHARGEURS.messages = () => { messagesM = messagesM || window.Messages.monter($("ms-zone-m"), { historique: "#messages", fiche: (c) => { aller("contacts"); contactsM.ouvrir(c); } }); return messagesM.charger(); };
  let mailsM = null;                                                // lot 70 : même module que le hub complet
  CHARGEURS.mails = () => { mailsM = mailsM || window.Mails.monter($("ml-zone-m")); return mailsM.charger(); };
  const BARRE = ["jour", "sport", "navi", "tout"];              // les autres vues dépendent de « Tout »
  let vue = "jour", dejaMontre = false;
  const pageDe = {};                                            // dernière page de Sport et de Cuisine
  const adresse = () => vue + (pageDe[vue] ? "/" + pageDe[vue] : "");
  // lieu : « sport », « sport/sommeil »…
  function montrer(lieu) {
    let v = String(lieu || "").split("/")[0], p = String(lieu || "").split("/")[1];
    if (!CHARGEURS[v] && !PAGES[v]) v = "jour";
    const avant = vue, pageAvant = pageDe[v], onglet = PAGES[v] && avant === v ? Anim.place($("v-" + v).querySelector(".m-pages [aria-current]")) : null;
    vue = v;
    document.querySelectorAll(".m-vue").forEach((s) => { s.hidden = s.id !== "v-" + v; });
    if (PAGES[v]) {
      p = pageDe[v] = PAGES[v].charge[p] ? p : pageDe[v] || PAGES[v].defaut;
      $("v-" + v).querySelectorAll("[data-dans]").forEach((z) => { z.hidden = z.dataset.dans !== p; });
      $("v-" + v).querySelectorAll(".m-pages button").forEach((b) => { if (b.dataset.page === p) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); });
    }
    const dessous = BARRE.includes(v) ? v : "tout";
    document.querySelectorAll(".m-onglets button[data-vue]").forEach((b) => { b.classList.toggle("actif", b.dataset.vue === dessous); if (b.dataset.vue === v) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); });
    $("m-titre").textContent = $("v-" + v).dataset.titre;
    $("m-retour").hidden = BARRE.includes(v); $("m-logo").hidden = !BARRE.includes(v);
    try { sessionStorage.setItem("hub.m.vue", adresse()); } catch (e) { /* stockage indisponible */ }
    // Lot 44 : la vue arrive du côté où elle se trouve (dans la barre du bas, ou plus profond dans « Tout »).
    if (dejaMontre && avant !== v) {
      const rang = (x) => BARRE.includes(x) ? BARRE.indexOf(x) : BARRE.length;
      Anim.vue($("v-" + v), Math.sign(rang(v) - rang(avant)));
      Anim.pop(document.querySelector(".m-onglets button.actif .ic"));
      Anim.dessiner($("v-" + v), 120);
    } else if (dejaMontre && PAGES[v] && pageAvant !== p) {
      const l = Object.keys(PAGES[v].charge), sens = Math.sign(l.indexOf(p) - l.indexOf(pageAvant));
      Anim.glisser($("v-" + v).querySelector(".m-pages [aria-current]"), onglet);
      $("v-" + v).querySelectorAll('[data-dans="' + p + '"]').forEach((z) => { Anim.vue(z, sens); Anim.dessiner(z, 120); });
    } else if (!dejaMontre) Anim.entrer(Array.from($("v-" + v).children));
    dejaMontre = true;
    window.scrollTo(0, 0);
    Promise.resolve((PAGES[v] ? PAGES[v].charge[p] : CHARGEURS[v])()).catch((e) => toast(e.message, true));
  }
  // Changer de vue par un geste : le bouton retour du téléphone ramène à la vue d'avant.
  function aller(lieu) {
    const avant = adresse();
    fermerFeuille();
    montrer(lieu);
    if (adresse() !== avant) history.pushState(null, "", "#" + adresse());
  }

  async function etatHaut(relire = true) {
    try {
      const m = await api("/api/meteo");
      const mt = m.maintenant;
      $("m-etat").textContent = mt ? nb(mt.temperature) + " °C" : "";
      // Le hub répond d'abord avec la dernière prévision connue ; la nouvelle arrive juste après.
      if (relire && m.a_relire) setTimeout(() => { etatHaut(false); if (vue === "jour") chargerJour(); }, 4000);
    } catch (e) { $("m-etat").textContent = ""; }
  }

  // ------------------------------------------------------------------ événements
  document.querySelector(".m-onglets").addEventListener("click", (e) => { const b = e.target.closest("button[data-vue]"); if (b) aller(b.dataset.vue); });
  $("m-plus").addEventListener("click", feuilleAjouter);
  $("m-retour").addEventListener("click", () => { if (vue === "contacts" && contactsM && contactsM.retour()) return; if (vue === "messages" && messagesM && messagesM.retour()) return; aller("tout"); });
  document.querySelectorAll(".m-pages").forEach((z) => z.addEventListener("click", (e) => { const b = e.target.closest("[data-page]"); if (b) aller(z.dataset.pages + "/" + b.dataset.page); }));
  document.addEventListener("click", async (e) => {
    const c = (sel) => e.target.closest(sel);
    let b;
    if ((b = c("[data-aller]"))) aller(b.dataset.aller);
    else if ((b = c("[data-plus]"))) choisirAjout(b.dataset.plus);
    else if ((b = c("[data-eau]"))) eau(Number(b.dataset.eau));
    else if ((b = c("[data-manger]"))) { const o = stockM.find((x) => x.id === Number(b.dataset.manger)); if (o) feuilleManger(o); }
    else if (c("[data-scan]")) scanner();
    else if (c("[data-propositions]")) feuillePropositions();
    else if (c("[data-faits]")) feuilleFaits();
    else if ((b = c("[data-normal]"))) conflits({ cle: b.dataset.normal, toujours: "toujours" in b.dataset });
    else if ((b = c("[data-alerte-vue]"))) {
      try { await api("/api/alertes/" + b.dataset.alerteVue + "/vue", { method: "POST" }); chargerJour(); } catch (err) { toast(err.message, true); }
    }
  });
  window.addEventListener("popstate", () => {
    if (window.Liseuse && window.Liseuse.estOuverte()) return;            // la liseuse gère son propre retour
    const l = location.hash.slice(1) || "jour";
    if (!$("m-feuille").hidden) fermerFeuille();
    if (l !== adresse()) montrer(l);
  });
  $("sp-filtres").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-sport]");
    if (!b) return;
    sport.filtre = b.dataset.sport;
    $("sp-filtres").querySelectorAll("button").forEach((x) => x.classList.toggle("actif", x === b));
    afficherSeances();
  });
  $("sp-liste").addEventListener("click", (e) => { const b = e.target.closest("[data-seance]"); if (b) ouvrirSeance(b.dataset.seance); });
  $("nv-envoyer").addEventListener("click", envoyerNavi);
  $("nv-stop").addEventListener("click", async () => {
    const ctrl = navi.ctrl;
    if (!ctrl) return;
    setTimeout(() => { if (navi.ctrl === ctrl) ctrl.abort(); }, 4000);
    try { await fetch("/api/navi/stop", { method: "POST" }); } catch (e) { ctrl.abort(); }
  });
  $("nv-texte").addEventListener("input", (e) => { const t = e.target; t.style.height = ""; t.style.height = Math.min(t.scrollHeight, 140) + "px"; });
  $("nv-moteur").addEventListener("change", async (e) => {
    const choix = e.target.value;
    try { await api("/api/navi/agent", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ moteur: choix }) }); navi.moteur = choix; }
    catch (x) { e.target.value = navi.moteur || "local"; toast(x.message, true); }
  });
  $("nv-convs").addEventListener("change", (e) => { navi.choisiNouvelle = !e.target.value; ouvrirConversation(e.target.value ? Number(e.target.value) : null); });
  $("nv-nouvelle").addEventListener("click", () => { if (navi.ctrl) return; navi.choisiNouvelle = true; $("nv-convs").value = ""; ouvrirConversation(null); $("nv-texte").focus(); });
  $("ag-ouvrir-form").addEventListener("click", ouvrirFormAgenda);
  $("ag-annuler").addEventListener("click", () => { $("ag-form").hidden = true; });
  $("ag-ajouter").addEventListener("click", ajouterEvenement);
  $("v-cuisine").addEventListener("click", (e) => {
    const a = e.target.closest("[data-ajout]");
    if (a) {
      const i = Number(a.dataset.ajout), champ = $("pl-resultats").querySelector('[data-g="' + i + '"]');
      ajouterRepas(resultats[i], parseFloat(champ && champ.value) || 100);
      rechAlim++;                      // la suite de cette recherche n'est plus attendue
      $("pl-resultats").innerHTML = ""; $("pl-rech").value = "";
    }
  });
  $("pl-rech-btn").addEventListener("click", rechercherAliment);
  $("pl-rech").addEventListener("keydown", (e) => { if (e.key === "Enter") rechercherAliment(); });
  $("pl-recette-btn").addEventListener("click", ajouterRecette);
  $("pl-crs-ajouter").addEventListener("click", ajouterCourse);
  $("pl-crs-nom").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouterCourse(); });
  $("pl-crs-liste").addEventListener("change", async (e) => {
    const c = e.target.closest("[data-crs]");
    if (!c) return;
    try { await envoyerJSON("/api/courses/" + c.dataset.crs, "PATCH", { coche: c.checked }); chargerCourses(); }
    catch (err) { toast(err.message, true); c.checked = !c.checked; }
  });
  $("pl-crs-terminer").addEventListener("click", terminerCourses);
  $("v-docs").addEventListener("click", (e) => {
    const aller = e.target.closest("[data-dc-aller]");
    if (aller) { docs.dossier = aller.dataset.dcAller ? Number(aller.dataset.dcAller) : null; $("dc-resultats").innerHTML = ""; chargerDocs(); window.scrollTo(0, 0); return; }
    const f = e.target.closest("[data-dc-fichier]");
    if (f) { ouvrirFichier(Number(f.dataset.dcFichier)); return; }
    if (e.target.closest("[data-dc-fermer-res]")) $("dc-resultats").innerHTML = "";
  });
  $("dc-televerser").addEventListener("click", () => $("dc-fichiers").click());
  $("dc-depot").addEventListener("click", () => $("dc-depot-fichiers").click());
  $("dc-fichiers").addEventListener("change", (e) => { televerser(Array.from(e.target.files || [])); e.target.value = ""; });
  $("dc-depot-fichiers").addEventListener("change", (e) => { rangerAuto(Array.from(e.target.files || [])); e.target.value = ""; });
  $("dc-nouveau").addEventListener("click", () => { const z = $("dc-form-dossier"); z.hidden = !z.hidden; if (!z.hidden) $("dc-nom-dossier").focus(); });
  $("dc-creer").addEventListener("click", creerDossier);
  $("dc-nom-dossier").addEventListener("keydown", (e) => { if (e.key === "Enter") creerDossier(); });
  $("m-scan-fermer").addEventListener("click", fermerScan);
  $("m-feuille-fermer").addEventListener("click", fermerFeuille);
  $("m-feuille").addEventListener("click", (e) => { if (e.target.id === "m-feuille") fermerFeuille(); });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    if (window.Liseuse && window.Liseuse.estOuverte()) return;     // lecture en cours : la liseuse s'en occupe
    if (vue !== "navi") montrer(adresse());
    else suivreNavi();               // ne recharge rien pendant une réponse en cours
  });

  // Appli installable : service worker (coquille de l'appli seulement, jamais les données).
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/m/sw.js", { scope: "/m/" }).catch((e) => console.warn("Service worker non installé :", e));
    });
  }

  accueilNavi();
  document.querySelectorAll("[data-ic]").forEach((z) => { z.innerHTML = Dessins.icone(z.dataset.ic, Number(z.dataset.t) || 19); });
  let depart = location.hash.slice(1);
  try { depart = depart || sessionStorage.getItem("hub.m.vue") || "jour"; } catch (e) { /* stockage indisponible */ }
  montrer(depart);
  history.replaceState(null, "", "#" + adresse());
  etatHaut();
})();
