/* =========================================================
   MODULE MACROS DU JOUR — journal alimentaire (/api/journal)
   Aliments via Open Food Facts (comme le frigo) ou portions de recettes.
   + Calories (/api/nutrition) : charge d'entraînement du jour, objectif
     automatique, dépense de la montre, bilan et macros cibles (préfixe nu-).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("mj-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function r1(v) { return (Math.round((v || 0) * 10) / 10).toLocaleString("fr-FR"); }
  function gEnt(v) { return Math.round(v || 0).toLocaleString("fr-FR"); }
  function signe(v) { return (v > 0 ? "+" : v < 0 ? "−" : "") + gEnt(Math.abs(v)); }
  function hm(min) {
    if (min == null) return "—";
    const h = Math.floor(min / 60), m = Math.round(min % 60);
    return h > 0 ? h + "h" + String(m).padStart(2, "0") : m + " min";
  }

  function isoLocal(d) {
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }
  const ISO_AUJ = isoLocal(new Date());
  const etat = { jour: ISO_AUJ, recettes: [], nutri: null };
  let resultats = [];
  let rechNum = 0;        // numéro de la dernière recherche

  // ---------- Bloc « Calories » : styles et structure (créés ici) ----------
  const NIV_COUL = { repos: "var(--faint)", leger: "var(--sommeil)", modere: "var(--frigo)",
                     intense: "var(--inventaire)", tres_intense: "var(--sport)" };
  const ICONES = { course: "🏃", velo: "🚴", natation: "🏊", autre: "⏱" };
  const LIB_BUT = { prise: "prise", maintien: "maintien", perte: "perte" };
  const css = `
  .nu{background:var(--bg-2);border:1px solid var(--line-2);border-radius:3px;padding:12px;margin:4px 0 16px}
  .nu-ligne{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
  .nu-badge{font-family:var(--mono);font-size:11px;letter-spacing:.04em;padding:3px 9px;border-radius:999px;border:1px solid currentColor}
  .nu-seances{font-size:12.5px;color:var(--muted)}
  .nu-ligne .icon-btn{margin-left:auto}
  .nu-liste{font-family:var(--mono);font-size:11.5px;color:var(--muted);margin-top:6px;line-height:1.7}
  .nu-liste .ok{color:var(--frigo)}
  .nu-calcul{font-size:13px;margin-top:10px;line-height:1.5}
  .nu-calcul b{font-family:var(--mono)}
  .nu-calcul small{color:var(--faint);font-size:11.5px;display:block}
  .nu-bilan{font-family:var(--mono);font-size:12px;color:var(--muted);margin-top:6px}
  .nu-macros{display:grid;gap:7px;margin-top:12px}
  .nu-m{display:grid;grid-template-columns:78px 1fr 112px;align-items:center;gap:8px;font-size:12px}
  .nu-m .lib{color:var(--muted)}
  .nu-m .val{font-family:var(--mono);text-align:right;color:var(--muted)}
  .nu-m .val b{color:var(--txt)}
  .nu-jauge{height:7px;background:var(--card-hi);border-radius:4px;overflow:hidden}
  .nu-jauge span{display:block;height:100%;border-radius:4px}
  .nu-aide{font-size:11.5px;color:var(--faint);line-height:1.5;margin-top:8px}
  .nu-reglages{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;border-top:1px dashed var(--line-2);margin-top:10px;padding-top:10px}
  .nu-reglages label{display:flex;flex-direction:column;gap:4px;font-family:var(--mono);font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;color:var(--faint)}
  .nu-reglages .inv-input{width:110px}
  .nu-reglages p{flex-basis:100%;font-size:11.5px;color:var(--faint);line-height:1.5;margin:0}
  @media (max-width:680px){ .nu-m{grid-template-columns:66px 1fr 100px} .nu-reglages .inv-input{width:96px} }
  `;
  const style = document.createElement("style");
  style.id = "nu-style";
  style.textContent = css;
  document.head.appendChild(style);

  const bloc = document.createElement("div");
  bloc.className = "nu";
  bloc.id = "nu";
  bloc.innerHTML =
    '<div class="nu-ligne">' +
      '<span class="nu-badge" id="nu-niveau">…</span>' +
      '<span class="nu-seances" id="nu-seances"></span>' +
      '<button type="button" class="icon-btn" id="nu-reglages-btn" title="Réglages calories (poids, but…)" aria-label="Réglages calories" aria-expanded="false" aria-controls="nu-reglages">⚙</button>' +
    "</div>" +
    '<div class="nu-liste" id="nu-liste"></div>' +
    '<div class="nu-calcul" id="nu-calcul"></div>' +
    '<div class="nu-bilan" id="nu-bilan"></div>' +
    '<div class="nu-macros" id="nu-macros"></div>' +
    '<div class="nu-aide" id="nu-aide"></div>' +
    '<div class="nu-reglages" id="nu-reglages" hidden>' +
      '<label>Poids (kg)<input class="inv-input" id="nu-poids" type="number" min="30" max="200" step="0.1"></label>' +
      '<label>But<select class="inv-input" id="nu-but"><option value="prise">Prise</option><option value="maintien">Maintien</option><option value="perte">Perte</option></select></label>' +
      '<label>Écart (kcal/j)<input class="inv-input" id="nu-ecart" type="number" min="-1000" max="1000" step="10"></label>' +
      '<label>Dépense de base<input class="inv-input" id="nu-base" type="number" min="1000" max="5000" step="10" placeholder="auto"></label>' +
      '<label>Protéines g/kg<input class="inv-input" id="nu-prot" type="number" min="0.8" max="3" step="0.1"></label>' +
      '<label>Lipides min g/kg<input class="inv-input" id="nu-lip" type="number" min="0.5" max="2" step="0.1"></label>' +
      '<button type="button" class="inv-add" id="nu-enregistrer" style="background:var(--recettes)">Enregistrer</button>' +
      "<p>Dépense de base : ce que tu dépenses un jour sans séance. Le hub la calcule seul avec les calories de la montre " +
      "dès 5 jours connus ; avant, il utilise la valeur saisie ici. Écart vide = valeur du but (+250, 0 ou −300). " +
      "Les séances prévues sont celles du calendrier « Sport » ; écris leur durée dans le titre (« Vélo 2h », « Course 1h15 », « Natation 45 min »), sinon 1 h.</p>" +
    "</div>";
  const tete = document.querySelector("#mj-card .mj-head");
  if (tete && tete.parentNode) tete.parentNode.insertBefore(bloc, tete.nextSibling);

  function macros100(p) {
    const b = [];
    if (p.kcal != null) b.push("<b>" + gEnt(p.kcal) + "</b> kcal");
    if (p.proteines != null) b.push(r1(p.proteines) + " g P");
    if (p.glucides != null) b.push(r1(p.glucides) + " g G");
    if (p.lipides != null) b.push(r1(p.lipides) + " g L");
    return b.length ? b.join(" · ") + " / 100 g" : "macros non renseignées";
  }

  function libelleJour() {
    if (etat.jour === ISO_AUJ) return "Aujourd'hui";
    const d = new Date(etat.jour + "T00:00:00");
    const s = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    return s.charAt(0).toUpperCase() + s.slice(1);
  }

  async function charger() {
    let d, n = null;
    try {
      const [rj, rn] = await Promise.all([
        fetch("/api/journal?jour=" + etat.jour),
        fetch("/api/nutrition/jour?jour=" + etat.jour).catch(() => null),
      ]);
      d = await rj.json();
      if (rn && rn.ok) n = await rn.json();
    } catch (e) { message("Chargement impossible.", "err"); return; }
    etat.nutri = n;
    $("mj-date").textContent = libelleJour();
    $("mj-sub").textContent = d.entrees.length + (d.entrees.length > 1 ? " repas" : " repas");
    const t = d.totaux || { kcal: 0, proteines: 0, glucides: 0, lipides: 0 };
    $("mj-kcal").textContent = gEnt(t.kcal);
    // objectif fixe (ne pas écraser pendant que l'utilisateur tape)
    if (document.activeElement !== $("mj-obj")) $("mj-obj").value = d.kcal_objectif != null ? d.kcal_objectif : "";
    // En mode automatique, l'objectif fixe ne sert pas : on masque son champ.
    const auto = n && n.objectif && n.objectif.mode === "auto";
    const lab = $("mj-obj").closest("label");
    if (lab) lab.hidden = !!auto;
    const objectif = n && n.objectif && n.objectif.kcal != null ? n.objectif.kcal : d.kcal_objectif;
    majObjectifAffichage(t.kcal, objectif);
    // barre P/G/L (proportions en grammes)
    const pgl = (t.proteines || 0) + (t.glucides || 0) + (t.lipides || 0);
    const w = (v) => (pgl > 0 ? (v || 0) / pgl * 100 : 0);
    const segs = $("mj-track").children;
    segs[0].style.width = w(t.proteines) + "%";
    segs[1].style.width = w(t.glucides) + "%";
    segs[2].style.width = w(t.lipides) + "%";
    $("mj-p").textContent = r1(t.proteines) + " g";
    $("mj-g").textContent = r1(t.glucides) + " g";
    $("mj-l").textContent = r1(t.lipides) + " g";
    renderListe(d.entrees);
    renderNutrition(n, t);
  }

  function majObjectifAffichage(kcal, objectif) {
    if (objectif != null && objectif > 0) {
      $("mj-kcal-obj").textContent = "/ " + gEnt(objectif) + " kcal";
      const reste = objectif - (kcal || 0);
      $("mj-reste").textContent = reste >= 0
        ? "reste " + gEnt(reste) + " kcal"
        : "dépassé de " + gEnt(-reste) + " kcal";
      $("mj-reste").style.color = reste >= 0 ? "var(--faint)" : "var(--sport)";
    } else {
      $("mj-kcal-obj").textContent = "kcal";
      $("mj-reste").textContent = "Renseigne ton poids et ta dépense de base (⚙), ou un objectif fixe →";
      $("mj-reste").style.color = "var(--faint)";
    }
  }

  // ---------- Bloc « Calories » ----------
  function renderNutrition(n, t) {
    if (!n) {
      $("nu-niveau").textContent = "Calories indisponibles";
      $("nu-seances").textContent = ""; $("nu-liste").innerHTML = ""; $("nu-calcul").innerHTML = "";
      $("nu-bilan").textContent = ""; $("nu-macros").innerHTML = ""; $("nu-aide").textContent = "";
      return;
    }
    const ch = n.charge, o = n.objectif, reg = n.reglages;
    const badge = $("nu-niveau");
    badge.textContent = "Charge : " + ch.libelle;
    badge.style.color = NIV_COUL[ch.niveau] || "var(--muted)";
    const nbFaites = ch.faites.length, prevuesRest = ch.prevues.filter((p) => !p.faite);
    $("nu-seances").textContent = ch.minutes > 0
      ? hm(ch.minutes) + " de séance · ≈ " + gEnt(ch.kcal) + " kcal"
      : (etat.jour < ISO_AUJ ? "aucune séance ce jour" : "aucune séance faite ni prévue");
    // Détail des séances : faites, puis prévues pas encore faites
    const lignes = ch.faites.map((s) =>
      '<div><span class="ok">✓</span> ' + (ICONES[s.sport] || "⏱") + " " + esc(s.debut || "") + " · " + hm(s.minutes) +
      " · " + gEnt(s.kcal) + " kcal <span style=\"color:var(--faint)\">(" + esc(s.source_kcal) + ")</span></div>");
    ch.prevues.forEach((p) => {
      if (p.faite) {
        lignes.push('<div style="color:var(--faint)">✓ prévu « ' + esc(p.titre) + " » → fait</div>");
      } else if (etat.jour >= ISO_AUJ) {
        lignes.push("<div>◷ " + (ICONES[p.sport] || "⏱") + " " + esc(p.heure || "") + " « " + esc(p.titre) + " » · " +
          hm(p.minutes) + (p.duree_lue ? "" : " (durée par défaut)") + " · ≈ " + gEnt(p.kcal) + " kcal</div>");
      } else {
        lignes.push('<div style="color:var(--faint)">✗ prévu « ' + esc(p.titre) + " » → non fait</div>");
      }
    });
    $("nu-liste").innerHTML = lignes.join("");
    // Calcul de l'objectif, lisible
    const calc = $("nu-calcul");
    if (o.mode === "auto") {
      const butTxt = reg.but === "perte" && o.ecart === 0 && reg.ecart !== 0
        ? "perte (pas de déficit un jour " + ch.libelle.toLowerCase() + ")"
        : LIB_BUT[reg.but] + " " + signe(o.ecart);
      calc.innerHTML = "Objectif <b>" + gEnt(o.kcal) + " kcal</b> = base " + gEnt(o.base) + " + séances " + gEnt(o.seances) +
        " + " + esc(butTxt) +
        "<small>Base " + (o.source_base === "montre" ? "calculée sur " + o.jours_base + " jours de la montre" : "saisie à la main (" +
          o.jours_base + "/5 jours de la montre connus)") +
        (o.releve ? " · objectif relevé pour couvrir les macros minimales" : "") + "</small>";
    } else if (o.mode === "fixe") {
      calc.innerHTML = "Objectif fixe <b>" + gEnt(o.kcal) + " kcal</b>" +
        "<small>Mode automatique dès que la dépense de base est connue (" + o.jours_base + "/5 jours de la montre, ou saisie dans ⚙).</small>";
    } else {
      calc.innerHTML = "<small>Pas encore d'objectif : renseigne ta dépense de base dans ⚙ (ou attends 5 jours de calories de la montre).</small>";
    }
    // Dépense de la montre et bilan
    const dep = n.depense;
    if (dep) {
      $("nu-bilan").textContent = "Dépense de la montre " + gEnt(dep.kcal) + " kcal" + (dep.provisoire ? " (au fil de la journée)" : "") +
        " · bilan " + signe(n.bilan) + " kcal" + (dep.provisoire ? " pour l'instant" : "");
    } else {
      $("nu-bilan").textContent = "Dépense de la montre : pas encore reçue pour ce jour.";
    }
    // Macros : mangé / cible
    const c = n.cibles, zm = $("nu-macros");
    if (c) {
      const ligne = (lib, mange, cible, coul, info) => {
        const pct = cible > 0 ? Math.min(mange / cible * 100, 100) : 0;
        return '<div class="nu-m" title="' + esc(info) + '"><span class="lib">' + lib + '</span>' +
          '<div class="nu-jauge"><span style="width:' + pct + "%;background:" + coul + '"></span></div>' +
          '<span class="val"><b>' + gEnt(mange) + "</b> / " + gEnt(cible) + " g</span></div>";
      };
      zm.innerHTML =
        ligne("Protéines", t.proteines, c.proteines, "var(--frigo)", r1(c.proteines_gkg) + " g/kg") +
        ligne("Glucides", t.glucides, c.glucides, "var(--inventaire)", "au moins " + gEnt(c.glucides_min) + " g (" + r1(c.glucides_gkg) + " g/kg, fourchette " + ch.fourchette_glucides + " g/kg)") +
        ligne("Lipides", t.lipides, c.lipides, "var(--sport)", "minimum " + gEnt(c.lipides_min) + " g (" + r1(c.lipides_gkg) + " g/kg)");
      $("nu-aide").textContent = "Journée « " + ch.libelle.toLowerCase() + " » : glucides au moins " + r1(c.glucides_gkg) +
        " g/kg (fourchette " + ch.fourchette_glucides + " g/kg), protéines " + r1(c.proteines_gkg) +
        " g/kg, lipides ≈ 30 % des calories (au moins " + r1(c.lipides_gkg) + " g/kg) ; le reste va aux glucides.";
    } else {
      zm.innerHTML = "";
      $("nu-aide").textContent = "Renseigne ton poids (⚙) pour avoir tes cibles de protéines, glucides et lipides.";
    }
    // Réglages (sans écraser une saisie en cours)
    const champ = (id, v) => { if (document.activeElement !== $(id)) $(id).value = v == null ? "" : v; };
    champ("nu-poids", reg.poids); champ("nu-ecart", reg.ecart); champ("nu-base", reg.base_manuelle);
    champ("nu-prot", reg.proteines_gkg); champ("nu-lip", reg.lipides_gkg);
    if (document.activeElement !== $("nu-but")) $("nu-but").value = reg.but;
  }

  async function sauverReglages() {
    const val = (id) => { const v = $(id).value.trim(); return v === "" ? null : v; };
    const corps = { poids: val("nu-poids"), but: $("nu-but").value, ecart: val("nu-ecart"),
                    base_manuelle: val("nu-base"), proteines_gkg: val("nu-prot"), lipides_gkg: val("nu-lip") };
    // But changé sans toucher à l'écart : l'écart reprend la valeur du nouveau but.
    if (etat.nutri && corps.but !== etat.nutri.reglages.but && String(corps.ecart) === String(etat.nutri.reglages.ecart)) {
      corps.ecart = null;
    }
    try {
      const rep = await fetch("/api/nutrition/reglages", {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps),
      });
      if (!rep.ok) {
        let txt = "Réglages refusés.";
        try { txt = (await rep.json()).detail || txt; } catch (e) { /* réponse non JSON */ }
        message(txt, "err"); return;
      }
      message("Réglages enregistrés.", "ok");
      await charger();
    } catch (e) { message("Échec de l'enregistrement des réglages.", "err"); }
  }

  function renderListe(entrees) {
    const z = $("mj-liste");
    if (!entrees.length) {
      z.innerHTML = '<div class="empty">Rien d\'enregistré ce jour. Ajoute un aliment ou une recette ci-dessous.</div>';
      return;
    }
    z.innerHTML = '<div class="list">' + entrees.map((e) =>
      '<div class="mj-row">' +
        '<div class="nm">' + esc(e.nom) + (e.detail ? ' <span class="gr">' + esc(e.detail) + "</span>" : "") + "</div>" +
        '<span class="kc">' + gEnt(e.kcal) + " kcal</span>" +
        '<button class="icon-btn danger" data-del="' + e.id + '" title="Retirer">✕</button>' +
      "</div>"
    ).join("") + "</div>";
    z.querySelectorAll("[data-del]").forEach((b) =>
      b.addEventListener("click", () => supprimer(b.getAttribute("data-del"))));
  }

  async function ajouter(entree) {
    try {
      const rep = await fetch("/api/journal", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.assign({ jour: etat.jour }, entree)),
      });
      if (!rep.ok) throw new Error();
      await charger();
      message("« " + entree.nom + " » ajouté.", "ok");
    } catch (e) { message("Échec de l'ajout.", "err"); }
  }

  async function supprimer(id) {
    try {
      const rep = await fetch("/api/journal/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      await charger();
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  // ---- Recherche d'aliment (Open Food Facts) ----
  async function rechercher() {
    const q = $("mj-rech").value.trim();
    if (!q) return;
    const zone = $("mj-resultats");
    zone.innerHTML = '<div class="mj-reste" style="margin:6px 0">Recherche…</div>';
    const n = ++rechNum;
    try { await Hub.chercherAliments(q, (liste, fini) => { if (n === rechNum) rendreResultats(zone, liste, fini); }); }
    catch (e) { if (n !== rechNum) return; zone.innerHTML = ""; message("Recherche impossible (le serveur a-t-il Internet ?).", "err"); return; }
  }

  // Appelée une ou deux fois (lot 40) : aliments de base d'abord, puis produits du commerce en dessous,
  // sans toucher aux lignes déjà affichées (un grammage en cours de saisie reste en place).
  function rendreResultats(zone, liste, fini) {
    const debut = zone.querySelector("[data-add]") ? resultats.length : 0;
    resultats = liste;
    if (!debut) zone.innerHTML = "";
    const attente = zone.querySelector("[data-attente]");
    if (attente) attente.remove();
    if (!resultats.length) { zone.innerHTML = '<div class="mj-reste" style="margin:6px 0">Aucun produit trouvé.</div>'; return; }
    zone.insertAdjacentHTML("beforeend", resultats.slice(debut).map((p, k) => { const i = debut + k; return (
      '<div class="stock-result">' +
        '<div class="info">' +
          '<div class="n">' + esc(p.nom) + (p.marque ? ' <span style="color:var(--faint)">· ' + esc(p.marque) + "</span>" : "") + "</div>" +
          '<div class="m">' + macros100(p) + "</div>" +
        "</div>" +
        '<input class="inv-input rec-gram" type="number" min="0" step="1" value="100" data-g="' + i + '" title="grammes" aria-label="grammes">' +
        '<button class="inv-add" data-add="' + i + '" style="background:var(--recettes);flex:none">Ajouter</button>' +
      "</div>"
    ); }).join("") + (fini ? "" : '<div data-attente class="mj-reste" style="margin:6px 0">Produits du commerce : recherche…</div>'));
    Array.from(zone.querySelectorAll("[data-add]")).slice(debut).forEach((b) => b.addEventListener("click", () => {
      const i = +b.getAttribute("data-add");
      const inp = zone.querySelector('[data-g="' + i + '"]');
      const g = parseFloat(inp && inp.value) || 100;
      const p = resultats[i]; const f = g / 100;
      ajouter({
        nom: p.nom, detail: gEnt(g) + " g",
        kcal: p.kcal != null ? p.kcal * f : null,
        proteines: p.proteines != null ? p.proteines * f : null,
        glucides: p.glucides != null ? p.glucides * f : null,
        lipides: p.lipides != null ? p.lipides * f : null,
      });
      rechNum++;                       // la suite de cette recherche n'est plus attendue
      $("mj-rech").value = ""; zone.innerHTML = ""; resultats = [];
    }));
  }

  // ---- Ajout d'une portion de recette ----
  async function chargerRecettes() {
    try { etat.recettes = await (await fetch("/api/recettes")).json(); }
    catch (e) { etat.recettes = []; }
    const sel = $("mj-recette");
    const garde = sel.value;
    sel.innerHTML = '<option value="">— choisir une recette —</option>' +
      etat.recettes.map((r) => '<option value="' + r.id + '">' + esc(r.nom) + "</option>").join("");
    sel.value = garde;
  }

  function ajouterRecette() {
    const id = $("mj-recette").value;
    if (!id) { message("Choisis une recette.", "err"); return; }
    const r = etat.recettes.find((x) => String(x.id) === String(id));
    if (!r) return;
    const nbPort = parseFloat($("mj-portions").value) || 1;
    const parPortion = Math.max(r.portions || 1, 1);
    const t = r.totaux || {};
    const f = nbPort / parPortion;  // fraction de la recette totale
    ajouter({
      nom: r.nom,
      detail: (nbPort === 1 ? "1 portion" : r1(nbPort) + " portions"),
      kcal: (t.kcal || 0) * f,
      proteines: (t.proteines || 0) * f,
      glucides: (t.glucides || 0) * f,
      lipides: (t.lipides || 0) * f,
    });
  }

  // ---- Objectif kcal fixe (utilisé tant que le mode automatique n'est pas possible) ----
  async function sauverObjectif() {
    const v = $("mj-obj").value.trim();
    try {
      await fetch("/api/reglages", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cle: "kcal_objectif", valeur: v === "" ? null : v }),
      });
    } catch (e) { /* silencieux */ }
    await charger();
  }

  // ---- Navigation jour ----
  function naviguer(delta) {
    const d = new Date(etat.jour + "T00:00:00");
    d.setDate(d.getDate() + delta);
    etat.jour = isoLocal(d);
    charger();
  }

  $("mj-prev").addEventListener("click", () => naviguer(-1));
  $("mj-next").addEventListener("click", () => naviguer(1));
  $("mj-rech-btn").addEventListener("click", rechercher);
  $("mj-rech").addEventListener("keydown", (e) => { if (e.key === "Enter") rechercher(); });
  $("mj-recette-btn").addEventListener("click", ajouterRecette);
  $("mj-recette").addEventListener("focus", chargerRecettes);
  $("mj-obj").addEventListener("change", sauverObjectif);
  $("nu-reglages-btn").addEventListener("click", () => {
    const p = $("nu-reglages"); p.hidden = !p.hidden;
    $("nu-reglages-btn").setAttribute("aria-expanded", String(!p.hidden));
  });
  $("nu-enregistrer").addEventListener("click", sauverReglages);

  window.HubMacros = { rafraichir: charger };
  // Utilisé par le frigo (« Manger », « Je mange », lot 32) pour mettre à jour le journal du jour.
  window.HubMacros = { rafraichir: charger };

  Hub.auChargement("cuisine", function () { chargerRecettes(); charger(); });
})();
