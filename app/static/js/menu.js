/* =========================================================
   menu.js — menu de la semaine (lot 62), partagé par le hub et le téléphone.
   window.MenuSemaine.monter(zone, options) → { charger }
     options.ouvrirNote(chemin) : ouvre la note nutrition (hub complet seulement) ;
     options.apres()            : appelé quand le frigo, les courses ou les repas du jour ont changé.
   Tout est calculé par menu.py (portions, calories, courses) : ici on affiche et on envoie les choix.
   Styles : css/menu.css. Aucun texte reçu n'est inséré comme du HTML.
   ========================================================= */
(function () {
  "use strict";
  const JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];
  const GOUTS = [["refuse", "Je ne mange pas"], ["aime", "J'aime"], ["maison", "Toujours à la maison"], ["regle", "Mes règles (lues par Navi)"]];
  const RELIRE_MS = 3000;
  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function bouton(texte, cls, action, nom) {
    const b = el("button", cls || "mn-lien", texte);
    b.type = "button";
    if (nom) { b.title = nom; b.setAttribute("aria-label", nom); }
    b.addEventListener("click", () => action(b));
    return b;
  }
  const nb = (v, d) => v == null ? "—" : Number(v).toLocaleString("fr-FR", { maximumFractionDigits: d || 0 });
  const pl = (n, mot) => nb(n) + " " + mot + (n > 1 ? "s" : "");
  const parts = (p) => nb(p, 2) + " portion" + (p >= 2 ? "s" : "");
  const masse = (g) => g >= 1000 ? nb(g / 1000, 2) + " kg" : nb(g) + " g";
  const date = (iso) => new Date(iso + "T12:00:00");
  const court = (iso) => date(iso).toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
  const decaler = (iso, n) => { const d = date(iso); d.setDate(d.getDate() + n); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };

  async function api(url, methode, corps) {
    let r;
    try { r = await fetch(url, methode && { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps || {}) }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }

  function monter(zone, options) {
    options = options || {};
    let E = null, lundi = null, tour = 0, minuteur = null, minuteurIdees = null, ouvert = null, occupe = false;
    zone.classList.add("mn");
    const nav = el("div", "mn-nav"), alerte = el("p", "mn-alerte"), actions = el("div", "mn-actions"), dire = el("div", "mn-msg"),
      navi = el("div", "mn-navi"), jours = el("div", "mn-jours"), bas = el("div", "mn-bas"), outils = el("div", "mn-outils");
    dire.setAttribute("role", "status");
    navi.setAttribute("aria-live", "polite");
    [nav, alerte, actions, dire, navi, jours, bas, outils].forEach((x) => zone.appendChild(x));
    alerte.hidden = navi.hidden = true;

    function message(t, erreur) { dire.textContent = t || ""; dire.className = "mn-msg" + (erreur ? " err" : ""); }

    // Une action à la fois : les boutons sont bloqués pendant l'envoi, l'erreur est dite en clair.
    async function agir(b, travail, reussi) {
      if (occupe) return;
      occupe = true; b.disabled = true; message("");
      try {
        const d = await travail();
        await charger();
        const t = typeof reussi === "function" ? reussi(d) : reussi;
        if (t) message(t);
      } catch (e) { message(e.message, true); }
      occupe = false; b.disabled = false;
    }

    async function charger() {
      const t = ++tour;
      clearTimeout(minuteur);
      let d;
      try { d = await api("/api/menu" + (lundi ? "?lundi=" + lundi : "")); }
      catch (e) {
        if (t !== tour) return;
        message(e.message, true);
        if (E && E.navi.etat === "en_cours") minuteur = setTimeout(relire, RELIRE_MS * 3);
        return;
      }
      if (t !== tour) return;
      E = d; lundi = d.lundi;
      afficher();
      if (d.navi.etat === "en_cours") minuteur = setTimeout(relire, RELIRE_MS);
    }
    // Page quittée pendant que Navi réfléchit : on arrête de demander, la prochaine visite relit.
    function relire() { if (zone.offsetParent !== null) charger(); }

    function semaine(n) { lundi = decaler(lundi, n * 7); ouvert = null; message(""); charger(); }

    // ---------------------------------------------------------------- En-tête et actions
    function entete() {
      const ecart = Math.round((date(E.lundi) - date(E.cette_semaine)) / 86400000 / 7);
      const nom = ecart === 0 ? "Cette semaine" : ecart === 1 ? "Semaine prochaine" : ecart === -1 ? "Semaine dernière" : "Semaine du " + court(E.lundi);
      const t = el("div", "mn-semaine");
      t.appendChild(el("b", null, nom));
      t.appendChild(el("span", null, "du " + court(E.lundi) + " au " + court(decaler(E.lundi, 6))));
      nav.textContent = "";
      const avant = bouton("‹", "mn-fleche", () => semaine(-1), "Semaine précédente"), apres = bouton("›", "mn-fleche", () => semaine(1), "Semaine suivante");
      avant.disabled = ecart <= -8; apres.disabled = ecart >= 8;
      nav.appendChild(avant); nav.appendChild(t); nav.appendChild(apres);

      alerte.hidden = !E.preferences.erreur;
      alerte.textContent = E.preferences.erreur ? "⚠ " + E.preferences.erreur : "";

      actions.textContent = "";
      if (ecart >= 0) {
        const enCours = E.navi.etat === "en_cours", rempli = E.jours.some((j) => j.repas.some((r) => r.nom));
        const composer = bouton(rempli ? "Proposer autre chose" : "Composer le menu", "mn-btn" + (rempli ? " doux" : ""), (b) => agir(b, () => { ouvert = null; return api("/api/menu/composer", "POST", { lundi: E.lundi }); },
          () => E.recettes.length ? "" : "Aucune recette dans le hub : ajoute-en, ou demande des idées à Navi plus bas."));
        composer.disabled = enCours;
        if (rempli) {
          const fait = E.valide_le && E.courses.a_jour;
          const v = bouton(fait ? "✓ Courses à jour" : E.valide_le ? "Mettre les courses à jour" : "Valider et remplir les courses", "mn-btn" + (fait ? " doux" : ""),
            (b) => agir(b, () => api("/api/menu/valider", "POST", { lundi: E.lundi }), (d) => {
              if (options.apres) options.apres();
              const l = [];
              if (d.ajoutes) l.push(pl(d.ajoutes, "article") + " ajouté" + (d.ajoutes > 1 ? "s" : ""));
              if (d.retires) l.push(pl(d.retires, "article") + " retiré" + (d.retires > 1 ? "s" : ""));
              if (d.modifies) l.push(pl(d.modifies, "quantité") + " corrigée" + (d.modifies > 1 ? "s" : ""));
              return "Menu validé. Liste de courses : " + (l.join(", ") || "rien à changer") + ".";
            }));
          v.disabled = enCours || fait;
          actions.appendChild(v);
        }
        actions.appendChild(composer);
      }

      navi.textContent = "";
      const texte = E.navi.message || "";
      navi.hidden = !texte && !E.mot;
      navi.classList.toggle("pense", E.navi.etat === "en_cours");
      if (texte) navi.appendChild(el("span", null, texte));
      if (E.mot) { const m = el("q", null, E.mot); m.lang = "en"; navi.appendChild(m); }
    }

    // ---------------------------------------------------------------- Jours et repas
    const envoyer = (j, r, corps) => api("/api/menu/repas", "PUT", Object.assign({ jour: j.jour, repas: r.repas }, corps));

    function ligneRepas(j, r) {
      const z = el("div", "mn-repas" + (r.nom ? "" : " vide") + (r.mange ? " mange" : "")), cle = j.jour + "/" + r.repas;
      const tete = el("div", "mn-tete");
      tete.appendChild(el("span", "mn-moment", r.libelle));
      if (r.mange) tete.appendChild(el("span", "mn-etat", "✓ mangé"));
      else if (r.verrouille) tete.appendChild(el("span", "mn-etat", "gardé"));
      else if (r.source === "navi") tete.appendChild(el("span", "mn-etat navi", "choix de Navi"));
      z.appendChild(tete);
      z.appendChild(el("b", "mn-plat", r.nom || "Rien de prévu"));
      if (r.recette_id) z.appendChild(el("span", "mn-chiffres", parts(r.portions) + (r.kcal != null ? " · " + nb(r.kcal) + " kcal · " + nb(r.proteines) + " g de protéines" : "")));
      if (r.raisons.length && !r.mange) z.appendChild(el("span", "mn-raisons", r.raisons.join(" · ")));
      const b = el("div", "mn-boutons"), quoi = r.libelle.toLowerCase() + " de " + JOURS[(date(j.jour).getDay() + 6) % 7];
      if (r.recette_id && !r.mange && (j.passe || j.aujourd_hui))
        b.appendChild(bouton("C'est mangé", "mn-lien fort", (x) => agir(x, () => api("/api/menu/mange", "POST", { jour: j.jour, repas: r.repas }), () => {
          if (options.apres) options.apres();
          return "« " + r.nom + " » noté dans le journal et retiré du frigo.";
        }), "C'est mangé : " + quoi));
      if (!j.passe && !r.mange) {
        const c = bouton(ouvert === cle ? "Fermer" : r.nom ? "Changer" : "Choisir", "mn-lien", () => { ouvert = ouvert === cle ? null : cle; afficherJours(ouvert); }, (r.nom ? "Changer le " : "Choisir le ") + quoi);
        c.setAttribute("aria-expanded", String(ouvert === cle));
        c.dataset.cle = cle;
        b.appendChild(c);
        if (r.nom) b.appendChild(bouton(r.verrouille ? "Ne plus garder" : "Garder", "mn-lien", (x) => agir(x, () => envoyer(j, r, { verrouille: !r.verrouille })),
          r.verrouille ? "Laisser le hub changer le " + quoi : "Garder le " + quoi + " si je recompose le menu"));
      }
      if (b.childNodes.length) z.appendChild(b);
      if (ouvert === cle && !j.passe && !r.mange) z.appendChild(panneau(j, r));
      return z;
    }

    function panneau(j, r) {
      const z = el("div", "mn-panneau"), liste = el("div", "mn-choix");
      liste.appendChild(el("p", "mn-aide", "Lecture des recettes…"));
      const poser = (corps) => (x) => agir(x, () => { const d = envoyer(j, r, corps); return d.then((v) => { ouvert = null; return v; }); });
      if (r.recette_id) {
        const p = el("label", "mn-champ", "Portions"), i = el("input");
        i.type = "number"; i.min = "0.25"; i.max = "10"; i.step = "0.25"; i.value = r.portions;
        p.appendChild(i);
        const l = el("div", "mn-rang");
        l.appendChild(p);
        l.appendChild(bouton("Changer les portions", "mn-btn doux petit", (x) => poser({ portions: i.value })(x)));
        z.appendChild(l);
      }
      z.appendChild(liste);
      const libre = el("input"), l = el("div", "mn-rang");
      libre.type = "text"; libre.maxLength = 80; libre.placeholder = "Autre chose : restaurant, chez des amis…"; libre.setAttribute("aria-label", "Autre repas, en toutes lettres");
      const ok = bouton("Noter", "mn-btn doux petit", (x) => { if (libre.value.trim()) poser({ titre: libre.value.trim() })(x); else libre.focus(); });
      libre.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); ok.click(); } });
      l.appendChild(libre); l.appendChild(ok);
      z.appendChild(l);
      if (r.nom) z.appendChild(bouton("Laisser ce repas vide", "mn-lien", poser({ vide: true })));
      api("/api/menu/choix?jour=" + j.jour + "&repas=" + r.repas).then((d) => {
        liste.textContent = "";
        if (!d.choix.length) { liste.appendChild(el("p", "mn-aide", "Aucune recette possible pour ce repas : vois « Quelle recette pour quel repas » plus bas.")); return; }
        const montrer = (combien) => d.choix.slice(liste.querySelectorAll(".mn-option").length, combien).forEach((c) => {
          const o = bouton("", "mn-option", poser({ recette_id: c.id, portions: c.portions }));
          o.appendChild(el("b", null, c.nom));
          o.appendChild(el("span", null, [parts(c.portions)].concat(c.kcal != null ? [nb(c.kcal) + " kcal"] : [], c.raisons).join(" · ")));
          if (c.id === r.recette_id) o.setAttribute("aria-current", "true");
          liste.appendChild(o);
        });
        montrer(6);
        if (d.choix.length > 6) liste.appendChild(bouton("Toutes les recettes (" + d.choix.length + ")", "mn-lien", (x) => { x.remove(); montrer(d.choix.length); }));
      }).catch((e) => { liste.textContent = ""; liste.appendChild(el("p", "mn-aide err", e.message)); });
      return z;
    }

    function afficherJours(viser) {
      jours.textContent = "";
      E.jours.forEach((j, i) => {
        if (!j.repas.length) return;                          // jour passé sans rien de noté
        const c = el("section", "mn-jour" + (j.aujourd_hui ? " auj" : "") + (j.passe ? " passe" : "")), t = el("div", "mn-jour-tete");
        t.appendChild(el("h4", null, JOURS[i].charAt(0).toUpperCase() + JOURS[i].slice(1) + " " + date(j.jour).getDate()));
        if (j.charge) t.appendChild(el("span", "mn-charge", j.charge + (j.seances_min ? " · " + nb(j.seances_min) + " min" : "")));
        c.appendChild(t);
        j.repas.forEach((r) => c.appendChild(ligneRepas(j, r)));
        const o = j.objectif_kcal;
        if (j.prevu_kcal) c.appendChild(el("p", "mn-total", "Prévu : " + nb(j.prevu_kcal) + (o ? " kcal sur " + nb(o) : " kcal") + ", " + nb(j.prevu_proteines) + (j.objectif_proteines ? " g de protéines sur " + nb(j.objectif_proteines) : " g de protéines")));
        jours.appendChild(c);
      });
      if (!jours.childNodes.length) jours.appendChild(el("p", "mn-aide", "Rien de noté cette semaine-là."));
      const b = viser && [...jours.querySelectorAll("[data-cle]")].find((x) => x.dataset.cle === viser);
      if (b) b.focus();
    }

    // ---------------------------------------------------------------- À finir et à acheter
    function afficherBas() {
      bas.textContent = "";
      if (E.a_finir.length) {
        const z = el("section", "mn-bloc");
        z.appendChild(el("h4", null, "À finir cette semaine, pas encore dans le menu"));
        E.a_finir.forEach((x) => { const l = el("div", "mn-ligne"); l.appendChild(el("span", null, x.nom)); l.appendChild(el("small", null, masse(x.g) + ", avant le " + court(x.perime))); z.appendChild(l); });
        bas.appendChild(z);
      }
      const a = E.courses.articles;
      if (a.length) {
        const z = el("section", "mn-bloc");
        z.appendChild(el("h4", null, "À acheter (" + a.length + ")"));
        a.forEach((x) => { const l = el("div", "mn-ligne"); l.appendChild(el("span", null, x.nom)); l.appendChild(el("small", null, masse(x.g) + (x.note ? " · " + x.note : ""))); z.appendChild(l); });
        z.appendChild(el("p", "mn-aide", E.valide_le ? (E.courses.a_jour ? "Tout est dans ta liste de courses." : "Le menu a changé : ta liste de courses n'est pas encore à jour.") : "Rien n'est ajouté à ta liste de courses avant ta validation."));
        bas.appendChild(z);
      }
    }

    // ---------------------------------------------------------------- Volets : idées, goûts, recettes, réglages
    function volet(titre) { const d = el("details", "mn-volet"), c = el("div", "mn-volet-corps"); d.appendChild(el("summary", null, titre)); d.appendChild(c); d.corps = c; outils.appendChild(d); return d; }
    const vIdees = volet("Des idées de recettes par Navi"), vGouts = volet("Mes goûts et mes règles"), vRecettes = volet("Quelle recette pour quel repas"), vReglages = volet("Réglages du menu");

    const envie = el("input"), zoneIdees = el("div");
    envie.type = "text"; envie.maxLength = 120; envie.placeholder = "Une envie ? (facultatif)"; envie.setAttribute("aria-label", "Une envie, facultatif");
    const chercher = bouton("Demander à Navi", "mn-btn petit", async (b) => {
      b.disabled = true;
      try { afficherIdees(await api("/api/menu/idees", "POST", { envie: envie.value.trim() })); }
      catch (e) { b.disabled = false; zoneIdees.textContent = ""; zoneIdees.appendChild(el("p", "mn-aide err", e.message)); }
    });
    (function () {
      const l = el("div", "mn-rang");
      l.appendChild(envie); l.appendChild(chercher);
      vIdees.corps.appendChild(el("p", "mn-aide", "Navi invente la recette, le hub calcule ses valeurs avec sa base d'aliments. Rien n'est enregistré tant que tu ne gardes pas une idée."));
      vIdees.corps.appendChild(l); vIdees.corps.appendChild(zoneIdees);
    })();
    vIdees.addEventListener("toggle", () => { if (vIdees.open) lireIdees(); });
    async function lireIdees() {
      try { afficherIdees(await api("/api/menu/idees")); } catch (e) { zoneIdees.textContent = ""; zoneIdees.appendChild(el("p", "mn-aide err", e.message)); }
    }
    function afficherIdees(d) {
      clearTimeout(minuteurIdees);
      const enCours = d.etat === "en_cours";
      chercher.disabled = enCours;
      zoneIdees.textContent = "";
      if (enCours) {
        zoneIdees.appendChild(el("p", "mn-aide", "Navi cherche, cela peut prendre une minute ou deux…"));
        minuteurIdees = setTimeout(() => { if (vIdees.open && zone.offsetParent !== null) lireIdees(); }, RELIRE_MS);
        return;
      }
      if (d.message) zoneIdees.appendChild(el("p", "mn-aide", d.message));
      d.idees.forEach((i) => {
        const c = el("div", "mn-idee"), v = i.par_portion || {}, quoi = el("details");
        c.appendChild(el("b", "mn-plat", i.nom));
        c.appendChild(el("span", "mn-chiffres", parts(i.portions) + " · par portion : " + nb(v.kcal) + " kcal, " + nb(v.proteines) + " g de protéines"));
        if (i.inconnus && i.inconnus.length) c.appendChild(el("span", "mn-raisons", "Sans valeurs connues : " + i.inconnus.join(", ")));
        quoi.appendChild(el("summary", null, "Ingrédients et préparation"));
        const l = el("ul");
        i.ingredients.forEach((x) => l.appendChild(el("li", null, x.nom + ", " + nb(x.grammes) + " g")));
        quoi.appendChild(l); quoi.appendChild(el("p", null, i.preparation));
        c.appendChild(quoi);
        c.appendChild(bouton("Garder dans mes recettes", "mn-btn doux petit", async (b) => {
          b.disabled = true;
          try { await api("/api/recettes", "POST", { nom: i.nom, portions: i.portions, preparation: i.preparation, ingredients: i.ingredients }); b.textContent = "✓ Dans tes recettes"; charger(); if (options.apres) options.apres(); }
          catch (e) { b.disabled = false; b.textContent = "Réessayer (" + e.message + ")"; }
        }));
        zoneIdees.appendChild(c);
      });
    }

    function afficherGouts() {
      const z = vGouts.corps, p = E.preferences;
      if (z.contains(document.activeElement) && document.activeElement.value) return;       // saisie en cours : on n'efface rien
      z.textContent = "";
      z.appendChild(el("p", "mn-aide", "Ils viennent de ta note « " + p.chemin + " ». Elle est à toi : le hub la lit et n'y ajoute une ligne que si tu le demandes."));
      GOUTS.forEach((g) => {
        const l = el("div", "mn-gout"), v = p[g[0]];
        l.appendChild(el("b", null, g[1]));
        l.appendChild(el("span", null, g[0] === "regle" ? (p.regles ? pl(p.regles, "règle") : "aucune") : v.length ? v.join(", ") : "rien de noté"));
        z.appendChild(l);
      });
      if (p.refuse.length) z.appendChild(el("p", "mn-aide", "Compris comme refusé si l'un de ces mots est dans le nom d'une recette ou d'un ingrédient. En cas d'allergie, relis toujours les ingrédients."));
      const l = el("div", "mn-rang"), s = el("select"), i = el("input");
      s.setAttribute("aria-label", "Genre de préférence");
      GOUTS.forEach((g) => { const o = el("option", null, g[1]); o.value = g[0]; s.appendChild(o); });
      i.type = "text"; i.maxLength = 160; i.placeholder = "Par exemple : céleri"; i.setAttribute("aria-label", "Préférence à ajouter");
      const ok = bouton("Ajouter à ma note", "mn-btn doux petit", (b) => {
        const texte = i.value.trim();
        if (!texte) { i.focus(); return; }
        agir(b, () => { return api("/api/menu/preference", "POST", { genre: s.value, texte: texte }).then((d) => { i.value = ""; return d; }); },
          (d) => d.ajoutee ? "Ajouté à ta note nutrition. Le menu déjà composé ne change pas : relance-le si besoin." : "C'était déjà dans ta note.");
      });
      i.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); ok.click(); } });
      l.appendChild(s); l.appendChild(i); l.appendChild(ok);
      z.appendChild(l);
      if (options.ouvrirNote) z.appendChild(bouton("Ouvrir la note", "mn-lien", () => options.ouvrirNote(p.chemin)));
    }

    function afficherRecettes() {
      const z = vRecettes.corps;
      z.textContent = "";
      if (!E.recettes.length) { z.appendChild(el("p", "mn-aide", "Aucune recette pour l'instant.")); return; }
      z.appendChild(el("p", "mn-aide", "Décoche tout pour qu'une recette ne soit jamais proposée (une base, un dessert)."));
      E.recettes.forEach((r) => {
        const l = el("fieldset", "mn-recette");
        l.appendChild(el("legend", null, r.nom + (r.vide ? " (sans ingrédient)" : r.refus ? " (écartée : " + r.refus + ")" : "")));
        Object.keys(E.repas).forEach((k) => {
          const c = el("label", "mn-case"), i = el("input");
          i.type = "checkbox"; i.checked = r.repas.includes(k);
          i.addEventListener("change", async () => {
            const voulus = r.repas.filter((x) => x !== k).concat(i.checked ? [k] : []);
            try { r.repas = (await api("/api/menu/recettes/" + r.id, "PUT", { repas: voulus })).repas; }
            catch (e) { i.checked = !i.checked; message(e.message, true); }
          });
          c.appendChild(i); c.appendChild(document.createTextNode(E.repas[k]));
          l.appendChild(c);
        });
        z.appendChild(l);
      });
    }

    function afficherReglages() {
      const z = vReglages.corps, r = E.reglages, champs = {};
      z.textContent = "";
      const f = el("fieldset", "mn-recette");
      f.appendChild(el("legend", null, "Repas à prévoir, avec leur part de l'objectif du jour"));
      Object.keys(E.repas).forEach((k) => {
        const l = el("div", "mn-part"), c = el("label", "mn-case"), i = el("input"), n = el("input");
        i.type = "checkbox"; i.checked = r.repas.includes(k);
        n.type = "number"; n.min = "5"; n.max = "60"; n.step = "1"; n.value = r["part_" + k]; n.setAttribute("aria-label", "Part du repas « " + E.repas[k] + " », en %");
        c.appendChild(i); c.appendChild(document.createTextNode(E.repas[k]));
        l.appendChild(c); l.appendChild(n); l.appendChild(el("span", null, "%"));
        f.appendChild(l);
        champs[k] = [i, n];
      });
      z.appendChild(f);
      const champ = (texte, i) => { const l = el("label", "mn-champ", texte); l.appendChild(i); z.appendChild(l); return i; };
      const pour = el("input"); pour.type = "number"; pour.min = "1"; pour.max = "4"; pour.value = r.cuisiner_pour;
      champ("Un plat cuisiné sert à combien de repas (restes compris)", pour);
      const auto = el("input"), ca = el("label", "mn-case");
      auto.type = "checkbox"; auto.checked = r.auto;
      ca.appendChild(auto); ca.appendChild(document.createTextNode("Préparer tout seul le menu de la semaine suivante et me prévenir (les courses attendent ma validation)"));
      z.appendChild(ca);
      const jour = el("select"), heure = el("input");
      JOURS.forEach((j, i) => { const o = el("option", null, j); o.value = i; jour.appendChild(o); });
      jour.value = r.jour_auto; heure.type = "time"; heure.value = r.heure_auto;
      champ("Jour de préparation", jour); champ("Heure", heure);
      z.appendChild(bouton("Enregistrer", "mn-btn petit", (b) => agir(b, () => {
        const corps = { repas: Object.keys(champs).filter((k) => champs[k][0].checked), cuisiner_pour: Number(pour.value), auto: auto.checked, jour_auto: Number(jour.value), heure_auto: heure.value };
        Object.keys(champs).forEach((k) => { corps["part_" + k] = Number(champs[k][1].value); });
        return api("/api/menu/reglages", "PUT", corps);
      }, "Réglages enregistrés.")));
    }
    // Un volet ouvert n'est pas refait à chaque relecture (cases en cours de saisie) : seulement à l'ouverture.
    vGouts.addEventListener("toggle", () => { if (vGouts.open && E) afficherGouts(); });
    vRecettes.addEventListener("toggle", () => { if (vRecettes.open && E) afficherRecettes(); });
    vReglages.addEventListener("toggle", () => { if (vReglages.open && E) afficherReglages(); });

    function afficher() {
      entete();
      // Panneau « Changer » ouvert pendant la relecture de Navi : on le laisse tranquille.
      if (!(ouvert && jours.querySelector(".mn-panneau") && jours.contains(document.activeElement) && E.navi.etat === "en_cours")) afficherJours();
      afficherBas();
      if (vGouts.open) afficherGouts();
    }
    return { charger };
  }

  window.MenuSemaine = { monter };

  // Carte du hub complet (Cuisine, page Menu). Sur le téléphone, m.js appelle monter().
  const carte = document.getElementById("menu-corps");
  if (!carte || !window.HubNav) return;
  const m = monter(carte, {
    ouvrirNote: (chemin) => { window.HubNav.aller("notes", "notes"); if (window.HubObsidian) window.HubObsidian.ouvrir(chemin); },
    apres: () => { if (window.HubCourses) window.HubCourses.rafraichir(); },
  });
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "cuisine" && e.detail.page === "menu") m.charger(); });
})();
