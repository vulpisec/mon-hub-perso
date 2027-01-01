/* =========================================================
   mails.js — mails triés par Navi (lots 70 et 76), partagé par le hub et le téléphone.
   window.Mails.monter(zone) → { charger }
   API : /api/navi/mails (liste, réglages, corrections, règles), /spam (domaines), /outlook (relier une boîte).
   Le hub lit les boîtes sans rien y changer : ici, on montre et on corrige le classement.
   Un mail est écrit par quelqu'un d'autre : jamais inséré comme du HTML, images et liens du message
   jamais montrés. Styles : css/mails.css, avec les boutons et filtres de css/contacts.css.
   ========================================================= */
(function () {
  "use strict";
  const API = "/api/navi/mails";
  const NOMS = { repondre: "À répondre", savoir: "À savoir", sans_interet: "Sans intérêt", spam: "Spam" };
  const SERVICES = { gmail: "Gmail", outlook: "Outlook", imap: "IMAP" };
  const VIDES = { repondre: "Personne n'attend de réponse.", savoir: "Rien à savoir.", sans_interet: "Rien ici.", spam: "Aucun mail suspect dans ta boîte de réception.",
    attente: "Tout est trié." };
  let numero = 0;

  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function bouton(texte, cls, action) { const b = el("button", cls, texte); b.type = "button"; b.addEventListener("click", () => action(b)); return b; }
  function ajouter(z, ...x) { x.forEach((e) => { if (e) z.appendChild(e); }); return z; }
  const pluriel = (n, mot) => n + " " + mot + (n > 1 ? "s" : "");
  function quand(iso) {
    const d = new Date(iso), j = new Date();
    const heure = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    if (d.toDateString() === j.toDateString()) return heure;
    j.setDate(j.getDate() - 1);
    return d.toDateString() === j.toDateString() ? "hier, " + heure : jour(iso);
  }
  const jour = (iso) => new Date(iso).toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" });

  async function api(chemin, methode, corps) {
    let r;
    try { r = await fetch(API + chemin, methode && { method: methode, headers: { "Content-Type": "application/json" }, body: corps ? JSON.stringify(corps) : undefined }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }

  function monter(zone) {
    let L = null, vue = "repondre", tour = 0, suivi = 0;
    zone.classList.add("ct", "ml");
    const haut = el("div", "ml-haut"), titre = el("h3", "ml-titre", "Mails"), etat = el("p", "ml-etat"), avis = el("div");
    const lancer = bouton("Trier maintenant", "ct-btn", demander);
    const filtres = el("div", "ct-filtres"), liste = el("div", "ml-liste"), dire = el("p", "ct-msg"), regler = el("details", "ml-reglages"), relier = el("details", "ml-reglages");
    dire.setAttribute("role", "status");
    ajouter(haut, ajouter(el("div", "ml-tete"), titre, etat), lancer);
    ajouter(zone, haut, avis, dire, filtres, liste, relier, regler);
    const message = (t, err) => { dire.textContent = t || ""; dire.className = "ct-msg" + (err ? " err" : ""); };
    const de = (v) => L.mails.filter((m) => (m.categorie || "attente") === v);

    function dessinerHaut() {
      const b = L.boites, e = L.etat, dernier = b.map((x) => x.releve_le).filter(Boolean).sort().pop();
      lancer.hidden = !b.length;
      lancer.disabled = !!e.en_cours;
      etat.textContent = !b.length ? "" : e.en_cours ? "En cours : " + (e.etape || "…")
        : (b.length > 1 ? (dernier ? "Boîtes lues : " + quand(dernier) : "Boîtes pas encore lues") : dernier ? "Boîte lue : " + quand(dernier) : "Boîte pas encore lue") +
          (L.pause ? ". Navi est en pause, rien ne se fait seul." : !L.reglages.actif ? ". Tri automatique coupé." : ". Tri par Navi à " + L.reglages.heures.join(", ") + ".");
      avis.textContent = "";
      b.filter((x) => x.erreur).forEach((x) => { const p = el("p", "ml-avis", x.adresse + " : " + x.erreur); p.setAttribute("role", "alert"); avis.appendChild(p); });
      const n = de("attente").length;
      if (n && !e.en_cours) avis.appendChild(el("p", "ml-avis doux", pluriel(n, "mail") + (n > 1 ? " attendent" : " attend") + " que Navi les lise." + (L.tout ? "" : " Il faut que ton PC de jeu soit allumé.")));
    }
    function dessinerFiltres() {
      filtres.textContent = "";
      filtres.hidden = !L.boites.length;
      const choix = ["repondre", "savoir", "sans_interet"];
      if (de("spam").length || vue === "spam") choix.push("spam");
      if (de("attente").length || vue === "attente") choix.push("attente");
      choix.map((c) => [c, (c === "attente" ? "À trier" : c === "spam" ? "Suspects" : NOMS[c]) + " " + de(c).length]).concat([["domaines", "Qui m'envoie du spam"]]).forEach(([c, nom]) => {
        const b = bouton(nom, "ct-filtre", () => { vue = c; message(""); dessiner(); });
        b.setAttribute("aria-pressed", vue === c ? "true" : "false");
        filtres.appendChild(b);
      });
    }

    // ---------------------------------------------------------------- Un mail
    async function changer(m, corps, dit) {
      try {
        await api("/" + m.id, "PATCH", corps);
        await charger();
        message(dit);
      } catch (e) { message(e.message, true); }
    }
    function unMail(m) {
      const z = el("article", "ml-mail"), tete = el("div", "ml-qui"), bas = el("div", "ml-actions");
      ajouter(tete, el("b", null, m.nom || m.adresse || "Expéditeur inconnu"), el("time", null, quand(m.recu_le)));
      ajouter(z, tete, el("div", "ml-objet", m.objet || "(sans objet)"));
      if (m.resume) z.appendChild(el("p", "ml-resume", m.resume));
      const infos = el("p", "ml-infos", m.adresse);
      if (L.boites.length > 1) infos.appendChild(document.createTextNode(" · reçu sur " + m.boite));
      z.appendChild(infos);
      if (!m.verifie) z.appendChild(el("p", "ml-doute", "Adresse non vérifiée : ce mail ne vient peut-être pas de cet expéditeur."));
      if (m.lien) { const a = el("a", "ct-btn doux ml-ouvrir", "Ouvrir dans " + SERVICES[m.service]); a.href = m.lien; a.target = "_blank"; a.rel = "noopener noreferrer"; bas.appendChild(a); }
      if (m.categorie === "repondre") bas.appendChild(bouton("C'est fait", "ct-btn doux", () => changer(m, { traite: true }, "Retiré de la liste. Rien n'a changé dans " + SERVICES[m.service] + ".")));
      const d = el("details", "ml-corriger"), corps = el("div"), id = "ml-t" + (++numero), coche = el("input"), et = el("label", null, "Toujours pour cette adresse");
      coche.type = "checkbox"; coche.id = id; et.htmlFor = id;
      const boutons = el("div", "ct-filtres");
      Object.keys(NOMS).filter((c) => c !== m.categorie).forEach((c) => boutons.appendChild(
        bouton(NOMS[c], "ct-filtre", () => changer(m, { categorie: c, toujours: coche.checked }, "Classé : " + NOMS[c].toLowerCase() + (coche.checked ? ", aussi pour les prochains." : ".")))));
      ajouter(corps, boutons, m.adresse ? ajouter(el("div", "ml-toujours"), coche, et) : null);
      ajouter(d, el("summary", null, "Reclasser"), corps);
      return ajouter(z, ajouter(bas, d));
    }

    // ---------------------------------------------------------------- Domaines
    function tableau(titreT, aide, lignes, origine) {
      const s = el("section", "ml-section");
      ajouter(s, el("h4", null, titreT), el("p", "ct-aide", aide));
      if (!lignes.length) return ajouter(s, el("p", "ct-vide", "Aucun pour le moment."));
      const t = el("table", "ml-table"), h = el("tr"), corps = el("tbody");
      ["Domaine", "Mails", "Dernier"].forEach((x) => { const c = el("th", null, x); c.scope = "col"; h.appendChild(c); });
      lignes.forEach((g) => {
        const nom = el("td");
        nom.appendChild(el("b", null, g.nom));
        const adr = g.adresses.filter((a) => a !== g.nom).join(", ");
        if (adr) nom.appendChild(el("small", null, adr));
        if (origine) {
          const o = [[g.gmail, "Gmail"], [g.outlook, "Outlook"], [g.imap, "ta messagerie"], [g.moi, "toi"], [g.navi, "Navi"]].filter((x) => x[0]).map((x) => x[1]);
          nom.appendChild(el("small", null, g.gmail || g.outlook || g.imap || g.moi ? "Classé spam par " + o.join(", ").replace(/, ([^,]+)$/, " et $1") : "Soupçon de Navi, à confirmer"));
        }
        corps.appendChild(ajouter(el("tr"), nom, el("td", null, String(g.nombre)), el("td", null, jour(g.dernier))));
      });
      return ajouter(s, ajouter(t, ajouter(el("thead"), h), corps));
    }
    async function dessinerDomaines() {
      const t = tour;
      liste.textContent = "";
      liste.appendChild(el("p", "ct-vide", "Chargement…"));
      let d;
      try { d = await api("/spam"); } catch (e) { liste.textContent = ""; liste.appendChild(el("p", "ct-vide", e.message)); return; }
      if (t !== tour || vue !== "domaines") return;
      liste.textContent = "";
      const s = tableau("Domaines qui envoient du spam", "Ta messagerie a vérifié que ces mails viennent bien d'eux. Rien n'est bloqué : c'est à toi de décider, dans ta messagerie.", d.domaines, true);
      if (d.domaines.length) s.insertBefore(bouton("Copier la liste", "ct-btn doux", copier), s.querySelector("table"));
      if (d.origine_inconnue) s.appendChild(el("p", "ct-aide", d.origine_inconnue > 1 ? d.origine_inconnue + " autres spams cachent d'où ils viennent." : "Un autre spam cache d'où il vient."));
      ajouter(liste, s,
        tableau("Domaines imités", "Le spam affichait leur nom, sans venir d'eux ou sans preuve. Ne les bloque pas : tu perdrais leurs vrais mails.", d.imites),
        tableau("Publicités et newsletters", "Ce n'est pas du spam : un lien de désabonnement suffit en général.", d.listes),
        el("p", "ct-aide", "Le comptage commence avec les 30 jours qui précèdent la première lecture, et garde un an de spam."));
      async function copier() {
        const texte = d.domaines.map((g) => g.nom + "\t" + g.nombre + "\t" + jour(g.dernier)).join("\n");
        try { await navigator.clipboard.writeText(texte); message(pluriel(d.domaines.length, "domaine") + " dans le presse-papiers."); }
        catch (e) { message("Copie refusée par le navigateur.", true); }
      }
    }

    // ---------------------------------------------------------------- Réglages
    function dessinerReglages() {
      regler.hidden = !L.boites.length;
      if (regler.firstChild) return;                // une saisie en cours n'est pas effacée par une relecture
      const n = ++numero, f = el("form", "ml-form"), r = L.reglages;
      const coche = (cle, texte) => { const c = el("input"), l = el("label", null, texte); c.type = "checkbox"; c.id = "ml-" + cle + n; l.htmlFor = c.id; c.checked = r[cle]; f.appendChild(ajouter(el("div", "ml-toujours"), c, l)); return c; };
      const actif = coche("actif", "Lire et trier tout seul"), prevenir = coche("prevenir", "Me prévenir sur le téléphone quand un mail attend une réponse");
      const h = el("input", "ct-champ"), lh = el("label", null, "Heures du tri par Navi (6 au plus, séparées par des virgules)");
      h.id = "ml-heures" + n; lh.htmlFor = h.id; h.value = r.heures.join(", "); h.autocomplete = "off";
      const ok = el("button", "ct-btn", "Enregistrer"), regles = el("div");
      ok.type = "submit";
      ajouter(f, lh, h, el("p", "ct-aide", L.tout ? "Claude lit les mails à trier. S'il ne répond pas, le tri se fait plus tard." : "PC de jeu éteint à cette heure : le tri se fait quand il revient."), ok);
      f.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const d = await api("/reglages", "PUT", { actif: actif.checked, prevenir: prevenir.checked, heures: h.value.split(/[,;\s]+/).filter(Boolean) });
          h.value = d.heures.join(", ");
          await charger();
          message("Réglages enregistrés.");
        } catch (x) { message(x.message, true); }
      });
      ajouter(regler, el("summary", null, "Réglages et adresses retenues"), f, regles);
      const lire = async () => {
        let l;
        try { l = await api("/regles"); } catch (e) { return; }
        regles.textContent = "";
        regles.appendChild(el("h4", null, "Adresses retenues"));
        if (!l.length) regles.appendChild(el("p", "ct-aide", "Aucune. Coche « Toujours pour cette adresse » en reclassant un mail."));
        l.forEach((x) => regles.appendChild(ajouter(el("div", "ml-regle"), el("span", null, x.adresse + " : " + NOMS[x.categorie].toLowerCase()),
          bouton("Oublier", "ct-lien", async () => { try { await api("/regles/" + x.id, "DELETE"); lire(); } catch (e) { message(e.message, true); } }))));
      };
      regler.addEventListener("toggle", () => { if (regler.open) lire(); });
    }

    // ---------------------------------------------------------------- Boîtes reliées (Outlook : lot 76)
    let attente = 0;
    function lien(texte, adresse, cls) { const a = el("a", cls, texte); a.href = adresse; a.target = "_blank"; a.rel = "noopener noreferrer"; return a; }
    const boitesReliees = el("div"), outlook = el("div");
    ajouter(relier, el("summary", null, "Boîtes reliées"), boitesReliees, outlook);
    relier.addEventListener("toggle", () => { if (relier.open) lireOutlook(); else clearTimeout(attente); });
    function dessinerBoites() {
      boitesReliees.textContent = "";
      L.boites.forEach((b) => {
        const ligne = ajouter(el("div", "ml-regle"), el("span", null, b.adresse + " (" + SERVICES[b.service] + ")"));
        if (b.service === "outlook") {
          let sur = false;
          ligne.appendChild(bouton("Délier", "ct-lien", async (x) => {
            if (!sur) { sur = true; x.textContent = "Délier vraiment ?"; setTimeout(() => { sur = false; x.textContent = "Délier"; }, 5000); return; }
            try { await api("/outlook/" + b.id, "DELETE"); await charger(); message(b.adresse + " n'est plus lue."); } catch (e) { message(e.message, true); }
          }));
        }
        boitesReliees.appendChild(ligne);
      });
      boitesReliees.appendChild(el("p", "ct-aide", "Une boîte IMAP (presque toutes les messageries) se relie sur le serveur, en root, avec outils/mails-autoriser.sh."));
    }
    async function lireOutlook() {
      clearTimeout(attente);
      let d;
      try { d = await api("/outlook"); } catch (e) { outlook.textContent = ""; outlook.appendChild(el("p", "ml-doute", e.message)); return; }
      dessinerOutlook(d);
    }
    async function suivreOutlook() {
      let d;
      try { d = await api("/outlook"); } catch (e) { d = null; }
      if (!relier.open || !zone.offsetParent) return;
      if (!d || d.liaison.etat === "attente") { attente = setTimeout(suivreOutlook, 4000); return; }
      dessinerOutlook(d);
      if (d.liaison.etat === "relie") { try { await api("/lancer", "POST"); } catch (e) { /* un tri est déjà en cours */ } charger(); }
    }
    function dessinerOutlook(d) {
      outlook.textContent = "";
      outlook.appendChild(el("h4", null, "Relier une boîte Outlook"));
      const l = d.liaison;
      if (l.etat === "attente") {
        const p = el("p", null, "Ouvre la page de Microsoft, tape ce code, puis connecte-toi avec la boîte à relier. Vérifie que l'accès demandé est bien la lecture de tes mails, puis accepte.");
        const code = el("p", "ml-code", l.code);
        ajouter(outlook, p, code, ajouter(el("div", "ml-actions"), lien("Ouvrir la page de Microsoft", l.page, "ct-btn ml-ouvrir"),
          bouton("Annuler", "ct-btn doux", async () => { try { await api("/outlook/annuler", "POST"); } catch (e) { message(e.message, true); } lireOutlook(); })),
          el("p", "ct-aide", "J'attends ta connexion. Le code est valable environ 15 minutes. Pour une deuxième boîte, ouvre la page dans une fenêtre privée : sinon Microsoft reprend le compte déjà connecté."));
        attente = setTimeout(suivreOutlook, 4000);
        return;
      }
      if (l.info) { const p = el("p", l.etat === "erreur" ? "ml-doute" : null, l.info); p.setAttribute("role", "status"); outlook.appendChild(p); }
      const f = el("form", "ml-form"), id = "ml-app" + (++numero), champ = el("input", "ct-champ"), e1 = el("label", null, "Identifiant de ton application Microsoft"), ok = el("button", "ct-btn", d.boites.length ? "Relier une autre boîte" : "Relier");
      champ.id = id; e1.htmlFor = id; champ.value = d.appli; champ.autocomplete = "off"; champ.spellcheck = false; champ.placeholder = "12345678-90ab-cdef-1234-567890abcdef"; ok.type = "submit";
      ajouter(f, e1, champ, el("p", "ct-aide", "« ID d'application (client) », créé une seule fois chez Microsoft : le guide du lot 76 donne les étapes. Ce n'est pas un mot de passe. Le hub ne pourra que lire tes mails."), ok);
      f.addEventListener("submit", async (e) => {
        e.preventDefault();
        ok.disabled = true;
        message("");
        try { await api("/outlook/relier", "POST", { appli: champ.value.trim() }); lireOutlook(); }
        catch (x) { ok.disabled = false; message(x.message, true); zone.scrollIntoView({ block: "start" }); }
      });
      outlook.appendChild(f);
    }

    // ---------------------------------------------------------------- Ensemble
    function dessiner() {
      dessinerHaut(); dessinerFiltres(); dessinerBoites(); dessinerReglages();
      if (!L.boites.length) {
        liste.textContent = "";
        ajouter(liste, el("p", "ct-vide", "Aucune boîte reliée. Ouvre « Boîtes reliées » juste en dessous."));
        return;
      }
      if (vue === "domaines") { dessinerDomaines(); return; }
      liste.textContent = "";
      const vus = de(vue);
      if (!vus.length) liste.appendChild(el("p", "ct-vide", VIDES[vue]));
      vus.forEach((m) => liste.appendChild(unMail(m)));
    }
    async function charger() {
      const t = ++tour;
      clearTimeout(suivi);
      try {
        const d = await api("");
        if (t !== tour) return;
        const fini = L && L.etat.en_cours && !d.etat.en_cours;
        L = d;
        dessiner();
        if (fini && d.etat.info) message(d.etat.info + ".");
        if (d.etat.en_cours) suivi = setTimeout(suivre, 4000);
      } catch (e) { if (t === tour) message(e.message, true); }
    }
    // Pendant un tri : seul le haut est relu, pour ne pas refermer ce qui est ouvert dans la liste.
    async function suivre() {
      const t = tour;
      try {
        const d = await api("");
        if (t !== tour) return;
        if (!d.etat.en_cours) { charger(); return; }
        L.etat = d.etat;
        etat.textContent = "En cours : " + (d.etat.etape || "…");
      } catch (e) { if (t !== tour) return; }
      if (zone.offsetParent) suivi = setTimeout(suivre, 4000);
    }
    async function demander() {
      lancer.disabled = true;
      message("");
      try { await api("/lancer", "POST"); } catch (e) { message(e.message, true); }
      charger();
    }
    document.addEventListener("hub:tout", () => { regler.textContent = ""; });      // lot 79 : textes à refaire à la prochaine lecture
    return { charger };
  }

  window.Mails = { monter };

  // Carte du hub complet. Sur le téléphone, m.js appelle monter().
  const carte = document.getElementById("ml-card");
  if (!carte || !window.HubNav) return;
  const m = monter(carte);
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.page === "mails") m.charger(); });
})();
