/* =========================================================
   NAVI — secteur « Navi » : conversation avec l'IA locale.
   Lecture de tous les modules ; écritures encadrées (lot 14) : ce que Navi
   écrit directement s'affiche en pastille ✎ (clic = ouvrir la note), ce
   qu'elle propose s'affiche en carte avec Accepter / Refuser.
   Sous chaque réponse (lot 22) : modèle, durée et jetons mesurés par Ollama
   (prompt + réponse, sur la taille du contexte) ; survol = détail et notes de
   consignes envoyées au modèle (lot 23).
   API : /api/navi/etat, /api/navi/reglages, /api/navi/conversations, /api/navi/recap,
         /api/navi/message (réponse au fil de l'eau : une ligne JSON par événement).
   Lot 43 : « Répondre avec » (navi_agent.js) choisit la Navi locale ou Hermes ; ☁ = réponse d'un modèle en ligne.
   Le Markdown des réponses passe par marked + DOMPurify (locaux) ; images,
   cadres et médias sont refusés : une réponse ne peut charger aucune ressource
   extérieure (pas de fuite de données par une image piégée).
   ========================================================= */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (!$("navi-card")) return;

  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("navi-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }

  const INTERDITS = ["img", "picture", "source", "video", "audio", "iframe", "frame", "object", "embed", "svg", "math",
    "form", "input", "button", "textarea", "select", "style", "link", "meta", "base"];
  function md(texte) {
    if (window.marked && window.DOMPurify) {
      try {
        const html = window.marked.parse(String(texte || ""), { breaks: true, gfm: true });
        const propre = window.DOMPurify.sanitize(html, { FORBID_TAGS: INTERDITS, FORBID_ATTR: ["style", "srcset", "src"] });
        const d = document.createElement("div");
        d.innerHTML = propre;
        d.querySelectorAll("a").forEach((a) => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
        return d.innerHTML;
      } catch (e) { /* texte brut ci-dessous */ }
    }
    return esc(texte).replace(/\n/g, "<br>");
  }

  const OUTILS = {
    resume_du_jour: () => "📋 Résumé du jour",
    rechercher: (a) => "🔎 Recherche « " + (a.texte || "") + " »",
    lire_note: (a) => "📄 Note « " + (a.nom || "") + " »" + (a.partie ? " (" + a.partie + ")" : ""),
    ouvrir_fiches: (a) => "📚 " + ([].concat(a.titres || []).join(" + ") || "Fiches de méthode"),
    verifier_notes: () => "🧹 Contrôle de ses notes",
    ranger_memoire: (a) => "🧹 Mémoire" + (a.sujet ? " « " + a.sujet + " »" : ""),
    noter_chez_moi: (a) => "📚 Fiche « " + (a.fiche || "") + " »",
    proposer_regle: (a) => "📐 Règle « " + (a.note || "") + " » (proposition)",
    agenda: (a) => "📅 Agenda (" + (a.jours || 7) + " j)",
    sante: (a) => "❤️ Santé (" + (a.jours || 7) + " j)",
    sport: (a) => "🏃 Sport (" + (a.dernieres ? a.dernieres + " dernières" : (a.jours || 7) + " j") + (a.sport ? ", " + a.sport : "") + ")",
    synchroniser_montre: () => "⌚ Synchro de la montre",
    noter_seance: (a) => "🏁 Séance" + (a.seance ? " #" + String(a.seance).replace("#", "") : a.sport ? " " + a.sport : ""),
    debrief: () => "🗓 Débrief du hub",
    cuisine: (a) => "🍽 Cuisine (" + (a.jours || 7) + " j)",
    meteo: (a) => "🌤 Météo" + (a.lieu ? " « " + a.lieu + " »" : "") + " (" + Math.max(2, a.jours || 3) + " j)",
    finance: (a) => "💶 Finance" + (a.mois ? " (" + a.mois + ")" : ""),
    maison: () => "🏠 Maison",
    contacts: (a) => "👥 " + (a.nom ? "Fiche de " + a.nom : "Contacts"),
    veille: (a) => "📰 Veille (" + (a.jours || 1) + " j)",
    creer_contact: (a) => "👤 Nouvelle fiche " + (a.nom_complet || a.titre || a.prenom || ""),
    memoriser: (a) => "🧠 Mémoire" + (a.sujet ? " « " + a.sujet + " »" : ""),
    mettre_a_jour_contact: (a) => "👤 Fiche " + (a.nom || ""),
    noter_demande: (a) => "📌 Demande" + (a.sujet ? " « " + a.sujet + " »" : ""),
    ajouter_courses: () => "🛒 Courses",
    cocher_courses: () => "🛒 Courses achetées",
    modifier_frigo: (a) => "🧊 Frigo" + (a.produit ? " « " + a.produit + " »" : ""),
    noter_repas: () => "🍽 Repas",
    noter_eau: () => "💧 Eau",
    creer_recette: (a) => "📖 Recette" + (a.nom ? " « " + a.nom + " »" : ""),
    menu: () => "🍽 Menu de la semaine",
    changer_menu: () => "🍽 Menu",
    ajouter_evenement: (a) => "📅 Agenda" + (a.titre ? " « " + a.titre + " »" : ""),
    modifier_evenement: (a) => "📅 " + (a.annuler ? "Annulation" : "Modification") + " « " + (a.titre || "") + " »",
    silence_rappels: () => "🔕 Rappels coupés",
    objectif_sport: (a) => "🎯 Objectif" + (a.nom ? " « " + a.nom + " »" : ""),
    type_semaine: () => "🗓 Type de semaine",
    proposer_courses: () => "🛒 Courses (proposition)",
    proposer_depense: (a) => "💶 " + (a.type === "revenu" ? "Revenu" : "Dépense") + (a.montant ? " " + a.montant + " €" : "") + " (proposition)",
    noter_depense: (a) => "💶 " + (/^(rev|inc)/i.test(a.type || "") ? "Revenu" : "Dépense") + (a.montant ? " " + a.montant + " €" : ""),
    ranger_depense: (a) => "🗂 « " + (a.libelle || "") + " » dans " + (a.categorie || "?"),
    regler_budget: (a) => "🎯 Budget " + (a.categorie || ""),
    suivre_abonnement: (a) => "🔁 Abonnement " + (a.nom || ""),
    creer_categorie: (a) => "🏷 Catégorie " + (a.nom || ""),
    proposer_modif_evenement: (a) => "📅 " + (a.annuler ? "Annulation" : "Modification") + " « " + (a.titre || "") + " » (proposition)",
    proposer_evenement: () => "📅 Agenda (proposition)",
    proposer_note_rapide: () => "🗒 Note rapide (proposition)",
  };
  function libelleOutil(nom, args) { const f = OUTILS[nom]; return f ? f(args || {}) : "🔧 " + nom; }

  let convId = null;
  let enCours = null;           // AbortController de la réponse en cours
  let vueMaj = null;            // date de mise à jour de la conversation affichée (lot 32)
  let derniereListe = "";       // signature de la liste affichée (lot 32)
  let etat = null;

  // ------------------------------------------------------------------ affichage
  function fil() { return $("navi-fil"); }
  function enBas() { const f = fil(); return f.scrollHeight - f.scrollTop - f.clientHeight < 80; }
  function descendre(forcer) { const f = fil(); if (forcer || enBas()) f.scrollTop = f.scrollHeight; }

  function accueil() {
    fil().innerHTML = '<div class="navi-accueil"><b>Navi</b> lit tes données du hub (sommeil, sport, agenda, notes…) ' +
      "écrit directement dans ton <b>agenda</b>, ta <b>cuisine</b>, ton <b>sport</b> et les <b>fiches contact</b> : « Annuler » remet comme avant. Pour <b>supprimer</b>, ou après avoir lu un texte venu d'ailleurs, elle <b>propose</b> et tu décides. Elle n'envoie <b>aucun message</b>.<br>Elle te répond en anglais.</div>";
  }

  function bulleUtilisateur(texte) {
    const b = document.createElement("div");
    b.className = "navi-bulle user";
    b.textContent = texte;
    fil().appendChild(b);
    return b;
  }

  function bulleNavi(m) {
    const b = document.createElement("div");
    b.className = "navi-bulle assistant" + (m && m.erreur ? " erreur" : "");
    b.innerHTML = '<div class="navi-outils"></div><div class="md"></div><div class="navi-props"></div><div class="navi-meta" hidden></div>';
    if (m) {
      (m.outils || []).forEach((o) => {
        const c = ajouterOutil(b, o.nom, o.args);
        if (o.resultat) lierResultat(b, c, o.resultat);
        (o.ecritures || []).forEach((e) => ajouterEcriture(b, e));
        (o.propositions || []).forEach((p) => ajouterProposition(b, p, true));
      });
      b.querySelector(".md").innerHTML = m.erreur ? esc(m.contenu) : md(m.contenu);
      metaBulle(b, m.duree_ms, m.modele, m);
    }
    fil().appendChild(b);
    return b;
  }

  function ajouterOutil(b, nom, args) {
    const s = document.createElement("span");
    s.className = "navi-outil";
    s.textContent = libelleOutil(nom, args);
    b.querySelector(".navi-outils").appendChild(s);
    return s;
  }

  // Ce que le hub a renvoyé à Navi (JSON) -> texte lisible, affiché en texte brut (jamais en HTML).
  function lisible(v, retrait) {
    retrait = retrait || "";
    if (Array.isArray(v)) return v.map((x) => retrait + "• " + lisible(x, retrait + "  ").trimStart()).join("\n");
    if (v && typeof v === "object") {
      return Object.keys(v).map((k) => {
        const x = v[k];
        const titre = retrait + k.replace(/_/g, " ");
        return (x && typeof x === "object") ? titre + " :\n" + lisible(x, retrait + "  ") : titre + " : " + x;
      }).join("\n");
    }
    return retrait + String(v);
  }

  function lierResultat(b, puce, brut) {
    let texte = brut;
    try { texte = lisible(JSON.parse(String(brut).replace(/…\(résultat tronqué\)$/, ""))); } catch (e) { /* tronqué : brut */ }
    puce.classList.add("cliquable");
    puce.setAttribute("role", "button");
    puce.tabIndex = 0;
    puce.title = "Voir ce que le hub a renvoyé à Navi";
    const ouvrir = () => {
      const deja = b.querySelector(".navi-resultat");
      const memePuce = deja && deja.dataset.puce === puce.dataset.n;
      if (deja) deja.remove();
      b.querySelectorAll(".navi-outil.actif").forEach((x) => x.classList.remove("actif"));
      if (memePuce) return;
      const pre = document.createElement("pre");
      pre.className = "navi-resultat";
      pre.dataset.puce = puce.dataset.n;
      pre.textContent = texte;
      b.querySelector(".navi-outils").after(pre);
      puce.classList.add("actif");
    };
    puce.dataset.n = String(b.querySelectorAll(".navi-outil").length) + "-" + Math.random().toString(36).slice(2, 7);
    puce.addEventListener("click", ouvrir);
    puce.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ouvrir(); } });
  }

  // ✎ Écriture directe de Navi : pastille, clic = ouvrir la note dans « Notes Obsidian ».
  // Lot 72 : une écriture directe s'annule d'ici ; le hub refuse si quelque chose a changé depuis.
  function ajouterAnnuler(s, e) {
    const x = document.createElement("button");
    x.type = "button"; x.className = "navi-annuler"; x.textContent = "Annuler";
    x.setAttribute("aria-label", "Annuler : " + e.texte);
    const fini = () => { x.remove(); s.classList.add("annule"); s.append(" · annulé"); };
    x.addEventListener("click", async () => {
      x.disabled = true;
      try {
        const r = await fetch("/api/navi/faits/" + e.action + "/annuler", { method: "POST" });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
        fini();
        document.dispatchEvent(new CustomEvent("hub:agenda"));
      } catch (err) { x.disabled = false; message(err.message, "err"); }
    });
    s.append(" "); s.appendChild(x);
    if (e.annulee) fini();
  }
  function ajouterEcriture(b, e) {
    const s = document.createElement("span");
    s.className = "navi-outil navi-ecrit cliquable";
    s.setAttribute("role", "button");
    s.tabIndex = 0;
    s.textContent = "✎ " + (e.texte || e.chemin || "écrit");
    if (e.action) { ajouterAnnuler(s, e); b.querySelector(".navi-outils").appendChild(s); s.classList.remove("cliquable"); s.removeAttribute("role"); s.removeAttribute("tabindex"); return; }
    s.title = "Ouvrir la note : " + (e.chemin || "");
    if (!e.chemin) { s.classList.remove("cliquable"); s.removeAttribute("role"); s.title = "Écrit par Navi"; }
    const ouvrir = () => {
      if (!e.chemin) return;
      if (window.Hub) Hub.ouvrirSecteur("notes", "obs-card");
      if (window.HubObsidian) window.HubObsidian.ouvrir(e.chemin);
    };
    s.addEventListener("click", ouvrir);
    s.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ouvrir(); } });
    b.querySelector(".navi-outils").appendChild(s);
  }

  // 📝 Proposition : carte avec Accepter / Refuser (mêmes routes que la carte « Propositions à valider »).
  const STATUTS = { en_attente: "en attente", acceptee: "✓ acceptée", refusee: "✗ refusée", echec: "⚠ échec", expiree: "expirée" };
  function ajouterProposition(b, p, verifier) {
    const c = document.createElement("div");
    c.className = "navi-prop";
    c.innerHTML = '<div class="navi-prop-titre"></div><details class="navi-prop-detail"><summary>Détail</summary><pre></pre></details>' +
      '<div class="navi-prop-actions"><button type="button" class="inv-add navi-ok">Accepter</button>' +
      '<button type="button" class="sys-lien navi-non">Refuser</button><span class="navi-prop-statut"></span></div>';
    c.querySelector(".navi-prop-titre").textContent = "📝 " + (p.resume || "Proposition n°" + p.id);
    c.querySelector("pre").textContent = p.apercu || "";
    if (!p.apercu) c.querySelector("details").hidden = true;
    const statut = c.querySelector(".navi-prop-statut");
    const fixer = (s, detail) => {
      c.dataset.statut = s;
      statut.textContent = (STATUTS[s] || s) + (detail ? " · " + detail : "");
      c.querySelectorAll("button").forEach((x) => { x.hidden = s !== "en_attente"; x.disabled = false; });
    };
    const decider = async (action) => {
      c.querySelectorAll("button").forEach((x) => { x.disabled = true; });
      statut.textContent = action === "accepter" ? "…" : "";
      try {
        const r = await fetch("/api/propositions/" + p.id + "/" + action, { method: "POST" });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
        if (action === "refuser") fixer("refusee");
        else fixer(d.statut || "acceptee", d.ok ? "" : (d.resultat || "").slice(0, 160));
        document.dispatchEvent(new CustomEvent("hub:propositions"));
      } catch (e) {
        statut.textContent = e.message || "Échec";
        c.querySelectorAll("button").forEach((x) => { x.disabled = false; });
      }
    };
    c.querySelector(".navi-ok").addEventListener("click", () => decider("accepter"));
    c.querySelector(".navi-non").addEventListener("click", () => decider("refuser"));
    fixer("en_attente");
    b.querySelector(".navi-props").appendChild(c);
    if (verifier) {
      fetch("/api/propositions/" + p.id).then((r) => (r.ok ? r.json() : null)).then((d) => {
        if (d && d.statut) fixer(d.statut, d.statut === "echec" ? (d.resultat || "").slice(0, 160) : "");
        else if (!d) fixer("expiree");
      }).catch(() => {});
    }
  }

  // Sous la réponse : modèle · durée · jetons mesurés par Ollama (lot 22).
  // « mesure » : { jetons_prompt, jetons_reponse, contexte, consignes, caracteres } (absents avant le lot 22).
  const SEUIL_CONTEXTE = 0.85;
  function nombre(n) { return Number(n).toLocaleString("fr-FR"); }
  function metaBulle(b, duree, modele, mesure) {
    mesure = mesure || {};
    const jp = Number(mesure.jetons_prompt) || 0, jr = Number(mesure.jetons_reponse) || 0, ctx = Number(mesure.contexte) || 0;
    if (!duree && !modele && !jp) return;
    const z = b.querySelector(".navi-meta");
    const parts = [(mesure.en_ligne ? "☁ " : "") + (modele || ""), duree ? (duree / 1000).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " s" : ""];
    const detail = [];
    if (jp) {
      const total = jp + jr;
      const plein = ctx && total >= SEUIL_CONTEXTE * ctx;
      parts.push((plein ? "⚠ " : "") + nombre(total) + (ctx ? " / " + nombre(ctx) : "") + " jetons" +
        (ctx ? " (" + Math.round(total * 100 / ctx) + " %)" : ""));
      detail.push("Jetons comptés par " + (ctx ? "Ollama" : "le modèle") + " : prompt " + nombre(jp) + " (consignes, outils, conversation, résultats d'outils) + réponse " + nombre(jr) + ".");
      if (mesure.caracteres) detail.push("Envoyé par le hub : " + nombre(mesure.caracteres) + " caractères (" + (mesure.caracteres / jp).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " caractères par jeton ; au-delà de 5, Ollama a sans doute coupé le début de la conversation).");
      if (plein) detail.push("Contexte presque plein : au-delà, Ollama coupe sans prévenir le début de la conversation.");
    }
    if (mesure.cout != null && mesure.en_ligne) parts.push(mesure.cout < 0.01 ? "moins de 0,01 $" : nombre(Math.round(mesure.cout * 100) / 100) + " $");
    if (mesure.en_ligne) detail.push("☁ Réponse d'un modèle en ligne : ton message et les données lues sont partis chez le fournisseur.");
    if (mesure.consignes) detail.push("Consignes envoyées : " + mesure.consignes + ".");
    z.textContent = parts.filter(Boolean).join(" · ");
    if (detail.length) z.title = detail.join("\n");
    z.hidden = false;
  }

  function dateCourte(iso) {
    const d = new Date(iso), auj = new Date();
    if (d.toDateString() === auj.toDateString()) return d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
  }

  function boutons(occupe) {
    $("navi-envoyer").hidden = occupe;
    $("navi-stop").hidden = !occupe;
    $("navi-texte").disabled = false;
  }

  // ------------------------------------------------------------------ état et réglages
  async function chargerEtat() {
    try {
      const r = await fetch("/api/navi/etat");
      if (!r.ok) throw new Error();
      etat = await r.json();
    } catch (e) { $("navi-sub").textContent = "état inconnu"; return; }
    const sub = $("navi-sub");
    sub.className = "sub " + (etat.joignable && etat.modele_present ? "ok" : "ko");
    sub.textContent = etat.modele + (etat.joignable ? (etat.modele_present ? " · prête" : " · modèle absent") : " · injoignable");
    $("navi-url").value = etat.ollama_url;
    $("navi-modele").value = etat.modele;
    $("navi-ctx").value = etat.contexte;
    $("navi-modeles").innerHTML = (etat.modeles || []).map((n) => '<option value="' + esc(n) + '">').join("");
    let diag;
    if (etat.joignable) {
      diag = '<span class="ok">Ollama ' + esc(etat.version || "") + " joignable</span> · modèles installés : " +
        (etat.modeles.length ? esc(etat.modeles.join(", ")) : "aucun");
    } else {
      diag = '<span class="ko">' + esc(etat.erreur || "Ollama injoignable") + "</span>";
    }
    // Notes de consignes (lot 23) : règles de Navi, modifiables dans le coffre.
    const consignes = (etat.notes || []).filter((n) => n.cle);
    if (consignes.length) {
      diag += "<br>Consignes (dossier " + esc(etat.dossier_consignes || "Navi/Consignes") + ") : " +
        consignes.map((n) => esc(n.cle) + " " + esc(nombre(n.caracteres || 0)) + " car.").join(" · ") +
        " — « base » part à chaque message, les autres selon le sujet.";
    }
    $("navi-diag").innerHTML = diag;
    const alertes = [];
    if (window.HubMoteur) await window.HubMoteur.pret();
    const parAgent = window.HubMoteur && window.HubMoteur.choix() === "agent";   // lot 43 : le PC de jeu n'est plus nécessaire
    if (parAgent) {
      const m = window.HubMoteur.etat();
      sub.className = "sub " + (m.pret ? "ok" : "ko");
      sub.textContent = m.modele + (m.pret ? " · prête" : " · pas prête (page Moteur)");
    }
    else if (!etat.joignable) alertes.push(etat.erreur || "Ollama injoignable.");
    else if (!etat.modele_present) alertes.push("Le modèle « " + etat.modele + " » n'est pas installé dans Ollama (sur le PC de jeu : ollama pull " + etat.modele + ").");
    const manquantes = (etat.notes || []).filter((n) => !n.trouvee).map((n) => n.titre);
    if (manquantes.length) alertes.push("Notes de consignes absentes du coffre : " + manquantes.join(", ") + ". Navi répondra avec leur texte d'origine.");
    afficherAlerte(alertes.join(" "));
  }

  function afficherAlerte(t) { const z = $("navi-alerte"); z.textContent = t || ""; z.hidden = !t; }

  async function enregistrerReglages() {
    const corps = { ollama_url: $("navi-url").value.trim(), modele: $("navi-modele").value.trim(), contexte: Number($("navi-ctx").value) };
    try {
      const r = await fetch("/api/navi/reglages", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      message("Réglages enregistrés.", "ok");
      chargerEtat();
    } catch (e) { message(e.message || "Échec de l'enregistrement.", "err"); }
  }

  // ------------------------------------------------------------------ récap du matin
  function afficherRecap(d) {
    const r = d.reglages || {};
    $("navi-recap-actif").checked = !!r.actif;
    $("navi-recap-heure").value = r.heure || "07:45";
    $("navi-recap-commentaire").checked = !!r.commentaire;
    const x = d.dernier;
    $("navi-recap-dernier").textContent = x ? "· dernier : " + x.date + " à " + x.heure +
      (x.notifie ? " (envoyé)" : " (notification en échec : " + (x.info || "?") + ")") + (x.commentaire ? " · avec Navi" : "") : "· jamais envoyé";
  }
  async function chargerRecap(apercu) {
    try {
      const r = await fetch("/api/navi/recap" + (apercu ? "?apercu=1" : ""));
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      afficherRecap(d);
      if (apercu && d.apercu) {
        const z = $("navi-recap-texte");
        z.textContent = d.apercu.titre + "\n\n" + d.apercu.texte;
        z.hidden = false;
      }
    } catch (e) { message("Récap : " + (e.message || "lecture impossible"), "err"); }
  }
  async function enregistrerRecap() {
    const corps = { actif: $("navi-recap-actif").checked, heure: $("navi-recap-heure").value, commentaire: $("navi-recap-commentaire").checked };
    try {
      const r = await fetch("/api/navi/recap", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
      const d = await r.json();
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
      afficherRecap(d);
      message("Récap du matin : réglages enregistrés.", "ok");
    } catch (e) { message(e.message || "Échec de l'enregistrement.", "err"); }
  }
  async function envoyerRecap() {
    const b = $("navi-recap-envoyer");
    b.disabled = true;
    message("Préparation du récap… (avec le mot de Navi, compte jusqu'à quelques minutes)", "");
    try {
      const r = await fetch("/api/navi/recap/envoyer", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
      const z = $("navi-recap-texte");
      z.textContent = d.titre + "\n\n" + d.texte;
      z.hidden = false;
      message(d.ok ? "Récap envoyé sur le téléphone et écrit dans " + d.journal + "." : "Récap écrit dans " + d.journal + ", mais la notification a échoué : " + (d.info || "?"), d.ok ? "ok" : "err");
      chargerRecap(false);
    } catch (e) { message(e.message || "Envoi impossible.", "err"); }
    b.disabled = false;
  }

  // ------------------------------------------------------------------ conversations
  async function chargerListe() {
    let l = [];
    try {
      const r = await fetch("/api/navi/conversations");
      if (!r.ok) throw new Error();
      l = await r.json();
    } catch (e) { message("Impossible de charger les conversations.", "err"); return; }
    const z = $("navi-liste");
    derniereListe = l.map((c) => c.id + ":" + c.maj_le).join("|");
    if (!l.length) { z.innerHTML = '<div class="navi-vide-liste">Aucune conversation.</div>'; return; }
    z.innerHTML = l.map((c) =>
      '<button type="button" class="navi-conv' + (c.id === convId ? " actif" : "") + '" data-id="' + c.id + '">' +
        '<div class="navi-conv-titre">' + esc(c.titre) + "</div>" +
        '<div class="navi-conv-meta">' + esc(dateCourte(c.maj_le)) + " · " + c.nb_messages + " message(s)</div>" +
      "</button>").join("");
  }

  async function ouvrir(id, silencieux) {
    if (enCours) return;
    let c;
    try {
      const r = await fetch("/api/navi/conversations/" + id);
      if (!r.ok) throw new Error();
      c = await r.json();
    } catch (e) { if (!silencieux) message("Conversation introuvable.", "err"); return; }
    if (silencieux && (enCours || convId !== c.id)) return;   // l'utilisateur a changé de conversation entre-temps
    const champ = $("navi-texte"), brouillon = champ.value;
    convId = c.id;
    vueMaj = c.maj_le || null;
    fil().innerHTML = "";
    if (!c.messages.length) accueil();
    c.messages.forEach((m) => { if (m.role === "user") bulleUtilisateur(m.contenu); else bulleNavi(m); });
    descendre(true);
    champ.value = brouillon;
    $("navi-suppr").hidden = false;
    if (!silencieux) { $("navi-etat").textContent = ""; message(""); }
    document.querySelectorAll(".navi-conv").forEach((b) => b.classList.toggle("actif", Number(b.dataset.id) === convId));
  }

  function nouvelle() {
    if (enCours) return;
    convId = null;
    vueMaj = null;
    accueil();
    $("navi-suppr").hidden = true;
    $("navi-etat").textContent = "";
    document.querySelectorAll(".navi-conv.actif").forEach((b) => b.classList.remove("actif"));
    $("navi-texte").focus();
  }

  let confirmation = null;
  async function supprimer() {
    if (!convId || enCours) return;
    const b = $("navi-suppr");
    if (!confirmation) {
      b.textContent = "Confirmer la suppression ?";
      b.classList.add("confirmer");
      confirmation = setTimeout(() => { confirmation = null; b.textContent = "Supprimer cette conversation"; b.classList.remove("confirmer"); }, 4000);
      return;
    }
    clearTimeout(confirmation); confirmation = null;
    b.textContent = "Supprimer cette conversation"; b.classList.remove("confirmer");
    try {
      const r = await fetch("/api/navi/conversations/" + convId, { method: "DELETE" });
      if (!r.ok) throw new Error();
      message("Conversation mise à la corbeille (30 jours).", "ok");
      nouvelle();
      chargerListe();
    } catch (e) { message("Suppression impossible.", "err"); }
  }

  // ------------------------------------------------------------------ envoi et réponse au fil de l'eau
  async function envoyer() {
    const champ = $("navi-texte");
    const texte = champ.value.trim();
    if (!texte || enCours) return;
    if (!convId && fil().querySelector(".navi-accueil")) fil().innerHTML = "";
    bulleUtilisateur(texte);
    champ.value = "";
    const b = bulleNavi(null);
    const zone = b.querySelector(".md");
    zone.innerHTML = '<span class="navi-attente" aria-label="Navi réfléchit"><i></i><i></i><i></i></span>';
    descendre(true);
    message("");
    $("navi-etat").textContent = "Navi réfléchit…";
    enCours = new AbortController();
    boutons(true);
    let acc = "", rendu = 0, fini = false, dernierePuce = null, offerts = "";
    const rendre = () => { rendu = 0; zone.innerHTML = md(acc); descendre(); };
    try {
      const r = await fetch("/api/navi/message", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation_id: convId, texte: texte, moteur: (window.HubMoteur && window.HubMoteur.choix()) || undefined }), signal: enCours.signal,
      });
      if (!r.ok) {
        let d = {}; try { d = await r.json(); } catch (e) { /* vide */ }
        throw new Error(d.detail || ("Erreur " + r.status));
      }
      const lecteur = r.body.getReader();
      const dec = new TextDecoder();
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
          if (ev.type === "conversation") {
            const nouvelleConv = convId !== ev.id;
            convId = ev.id;
            $("navi-suppr").hidden = false;
            if (nouvelleConv) chargerListe();
          } else if (ev.type === "outil") {
            dernierePuce = ajouterOutil(b, ev.nom, ev.args);
            $("navi-etat").textContent = "Navi consulte : " + libelleOutil(ev.nom, ev.args);
          } else if (ev.type === "outils_offerts") {
            offerts = (ev.noms || []).length + "/" + ev.total + " outils";
            b.title = "Outils proposés au modèle : " + (ev.noms || []).join(", ");
          } else if (ev.type === "ecriture") {
            ajouterEcriture(b, ev);
          } else if (ev.type === "proposition") {
            ajouterProposition(b, ev, false);
            descendre();
          } else if (ev.type === "resultat") {
            if (dernierePuce) lierResultat(b, dernierePuce, ev.texte);
          } else if (ev.type === "efface") {
            acc = ev.garde || "";
            zone.innerHTML = acc ? md(acc) : '<span class="navi-attente" aria-label="Navi réfléchit"><i></i><i></i><i></i></span>';
          } else if (ev.type === "texte") {
            if (!acc) $("navi-etat").textContent = "Navi écrit…";
            acc += ev.t;
            if (!rendu) rendu = requestAnimationFrame(rendre);
          } else if (ev.type === "moteur") {
            $("navi-etat").textContent = "Navi réfléchit avec " + ev.modele + (ev.en_ligne ? " (en ligne)…" : "…");
          } else if (ev.type === "avertissement") {
            afficherAlerte(ev.message);
          } else if (ev.type === "interrompu") {
            fini = true;
            acc += "\n\n…(interrompu)";
            $("navi-etat").textContent = "Réponse arrêtée.";
          } else if (ev.type === "fin") {
            fini = true;
            metaBulle(b, ev.duree_ms, (ev.modele || "") + (offerts ? " · " + offerts : ""), ev);
          } else if (ev.type === "erreur") {
            fini = true;
            if (!acc) { b.classList.add("erreur"); zone.textContent = ev.message; }
            else message(ev.message, "err");
          }
        }
      }
      if (rendu) { cancelAnimationFrame(rendu); }
      if (acc) zone.innerHTML = md(acc);
      if (!fini && !acc) { b.classList.add("erreur"); zone.textContent = "Réponse interrompue."; }
      if ($("navi-etat").textContent !== "Réponse arrêtée.") $("navi-etat").textContent = "";
    } catch (e) {
      if (rendu) cancelAnimationFrame(rendu);
      if (e.name === "AbortError") {
        zone.innerHTML = acc ? md(acc + "\n\n…(interrompu)") : "<em>(interrompu)</em>";
        $("navi-etat").textContent = "Réponse arrêtée.";
      } else {
        b.classList.add("erreur");
        zone.textContent = e.message || "Envoi impossible.";
        $("navi-etat").textContent = "";
        if (!acc) champ.value = texte;      // rien n'est parti : on rend le texte
      }
    } finally {
      enCours = null;
      boutons(false);
      descendre();
      vueMaj = null;            // la conversation affichée est à jour : sa nouvelle date est relevée par rafraichir()
      rafraichir();
    }
  }

  // ------------------------------------------------------------------ événements
  $("navi-envoyer").addEventListener("click", envoyer);
  // Stop : le serveur coupe Ollama et garde le début de la réponse ; si le serveur
  // ne répond pas, on coupe la connexion au bout de 4 s.
  $("navi-stop").addEventListener("click", async () => {
    const ctrl = enCours;
    if (!ctrl) return;
    $("navi-etat").textContent = "Arrêt…";
    const secours = setTimeout(() => { if (enCours === ctrl) ctrl.abort(); }, 4000);
    try { await fetch("/api/navi/stop", { method: "POST" }); } catch (e) { ctrl.abort(); }
    if (enCours !== ctrl) clearTimeout(secours);
  });
  $("navi-texte").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); envoyer(); }
  });
  $("navi-nouvelle").addEventListener("click", nouvelle);
  $("navi-suppr").addEventListener("click", supprimer);
  $("navi-liste").addEventListener("click", (e) => {
    const b = e.target.closest(".navi-conv");
    if (b) ouvrir(Number(b.dataset.id));
  });
  $("navi-reglages-btn").addEventListener("click", () => {
    const z = $("navi-reglages");
    z.hidden = !z.hidden;
    $("navi-reglages-btn").setAttribute("aria-expanded", String(!z.hidden));
    if (!z.hidden) { chargerEtat(); chargerRecap(false); }
  });
  $("navi-recap-enregistrer").addEventListener("click", enregistrerRecap);
  $("navi-recap-apercu").addEventListener("click", () => chargerRecap(true));
  $("navi-recap-envoyer").addEventListener("click", envoyerRecap);
  $("navi-enregistrer").addEventListener("click", enregistrerReglages);
  document.addEventListener("hub:moteur", chargerEtat);

  // ------------------------------------------------------------------ débrief sport du soir (lot 26)
  // Réglages ajoutés ici, dans le panneau ⚙, sans toucher à index.html.
  (function debriefSport() {
    const panneau = $("navi-reglages");
    if (!panneau) return;
    const z = document.createElement("div");
    z.className = "navi-recap";
    z.innerHTML = '<div class="navi-recap-titre">🏁 Débrief sport du soir <span id="navi-debrief-dernier"></span></div>' +
      '<label class="navi-coche"><input type="checkbox" id="navi-debrief-actif"> Les jours avec séance, et le dimanche</label>' +
      '<label class="court">Heure<input class="inv-input" id="navi-debrief-heure" type="time"></label>' +
      '<button type="button" class="inv-add" id="navi-debrief-enregistrer">Enregistrer</button>' +
      '<button type="button" class="sys-lien" id="navi-debrief-apercu">Aperçu</button>' +
      '<button type="button" class="sys-lien" id="navi-debrief-envoyer">Lancer maintenant</button>' +
      '<pre class="navi-resultat navi-recap-texte" id="navi-debrief-texte" hidden></pre>';
    panneau.appendChild(z);
    const afficher = (d) => {
      const r = d.reglages || {};
      $("navi-debrief-actif").checked = !!r.actif;
      $("navi-debrief-heure").value = r.heure || "20:00";
      const x = d.dernier;
      $("navi-debrief-dernier").textContent = x ? "· dernier : " + x.date + " à " + x.heure : "· jamais envoyé";
    };
    const charger = async (apercu) => {
      try {
        const r = await fetch("/api/navi/debrief" + (apercu ? "?apercu=1" : ""));
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || "");
        afficher(d);
        if (apercu && d.apercu) { const t = $("navi-debrief-texte"); t.textContent = d.apercu.titre + "\n\n" + d.apercu.texte; t.hidden = false; }
      } catch (e) { message("Débrief : " + (e.message || "lecture impossible"), "err"); }
    };
    $("navi-debrief-enregistrer").addEventListener("click", async () => {
      try {
        const r = await fetch("/api/navi/debrief", { method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ actif: $("navi-debrief-actif").checked, heure: $("navi-debrief-heure").value }) });
        const d = await r.json();
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
        afficher(d);
        message("Débrief sport : réglages enregistrés.", "ok");
      } catch (e) { message(e.message || "Échec de l'enregistrement.", "err"); }
    });
    $("navi-debrief-apercu").addEventListener("click", () => charger(true));
    $("navi-debrief-envoyer").addEventListener("click", async () => {
      const b = $("navi-debrief-envoyer");
      b.disabled = true;
      try {
        const r = await fetch("/api/navi/debrief/envoyer", { method: "POST" });
        const d = await r.json();
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
        message("Débrief créé : " + (d.ajoutees || 0) + " séance(s) ajoutée(s) à l'agenda, " + (d.propositions || 0) + " proposition(s). Il est dans la liste des conversations.", "ok");
        await chargerListe();
        if (d.conversation) ouvrir(d.conversation);
        charger(false);
      } catch (e) { message(e.message || "Débrief impossible.", "err"); }
      b.disabled = false;
    });
    $("navi-reglages-btn").addEventListener("click", () => { if (!panneau.hidden) charger(false); });
  })();

  // ------------------------------------------------------------------ suivi du téléphone (lot 32)
  // Les conversations sont dans la base, communes au PC et au téléphone. Avant le lot 32, la page
  // ne relisait jamais la liste ni la conversation ouverte : ce qui était écrit depuis le téléphone
  // n'apparaissait qu'en rechargeant la page. Maintenant : relecture au retour sur l'onglet du
  // navigateur et toutes les 30 s quand le secteur Navi est ouvert (jamais pendant une réponse).
  async function rafraichir() {
    if (enCours) return;
    let l;
    try { const r = await fetch("/api/navi/conversations"); if (!r.ok) return; l = await r.json(); } catch (e) { return; }
    const signature = l.map((c) => c.id + ":" + c.maj_le).join("|");
    if (signature !== derniereListe) chargerListe();
    if (!convId || enCours) return;
    const c = l.find((x) => x.id === convId);
    if (!c) return;
    if (!vueMaj) vueMaj = c.maj_le;                 // conversation que l'on vient d'écrire ici
    else if (c.maj_le !== vueMaj) ouvrir(convId, true);
  }
  function secteurOuvert() {
    const s = document.querySelector('details[data-secteur="navi"]');
    return !s || s.open;
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && secteurOuvert()) rafraichir();
  });
  setInterval(() => { if (document.visibilityState === "visible" && secteurOuvert()) rafraichir(); }, 30000);

  accueil();
  Hub.auChargement("navi", function () { chargerEtat(); chargerListe(); });
})();
