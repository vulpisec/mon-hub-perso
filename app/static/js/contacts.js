/* =========================================================
   contacts.js — contacts (lot 64), partagé par le hub et le téléphone.
   window.Contacts.monter(zone, options) → { charger, retour, ouvrir }
   window.Contacts.ouvrir(chemin) : hub complet, va à la page Contacts et ouvre cette fiche.
   Lot 65 : les fiches sont cachées de la carte Notes ; leur note s'ouvre et se corrige ici (« Accéder à la note »).
   Lot 84 : photo (contacts_photos.py), et « Ses messages » vers la conversation (options.messages(chemin) sur le téléphone).
     options.historique         : adresse de la vue sur le téléphone, la fiche prend la place de la liste et le bouton retour y ramène.
   Les champs à afficher viennent de contacts.py (« groupes ») : ici, on montre et on envoie ce qui a changé.
   Styles : css/contacts.css. Aucun texte reçu n'est inséré comme du HTML.
   ========================================================= */
(function () {
  "use strict";
  const FILTRES = [["", "Tous"], ["relancer", "À relancer"]];
  let numero = 0;

  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function bouton(texte, cls, action) { const b = el("button", cls, texte); b.type = "button"; b.addEventListener("click", () => action(b)); return b; }
  const simple = (t) => String(t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const initiales = (nom) => nom.split(/[\s-]+/).filter(Boolean).slice(0, 2).map((m) => Array.from(m)[0].toUpperCase()).join("");
  const jourFr = (iso) => { const d = new Date(iso + "T12:00:00"); return isNaN(d) ? iso : d.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" }); };
  const ilYA = (n) => n == null ? "Aucun échange noté" : "Dernier échange : " + (n <= 0 ? "aujourd'hui" : n === 1 ? "hier" : "il y a " + n + " jours");
  function numeroFr(t) {
    const m = /^\+33(\d)(\d{2})(\d{2})(\d{2})(\d{2})$/.exec(t);
    return m ? "0" + m.slice(1).join(" ") : t;
  }

  async function api(url, methode, corps) {
    let r;
    try { r = await fetch(url, methode && { method: methode, headers: { "Content-Type": "application/json" }, body: corps ? JSON.stringify(corps) : undefined }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }

  // Texte d'une note : listes, gras et liens [[…]], construits élément par élément.
  function morceaux(zone, texte) {
    texte.split(/(\*\*[^*]+\*\*|\[\[[^\]]+\]\])/).forEach((m) => {
      if (/^\*\*.+\*\*$/.test(m)) zone.appendChild(el("b", null, m.slice(2, -2)));
      else if (/^\[\[.+\]\]$/.test(m)) zone.appendChild(el("span", "ct-ref", m.slice(2, -2).split("|").pop()));
      else if (m) zone.appendChild(document.createTextNode(m));
    });
    return zone;
  }
  function rendu(texte) {
    const z = el("div", "ct-texte");
    let liste = null;
    texte.split("\n").forEach((l) => {
      const m = /^(\s*)[-*+]\s+(.*)$/.exec(l);
      if (m) {
        if (!liste) { liste = el("ul"); z.appendChild(liste); }
        const li = morceaux(el("li"), m[2]);
        if (m[1].length > 1) li.className = "sous";
        liste.appendChild(li);
        return;
      }
      liste = null;
      if (l.trim()) z.appendChild(morceaux(el("p", /^#{3,}\s/.test(l) ? "ct-inter" : null), l.replace(/^#{3,}\s+/, "")));
    });
    return z;
  }

  function monter(zone, options) {
    options = options || {};
    let L = null, F = null, filtre = "", vouloir = null, tour = 0, change = false, edition = false;
    zone.classList.add("ct");
    const gauche = el("div", "ct-gauche"), droite = el("div", "ct-droite"), dire = el("p", "ct-msg");
    const chercher = el("input", "ct-champ"), filtres = el("div", "ct-filtres"), liste = el("div", "ct-liste"), jetees = el("details", "ct-jetees");
    jetees.hidden = true;
    chercher.type = "search"; chercher.placeholder = "Chercher…"; chercher.setAttribute("aria-label", "Chercher un contact");
    chercher.autocomplete = "off";
    dire.setAttribute("role", "status");
    const haut = el("div", "ct-haut");
    haut.appendChild(chercher); haut.appendChild(bouton("Nouveau", "ct-btn", () => quitter(formNouveau)));
    [haut, filtres, liste, jetees].forEach((x) => gauche.appendChild(x));
    [gauche, dire, droite].forEach((x) => zone.appendChild(x));
    const message = (t, err) => { dire.textContent = t || ""; dire.className = "ct-msg" + (err ? " err" : ""); };
    const attention = () => matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";

    // ---------------------------------------------------------------- Liste
    const pastille = (nom, photo) => {
      const p = el("span", "ct-rond", photo ? null : initiales(nom));
      p.setAttribute("aria-hidden", "true");
      if (photo) { const i = el("img"); i.src = photo; i.alt = ""; i.loading = "lazy"; p.appendChild(i); }
      return p;
    };
    const reserve = () => el("span", "ct-type", "Travail");
    const garde = (c) => !filtre || c.a_relancer;

    function dessinerListe() {
      filtres.textContent = "";
      FILTRES.forEach(([cle, nom]) => {
        const n = L.contacts.filter((c) => !cle || c.a_relancer).length;
        const b = bouton(nom + " " + n, "ct-filtre", () => { filtre = cle; dessinerListe(); });
        b.setAttribute("aria-pressed", filtre === cle ? "true" : "false");
        filtres.appendChild(b);
      });
      const mots = simple(chercher.value).split(/\s+/).filter(Boolean);
      const chiffres = chercher.value.replace(/\D/g, "").replace(/^0/, "");
      const vus = L.contacts.filter((c) => garde(c) && (mots.every((m) => c.cherche.includes(m)) || (chiffres.length > 2 && c.cherche.replace(/[\s.]/g, "").includes(chiffres))));
      if (filtre === "relancer") vus.sort((a, b) => (b.depuis == null ? 1e6 : b.depuis) - (a.depuis == null ? 1e6 : a.depuis));
      liste.textContent = "";
      if (!vus.length) {
        liste.appendChild(el("p", "ct-vide", !L.contacts.length ? "Aucune fiche dans le dossier Contact de ton coffre. Commence par « Nouveau »."
          : mots.length ? "Personne ne correspond à cette recherche." : "Personne à relancer."));
        return;
      }
      vus.forEach((c) => {
        const b = bouton(null, "ct-ligne", () => quitter(() => ouvrir(c.chemin, true)));
        if (F && F.chemin === c.chemin) b.setAttribute("aria-current", "true");
        const t = el("span", "ct-qui");
        t.appendChild(el("b", null, c.nom));
        if (c.detail) t.appendChild(el("small", null, c.detail));
        if (c.a_relancer) t.appendChild(el("small", "ct-relance", c.depuis == null ? "À relancer, aucun échange noté" : "À relancer, " + c.depuis + " jours sans échange"));
        b.appendChild(pastille(c.nom, c.photo)); b.appendChild(t); if (c.travail) b.appendChild(reserve());
        liste.appendChild(b);
      });
    }

    // ---------------------------------------------------------------- Aller et venir
    function montrerFiche(oui, lien) {
      const avant = zone.classList.contains("ouverte");
      zone.classList.toggle("ouverte", oui);
      if (options.historique && oui && !avant) { if (!lien) history.pushState({ contact: true }, "", location.hash); window.scrollTo(0, 0); }
    }
    function fermer() {
      F = null; change = edition = false;
      zone.classList.remove("ouverte");
      droite.textContent = "";
      if (!options.historique) droite.appendChild(el("p", "ct-vide", "Choisis quelqu'un dans la liste."));
      message("");
      if (L) dessinerListe();
    }
    // Une saisie en cours n'est jamais perdue sans le dire.
    function quitter(suite) {
      if (!change) { suite(); return; }
      let z = droite.querySelector(".ct-garde");
      if (!z) {
        z = el("div", "ct-garde");
        z.setAttribute("role", "alert");
        z.appendChild(el("b", null, "Tes modifications ne sont pas enregistrées."));
        droite.prepend(z);
      }
      z.querySelectorAll("button").forEach((b) => b.remove());
      z.appendChild(bouton("Continuer à écrire", "ct-btn doux", () => z.remove()));
      z.appendChild(bouton("Les abandonner", "ct-lien danger", () => { change = false; suite(); }));
      z.scrollIntoView({ block: "center", behavior: attention() });
      z.querySelector("button").focus({ preventScroll: true });
    }
    // Téléphone : vrai si une fiche était ouverte (la liste revient à sa place).
    function retour() {
      if (!zone.classList.contains("ouverte")) return false;
      quitter(reculer);
      return true;
    }
    // Venu d'une conversation, la fiche n'a pas toujours sa propre étape de retour : elle se ferme alors directement.
    function reculer() { if (options.historique && history.state && history.state.contact) history.back(); else fermer(); }
    if (options.historique) window.addEventListener("popstate", () => {
      if (location.hash !== options.historique || !zone.classList.contains("ouverte") || (history.state && history.state.contact)) return;
      if (change && zone.offsetParent) { history.pushState({ contact: true }, "", location.hash); quitter(reculer); return; }
      fermer();
    });

    async function charger() {
      const t = ++tour;
      try {
        const d = await api("/api/contacts");
        if (t !== tour) return;
        L = d;
        dessinerListe();
        dessinerJetees();
        if (!droite.firstChild) fermer();
        if (vouloir) { const c = vouloir; vouloir = null; await ouvrir(c, true, true); return; }
        if (F && !edition) await ouvrir(F.chemin, false);
      } catch (e) {
        if (t !== tour) return;
        if (L) { message(e.message, true); return; }
        liste.textContent = "";
        liste.appendChild(el("p", "ct-vide", "Contacts illisibles : " + e.message));
        liste.appendChild(bouton("Réessayer", "ct-btn doux", charger));
      }
    }
    const ouvrirFiche = (chemin) => quitter(() => { vouloir = chemin; edition = false; charger(); });
    async function relireListe() { try { L = await api("/api/contacts"); dessinerListe(); dessinerJetees(); } catch (e) { /* la fiche, elle, est à jour */ } }
    async function ouvrir(chemin, geste, lien) {
      const t = ++tour;
      if (geste) message("");
      try {
        const d = await api("/api/contacts/fiche?chemin=" + encodeURIComponent(chemin));
        if (t !== tour) return;
        F = d;
        dessinerFiche(); dessinerListe();
        if (geste) { montrerFiche(true, lien); droite.querySelector("h4").focus({ preventScroll: true }); if (!options.historique && droite.getBoundingClientRect().top < 0) zone.scrollIntoView(); }
      } catch (e) { if (t === tour) { message(e.message, true); if (geste) return; fermer(); message(e.message, true); } }
    }
    // Un envoi à la fois ; l'erreur s'affiche près du bouton, la saisie reste.
    async function envoyer(b, z, travail, apres) {
      if (b.disabled) return;
      b.disabled = true; z.textContent = "";
      try { const d = await travail(); tour++; apres(d); relireListe(); }
      catch (e) { z.textContent = e.message; b.disabled = false; }
    }

    // ---------------------------------------------------------------- Fiche
    const texteDe = (v) => Array.isArray(v) ? v.join(", ") : v;
    function valeur(c, v) {
      const lien = (href, texte, dehors) => { const a = el("a", null, texte); a.href = href; if (dehors) { a.target = "_blank"; a.rel = "noopener noreferrer"; } return a; };
      if (c.genre === "telephone") return /^\+\d+$/.test(v) ? lien("tel:" + v, numeroFr(v)) : el("span", null, v);
      if (c.genre === "email") return lien("mailto:" + encodeURIComponent(v).replace("%40", "@"), v);
      if (c.genre === "instagram") return /^[a-z0-9._]+$/.test(v) ? lien("https://www.instagram.com/" + v + "/", "@" + v, true) : el("span", null, v);
      if (c.genre === "date") return el("span", null, jourFr(v));
      if (c.cle === "relance_jours") return el("span", null, v + " jours");
      return el("span", null, texteDe(v));
    }
    function entete(sous) {
      const h = el("div", "ct-tete"), t = el("div", "ct-nom"), n = el("h4", null, sous || F.nom);
      n.tabIndex = -1;
      h.appendChild(bouton("‹ Tous les contacts", "ct-lien ct-liste-retour", retour));
      if (!sous) h.appendChild(pastille(F.nom, F.photo));
      t.appendChild(n);
      if (!sous && F.champs.relation) t.appendChild(el("span", "ct-lien-moi", F.champs.relation));
      h.appendChild(t);
      return h;
    }

    function dessinerFiche() {
      change = edition = false;
      droite.textContent = "";
      const h = entete();
      if (F.conversation) h.appendChild(bouton("Ses messages", "ct-btn", () => (options.messages ? options.messages(F.chemin) : window.Messages.ouvrir(F.chemin))));
      h.appendChild(bouton("Accéder à la note", "ct-btn doux", () => voirNote()));
      h.appendChild(bouton("Modifier", "ct-btn doux", dessinerForm));
      droite.appendChild(h);
      droite.appendChild(photo());
      const lien = el("p", "ct-dernier" + (F.a_relancer ? " ct-relance" : ""), ilYA(F.depuis));
      if (F.a_relancer) lien.appendChild(document.createTextNode(". À relancer (tous les " + F.champs.relance_jours + " jours)"));
      droite.appendChild(lien);
      if (F.travail) droite.appendChild(el("p", "ct-aide", "Fiche réservée au travail : Navi ne s'en sert pas pour un message personnel."));
      F.appareils.forEach((a) => droite.appendChild(el("p", "ct-aide", "Appareil : " + a.nom + (a.present ? ", chez toi en ce moment" : ""))));

      const infos = el("div", "ct-infos"), deja = new Set(["prenom", "nom", "relation", "dernier_contact"]);
      const groupe = (nom, champs) => {
        const l = champs.filter((c) => F.champs[c.cle] && !deja.has(c.cle));
        if (!l.length) return;
        const s = el("section", "ct-groupe"), d = el("dl");
        s.appendChild(el("h5", null, nom));
        l.forEach((c) => { deja.add(c.cle); const r = el("div"); r.appendChild(el("dt", null, c.nom)); const v = el("dd"); v.appendChild(valeur(c, F.champs[c.cle])); r.appendChild(v); d.appendChild(r); });
        s.appendChild(d); infos.appendChild(s);
      };
      L.groupes.forEach((g) => groupe(g.nom, g.champs));
      groupe("Autres informations", L.anciens);      // champs des anciens modèles : gardés, donc montrés
      if (infos.firstChild) droite.appendChild(infos);
      else droite.appendChild(el("p", "ct-vide", "Fiche encore vide : « Modifier » pour ajouter son numéro, son mail ou son Instagram."));

      F.parties.filter((p) => p.vue).forEach((p) => {
        const s = el("section", "ct-partie");
        s.appendChild(el("h5", null, p.titre)); s.appendChild(rendu(p.vue));
        droite.appendChild(s);
      });
      droite.appendChild(echanges());
      const bas = el("div", "ct-bas");
      bas.appendChild(el("span", "ct-aide" + (F.coupee ? " ct-relance" : ""), F.coupee ? "Fiche trop longue : Navi n'en lit que les " + F.jetons + " premiers jetons environ."
        : "Navi lit environ " + F.jetons + " jetons de cette fiche."));
      bas.appendChild(bouton("Supprimer la fiche", "ct-lien danger", supprimer));
      droite.appendChild(bas);
    }

    // Photo : le choix du fichier s'ouvre tout de suite ; le téléphone propose l'appareil photo ou la galerie.
    function photo() {
      const z = el("div", "ct-photo"), champ = el("input"), err = el("p", "ct-msg err"), chemin = F.chemin;
      err.setAttribute("role", "alert");
      champ.type = "file"; champ.accept = "image/*"; champ.hidden = true;
      const b = bouton(F.photo ? "Changer la photo" : "Ajouter une photo", "ct-lien", () => champ.click());
      const envoi = async () => {
        const corps = new FormData(); corps.append("fichier", champ.files[0]);
        let r;
        try { r = await fetch("/api/contacts/photo?chemin=" + encodeURIComponent(chemin), { method: "POST", body: corps }); }
        catch (e) { throw new Error("Envoi interrompu. Vérifie le VPN, puis recommence."); }
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
        return d;
      };
      const fini = (dit) => (d) => { relireListe(); if (F && F.chemin === chemin && !edition) { F = d; dessinerFiche(); message(dit); } };
      champ.addEventListener("change", () => { if (champ.files[0]) quitter(() => envoyer(b, err, envoi, fini("Photo enregistrée."))); });
      [champ, b].forEach((x) => z.appendChild(x));
      if (F.photo) z.appendChild(bouton("Retirer", "ct-lien", (x) => envoyer(x, err, () => api("/api/contacts/photo?chemin=" + encodeURIComponent(chemin), "DELETE"), fini("Photo retirée. Elle reste 30 jours dans la corbeille."))));
      z.appendChild(err);
      return z;
    }

    function echanges() {
      const s = el("section", "ct-partie"), f = el("form", "ct-echange"), err = el("p", "ct-msg err");
      err.setAttribute("role", "alert");
      s.appendChild(el("h5", null, "Échanges"));
      const date = el("input", "ct-champ"), canal = el("select", "ct-champ"), sujets = el("input", "ct-champ"), b = el("button", "ct-btn", "Noter");
      date.type = "date"; date.value = date.max = L.aujourd_hui; date.setAttribute("aria-label", "Date de l'échange");
      canal.setAttribute("aria-label", "Par quel moyen");
      L.canaux.forEach((c) => canal.add(new Option(c, c)));
      canal.value = F.champs.canal && L.canaux.includes(F.champs.canal) ? F.champs.canal : L.canaux[0];
      sujets.maxLength = 400; sujets.placeholder = "On a parlé de…"; sujets.setAttribute("aria-label", "De quoi vous avez parlé");
      sujets.addEventListener("input", () => { change = !!sujets.value.trim(); });
      b.type = "submit";
      [sujets, date, canal, b].forEach((x) => f.appendChild(x));
      f.addEventListener("submit", (e) => {
        e.preventDefault();
        envoyer(b, err, () => api("/api/contacts/echange", "POST", { chemin: F.chemin, date: date.value, canal: canal.value, sujets: sujets.value }),
          (d) => { F = d; dessinerFiche(); message("Échange noté."); });
      });
      s.appendChild(f); s.appendChild(err);
      const ajouter = (l, z) => l.forEach((x) => {
        const li = el("li");
        li.appendChild(el("small", null, [x.date && jourFr(x.date), x.canal].filter(Boolean).join(" · ")));
        li.appendChild(morceaux(el("span"), x.sujets));
        z.appendChild(li);
      });
      if (!F.echanges.length) { s.appendChild(el("p", "ct-aide", "Rien de noté. Tu peux aussi le dire à Navi : « j'ai vu " + (F.champs.prenom || F.nom) + " hier, on a parlé de… »")); return s; }
      const l = el("ul", "ct-fil");
      ajouter(F.echanges.slice(0, 5), l);
      s.appendChild(l);
      if (F.echanges.length > 5) s.appendChild(bouton("Voir les " + (F.echanges.length - 5) + " plus anciens", "ct-lien", (x) => { ajouter(F.echanges.slice(5), l); x.remove(); }));
      return s;
    }

    function supprimer(b) {
      const z = el("div", "ct-garde"), err = el("p", "ct-msg err");
      z.appendChild(el("b", null, "Mettre la note de " + F.nom + " à la corbeille du coffre ? Tu pourras la restaurer d'ici, sous la liste des contacts."));
      z.appendChild(bouton("Mettre à la corbeille", "ct-btn danger", (x) => envoyer(x, err, () => api("/api/obsidian/note?chemin=" + encodeURIComponent(F.chemin), "DELETE"), () => {
        const nom = F.nom;
        reculer();
        setTimeout(() => message("Fiche de " + nom + " mise à la corbeille."), options.historique ? 80 : 0);
      })));
      z.appendChild(bouton("Annuler", "ct-lien", () => { z.replaceWith(b.parentNode || b); dessinerFiche(); }));
      z.appendChild(err);
      b.parentNode.replaceWith(z);
      z.querySelector("button").focus();
    }

    // ---------------------------------------------------------------- La note elle-même (lot 65)
    const quand = (iso) => new Date(iso).toLocaleString("fr-FR", { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" });
    async function voirNote(dit) {
      const t = ++tour;
      let n;
      message("");
      try { n = await api("/api/obsidian/note?chemin=" + encodeURIComponent(F.chemin)); }
      catch (e) { if (t === tour) message(e.message, true); return; }
      if (t !== tour) return;
      edition = true; change = false;                 // la liste peut se relire sans refermer la note
      droite.textContent = "";
      const h = entete("Note de " + F.nom), l = el("label", "ct-note"), zone_ = el("textarea", "ct-champ"), err = el("p", "ct-msg err");
      err.setAttribute("role", "alert");
      droite.appendChild(h);
      droite.appendChild(el("p", "ct-aide", "Cachée de tes notes et de leur téléchargement."));
      l.appendChild(el("span", null, "Texte de la note"));
      zone_.value = n.contenu; zone_.spellcheck = false;
      zone_.rows = Math.min(28, Math.max(12, n.contenu.split("\n").length + 1));
      const depart = zone_.value;
      zone_.addEventListener("input", () => { change = zone_.value !== depart; });
      l.appendChild(zone_); droite.appendChild(l);
      const bas = el("div", "ct-actions");
      bas.appendChild(bouton("Enregistrer", "ct-btn", (b) => {
        if (!/^---[ \t]*\n(?:(?!---).*\n)*?type:[ \t]*["']?contact["']?[ \t]*\n/.test(zone_.value)) {
          err.textContent = "Garde les lignes du haut entre les --- et « type: contact » : sans elles, ce n'est plus une fiche de contact."; return;
        }
        envoyer(b, err, () => api("/api/obsidian/note", "PUT", { chemin: F.chemin, contenu: zone_.value, mtime: n.mtime }), () => { change = false; voirNote("Note enregistrée."); });
      }));
      bas.appendChild(bouton("Revenir à la fiche", "ct-lien", () => quitter(() => { edition = false; ouvrir(F.chemin, false); })));
      bas.appendChild(err); droite.appendChild(bas);
      if (n.nb_versions) droite.appendChild(bouton("Versions précédentes (" + n.nb_versions + ")", "ct-lien", versions));
      if (dit) message(dit);
      droite.querySelector("h4").focus({ preventScroll: true });
      if (options.historique) window.scrollTo(0, 0);
    }
    async function versions(b) {
      const s = el("section", "ct-partie"), err = el("p", "ct-msg err");
      b.disabled = true;
      let l;
      try { l = await api("/api/obsidian/versions?chemin=" + encodeURIComponent(F.chemin)); }
      catch (e) { b.disabled = false; message(e.message, true); return; }
      s.appendChild(el("h5", null, "Versions précédentes")); s.appendChild(err);
      l.forEach((v) => {
        const d = el("details", "ct-version");
        d.appendChild(el("summary", null, quand(v.enregistre_le)));
        d.appendChild(el("pre", null, v.contenu));
        d.appendChild(bouton("Remettre cette version", "ct-btn doux", (x) => quitter(() =>
          envoyer(x, err, () => api("/api/obsidian/versions/" + v.id + "/restaurer", "POST"), () => voirNote("Version remise. Celle d'avant reste dans la liste.")))));
        s.appendChild(d);
      });
      b.replaceWith(s);
    }

    // Fiches supprimées : elles ne sont plus dans la corbeille de la carte Notes.
    async function dessinerJetees() {
      let l;
      try { l = await api("/api/obsidian/corbeille?contacts=1"); } catch (e) { return; }
      const ouverte = jetees.open;
      jetees.textContent = "";
      jetees.hidden = !l.length;
      if (!l.length) { jetees.open = false; return; }
      const err = el("p", "ct-msg err");
      jetees.appendChild(el("summary", null, "Fiches supprimées (" + l.length + ")"));
      l.forEach((f) => {
        const r = el("div", "ct-jetee"), nom = f.chemin.split("/").pop().replace(/\.md$/i, "");
        r.appendChild(el("span", null, nom));
        r.appendChild(bouton("Restaurer", "ct-lien", (x) => envoyer(x, err, () => api("/api/obsidian/corbeille/restaurer", "POST", { chemin: f.chemin }), () => message("Fiche de " + nom + " restaurée."))));
        jetees.appendChild(r);
      });
      const vider = bouton("Tout effacer définitivement", "ct-lien danger", (x) => {
        const sur = el("div", "ct-garde");
        sur.appendChild(el("b", null, "Effacer pour de bon " + (l.length > 1 ? "ces " + l.length + " fiches" : "cette fiche") + " ?"));
        sur.appendChild(bouton("Effacer", "ct-btn danger", (y) => envoyer(y, err, () => api("/api/obsidian/corbeille?contacts=1", "DELETE"), () => message("Fiches supprimées effacées."))));
        sur.appendChild(bouton("Annuler", "ct-lien", () => sur.replaceWith(vider)));
        x.replaceWith(sur);
      });
      jetees.appendChild(vider); jetees.appendChild(err);
      jetees.open = ouverte;
    }

    // ---------------------------------------------------------------- Formulaires
    function caseTravail(coche) {
      const l = el("label", "ct-case"), c = el("input"), t = el("span");
      c.type = "checkbox"; c.checked = coche;
      t.appendChild(el("b", null, "Réservée au travail"));
      t.appendChild(el("small", null, "Pour un client par exemple : Navi n'utilise pas cette fiche dans un message personnel."));
      l.appendChild(c); l.appendChild(t);
      l.coche = () => c.checked;
      return l;
    }
    function champ(c, v, saisies) {
      const l = el("label"), id = "ct-a" + (++numero);
      l.appendChild(el("span", null, c.nom));
      let e;
      if (c.genre === "choix") {
        e = el("select", "ct-champ");
        e.add(new Option("Non précisé", ""));
        c.choix.concat(v && !c.choix.includes(v) ? [v] : []).forEach((x) => e.add(new Option(x, x)));
      } else {
        e = el("input", "ct-champ");
        e.type = { telephone: "tel", email: "email", nombre: "number", date: "date" }[c.genre] || "text";
        if (c.genre === "nombre") e.min = 1;
        if (c.genre === "instagram") { e.autocapitalize = "none"; e.spellcheck = false; }
        e.autocomplete = "off";
      }
      e.setAttribute("aria-label", c.nom);
      e.value = c.genre === "telephone" ? numeroFr(v || "") : texteDe(v || "");
      const depart = e.value;
      l.appendChild(e);
      if (c.aide) { const a = el("small", null, c.aide); a.id = id; e.setAttribute("aria-describedby", id); l.appendChild(a); }
      saisies[c.cle] = { e, depart };
      return l;
    }
    function partie(p, textes) {
      const l = el("label", "ct-large"), t = el("textarea", "ct-champ");
      l.appendChild(el("span", null, p.titre));
      t.value = p.texte || ""; t.maxLength = 20000; t.rows = Math.min(12, Math.max(3, (p.texte || "").split("\n").length + 1));
      if (p.aide) t.placeholder = p.aide;
      l.appendChild(t);
      textes.push({ e: t, depart: t.value, p });
      return l;
    }

    function dessinerForm() {
      edition = true; change = false; message("");
      droite.textContent = "";
      droite.appendChild(entete("Modifier " + F.nom));
      const f = el("form", "ct-form"), saisies = {}, textes = [], err = el("p", "ct-msg err");
      err.setAttribute("role", "alert");
      f.noValidate = true;                        // les phrases d'erreur viennent du hub, en français
      const groupe = (nom, champs) => {
        if (!champs.length) return;
        const z = el("fieldset", "ct-champs");
        z.appendChild(el("legend", null, nom));
        champs.forEach((x) => z.appendChild(champ(x, F.champs[x.cle], saisies)));
        f.appendChild(z);
      };
      L.groupes.forEach((g) => groupe(g.nom, g.champs));
      groupe("Autres informations", L.anciens.filter((x) => F.champs[x.cle]));
      const z = el("fieldset", "ct-champs"), travail = caseTravail(F.travail);
      z.appendChild(el("legend", null, "Pour écrire comme toi"));
      F.parties.concat(F.manquantes).forEach((p) => z.appendChild(partie(p, textes)));
      z.appendChild(el("small", "ct-large ct-aide", "Reste court : Navi lit la fiche à chaque fois qu'elle parle de cette personne."));
      f.appendChild(z); f.appendChild(travail);
      const bas = el("div", "ct-actions"), b = el("button", "ct-btn", "Enregistrer");
      b.type = "submit";
      bas.appendChild(b); bas.appendChild(bouton("Annuler", "ct-lien", () => { change = false; dessinerFiche(); })); bas.appendChild(err);
      f.appendChild(bas);
      f.addEventListener("input", () => { change = true; });
      f.addEventListener("submit", (e) => {
        e.preventDefault();
        const corps = { chemin: F.chemin, mtime: F.mtime, champs: {}, parties: [] };
        if (travail.coche() !== F.travail) corps.champs.reserve_travail = travail.coche() ? "oui" : "non";
        Object.keys(saisies).forEach((k) => { const s = saisies[k]; if (s.e.value.trim() !== s.depart) corps.champs[k] = s.e.value; });
        textes.forEach((t) => { if (t.e.value !== t.depart) corps.parties.push(t.p.i != null ? { i: t.p.i, texte: t.e.value } : { titre: t.p.titre, texte: t.e.value }); });
        envoyer(b, err, () => api("/api/contacts/fiche", "PUT", corps), (d) => {
          F = d; dessinerFiche();
          message(d.avertissements.length ? "Enregistré. Attention, " + d.avertissements.join(" ") : "Enregistré.");
          zone.scrollIntoView({ block: "start", behavior: attention() });
        });
      });
      droite.appendChild(f);
      droite.querySelector("h4").focus({ preventScroll: true });
      if (options.historique) window.scrollTo(0, 0);
    }

    function formNouveau() {
      if (!L) return;
      F = null; edition = true; change = false; message("");
      dessinerListe();
      droite.textContent = "";
      droite.appendChild(entete("Nouveau contact"));
      const f = el("form", "ct-form"), z = el("fieldset", "ct-champs"), saisies = {}, err = el("p", "ct-msg err");
      err.setAttribute("role", "alert");
      f.noValidate = true;
      const qui = L.groupes.find((g) => g.cle === "qui").champs;
      ["prenom", "nom", "relation"].forEach((k) => z.appendChild(champ(qui.find((x) => x.cle === k), "", saisies)));
      f.appendChild(z);
      const bas = el("div", "ct-actions"), b = el("button", "ct-btn", "Créer la fiche");
      b.type = "submit";
      bas.appendChild(b);
      bas.appendChild(bouton("Annuler", "ct-lien", () => { change = false; reculer(); }));
      bas.appendChild(err); f.appendChild(bas);
      f.addEventListener("input", () => { change = true; });
      f.addEventListener("submit", (e) => {
        e.preventDefault();
        const v = (k) => saisies[k].e.value;
        envoyer(b, err, () => api("/api/contacts", "POST", { prenom: v("prenom"), nom: v("nom"), relation: v("relation") }),
          (d) => { F = d; dessinerForm(); message("Fiche créée. Complète-la, ou reviens-y plus tard."); });
      });
      droite.appendChild(f);
      montrerFiche(true);
      f.querySelector("input").focus();
    }

    let attente = null;
    chercher.addEventListener("input", () => { clearTimeout(attente); attente = setTimeout(() => { if (L) dessinerListe(); }, 120); });
    liste.appendChild(el("p", "ct-vide", "Chargement…"));
    return { charger, retour, ouvrir: ouvrirFiche };
  }

  window.Contacts = { monter };

  // Carte du hub complet. Sur le téléphone, m.js appelle monter().
  const carte = document.getElementById("ct-card");
  if (!carte || !window.HubNav) return;
  const m = monter(carte);
  window.Contacts.ouvrir = (chemin) => { window.HubNav.aller("contacts", "fiches"); m.ouvrir(chemin); };
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "contacts") m.charger(); });
})();
