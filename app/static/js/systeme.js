/* =========================================================
   MODULE RÉGLAGES & ACCÈS — propositions de l'IA (/api/propositions),
   jetons d'API (/api/jetons), corbeille (/api/corbeille), état des
   notifications (/api/notifications) et journal des actions (/api/journal-actions).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(zone, t, type) { const z = $(zone); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function dateHeure(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " " +
      d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  async function lireErreur(r) {
    try { const d = await r.json(); return d.detail || ("erreur " + r.status); } catch (e) { return "erreur " + r.status; }
  }

  // ---------------------------------------------------------------- Jetons
  async function chargerJetons() {
    let liste;
    try {
      const r = await fetch("/api/jetons");
      if (!r.ok) throw new Error(await lireErreur(r));
      liste = await r.json();
    } catch (e) { message("jt-msg", "Impossible de charger les jetons. " + e.message, "err"); return; }
    const actifs = liste.filter((j) => !j.revoque_le);
    $("jt-sub").textContent = actifs.length + (actifs.length > 1 ? " jetons actifs" : " jeton actif");
    const zone = $("jt-liste");
    if (!liste.length) {
      zone.innerHTML = '<div class="empty">Aucun jeton. Crée-en un le jour où un programme devra accéder au hub.</div>';
      return;
    }
    zone.innerHTML = '<div class="list">' + liste.map((j) => {
      const revoque = !!j.revoque_le;
      const droits = j.droits === "ecriture" ? '<span class="pill warn">écriture directe</span>'
        : j.droits === "proposition" ? '<span class="pill ok">propositions</span>'
        : j.droits === "notifications" ? '<span class="pill ok">notifications du téléphone</span>'
        : j.droits === "kiosque" ? '<span class="pill ok">écran réseau (kiosque)</span>'
        : '<span class="pill ok">lecture</span>';
      const meta = "créé le " + dateHeure(j.cree_le) + " · " +
        (j.derniere_utilisation ? "dernier usage " + dateHeure(j.derniere_utilisation) : "jamais utilisé") +
        (revoque ? " · révoqué le " + dateHeure(j.revoque_le) : "");
      return '<div class="row"' + (revoque ? ' style="opacity:.5"' : "") + "><div>" +
          '<div class="name">' + esc(j.nom) + ' <span style="color:var(--faint);font-family:var(--mono);font-size:11px">' + esc(j.prefixe) + "…</span></div>" +
          '<div class="meta">' + meta + "</div>" +
        "</div>" +
        '<div class="inv-right">' + (revoque ? '<span class="pill off">révoqué</span>' : droits +
          '<button class="icon-btn danger" data-revoquer="' + j.id + '" data-nom="' + esc(j.nom) + '" title="Révoquer">✕</button>') +
        "</div></div>";
    }).join("") + "</div>";
    zone.querySelectorAll("[data-revoquer]").forEach((b) =>
      b.addEventListener("click", () => revoquer(b.getAttribute("data-revoquer"), b.getAttribute("data-nom"))));
  }

  async function creer() {
    const nom = $("jt-nom").value.trim();
    if (!nom) { message("jt-msg", "Donne un nom au jeton.", "err"); $("jt-nom").focus(); return; }
    const droits = $("jt-droits").value;
    if (droits === "ecriture" && !confirm("Un jeton en écriture DIRECTE pourra modifier et supprimer tes données sans te demander " +
        "(les suppressions restent récupérables 30 jours dans la corbeille). Pour une IA, préfère « Propositions ». Continuer ?")) return;
    try {
      const r = await fetch("/api/jetons", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom, droits }),
      });
      if (!r.ok) throw new Error(await lireErreur(r));
      const d = await r.json();
      $("jt-valeur").textContent = d.jeton;
      $("jt-nouveau").hidden = false;
      $("jt-nom").value = "";
      message("jt-msg", "Jeton « " + d.nom + " » créé.", "ok");
      chargerJetons();
    } catch (e) { message("jt-msg", "Création refusée : " + e.message, "err"); }
  }

  async function copier() {
    const t = $("jt-valeur").textContent;
    try {
      await navigator.clipboard.writeText(t);
      message("jt-msg", "Jeton copié dans le presse-papiers.", "ok");
    } catch (e) {
      // Repli : sélection du texte pour une copie manuelle (Ctrl+C).
      const sel = window.getSelection(), plage = document.createRange();
      plage.selectNodeContents($("jt-valeur")); sel.removeAllRanges(); sel.addRange(plage);
      message("jt-msg", "Copie automatique impossible : le jeton est sélectionné, fais Ctrl+C.", "err");
    }
  }

  function masquer() {
    $("jt-valeur").textContent = "";
    $("jt-nouveau").hidden = true;
    message("jt-msg", "");
  }

  async function revoquer(id, nom) {
    if (!confirm("Révoquer le jeton « " + nom + " » ? Le programme qui l'utilise perdra l'accès (dans la minute).")) return;
    try {
      const r = await fetch("/api/jetons/" + id, { method: "DELETE" });
      if (!r.ok) throw new Error(await lireErreur(r));
      message("jt-msg", "Jeton « " + nom + " » révoqué.", "ok");
      chargerJetons();
    } catch (e) { message("jt-msg", "Révocation impossible : " + e.message, "err"); }
  }

  // ---------------------------------------------------------------- Journal
  const ACTIONS = { POST: "ajout", PUT: "remplacement", PATCH: "modification", DELETE: "suppression",
                    GET: "lecture", HEAD: "lecture", SYNC: "synchro", NOTIF: "notification" };
  // 202 = écriture d'un jeton « Propositions » mise en attente
  let plusAncien = 0;

  function pillStatut(s) {
    if (s == null) return "—";
    const cls = s < 300 ? "ok" : s < 500 ? "warn" : "danger";
    if (s === 202) return '<span class="pill warn">proposé</span>';
    const txt = s < 300 ? "OK" : s === 401 ? "refusé (401)" : s === 403 ? "interdit (403)" : s === 429 ? "bloqué (429)" : String(s);
    return '<span class="pill ' + cls + '">' + txt + "</span>";
  }

  async function chargerJournal(suite) {
    const acteur = $("ja-acteur").value;
    let url = "/api/journal-actions?limite=100" + (acteur ? "&acteur=" + encodeURIComponent(acteur) : "");
    if (suite && plusAncien) url += "&avant=" + plusAncien;
    let d;
    try {
      const r = await fetch(url);
      if (!r.ok) throw new Error(await lireErreur(r));
      d = await r.json();
    } catch (e) { message("ja-msg", "Impossible de charger le journal. " + e.message, "err"); return; }
    // Liste des acteurs connus (sans perdre la sélection en cours)
    const sel = $("ja-acteur"), garde = sel.value;
    sel.innerHTML = '<option value="">Tous les acteurs</option>' +
      d.acteurs.map((a) => '<option value="' + esc(a) + '">' + esc(a) + "</option>").join("");
    sel.value = garde;
    const html = d.lignes.map((l) =>
      "<tr><td>" + dateHeure(l.quand) + "</td><td>" + esc(l.acteur) + "</td>" +
      "<td>" + esc(l.acteur === "connexion" ? "connexion" : (ACTIONS[l.methode] || l.methode)) + "</td>" +
      '<td class="ch">' + esc(l.chemin) + "</td><td>" + pillStatut(l.statut) + "</td></tr>").join("");
    const corps = $("ja-lignes");
    if (suite) corps.insertAdjacentHTML("beforeend", html);
    else corps.innerHTML = html || '<tr><td colspan="5" style="color:var(--faint)">Aucune action enregistrée.</td></tr>';
    if (d.lignes.length) plusAncien = d.lignes[d.lignes.length - 1].id;
    $("ja-plus").hidden = d.lignes.length < 100;
    $("ja-sub").textContent = corps.querySelectorAll("tr").length + " ligne(s) affichée(s)";
  }

  // ---------------------------------------------------------------- Notifications
  async function chargerNotifications() {
    let d;
    try { d = await (await fetch("/api/notifications/etat")).json(); }
    catch (e) { $("nt-sub").textContent = "?"; return; }
    $("nt-sub").textContent = d.configure ? "activées" : "désactivées";
    $("nt-test").hidden = !d.configure;
    const tel = d.appareils || [];
    $("nt-texte").innerHTML = (tel.length
      ? "Le hub garde chaque notification 30 jours et l'envoie à l'appli. Un téléphone éteint ou sans VPN reçoit à son retour ce qu'il a manqué."
      : "Aucun téléphone relié. Dans l'appli du téléphone : bouton de réglages en haut à droite, puis « Activer les notifications ».");
    $("nt-appareils").innerHTML = tel.length ? '<div class="list">' + tel.map((a) =>
      '<div class="row"><div><div class="name">' + esc(a.nom) + '</div><div class="meta">' +
      (a.en_ligne ? "à l'écoute" : "dernière écoute " + dateHeure(a.derniere_ecoute)) + "</div></div>" +
      '<div class="inv-right"><span class="pill ' + (a.en_ligne ? 'ok">relié' : 'warn">absent') + "</span></div></div>").join("") + "</div>" : "";
    const l = d.dernieres || [];
    $("nt-histo").hidden = !l.length;
    $("nt-dernieres").innerHTML = '<div class="list">' + l.map((n) =>
      '<div class="row"><div><div class="name">' + esc(n.titre) + '</div><div class="meta">' + dateHeure(n.quand) + " · " + esc(n.sujet) + "</div></div></div>").join("") + "</div>";
  }

  async function testerNotification() {
    message("nt-msg", "Envoi…");
    try {
      const d = await (await fetch("/api/notifications/test", { method: "POST" })).json();
      chargerNotifications();
      message("nt-msg", d.ok ? "Notification envoyée : vérifie ton téléphone." : "Échec de l'envoi : " + d.info, d.ok ? "ok" : "err");
    } catch (e) { message("nt-msg", "Échec de l'envoi.", "err"); }
  }

  // ---------------------------------------------------------------- Propositions de l'IA
  const STATUTS = { acceptee: ["ok", "acceptée"], refusee: ["off", "refusée"], echec: ["danger", "échec"], expiree: ["off", "expirée"] };

  async function chargerPropositions() {
    let d;
    try {
      const r = await fetch("/api/propositions");
      if (!r.ok) throw new Error(await lireErreur(r));
      d = await r.json();
    } catch (e) { message("pr-msg", "Impossible de charger les propositions. " + e.message, "err"); return; }
    const n = d.en_attente.length;
    $("pr-sub").textContent = n ? n + " en attente" : "rien en attente";
    $("pr-attente").innerHTML = n ? d.en_attente.map((p) =>
      '<div class="pr-item">' +
        '<div class="pr-t">' + esc(p.resume) + "</div>" +
        '<div class="pr-m">' + esc(p.jeton) + " · " + dateHeure(p.cree_le) + (p.query ? " · ?" + esc(p.query) : "") + "</div>" +
        (p.apercu ? "<pre>" + esc(p.apercu) + "</pre>" : "") +
        '<div class="pr-actions">' +
          '<button class="inv-add" data-accepter="' + p.id + '" style="background:var(--frigo)">✓ Accepter</button>' +
          '<button class="inv-add" data-refuser="' + p.id + '" style="background:var(--card-hi);color:var(--txt);border:1px solid var(--line-2)">✕ Refuser</button>' +
        "</div>" +
      "</div>").join("")
      : '<div class="empty">Aucune proposition en attente.</div>';
    $("pr-attente").querySelectorAll("[data-accepter]").forEach((b) => b.addEventListener("click", () => decider(b.getAttribute("data-accepter"), true)));
    $("pr-attente").querySelectorAll("[data-refuser]").forEach((b) => b.addEventListener("click", () => decider(b.getAttribute("data-refuser"), false)));
    $("pr-histo").innerHTML = d.traitees.length ? '<div class="list" style="margin-top:8px">' + d.traitees.map((p) => {
      const st = STATUTS[p.statut] || ["off", p.statut];
      return '<div class="row"><div><div class="name">' + esc(p.resume) + "</div>" +
        '<div class="meta">' + esc(p.jeton) + " · proposé " + dateHeure(p.cree_le) + (p.decide_le ? " · traité " + dateHeure(p.decide_le) : "") +
        (p.statut === "echec" && p.resultat ? " · " + esc(p.resultat.slice(0, 120)) : "") + "</div></div>" +
        '<div class="inv-right"><span class="pill ' + st[0] + '">' + st[1] + "</span></div></div>";
    }).join("") + "</div>" : '<div class="empty" style="margin-top:8px">Aucune pour l\'instant.</div>';
  }

  async function decider(id, accepter) {
    try {
      const r = await fetch("/api/propositions/" + id + "/" + (accepter ? "accepter" : "refuser"), { method: "POST" });
      if (!r.ok) throw new Error(await lireErreur(r));
      const d = await r.json();
      if (accepter) message("pr-msg", d.ok ? "Proposition exécutée." : "Exécutée, mais en échec (" + d.resultat_statut + ") : " + (d.resultat || ""), d.ok ? "ok" : "err");
      else message("pr-msg", "Proposition refusée : rien n'a été modifié.", "ok");
    } catch (e) { message("pr-msg", "Action impossible : " + e.message, "err"); }
    chargerPropositions();
    if (window.HubAlertes) window.HubAlertes.verifier();
    if (window.HubJour) window.HubJour.rafraichir();
  }

  // ---------------------------------------------------------------- Corbeille
  async function chargerCorbeille() {
    let liste;
    try {
      const r = await fetch("/api/corbeille");
      if (!r.ok) throw new Error(await lireErreur(r));
      liste = await r.json();
    } catch (e) { message("cb-msg", "Impossible de charger la corbeille. " + e.message, "err"); return; }
    $("cb-sub").textContent = liste.length ? liste.length + " élément" + (liste.length > 1 ? "s" : "") : "vide";
    $("cb-vider").hidden = !liste.length;
    $("cb-liste").innerHTML = liste.length ? '<div class="list">' + liste.map((c) =>
      '<div class="row"><div>' +
        '<div class="name">' + esc(c.libelle) + "</div>" +
        '<div class="meta">' + esc(c.module_libelle) + " · supprimé " + dateHeure(c.supprime_le) +
          (c.acteur && c.acteur !== "moi" ? " par " + esc(c.acteur) : "") +
          (c.nb_fichiers ? " · " + c.nb_fichiers + " fichier" + (c.nb_fichiers > 1 ? "s" : "") : "") +
          " · effacé dans " + c.jours_restants + " j</div>" +
      "</div>" +
      '<div class="inv-right">' +
        '<button class="inv-add" data-restaurer="' + c.id + '" style="background:var(--frigo);padding:7px 12px;font-size:12px">↺ Restaurer</button>' +
        '<button class="icon-btn danger" data-effacer="' + c.id + '" title="Supprimer définitivement">✕</button>' +
      "</div></div>").join("") + "</div>"
      : '<div class="empty">La corbeille est vide.</div>';
    $("cb-liste").querySelectorAll("[data-restaurer]").forEach((b) => b.addEventListener("click", () => restaurer(b.getAttribute("data-restaurer"))));
    $("cb-liste").querySelectorAll("[data-effacer]").forEach((b) => b.addEventListener("click", () => effacer(b.getAttribute("data-effacer"))));
  }

  async function restaurer(id) {
    try {
      const r = await fetch("/api/corbeille/" + id + "/restaurer", { method: "POST" });
      if (!r.ok) throw new Error(await lireErreur(r));
      const d = await r.json();
      message("cb-msg", "« " + d.libelle + " » restauré. Recharge la page (Ctrl+Maj+R) pour le revoir dans son module.", "ok");
    } catch (e) { message("cb-msg", "Restauration impossible : " + e.message, "err"); }
    chargerCorbeille();
  }

  async function effacer(id) {
    if (!confirm("Supprimer définitivement cet élément (et ses fichiers) ? Impossible à annuler.")) return;
    try {
      const r = await fetch("/api/corbeille/" + id, { method: "DELETE" });
      if (!r.ok) throw new Error(await lireErreur(r));
      message("cb-msg", "Élément supprimé définitivement.", "ok");
    } catch (e) { message("cb-msg", "Suppression impossible : " + e.message, "err"); }
    chargerCorbeille();
  }

  async function vider() {
    if (!confirm("Vider la corbeille ? Tous les éléments et leurs fichiers seront effacés définitivement.")) return;
    try {
      const r = await fetch("/api/corbeille", { method: "DELETE" });
      if (!r.ok) throw new Error(await lireErreur(r));
      message("cb-msg", "Corbeille vidée.", "ok");
    } catch (e) { message("cb-msg", "Impossible de vider la corbeille : " + e.message, "err"); }
    chargerCorbeille();
  }

  // ---------------------------------------------------------------- Branchements
  $("cb-vider").addEventListener("click", vider);
  $("nt-test").addEventListener("click", testerNotification);
  $("jt-creer").addEventListener("click", creer);
  $("jt-nom").addEventListener("keydown", (e) => { if (e.key === "Enter") creer(); });
  $("jt-copier").addEventListener("click", copier);
  $("jt-masquer").addEventListener("click", masquer);
  $("ja-rafraichir").addEventListener("click", () => chargerJournal(false));
  $("ja-acteur").addEventListener("change", () => chargerJournal(false));
  $("ja-plus").addEventListener("click", () => chargerJournal(true));

  // Lot 42 : la carte des propositions est chez Navi ; relue à chaque visite de sa page.
  document.addEventListener("hub:page", (e) => { if (e.detail.page === "propositions") chargerPropositions(); });
  Hub.auChargement("systeme", function () {
    chargerJetons(); chargerCorbeille(); chargerNotifications(); chargerJournal(false);
  });
})();
