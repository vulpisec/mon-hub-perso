/* navi_argent.js — carte « Navi et ton argent » (lot 73). API : /api/navi/argent.
   Deux tâches à cocher, un bouton pour ranger tout de suite, et ce qui reste sans catégorie, avec la raison
   et une liste pour choisir soi-même (lot 80).
   Ce que Navi a fait, avec « Annuler », est dans la carte « Navi travaille seule ». */
(function () {
  "use strict";
  const carte = document.getElementById("navi-argent-card");
  if (!carte) return;
  const API = "/api/navi/argent";
  const el = (id) => document.getElementById("ng-" + id);

  carte.innerHTML =
    '<div class="card-head">' +
      '<div class="tag" style="background:color-mix(in srgb,var(--finance) 15%,transparent);color:var(--finance)">€</div>' +
      '<h3>Navi et ton argent</h3><span class="sub" id="ng-sub">…</span>' +
    '</div>' +
    '<div class="navi-reglages">' +
      '<label class="navi-coche"><input type="checkbox" id="ng-ranger"> Ranger les dépenses sans catégorie</label>' +
      '<label class="navi-coche"><input type="checkbox" id="ng-abonnements"> Suivre les abonnements qu\'elle repère et leurs changements de prix</label>' +
      '<p class="sys-aide navi-diag">Une fois par heure, de 8 h à 21 h. Le hub reprend d\'abord tes règles et ce que tu as déjà rangé ; pour un nouveau commerçant, ' +
        'Navi choisit dans tes catégories, si elle est joignable. Si tu annules, elle ne recommence pas. ' +
        '<span id="ng-sort"></span> Elle ne paie, ne vire et ne résilie jamais rien.</p>' +
      '<button type="button" class="inv-add" id="ng-maintenant">Ranger maintenant</button>' +
    '</div>' +
    '<p class="sys-aide" id="ng-dernier"></p>' +
    '<div class="doc-msg" id="ng-msg" role="status"></div>' +
    '<div id="ng-restes"></div>';

  // Pourquoi une dépense reste sans catégorie : [titre, explication]. L'ordre est celui de la page.
  const RAISONS = {
    inconnu: ["Navi ne sait pas", "Elle ne reconnaît pas le commerçant, ou aucune de tes catégories ne va. Choisis ici, ou ajoute la catégorie qui manque dans Finance : elle réessaiera."],
    attente: ["Pas encore demandé à Navi", "Touche « Ranger maintenant », ou attends le prochain passage."],
    virement: ["Virements, chèques et retraits", "Le relevé ne dit pas à quoi l'argent a servi, donc Navi ne devine pas. Si la même somme arrive sur un autre de tes comptes, sans doute possible, le hub range le virement tout seul. Pour le reste, choisis une catégorie, ou « Virement vers mon compte » si l'argent est resté à toi : il sort alors des dépenses et des budgets."],
    intermediaire: ["PayPal, Amazon et autres", "Le relevé ne dit pas ce que tu as acheté."],
    choix: ["Au cas par cas", "Tu as rangé une partie de ces opérations : ce nom recouvre plusieurs choses, rien ne se fait tout seul."],
    annule: ["Annulé par toi", "Navi ne les range plus tant que tu n'as pas choisi."],
    sans_libelle: ["Sans libellé", "Le relevé ne donne aucun nom."],
    recu: ["Virements reçus", "Ils comptent comme des revenus. Choisis « Virement depuis mon compte » si l'argent revient d'un de tes livrets : il sort alors des revenus. Quand les deux relevés sont importés et qu'il n'y a pas de doute, le hub le fait tout seul."],
  };

  function message(texte, genre) {
    el("msg").textContent = texte || "";
    el("msg").className = "doc-msg" + (genre ? " " + genre : "");
  }
  async function appel(methode, chemin, corps) {
    const r = await fetch(API + (chemin || ""), corps === undefined ? { method: methode } :
      { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Le hub a répondu " + r.status + ".");
    return d;
  }
  const pluriel = (n, mot) => n + " " + mot + (n > 1 ? "s" : "");
  function bilan(b) {
    return pluriel(b.rangees, "dépense") + (b.rangees > 1 ? " rangées, " : " rangée, ") + pluriel(b.abonnements, "abonnement") + " ajouté" + (b.abonnements > 1 ? "s" : "") + " ou corrigé" + (b.abonnements > 1 ? "s" : "") +
      (b.virements ? ", " + pluriel(b.virements, "virement") + " entre tes comptes" : "") +
      (b.sans_reponse ? ", " + pluriel(b.sans_reponse, "commerçant") + " que Navi ne reconnaît pas" : "") +
      (b.attente ? ", " + pluriel(b.attente, "commerçant") + " en attente" : "") +
      (b.modele ? "." : ". Navi n'a pas répondu" + (b.cause ? " : " + b.cause.replace(/\.$/, "") : "") + ". Les commerçants en attente seront redemandés au prochain passage.");
  }
  const euros = (v) => v.toLocaleString("fr-FR", { style: "currency", currency: "EUR" });
  function noeud(balise, classe, texte) {
    const n = document.createElement(balise);
    if (classe) n.className = classe;
    if (texte) n.textContent = texte;
    return n;
  }
  const jour = (iso) => iso.split("-").reverse().join("/");
  function ligne(reste, d) {
    const l = noeud("div", "ng-ligne"), qui = noeud("div", "ng-qui"), choix = noeud("select", "inv-input"), ok = noeud("button", "inv-add", "Ranger");
    const recu = reste.raison === "recu", compte = noeud("span"), coches = [], comptes = d.comptes.filter((c) => c.id !== reste.compte);
    const nomCompte = (id) => (d.comptes.find((c) => c.id === id) || {}).nom || "";
    qui.append(noeud("b", "", reste.nom + (reste.plusieurs ? " (" + nomCompte(reste.compte) + ")" : "")), compte);
    comptes.forEach((c) => {
      const n = reste.operations.filter((o) => o.face === c.id).length;
      if (n) qui.append(noeud("span", "ng-face", "La même somme " + (recu ? "part de" : "arrive sur") + " « " + c.nom + " » pour " + n + " sur " + reste.nombre + "."));
    });
    choix.setAttribute("aria-label", "Où ranger " + reste.nom);
    choix.append(new Option("Choisir…", ""));
    const groupe = (titre, liste, cle, avant) => {
      const g = document.createElement("optgroup");
      g.label = titre;
      liste.forEach((c) => g.append(new Option(avant + c.nom, cle + c.id)));
      choix.append(g);
      return g;
    };
    const gComptes = !comptes.length ? null : groupe(recu ? "Virement depuis mon compte" : "Virement vers mon compte", comptes, "v", recu ? "← " : "→ ");
    const doubles = reste.operations.filter((o) => o.face).length;
    if (doubles && gComptes) gComptes.prepend(new Option((recu ? "← " : "→ ") + "D'après les relevés (" + doubles + ")", "f"));
    if (recu) groupe("Revenu", [{ id: "", nom: "Vrai revenu (salaire, remboursement…)" }], "r", "");
    else if (d.categories.length) groupe("Dépense", d.categories, "c", "");
    ok.type = "button";
    const outils = noeud("div", "ng-outils"), bouton = (texte, garde) => {
      const b = noeud("button", "obs-bt", texte);
      b.type = "button";
      b.addEventListener("click", () => { coches.forEach((c, i) => { c.checked = garde(reste.operations[i]); }); maj(); });
      outils.append(b);
      return b;
    };
    bouton("Tout cocher", () => true);
    bouton("Tout décocher", () => false);
    const seules = bouton("", (o) => "v" + o.face === choix.value);
    const pris = () => coches.filter((c, i) => c.checked && (choix.value !== "f" || reste.operations[i].face)).map((c) => Number(c.value));
    const maj = () => {
      const ids = pris(), somme = reste.operations.filter((o) => ids.includes(o.id)).reduce((n, o) => n + o.montant, 0);
      compte.textContent = (ids.length < coches.length ? ids.length + " sur " : "") + pluriel(coches.length, "opération") + ", " + euros(somme);
      ok.disabled = !choix.value || !ids.length;
      const c = choix.value[0] === "v" ? Number(choix.value.slice(1)) : null, n = reste.operations.filter((o) => o.face === c).length;
      seules.hidden = !c || !n || n === coches.length;
      if (!seules.hidden) seules.textContent = "Cocher seulement les " + n + " de « " + nomCompte(c) + " »";
    };
    const detail = noeud("details", "ng-ops");
    detail.dataset.nom = reste.raison[0] + reste.compte + reste.nom;
    detail.append(noeud("summary", "", "Voir les opérations"), outils);
    reste.operations.forEach((o) => {
      const lab = noeud("label"), c = noeud("input");
      c.type = "checkbox"; c.checked = true; c.value = o.id;
      c.addEventListener("change", maj);
      coches.push(c);
      lab.append(c, noeud("span", "", jour(o.date) + " · " + (o.libelle || "sans libellé")), noeud("b", "", euros(o.montant)));
      detail.append(lab);
    });
    choix.addEventListener("change", () => {
      if (choix.value === "f") coches.forEach((c, i) => { c.checked = !!reste.operations[i].face; });
      maj();
    });
    maj();
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      const ids = pris(), corps = { mouvements: ids, laisses: reste.mouvements.filter((i) => !ids.includes(i)) };
      if (choix.value === "r") corps.revenu = true;
      else if (choix.value === "f") corps.releves = true;
      else corps[choix.value[0] === "v" ? "compte_id" : "categorie_id"] = Number(choix.value.slice(1));
      try {
        const r = await appel("POST", "/choisir", corps);
        if (corps.laisses.length && !corps.releves) aOuvrir = recu ? "recu" : "choix";
        afficher(r);
        message("Fait : " + r.fait.texte + "." + (r.fait.suit ? " Les prochaines opérations de ce nom suivront." : ""), "ok");
        if (r.fait.action) boutonAnnuler(r.fait.action);
        else boutonAnnuler(null, ids.concat(corps.laisses));
      } catch (e) { message(e.message, "err"); maj(); }
    });
    l.append(qui, choix, ok, detail);
    return l;
  }
  let aOuvrir = "";
  function boutonAnnuler(action, revenus) {
    const b = noeud("button", "obs-bt ng-annuler", "↩ Annuler");
    b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        if (revenus) {
          afficher(await appel("POST", "/choisir", { mouvements: revenus, revenu: false }));
          message("Annulé : tout est comme avant.", "ok");
          return;
        }
        const r = await fetch("/api/navi/faits/" + action + "/annuler", { method: "POST" }), d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Le hub a répondu " + r.status + ".");
        afficher(await appel("GET"));
        message("Annulé : tout est comme avant.", "ok");
      } catch (e) { message(e.message, "err"); }
    });
    el("msg").append(" ", b);
  }
  function afficherRestes(d) {
    const zone = el("restes"), ouverts = new Set([...zone.querySelectorAll("details[open]")].map((x) => x.dataset.raison)), premier = !zone.dataset.vu;
    const noms = new Set([...zone.querySelectorAll(".ng-ops[open]")].map((x) => x.dataset.nom));
    if (aOuvrir) { ouverts.add(aOuvrir); aOuvrir = ""; }
    zone.replaceChildren();
    if (!d.choix && d.sans_categorie) zone.append(noeud("p", "sys-aide", "Navi n'a aucune catégorie à choisir : crées-en dans Finance (« Autres » ne compte pas)."));
    Object.keys(RAISONS).forEach((k) => {
      const liste = d.restes.concat(d.recus).filter((x) => x.raison === k);
      if (!liste.length) return;
      const bloc = noeud("details", "ng-bloc");
      bloc.dataset.raison = k;
      bloc.open = premier ? !zone.children.length : ouverts.has(k);
      bloc.append(noeud("summary", "", RAISONS[k][0] + " : " + pluriel(liste.reduce((n, x) => n + x.nombre, 0), k === "recu" ? "opération" : "dépense")), noeud("p", "sys-aide", RAISONS[k][1]));
      liste.forEach((x) => bloc.append(ligne(x, d)));
      bloc.querySelectorAll(".ng-ops").forEach((x) => { x.open = noms.has(x.dataset.nom) || (k === "choix" && noms.has("v" + x.dataset.nom.slice(1))); });
      zone.append(bloc);
      zone.dataset.vu = "1";
    });
    if (d.vrais_revenus.length) {
      const bloc = noeud("details", "ng-bloc");
      bloc.dataset.raison = "vrais";
      bloc.open = ouverts.has("vrais");
      bloc.append(noeud("summary", "", "Vrais revenus : " + pluriel(d.vrais_revenus.length, "nom")), noeud("p", "sys-aide", "Ces virements reçus restent dans tes revenus."));
      d.vrais_revenus.forEach((x) => {
        const l = noeud("div", "ng-ligne"), qui = noeud("div", "ng-qui"), b = noeud("button", "obs-bt", "Remettre à trier");
        b.type = "button";
        qui.append(noeud("b", "", x.nom), noeud("span", "", pluriel(x.mouvements.length, "opération")));
        b.addEventListener("click", async () => {
          b.disabled = true;
          try { afficher(await appel("POST", "/choisir", { mouvements: x.mouvements, revenu: false })); message("Remis à trier.", "ok"); }
          catch (e) { message(e.message, "err"); b.disabled = false; }
        });
        l.append(qui, b);
        bloc.append(l);
      });
      zone.append(bloc);
    }
    if (d.regles.length) {
      const bloc = noeud("details", "ng-bloc");
      bloc.dataset.raison = "regles";
      bloc.open = ouverts.has("regles");
      bloc.append(noeud("summary", "", "Reconnus comme tes comptes : " + d.regles.length), noeud("p", "sys-aide", "Les prochains virements vers ces noms sortent tout seuls des dépenses, et ceux qui en viennent, des revenus."));
      d.regles.forEach((x) => {
        const l = noeud("div", "ng-ligne"), qui = noeud("div", "ng-qui"), b = noeud("button", "obs-bt", "Oublier");
        b.type = "button";
        qui.append(noeud("b", "", x.motif), noeud("span", "", (x.sens === "depuis" ? "← " : "→ ") + x.compte));
        b.addEventListener("click", async () => {
          b.disabled = true;
          try { afficher(await appel("DELETE", "/virements/" + x.id)); message("Oublié. Les virements déjà sortis ne changent pas.", "ok"); }
          catch (e) { message(e.message, "err"); b.disabled = false; }
        });
        l.append(qui, b);
        bloc.append(l);
      });
      zone.append(bloc);
    }
  }
  function afficher(d) {
    afficherRestes(d);
    el("sort").textContent = d.tout ? "Claude gère tout Navi : les noms des commerçants et les montants partent en ligne." : "Rien ne part en ligne.";
    ["ranger", "abonnements"].forEach((k) => { el(k).checked = d.reglages[k]; });
    el("sub").textContent = d.pause ? "en pause" : d.sans_categorie ? pluriel(d.sans_categorie, "dépense") + " sans catégorie" : "tout est rangé";
    el("maintenant").disabled = d.pause;
    el("dernier").textContent = d.dernier ? "Dernier passage le " + d.dernier.quand + " : " + bilan(d.dernier) : "Aucun passage pour l'instant.";
  }
  async function charger() {
    try { afficher(await appel("GET")); } catch (e) { el("sub").textContent = "illisible"; message(e.message, "err"); }
  }
  ["ranger", "abonnements"].forEach((k) => el(k).addEventListener("change", async () => {
    try { afficher(await appel("PUT", "", { [k]: el(k).checked })); message("Réglage enregistré.", "ok"); }
    catch (e) { el(k).checked = !el(k).checked; message(e.message, "err"); }
  }));
  el("maintenant").addEventListener("click", async () => {
    el("maintenant").disabled = true;
    message("Navi range… Une minute ou deux si elle doit réfléchir.");
    try { const d = await appel("POST", "/ranger"); afficher(d); message(bilan(d.bilan), "ok"); }
    catch (e) { message(e.message, "err"); el("maintenant").disabled = false; }
  });

  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "navi" && e.detail.page === "seule") charger(); });
})();
