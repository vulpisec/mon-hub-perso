/* tablette.js — écran de la tablette (lot 30), refait au lot 49 : trois pages (Accueil, Appareils,
   Services) dans le style du hub, et le serveur en direct. Lot 51 : pages de détail (un service, le serveur).
   Page fixe, servie sans connexion : les données viennent de /api/reseau/, avec
   - le jeton « kiosque » gardé par cet écran (localStorage), en en-tête Authorization ;
   - sinon la session du hub (pour regarder l'écran depuis un ordinateur connecté).
   Association de la tablette : connexion au hub, création du jeton kiosque, puis
   déconnexion aussitôt (la tablette ne garde jamais de session du hub).

   Deux lectures indépendantes (lot 49) : le serveur toutes les 5 s (/serveur, instantané), le reste
   toutes les 15 s (/etat, qui peut attendre un service éteint). Chaque demande a une durée
   limite : avant, une réponse qui n'arrivait jamais pouvait figer l'écran sans le dire.

   Lot 56 : météo du jour, liste de courses (ajouter et cocher), batterie de la tablette, disque
   système et texte des alertes de TrueNAS sur l'accueil.
   Lot 53 : les anneaux du serveur et les barres des cœurs glissent d'une valeur à l'autre (glisser).
   Lot 54 : page Freebox (adresses IP, DNS, VPN). Une modification envoie le code de la tablette (lot 59) avec
   la demande ; l'écran ne le garde jamais, et la fenêtre se ferme seule si on la laisse ouverte. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const CLE = "hub_kiosque";
  const SERVEUR_MS = 5000, ETAT_MS = 15000;
  const DELAI_SERVEUR_MS = 8000, DELAI_ETAT_MS = 25000;
  const FIGE_S = 30;                    // sans nouvelle du serveur depuis 30 s : l'écran le dit
  const COURBE_MS = 10 * 60000;
  const RETOUR_ACCUEIL_MS = 3 * 60000;  // tablette laissée sur une autre page : retour à l'accueil
  let jeton = null;
  let dernier = null;          // dernier état complet reçu
  let serveur = null;             // dernières valeurs du serveur
  let serveurLe = null, etatLe = null;     // instants de réception (performance.now)
  const demarreLe = performance.now();
  let courbe = [];             // [{t, v}] : processeur, 10 dernières minutes
  let voirTous = false;
  let ficheMac = null;
  let contact = { chemin: "", nom: "" };      // contact choisi dans la fiche ouverte (lot 52)
  let rechercheContact = null;
  let toucheLe = performance.now();
  let page = "accueil", retourVers = "accueil";
  let serviceId = null;        // service ouvert (page de détail)
  let box = null;              // réglages de la box (page Freebox)
  let ipDemandee = null;       // appareil dont on règle l'adresse depuis sa fiche, le temps de lire la box
  let reglage = null;          // modification en cours : { quoi: "ip", mac } ou { quoi: "dns" }

  try { jeton = localStorage.getItem(CLE); } catch (e) { jeton = null; }

  // L'heure affichée est celle du serveur, pas celle de la tablette (lot 31) : à chaque réponse du hub,
  // on mesure l'écart avec l'en-tête « Date » ; l'affichage est toujours à l'heure de Paris.
  const FUSEAU = "Europe/Paris";
  let decalage = 0;
  function maintenant() { return Date.now() + decalage; }
  function caler(r) {
    const d = Date.parse(r.headers.get("Date") || "");
    if (!isNaN(d)) decalage = d + 500 - Date.now();      // + 0,5 s : l'en-tête est tronqué à la seconde
  }
  function heureParis(date) {
    return Number(new Intl.DateTimeFormat("fr-FR", { hour: "numeric", hourCycle: "h23", timeZone: FUSEAU }).format(date).replace(/\D/g, ""));
  }
  function jourParis(date) {
    return date.toLocaleDateString("fr-FR", { timeZone: FUSEAU });
  }

  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function entetes(json) {
    const h = {};
    if (jeton) h.Authorization = "Bearer " + jeton;
    if (json) h["Content-Type"] = "application/json";
    return h;
  }
  // La puce de la tablette est lente : on ne redessine un bloc que si son contenu a changé.
  const poses = {};
  function poser(id, html) {
    if (poses[id] === html) return;
    poses[id] = html;
    $(id).innerHTML = html;
  }
  function info(id, classe, texte) {
    const el = $(id);
    if (el.className !== "info " + classe) el.className = "info " + classe;
    if (el.textContent !== texte) el.textContent = texte;
    el.hidden = false;
  }

  // ------------------------------------------------------------ Mise en forme
  function duree(s) {
    if (s == null) return "—";
    s = Math.max(0, Math.round(s));
    const j = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (j) return j + " j " + h + " h";
    if (h) return h + " h " + m + " min";
    return m + " min";
  }
  function octets(o) {
    if (o == null) return "—";
    const u = ["o", "Ko", "Mo", "Go", "To"];
    let i = 0;
    while (o >= 1024 && i < u.length - 1) { o /= 1024; i++; }
    return (i === 0 || o >= 100 ? o.toFixed(0) : o.toFixed(1)).replace(".", ",") + " " + u[i];
  }
  function ilYa(iso) {
    if (!iso) return "jamais vu";
    const s = (maintenant() - new Date(iso).getTime()) / 1000;
    if (s < 90) return "à l'instant";
    if (s < 3600) return "il y a " + Math.round(s / 60) + " min";
    if (s < 86400) return "il y a " + Math.round(s / 3600) + " h";
    return "il y a " + Math.round(s / 86400) + " j";
  }
  function heure(iso) {
    const d = new Date(iso);
    const auj = new Date(maintenant());
    const h = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: FUSEAU });
    if (jourParis(d) === jourParis(auj)) return h;
    if (jourParis(d) === jourParis(new Date(auj.getTime() - 86400000))) return "hier " + h;
    return d.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit", timeZone: FUSEAU }) + " " + h;
  }
  function depuis(iso) {
    return iso ? duree((maintenant() - new Date(iso).getTime()) / 1000) : null;
  }
  function niveau(part) { return part >= 0.9 ? " pleine" : part >= 0.75 ? " haute" : ""; }
  function jauge(part) {
    return '<div class="jauge' + niveau(part) + '"><div style="width:' + Math.round(Math.max(0, Math.min(1, part)) * 100) + '%"></div></div>';
  }
  // Un anneau est créé une seule fois, vide ; remplirAnneau change ensuite sa valeur sur place.
  const TOUR = 2 * Math.PI * 49;
  function anneau(titre) {
    return '<div class="anneau"><svg viewBox="0 0 112 112" aria-hidden="true"><circle class="an-fond" cx="56" cy="56" r="49"/>' +
      '<circle class="an-part" cx="56" cy="56" r="49" transform="rotate(-90 56 56)" stroke-dasharray="0 ' + TOUR.toFixed(1) + '"/>' +
      "</svg><b>—</b><i>" + esc(titre) + "</i><span></span></div>";
  }
  function remplirAnneau(el, part) {
    const arc = el.querySelector(".an-part"), p = part == null ? 0 : Math.max(0, Math.min(1, part));
    arc.style.display = p > 0 ? "" : "none";       // à zéro, les bouts arrondis laisseraient un point
    arc.setAttribute("class", "an-part" + niveau(p));
    arc.setAttribute("stroke-dasharray", (TOUR * p).toFixed(1) + " " + TOUR.toFixed(1));
    ecrire(el.querySelector("b"), part == null ? "—" : Math.round(p * 100) + " %");
  }
  function ecrire(el, texte) { if (el.textContent !== texte) el.textContent = texte; }

  // ------------------------------------------------------------ Valeurs qui glissent (lot 53)
  // Quand une mesure change, l'écran passe de l'ancienne à la nouvelle en moins d'une seconde.
  // Pensé pour la puce de 2012 : 20 images par seconde au plus, un seul minuteur, qui s'arrête dès
  // que tout est en place ; rien ne bouge si la page n'est pas affichée ou si l'écart est minime.
  // Le réglage « réduire les animations » n'est pas consulté : les animations d'Android sont à 0
  // sur la tablette pour l'alléger, alors que ce mouvement-ci est voulu.
  const IMAGE_MS = 50, GLISSE_MIN_MS = 300, GLISSE_MAX_MS = 800, ECART_MIN = 0.005;
  const glisses = {};          // clé : { vu, de, vers, debut, duree, dessiner } ; duree 0 = en place
  let minuteurGlisse = null;
  function glisser(cle, vers, affiche, dessiner) {
    const g = glisses[cle] || (glisses[cle] = { vu: null, vers: null, duree: 0 });
    const ecart = vers == null || g.vu == null ? 0 : Math.abs(vers - g.vu);
    g.dessiner = dessiner;
    if (!affiche || document.hidden || ecart < ECART_MIN) {
      g.vu = g.vers = vers; g.duree = 0;
    } else if (!g.duree || g.vers !== vers) {      // même valeur relue en route : le mouvement continue
      g.de = g.vu; g.vers = vers; g.debut = performance.now();
      g.duree = GLISSE_MIN_MS + (GLISSE_MAX_MS - GLISSE_MIN_MS) * Math.min(1, ecart / 0.4);
      if (minuteurGlisse == null) minuteurGlisse = setTimeout(avancer, IMAGE_MS);
    }
    dessiner(g.vu);
  }
  function avancer() {
    const t = performance.now();
    let reste = false;
    minuteurGlisse = null;
    Object.keys(glisses).forEach((cle) => {
      const g = glisses[cle];
      if (!g.duree) return;
      const x = document.hidden ? 1 : Math.min(1, (t - g.debut) / g.duree);
      if (x === 1) { g.vu = g.vers; g.duree = 0; }
      else { g.vu = g.de + (g.vers - g.de) * (1 - Math.pow(1 - x, 3)); reste = true; }
      g.dessiner(g.vu);
    });
    if (reste) minuteurGlisse = setTimeout(avancer, IMAGE_MS);
  }

  function tuile(titre, valeur, classe) {
    return '<div class="tuile"><span>' + esc(titre) + '</span><b class="' + (classe || "") + '">' + esc(valeur) + "</b></div>";
  }
  function ligne(libelle, valeur, classe) {
    return '<div class="ligne"><span>' + esc(libelle) + '</span><b class="' + (classe || "") + '">' + esc(valeur) + "</b></div>";
  }
  // Sur la tablette (jeton kiosque), les pages d'administration s'ouvrent dans la même fenêtre
  // (ouvrir un nouvel onglet est une option payante de Fully) ; retour par le bouton Retour.
  function cible() { return jeton ? "" : ' target="_blank" rel="noopener"'; }

  // ------------------------------------------------------------ Serveur, en direct
  function memoire(z) {
    // Mémoire réellement utilisée par les programmes, sans le cache ZFS (libérable).
    if (!z.memoire) return null;
    const utilise = Math.max(0, z.memoire.total_o - z.memoire.disponible_o - (z.memoire.cache_zfs_o || 0));
    return { utilise: utilise, part: utilise / z.memoire.total_o };
  }
  function placeData(z) {
    // Place du pool entier d'après TrueNAS ; à défaut, celle du dossier monté.
    const st = dernier && dernier.stockage;
    const p = st && st.ok && (st.pools || [])[0];
    if (p && p.taille_o) return { part: p.utilise_o / p.taille_o, libre: p.libre_o };
    if (z.data && z.data.total_o) return { part: 1 - z.data.libre_o / z.data.total_o, libre: z.data.libre_o };
    return null;
  }
  function texteSauvegarde(sv) {
    if (!sv || !sv.suivi) return ["pas suivie", ""];
    if (sv.statut === "en_cours" && sv.en_cours_min != null && !sv.probleme) return ["en cours, " + sv.en_cours_min + " min", ""];
    const age = sv.derniere_reussie ? "il y a " + depuis(sv.derniere_reussie) : "aucune réussie";
    return [age, sv.probleme ? "ko" : "ok"];
  }

  function afficherServeur() {
    const z = serveur;
    if (!z) return;
    const m = memoire(z), d = placeData(z);
    poser("anneaux", anneau("processeur") + anneau("mémoire") + anneau("stockage"));
    [[z.processeur_pct == null ? null : z.processeur_pct / 100, z.temperature != null ? z.temperature + " °C" : (z.coeurs ? z.coeurs + " cœurs" : "")],
      [m ? m.part : null, m ? octets(m.utilise) + " / " + octets(z.memoire.total_o) : ""],
      [d ? d.part : null, d ? octets(d.libre) + " libres" : ""]].forEach((v, i) => {
      const el = $("anneaux").children[i];
      ecrire(el.querySelector("span"), v[1]);
      glisser("anneau" + i, v[0], page === "accueil", (part) => remplirAnneau(el, part));
    });
    let h = tuile("En marche depuis", duree(z.uptime_s));
    if (z.charge) h += tuile("Charge" + (z.coeurs ? " (sur " + z.coeurs + ")" : ""), z.charge.map((x) => x.toFixed(2).replace(".", ",")).join("  "));
    if (z.memoire && z.memoire.cache_zfs_o) h += tuile("Cache ZFS, libérable", octets(z.memoire.cache_zfs_o));
    if (dernier) { const sv = texteSauvegarde(dernier.sauvegarde); h += tuile("Sauvegarde du hub", sv[0], sv[1]); }
    poser("serveur", h);
    dessinerCourbe();
  }

  function dessinerCourbe() {
    const t = performance.now();
    courbe = courbe.filter((p) => t - p.t <= COURBE_MS);
    let trait = "", avant = null;
    courbe.forEach((p) => {
      const x = (1000 * (1 - (t - p.t) / COURBE_MS)).toFixed(1), y = (94 - p.v * 0.88).toFixed(1);
      // Trou dans les mesures : le trait s'arrête, on n'invente pas de valeur.
      trait += (avant == null || p.t - avant > 30000 ? "M" : "L") + x + " " + y;
      avant = p.t;
    });
    poser("courbe", '<svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label="Occupation du processeur">' +
      '<path class="repere" d="M0 50H1000" vector-effect="non-scaling-stroke"/><path class="trait" d="' + trait + '" vector-effect="non-scaling-stroke"/></svg>');
  }

  // ------------------------------------------------------------ Le reste
  // Lot 56 : le disque système ne se lit que dans les alertes de TrueNAS (voir pointsARegarder).
  // Lot 57 : TrueNAS écrit « Boot pool status is DEGRADED: … », sans le nom « boot-pool ».
  const POOL_SYSTEME = /\bboot[- ]pool\b|\bfreenas-boot\b/i;
  function alertesGraves(st) { return (st && st.ok && st.alertes && st.alertes.graves) || []; }
  function etatSysteme(texte) {
    return /DEGRADED/.test(texte) ? "dégradé" : /FAULTED|UNAVAIL|SUSPENDED|OFFLINE/.test(texte) ? "en panne" : "à vérifier";
  }
  function afficherStockage(st) {
    $("stockage-version").textContent = st && st.version ? "Version " + st.version.split("-")[0] : "";
    if (!st || !st.configure) { poser("stockage", '<div class="gris">Stockage pas encore relié au hub.</div>'); return; }
    if (!st.ok) {
      poser("stockage", '<div class="ko-txt">' + esc(st.erreur || "Stockage illisible") + '</div><div class="pied"><span>Essayé ' + esc(ilYa(st.lu_le)) + "</span></div>");
      return;
    }
    let h = "";
    const graves = alertesGraves(st), systeme = graves.find((t) => POOL_SYSTEME.test(t));
    if (!(st.pools || []).some((p) => p.nom === "boot-pool")) {
      h += '<div class="pool">' + ligne("Système", systeme ? etatSysteme(systeme) : !st.alertes ? "inconnu" : graves.length ? "voir l'alerte" : "aucune alerte", systeme ? "ko" : st.alertes && !graves.length ? "ok" : "") + "</div>";
    }
    h += graves.map((t) => '<div class="alerte-truenas">' + esc(t) + "</div>").join("");
    (st.pools || []).forEach((p) => {
      const part = p.taille_o ? p.utilise_o / p.taille_o : null;
      const bon = p.sain && !p.erreurs_disques;
      const etat = (p.etat === "ONLINE" ? "en bon état" : p.etat === "DEGRADED" ? "dégradé" : p.etat);
      h += '<div class="pool">' + ligne(p.nom === "boot-pool" ? "Système" : p.nom, bon ? "en bon état"
        : (p.sain ? "" : etat) + (p.erreurs_disques ? (p.sain ? "" : ", ") + p.erreurs_disques + " erreur" + (p.erreurs_disques > 1 ? "s" : "") : "") || "à vérifier", bon ? "ok" : "ko");
      if (part != null && p.nom !== "boot-pool") h += jauge(part);
      let scrub = "";
      if (p.scrub && p.scrub.etat === "SCANNING") scrub = "contrôle en cours";
      else if (p.scrub && p.scrub.fin) scrub = "contrôlé " + ilYa(p.scrub.fin);
      const vieux = p.scrub && (p.scrub.erreurs || (p.scrub.fin && maintenant() - new Date(p.scrub.fin).getTime() > 40 * 86400000));
      h += '<div class="pied">' + (part != null ? "<span>" + esc(octets(p.utilise_o) + " / " + octets(p.taille_o)) + "</span>" : "") +
        (scrub ? '<span class="' + (vieux ? "ko-txt" : "") + '">' + esc(scrub) + (p.scrub.erreurs ? ", " + esc(p.scrub.erreurs) + " erreur(s)" : "") + "</span>" : "") + "</div></div>";
    });
    // Disques externes (USB) : pas de température lisible, on n'affiche que les autres.
    const temps = (st.disques || []).filter((x) => x.temperature != null).map((x) =>
      '<span class="' + (x.temperature >= 50 ? "ko-txt" : "") + '">' + esc(x.nom) + " " + esc(x.temperature) + " °C</span>").join("");
    const n = st.alertes ? st.alertes.total : 0;
    h += '<div class="pied">' + temps + (n ? "<span>" + n + " alerte" + (n > 1 ? "s" : "") + " du stockage</span>" : "") + "<span>lu " + esc(ilYa(st.lu_le)) + "</span></div>";
    poser("stockage", h);
  }

  function passages(liste) {
    return liste.length ? liste.map((ev) =>
      '<li class="' + (ev.type === "depart" ? "depart" : (ev.connu ? "" : "inconnu")) + '"><span class="h">' + esc(heure(ev.quand)) +
      '</span><span class="qui">' + esc(ev.contact_nom || ev.nom) + (ev.type === "arrivee" ? " arrive" : " part") + "</span></li>"
    ).join("") : '<li class="gris">Aucun passage depuis deux jours.</li>';
  }

  // Navi tourne sur le PC de jeu : éteint, ce n'est pas une panne.
  function enPanne(s) { return !s.ok && s.id !== "navi"; }
  function pointService(s) { return '<span class="point ' + (s.ok ? "ok" : enPanne(s) ? "ko" : "") + '"></span>'; }

  // Phrase du haut : calculée ici à partir des mesures, dans l'ordre de gravité.
  function pointsARegarder(e) {
    const p = [], z = serveur || {}, st = e.stockage || {};
    if (e.freebox.configure && !e.internet) p.push("La box ne répond pas");
    else if (e.internet && e.internet.etat !== "up") p.push("Internet est coupé");
    if (!e.stockage || (st.configure && st.ok === false)) p.push("L'état des disques est illisible");
    (st.ok ? st.pools || [] : []).forEach((x) => {
      const nom = x.nom === "boot-pool" ? "Disque système" : "Disque " + x.nom;
      if (!x.sain) p.push(nom + (x.etat === "DEGRADED" ? " dégradé" : " : " + x.etat) + (x.erreurs_disques ? ", " + x.erreurs_disques + " erreurs" : ""));
      else if (x.erreurs_disques) p.push(nom + " : " + x.erreurs_disques + " erreur" + (x.erreurs_disques > 1 ? "s" : ""));
    });
    (st.ok ? st.disques || [] : []).forEach((x) => { if (x.temperature >= 55) p.push("Disque " + x.nom + " à " + x.temperature + " °C"); });
    // Lot 55 : TrueNAS ne met pas le disque système dans la liste des pools ; seules ses alertes en
    // parlent. Sans elles, l'écran disait « Tout va bien » avec un disque système dégradé.
    if (st.ok && !st.alertes) p.push("Alertes du stockage illisibles");
    alertesGraves(st).forEach((t) => {
      if ((st.pools || []).some((x) => !x.sain && t.includes("Pool " + x.nom + " "))) return;     // déjà dit au-dessus
      p.push(POOL_SYSTEME.test(t) ? "Disque système " + etatSysteme(t) : "Stockage : " + t);
    });
    if (batterieFaible()) p.push("Batterie de la tablette à " + batterie.pct + " %, branche-la");
    if (e.sauvegarde && e.sauvegarde.probleme) p.push("La sauvegarde du hub est à vérifier");
    const pannes = (e.services || []).filter(enPanne).filter((s) => s.id !== "freebox");
    if (pannes.length) p.push((pannes.length > 1 ? "Ne répondent pas : " : "Ne répond pas : ") + pannes.map((s) => s.nom).join(", "));
    const n = (e.compte || {}).inconnus_connectes || 0;
    if (n) p.push(n + (n > 1 ? " appareils inconnus connectés" : " appareil inconnu connecté"));
    const m = memoire(z), d = placeData(z);
    if (m && m.part >= 0.9) p.push("Mémoire du serveur presque pleine");
    if (d && d.part >= 0.9) p.push("Stockage presque plein");
    if (z.temperature >= 85) p.push("Processeur à " + z.temperature + " °C");
    return p;
  }
  function afficherResume() {
    if (!dernier) return;
    if (estFige()) {         // ne jamais écrire « Tout va bien » sur des chiffres anciens
      poser("resume-titre", "Le hub ne répond plus");
      poser("resume-detail", "<div>Les chiffres ci-dessous sont les derniers reçus.</div>");
      return;
    }
    const p = pointsARegarder(dernier);
    poser("resume-titre", p.length ? p.length + (p.length > 1 ? " points à regarder" : " point à regarder") : "Tout va bien");
    const visibles = p.length > 3 ? p.slice(0, 2).concat("Et " + (p.length - 2) + " autres") : p;
    poser("resume-detail", visibles.length ? visibles.map((x) => "<div>" + esc(x) + "</div>").join("") : "<div>Le serveur, le stockage et les services répondent.</div>");
  }

  function afficher(e) {
    dernier = e;
    $("association").hidden = true;
    $("principal").hidden = false;

    // Menu : présence, Internet, nombres à regarder
    const net = e.internet, m = e.moi;
    if (!m || !m.configure || m.present == null) $("moi").hidden = true;
    else info("moi", m.present ? "ok" : "", (m.present ? "À la maison" : "Absent") + (m.depuis ? " depuis " + depuis(m.depuis) : ""));
    const v = e.visiteurs || [];
    if (!v.length) $("visiteurs").hidden = true;
    else info("visiteurs", "ok", v.length > 2 ? v.length + " contacts présents" : v.map((x) => x.nom).join(" et ") + (v.length > 1 ? " sont là" : " est là"));
    if (!e.freebox.configure) info("internet", "", "Box pas autorisée");
    else if (!net) info("internet", "ko", "Box injoignable");
    else info("internet", net.etat === "up" ? "ok" : "ko", net.etat === "up" ? "Internet fonctionne" : "Internet coupé");
    const c = e.compte || {}, services = e.services || [], pannes = services.filter(enPanne).length;
    $("nb-appareils").textContent = c.inconnus_connectes || ""; $("nb-appareils").hidden = !c.inconnus_connectes;
    $("nb-services").textContent = pannes || ""; $("nb-services").hidden = !pannes;

    afficherServeur();
    afficherResume();
    afficherStockage(e.stockage);
    poser("historique-court", passages((e.historique || []).slice(0, 5)));
    poser("historique", passages(e.historique || []));

    // Services
    poser("services-court", services.map((s) => '<li data-service="' + esc(s.id) + '">' + pointService(s) + '<span class="' + (enPanne(s) ? "ko-txt" : s.ok ? "" : "gris") + '">' + esc(s.nom) + "</span></li>").join(""));
    $("services-compte").textContent = services.filter((s) => s.ok).length + " sur " + services.length + " répondent";
    poser("services", services.map((s) => {
      const lien = s.id === "freebox" ? e.freebox.lien : s.lien;
      const chiffres = s.cpu_pct != null || s.memoire_o != null
        ? '<span class="chiffres">' + esc(pourcent(s.cpu_pct) + " · " + octets(s.memoire_o)) + "</span>" : "";
      return '<li data-service="' + esc(s.id) + '" role="button" tabindex="0">' + pointService(s) + '<div class="texte"><b>' + esc(s.nom) + '</b><span class="' + (enPanne(s) ? "ko-txt" : "") + '">' +
        esc(s.detail) + "</span>" + chiffres + "</div>" + (lien ? '<a class="lien-admin" href="' + esc(lien) + '"' + cible() + ">Ouvrir</a>" : "") + "</li>";
    }).join(""));

    // Box
    $("box-modele").textContent = (net && net.box_modele) || "";
    let b = "";
    if (!e.freebox.configure) b = '<div class="gris">Le hub n\'est pas encore autorisé par la box.</div>';
    else if (net) {
      if (net.trafic_desc_o != null) b += ligne("Reçu", octets(net.trafic_desc_o) + "/s") + ligne("Envoyé", octets(net.trafic_mont_o) + "/s");
      b += ligne("En marche depuis", duree(net.box_uptime_s));
      if (net.box_temperature_max != null) b += ligne("Température", net.box_temperature_max + " °C");
      if (net.ipv4) b += ligne("IP publique", net.ipv4);
    }
    if (e.freebox.erreurs && e.freebox.erreurs.length) b += '<div class="ko-txt petit">' + esc(e.freebox.erreurs.join(" · ")) + "</div>";
    poser("box", b);

    afficherAppareils(e);
  }

  function afficherAppareils(e) {
    const c = e.compte || {}, tous = e.appareils || [];
    $("compte").textContent = (c.connectes || 0) + " connecté" + ((c.connectes || 0) > 1 ? "s" : "") +
      (c.inconnus_connectes ? ", " + c.inconnus_connectes + " inconnu" + (c.inconnus_connectes > 1 ? "s" : "") : "");
    const absents = tous.filter((a) => !a.actif).length;
    $("voir-tous").textContent = voirTous ? "Masquer les déconnectés" : "Afficher les déconnectés (" + absents + ")";
    $("voir-tous").hidden = !absents;
    const liste = tous.filter((a) => a.actif || voirTous);
    poser("appareils", liste.length ? liste.map((a) => {
      const classes = [a.actif ? "" : "absent", a.actif && !a.connu ? "inconnu" : ""].join(" ").trim();
      const badges = (a.connu ? "" : '<span class="badge">inconnu</span>') + (a.nouveau ? '<span class="badge nouveau">nouveau</span>' : "") +
        (a.contact_nom ? '<span class="badge nouveau">' + esc(a.contact_nom) + "</span>" : "");
      const sous = [a.actif && a.connecte_depuis ? "depuis " + depuis(a.connecte_depuis) : "", a.actif ? "" : ilYa(a.derniere_activite), a.fabricant,
        a.connu && a.nom_box && a.nom_box !== a.nom ? "box : " + a.nom_box : "", a.note, a.mac].filter(Boolean).join(" · ");
      const admin = a.lien_admin ? '<a class="lien-admin" href="' + esc(a.lien_admin) + '"' + cible() + ">Admin</a>" : "";
      return '<li class="' + classes + '" data-mac="' + esc(a.mac) + '"><span class="point ' + (a.actif ? "ok" : "") + '"></span>' +
        '<span class="texte"><span class="nom">' + esc(a.nom) + "</span>" + badges + '<div class="sous">' + esc(sous) + "</div></span>" +
        '<span class="ip">' + esc(a.ip || "") + "</span>" + admin + "</li>";
    }).join("") : '<li class="gris">' + (e.freebox.configure ? "Aucun appareil." : "En attente de l'autorisation de la box.") + "</li>");
  }

  // ------------------------------------------------------------ Détail (lot 51)
  function pourcent(v) { return v == null ? "—" : (v < 10 ? v.toFixed(1).replace(".", ",") : Math.round(v)) + " %"; }
  function parSeconde(v) { return v == null ? "—" : octets(v) + "/s"; }
  // points : [[instant en s, valeur]] ; le trait s'arrête quand il manque des mesures.
  function courbeSvg(points, dureeS, max, trouS, nom) {
    const fin = maintenant() / 1000;
    let trait = "", avant = null;
    points.forEach((p) => {
      if (p[1] == null || fin - p[0] > dureeS) return;
      const x = Math.min(1000, 1000 * (1 - (fin - p[0]) / dureeS)), y = 94 - Math.min(1, p[1] / (max || 1)) * 88;
      trait += (avant == null || p[0] - avant > trouS ? "M" : "L") + x.toFixed(1) + " " + y.toFixed(1);
      avant = p[0];
    });
    return '<div class="courbe"><svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label="' + esc(nom) + '">' +
      '<path class="repere" d="M0 50H1000" vector-effect="non-scaling-stroke"/><path class="trait" d="' + trait + '" vector-effect="non-scaling-stroke"/></svg></div>';
  }
  function carteCourbe(taille, titre, gros, detail, points, dureeS, max, trouS, axe) {
    return '<div class="carte ' + taille + '"><h2>' + esc(titre) + '</h2><div class="gros">' + esc(gros) + "<span>" + esc(detail) + "</span></div>" +
      courbeSvg(points, dureeS, max, trouS, titre) + '<div class="axe"><span>' + esc(axe) + "</span><span>maintenant</span></div></div>";
  }
  function valeurInfo(i) {
    if (i.type === "octets") return octets(i.valeur);
    if (i.type === "debit") return octets(i.valeur) + "/s";
    if (i.type === "ligne") return i.valeur >= 1e9 ? (i.valeur / 1e9).toFixed(1).replace(".", ",") + " Gb/s" : Math.round(i.valeur / 1e6) + " Mb/s";
    if (i.type === "duree") return duree(i.valeur);
    if (i.type === "depuis") return ilYa(i.valeur);
    return i.valeur;
  }
  const SANTE = { healthy: "bonne", unhealthy: "mauvaise", starting: "démarrage" };

  function afficherService(d) {
    poser("service-tete", "<h2>" + esc(d.nom) + '</h2><div class="sous">' + pointService(d) + "<span>" + esc(d.detail) + (d.ms != null ? " en " + d.ms + " ms" : "") + "</span></div>");
    poser("service-lien", d.lien ? '<a class="lien-admin" href="' + esc(d.lien) + '"' + cible() + ">Ouvrir</a>" : "");
    const c = d.conteneur;
    let h = "";
    if (c) {
      const pts = c.courbe || [], maxCpu = Math.max.apply(null, pts.map((p) => p[1] || 0).concat([5])), maxMem = Math.max.apply(null, pts.map((p) => p[2] || 0).concat([1])) * 1.15;
      h += carteCourbe("d6", "Processeur", pourcent(c.cpu_pct), "du serveur, haut de la courbe : " + pourcent(maxCpu), pts.map((p) => [p[0], p[1]]), 3600, maxCpu, 95, "il y a 1 h");
      h += carteCourbe("d6", "Mémoire", octets(c.memoire_o), c.memoire_max_o ? "sur " + octets(c.memoire_max_o) + " permis" : "sans limite fixée", pts.map((p) => [p[0], p[2]]), 3600, maxMem, 95, "il y a 1 h");
      h += '<div class="d12 tuiles">' + tuile("Reçu", parSeconde(c.recu_o_s)) + tuile("Envoyé", parSeconde(c.envoye_o_s)) +
        tuile("Lu sur le disque", parSeconde(c.lu_o_s)) + tuile("Écrit sur le disque", parSeconde(c.ecrit_o_s)) +
        tuile("En marche depuis", c.demarre_le ? depuis(c.demarre_le) : "arrêté", c.demarre_le ? "" : "ko") +
        tuile("Santé", SANTE[c.sante] || "pas de contrôle", c.sante === "healthy" ? "ok" : c.sante === "unhealthy" ? "ko" : "") + "</div>";
    }
    const lignes = d.infos.map((i) => ligne(i.nom, valeurInfo(i)));
    if (c) {
      lignes.push(ligne("Conteneur", c.nom), ligne("Image", c.image || "—"));
      if (c.version) lignes.push(ligne("Version", c.version));
      lignes.push(ligne("Processus", c.processus == null ? "—" : c.processus), ligne("Redémarrages après une panne", c.redemarrages == null ? "—" : c.redemarrages, c.redemarrages > 0 ? "ko" : ""));
    }
    if (d.sans_mesure) h += '<div class="carte d12 gris">' + esc(d.sans_mesure) + "</div>";
    if (lignes.length) h += '<div class="carte ' + (c ? "d6" : "d12") + '"><h2>Fiche</h2><div>' + lignes.join("") + "</div></div>";
    if (c) {
      const total = d.volumes.reduce((t, v) => t + (v.taille_o || 0), 0), connu = d.volumes.some((v) => v.taille_o != null);
      h += '<div class="carte d6"><h2>Stockage</h2>' + (d.volumes.length
        ? (connu ? '<div class="gros">' + esc(octets(total)) + "<span>mesuré " + esc(ilYa(d.volumes_le)) + "</span></div>" : '<div class="gris">Première mesure en cours, elle peut prendre quelques minutes.</div>') +
          "<div>" + d.volumes.map((v) => ligne(v.nom, octets(v.taille_o))).join("") + "</div>"
        : '<div class="gris">Ce service ne garde rien sur le disque.</div>') + "</div>";
    }
    poser("service-corps", h);
  }

  function afficherMachine(d) {
    const z = d.serveur, m = memoire(z), hist = d.historique || [];
    poser("machine-tete", "<h2>Serveur</h2><div class=\"sous\"><span>" + esc([d.processeur, z.coeurs ? z.coeurs + " cœurs" : "", d.truenas_version ? "TrueNAS " + d.truenas_version.split("-")[0] : "",
      "en marche depuis " + duree(z.uptime_s)].filter(Boolean).join(" · ")) + "</span></div>");
    const p = (i) => hist.map((x) => [x[0], x[i]]);
    const temps = hist.map((x) => x[3]).filter((x) => x != null), avecTemp = z.temperature != null;
    let h = (d.alertes || []).length ? '<div class="carte d12"><h2>Alertes du stockage</h2>' + d.alertes.map((a) => '<div class="ko-txt">' + esc(a) + "</div>").join("") + "</div>" : "";
    const t = avecTemp ? "d4" : "d6";
    h += carteCourbe(t, "Processeur", pourcent(z.processeur_pct), "charge " + (z.charge ? z.charge[0].toFixed(2).replace(".", ",") : "—"), p(1), 86400, 100, 190, "il y a 24 h");
    h += carteCourbe(t, "Mémoire", m ? pourcent(100 * m.part) : "—", m ? octets(m.utilise) + " sur " + octets(z.memoire.total_o) : "", p(2), 86400, 100, 190, "il y a 24 h");
    if (avecTemp) h += carteCourbe(t, "Température", z.temperature + " °C", temps.length ? "maximum " + Math.max.apply(null, temps) + " °C" : "", p(3), 86400, 100, 190, "il y a 24 h");
    const cs = (d.conteneurs || []).slice().sort((a, b) => (b.memoire_o || 0) - (a.memoire_o || 0));
    const nomService = (c) => { const s = c.service && ((dernier && dernier.services) || []).find((x) => x.id === c.service); return s ? s.nom : c.nom.replace(/^hub-/, ""); };
    h += '<div class="carte d6"><h2>Qui utilise le serveur</h2>' + (cs.length ? '<div class="rang titre"><span>Service</span><span>Processeur</span><span>Mémoire</span></div>' + cs.map((c) =>
      '<div class="rang"' + (c.service ? ' data-service="' + esc(c.service) + '"' : "") + "><span>" + esc(nomService(c)) + "</span><span>" +
      (c.etat === "running" ? esc(pourcent(c.cpu_pct)) + "</span><span>" + esc(octets(c.memoire_o)) : '</span><span class="gris">arrêté') + "</span></div>").join("")
      : '<div class="gris">' + esc(d.sans_mesure || "Aucun conteneur.") + "</div>") + "</div>";
    h += '<div class="carte d6"><h2>Disques</h2>' + (d.disques.length ? d.disques.map((x) => '<div class="pool">' +
      ligne(x.nom + (x.pool ? " (" + (x.pool === "boot-pool" ? "Système" : x.pool) + ")" : ""), x.erreurs ? x.erreurs + " erreur" + (x.erreurs > 1 ? "s" : "") : (x.temperature != null ? x.temperature + " °C" : ""), x.erreurs || x.temperature >= 55 ? "ko" : "") +
      '<div class="pied"><span>' + esc([x.modele, x.taille_o ? octets(x.taille_o) : ""].filter(Boolean).join(", ")) + "</span><span>lit " + esc(parSeconde(x.lu_o_s)) + ", écrit " + esc(parSeconde(x.ecrit_o_s)) + "</span></div></div>").join("")
      : '<div class="gris">Aucun disque lisible.</div>') + "</div>";
    h += '<div class="carte d6"><h2>Cœurs</h2><div class="coeurs">' + d.coeurs.map((v, i) => '<div class="coeur"><div><span>Cœur ' + (i + 1) + "</span><b>" + esc(pourcent(v)) + "</b></div>" + jauge((v || 0) / 100) + "</div>").join("") + "</div></div>";
    const mz = z.memoire;
    h += '<div class="carte d6"><h2>Mémoire et système</h2><div>' + (mz ? ligne("Programmes", octets(m.utilise)) + (mz.cache_zfs_o ? ligne("Cache ZFS, libérable", octets(mz.cache_zfs_o)) : "") + ligne("Disponible", octets(mz.disponible_o)) : "") +
      (d.echange ? ligne("Mémoire d'échange", octets(d.echange.utilise_o) + " / " + octets(d.echange.total_o)) : "") +
      (z.charge ? ligne("Charge sur 1, 5 et 15 min", z.charge.map((x) => x.toFixed(2).replace(".", ",")).join("  ")) : "") +
      (d.taches != null ? ligne("Tâches", d.taches) : "") + ligne("Noyau", d.noyau) + "</div></div>";
    poser("machine-corps", h);
    // Les barres des cœurs repartent de la valeur affichée avant cette lecture.
    const barres = $("machine-corps").querySelectorAll(".coeur");
    d.coeurs.forEach((v, i) => glisser("coeur" + i, v == null ? null : v / 100, true, (part) => {
      const p = Math.max(0, Math.min(1, part || 0)), jg = barres[i].querySelector(".jauge");
      ecrire(barres[i].querySelector("b"), pourcent(part == null ? null : part * 100));
      jg.className = "jauge" + niveau(p);
      jg.firstChild.style.width = (p * 100).toFixed(1) + "%";
    }));
  }

  function chargerDetail() {
    if (page !== "service" && page !== "serveur") return;
    const quoi = page, id = serviceId, corps = quoi === "serveur" ? "machine-corps" : "service-corps";
    // Une clé par page : ouvrir un autre service n'attend pas la réponse du précédent.
    return une("detail-" + quoi + (quoi === "serveur" ? "" : id), async () => {
      let r = null;
      try { r = await lire(quoi === "serveur" ? "/api/reseau/serveur/detail" : "/api/reseau/services/" + encodeURIComponent(id), DELAI_ETAT_MS); } catch (e) { /* dit ci-dessous */ }
      if (page !== quoi || (quoi === "service" && serviceId !== id)) return;    // page quittée entre-temps
      if (!r || !r.corps) poser(corps, '<div class="carte d12 ko-txt">Détail illisible pour le moment. L\'écran réessaie tout seul.</div>');
      else if (quoi === "serveur") afficherMachine(r.corps);
      else afficherService(r.corps);
    });
  }
  function ouvrirDetail(quoi, id) {
    if (page !== "service" && page !== "serveur") retourVers = page;
    else if (page === "serveur" && quoi === "service") retourVers = "serveur";
    serviceId = id || null;
    const s = id && ((dernier && dernier.services) || []).find((x) => x.id === id);
    poser(quoi === "serveur" ? "machine-tete" : "service-tete", "<h2>" + esc(quoi === "serveur" ? "Serveur" : s ? s.nom : "") + "</h2>");
    poser(quoi === "serveur" ? "machine-corps" : "service-corps", '<div class="carte d12 gris">Lecture…</div>');
    if (quoi === "service") poser("service-lien", "");
    ouvrirPage(quoi);
    chargerDetail();
  }
  function retour() {
    const vers = retourVers;
    retourVers = "accueil";
    if (vers === "serveur") { page = "accueil"; ouvrirDetail("serveur"); } else ouvrirPage(vers);
  }

  // ------------------------------------------------------------ Réglages de la box (lot 54)
  const ETAT_VPN = { started: "en marche", starting: "démarre", stopping: "s'arrête", stopped: "arrêté", error: "en erreur",
    up: "connecté", going_up: "se connecte", going_down: "se déconnecte", down: "déconnecté", waiting_wan: "attend Internet" };
  function afficherBox() {
    const b = box, liste = (b && b.appareils) || [];
    const modifiable = b.modifiable !== false;
    $("dns-modifier").hidden = !(b.dns && modifiable);
    const n = liste.filter((a) => a.fixe).length;
    $("box-compte").textContent = b.appareils ? n + (n > 1 ? " fixes" : " fixe") + " sur " + liste.length : "";
    $("box-aide").textContent = !b.configure ? "" : modifiable ? "Touche un appareil pour fixer ou libérer son adresse."
      : "Lecture seule. Pour modifier d'ici : Freebox OS, Gestion des accès, Applications, droit « Modification des réglages de la box ».";
    poser("box-adresses", b.appareils ? liste.map((a) =>
      '<li class="' + (modifiable ? "touche" : "") + (a.actif ? "" : " absent") + '"' + (modifiable ? ' role="button" tabindex="0"' : "") + ' data-ip-mac="' + esc(a.mac) + '"><span class="point ' + (a.actif ? "ok" : "") + '"></span>' +
      '<span class="texte"><span class="nom">' + esc(a.nom) + "</span>" + (a.fixe ? '<span class="badge nouveau">fixe</span>' : "") +
      '<div class="sous">' + esc([a.fixe ? (a.ip && a.ip !== a.fixe ? "prendra " + a.fixe + " à sa prochaine connexion" : "adresse réservée") : "pas réservée", a.mac].join(" · ")) +
      '</div></span><span class="ip">' + esc(a.ip || a.fixe || "") + "</span></li>").join("")
      : '<li class="gris">' + (b.configure ? "Adresses illisibles pour le moment." : "Le hub n'est pas encore autorisé par la box.") + "</li>");
    const passerelle = b.dhcp && b.dhcp.passerelle;
    poser("box-dns", b.dns ? (b.dns.length ? b.dns.map((s, i) => ligne(i ? "Secours" : "Principal", s === passerelle ? s + " (box)" : s)).join("")
      : '<div class="gris">Aucun serveur réglé.</div>') : '<div class="gris">Illisible pour le moment.</div>');
    let v = (b.vpn_serveurs || []).map((s) => ligne("Serveur " + s.nom, (ETAT_VPN[s.etat] || s.etat || "?") + (s.connexions ? ", " + s.connexions + " connecté" + (s.connexions > 1 ? "s" : "") : ""),
      s.etat === "started" ? "ok" : s.etat === "error" ? "ko" : "")).join("");
    if (b.vpn_connexions.length) v += ligne("Connectés", b.vpn_connexions.join(", "));
    if (b.vpn_client) v += ligne("Client VPN", b.vpn_client.actif ? [b.vpn_client.nom, ETAT_VPN[b.vpn_client.etat] || b.vpn_client.etat].filter(Boolean).join(", ") : "arrêté", b.vpn_client.etat === "up" ? "ok" : "");
    poser("box-vpn", v || '<div class="gris">Illisible pour le moment.</div>');
    const d = b.dhcp;
    poser("box-reseau", (d ? ligne("Box", d.passerelle || "—") + ligne("Adresses données", d.actif ? "par la box" : "DHCP arrêté", d.actif ? "" : "ko") +
      ligne("De", d.debut || "—") + ligne("À", d.fin || "—") : '<div class="gris">Illisible pour le moment.</div>') +
      (b.erreurs.length ? '<div class="ko-txt petit">' + esc(b.erreurs.join(" · ")) + "</div>" : ""));
  }
  function chargerBox() {
    return une("box", async () => {
      const r = await lire("/api/reseau/freebox", DELAI_ETAT_MS).catch(() => null);
      const mac = ipDemandee;
      ipDemandee = null;
      if (r && r.corps) { box = r.corps; afficherBox(); if (mac && page === "box") ouvrirIp(mac); }
      else if (!box) poser("box-adresses", '<li class="ko-txt">Réglages illisibles pour le moment. L\'écran réessaie tout seul.</li>');
    });
  }
  function ouvrirReglage(quoi, titre, infos) {
    $("reglage-titre").textContent = titre;
    $("reglage-infos").textContent = infos;
    $("reglage-ip").hidden = quoi !== "ip";
    $("reglage-dns").hidden = quoi !== "dns";
    $("reglage-code").value = "";
    $("reglage-erreur").hidden = true;
    $("reglage").hidden = false;
  }
  function fermerReglage() {
    $("reglage").hidden = true;
    $("reglage-code").value = "";
    reglage = null;
  }
  function ouvrirIp(mac) {
    const a = ((box && box.appareils) || []).find((x) => x.mac === mac);
    if (!a || box.modifiable === false) return;
    reglage = { quoi: "ip", mac: mac };
    $("ip-fixe").checked = !!a.fixe;
    $("ip-adresse").value = a.fixe || a.ip || "";
    $("ip-bloc").hidden = !a.fixe;
    ouvrirReglage("ip", "Adresse IP de " + a.nom, (a.fixe ? "Adresse réservée : " + a.fixe : "Adresse pas réservée" + (a.ip ? ", en ce moment " + a.ip : "")) +
      ". Si un autre appareil le joint par son adresse, il faudra la changer là aussi." +
      (a.aleatoire ? " Attention : son adresse MAC a l'air aléatoire. Si elle change, l'adresse fixe ne le suivra pas." : ""));
  }
  function ouvrirDns() {
    if (!box || !box.dns) return;
    reglage = { quoi: "dns" };
    const n = Math.max(2, box.dns.length);
    let h = "";
    for (let i = 0; i < n; i++) h += "<label>" + (i ? "Secours" : "Principal") + '<input maxlength="15" autocapitalize="off" spellcheck="false" value="' + esc(box.dns[i] || "") + '"></label>';
    $("dns-champs").innerHTML = h;
    $("dns-box").hidden = !(box.dhcp && box.dhcp.passerelle);
    ouvrirReglage("dns", "DNS de la maison", "Pour tous les appareils à la fois. Le hub vérifie que chaque serveur répond avant de changer quoi que ce soit.");
  }
  async function enregistrerReglage(ev) {
    ev.preventDefault();
    const demande = reglage, bouton = $("reglage-ok");
    if (!demande || bouton.disabled) return;
    const corps = { code: $("reglage-code").value };
    if (demande.quoi === "ip") corps.ip = $("ip-fixe").checked ? $("ip-adresse").value.trim() : null;
    else corps.serveurs = Array.from($("dns-champs").querySelectorAll("input"), (i) => i.value.trim());
    const erreur = (texte) => { $("reglage-erreur").textContent = texte; $("reglage-erreur").hidden = false; };
    if (demande.quoi === "ip" && corps.ip === "") { erreur("Tape une adresse, ou décoche « Toujours la même adresse »."); return; }
    bouton.disabled = true;
    bouton.textContent = "Vérification…";
    $("reglage-erreur").hidden = true;
    try {
      const r = await fetch("/api/reseau/freebox/" + (demande.quoi === "ip" ? "ip/" + encodeURIComponent(demande.mac) : "dns"),
        { method: "PUT", headers: entetes(true), credentials: "same-origin", body: JSON.stringify(corps) });
      const d = await r.json().catch(() => ({}));
      if (r.status === 401 && reglage === demande) $("reglage-code").value = "";
      if (!r.ok) throw new Error(d.detail || "erreur " + r.status);
      if (reglage === demande) fermerReglage();
      $("box-fait").textContent = d.message;
      $("box-fait").hidden = false;
      await chargerBox();
    } catch (e) {
      if (reglage === demande) erreur(e.message);
    }
    bouton.disabled = false;
    bouton.textContent = "Modifier";
  }

  // ------------------------------------------------------------ Valider une connexion (lot 69)
  // Rien n'est demandé au hub tant que la fenêtre est fermée. Le code n'est jamais gardé.
  let validation = null;       // fenêtre ouverte : { id: demande affichée ou null, minuteur, fin }
  function ouvrirValidation() {
    fermerValidation();
    validation = { id: null, minuteur: setInterval(chercherDemande, 2000), fin: false };
    $("validation-infos").textContent = "Recherche…";
    montrerDemande(null);
    $("validation").hidden = false;
    chercherDemande();
  }
  function fermerValidation() {
    if (validation) clearInterval(validation.minuteur);
    validation = null;
    $("validation").hidden = true;
    $("validation-code").value = "";
  }
  function montrerDemande(d) {
    validation.id = d ? d.id : null;
    ["validation-demande", "validation-refuser", "validation-ok"].forEach((id) => { $(id).hidden = !d; });
    $("validation-erreur").hidden = true;
    $("validation-code").value = "";
    if (!d) return;
    $("validation-numero").textContent = d.numero;
    $("validation-qui").textContent = (d.sorte === "essai" ? "Essai, " : "") + d.appareil + (d.ip ? ", depuis " + d.ip : "");
    $("validation-infos").textContent = "Vérifie que ce numéro est bien celui de ton écran.";
    $("validation-code").focus();
  }
  async function chercherDemande() {
    const ici = validation;
    if (!ici || ici.fin) return;
    await une("validation", async () => {
      let r = null;
      try { r = await lire("/api/reseau/connexions", DELAI_SERVEUR_MS); } catch (e) { /* dit ci-dessous */ }
      if (validation !== ici || ici.fin) return;
      if (!r || !r.corps) { if (!ici.id) $("validation-infos").textContent = "Le hub ne répond pas. L'écran réessaie."; return; }
      const l = r.corps.demandes;
      if (ici.id && l.some((d) => d.id === ici.id)) return;       // on ne touche pas à ce qui est en train d'être tapé
      const perdue = !!ici.id;
      if (l.length || perdue) montrerDemande(l[0] || null);
      if (!l.length) $("validation-infos").textContent = perdue ? "La demande a expiré. Recommence la connexion sur l'ordinateur."
        : "Aucune connexion en attente. Tape d'abord ton mot de passe sur l'ordinateur.";
    });
  }
  async function repondre(accepter) {
    const ici = validation;
    if (!ici || !ici.id || $("validation-ok").disabled) return;
    const corps = { accepter: accepter };
    if (accepter) corps.code = $("validation-code").value;
    $("validation-ok").disabled = $("validation-refuser").disabled = true;
    $("validation-erreur").hidden = true;
    try {
      const r = await fetch("/api/reseau/connexions/" + encodeURIComponent(ici.id),
        { method: "PUT", headers: entetes(true), credentials: "same-origin", body: JSON.stringify(corps) });
      const d = await r.json().catch(() => ({}));
      if (validation === ici) {
        if (r.ok) {
          ici.fin = true;
          montrerDemande(null);
          $("validation-infos").textContent = d.message;
          setTimeout(() => { if (validation === ici) fermerValidation(); }, 5000);
        } else {
          $("validation-code").value = "";
          $("validation-erreur").textContent = d.detail || "erreur " + r.status;
          $("validation-erreur").hidden = false;
        }
      }
    } catch (e) {
      if (validation === ici) { $("validation-erreur").textContent = "Le hub ne répond pas."; $("validation-erreur").hidden = false; }
    }
    $("validation-ok").disabled = $("validation-refuser").disabled = false;
  }

  // ------------------------------------------------------------ Batterie de la tablette (lot 56)
  // Lue par la page elle-même (navigator.getBattery). Seulement sur l'écran associé : ailleurs, ce
  // serait la batterie de l'ordinateur qui regarde. Illisible : rien n'est affiché.
  const BATTERIE_FAIBLE = 20;
  let batterie = null;         // { pct, charge }
  function batterieFaible() { return !!(jeton && batterie && !batterie.charge && batterie.pct <= BATTERIE_FAIBLE); }
  function afficherBatterie() {
    if (!jeton || !batterie) { $("batterie").hidden = true; return; }
    info("batterie", batterieFaible() ? "ko" : batterie.charge ? "ok" : "", "Batterie " + batterie.pct + " %" + (batterie.charge ? ", branchée" : ""));
  }
  async function suivreBatterie() {
    if (!navigator.getBattery) return;
    try {
      const b = await navigator.getBattery();
      const lireBatterie = () => {
        batterie = { pct: Math.round(b.level * 100), charge: b.charging };
        afficherBatterie();
        afficherResume();
      };
      ["levelchange", "chargingchange"].forEach((t) => b.addEventListener(t, lireBatterie));
      lireBatterie();
    } catch (e) { /* refusé par le navigateur : la ligne reste cachée */ }
  }

  // ------------------------------------------------------------ Météo (lot 56)
  const METEO_MS = 10 * 60000;
  const NUAGE = "M7 18a4 4 0 0 1-.5-8A6 6 0 0 1 18 9.500a4.300 4.300 0 0 1-.5 8.500z", NUAGE_HAUT = "M7 14a4 4 0 0 1-.5-8A6 6 0 0 1 18 5.500a4.300 4.300 0 0 1-.5 8.500z";
  function dessinCiel(c) {
    const soleil = "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 3v2M12 19v2M3 12h2M19 12h2M5.600 5.600l1.400 1.400M17 17l1.400 1.400M5.600 18.400L7 17M17 7l1.400-1.400";
    const lune = "M20 14.500A8.500 8.500 0 0 1 9.500 4a8.500 8.500 0 1 0 10.500 10.500z";
    const trait = c == null || c <= 1 ? (document.body.classList.contains("nuit") ? lune : soleil) : c <= 3 ? NUAGE : c <= 48 ? "M4 9h16M6 13h12M4 17h16"
      : c >= 95 ? NUAGE_HAUT + "M13 15l-3 4h4l-3 4" : (c >= 71 && c <= 77) || c === 85 || c === 86 ? NUAGE_HAUT + "M8 18h.01M12 18h.01M16 18h.01M10 21h.01M14 21h.01"
      : NUAGE_HAUT + "M8 17l-1 3M12 17l-1 3M16 17l-1 3";
    return '<svg class="ciel" viewBox="0 0 24 24" aria-hidden="true"><path d="' + trait + '"/></svg>';
  }
  function afficherMeteo(d) {
    const m = d.maintenant, j = d.aujourd_hui, t = d.demain;
    $("meteo").hidden = !(m || j);
    if (!(m || j)) return;
    const fourchette = (x) => x.t_min + "° à " + x.t_max + "°", pluie = (x) => x.pluie_proba != null ? ", pluie " + x.pluie_proba + " %" : "";
    poser("meteo", dessinCiel((m || j).code) + (m && m.temperature != null ? '<div class="degres">' + esc(m.temperature) + "°</div>" : "") + '<div class="texte"><div><b>' + esc((m || j).libelle) + "</b></div>" +
      (j ? "<div>" + esc(fourchette(j) + pluie(j)) + "</div>" : "") + (t ? "<div>Demain " + esc(fourchette(t) + pluie(t)) + "</div>" : "") +
      (d.ancienne ? "<div>Prévision lue " + esc(ilYa(d.lu_le)) + "</div>" : "") + "</div>");
  }
  function chargerMeteo() {
    return une("meteo", async () => {
      const r = await lire("/api/reseau/meteo", DELAI_ETAT_MS).catch(() => null);
      if (r && r.corps) { afficherMeteo(r.corps); meteoLe = performance.now(); }
      else if (meteoLe != null && performance.now() - meteoLe > 6 * 3600000) $("meteo").hidden = true;    // trop vieille pour être le temps du jour
    });
  }
  let meteoLe = null;

  // ------------------------------------------------------------ Courses (lot 56)
  // Cocher réagit tout de suite, puis le hub confirme ; s'il refuse, la case revient et l'écran le dit.
  const COURSES_MS = 60000;
  let courses = null, coursesTrier = false, coursesEnvois = 0, coursesTour = 0, coursesDitMinuteur = null;
  function direCourses(texte, ko) {
    const el = $("courses-dit");
    clearTimeout(coursesDitMinuteur);
    el.textContent = texte;
    el.className = "petit sans-marge " + (ko ? "ko-txt" : "ok-txt");
    el.hidden = !texte;
    if (texte) coursesDitMinuteur = setTimeout(() => { el.hidden = true; }, 8000);
  }
  function afficherCourses() {
    const n = courses.filter((a) => !a.coche).length, faits = courses.length - n;
    $("nb-courses").textContent = n || ""; $("nb-courses").hidden = !n;
    $("courses-compte").textContent = courses.length ? n + " à acheter" + (faits ? ", " + faits + (faits > 1 ? " cochés" : " coché") : "") : "";
    poser("courses", courses.length ? courses.map((a) => '<li class="' + (a.coche ? "coche" : "") + '" data-article="' + a.id + '" role="checkbox" tabindex="0" aria-checked="' + a.coche + '">' +
      '<span class="case-article"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg></span><span class="texte">' + esc(a.nom) + "</span>" +
      (a.quantite ? '<span class="quantite">' + esc(String(a.quantite).replace(".", ",") + (a.unite && a.unite !== "unité" ? " " + a.unite : "")) + "</span>" : "") + "</li>").join("")
      : '<li class="vide gris">La liste est vide.</li>');
  }
  function chargerCourses() {
    return une("courses", async () => {
      const tour = coursesTour;
      const r = await lire("/api/reseau/courses", DELAI_ETAT_MS).catch(() => null);
      if (coursesEnvois || tour !== coursesTour) return;      // touché entre-temps : cette lecture est déjà dépassée
      if (r && r.corps) {
        // Page ouverte : l'ordre affiché ne bouge pas sous le doigt (le hub met les cochés à la fin).
        const rang = {};
        if (page === "courses" && !coursesTrier) (courses || []).forEach((a, i) => { rang[a.id] = i + 1; });
        coursesTrier = false;
        courses = r.corps.articles.map((a, i) => [rang[a.id] || 1000 + i, a]).sort((x, y) => x[0] - y[0]).map((x) => x[1]);
        afficherCourses();
      }
      else if (!courses) poser("courses", '<li class="vide ko-txt">Liste illisible pour le moment. L\'écran réessaie tout seul.</li>');
    });
  }
  async function envoyerCourses(methode, chemin, corps) {
    const stop = new AbortController(), minuteur = setTimeout(() => stop.abort(), DELAI_ETAT_MS);
    coursesEnvois++; coursesTour++;
    try {
      const r = await fetch("/api/reseau/courses" + chemin, { method: methode, headers: entetes(true), credentials: "same-origin", body: JSON.stringify(corps), signal: stop.signal });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(r.status === 404 ? "cet article n'est plus sur la liste" : (d.detail || "erreur " + r.status).replace(/\.$/, ""));
      return d;
    } catch (e) {
      throw e.name === "AbortError" || e instanceof TypeError ? new Error("le hub ne répond pas") : e;
    } finally { clearTimeout(minuteur); coursesEnvois--; }
  }
  async function cocher(id) {
    const a = (courses || []).find((x) => x.id === id);
    if (!a || a.envoi) return;
    a.envoi = true;
    a.coche = !a.coche;
    afficherCourses();
    try { await envoyerCourses("PUT", "/" + id, { coche: a.coche }); }
    catch (e) { a.coche = !a.coche; afficherCourses(); direCourses("« " + a.nom + " » pas modifié : " + e.message + ".", true); }
    a.envoi = false;
    if (!coursesEnvois) chargerCourses();
  }
  async function ajouterCourse(ev) {
    ev.preventDefault();
    const nom = $("courses-nom").value.trim(), bouton = $("courses-ok");
    if (!nom || bouton.disabled) return;
    bouton.disabled = true;
    try {
      const d = await envoyerCourses("POST", "", { nom: nom });
      if ($("courses-nom").value.trim() === nom) $("courses-nom").value = "";
      direCourses("« " + d.nom + " » " + (d.deja ? "est déjà sur la liste." : "ajouté."));
      if (!d.deja && courses) { courses.unshift(d); afficherCourses(); }
    } catch (e) { direCourses("Pas ajouté : " + e.message + ".", true); }
    bouton.disabled = false;
    if (!coursesEnvois) chargerCourses();
  }

  // ------------------------------------------------------------ Nouvelle version (lot 57)
  // Le hub donne à chaque lecture l'empreinte des fichiers de cette page et l'instant de son démarrage.
  // Page changée puis hub redémarré : la page se recharge seule. Page changée sans redémarrage : elle
  // attend 15 min, le temps que l'installation en cours aille au bout (les tests passent entre-temps).
  // Jamais pendant une saisie, et jamais en boucle : la version de départ est celle lue à l'ouverture.
  const VERSION_STABLE_MS = 30000, VERSION_SEULE_MS = 15 * 60000, REPOS_MS = 60000;
  let versionOuverte = null, versionVue = null, versionVueLe = 0;
  function saisieEnCours() {
    const repos = performance.now() - toucheLe;
    if (repos > RETOUR_ACCUEIL_MS) return false;        // laissée en plan : comme pour le retour à l'accueil
    return repos < REPOS_MS || !$("fiche").hidden || !$("reglage").hidden || !!$("courses-nom").value.trim();
  }
  function suivreVersion(v) {
    if (!v || !v.empreinte) return;
    if (!versionOuverte) { versionOuverte = v; return; }
    if (v.empreinte === versionOuverte.empreinte) { versionVue = null; return; }
    const t = performance.now();
    if (versionVue !== v.empreinte) { versionVue = v.empreinte; versionVueLe = t; return; }     // copie peut-être en cours
    const attente = v.demarre !== versionOuverte.demarre ? VERSION_STABLE_MS : VERSION_SEULE_MS;
    if (t - versionVueLe < attente || coursesEnvois || saisieEnCours()) return;
    location.reload();
  }

  // ------------------------------------------------------------ Chargement
  const enVol = {};
  async function lire(chemin, delai) {
    const stop = new AbortController();
    const minuteur = setTimeout(() => stop.abort(), delai);
    try {
      const r = await fetch(chemin, { headers: entetes(false), credentials: "same-origin", cache: "no-store", signal: stop.signal });
      if (r.ok || r.status === 401 || r.status === 403) caler(r);
      return { statut: r.status, corps: r.ok ? await r.json() : null };
    } finally { clearTimeout(minuteur); }
  }
  // Une demande de chaque sorte à la fois ; une erreur n'arrête jamais les suivantes.
  async function une(nom, action) {
    if (enVol[nom]) return;
    enVol[nom] = true;
    try { await action(); } catch (e) { console.warn("Écran :", nom, e); }
    enVol[nom] = false;
    fraicheur();
  }

  function chargerServeur() {
    return une("serveur", async () => {
      const r = await lire("/api/reseau/serveur", DELAI_SERVEUR_MS);
      if (!r.corps) return;                // jeton refusé ou hub en panne : chargerEtat s'en occupe
      serveur = r.corps.serveur;
      serveurLe = performance.now();
      if (serveur.processeur_pct != null) courbe.push({ t: serveurLe, v: serveur.processeur_pct });
      afficherServeur();
      afficherResume();
    });
  }
  function chargerEtat(frais) {
    return une("etat", async () => {
      const r = await lire("/api/reseau/etat" + (frais ? "?frais=1" : ""), DELAI_ETAT_MS);
      if (r.statut === 401 || r.statut === 403) {
        if (jeton) {
          try { localStorage.removeItem(CLE); } catch (e) { /* rien */ }
          jeton = null;
        }
        $("valider-ouvrir").hidden = true;
        fermerValidation();
        dernier = null; etatLe = null;
        await proposerAssociation();
        return;
      }
      if (!r.corps) return;
      etatLe = performance.now();
      if (!serveur) serveur = r.corps.serveur;
      const premier = !dernier;
      afficher(r.corps);
      suivreVersion(r.corps.page);
      if (premier) { chargerMeteo(); chargerCourses(); afficherBatterie(); }
      $("associer-ici").hidden = !!jeton;     // vue avec une session : on peut associer cet écran
      $("valider-ouvrir").hidden = !jeton;    // lot 69 : réservé à l'écran associé
    });
  }
  function toutCharger(frais) { return Promise.all([chargerServeur(), chargerEtat(frais)]); }

  // Dit si les chiffres sont en direct ou figés, et depuis quand.
  function estFige() { return performance.now() - (serveurLe == null ? demarreLe : serveurLe) > FIGE_S * 1000; }
  function fraicheur() {
    if (!$("association").hidden) { info("direct", "", "Écran pas associé"); return; }
    const t = performance.now();
    const ageServeur = (t - (serveurLe == null ? demarreLe : serveurLe)) / 1000, ageEtat = (t - (etatLe == null ? demarreLe : etatLe)) / 1000;
    const fige = estFige();
    afficherResume();
    const combien = (s) => s < 90 ? Math.round(s / 10) * 10 + " s" : duree(s);
    if (fige) info("direct", "ko", "Figé depuis " + combien(ageServeur));
    else info("direct", serveurLe == null ? "" : "ok", serveurLe == null ? "En attente…" : "En direct");
    $("serveur-maj").textContent = serveurLe == null ? "" : fige ? "figé depuis " + combien(ageServeur) : "en direct";
    const b = $("bandeau");
    let texte = "";
    if (fige) texte = "Le hub ne répond plus depuis " + combien(ageServeur) + " : les chiffres affichés sont anciens. L'écran réessaie tout seul.";
    else if (ageEtat > 90) texte = "Le serveur est en direct, mais le reste de l'écran date de " + combien(ageEtat) + ". L'écran réessaie tout seul.";
    b.className = "bandeau" + (fige ? " ko" : "");
    b.hidden = !texte;
    if (b.textContent !== texte) b.textContent = texte;
  }

  async function proposerAssociation() {
    $("principal").hidden = true;
    $("bandeau").hidden = true;
    $("association").hidden = false;
    $("associer-ici").hidden = true;
    afficherBatterie();
    let connecte = false;
    try { connecte = !!(await (await fetch("/api/auth/status", { credentials: "same-origin" })).json()).authentifie; } catch (e) { /* rien */ }
    const bouton = $("asso-bouton");
    if (connecte) {
      $("asso-texte").textContent = "Tu es connecté : associe cet écran pour qu'il affiche l'état du réseau en permanence.";
      bouton.textContent = "Associer cet écran";
      bouton.onclick = associer;
    } else {
      $("asso-texte").textContent = "Cet écran n'est pas encore associé au hub. Connecte-toi une fois pour l'associer.";
      bouton.textContent = "Se connecter";
      bouton.onclick = () => { location.href = "/login?suite=/tablette/"; };
    }
  }

  async function associer() {
    const bouton = $("asso-bouton");
    bouton.disabled = true;
    try {
      const r = await fetch("/api/reseau/jeton-kiosque", { method: "POST", credentials: "same-origin" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.jeton) throw new Error(d.detail || "erreur " + r.status);
      localStorage.setItem(CLE, d.jeton);
      jeton = d.jeton;
      // La tablette ne garde pas de session : seul le jeton kiosque reste.
      await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => null);
      await toutCharger(true);
    } catch (e) {
      $("asso-texte").textContent = "Association impossible : " + e.message;
    }
    bouton.disabled = false;
  }

  // ------------------------------------------------------------ Fiche d'un appareil
  function ouvrirFiche(mac) {
    const a = ((dernier && dernier.appareils) || []).find((x) => x.mac === mac);
    if (!a) return;
    ficheMac = mac;
    $("fiche-titre").textContent = a.connu ? "Modifier l'appareil" : "Reconnaître cet appareil";
    $("fiche-infos").textContent = [a.ip, a.mac, a.fabricant, a.nom_box ? "nom donné par la box : " + a.nom_box : ""].filter(Boolean).join(" · ");
    $("fiche-nom").value = a.connu ? a.nom : (a.nom_box || "");
    $("fiche-lien").value = a.lien_admin || "";
    $("fiche-note").value = a.note || "";
    $("fiche-moi").checked = !!a.moi;
    choisirContact(a.contact ? { chemin: a.contact, nom: a.contact_nom } : { chemin: "", nom: "" });
    $("fiche-prevenir").value = a.prevenir || "toujours";
    $("fiche-historique").textContent = "";
    chargerHistoriqueFiche(mac);
    $("fiche-code").value = "";
    $("fiche-code-bloc").hidden = true;
    $("fiche-erreur").hidden = true;
    $("fiche").hidden = false;
    $("fiche-nom").focus();
  }

  // Contact (lot 52) : le hub propose quelques noms à partir de deux lettres ; il faut en toucher un.
  function choisirContact(c) {
    clearTimeout(rechercheContact);
    contact = c;
    $("fiche-contact").value = c.nom;
    $("fiche-contact-choix").hidden = true;
    $("fiche-prevenir-bloc").hidden = !c.chemin;
    $("fiche-erreur").hidden = true;
  }
  function chercherContact() {
    clearTimeout(rechercheContact);
    contact = { chemin: "", nom: "" };
    $("fiche-prevenir-bloc").hidden = true;
    const q = $("fiche-contact").value.trim();
    if (q.length < 2) { $("fiche-contact-choix").hidden = true; return; }
    rechercheContact = setTimeout(async () => {
      let h;
      try {
        const r = await fetch("/api/reseau/contacts?q=" + encodeURIComponent(q), { headers: entetes(false), credentials: "same-origin", cache: "no-store" });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "erreur " + r.status);
        h = (await r.json()).contacts.map((c) => '<button class="bouton discret" type="button" data-chemin="' + esc(c.chemin) + '">' + esc(c.nom) + "</button>").join("")
          || "Aucune fiche de contact à ce nom.";
      } catch (e) { h = "Recherche impossible : " + esc(e.message); }
      if (q !== $("fiche-contact").value.trim() || contact.chemin) return;      // la saisie a continué
      $("fiche-contact-choix").innerHTML = h;
      $("fiche-contact-choix").hidden = false;
    }, 300);
  }

  async function chargerHistoriqueFiche(mac) {
    try {
      const r = await fetch("/api/reseau/historique?jours=30&limite=10&mac=" + encodeURIComponent(mac),
        { headers: entetes(false), credentials: "same-origin", cache: "no-store" });
      if (!r.ok || ficheMac !== mac) return;
      const d = await r.json();
      $("fiche-historique").innerHTML = d.evenements.length
        ? "Derniers passages : " + d.evenements.map((ev) => esc(heure(ev.quand)) + (ev.type === "arrivee" ? " arrivée" : " départ")).join(" · ")
        : "Aucune arrivée ni départ noté depuis 30 jours.";
    } catch (e) { /* rien : la fiche reste utilisable */ }
  }

  async function enregistrerFiche(ev) {
    ev.preventDefault();
    if ($("fiche-contact").value.trim() && !contact.chemin) {
      $("fiche-erreur").textContent = "Touche un nom proposé sous « Contact », ou vide le champ.";
      $("fiche-erreur").hidden = false;
      return;
    }
    const corps = { nom: $("fiche-nom").value, lien_admin: $("fiche-lien").value, note: $("fiche-note").value,
      moi: $("fiche-moi").checked, contact: contact.chemin, prevenir: $("fiche-prevenir").value };
    // Lot 59 : le hub demande le code de la tablette seulement pour ce qui protège (ton téléphone, « Jamais », un lien…).
    if ($("fiche-code").value) corps.code = $("fiche-code").value;
    $("fiche-code").value = "";
    try {
      const r = await fetch("/api/reseau/appareils/" + encodeURIComponent(ficheMac),
        { method: "PUT", headers: entetes(true), credentials: "same-origin", body: JSON.stringify(corps) });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        if (r.status === 401 && /code de la tablette/i.test(d.detail || "")) { $("fiche-code-bloc").hidden = false; $("fiche-code").focus(); }
        throw new Error(d.detail || "erreur " + r.status);
      }
      $("fiche").hidden = true;
      await toutCharger(true);
    } catch (e) {
      $("fiche-erreur").textContent = e.message;
      $("fiche-erreur").hidden = false;
    }
  }

  // ------------------------------------------------------------ Pages
  const MENU = { service: "services", serveur: "accueil" };    // page du menu dont dépend un détail
  function ouvrirPage(nom) {
    page = nom;
    if (nom === "box") { $("box-fait").hidden = true; chargerBox(); }
    if (nom === "courses") { direCourses(""); coursesTrier = true; chargerCourses(); }
    document.querySelectorAll(".page").forEach((p) => { p.hidden = p.dataset.page !== nom; });
    document.querySelectorAll(".lien-menu").forEach((b) => {
      if (b.dataset.page === (MENU[nom] || nom)) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
  }

  // ------------------------------------------------------------ Horloge et démarrage
  function horloge() {
    const n = new Date(maintenant());
    const h = heureParis(n);
    // Affichage de nuit (22 h – 7 h) : mêmes bruns, en sombre.
    document.body.classList.toggle("nuit", h >= 22 || h < 7);
    $("horloge").textContent = n.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: FUSEAU });
    $("date").textContent = n.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", timeZone: FUSEAU });
  }

  function demarrer() {
    horloge();
    setInterval(() => {
      horloge();
      fraicheur();
      if (reglage && performance.now() - toucheLe > RETOUR_ACCUEIL_MS) fermerReglage();     // code peut-être déjà tapé
      if (performance.now() - toucheLe > RETOUR_ACCUEIL_MS) $("fiche-code").value = "";
      if (validation && performance.now() - toucheLe > RETOUR_ACCUEIL_MS) fermerValidation();
      if (jeton && $("fiche").hidden && !reglage && page !== "accueil" && performance.now() - toucheLe > RETOUR_ACCUEIL_MS) ouvrirPage("accueil");
    }, 5000);
    ["pointerdown", "keydown", "scroll"].forEach((t) => document.addEventListener(t, () => { toucheLe = performance.now(); }, true));
    document.querySelectorAll(".lien-menu").forEach((b) => b.addEventListener("click", () => ouvrirPage(b.dataset.page)));
    document.querySelectorAll(".retour").forEach((b) => b.addEventListener("click", retour));
    const toucher = (ev) => {
      if (ev.target.closest("a, button")) return;       // « Ouvrir » garde son rôle
      const s = ev.target.closest("[data-service]"), c = ev.target.closest("[data-ouvre]");
      if (s) ouvrirDetail("service", s.dataset.service); else if (c) ouvrirDetail(c.dataset.ouvre); else return;
      ev.preventDefault();
    };
    $("principal").addEventListener("click", toucher);
    $("principal").addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") toucher(ev); });
    $("voir-tous").addEventListener("click", () => { voirTous = !voirTous; if (dernier) afficherAppareils(dernier); });
    $("appareils").addEventListener("click", (ev) => {
      if (ev.target.closest("a")) return;            // lien d'administration : on le laisse s'ouvrir
      const li = ev.target.closest("li[data-mac]");
      if (li) ouvrirFiche(li.getAttribute("data-mac"));
    });
    const toucherArticle = (ev) => {
      const li = ev.target.closest("li[data-article]");
      if (li) { ev.preventDefault(); cocher(Number(li.dataset.article)); }
    };
    $("courses").addEventListener("click", toucherArticle);
    $("courses").addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") toucherArticle(ev); });
    $("courses-form").addEventListener("submit", ajouterCourse);
    $("valider-ouvrir").addEventListener("click", ouvrirValidation);
    $("validation-fermer").addEventListener("click", fermerValidation);
    $("validation-refuser").addEventListener("click", () => repondre(false));
    $("validation-form").addEventListener("submit", (ev) => { ev.preventDefault(); repondre(true); });
    const toucherAdresse = (ev) => {
      const li = ev.target.closest("li[data-ip-mac]");
      if (li) { ev.preventDefault(); ouvrirIp(li.dataset.ipMac); }
    };
    $("box-adresses").addEventListener("click", toucherAdresse);
    $("box-adresses").addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") toucherAdresse(ev); });
    $("dns-modifier").addEventListener("click", ouvrirDns);
    $("dns-box").addEventListener("click", () => {
      $("dns-champs").querySelectorAll("input").forEach((i, n) => { i.value = n ? "" : box.dhcp.passerelle; });
    });
    $("ip-fixe").addEventListener("change", () => { $("ip-bloc").hidden = !$("ip-fixe").checked; });
    $("reglage-form").addEventListener("submit", enregistrerReglage);
    $("reglage-annuler").addEventListener("click", fermerReglage);
    $("fiche-ip").addEventListener("click", () => { ipDemandee = ficheMac; $("fiche").hidden = true; ouvrirPage("box"); });
    $("fiche-form").addEventListener("submit", enregistrerFiche);
    $("fiche-contact").addEventListener("input", chercherContact);
    $("fiche-contact-choix").addEventListener("click", (ev) => {
      const b = ev.target.closest("button[data-chemin]");
      if (b) choisirContact({ chemin: b.dataset.chemin, nom: b.textContent });
    });
    $("fiche-annuler").addEventListener("click", () => { $("fiche").hidden = true; });
    $("associer-ici").addEventListener("click", () => {
      if (confirm("Associer cet écran comme kiosque ? Ta session sera fermée sur cet appareil.")) associer();
    });
    toutCharger(false);
    suivreBatterie();
    // Écran éteint : rien n'est demandé. Rallumé : tout est relu aussitôt.
    setInterval(() => { if (!document.hidden && $("association").hidden) chargerServeur(); }, SERVEUR_MS);
    setInterval(() => { if (!document.hidden) chargerEtat(false); }, ETAT_MS);
    setInterval(() => { if (!document.hidden && page === "box") chargerBox(); }, ETAT_MS);
    setInterval(() => { if (!document.hidden) chargerDetail(); }, SERVEUR_MS);
    setInterval(() => { if (!document.hidden && page === "courses") chargerCourses(); }, ETAT_MS);
    setInterval(() => { if (!document.hidden && dernier && page !== "courses") chargerCourses(); }, COURSES_MS);
    setInterval(() => { if (!document.hidden && dernier) chargerMeteo(); }, METEO_MS);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      toutCharger(false);
      if (dernier) { chargerCourses(); chargerMeteo(); }
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", demarrer);
  else demarrer();
})();
