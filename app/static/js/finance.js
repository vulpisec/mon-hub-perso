/* =========================================================
   MODULE FINANCE — lot 33 (refonte)
   Bilan (mois / année), mouvements (recherche, filtres, modification, virements),
   comptes (solde calculé, patrimoine, virements) et projets, budgets et règles,
   abonnements, import du relevé bancaire (OFX, CAMT, MT940, QIF, XLSX, CSV).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);

  const MOIS_NOMS = ["janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
  const MOIS_COURTS = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"];
  const TYPES_COMPTE = { courant: "Compte courant", epargne: "Épargne", investissement: "Investissement",
    credit: "Crédit", especes: "Espèces" };
  const FREQ = { 1: "par mois", 2: "tous les 2 mois", 3: "par trimestre", 6: "par semestre", 12: "par an" };

  const maintenant = new Date();
  const AUJ = maintenant.toISOString().slice(0, 10);
  const etat = {
    onglet: "bilan",
    vue: "mois", unite: "euro", annee: maintenant.getFullYear(), mois: maintenant.getMonth() + 1,
    budget: { annee: maintenant.getFullYear(), mois: maintenant.getMonth() + 1 },
    offset: 0, comptes: [], categories: [], cache: {}, apercu: null,
  };

  // ---- Utilitaires ----
  function euro(v, signe) {
    const t = Math.abs(v).toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €";
    if (signe) return (v > 0 ? "+" : v < 0 ? "−" : "") + t;
    return (v < 0 ? "−" : "") + t;
  }
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function escA(s) { return esc(s).replace(/"/g, "&quot;"); }
  function dateFr(iso, court) {
    return new Date(iso + "T00:00:00").toLocaleDateString("fr-FR",
      court ? { day: "numeric", month: "short" } : { day: "numeric", month: "short", year: "numeric" });
  }
  function msg(zone, t, type) { const z = $(zone); if (!z) return; z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function message(t, type) { msg("fin-msg", t, type); }
  async function appel(url, methode, corps) {
    const opt = { method: methode || "GET" };
    if (corps instanceof FormData) opt.body = corps;
    else if (corps !== undefined) { opt.headers = { "Content-Type": "application/json" }; opt.body = JSON.stringify(corps); }
    const r = await fetch(url, opt);
    let d = null;
    try { d = await r.json(); } catch (e) { /* vide */ }
    if (!r.ok) throw new Error((d && d.detail) || "Erreur " + r.status);
    return d;
  }
  function options(liste, valeur, vide) {
    return (vide !== undefined ? '<option value="">' + esc(vide) + "</option>" : "") +
      liste.map((x) => '<option value="' + x.id + '"' + (String(x.id) === String(valeur) ? " selected" : "") + ">" + esc(x.nom) + "</option>").join("");
  }
  function comptesActifs() { return etat.comptes.filter((c) => !c.archive); }
  function compteDefaut() { const c = etat.comptes.find((x) => x.defaut); return c ? c.id : ""; }

  // ---------------------------------------------------------------- Référentiels (comptes, catégories)
  async function chargerReferentiels() {
    try {
      const [comptes, cats] = await Promise.all([appel("/api/finance/comptes"), appel("/api/finance/categories")]);
      etat.comptes = comptes; etat.categories = cats;
    } catch (e) { return; }
    const actifs = comptesActifs(), def = compteDefaut();
    [["fin-dep-compte"], ["fin-rev-compte"], ["fv-de"], ["fi-compte"]].forEach(([id]) => {
      const s = $(id), v = s.value || def;
      s.innerHTML = options(actifs, v);
    });
    const vers = $("fv-vers"), vv = vers.value;
    vers.innerHTML = options(actifs, vv || (actifs.find((c) => c.id !== def) || {}).id);
    [["fm-compte", "Tous les comptes"], ["fin-bilan-compte", "Tous les comptes"]].forEach(([id, vide]) => {
      const s = $(id), v = s.value;
      s.innerHTML = options(etat.comptes, v, vide);
    });
    $("fin-prj-comptes").innerHTML = casesComptes(comptesCoches($("fin-prj-comptes")));
    const dc = $("fin-dep-cat").value;
    $("fin-dep-cat").innerHTML = options(etat.categories, dc, "Sans catégorie (règles)");
    const fc = $("fm-cat").value;
    $("fm-cat").innerHTML = '<option value="">Toutes les catégories</option><option value="sans">Sans catégorie</option>' +
      options(etat.categories, fc);
    if (fc) $("fm-cat").value = fc;
    const rc = $("fr-cat").value;
    $("fr-cat").innerHTML = options(etat.categories, rc);
    const total = comptes_total();
    $("fin-sub").textContent = etat.comptes.length ? "Patrimoine : " + euro(total) : "";
  }
  function comptes_total() { return etat.comptes.reduce((s, c) => s + c.solde, 0); }

  // ---------------------------------------------------------------- Onglets
  const CHARGEURS = {
    bilan: () => rafraichir(),
    mouvements: () => chargerMouvements(true),
    comptes: () => { chargerPatrimoine(); rendreComptes(); chargerProjets(); },
    budgets: () => { chargerBudgets(); chargerRegles(); chargerMoisRegles(); },
    abonnements: () => chargerAbonnements(),
    import: () => { chargerImports(); },
  };
  function afficherOnglet(v) {
    etat.onglet = v;
    $("fin-onglets").querySelectorAll("button").forEach((b) => {
      const a = b.getAttribute("data-v") === v;
      b.classList.toggle("actif", a); b.setAttribute("aria-selected", a ? "true" : "false");
    });
    document.querySelectorAll("#fin-card .fin-vue").forEach((s) => { s.hidden = s.id !== "fin-v-" + v; });
    message("");
    CHARGEURS[v]();
  }
  async function toutRafraichir() {
    await chargerReferentiels();
    CHARGEURS[etat.onglet]();
  }

  // ---------------------------------------------------------------- Bilan
  function valeurCat(montant, total) {
    if (etat.unite === "euro") return euro(montant);
    return (total > 0 ? (montant / total * 100).toFixed(1) : "0") + " %";
  }
  function renderResume(rev, dep, solde) {
    const couleurSolde = solde >= 0 ? "var(--frigo)" : "var(--sport)";
    $("fin-resume").innerHTML =
      '<div class="r"><div class="k">Revenus</div><div class="v" style="color:var(--frigo)">' + euro(rev) + "</div></div>" +
      '<div class="r"><div class="k">Dépenses</div><div class="v" style="color:var(--sport)">' + euro(dep) + "</div></div>" +
      '<div class="r"><div class="k">Solde</div><div class="v" style="color:' + couleurSolde + '">' + euro(solde, true) + "</div></div>";
  }
  function renderDonut(cats, total) {
    const donut = $("fin-donut"), centre = $("fin-donut-center");
    if (!cats.length || total <= 0) {
      donut.style.background = "var(--line)";
      centre.innerHTML = "<b>" + euro(0) + "</b><span>dépensé</span>";
      return;
    }
    let deg = 0;
    const segs = cats.map((c) => { const part = c.montant / total * 360; const s = c.couleur + " " + deg + "deg " + (deg + part) + "deg"; deg += part; return s; });
    donut.style.background = "conic-gradient(" + segs.join(",") + ")";
    centre.innerHTML = "<b>" + euro(total) + "</b><span>dépensé</span>";
  }
  function renderLegende(targetId, cats, total) {
    const z = $(targetId);
    if (!cats.length) { z.innerHTML = '<div class="empty">Aucune dépense sur cette période.</div>'; return; }
    z.innerHTML = cats.map((c) => {
      const b = c.budget ? '<span class="fin-budget-mini ' + (c.budget_depasse ? "depasse" : c.budget_pourcent >= 80 ? "attention" : "") +
        '" title="Budget : ' + euro(c.budget) + '">' + c.budget_pourcent + " %</span>" : "";
      return '<div class="f"><i class="sw" style="background:' + c.couleur + '"></i>' + esc(c.nom) + b +
        '<span class="amt">' + valeurCat(c.montant, total) + "</span></div>";
    }).join("");
  }
  function renderBarsAnnee(parMois) {
    let max = 0;
    parMois.forEach((m) => { max = Math.max(max, m.revenus, m.depenses); });
    if (max <= 0) max = 1;
    let bars = '<div class="year-bars">';
    parMois.forEach((m) => {
      const titre = MOIS_NOMS[m.mois - 1] + " — revenus " + euro(m.revenus) + ", dépenses " + euro(m.depenses);
      bars += '<div class="ymonth" title="' + titre + '">' +
        '<div class="yb" style="height:' + (m.revenus / max * 100).toFixed(1) + '%;background:var(--frigo)"></div>' +
        '<div class="yb" style="height:' + (m.depenses / max * 100).toFixed(1) + '%;background:var(--sport)"></div></div>';
    });
    bars += '</div><div class="year-labels">' + MOIS_COURTS.map((m) => "<span>" + m + "</span>").join("") + "</div>";
    $("fin-bars").innerHTML = bars;
  }
  function majPeriode() {
    $("fin-periode").textContent = etat.vue === "mois" ? MOIS_NOMS[etat.mois - 1] + " " + etat.annee : String(etat.annee);
    $("fin-vue-mois").style.display = etat.vue === "mois" ? "" : "none";
    $("fin-vue-annee").style.display = etat.vue === "annee" ? "" : "none";
  }
  async function rafraichir() {
    majPeriode();
    const compte = $("fin-bilan-compte").value;
    const q = "annee=" + etat.annee + (compte ? "&compte_id=" + compte : "");
    try {
      if (etat.vue === "mois") {
        const d = await appel("/api/finance/mois?" + q + "&mois=" + etat.mois);
        renderResume(d.revenus_total, d.depenses_total, d.solde);
        renderDonut(d.categories, d.depenses_total);
        renderLegende("fin-legende", d.categories, d.depenses_total);
        const tout = d.depenses.concat(d.revenus).sort((a, b) => (b.date_op + b.id).localeCompare(a.date_op + a.id));
        $("fin-detail").innerHTML = "<h4>Mouvements du mois</h4>" + (tout.length
          ? '<div class="list">' + tout.map(ligneMouvement).join("") + "</div>"
          : '<div class="empty">Aucun mouvement ce mois-ci.</div>');
      } else {
        const d = await appel("/api/finance/annee?" + q);
        renderResume(d.revenus_total, d.depenses_total, d.solde);
        renderBarsAnnee(d.par_mois);
        renderLegende("fin-legende-annee", d.categories, d.depenses_total);
        $("fin-detail").innerHTML = "";
      }
    } catch (e) { message("Impossible de charger la période : " + e.message, "err"); }
  }
  function reculer() { if (etat.vue === "mois") { etat.mois--; if (etat.mois < 1) { etat.mois = 12; etat.annee--; } } else etat.annee--; rafraichir(); }
  function avancer() { if (etat.vue === "mois") { etat.mois++; if (etat.mois > 12) { etat.mois = 1; etat.annee++; } } else etat.annee++; rafraichir(); }

  async function ajouter(type) {
    const p = type === "depense" ? "dep" : "rev";
    const montant = $("fin-" + p + "-montant").value;
    if (montant === "" || parseFloat(montant) <= 0) { message("Indique un montant.", "err"); return; }
    const corps = { type: type, montant: parseFloat(montant), libelle: $("fin-" + p + "-lib").value.trim(),
      date_op: $("fin-" + p + "-date").value, compte_id: $("fin-" + p + "-compte").value || null };
    if (type === "depense") corps.categorie_id = $("fin-dep-cat").value || null;
    try {
      const r = await appel("/api/finance/mouvements", "POST", corps);
      $("fin-" + p + "-montant").value = ""; $("fin-" + p + "-lib").value = "";
      const cat = type === "depense" && !corps.categorie_id && r.categorie_id ? etat.categories.find((c) => c.id === r.categorie_id) : null;
      message((type === "depense" ? "Dépense" : "Revenu") + " ajouté" + (type === "depense" ? "e" : "") + (cat ? ", rangée dans « " + cat.nom + " » par une règle." : "."), "ok");
      await toutRafraichir();
    } catch (e) { message(e.message, "err"); }
  }

  // ---------------------------------------------------------------- Lignes de mouvements (Bilan et Mouvements)
  // Le mois où une opération compte (salaire ou loyer de fin de mois : le mois suivant).
  function moisDe(m, n) { const d = new Date(m.date_op + "T00:00:00"); d.setDate(1); d.setMonth(d.getMonth() + n); return d; }
  function nomMois(d) { return MOIS_NOMS[d.getMonth()].toLowerCase() + " " + d.getFullYear(); }
  function decalage(m) {
    if (!m.mois_compte) return 0;
    const d = moisDe(m, 0), a = m.mois_compte.split("-").map(Number);
    return a[0] * 12 + a[1] - d.getFullYear() * 12 - d.getMonth() - 1;
  }
  function badgeMois(m) { return m.mois_compte ? '<span class="fin-badge">compté en ' + nomMois(moisDe(m, decalage(m))) + "</span>" : ""; }
  function ligneMouvement(m) {
    const cle = (m.type === "virement" ? "v" : "m") + m.id;
    etat.cache[cle] = m;
    let titre, meta, classe;
    if (m.type === "virement") {
      classe = "virement";
      titre = m.libelle || "Virement";
      meta = esc(m.de_compte_nom) + " → " + esc(m.vers_compte_nom);
    } else {
      classe = m.type;
      titre = m.libelle || (m.type === "revenu" ? "Revenu" : m.categorie_nom);
      meta = (m.type === "depense" ? '<span style="color:' + m.couleur + '">●</span> ' + esc(m.categorie_nom) + " · " : "") + esc(m.compte_nom || "");
      if (m.importe) meta += ' · <span class="fin-badge">relevé</span>';
      if (m.recurrence_id) meta += ' · <span class="fin-badge">récurrente</span>';
      if (m.mois_compte) meta += " · " + badgeMois(m);
      if (m.note) meta += " · " + esc(m.note);
    }
    const montant = m.type === "virement" ? euro(m.montant) : euro(m.type === "revenu" ? m.montant : -m.montant, true);
    return '<div class="row fin-ligne" data-cle="' + cle + '"><div class="fin-ligne-texte">' +
      '<div class="name">' + esc(titre) + "</div>" +
      '<div class="meta">' + dateFr(m.date_op) + " · " + meta + "</div></div>" +
      '<div class="inv-right"><span class="fin-montant ' + classe + '">' + montant + "</span>" +
      '<button class="icon-btn" data-edit="' + cle + '" title="Modifier">✎</button></div></div>';
  }

  function formMouvement(m) {
    const cle = "m" + m.id;
    return '<div class="fin-edit" data-form="' + cle + '">' +
      '<input class="inv-input" type="date" data-c="date_op" value="' + m.date_op + '" aria-label="Date">' +
      '<input class="inv-input" type="number" step="0.01" min="0" data-c="montant" value="' + m.montant + '" aria-label="Montant">' +
      '<select class="inv-input" data-c="type" aria-label="Type"><option value="depense"' + (m.type === "depense" ? " selected" : "") + '>Dépense</option><option value="revenu"' + (m.type === "revenu" ? " selected" : "") + ">Revenu</option></select>" +
      '<select class="inv-input" data-c="categorie_id" aria-label="Catégorie">' + options(etat.categories, m.categorie_id, "Sans catégorie") + "</select>" +
      '<select class="inv-input" data-c="compte_id" aria-label="Compte">' + options(etat.comptes, m.compte_id) + "</select>" +
      '<input class="inv-input fin-edit-large" type="text" data-c="libelle" value="' + escA(m.libelle) + '" placeholder="Libellé" aria-label="Libellé">' +
      '<input class="inv-input fin-edit-large" type="text" data-c="note" value="' + escA(m.note) + '" placeholder="Note (facultative)" aria-label="Note">' +
      '<select class="inv-input" data-c="decalage" data-avant="' + decalage(m) + '" aria-label="Mois où elle compte">' + [0, 1, -1].map((n) =>
        '<option value="' + n + '"' + (n === decalage(m) ? " selected" : "") + ">Compte en " + nomMois(moisDe(m, n)) + "</option>").join("") + "</select>" +
      '<label class="inv-check"><input type="checkbox" data-c="mois_toujours">Toujours compter ce nom le mois suivant, à partir du 25</label>' +
      '<label class="inv-check"><input type="checkbox" data-c="regle">Toujours ranger ce libellé dans cette catégorie</label>' +
      '<div class="fin-edit-actions">' +
        '<button class="inv-add" data-action="enregistrer" style="background:var(--finance)">Enregistrer</button>' +
        '<button class="obs-bt" data-action="annuler">Annuler</button>' +
        '<span class="fin-edit-vir"><select class="inv-input" data-c="autre" aria-label="Autre compte du virement">' +
          options(etat.comptes.filter((c) => c.id !== m.compte_id), "", "C'est un virement avec…") + "</select>" +
          '<button class="obs-bt" data-action="virement" title="Transformer en virement entre tes comptes">⇄ Convertir</button></span>' +
        '<button class="obs-bt danger" data-action="supprimer">Supprimer</button>' +
      "</div></div>";
  }
  function formVirement(v) {
    const cle = "v" + v.id;
    return '<div class="fin-edit" data-form="' + cle + '">' +
      '<input class="inv-input" type="date" data-c="date_op" value="' + v.date_op + '" aria-label="Date">' +
      '<input class="inv-input" type="number" step="0.01" min="0" data-c="montant" value="' + v.montant + '" aria-label="Montant">' +
      '<select class="inv-input" data-c="de_compte_id" aria-label="De">' + options(etat.comptes, v.de_compte_id) + "</select>" +
      '<select class="inv-input" data-c="vers_compte_id" aria-label="Vers">' + options(etat.comptes, v.vers_compte_id) + "</select>" +
      '<input class="inv-input fin-edit-large" type="text" data-c="libelle" value="' + escA(v.libelle) + '" placeholder="Libellé" aria-label="Libellé">' +
      '<div class="fin-edit-actions">' +
        '<button class="inv-add" data-action="enregistrer" style="background:var(--finance)">Enregistrer</button>' +
        '<button class="obs-bt" data-action="annuler">Annuler</button>' +
        '<button class="obs-bt danger" data-action="supprimer">Supprimer</button>' +
      "</div></div>";
  }
  function champs(form) {
    const o = {};
    form.querySelectorAll("[data-c]").forEach((e) => { o[e.getAttribute("data-c")] = e.type === "checkbox" ? e.checked : e.value; });
    return o;
  }
  async function actionLigne(e) {
    const ed = e.target.closest("[data-edit]");
    if (ed) {
      const cle = ed.getAttribute("data-edit"), m = etat.cache[cle];
      const ligne = ed.closest(".fin-ligne");
      ligne.insertAdjacentHTML("afterend", cle[0] === "v" ? formVirement(m) : formMouvement(m));
      ligne.hidden = true;
      return;
    }
    const b = e.target.closest("[data-action]");
    if (!b) return;
    const form = b.closest("[data-form]");
    if (!form) return;
    const cle = form.getAttribute("data-form"), id = cle.slice(1), virement = cle[0] === "v";
    const action = b.getAttribute("data-action"), f = champs(form);
    const zoneMsg = etat.onglet === "mouvements" ? "fm-msg" : "fin-msg";
    try {
      if (action === "annuler") {
        const ligne = form.previousElementSibling;
        form.remove(); if (ligne) ligne.hidden = false;
        return;
      }
      if (action === "supprimer") {
        if (!confirm("Supprimer ce " + (virement ? "virement" : "mouvement") + " ? (il reste 30 jours dans la corbeille)")) return;
        await appel("/api/finance/" + (virement ? "virements/" : "mouvements/") + id, "DELETE");
        msg(zoneMsg, "Supprimé (corbeille).", "ok");
      } else if (action === "virement") {
        if (!f.autre) { msg(zoneMsg, "Choisis l'autre compte du virement.", "err"); return; }
        const r = await appel("/api/finance/mouvements/" + id + "/virement", "POST", { compte_id: f.autre });
        msg(zoneMsg, "Transformé en virement" + (r.miroir_absorbe ? " (le mouvement en face, sur l'autre compte, aussi)." : "."), "ok");
      } else if (virement) {
        await appel("/api/finance/virements/" + id, "PATCH", { date_op: f.date_op, montant: f.montant, de_compte_id: f.de_compte_id,
          vers_compte_id: f.vers_compte_id, libelle: f.libelle });
        msg(zoneMsg, "Virement modifié.", "ok");
      } else {
        const corps = { date_op: f.date_op, montant: f.montant, type: f.type,
          categorie_id: f.categorie_id || null, compte_id: f.compte_id, libelle: f.libelle, note: f.note, regle: f.regle, mois_toujours: f.mois_toujours };
        if (f.decalage !== form.querySelector('[data-c="decalage"]').dataset.avant) corps.decalage = Number(f.decalage);
        const r = await appel("/api/finance/mouvements/" + id, "PATCH", corps);
        msg(zoneMsg, "Mouvement modifié." + (r.regle ? " Règle « " + r.regle.motif + " » créée" +
          (r.regle.appliquees ? ", " + r.regle.appliquees + " autre(s) dépense(s) rangée(s)." : ".") : ""), "ok");
      }
      await toutRafraichir();
    } catch (x) { msg(zoneMsg, x.message, "err"); }
  }

  // ---------------------------------------------------------------- Mouvements
  let minuterie = null;
  async function chargerMouvements(reset) {
    if (reset) etat.offset = 0;
    const p = new URLSearchParams();
    [["q", "fm-q"], ["compte_id", "fm-compte"], ["categorie_id", "fm-cat"], ["type", "fm-type"], ["du", "fm-du"], ["au", "fm-au"]]
      .forEach(([k, id]) => { if ($(id).value) p.set(k, $(id).value); });
    p.set("limit", 60); p.set("offset", etat.offset);
    try {
      const d = await appel("/api/finance/mouvements?" + p.toString());
      const html = d.mouvements.map(ligneMouvement).join("");
      if (reset) $("fm-liste").innerHTML = html || '<div class="empty">Aucun mouvement ne correspond.</div>';
      else $("fm-liste").insertAdjacentHTML("beforeend", html);
      etat.offset += d.mouvements.length;
      $("fm-plus").hidden = etat.offset >= d.total;
      $("fm-resume").textContent = d.total + " mouvement(s) · dépenses " + euro(d.somme_depenses) + " · revenus " + euro(d.somme_revenus);
    } catch (e) { msg("fm-msg", e.message, "err"); }
  }

  // ---------------------------------------------------------------- Comptes, patrimoine, virements
  async function chargerPatrimoine() {
    try {
      const p = await appel("/api/finance/patrimoine?mois=24");
      $("fc-total").textContent = euro(p.total);
      $("fc-var").innerHTML = '<span class="' + (p.variation_1_mois >= 0 ? "pos" : "neg") + '">' + euro(p.variation_1_mois, true) + "</span> en 1 mois · " +
        '<span class="' + (p.variation_12_mois >= 0 ? "pos" : "neg") + '">' + euro(p.variation_12_mois, true) + "</span> en 12 mois";
      dessinerCourbe(p.points);
    } catch (e) { $("fc-total").textContent = "—"; }
  }
  function dessinerCourbe(points) {
    const svg = $("fc-courbe"), W = 600, H = 140, M = 8;
    const vals = points.map((p) => p.total);
    // Échelle serrée sur les valeurs (les variations restent visibles) ; le zéro n'est montré que s'il est franchi.
    let min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
    const marge = Math.max((max - min) * 0.15, Math.abs(max) * 0.02, 1);
    min -= marge; max += marge;
    const x = (i) => M + i * (W - 2 * M) / Math.max(1, points.length - 1);
    const y = (v) => H - M - (v - min) / (max - min) * (H - 2 * M);
    const ligne = points.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p.total).toFixed(1)).join(" ");
    const aire = ligne + " L" + x(points.length - 1).toFixed(1) + " " + (H - M) + " L" + x(0).toFixed(1) + " " + (H - M) + " Z";
    svg.innerHTML = (min < 0 && max > 0 ? '<line x1="0" x2="' + W + '" y1="' + y(0) + '" y2="' + y(0) + '" class="fin-zero"/>' : "") +
      '<path d="' + aire + '" class="fin-aire"/><path d="' + ligne + '" class="fin-trait"/>' +
      points.map((p, i) => '<circle cx="' + x(i).toFixed(1) + '" cy="' + y(p.total).toFixed(1) + '" r="' + (i === points.length - 1 ? 4 : 2.5) +
        '" class="fin-point"><title>' + dateFr(p.date) + " : " + euro(p.total) + "</title></circle>").join("");
  }
  function rendreComptes() {
    const z = $("fc-liste");
    if (!etat.comptes.length) { z.innerHTML = '<div class="empty">Aucun compte.</div>'; return; }
    z.innerHTML = etat.comptes.map((c) =>
      '<div class="fc-carte' + (c.archive ? " archive" : "") + '" data-compte="' + c.id + '">' +
        '<div class="fc-tete"><span class="fc-pastille" style="background:' + c.couleur + '"></span><b>' + esc(c.nom) + "</b>" +
          (c.defaut ? '<span class="fin-badge">par défaut</span>' : "") + (c.archive ? '<span class="fin-badge">fermé</span>' : "") + "</div>" +
        '<div class="fc-type">' + esc(c.type_nom) + (c.banque ? " · " + esc(c.banque) : "") + "</div>" +
        '<div class="fc-solde ' + (c.solde < 0 ? "neg" : "") + '">' + euro(c.solde) + "</div>" +
        '<div class="fc-var">' + (c.variation_30j ? euro(c.variation_30j, true) + " sur 30 jours" : "stable sur 30 jours") + "</div>" +
        '<div class="fc-actions">' +
          '<button class="obs-bt" data-fc="ajuster">Ajuster le solde</button>' +
          '<button class="obs-bt" data-fc="mouvements">Mouvements (' + c.nb_mouvements + ")</button>" +
          '<button class="icon-btn" data-fc="modifier" title="Modifier le compte">✎</button>' +
          '<button class="icon-btn danger" data-fc="supprimer" title="Supprimer le compte">✕</button>' +
        "</div><div class=\"fc-form\"></div></div>").join("");
  }
  async function actionCompte(e) {
    const b = e.target.closest("[data-fc]");
    if (!b) return;
    const carte = b.closest("[data-compte]"), id = Number(carte.getAttribute("data-compte"));
    const c = etat.comptes.find((x) => x.id === id), zone = carte.querySelector(".fc-form"), a = b.getAttribute("data-fc");
    try {
      if (a === "ajuster") {
        zone.innerHTML = '<div class="fin-form"><input class="inv-input" type="number" step="0.01" data-c="solde" value="' + c.solde + '" aria-label="Solde réel">' +
          '<input class="inv-input" type="date" data-c="solde_le" value="' + AUJ + '" aria-label="À la date du">' +
          '<button class="inv-add" data-fc="ajuster-ok" style="background:var(--inventaire)">OK</button></div>' +
          '<div class="fin-aide">Le solde que t\'indique ta banque à cette date ; les mouvements suivants s\'y ajoutent.</div>';
      } else if (a === "ajuster-ok") {
        const f = champs(zone);
        await appel("/api/finance/comptes/" + id, "PATCH", { solde: f.solde, solde_le: f.solde_le });
        message("Solde de « " + c.nom + " » ajusté.", "ok"); await toutRafraichir();
      } else if (a === "mouvements") {
        $("fm-compte").value = id; afficherOnglet("mouvements");
      } else if (a === "modifier") {
        zone.innerHTML = '<div class="fin-form"><input class="inv-input" type="text" data-c="nom" value="' + escA(c.nom) + '" aria-label="Nom">' +
          '<select class="inv-input" data-c="type" aria-label="Type">' + Object.keys(TYPES_COMPTE).map((t) => '<option value="' + t + '"' + (t === c.type ? " selected" : "") + ">" + TYPES_COMPTE[t] + "</option>").join("") + "</select>" +
          '<input class="inv-input" type="text" data-c="banque" value="' + escA(c.banque) + '" placeholder="Banque" aria-label="Banque">' +
          '<label class="inv-check"><input type="checkbox" data-c="defaut"' + (c.defaut ? " checked disabled" : "") + ">Par défaut</label>" +
          '<label class="inv-check"><input type="checkbox" data-c="archive"' + (c.archive ? " checked" : "") + (c.defaut ? " disabled" : "") + ">Fermé</label>" +
          '<button class="inv-add" data-fc="modifier-ok" style="background:var(--inventaire)">Enregistrer</button></div>';
      } else if (a === "modifier-ok") {
        const f = champs(zone), corps = { nom: f.nom, type: f.type, banque: f.banque, archive: f.archive };
        if (f.defaut && !c.defaut) corps.defaut = true;
        await appel("/api/finance/comptes/" + id, "PATCH", corps);
        message("Compte modifié.", "ok"); await toutRafraichir();
      } else if (a === "supprimer") {
        if (!confirm("Supprimer le compte « " + c.nom + " » avec ses " + c.nb_mouvements + " mouvement(s) et virements ? (30 jours dans la corbeille)")) return;
        await appel("/api/finance/comptes/" + id, "DELETE");
        message("Compte supprimé (corbeille).", "ok"); await toutRafraichir();
      }
    } catch (x) { message(x.message, "err"); }
  }
  async function ajouterCompte() {
    const nom = $("fc-nom").value.trim();
    if (!nom) { message("Donne un nom au compte.", "err"); return; }
    try {
      await appel("/api/finance/comptes", "POST", { nom: nom, type: $("fc-type").value, solde: $("fc-solde").value || 0 });
      $("fc-nom").value = ""; $("fc-solde").value = "";
      message("Compte ajouté.", "ok"); await toutRafraichir();
    } catch (x) { message(x.message, "err"); }
  }
  async function ajouterVirement() {
    try {
      await appel("/api/finance/virements", "POST", { de_compte_id: $("fv-de").value, vers_compte_id: $("fv-vers").value,
        montant: $("fv-montant").value, date_op: $("fv-date").value, libelle: $("fv-lib").value.trim() });
      $("fv-montant").value = ""; $("fv-lib").value = "";
      message("Virement enregistré.", "ok"); await toutRafraichir();
    } catch (x) { message(x.message, "err"); }
  }

  // ---------------------------------------------------------------- Projets
  // Cases à cocher : un projet peut suivre plusieurs comptes, leurs soldes s'additionnent.
  function casesComptes(ids) {
    const liste = etat.comptes.filter((c) => !c.archive || ids.includes(c.id));
    return "<legend>Comptes suivis (facultatif, plusieurs possibles)</legend>" + liste.map((c) =>
      '<label><input type="checkbox" value="' + c.id + '"' + (ids.includes(c.id) ? " checked" : "") + "> " + esc(c.nom) + " <span>" + euro(c.solde) + "</span></label>").join("") +
      '<output class="prj-somme">' + sommeComptes(ids) + "</output>";
  }
  function sommeComptes(ids) {
    return ids.length > 1 ? "Ensemble : " + euro(etat.comptes.filter((c) => ids.includes(c.id)).reduce((n, c) => n + c.solde, 0)) : "";
  }
  function comptesCoches(z) { return [...z.querySelectorAll("input:checked")].map((c) => Number(c.value)); }
  function majSomme(e) {
    const z = e.target.closest(".prj-comptes");
    if (z) z.querySelector(".prj-somme").textContent = sommeComptes(comptesCoches(z));
  }
  async function chargerProjets() {
    let projets;
    try { projets = await appel("/api/finance/projets"); } catch (e) { return; }
    const z = $("fin-projets");
    if (!projets.length) {
      z.innerHTML = '<div class="empty">Aucun projet. Fixe un objectif ci-dessus (voyage, achat, travaux…), lié ou non à un ou plusieurs comptes.</div>';
      $("fin-projets-total").textContent = ""; return;
    }
    let mis = 0, cible = 0;
    z.innerHTML = projets.map((p) => {
      mis += p.montant; cible += p.budget;
      const pct = p.budget > 0 ? p.montant / p.budget * 100 : 0;
      const infos = [];
      if (pct >= 100) infos.push('<span class="fait">✓ Objectif atteint</span>');
      else infos.push(Math.round(pct) + " % — reste " + euro(p.reste));
      if (p.comptes.length === 1) infos.push("suit le compte « " + esc(p.comptes[0].nom) + " »");
      else if (p.comptes.length) infos.push(p.comptes.map((c) => esc(c.nom) + " " + euro(c.solde)).join(" + "));
      if (p.epargne_par_mois) infos.push((p.epargne_par_mois >= 0 ? "+" : "") + euro(p.epargne_par_mois) + " par mois (6 derniers mois)");
      if (p.date_estimee && pct < 100) infos.push("atteint vers le " + dateFr(p.date_estimee));
      if (p.echeance) infos.push("visé le " + dateFr(p.echeance) + (p.par_mois_necessaire ? " : " + euro(p.par_mois_necessaire) + " par mois" : ""));
      const manuel = !p.compte_id
        ? '<input class="inv-input cpt-mnt" type="number" step="0.01" min="0" placeholder="montant" data-pmnt="' + p.id + '" aria-label="Montant à ajouter ou retirer">' +
          '<button class="icon-btn" data-pact="add" data-p="' + p.id + '" title="Ajouter">+</button>' +
          '<button class="icon-btn" data-pact="sub" data-p="' + p.id + '" title="Retirer">−</button>' : "";
      return '<div class="prj" data-projet="' + p.id + '"><div class="prj-top"><div style="flex:1;min-width:120px">' +
        '<div class="name"><span style="color:' + p.couleur + '">●</span> ' + esc(p.nom) + "</div></div>" +
        '<div class="cpt-right"><span class="cpt-solde">' + euro(p.montant) + " / " + euro(p.budget) + "</span>" + manuel +
        '<button class="icon-btn" data-pact="modifier" data-p="' + p.id + '" title="Modifier">✎</button>' +
        '<button class="icon-btn danger" data-pact="supprimer" data-p="' + p.id + '" title="Supprimer le projet">✕</button></div></div>' +
        '<div class="prj-jauge"><i style="width:' + Math.min(100, pct) + "%;background:" + p.couleur + '"></i></div>' +
        '<div class="prj-pct">' + infos.join(" · ") + '</div><div class="fc-form"></div></div>';
    }).join("");
    z._projets = projets;
    $("fin-projets-total").textContent = euro(mis) + " / " + euro(cible);
  }
  async function actionProjet(e) {
    const b = e.target.closest("[data-pact]");
    if (!b) return;
    const id = Number(b.getAttribute("data-p")), a = b.getAttribute("data-pact");
    const bloc = b.closest("[data-projet]"), p = ($("fin-projets")._projets || []).find((x) => x.id === id);
    try {
      if (a === "add" || a === "sub") {
        const v = parseFloat(bloc.querySelector("[data-pmnt]").value);
        if (!v || v <= 0) { message("Indique un montant.", "err"); return; }
        await appel("/api/finance/projets/" + id, "PATCH", { delta: a === "add" ? v : -v });
      } else if (a === "modifier") {
        bloc.querySelector(".fc-form").innerHTML = '<div class="fin-form">' +
          '<input class="inv-input" type="number" step="0.01" min="0" data-c="budget" value="' + p.budget + '" aria-label="Objectif">' +
          '<input class="inv-input" type="date" data-c="echeance" value="' + (p.echeance || "") + '" aria-label="Date visée">' +
          '<fieldset class="prj-comptes">' + casesComptes(p.comptes.map((c) => c.id)) + "</fieldset>" +
          '<button class="inv-add" data-pact="modifier-ok" data-p="' + id + '" style="background:var(--inventaire)">Enregistrer</button></div>';
        return;
      } else if (a === "modifier-ok") {
        const f = champs(bloc.querySelector(".fc-form"));
        await appel("/api/finance/projets/" + id, "PATCH", { budget: f.budget, comptes: comptesCoches(bloc.querySelector(".prj-comptes")), echeance: f.echeance || null });
      } else if (a === "supprimer") {
        if (!confirm("Supprimer le projet « " + p.nom + " » ?")) return;
        await appel("/api/finance/projets/" + id, "DELETE");
      }
      chargerProjets();
    } catch (x) { message(x.message, "err"); }
  }
  async function ajouterProjet() {
    try {
      await appel("/api/finance/projets", "POST", { nom: $("fin-prj-nom").value.trim(), budget: $("fin-prj-budget").value,
        comptes: comptesCoches($("fin-prj-comptes")), echeance: $("fin-prj-echeance").value || null });
      $("fin-prj-nom").value = ""; $("fin-prj-budget").value = ""; $("fin-prj-echeance").value = "";
      $("fin-prj-comptes").innerHTML = casesComptes([]);
      chargerProjets();
    } catch (x) { message(x.message, "err"); }
  }

  // ---------------------------------------------------------------- Budgets, catégories, règles
  // Une catégorie se déplie : ses dépenses du mois affiché. Elle reste ouverte quand on change de mois.
  const budgetsOuverts = new Set();
  async function detailBudget(l) {
    const z = l.querySelector(".fb-detail"), b = etat.budget, bouton = l.querySelector(".fb-ouvrir");
    bouton.setAttribute("aria-expanded", "true");
    z.hidden = false; z.textContent = "Chargement…";
    let d;
    try {
      d = await appel("/api/finance/mouvements?type=depense&limit=500&categorie_id=" + l.dataset.cat + "&mois=" + b.annee + "-" + String(b.mois).padStart(2, "0"));
    } catch (e) { z.textContent = e.message; return; }
    z.innerHTML = d.mouvements.length ? d.mouvements.map((m) =>
      '<div class="fb-op"><span class="fb-date">' + dateFr(m.date_op, true) + '</span><span class="fb-lib">' + esc(m.libelle || "Sans libellé") +
      (m.compte_nom ? ' <small>' + esc(m.compte_nom) + "</small>" : "") + (m.mois_compte ? "<small>" + badgeMois(m) + "</small>" : "") + (m.note ? "<small>" + esc(m.note) + "</small>" : "") + "</span><b>" + euro(m.montant) + "</b></div>").join("") +
      '<div class="fb-op fb-total"><span class="fb-lib">Total : ' + d.total + (d.total > 1 ? " dépenses" : " dépense") + "</span><b>" + euro(d.somme_depenses) + "</b></div>" : "Aucune dépense ce mois-ci.";
  }
  function deplierBudget(e) {
    const b = e.target.closest("[data-detail]");
    if (!b) return;
    const l = b.closest(".fb-ligne"), id = Number(b.dataset.detail);
    if (budgetsOuverts.delete(id)) { b.setAttribute("aria-expanded", "false"); l.querySelector(".fb-detail").hidden = true; }
    else { budgetsOuverts.add(id); detailBudget(l); }
  }
  async function chargerBudgets() {
    const b = etat.budget;
    $("fb-periode").textContent = MOIS_NOMS[b.mois - 1] + " " + b.annee;
    let d;
    try { d = await appel("/api/finance/budgets?annee=" + b.annee + "&mois=" + b.mois); } catch (e) { message(e.message, "err"); return; }
    $("fb-resume").textContent = d.total_budget
      ? euro(d.total_depense) + " dépensés sur " + euro(d.total_budget) + " budgétés · " + Math.round(d.part_du_mois_ecoulee * 100) + " % du mois écoulé"
      : "Aucun budget : indique un montant par mois à côté d'une catégorie.";
    $("fb-liste").innerHTML = d.budgets.length ? d.budgets.map((x) => {
      const pct = x.pourcentage == null ? 0 : x.pourcentage;
      const repere = x.budget ? '<i class="fb-repere" style="left:' + Math.min(100, d.part_du_mois_ecoulee * 100) + '%" title="Part du mois écoulée"></i>' : "";
      return '<div class="fb-ligne" data-cat="' + x.categorie_id + '">' +
        '<button type="button" class="fb-nom fb-ouvrir" data-detail="' + x.categorie_id + '" aria-expanded="false" title="Voir les dépenses du mois"><span style="color:' + x.couleur + '">●</span> ' + esc(x.nom) + ' <span class="fb-fleche" aria-hidden="true">▸</span></button>' +
        '<div class="fb-jauge-zone">' + (x.budget
          ? '<div class="prj-jauge fb-jauge">' + repere + '<i class="' + (x.etat || "") + '" style="width:' + Math.min(100, pct) + "%;background:" + (x.etat === "depasse" ? "var(--sport)" : x.etat === "attention" || x.etat === "atteint" ? "#E0A84A" : x.couleur) + '"></i></div>' +
            '<div class="prj-pct">' + euro(x.depense) + " / " + euro(x.budget) + " · " + pct + " %" + (x.reste > 0.004 ? " · reste " + euro(x.reste) : x.reste < -0.004 ? " · dépassé de " + euro(-x.reste) : " · budget atteint") + "</div>"
          : '<div class="prj-pct">' + euro(x.depense) + " ce mois-ci · pas de budget</div>") + "</div>" +
        '<input class="inv-input fb-montant" type="number" min="0" step="1" placeholder="€ / mois" value="' + (x.budget || "") + '" data-budget="' + x.categorie_id + '" aria-label="Budget mensuel de ' + escA(x.nom) + '">' +
        '<button class="icon-btn danger" data-delcat="' + x.categorie_id + '" title="Supprimer la catégorie">✕</button><div class="fb-detail" hidden></div></div>';
    }).join("") : '<div class="empty">Aucune catégorie.</div>';
    budgetsOuverts.forEach((id) => { const l = $("fb-liste").querySelector('.fb-ligne[data-cat="' + id + '"]'); if (l) detailBudget(l); });
  }
  async function changerBudget(e) {
    const i = e.target.closest("[data-budget]");
    if (!i) return;
    try {
      await appel("/api/finance/budgets/" + i.getAttribute("data-budget"), "PUT", { montant: i.value || null });
      chargerBudgets();
    } catch (x) { message(x.message, "err"); }
  }
  async function supprimerCategorie(e) {
    const b = e.target.closest("[data-delcat]");
    if (!b) return;
    if (!confirm("Supprimer cette catégorie ? Ses dépenses passent en « Sans catégorie » (corbeille 30 jours).")) return;
    try { await appel("/api/finance/categories/" + b.getAttribute("data-delcat"), "DELETE"); await toutRafraichir(); } catch (x) { message(x.message, "err"); }
  }
  async function ajouterCategorie() {
    const nom = $("fin-cat-nom").value.trim();
    if (!nom) return;
    try { await appel("/api/finance/categories", "POST", { nom: nom }); $("fin-cat-nom").value = ""; await toutRafraichir(); } catch (x) { message(x.message, "err"); }
  }
  // Salaire et loyer de fin de mois : comptés dans le mois suivant.
  function afficherMoisRegles(d) {
    const ligne = (nom, meta, bouton) => '<div class="row"><div><div class="name">' + nom + '</div><div class="meta">' + meta + '</div></div><div class="inv-right">' + bouton + "</div></div>";
    $("fmr-liste").innerHTML = d.regles.map((r) => ligne("« " + esc(r.motif) + " »", (r.type === "revenu" ? "Revenu" : "Dépense") + " · à partir du " + r.a_partir + ", compte pour le mois suivant",
        '<button class="icon-btn danger" data-delmois="' + r.id + '" title="Ne plus décaler">✕</button>')).join("") +
      d.propositions.map((p) => ligne("« " + esc(p.motif) + " » ?", (p.type === "revenu" ? "Revenu" : "Dépense") + " d'environ " + euro(p.montant) + ", tantôt en fin de mois, tantôt au début du suivant",
        '<button class="obs-bt" data-addmois="' + p.mouvement_id + '">Compter le mois suivant</button>')).join("") ||
      '<div class="empty">Rien à proposer. Tu peux aussi le régler avec « ✎ » sur un salaire ou un loyer, dans Mouvements.</div>';
  }
  async function chargerMoisRegles() { try { afficherMoisRegles(await appel("/api/finance/mois-regles")); } catch (e) { /* la page reste utilisable */ } }
  async function actionMoisRegle(e) {
    const b = e.target.closest("[data-addmois],[data-delmois]");
    if (!b) return;
    b.disabled = true;
    try {
      if (b.dataset.addmois) {
        const d = await appel("/api/finance/mois-regles", "POST", { mouvement_id: Number(b.dataset.addmois) });
        afficherMoisRegles(d); message("« " + d.motif + " » : " + d.changees + (d.changees > 1 ? " opérations comptées" : " opération comptée") + " le mois suivant. Les dates ne changent pas.", "ok");
      } else { afficherMoisRegles(await appel("/api/finance/mois-regles/" + b.dataset.delmois, "DELETE")); message("Chaque opération compte de nouveau dans le mois de sa date.", "ok"); }
      chargerBudgets();
    } catch (x) { message(x.message, "err"); b.disabled = false; }
  }
  async function chargerRegles() {
    let l;
    try { l = await appel("/api/finance/regles"); } catch (e) { return; }
    $("fr-liste").innerHTML = l.length ? l.map((r) =>
      '<div class="row"><div><div class="name">« ' + esc(r.motif) + ' » → <span style="color:' + r.couleur + '">●</span> ' + esc(r.categorie_nom) + "</div>" +
      '<div class="meta">utilisée ' + r.utilisee + " fois</div></div>" +
      '<div class="inv-right"><button class="icon-btn danger" data-delregle="' + r.id + '" title="Supprimer la règle">✕</button></div></div>').join("")
      : '<div class="empty">Aucune règle. Crée-en une ici, ou coche « Toujours ranger ce libellé… » en modifiant une dépense.</div>';
  }
  async function actionRegle(e) {
    const b = e.target.closest("[data-delregle]");
    if (!b) return;
    try { await appel("/api/finance/regles/" + b.getAttribute("data-delregle"), "DELETE"); chargerRegles(); } catch (x) { message(x.message, "err"); }
  }
  async function ajouterRegle() {
    try {
      const r = await appel("/api/finance/regles", "POST", { motif: $("fr-motif").value, categorie_id: $("fr-cat").value });
      $("fr-motif").value = "";
      message("Règle « " + r.motif + " » ajoutée" + (r.appliquees ? ", " + r.appliquees + " dépense(s) rangée(s)." : "."), "ok");
      chargerRegles(); chargerBudgets();
    } catch (x) { message(x.message, "err"); }
  }
  async function appliquerRegles() {
    try { const r = await appel("/api/finance/regles/appliquer", "POST", {}); message(r.appliquees + " dépense(s) rangée(s).", "ok"); chargerRegles(); chargerBudgets(); } catch (x) { message(x.message, "err"); }
  }

  // ---------------------------------------------------------------- Abonnements
  async function chargerAbonnements() {
    let d, s = [];
    try { d = await appel("/api/finance/abonnements"); s = await appel("/api/finance/abonnements/suggestions"); } catch (e) { message(e.message, "err"); return; }
    $("fa-resume").textContent = d.abonnements.length ? "Abonnements actifs : " + euro(d.total_mensuel) + " par mois, soit " + euro(d.total_annuel) + " par an" : "";
    $("fa-liste").innerHTML = d.abonnements.length ? d.abonnements.map((a) => {
      const quand = !a.actif ? "en pause" : a.dans_jours === 0 ? "aujourd'hui" : "dans " + a.dans_jours + " j";
      return '<div class="row fin-ligne' + (a.actif ? "" : " inactif") + '" data-abo="' + a.id + '"><div class="fin-ligne-texte">' +
        '<div class="name">' + esc(a.nom) + ' <span class="fin-badge' + (a.actif && a.dans_jours <= a.rappel_jours ? " bientot" : "") + '">' + quand + "</span></div>" +
        '<div class="meta">' + euro(a.montant) + " " + FREQ[a.frequence_mois] + " · prochaine le " + dateFr(a.prochaine) + " · " + euro(a.cout_annuel) + " par an" +
          (a.rappel_jours ? " · rappel " + a.rappel_jours + " j avant" : "") + (a.note ? " · " + esc(a.note) : "") + "</div></div>" +
        '<div class="inv-right"><button class="obs-bt" data-aact="pause">' + (a.actif ? "Pause" : "Reprendre") + "</button>" +
        '<button class="icon-btn" data-aact="modifier" title="Modifier">✎</button>' +
        '<button class="icon-btn danger" data-aact="supprimer" title="Supprimer">✕</button></div><div class="fc-form"></div></div>';
    }).join("") : '<div class="empty">Aucun abonnement suivi.</div>';
    $("fa-liste")._abos = d.abonnements;
    $("fa-suggestions").innerHTML = s.length ? s.map((x, i) =>
      '<div class="row"><div><div class="name">' + esc(x.nom) + "</div>" +
      '<div class="meta">' + euro(x.montant) + " " + FREQ[x.frequence_mois] + " · vu " + x.occurrences + " fois, dernier le " + dateFr(x.dernier) + "</div></div>" +
      '<div class="inv-right"><button class="obs-bt" data-suivre="' + i + '">Suivre</button></div></div>').join("")
      : '<div class="empty">Rien de régulier repéré (il faut au moins 3 prélèvements du même montant).</div>';
    $("fa-suggestions")._s = s;
  }
  async function actionAbonnement(e) {
    const b = e.target.closest("[data-aact]");
    if (!b) return;
    const bloc = b.closest("[data-abo]"), id = Number(bloc.getAttribute("data-abo"));
    const a = ($("fa-liste")._abos || []).find((x) => x.id === id), act = b.getAttribute("data-aact");
    try {
      if (act === "pause") await appel("/api/finance/abonnements/" + id, "PATCH", { actif: !a.actif });
      else if (act === "supprimer") {
        if (!confirm("Supprimer l'abonnement « " + a.nom + " » ?")) return;
        await appel("/api/finance/abonnements/" + id, "DELETE");
      } else if (act === "modifier") {
        bloc.querySelector(".fc-form").innerHTML = '<div class="fin-form">' +
          '<input class="inv-input" type="text" data-c="nom" value="' + escA(a.nom) + '" aria-label="Nom">' +
          '<input class="inv-input" type="number" step="0.01" min="0" data-c="montant" value="' + a.montant + '" aria-label="Montant">' +
          '<select class="inv-input" data-c="frequence_mois" aria-label="Fréquence">' + Object.keys(FREQ).map((f) => '<option value="' + f + '"' + (Number(f) === a.frequence_mois ? " selected" : "") + ">" + FREQ[f] + "</option>").join("") + "</select>" +
          '<input class="inv-input" type="date" data-c="echeance" value="' + a.prochaine + '" aria-label="Prochaine échéance">' +
          '<input class="inv-input fa-rappel" type="number" min="0" max="60" data-c="rappel_jours" value="' + a.rappel_jours + '" aria-label="Rappel, jours avant">' +
          '<select class="inv-input" data-c="categorie_id" aria-label="Catégorie">' + options(etat.categories, a.categorie_id, "Sans catégorie") + "</select>" +
          '<input class="inv-input" type="text" data-c="note" value="' + escA(a.note) + '" placeholder="Note (ex : résiliable en ligne)" aria-label="Note">' +
          '<button class="inv-add" data-aact="modifier-ok" style="background:var(--finance)">Enregistrer</button></div>';
        return;
      } else if (act === "modifier-ok") {
        const f = champs(bloc.querySelector(".fc-form"));
        f.categorie_id = f.categorie_id || null;
        await appel("/api/finance/abonnements/" + id, "PATCH", f);
      }
      chargerAbonnements();
    } catch (x) { message(x.message, "err"); }
  }
  async function suivreSuggestion(e) {
    const b = e.target.closest("[data-suivre]");
    if (!b) return;
    const s = $("fa-suggestions")._s[Number(b.getAttribute("data-suivre"))];
    try {
      await appel("/api/finance/abonnements", "POST", { nom: s.nom, montant: s.montant, frequence_mois: s.frequence_mois,
        echeance: s.echeance, categorie_id: s.categorie_id, compte_id: s.compte_id });
      chargerAbonnements();
    } catch (x) { message(x.message, "err"); }
  }
  async function ajouterAbonnement() {
    try {
      await appel("/api/finance/abonnements", "POST", { nom: $("fa-nom").value, montant: $("fa-montant").value,
        frequence_mois: $("fa-freq").value, echeance: $("fa-echeance").value || null, rappel_jours: $("fa-rappel").value || 0 });
      $("fa-nom").value = ""; $("fa-montant").value = "";
      chargerAbonnements();
    } catch (x) { message(x.message, "err"); }
  }

  // ---------------------------------------------------------------- Import du relevé
  const STATUTS = { nouveau: "nouveau", rapproche: "déjà saisi", doublon: "déjà importé" };
  const NATURES = {
    titres: ["titres", "Achat ou vente de titres : de l'argent qui passe du compte espèces au portefeuille, ni dépense ni revenu. Décoché par défaut."],
    virement: ["virement ?", "Après l'import, ✎ › « C'est un virement avec… » le transforme en virement (et absorbe la ligne en face sur l'autre compte)."],
    frais: ["frais", "Frais ou impôt prélevé par le courtier."],
  };
  async function lireFichier(colonnes) {
    const f = $("fi-fichier").files[0];
    if (!f) { msg("fi-msg", "Choisis le fichier du relevé.", "err"); return; }
    const fd = new FormData();
    fd.append("fichier", f); fd.append("compte_id", $("fi-compte").value);
    if (colonnes) fd.append("colonnes", JSON.stringify(colonnes));
    msg("fi-msg", "Lecture…");
    try {
      etat.apercu = await appel("/api/finance/import/apercu", "POST", fd);
      msg("fi-msg", "");
      rendreApercu();
    } catch (x) { msg("fi-msg", x.message, "err"); }
  }
  function choixColonne(nom, valeur, entetes, largeur, multiple) {
    const opts = ['<option value="-1">—</option>'];
    for (let i = 0; i < largeur; i++) {
      const t = entetes ? entetes[i] : "Colonne " + (i + 1);
      const sel = multiple ? (valeur || []).indexOf(i) >= 0 : valeur === i;
      opts.push('<option value="' + i + '"' + (sel ? " selected" : "") + ">" + esc(t || "Colonne " + (i + 1)) + "</option>");
    }
    return '<label class="fi-col">' + nom + '<select class="inv-input" data-col="' + nom.toLowerCase() + '">' + opts.join("") + "</select></label>";
  }
  function rendreApercu() {
    const a = etat.apercu, z = $("fi-apercu");
    if (!a) { z.innerHTML = ""; return; }
    let html = '<div class="fin-mvt-resume">' + (a.profil ? esc(a.profil) : a.format.toUpperCase()) + " · " + a.lignes.length + " ligne(s)" +
      (a.du ? " du " + dateFr(a.du) + " au " + dateFr(a.au) : "") + " · " + a.resume.nouveau + " nouvelle(s), " +
      a.resume.rapproche + " déjà saisie(s), " + a.resume.doublon + " déjà importée(s)" + (a.ignorees ? " · " + a.ignorees + " ligne(s) ignorée(s) (titres, totaux…)" : "") + "</div>";
    if (a.solde) html += '<label class="inv-check"><input type="checkbox" id="fi-solde" checked>Le relevé indique un solde de ' + euro(a.solde.solde) + " au " + dateFr(a.solde.le) + " : le garder comme solde du compte à cette date</label>";
    if (a.format === "csv" && a.colonnes && !a.profil) {
      const largeur = Math.max(a.entetes ? a.entetes.length : 0, ...(a.exemple || []).map((r) => r.length), 1);
      const c = a.colonnes;
      html += '<details class="fi-colonnes"' + (a.lignes.length ? "" : " open") + "><summary>Colonnes du fichier (si quelque chose cloche)</summary><div class=\"fin-form\">" +
        choixColonne("Date", c.date, a.entetes, largeur) + choixColonne("Libellé", c.libelle && c.libelle[0], a.entetes, largeur) +
        choixColonne("Montant", c.montant, a.entetes, largeur) + choixColonne("Débit", c.debit, a.entetes, largeur) + choixColonne("Crédit", c.credit, a.entetes, largeur) +
        '<label class="inv-check"><input type="checkbox" id="fi-inverser"' + (a.inverser ? " checked" : "") + ">Dépenses en positif (inverser le signe)</label>" +
        '<button class="obs-bt" id="fi-relire">Relire avec ces colonnes</button></div></details>';
    }
    if (a.lignes.length) {
      html += '<div class="fi-table-zone"><table class="fi-table"><thead><tr><th><input type="checkbox" id="fi-tout" checked aria-label="Tout cocher"></th><th>Date</th><th>Libellé</th><th>Montant</th><th>État</th><th>Catégorie</th></tr></thead><tbody>' +
        a.lignes.map((l, i) => '<tr class="' + l.statut + (l.importer ? "" : " decoche") + '"><td><input type="checkbox" data-li="' + i + '"' + (l.importer ? " checked" : "") + "></td>" +
          "<td>" + dateFr(l.date, true) + "</td><td>" + esc(l.libelle) + "</td>" +
          '<td class="fin-montant ' + l.type + '">' + euro(l.montant, true) + "</td>" +
          '<td><span class="fin-badge ' + l.statut + '" title="' + escA(l.rapprocher_libelle || "") + '">' + STATUTS[l.statut] + "</span>" +
            (NATURES[l.nature] ? ' <span class="fin-badge" title="' + escA(NATURES[l.nature][1]) + '">' + NATURES[l.nature][0] + "</span>" : "") + "</td>" +
          "<td>" + (l.type === "depense" && l.statut === "nouveau" ? '<select class="inv-input" data-lc="' + i + '">' + options(etat.categories, l.categorie_id, "Sans catégorie") + "</select>" : "") + "</td></tr>").join("") +
        "</tbody></table></div>" +
        '<div class="fin-form"><button class="inv-add" id="fi-importer" style="background:var(--finance)">Importer les lignes cochées</button>' +
        '<button class="obs-bt" id="fi-abandon">Abandonner</button></div>';
    }
    z.innerHTML = html;
    const relire = $("fi-relire");
    if (relire) relire.addEventListener("click", () => {
      const v = (k) => Number(z.querySelector('[data-col="' + k + '"]').value);
      const lib = v("libellé");
      lireFichier({ date: v("date"), libelle: lib >= 0 ? [lib] : [], montant: v("montant"), debit: v("débit"), credit: v("crédit"), inverser: $("fi-inverser").checked });
    });
    const tout = $("fi-tout");
    if (tout) tout.addEventListener("change", () => z.querySelectorAll("[data-li]").forEach((c) => { c.checked = tout.checked; }));
    const imp = $("fi-importer");
    if (imp) imp.addEventListener("click", importer);
    const ab = $("fi-abandon");
    if (ab) ab.addEventListener("click", () => { etat.apercu = null; rendreApercu(); });
  }
  async function importer() {
    const a = etat.apercu, z = $("fi-apercu");
    const lignes = a.lignes.map((l, i) => {
      const c = z.querySelector('[data-lc="' + i + '"]');
      return Object.assign({}, l, { importer: z.querySelector('[data-li="' + i + '"]').checked, categorie_id: c ? (c.value || null) : l.categorie_id });
    });
    try {
      const r = await appel("/api/finance/import", "POST", { compte_id: a.compte_id, nom_fichier: a.nom_fichier, format: a.format,
        lignes: lignes, solde: a.solde, maj_solde: $("fi-solde") ? $("fi-solde").checked : false });
      etat.apercu = null; rendreApercu(); $("fi-fichier").value = "";
      msg("fi-msg", "Import terminé : " + r.ajoutees + " mouvement(s) ajouté(s), " + r.rapprochees + " saisie(s) reconnue(s), " + r.doublons + " doublon(s) écarté(s).", "ok");
      await chargerReferentiels(); chargerImports();
    } catch (x) { msg("fi-msg", x.message, "err"); }
  }
  async function chargerImports() {
    let l;
    try { l = await appel("/api/finance/imports"); } catch (e) { return; }
    $("fi-historique").innerHTML = l.length ? l.map((i) =>
      '<div class="row"><div><div class="name">' + esc(i.nom_fichier || "Relevé") + " → " + esc(i.compte_nom) + "</div>" +
      '<div class="meta">le ' + new Date(i.importe_le).toLocaleDateString("fr-FR") + (i.du ? " · opérations du " + dateFr(i.du, true) + " au " + dateFr(i.au) : "") +
      " · " + i.ajoutees + " ajoutée(s), " + i.rapprochees + " reconnue(s), " + i.doublons + " doublon(s)</div></div>" +
      '<div class="inv-right">' + (i.restantes ? '<button class="obs-bt danger" data-annuler-import="' + i.id + '">Annuler l\'import</button>' : "") + "</div></div>").join("")
      : '<div class="empty">Aucun import pour l\'instant.</div>';
  }
  async function annulerImport(e) {
    const b = e.target.closest("[data-annuler-import]");
    if (!b) return;
    if (!confirm("Annuler cet import ? Les mouvements qu'il a ajoutés partent à la corbeille (30 jours).")) return;
    try {
      const r = await appel("/api/finance/imports/" + b.getAttribute("data-annuler-import"), "DELETE");
      msg("fi-msg", r.mouvements + " mouvement(s) retiré(s).", "ok");
      await chargerReferentiels(); chargerImports();
    } catch (x) { msg("fi-msg", x.message, "err"); }
  }

  // ---------------------------------------------------------------- Branchements
  $("fin-onglets").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => afficherOnglet(b.getAttribute("data-v"))));
  $("fin-prev").addEventListener("click", reculer);
  $("fin-next").addEventListener("click", avancer);
  $("fin-vue").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    etat.vue = b.getAttribute("data-vue");
    $("fin-vue").querySelectorAll("button").forEach((x) => x.classList.toggle("actif", x === b));
    rafraichir();
  }));
  $("fin-unite").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    etat.unite = b.getAttribute("data-unite");
    $("fin-unite").querySelectorAll("button").forEach((x) => x.classList.toggle("actif", x === b));
    rafraichir();
  }));
  $("fin-bilan-compte").addEventListener("change", rafraichir);
  $("fin-dep-add").addEventListener("click", () => ajouter("depense"));
  $("fin-rev-add").addEventListener("click", () => ajouter("revenu"));
  $("fin-detail").addEventListener("click", actionLigne);
  $("fm-liste").addEventListener("click", actionLigne);
  ["fm-compte", "fm-cat", "fm-type", "fm-du", "fm-au"].forEach((id) => $(id).addEventListener("change", () => chargerMouvements(true)));
  $("fm-q").addEventListener("input", () => { clearTimeout(minuterie); minuterie = setTimeout(() => chargerMouvements(true), 300); });
  $("fm-plus").addEventListener("click", () => chargerMouvements(false));
  $("fc-liste").addEventListener("click", actionCompte);
  $("fc-ajouter").addEventListener("click", ajouterCompte);
  $("fv-ajouter").addEventListener("click", ajouterVirement);
  $("fin-projets").addEventListener("click", actionProjet);
  $("fin-projets").addEventListener("change", majSomme);
  $("fin-prj-comptes").addEventListener("change", majSomme);
  $("fin-prj-add").addEventListener("click", ajouterProjet);
  $("fb-prev").addEventListener("click", () => { const b = etat.budget; b.mois--; if (b.mois < 1) { b.mois = 12; b.annee--; } chargerBudgets(); });
  $("fb-next").addEventListener("click", () => { const b = etat.budget; b.mois++; if (b.mois > 12) { b.mois = 1; b.annee++; } chargerBudgets(); });
  $("fb-liste").addEventListener("change", changerBudget);
  $("fb-liste").addEventListener("click", supprimerCategorie);
  $("fb-liste").addEventListener("click", deplierBudget);
  $("fmr-liste").addEventListener("click", actionMoisRegle);
  $("fin-cat-add").addEventListener("click", ajouterCategorie);
  $("fin-cat-nom").addEventListener("keydown", (e) => { if (e.key === "Enter") ajouterCategorie(); });
  $("fr-ajouter").addEventListener("click", ajouterRegle);
  $("fr-appliquer").addEventListener("click", appliquerRegles);
  $("fr-liste").addEventListener("click", actionRegle);
  $("fa-liste").addEventListener("click", actionAbonnement);
  $("fa-suggestions").addEventListener("click", suivreSuggestion);
  $("fa-ajouter").addEventListener("click", ajouterAbonnement);
  $("fi-lire").addEventListener("click", () => lireFichier(null));
  $("fi-historique").addEventListener("click", annulerImport);

  ["fin-dep-date", "fin-rev-date", "fv-date"].forEach((id) => { $(id).value = AUJ; });

  // Utilisé par les opérations récurrentes (gagnetemps.js).
  window.HubFinance = { rafraichir: toutRafraichir };

  Hub.auChargement("finance", async function () {
    await chargerReferentiels();
    CHARGEURS[etat.onglet]();
  });
})();
