/* =========================================================
   messages.js — réponses préparées par Navi (lot 74), partagé par le hub et le téléphone.
   window.Messages.monter(zone, options) → { charger, retour, ouvrir }
   window.Messages.ouvrir(chemin) : hub complet, va à la page Messages et ouvre la conversation de cette fiche.
     options.historique : adresse de la vue sur le téléphone ; la conversation prend la place de la liste et le bouton retour y ramène.
     options.fiche(chemin) : ouvre la fiche de la personne.
   Lot 84 : dans Contacts. À gauche qui a écrit, à droite la conversation ; le reste est derrière « Réglages ».
   API : /api/navi/messages. Rien ne part sans « Envoyer » : le hub garde le texte exact qui est dans la case,
   et le refuse si un message est arrivé entre-temps (« dernier » = dernier message affiché).
   « À noter » (lot 77) : ce que Navi a lu sur une personne, ajouté à sa fiche seulement après « Noter ».
   Un message est écrit par quelqu'un d'autre : toujours du texte, jamais du HTML, jamais de lien cliquable.
   Styles : css/messages.css, avec ceux de css/mails.css et css/contacts.css.
   ========================================================= */
(function () {
  "use strict";
  const API = "/api/navi/messages", RELIRE_MS = 6000, VUS = 6, TITRE_FICHIER = "Ajouter un fichier : carnet d'adresses, anciens messages";
  let numero = 0;

  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function bouton(texte, cls, action) { const b = el("button", cls, texte); b.type = "button"; b.addEventListener("click", () => action(b)); return b; }
  function ajouter(z, ...x) { x.forEach((e) => { if (e) z.appendChild(e); }); return z; }
  const de = (nom) => (/^[aeiouyàâéèêëîïôûh]/i.test(nom) ? "d'" : "de ") + nom;
  function quand(iso) {
    const d = new Date(iso), j = new Date();
    const heure = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    if (d.toDateString() === j.toDateString()) return heure;
    j.setDate(j.getDate() - 1);
    return (d.toDateString() === j.toDateString() ? "hier" : d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" })) + ", " + heure;
  }
  async function api(chemin, methode, corps) {
    let r;
    try { r = await fetch(API + chemin, methode && { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps || {}) }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }

  function rond(nom, photo) {
    const p = el("span", "ct-rond", photo ? null : (nom.split(/[\s-]+/).filter(Boolean).slice(0, 2).map((m) => Array.from(m)[0].toUpperCase()).join("") || "?"));
    p.setAttribute("aria-hidden", "true");
    if (photo) { const i = el("img"); i.src = photo; i.alt = ""; p.appendChild(i); }
    return p;
  }

  function monter(zone, options) {
    options = options || {};
    let L = null, brut = "", tour = 0, suivi = 0, occupe = false;
    const P_ = "/api/navi/messages/photo/";
    const ecrits = {}, pistes = {};                                     // texte corrigé et pas encore envoyé, par message : une relecture ne l'efface pas
    const notes = {};                                      // proposition corrigée et pas encore notée, par numéro
    const ouverts = {};                                    // conversations dépliées
    let voie = {}, quitte = null;                          // messagerie choisie, par personne
    let ouverte = null, coulisses = false, vouloir = null;   // « f12 » : conversation, « nContact/… » : personne à compléter sans conversation
    zone.classList.add("ct", "ml", "ms");
    const haut = el("div", "ms-haut"), etat = el("p", "ms-resume"), avis = el("div", "ms-avis"), dire = el("p", "ct-msg"), gauche = el("div", "ct-gauche"), liste = el("div", "ct-droite"), arriere = el("div", "ms-arriere"), reception = el("details", "ml-reglages"), anciens = el("details", "ml-reglages"), gens = el("details", "ml-reglages"), regler = el("details", "ml-reglages");
    anciens.addEventListener("toggle", () => { if (anciens.open) { dessinerAnciens(); chargerAnciens(); } });
    anciens.appendChild(el("summary", null, TITRE_FICHIER));
    gens.addEventListener("toggle", () => { if (gens.open && !P) { dessinerPersonnes(); chargerPersonnes(); } });
    gens.appendChild(el("summary", null, "Pour qui Navi prépare mes réponses"));
    dire.setAttribute("role", "status");
    const engrenage = bouton("Réglages", "ct-btn doux", () => { coulisses = !coulisses; if (coulisses) { montrer(null); regler.open = true; } disposer(); if (coulisses) arriere.querySelector("h4").focus({ preventScroll: true }); });
    ajouter(haut, etat, engrenage);
    const titreR = el("h4", null, "Réglages des messages"); titreR.tabIndex = -1;
    ajouter(arriere, titreR, regler, gens, anciens, reception);
    ajouter(zone, haut, avis, dire, gauche, liste, arriere);
    function disposer() {
      zone.classList.toggle("coulisses", coulisses);
      arriere.hidden = !coulisses; gauche.hidden = liste.hidden = coulisses;
      engrenage.textContent = coulisses ? "Revenir aux messages" : "Réglages";
    }
    // Téléphone : la conversation prend la place de la liste, et le bouton retour y ramène (ou ramène à la fiche d'où elle a été ouverte).
    function montrer(cle, lien) {
      const avant = zone.classList.contains("ouverte");
      ouverte = cle;
      zone.classList.toggle("ouverte", !!cle);
      if (cle !== quitte) { voie = {}; quitte = cle; }        // une autre personne : on rouvre là où quelque chose attend
      if (options.historique && cle && !avant) { if (!lien) history.pushState({ message: true }, "", location.hash); window.scrollTo(0, 0); }
    }
    function choisir(cle) {
      coulisses = false; disposer(); message(""); montrer(cle); dessiner();
      const t = liste.querySelector("h4"); if (t) t.focus({ preventScroll: true });
      if (!options.historique && liste.getBoundingClientRect().top < 0) zone.scrollIntoView();
    }
    function retour() {
      if (coulisses) { coulisses = false; disposer(); return true; }
      if (!zone.classList.contains("ouverte")) return false;
      if (options.historique && history.state && history.state.message) history.back(); else { montrer(null); dessiner(); }
      return true;
    }
    if (options.historique) window.addEventListener("popstate", () => {
      if (location.hash !== options.historique || !zone.classList.contains("ouverte") || (history.state && history.state.message)) return;
      montrer(null); if (L) dessiner();
    });
    const voirFiche = (chemin) => (options.fiche ? options.fiche(chemin) : window.Contacts.ouvrir(chemin));
    const message = (t, err) => { dire.textContent = t || ""; dire.className = "ct-msg" + (err ? " err" : ""); };

    async function agir(f, chemin, corps, dit) {
      if (occupe) return;
      occupe = true;
      zone.querySelectorAll(".ms-actions button").forEach((b) => { b.disabled = true; });
      let erreur = null;
      try { await api("/" + f.id + chemin, "POST", Object.assign({ dernier: f.dernier }, corps)); } catch (e) { erreur = e.message; }
      occupe = false;
      if (!erreur && chemin === "/envoyer") delete ecrits[f.dernier];
      brut = "";
      await charger();
      message(erreur || dit, !!erreur);
    }

    async function noter(liste_, chemin, dit) {
      if (occupe) return;
      occupe = true;
      zone.querySelectorAll(".ms-noter button").forEach((b) => { b.disabled = true; });
      let erreur = null;
      try {
        for (const x of liste_) { await api("/fiches/" + x.id + chemin, "POST", { texte: x.id in notes ? notes[x.id] : x.texte }); delete notes[x.id]; }
      } catch (e) { erreur = e.message; }
      occupe = false;
      brut = "";
      await charger();
      message(erreur || dit, !!erreur);
    }

    function fiche(nom, faits) {
      const z = el("section", "ms-noter");
      ajouter(z, el("h5", null, faits.length > 1 ? "Navi propose d'ajouter à sa fiche" : "Navi propose d'ajouter ceci à sa fiche"));
      faits.forEach((x) => {
        const n = "ms-n" + (++numero), c = el("div", "ms-fait"), champ = el("textarea", "ct-champ"), actions = el("div", "ct-filtres ms-actions");
        const et = el("label", null, x.genre === "echange" ? "Échange du " + new Date(x.heure).toLocaleDateString("fr-FR", { day: "numeric", month: "long" }) : x.genre === "ton" ? "Comment je lui parle" : "Ce qu'il faut savoir");
        champ.id = n; et.htmlFor = n; champ.rows = 1; champ.maxLength = 400; champ.value = x.id in notes ? notes[x.id] : x.texte;
        const oui = bouton("Ajouter", "ct-btn doux", () => noter([x], "/noter", "Ajouté à la fiche " + de(nom) + "."));
        champ.addEventListener("input", () => { notes[x.id] = champ.value; oui.disabled = !champ.value.trim(); });
        ajouter(actions, oui, bouton("Ne pas garder", "ct-lien", () => noter([x], "/ignorer", "Pas gardé.")));
        ajouter(c, et, champ, x.extrait ? el("p", "ms-extrait", "D'après son message, " + x.source + ", " + quand(x.heure) + " : « " + x.extrait + " »") : null, actions);
        z.appendChild(c);
      });
      if (faits.length > 1) z.appendChild(bouton("Tout ajouter à la fiche", "ct-btn doux", () => noter(faits, "/noter", "Tout est ajouté à la fiche " + de(nom) + ".")));
      return z;
    }

    // --- Personnes (messages_personnes.py) : une seule liste, cochée puis enregistrée d'un coup
    const VISIBLES = 40;
    let P = null, coche = {}, cherche = "", plus = VISIBLES;
    async function chargerPersonnes() {
      try { P = await api("/personnes"); dessinerPersonnes(); } catch (e) { message(e.message, true); }
    }
    const veut = (p) => coche[p.cle] || { fiche: p.fiche, oui: p.oui };
    const change = (p) => { const v = veut(p); return v.oui !== p.oui || v.fiche !== p.fiche; };
    async function personnesAgir(chemin, methode, corps, dit) {
      if (occupe) return;
      occupe = true; gens.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      let erreur = null;
      try { P = await api("/personnes" + chemin, methode, corps); coche = {}; } catch (e) { erreur = e.message; }
      occupe = false; dessinerPersonnes();
      if (!erreur) { brut = ""; await charger(); }
      message(erreur || dit(P), !!erreur);
    }
    function dessinerPersonnes() {
      gens.textContent = "";
      ajouter(gens, el("summary", null, "Pour qui Navi prépare mes réponses"), el("p", "ct-aide", "Coche « Navi » pour qu'elle prépare tes réponses à cette personne. « Fiche » crée seulement sa fiche, avec ce que dit le carnet d'adresses."));
      if (!P) return;
      if (!P.carnet) gens.appendChild(el("p", "ct-aide", "Pour ajouter tes contacts sans rien taper, donne ton carnet d'adresses (.vcf) dans « Ajouter un fichier », juste en dessous."));
      if (P.completables) gens.appendChild(bouton("Compléter " + (P.completables > 1 ? "les " + P.completables + " fiches déjà là" : "la fiche déjà là"), "ct-btn doux", () =>
        personnesAgir("/completer", "POST", {}, (d) => d.completees + (d.completees > 1 ? " fiches complétées." : " fiche complétée."))));
      const champ = el("input", "ct-champ"), l = el("ul", "ms-gens"), pied = el("div", "ct-filtres ms-actions ms-pied");
      champ.type = "search"; champ.placeholder = "Chercher…"; champ.setAttribute("aria-label", "Chercher une personne"); champ.value = cherche;
      const plat = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
      const go = bouton("", "ct-btn", () => {
        const x = P.personnes.filter(change), cles = (f) => x.filter(f).map((p) => p.cle);
        personnesAgir("", "PUT", { oui: cles((p) => veut(p).oui), non: cles((p) => p.oui && !veut(p).oui), fiche: cles((p) => !p.fiche && veut(p).fiche && !veut(p).oui) },
          (d) => "Enregistré." + (d.creees ? " " + d.creees + (d.creees > 1 ? " fiches créées." : " fiche créée.") : ""));
      });
      const compter = () => { const n = P.personnes.filter(change).length; go.disabled = !n; go.textContent = n ? "Enregistrer (" + n + ")" : "Enregistrer"; };
      const remplir = () => {
        const mots = plat(cherche).split(/\s+/).filter(Boolean), vus = P.personnes.filter((p) => mots.every((m) => plat(p.nom + " " + p.detail).includes(m)));
        l.textContent = "";
        vus.slice(0, plus).forEach((p) => {
          const li = el("li"), qui = el("span", "ct-qui"), cases = {};
          ajouter(qui, el("b", null, p.nom), p.detail ? el("small", null, p.detail) : null);
          li.appendChild(qui);
          [["fiche", "Fiche"], ["oui", "Navi"]].forEach(([k, texte]) => {
            const c = el("input"), e = el("label", null, texte);
            c.type = "checkbox"; c.checked = veut(p)[k]; c.disabled = k === "fiche" && p.fiche; c.setAttribute("aria-label", texte + ", " + p.nom);
            c.addEventListener("change", () => {
              const v = Object.assign({}, veut(p), { [k]: c.checked });
              if (k === "oui" && v.oui) v.fiche = true;
              if (k === "fiche" && !v.fiche) v.oui = false;
              coche[p.cle] = v; cases.fiche.checked = v.fiche; cases.oui.checked = v.oui; compter();
            });
            cases[k] = c; e.insertBefore(c, e.firstChild); li.appendChild(e);
          });
          l.appendChild(li);
        });
        if (!vus.length) l.appendChild(el("li", "ct-vide", "Personne avec ce nom."));
        if (vus.length > plus) l.appendChild(ajouter(el("li"), bouton("Voir plus (" + (vus.length - plus) + ")", "ct-lien", () => { plus += 100; remplir(); })));
      };
      champ.addEventListener("input", () => { cherche = champ.value; plus = VISIBLES; remplir(); });
      pied.appendChild(go);
      remplir(); compter();
      ajouter(gens, champ, l, pied,
        P.carnet ? bouton("Effacer le carnet importé", "ct-btn doux", () => personnesAgir("/oublier", "POST", {}, () => "Carnet effacé du hub. Les fiches créées restent.")) : null);
    }

    // --- Anciens messages (messages_import.py) : un fichier exporté par l'utilisateur, jamais lu ailleurs que sur le serveur et le PC de jeu
    let I = null, choix = {}, accord = {}, envoi = false;
    async function chargerAnciens() {
      try { I = await api("/import"); dessinerAnciens(); } catch (e) { message(e.message, true); }
    }
    async function envoyerFichier(champ) {
      const f = champ.files[0];
      if (!f || envoi) return;
      envoi = true; choix = {}; accord = {}; dessinerAnciens(); message("Lecture de « " + f.name + " »…");
      try {
        const corps = new FormData(); corps.append("fichier", f);
        const r = await fetch(API + "/import", { method: "POST", body: corps }), d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
        I = d;
        if (d.carnet) { coche = {}; coulisses = true; disposer(); gens.open = true; await chargerPersonnes(); gens.scrollIntoView({ block: "start" }); message(d.carnet + (d.carnet > 1 ? " contacts lus." : " contact lu.") + " Coche les personnes voulues, puis enregistre."); }
        else message(d.trouvees + (d.trouvees > 1 ? " conversations trouvées." : " conversation trouvée.") + (d.ecartees ? " Groupes ou noms inconnus laissés de côté : " + d.ecartees + "." : ""));
      } catch (e) { message(e instanceof TypeError ? "Envoi interrompu. Vérifie le VPN, puis recommence." : e.message, true); }
      envoi = false; dessinerAnciens();
    }
    async function anciensAgir(chemin, corps, dit) {
      try { I = await api("/import" + chemin, "POST", corps); message(dit); } catch (e) { message(e.message, true); }
      dessinerAnciens();
    }
    const jour = (iso) => new Date(iso).toLocaleDateString("fr-FR", { month: "short", year: "numeric" });
    function dessinerAnciens() {
      const n = "ms-f" + (++numero);
      anciens.textContent = "";
      ajouter(anciens, el("summary", null, TITRE_FICHIER),
        el("p", "ct-aide", "Ton carnet d'adresses crée les fiches. Tes anciens messages les remplissent : Navi les relit et te propose quoi noter. " + (L && L.tout ? "Le fichier reste sur le serveur, ce que Navi relit part chez Claude" : "Le fichier reste sur le serveur et ton PC de jeu") + ", et il est effacé dès qu'il est relu."));
      const aide = el("ul", "ms-suivi");
      [["Carnet d'adresses", "appli Contacts du téléphone, réglages, exporter vers un fichier .vcf. À faire en premier."],
       ["WhatsApp", "ouvre la discussion, menu ⋮, Plus, Exporter discussion, Sans médias. Un fichier par personne."],
       ["Instagram", "Espace Comptes, exporte tes informations : messages seulement, format JSON. Le fichier peut mettre plusieurs jours à arriver."],
       ["SMS", "appli SMS Backup & Restore, sauvegarde locale. Si elle demande à devenir ton appli SMS par défaut, refuse : tu pourrais perdre tes messages."]].forEach(([a, b]) => aide.appendChild(ajouter(el("li"), el("b", null, a + " : "), document.createTextNode(b))));
      const champ = el("input", "ct-champ"), et = el("label", "ms-choisir", "Fichier exporté (.vcf, .txt, .zip, .xml ou .json)");
      champ.type = "file"; champ.id = n; et.htmlFor = n; champ.disabled = envoi;
      champ.addEventListener("change", () => envoyerFichier(champ));
      ajouter(anciens, aide, et, champ);
      if (!I) return;
      const achoisir = I.conversations.filter((c) => c.etat === "choix"), lances = I.conversations.filter((c) => c.etat !== "choix");
      if (achoisir.length) {
        const l = el("div", "ms-import");
        const manquantes = achoisir.filter((c) => !c.contact && c.creable), oui = () => achoisir.filter((c) => accord[c.id] && pris()[c.id]).map((c) => c.id);
        const pris = () => Object.fromEntries(achoisir.map((c) => [c.id, c.id in choix ? choix[c.id] : c.contact || ""]).filter((x) => x[1]));
        const go = bouton("", "ct-btn", () => anciensAgir("/lancer", { choix: pris(), oui: oui() }, "C'est lancé. Tu peux fermer la page."));
        const compter = () => { const k = Object.keys(pris()).length; go.disabled = !k; go.textContent = k ? "Relire " + k + (k > 1 ? " conversations" : " conversation") : "Choisis au moins une fiche"; };
        if (manquantes.length) l.appendChild(bouton(manquantes.length > 1 ? "Créer les " + manquantes.length + " fiches qui manquent" : "Créer la fiche qui manque", "ct-btn doux", () => { manquantes.forEach((c) => { choix[c.id] = "nouvelle"; }); dessinerAnciens(); }));
        achoisir.forEach((c) => {
          const id = "ms-c" + (++numero), s = el("select", "ct-champ"), e = el("label", null, c.nom + ", " + c.source + " : " + c.total + " messages, " + jour(c.du) + " à " + jour(c.au));
          s.id = id; e.htmlFor = id;
          s.appendChild(new Option("Ne pas relire", ""));
          if (c.creable) s.appendChild(new Option("Créer sa fiche", "nouvelle"));
          I.fiches.forEach((f) => s.appendChild(new Option("Fiche " + de(f.nom), f.chemin)));
          s.value = c.id in choix ? choix[c.id] : c.contact || "";
          s.addEventListener("change", () => { choix[c.id] = s.value; compter(); });
          const a = el("input"), ea = el("label", "ms-accord", "Navi prépare aussi mes réponses");
          a.type = "checkbox"; a.checked = !!accord[c.id]; a.addEventListener("change", () => { accord[c.id] = a.checked; }); ea.insertBefore(a, ea.firstChild);
          ajouter(l, ajouter(el("div", "ms-fait"), e, s, ea));
        });
        compter();
        ajouter(anciens, l, ajouter(el("div", "ct-filtres ms-actions"), go, bouton("Tout effacer", "ct-btn doux", () => anciensAgir("/arreter", {}, "Tout est effacé."))));
        return;
      }
      const enCours = lances.some((c) => c.etat === "attente");
      lances.forEach((c) => {
        const p = el("p", "ms-etat", c.nom + ", " + c.source + " : " + (c.etat === "attente" ? c.lus + " messages relus sur " + c.total : c.note));
        anciens.appendChild(p);
      });
      if (enCours) ajouter(anciens, el("p", "ct-aide", L && L.tout ? "Si Claude ne répond pas, Navi reprendra au même endroit." : "Ton PC de jeu doit être allumé. S'il s'éteint, Navi reprendra au même endroit."),
        bouton("Arrêter et effacer", "ct-btn doux", () => anciensAgir("/arreter", {}, "Arrêté, et le fichier est effacé.")));
    }

    function dessinerReception() {
      const ouvert = reception.open, l = el("ul", "ms-suivi"), jamais = "pas depuis le dernier redémarrage du hub";
      reception.textContent = "";
      reception.hidden = !L.reglages.actif;
      const ligne = (bon, texte) => l.appendChild(ajouter(el("li"), el("b", null, bon === null ? "À vérifier : " : bon ? "OK : " : "Bloqué : "), document.createTextNode(texte)));
      ligne(L.personnes.length > 0, L.personnes.length ? "noms attendus, écrits comme ça dans la notification : " + L.personnes.map((p) => p.nom + " (" + (p.noms.join(", ") || "aucun nom utilisable") + ")").join(" ; ") + "." : "aucune fiche n'est sur oui.");
      ligne(L.telephone ? (L.en_ligne ? true : null) : false, L.telephone ? "téléphone " + (L.en_ligne ? "relié au serveur." : "pas relié en ce moment.") : "aucun téléphone relié.");
      ligne(L.liste_prise ? true : null, "l'appli Hub a pris la liste des noms : " + (L.liste_prise ? quand(L.liste_prise) : jamais) + ".");
      ligne(L.panne ? false : L.ecoute_connue ? true : null, L.panne || (L.ecoute_connue ? "Hub Messages écoute les notifications." : "le téléphone n'a pas dit si Hub Messages écoute. Il faut l'appli Hub 1.10."));
      ligne(L.dernier_recu ? true : null, "dernier message reçu : " + (L.dernier_recu ? quand(L.dernier_recu) : "aucun") + ".");
      if (L.ecarte) ligne(null, "message écarté " + quand(L.ecarte) + " : le nom ne correspond plus à une fiche sur oui.");
      ajouter(reception, el("summary", null, "Les messages n'arrivent pas ?"), l, el("p", "ct-aide", "Si tout est OK et que rien n'arrive, ouvre Hub Messages pendant que la notification est affichée : un nom « pas suivi » se recopie tel quel dans « Nom dans mon téléphone », sur sa fiche."));
      reception.open = ouvert;
    }

    // Où en est une conversation : ce que l'utilisateur a à faire, en trois mots.
    function situation(f) {
      const e = f.brouillon && f.brouillon.etat, dernier = f.messages[f.messages.length - 1];
      if (e === "echec") return ["Pas envoyée", true];
      if (e === "valide" || e === "envoi") return ["Envoi en cours", false];
      if (dernier.moi) return [e === "envoye" ? "Envoyée" : "", false];
      if (e === "pret") return ["Réponse à relire", true];
      if (e === "laisse") return ["À toi de répondre", true];
      if (e === "attente") return ["Navi écrit…", false];
      return ["", false];
    }

    function reponse(f) {
      const z = el("section", "ms-reponse"), b = f.brouillon, e = b && b.etat;
      if (e === "valide" || e === "envoi") {
        return ajouter(z, el("p", "ms-bulle moi", b.envoye), el("p", "ms-etat", e === "valide" ? "En attente de ton téléphone…" : "Ton téléphone l'envoie par " + f.source + "…"));
      }
      if (e === "envoye" && f.messages[f.messages.length - 1].moi) return ajouter(z, el("p", "ms-etat ok", "Envoyée par " + f.source + "."));
      const n = "ms-t" + (++numero), champ = el("textarea", "ct-champ"), et = el("label", "ms-titre", e === "pret" ? "Réponse proposée par Navi" : e === "attente" ? (L.en_cours === f.nom ? "Navi écrit une réponse…" : "Navi va proposer une réponse") : e === "echec" ? "Ta réponse n'est pas partie" : "Ta réponse");
      const depart = (e === "echec" && b.envoye) || (b && b.texte) || "";
      z.appendChild(et);
      if (b && b.note) z.appendChild(el("p", "ms-note" + (e === "echec" ? " err" : ""), b.note));
      if (e === "attente" && !L.tout) z.appendChild(el("p", "ct-aide", "Il faut que ton PC de jeu soit allumé. Tu peux aussi répondre toi-même."));
      champ.id = n; et.htmlFor = n; champ.maxLength = 2000; champ.rows = 3; champ.placeholder = "Écris ta réponse…";
      champ.value = f.dernier in ecrits ? ecrits[f.dernier] : depart;
      champ.addEventListener("input", () => { ecrits[f.dernier] = champ.value; envoyer.disabled = copier.disabled = !champ.value.trim(); });
      const actions = el("div", "ct-filtres ms-actions"), piste = el("input", "ct-champ"), etP = el("label", null, "Tu veux dire autre chose ? Écris-le à Navi en deux mots");
      const demander = () => { const d = (pistes[f.dernier] || "").trim(); delete ecrits[f.dernier]; delete pistes[f.dernier]; agir(f, "/refaire", { demande: d }, "Navi écrit une réponse."); };
      piste.id = n + "p"; etP.htmlFor = piste.id; piste.maxLength = 300; piste.placeholder = "ex. : oui mais plutôt dimanche"; piste.value = pistes[f.dernier] || "";
      piste.addEventListener("input", () => { pistes[f.dernier] = piste.value; });
      piste.addEventListener("keydown", (x) => { if (x.key === "Enter") { x.preventDefault(); demander(); } });
      const envoyer = bouton("Envoyer", "ct-btn", () => agir(f, "/envoyer", { texte: champ.value }, "C'est parti vers ton téléphone."));
      const copier = bouton("Copier", "ct-btn doux", async () => {
        try { await navigator.clipboard.writeText(champ.value); message("Copié."); } catch (x) { message("Copie refusée par le navigateur.", true); }
      });
      envoyer.disabled = copier.disabled = !champ.value.trim();
      const possible = f.suivi && L.reglages.actif;
      if (possible && f.reponse) actions.appendChild(envoyer);
      if (possible && !f.signe) actions.appendChild(bouton(depart ? "Autre proposition" : "Demander à Navi", "ct-btn doux", demander));
      actions.appendChild(copier);
      if (possible) actions.appendChild(choisirPhoto(f));
      if (["attente", "pret", "laisse", "echec"].includes(e)) actions.appendChild(bouton("J'ai répondu ailleurs", "ct-lien", () => { delete ecrits[f.dernier]; agir(f, "/ignorer", {}, "Noté. Rien ne sera envoyé."); }));
      ajouter(z, champ, el("p", "ct-aide", possible && !f.reponse ? f.source + " ne permet pas de répondre depuis cette notification : copie le texte et envoie-le toi-même."
        : possible ? "Rien ne part tant que tu n'as pas touché «\u00a0Envoyer\u00a0»." : "Navi ne prépare pas tes réponses à cette personne."), actions, possible && !f.signe && e !== "attente" ? ajouter(el("div", "ms-piste"), etP, piste) : null,
        f.secret ? el("p", "ct-aide", "Un mot de passe ou un identifiant semble écrit ici. Le hub le cache à Navi.") : null);
      return z;
    }

    // --- Photos (messages_photos.py)
    function image(id, dit, moi) {
      const z = el("div", "ms-photo" + (moi ? " moi" : "")), i = el("img"), l = el("a", "ct-lien", "Télécharger"), g = el("a");
      i.src = g.href = P_ + id; i.alt = dit; i.loading = "lazy"; g.target = "_blank"; g.rel = "noopener";
      i.addEventListener("error", () => { g.remove(); l.remove(); z.appendChild(el("p", "ct-aide", "Photo effacée ou illisible.")); });
      l.href = P_ + id + "?telecharger=1"; l.setAttribute("download", "");
      return ajouter(z, ajouter(g, i), l);
    }
    async function photoAgir(id, quoi, dit) {
      if (occupe) return;
      occupe = true;
      try { await api("/photo/" + id + quoi, "POST"); brut = ""; await charger(); message(dit); } catch (e) { message(e.message, true); }
      occupe = false;
    }
    function aEnvoyer(f, x) {
      const z = el("section", "ms-reponse"), a = el("div", "ct-filtres ms-actions");
      ajouter(a, bouton("C'est envoyé", "ct-btn", () => photoAgir(x.id, "/envoyee", "Photo ajoutée à la conversation.")), bouton("Ne plus l'envoyer", "ct-lien", () => photoAgir(x.id, "/annuler", "Photo effacée du hub.")));
      return ajouter(z, el("p", "ms-titre", x.etat === "ouverte" ? "Photo ouverte dans " + f.source : "Photo prête sur ton téléphone"), image(x.id, "Photo à envoyer à " + f.nom),
        el("p", "ct-aide", "Sur ton téléphone, touche la notification «\u00a0Photo à envoyer\u00a0» : " + f.source + " s'ouvre avec la photo. Choisis " + f.nom + " si on te le demande, puis envoie. Le hub ne voit pas si elle est partie : dis-le-lui ici."), a);
    }
    function choisirPhoto(f) {
      const c = el("input"); c.type = "file"; c.accept = "image/*"; c.hidden = true;
      const b = bouton("Envoyer une photo", "ct-btn doux", () => c.click());
      c.addEventListener("change", async () => {
        if (!c.files[0] || occupe) return;
        occupe = true; b.disabled = true; b.textContent = "Envoi au hub…";
        const corps = new FormData(); corps.append("fichier", c.files[0]);
        let dit = "Photo prête. Touche la notification sur ton téléphone.", rate = false;
        try {
          const r = await fetch("/api/navi/messages/" + f.id + "/photo", { method: "POST", body: corps }), d = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
          brut = ""; await charger();
        } catch (e) { rate = true; dit = e instanceof TypeError ? "Envoi interrompu. Vérifie le VPN, puis recommence." : e.message; b.disabled = false; b.textContent = "Envoyer une photo"; }
        occupe = false; c.value = ""; message(dit, rate);
      });
      return ajouter(el("span"), c, b);
    }

    function tete(nom, sous, photo, contact) {
      const h = el("div", "ct-tete"), t = el("div", "ct-nom"), n = el("h4", null, nom);
      n.tabIndex = -1;
      h.appendChild(bouton("‹ Tous les messages", "ct-lien ct-liste-retour", retour));
      ajouter(t, n, sous ? el("span", "ct-lien-moi", sous) : null);
      ajouter(h, rond(nom, photo), t, contact ? bouton("Voir sa fiche", "ct-btn doux", () => voirFiche(contact)) : null);
      return h;
    }

    function conversation(f, faits, voies) {
      const fil = el("div", "ms-fil"), dernier = f.messages[f.messages.length - 1], b = f.brouillon;
      liste.appendChild(tete(f.nom, voies.length > 1 ? "" : f.source, f.photo, f.contact));
      if (voies.length > 1) {                                // la même personne sur plusieurs messageries : la réponse part par celle qui est choisie
        const z = el("div", "ct-filtres ms-voies"); z.setAttribute("role", "group"); z.setAttribute("aria-label", "Messagerie");
        voies.forEach((v) => {
          const b = bouton(v.source, "ct-filtre", () => { voie[f.contact] = v.id; message(""); dessiner(); const c = liste.querySelector(".ms-voies [aria-pressed=true]"); if (c) c.focus({ preventScroll: true }); });
          b.setAttribute("aria-pressed", String(v === f));
          if (v !== f && situation(v)[1]) ajouter(b, el("span", "ms-point"), el("span", "ms-qui", ", " + situation(v)[0]));
          z.appendChild(b);
        });
        liste.appendChild(z);
      }
      const montres = ouverts[f.id] ? f.messages : f.messages.slice(-VUS);
      if (montres.length < f.messages.length) fil.appendChild(bouton("Voir les messages d'avant", "ct-lien", () => { ouverts[f.id] = true; dessiner(); }));
      let jourAvant = "";
      montres.forEach((m) => {
        const j = new Date(m.heure).toDateString();
        if (j !== jourAvant) { jourAvant = j; fil.appendChild(el("p", "ms-jour", quand(m.heure))); }
        const p = el("p", "ms-bulle" + (m.moi ? " moi" : ""), m.texte);
        p.title = (m.moi ? "Toi, " : f.nom + ", ") + quand(m.heure);
        p.insertBefore(el("span", "ms-qui", m.moi ? "Toi : " : f.nom + " : "), p.firstChild);
        if (!m.photos.length || !/^\W*(photo|image)\W*$/iu.test(m.texte)) fil.appendChild(p);
        m.photos.forEach((id) => fil.appendChild(image(id, "Photo " + (m.moi ? "envoyée" : "reçue de " + f.nom), m.moi)));
      });
      liste.appendChild(fil);
      f.photos.forEach((x) => liste.appendChild(aEnvoyer(f, x)));
      const fini = dernier.moi ? !b || !["echec", "valide", "envoi", "envoye"].includes(b.etat) : b && b.etat === "ignore";
      if (fini) liste.appendChild(ajouter(el("details", "ms-plus"), el("summary", null, "Écrire une réponse"), reponse(f)));
      else liste.appendChild(reponse(f));
      if (faits) liste.appendChild(fiche(f.nom, faits));
    }

    // Tout ce qui se liste : les conversations, puis les personnes à compléter sans conversation gardée.
    function lignes() {
      const parFiche = new Map();
      L.a_noter.forEach((x) => { if (!parFiche.has(x.contact)) parFiche.set(x.contact, []); parFiche.get(x.contact).push(x); });
      const groupes = new Map();                             // une ligne par personne (lot 86) ; L.fils : la plus récente d'abord
      L.fils.forEach((f) => { const c = f.contact || "f" + f.id; if (!groupes.has(c)) groupes.set(c, []); groupes.get(c).push(f); });
      const out = Array.from(groupes, ([qui, voies]) => {
        const faits = parFiche.get(qui), presse = voies.find((v) => situation(v)[1]), f = presse || voies[0], d = f.messages[f.messages.length - 1], s = situation(f);
        parFiche.delete(qui);
        const rangees = voies.slice().sort((a, b) => a.source.localeCompare(b.source));
        return { cle: "p" + qui, contact: f.contact, nom: f.nom, photo: f.photo, heure: d.heure, texte: (d.moi ? "Toi : " : "") + d.texte, etat: s[0], agir: s[1], faits: faits, source: voies.length > 1 ? f.source : "",
          ouvrir: () => { const v = voies.find((w) => w.id === voie[qui]) || f; voie[qui] = v.id; conversation(v, faits, rangees); } };
      });
      parFiche.forEach((faits, contact) => out.push({ cle: "n" + contact, contact: contact, nom: faits[0].nom, photo: faits[0].photo, heure: null, texte: "", etat: "", agir: false, faits: faits,
        ouvrir: () => ajouter(liste, tete(faits[0].nom, "", faits[0].photo, contact), fiche(faits[0].nom, faits)) }));
      return out;
    }
    function ligne(x) {
      const b = bouton(null, "ct-ligne", () => choisir(x.cle)), t = el("span", "ct-qui"), h = el("span", "ms-l1");
      if (ouverte === x.cle) b.setAttribute("aria-current", "true");
      ajouter(h, el("b", null, x.nom), x.heure ? el("time", null, quand(x.heure)) : null);
      ajouter(t, h, x.texte ? el("small", "ms-apercu", x.texte) : null);
      const marques = el("span", "ms-marques");
      if (x.source) marques.appendChild(el("span", "ms-marque", x.source));
      if (x.etat) marques.appendChild(el("span", "ms-marque" + (x.agir ? " agir" : ""), x.etat));
      if (x.faits) marques.appendChild(el("span", "ms-marque", "Fiche à compléter"));
      if (marques.firstChild) t.appendChild(marques);
      return ajouter(b, rond(x.nom, x.photo), t);
    }
    function dessinerListe(tout) {
      const haut_ = gauche.scrollTop, a = tout.filter((x) => x.agir), reste = tout.filter((x) => !x.agir);
      gauche.textContent = "";
      if (a.length) ajouter(gauche, el("h5", null, "À toi de voir"), ...a.map(ligne));
      if (reste.length) ajouter(gauche, a.length ? el("h5", null, "Les autres") : null, ...reste.map(ligne));
      if (!tout.length) gauche.appendChild(el("p", "ct-vide", !L.reglages.actif ? "Les messages sont coupés." : !L.personnes.length ? "Choisis d'abord pour qui Navi prépare tes réponses." : "Aucun message pour le moment. Ils arrivent ici dès que quelqu'un de ta liste t'écrit."));
      gauche.scrollTop = haut_;
    }

    function dessinerHaut(tout) {
      const n = tout.filter((x) => x.agir).length;
      etat.textContent = !L.reglages.actif ? "Navi ne reçoit aucun message." : (n ? n + (n > 1 ? " messages t'attendent." : " message t'attend.") : "Rien ne t'attend.") + (L.pause ? " Navi est en pause." : "");
      avis.textContent = "";
      const vers = (z, ou) => bouton(ou, "ct-btn", () => { coulisses = true; disposer(); z.open = true; z.scrollIntoView({ block: "start" }); });
      if (!L.reglages.actif) avis.appendChild(bouton("Activer les messages", "ct-btn", () => regler_("actif", true)));
      else {
        if (!L.personnes.length) avis.appendChild(vers(gens, "Choisir les personnes"));
        if (!L.telephone) avis.appendChild(el("p", "ml-avis", "Aucun téléphone relié : active les notifications dans l'appli Hub."));
        else if (!L.en_ligne) avis.appendChild(el("p", "ml-avis doux", "Ton téléphone n'est pas relié au serveur en ce moment. Les nouveaux messages arriveront dès qu'il retrouvera le Wi-Fi ou le VPN."));
        else if (L.panne) avis.appendChild(el("p", "ml-avis", L.panne + " Vérifie son démarrage automatique sur le téléphone, puis ouvre-la une fois."));
      }
      if (L.doubles.length) avis.appendChild(el("p", "ml-avis", "Plusieurs fiches portent ce nom, Navi ne peut pas savoir qui écrit : " + L.doubles.join(", ") + "."));
    }
    async function regler_(cle, valeur) {
      try { await api("/reglages", "PUT", { [cle]: valeur }); brut = ""; await charger(); message(cle === "actif" ? (valeur ? "Messages activés." : "Messages coupés.") : "Réglage enregistré."); }
      catch (e) { message(e.message, true); }
    }
    function dessinerReglages() {
      if (!regler.firstChild) {
        ajouter(regler, el("summary", null, "Marche et notifications"));
        [["actif", "Recevoir les messages, préparer des réponses et proposer quoi noter sur les fiches"], ["prevenir", "Me prévenir quand une réponse est prête (le nom seulement, jamais le message)"]].forEach(([cle, texte]) => {
          const c = el("input"), l = el("label", null, texte);
          c.type = "checkbox"; c.id = "ms-" + cle + (++numero); c.name = cle; l.htmlFor = c.id;
          c.addEventListener("change", () => regler_(cle, c.checked));
          regler.appendChild(ajouter(el("div", "ml-toujours"), c, l));
        });
        regler.appendChild(el("p", "ct-aide", (L.tout ? "Claude gère tout Navi : les messages qu'elle lit partent chez Anthropic. Sur le serveur, ils" : "Les messages restent sur le serveur et ton PC de jeu, jamais chez un modèle en ligne. Ils") + " sont effacés après " + L.jours + " jours."));
      }
      regler.querySelectorAll("input").forEach((c) => { c.checked = L.reglages[c.name]; });
    }
    function dessiner() {
      const tout = lignes();
      if (vouloir) {
        const x = tout.find((l) => l.contact === vouloir);
        vouloir = null; coulisses = false;
        if (x) montrer(x.cle, true); else { montrer(null); message("Pas de conversation gardée avec cette personne."); }
      }
      const large = !options.historique && matchMedia("(min-width:1000px)").matches;
      let x = tout.find((l) => l.cle === ouverte);
      if (ouverte && !x) montrer(null);
      if (!x && large && !coulisses) { x = tout.find((l) => l.agir) || tout[0]; if (x) montrer(x.cle); }     // grand écran : jamais une moitié vide
      disposer(); dessinerHaut(tout); dessinerReception(); dessinerReglages(); dessinerListe(tout);
      liste.textContent = "";
      if (x) x.ouvrir();
    }

    async function charger(seul) {
      const t = ++tour;
      clearTimeout(suivi);
      try {
        const d = await api("");
        if (t !== tour) return;
        const lu = JSON.stringify(Object.assign({}, d, { derniere_ecoute: d.en_ligne ? null : d.derniere_ecoute, liste_prise: d.liste_prise ? d.liste_prise.slice(0, 15) : null }));   // change sans cesse, ne redessine rien
        const ecrit = seul === true && liste.contains(document.activeElement) && ["TEXTAREA", "INPUT"].includes(document.activeElement.tagName);
        if (lu !== brut && !ecrit) { brut = lu; L = d; dessiner(); }
        else if (lu !== brut) message("Du nouveau est arrivé : quitte la case de texte pour le voir.");
      } catch (e) { if (t === tour && seul !== true) message(e.message, true); }
      if (anciens.open && !envoi && I && I.conversations.some((c) => c.etat === "attente")) chargerAnciens();
      if (t === tour) suivi = setTimeout(suivre, RELIRE_MS);
    }
    function suivre() {
      if (!zone.offsetParent) return;                      // page fermée : charger() repart à la prochaine ouverture
      if (document.hidden || occupe) { suivi = setTimeout(suivre, RELIRE_MS); return; }
      charger(true);
    }
    document.addEventListener("hub:tout", () => { regler.textContent = ""; });      // lot 79 : textes à refaire à la prochaine lecture
    return { charger, retour, ouvrir: (chemin) => { vouloir = chemin; brut = ""; return charger(); } };
  }

  window.Messages = { monter };

  // Carte du hub complet. Sur le téléphone, m.js appelle monter().
  const carte = document.getElementById("ms-card");
  if (!carte || !window.HubNav) return;
  const m = monter(carte);
  window.Messages.ouvrir = (chemin) => { window.HubNav.aller("contacts", "messages"); m.ouvrir(chemin); };
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.page === "messages") m.charger(); });
})();
