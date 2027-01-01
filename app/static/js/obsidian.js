/* =========================================================
   MODULE NOTES OBSIDIAN — le coffre Obsidian dans le hub (/api/obsidian)
   Arborescence de tes dossiers, lecture en Markdown (liens [[…]], étiquettes,
   cases à cocher, encadrés), modification avec sauvegarde automatique
   protégée (refus si la note a changé dans Obsidian entre-temps), retroliens,
   renommer / déplacer (les liens sont mis à jour), historique des versions,
   corbeille du coffre (.trash), import du .zip du coffre (avec aperçu) et
   export en .zip pour rapporter les modifications dans Obsidian.
   Bibliothèques locales : marked (Markdown) et DOMPurify (nettoyage du HTML).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  if (!$("obs-card")) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function escA(s) { return esc(s).replace(/"/g, "&quot;"); }
  function message(t, type) { const z = $("obs-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function etat(t) { $("obs-etat").textContent = t || ""; }
  function lireLocal(cle, defaut) { try { return JSON.parse(localStorage.getItem(cle)) || defaut; } catch (e) { return defaut; } }
  function ecrireLocal(cle, v) { try { localStorage.setItem(cle, JSON.stringify(v)); } catch (e) {} }

  const CLE_OUVERTS = "hub-obsidian-dossiers-v1";
  let actif = false;
  let arbre = { dossiers: [], notes: [], fiches: [], import: null };
  let cibles = [];                    // tout ce qu'un [[lien]] peut viser : notes et fiches de contact
  let fichierImport = null, partieImport = "miennes";      // l'onglet où l'import a commencé, même si on en change ensuite
  let ouverts = new Set(lireLocal(CLE_OUVERTS, []));
  let dossierCourant = "";            // dossier sélectionné (pour « ＋ Note » et « ＋ Dossier »)
  let note = null;                    // note ouverte : {chemin, titre, contenu, mtime, …}
  let envoye = null;                  // dernier contenu enregistré
  let edition = false;                // false = lecture, true = modification
  let bloque = false;                 // enregistrement suspendu (conflit à régler)
  let filtreTag = "";
  let minuteur = null, minuteurRecherche = null;

  function quand(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short", year: "numeric" }) +
      " à " + d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  function titreDe(chemin) { const b = chemin.split("/").pop(); return b.replace(/\.md$/i, ""); }
  function dossierDe(chemin) { const i = chemin.lastIndexOf("/"); return i < 0 ? "" : chemin.slice(0, i); }
  async function api(url, options) {
    const r = await fetch(url, options);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      const e = new Error(typeof d.detail === "string" ? d.detail : (d.detail && d.detail.message) || "Erreur " + r.status);
      e.statut = r.status; e.detail = d.detail; throw e;
    }
    return d;
  }
  function json(methode, corps) { return { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) }; }

  // Sur téléphone : soit l'arborescence, soit la note.
  function modeNote(oui) { $("obs-cadre").classList.toggle("edition", !!oui); }

  // ---------------------------------------------------------------- Résolution des [[liens]] (règles d'Obsidian)
  function resoudre(cible, source) {
    let c = (cible || "").trim().replace(/\\/g, "/").replace(/^\/+/, "");
    if (/\.md$/i.test(c)) c = c.slice(0, -3);
    const cl = c.toLowerCase();
    if (!cl) return source || null;
    const notes = cibles;
    if (cl.includes("/")) {
      const exact = notes.find((n) => n.chemin.slice(0, -3).toLowerCase() === cl);
      if (exact) return exact.chemin;
      const c2 = notes.filter((n) => n.chemin.slice(0, -3).toLowerCase().endsWith("/" + cl));
      return c2.length ? c2.sort((a, b) => a.chemin.length - b.chemin.length)[0].chemin : null;
    }
    const cands = notes.filter((n) => n.titre.toLowerCase() === cl);
    if (!cands.length) return null;
    if (cands.length > 1 && source) {
      const meme = cands.find((n) => dossierDe(n.chemin) === dossierDe(source));
      if (meme) return meme.chemin;
    }
    return cands.sort((a, b) => (a.chemin.split("/").length - b.chemin.split("/").length) || (a.chemin.length - b.chemin.length))[0].chemin;
  }

  // ---------------------------------------------------------------- Rendu Markdown
  let markedPret = false;
  function preparerMarked() {
    if (markedPret || !window.marked) return;
    const TAG = /^#([^\s#!"$%&'()*+,.:;<=>?@[\]^`{|}~\\]+)/;
    marked.use({
      gfm: true, breaks: true,
      extensions: [
        {
          name: "wikilink", level: "inline",
          start(src) { const i = src.indexOf("[["); return i < 0 ? undefined : (i > 0 && src[i - 1] === "!" ? i - 1 : i); },
          tokenizer(src) {
            const m = /^(!?)\[\[([^\]|\n]*?)(?:\|([^\]\n]*))?\]\]/.exec(src);
            if (m) return { type: "wikilink", raw: m[0], embed: !!m[1], cible: m[2], alias: m[3] };
          },
          renderer(t) {
            const k = t.cible.search(/[#^]/);
            const nom = k < 0 ? t.cible : t.cible.slice(0, k);
            const ancre = k < 0 ? "" : t.cible.slice(k + 1);
            if (t.embed && /\.(png|jpe?g|gif|webp|svg|pdf|mp4|mp3)$/i.test(nom))
              return '<span class="obs-piece">📎 ' + esc(nom) + "</span>";
            const visee = resoudre(nom, note && note.chemin);
            const texte = t.alias || (ancre && !nom ? ancre : (nom + (ancre ? " › " + ancre : "")));
            return '<a href="#" class="obs-lien' + (visee ? "" : " manquant") + (t.embed ? " integre" : "") + '" data-cible="' +
              escA(nom) + '" data-ancre="' + escA(ancre) + '" title="' + escA(visee ? visee : "Note inexistante : clic pour la créer") + '">' +
              (t.embed ? "↪ " : "") + esc(texte) + "</a>";
          },
        },
        {
          name: "surligne", level: "inline",
          start(src) { const i = src.indexOf("=="); return i < 0 ? undefined : i; },
          tokenizer(src) {
            const m = /^==(?=\S)([^\n]*?\S)==/.exec(src);
            if (m) return { type: "surligne", raw: m[0], tokens: this.lexer.inlineTokens(m[1]) };
          },
          renderer(t) { return "<mark>" + this.parser.parseInline(t.tokens) + "</mark>"; },
        },
        {
          name: "etiquette", level: "inline",
          start(src) { const m = /(^|\s)#[^\s#]/.exec(src); return m ? m.index + m[1].length : undefined; },
          tokenizer(src) {
            const m = TAG.exec(src);
            if (m && !/^\d+$/.test(m[1])) return { type: "etiquette", raw: m[0], nom: m[1] };
          },
          renderer(t) { return '<a href="#" class="obs-tag" data-tag="' + escA(t.nom.toLowerCase()) + '">#' + esc(t.nom) + "</a>"; },
        },
      ],
    });
    DOMPurify.addHook("afterSanitizeAttributes", (n) => {
      if (n.tagName === "A" && /^https?:/i.test(n.getAttribute("href") || "")) {
        n.setAttribute("target", "_blank"); n.setAttribute("rel", "noopener noreferrer");
      }
    });
    markedPret = true;
  }

  // En-tête YAML (« --- … --- ») : affiché à part, sous forme de propriétés.
  function separerEntete(texte) {
    const m = /^---[ \t]*\r?\n([\s\S]*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)/.exec(texte);
    if (!m) return { proprietes: [], corps: texte };
    const proprietes = [];
    let cle = null;
    m[1].split(/\r?\n/).forEach((l) => {
      const k = /^([A-Za-z0-9_\-]+)\s*:\s*(.*)$/.exec(l);
      if (k && !/^[\s-]/.test(l)) { cle = { cle: k[1], valeurs: k[2] ? [k[2].replace(/^\[|\]$/g, "")] : [] }; proprietes.push(cle); }
      else if (cle && /^\s*-\s+/.test(l)) cle.valeurs.push(l.replace(/^\s*-\s+/, ""));
    });
    return { proprietes: proprietes, corps: texte.slice(m[0].length) };
  }

  function rendre(texte) {
    preparerMarked();
    const { proprietes, corps } = separerEntete(texte || "");
    const sansCommentaires = corps.replace(/%%[\s\S]*?%%/g, "");
    let html = window.marked ? marked.parse(sansCommentaires) : "<pre>" + esc(sansCommentaires) + "</pre>";
    html = window.DOMPurify ? DOMPurify.sanitize(html, { ADD_ATTR: ["target"] }) : esc(sansCommentaires);
    const props = proprietes.length ? '<div class="obs-props">' + proprietes.map((p) =>
      '<div class="obs-prop"><span class="obs-prop-cle">' + esc(p.cle) + "</span><span>" +
      p.valeurs.map((v) => esc(v.replace(/^["']|["']$/g, ""))).join(", ") + "</span></div>").join("") + "</div>" : "";
    const z = $("obs-lecture");
    z.innerHTML = props + (html.trim() ? html : '<p class="obs-vide-note">Note vide. Clique sur ✎ pour écrire.</p>');
    encadres(z);
    // Cases à cocher : cliquables, elles modifient la note.
    z.querySelectorAll('input[type="checkbox"]').forEach((cb, i) => {
      cb.disabled = false;
      cb.addEventListener("change", () => cocher(i, cb.checked));
    });
    z.querySelectorAll("a.obs-lien").forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault(); suivreLien(a.getAttribute("data-cible"), a.getAttribute("data-ancre"));
    }));
    z.querySelectorAll("a.obs-tag").forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault(); filtrerTag(a.getAttribute("data-tag"));
    }));
  }

  // Encadrés d'Obsidian : « > [!note] Titre ».
  function encadres(z) {
    z.querySelectorAll("blockquote").forEach((bq) => {
      const p = bq.firstElementChild;
      if (!p || p.tagName !== "P") return;
      const m = /^\[!(\w+)\]([+-]?)\s*([^\n<]*)/.exec(p.innerHTML);
      if (!m) return;
      const type = m[1].toLowerCase();
      bq.classList.add("obs-encadre", "obs-encadre-" + type);
      p.innerHTML = p.innerHTML.slice(m[0].length).replace(/^<br>\s*/, "");
      const t = document.createElement("div");
      t.className = "obs-encadre-titre";
      t.textContent = m[3].trim() || type.charAt(0).toUpperCase() + type.slice(1);
      bq.insertBefore(t, bq.firstChild);
      if (!p.textContent.trim()) p.remove();
    });
  }

  // Coche / décoche la i-ème case « - [ ] » du texte (hors blocs de code).
  async function cocher(i, coche) {
    if (!note || bloque) return;
    const lignes = note.contenu.split("\n");
    let n = -1, dansCode = false;
    for (let k = 0; k < lignes.length; k++) {
      if (/^\s*(```|~~~)/.test(lignes[k])) { dansCode = !dansCode; continue; }
      if (dansCode) continue;
      const m = /^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[)([ xX])(\])/.exec(lignes[k]);
      if (m && ++n === i) { lignes[k] = m[1] + (coche ? "x" : " ") + m[3] + lignes[k].slice(m[0].length); break; }
    }
    const texte = lignes.join("\n");
    $("obs-contenu").value = texte;
    await sauver(false, texte);
  }

  async function suivreLien(cible, ancre) {
    const visee = resoudre(cible, note && note.chemin);
    if (visee) {
      if (!note || visee !== note.chemin) await ouvrir(visee);
      if (ancre) defilerVers(ancre);
      return;
    }
    if (!cible) return;
    if (!confirm("La note « " + cible + " » n'existe pas encore. La créer ?")) return;
    const dossier = cible.includes("/") ? dossierDe(cible) : "";
    try {
      const n = await api("/api/obsidian/note", json("POST", { dossier: dossier, titre: titreDe(cible) }));
      await chargerArbre();
      remplir(n); basculerMode(true);
    } catch (e) { message("Création impossible : " + e.message, "err"); }
  }

  function defilerVers(ancre) {
    const a = ancre.toLowerCase().trim();
    const h = [...$("obs-lecture").querySelectorAll("h1,h2,h3,h4,h5,h6")].find((x) => x.textContent.toLowerCase().trim() === a);
    if (h) h.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ---------------------------------------------------------------- Arborescence
  function construire() {
    const racine = { nom: "", chemin: "", dossiers: {}, notes: [] };
    const noeud = (chemin) => {
      let n = racine;
      if (!chemin) return n;
      let acc = "";
      chemin.split("/").forEach((p) => {
        acc = acc ? acc + "/" + p : p;
        if (!n.dossiers[p]) n.dossiers[p] = { nom: p, chemin: acc, dossiers: {}, notes: [] };
        n = n.dossiers[p];
      });
      return n;
    };
    arbre.dossiers.forEach((d) => noeud(d));
    arbre.notes.forEach((x) => noeud(dossierDe(x.chemin)).notes.push(x));
    return racine;
  }

  function compter(n) { return n.notes.length + Object.values(n.dossiers).reduce((s, d) => s + compter(d), 0); }

  function htmlNoeud(n, profondeur) {
    let h = "";
    Object.values(n.dossiers).sort((a, b) => a.nom.localeCompare(b.nom, "fr", { sensitivity: "base" })).forEach((d) => {
      const ouvert = ouverts.has(d.chemin);
      h += '<div class="obs-dos' + (d.chemin === dossierCourant ? " courant" : "") + '" style="--p:' + profondeur + '" data-dos="' + escA(d.chemin) + '">' +
        '<span class="obs-chev">' + (ouvert ? "▾" : "▸") + "</span>📁 <span class='obs-nom'>" + esc(d.nom) + "</span>" +
        '<span class="obs-nb">' + compter(d) + "</span></div>";
      if (ouvert) h += htmlNoeud(d, profondeur + 1);
    });
    n.notes.sort((a, b) => a.titre.localeCompare(b.titre, "fr", { sensitivity: "base", numeric: true })).forEach((x) => {
      h += '<button type="button" class="obs-fic' + (note && note.chemin === x.chemin ? " actif" : "") + '" style="--p:' + profondeur +
        '" data-note="' + escA(x.chemin) + '"><span class="obs-nom">' + esc(x.titre) + "</span></button>";
    });
    return h;
  }

  // Lot 65 : deux onglets, tes notes et celles qui font fonctionner Navi et le hub.
  // Aucune note n'est déplacée : seul l'affichage les sépare, d'après le dossier à la racine du coffre.
  // Les fiches de contact (arbre.fiches) ne sont dans aucun des deux : elles s'ouvrent dans la page Contacts.
  const FONCTIONNEMENT = ["navi", "hub"];
  const CLE_ONGLET = "hub-obsidian-onglet-v1";
  const ONGLETS = [["miennes", "Mes notes"], ["navi", "Navi et hub"]];
  let onglet = lireLocal(CLE_ONGLET, "miennes") === "navi" ? "navi" : "miennes";
  const ongletDe = (chemin) => FONCTIONNEMENT.includes(chemin.split("/")[0].toLowerCase()) ? "navi" : "miennes";
  const ongletNote = (chemin) => chemin.includes("/") ? ongletDe(chemin) : "miennes";
  // « Racine » de l'onglet : dans celui de Navi, une nouvelle note va dans son dossier, pas dans les tiennes.
  const racineOnglet = () => onglet === "navi" ? arbre.dossiers.find((d) => d.toLowerCase() === "navi") || "Navi" : "";
  function choisirOnglet(o) {
    if (o === onglet) return false;
    onglet = o;
    ecrireLocal(CLE_ONGLET, o);
    dossierCourant = racineOnglet();
    rendreEtatIO();
    return true;
  }
  function rendreOnglets(nombres) {
    const z = $("obs-onglets");
    z.hidden = false;                   // toujours là : chaque onglet a aussi son import et son export (lot 67)
    z.querySelectorAll("button").forEach((b) => {
      const oui = b.dataset.onglet === onglet;
      b.setAttribute("aria-pressed", oui ? "true" : "false");
      b.querySelector("span").textContent = nombres[b.dataset.onglet];
    });
  }
  const compterOnglets = (notes) => { const n = { miennes: 0, navi: 0 }; notes.forEach((x) => n[ongletNote(x.chemin)]++); return n; };
  function deLOnglet(racine) {
    const d = {};
    Object.keys(racine.dossiers).forEach((k) => { if (ongletDe(k) === onglet) d[k] = racine.dossiers[k]; });
    return { dossiers: d, notes: onglet === "miennes" ? racine.notes : [] };
  }

  function rendreArbre() {
    const z = $("obs-arbre");
    rendreOnglets(compterOnglets(arbre.notes));
    if (!arbre.notes.length && !arbre.dossiers.length) {
      z.innerHTML = '<div class="empty">Le coffre est vide.<br>Importe le .zip de ton coffre Obsidian (📥 ci-dessus).</div>'; return;
    }
    z.innerHTML = htmlNoeud(deLOnglet(construire()), 0) || '<div class="empty">Aucune note ici pour l\'instant.</div>';
    z.querySelectorAll("[data-dos]").forEach((el) => el.addEventListener("click", () => {
      const c = el.getAttribute("data-dos");
      if (ouverts.has(c) && dossierCourant === c) ouverts.delete(c); else ouverts.add(c);
      dossierCourant = c;
      ecrireLocal(CLE_OUVERTS, [...ouverts]);
      rendreArbre(); majDossierCourant();
    }));
    z.querySelectorAll("[data-note]").forEach((el) => el.addEventListener("click", () => ouvrir(el.getAttribute("data-note"))));
  }

  function majDossierCourant() {
    // Le dossier de Navi, choisi d'office dans son onglet, n'a pas besoin de « supprimer » à portée de main.
    if (dossierCourant && dossierCourant === racineOnglet()) { $("obs-dossier-courant").innerHTML = "Dossier sélectionné : <b>" + esc(dossierCourant) + "</b>"; return; }
    $("obs-dossier-courant").innerHTML = dossierCourant
      ? 'Dossier sélectionné : <b>' + esc(dossierCourant) + '</b> <button type="button" class="sys-lien" id="obs-dos-ren">renommer</button>' +
        ' <button type="button" class="sys-lien" id="obs-dos-sup">supprimer</button> <button type="button" class="sys-lien" id="obs-racine">racine</button>'
      : "Dossier sélectionné : <b>racine du coffre</b>";
    const b = $("obs-racine");
    if (b) b.addEventListener("click", () => { dossierCourant = racineOnglet(); rendreArbre(); majDossierCourant(); });
    if ($("obs-dos-ren")) $("obs-dos-ren").addEventListener("click", () => renommerDossier(dossierCourant));
    if ($("obs-dos-sup")) $("obs-dos-sup").addEventListener("click", () => supprimerDossier(dossierCourant));
  }

  function deplierJusqua(chemin) {
    const parts = dossierDe(chemin).split("/").filter(Boolean);
    let acc = "";
    parts.forEach((p) => { acc = acc ? acc + "/" + p : p; ouverts.add(acc); });
    ecrireLocal(CLE_OUVERTS, [...ouverts]);
  }

  async function chargerArbre() {
    try {
      arbre = await api("/api/obsidian/arbre");
    } catch (e) { message("Impossible de lire le coffre Obsidian.", "err"); return; }
    actif = !!arbre.actif;
    cibles = arbre.notes.concat((arbre.fiches || []).map((c) => ({ chemin: c, titre: titreDe(c) })));
    if (dossierCourant && !arbre.dossiers.includes(dossierCourant)) dossierCourant = racineOnglet();
    if (!dossierCourant) dossierCourant = racineOnglet();
    document.dispatchEvent(new Event("hub:obsidian"));
    $("obs-inactif").hidden = actif;
    $("obs-cadre").hidden = !actif;
    $("obs-io").hidden = !actif;
    $("obs-sub").textContent = actif ? arbre.notes.length + " note" + (arbre.notes.length > 1 ? "s" : "") + " · " +
      arbre.dossiers.length + " dossier" + (arbre.dossiers.length > 1 ? "s" : "") : "indisponible";
    if (!actif) return;
    rendreEtatIO();
    if (!$("obs-recherche").value.trim() && !filtreTag) rendreArbre();
    majDossierCourant();
  }

  // ---------------------------------------------------------------- Recherche et étiquettes
  async function rechercher() {
    const q = $("obs-recherche").value.trim();
    if (!q && !filtreTag) { rendreArbre(); return; }
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (filtreTag) p.set("etiquette", filtreTag);
    try {
      const d = await api("/api/obsidian/recherche?" + p);
      const z = $("obs-arbre");
      const entete = filtreTag ? '<div class="obs-filtre">#' + esc(filtreTag) + ' <button type="button" class="sys-lien" id="obs-sans-tag">retirer</button></div>' : "";
      const ligne = (n) =>
        '<button type="button" class="no-item' + (note && note.chemin === n.chemin ? " actif" : "") + '" data-note="' + escA(n.chemin) + '">' +
          '<div class="no-item-tete"><span class="no-item-titre">' + esc(n.titre) + "</span></div>" +
          '<div class="obs-res-chemin">' + esc(dossierDe(n.chemin) || "racine") + "</div>" +
          (n.extrait ? '<div class="no-item-extrait">' + esc(n.extrait) + "</div>" : "") + "</button>";
      const nb = compterOnglets(d.notes), autre = ONGLETS.find((o) => o[0] !== onglet);
      rendreOnglets(nb);                  // pendant une recherche, chaque onglet montre son nombre de résultats
      z.innerHTML = entete + (d.notes.filter((n) => ongletNote(n.chemin) === onglet).map(ligne).join("") ||
        '<div class="empty">Aucune note ne correspond' + (nb[autre[0]] ? " ici, mais " + nb[autre[0]] + " dans « " + autre[1] + " »" : "") + ".</div>");
      z.querySelectorAll("[data-note]").forEach((el) => el.addEventListener("click", () => ouvrir(el.getAttribute("data-note"))));
      const s = $("obs-sans-tag");
      if (s) s.addEventListener("click", () => filtrerTag(""));
    } catch (e) { message("Recherche impossible.", "err"); }
  }

  function filtrerTag(t) {
    filtreTag = t || "";
    modeNote(false);
    rechercher();
  }

  async function afficherTags() {
    const z = $("obs-etiquettes");
    if (!z.hidden) { z.hidden = true; return; }
    try {
      const d = await api("/api/obsidian/recherche");
      z.hidden = false;
      z.innerHTML = d.etiquettes.length ? d.etiquettes.map((t) =>
        '<button type="button" class="no-tag' + (t.nom === filtreTag ? " actif" : "") + '" data-tag="' + escA(t.nom) + '">#' + esc(t.nom) +
        " <span class='obs-nb'>" + t.nb + "</span></button>").join("") : '<span class="sys-aide">Aucune étiquette dans le coffre.</span>';
      z.querySelectorAll("[data-tag]").forEach((b) => b.addEventListener("click", () => {
        const t = b.getAttribute("data-tag");
        filtrerTag(t === filtreTag ? "" : t);
        z.querySelectorAll("[data-tag]").forEach((x) => x.classList.toggle("actif", x.getAttribute("data-tag") === filtreTag));
      }));
    } catch (e) { message("Étiquettes indisponibles.", "err"); }
  }

  // ---------------------------------------------------------------- Note ouverte
  function remplir(n) {
    note = n;
    if (choisirOnglet(ongletNote(n.chemin))) { majDossierCourant(); if ($("obs-recherche").value.trim() || filtreTag) rechercher(); }
    envoye = n.contenu;
    bloque = false;
    $("obs-alerte").hidden = true;
    $("obs-dep").hidden = true;
    $("obs-histo").hidden = true;
    $("obs-chemin").textContent = n.dossier || "racine du coffre";
    $("obs-titre").textContent = n.titre;
    $("obs-contenu").value = n.contenu;
    $("obs-vide").hidden = true;
    $("obs-editeur").hidden = false;
    $("obs-suppr").hidden = false;
    rendre(n.contenu);
    rendreRetroliens(n);
    etat("modifiée " + quand(n.maj_le));
    deplierJusqua(n.chemin);
    if (!$("obs-recherche").value.trim() && !filtreTag) rendreArbre();
  }

  function rendreRetroliens(n) {
    const manquants = (n.liens || []).filter((l) => !l.chemin && l.cible);
    let h = "";
    if (n.retroliens && n.retroliens.length) {
      h += '<div class="no-histo-titre">Retroliens — ' + n.retroliens.length + " note(s) pointent ici</div>" +
        n.retroliens.map((r) => '<button type="button" class="obs-retro-item" data-note="' + escA(r.chemin) + '"><b>' + esc(r.titre) + "</b>" +
          (r.extrait ? "<span>" + esc(r.extrait) + "</span>" : "") + "</button>").join("");
    }
    if (manquants.length) {
      h += '<div class="no-histo-titre">Liens vers des notes inexistantes</div><div class="obs-manquants">' +
        manquants.map((l) => '<a href="#" class="obs-lien manquant" data-cible="' + escA(l.cible) + '">' + esc(l.cible) + "</a>").join(" · ") + "</div>";
    }
    const z = $("obs-retro");
    z.innerHTML = h;
    z.querySelectorAll("[data-note]").forEach((b) => b.addEventListener("click", () => ouvrir(b.getAttribute("data-note"))));
    z.querySelectorAll("a.obs-lien").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); suivreLien(a.getAttribute("data-cible"), ""); }));
  }

  async function ouvrir(chemin) {
    await sauver();
    if ((arbre.fiches || []).includes(chemin) && window.Contacts) { window.Contacts.ouvrir(chemin); return; }     // lot 65
    try {
      remplir(await api("/api/obsidian/note?chemin=" + encodeURIComponent(chemin)));
      basculerMode(false);
      modeNote(true);
      if (window.matchMedia("(max-width: 759px)").matches) $("obs-card").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { message(e.message || "Note introuvable.", "err"); chargerArbre(); }
  }

  function fermer() {
    note = null; envoye = null; bloque = false;
    $("obs-editeur").hidden = true; $("obs-vide").hidden = false;
    modeNote(false);
  }

  function basculerMode(oui) {
    edition = !!oui;
    $("obs-lecture").hidden = edition;
    $("obs-contenu").hidden = !edition;
    $("obs-mode").textContent = edition ? "👁 Lire" : "✎ Modifier";
    $("obs-mode").title = edition ? "Revenir à la lecture (Échap)" : "Modifier la note (Ctrl+S : enregistrer)";
    if (edition) {
      ajusterHauteur();
      $("obs-contenu").focus();
    } else if (note) rendre($("obs-contenu").value);
  }

  function ajusterHauteur() {
    const t = $("obs-contenu");
    t.style.height = "auto";
    t.style.height = Math.min(Math.max(t.scrollHeight + 4, 320), window.innerHeight * 0.75) + "px";
  }

  // Enregistre si le texte a changé. forcer = écraser la version modifiée ailleurs.
  async function sauver(keepalive, texteImpose, forcer) {
    clearTimeout(minuteur);
    if (!note || (bloque && !forcer)) return;
    const contenu = texteImpose != null ? texteImpose : $("obs-contenu").value;
    if (contenu === envoye && !forcer) return;
    const chemin = note.chemin;
    if (!keepalive) etat("enregistrement…");
    try {
      const corps = { chemin: chemin, contenu: contenu, mtime: note.mtime };
      if (forcer) corps.forcer = true;
      const r = await fetch("/api/obsidian/note", Object.assign(json("PUT", corps), { keepalive: !!keepalive }));
      const d = await r.json().catch(() => ({}));
      if (keepalive) return;
      if (r.status === 409 && d.detail && typeof d.detail === "object") return conflitEdition(d.detail);
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
      if (note && note.chemin === chemin) {
        envoye = contenu; note.contenu = contenu; note.mtime = d.mtime;
        bloque = false; $("obs-alerte").hidden = true;
        etat(d.inchange ? "à jour" : "enregistrée à " + new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }));
        if (!edition) rendre(contenu);
      }
    } catch (e) { if (!keepalive) etat("échec de l'enregistrement — réessaie (" + (e.message || "réseau") + ")"); }
  }

  // La note a changé ailleurs (autre onglet, import) pendant que tu l'écrivais ici.
  function conflitEdition(detail) {
    bloque = true;
    const z = $("obs-alerte");
    z.hidden = false;
    z.innerHTML = "<b>⚠️ " + esc(detail.message || "Note modifiée ailleurs.") + "</b> Ta saisie n'a pas été enregistrée " +
      "(elle est gardée dans l'historique 🕘). Que faire ?" +
      '<div class="obs-alerte-actions"><button type="button" class="inv-add" id="obs-prendre" style="background:var(--obsidian)">Prendre la version actuelle</button>' +
      '<button type="button" class="sys-lien" id="obs-ecraser">Garder ma saisie (l\'autre version reste dans l\'historique)</button></div>';
    etat("en attente de ton choix");
    $("obs-prendre").addEventListener("click", () => {
      note.contenu = detail.contenu; note.mtime = detail.mtime; envoye = detail.contenu;
      $("obs-contenu").value = detail.contenu;
      bloque = false; z.hidden = true;
      rendre(detail.contenu);
      etat("version actuelle chargée");
    });
    $("obs-ecraser").addEventListener("click", () => { note.mtime = detail.mtime; sauver(false, null, true); });
  }

  function programmer() { etat("modifiée…"); ajusterHauteur(); clearTimeout(minuteur); minuteur = setTimeout(sauver, 1000); }

  // ---------------------------------------------------------------- Créer, renommer, déplacer, supprimer
  async function nouvelleNote(titre) {
    await sauver();
    const t = typeof titre === "string" && titre ? titre :
      prompt("Nouvelle note dans « " + (dossierCourant || "racine du coffre") + " ».\nNom de la note :");
    if (!t || !t.trim()) return;
    try {
      const n = await api("/api/obsidian/note", json("POST", { dossier: dossierCourant, titre: t.trim() }));
      await chargerArbre();
      remplir(n); modeNote(true); basculerMode(true);
    } catch (e) { message(e.message, "err"); }
  }

  async function nouveauDossier() {
    const nom = prompt("Nouveau dossier dans « " + (dossierCourant || "racine du coffre") + " ».\nNom du dossier :");
    if (!nom || !nom.trim()) return;
    try {
      const d = await api("/api/obsidian/dossier", json("POST", { parent: dossierCourant, nom: nom.trim() }));
      if (dossierCourant) ouverts.add(dossierCourant);
      dossierCourant = d.chemin; ouverts.add(d.chemin);
      ecrireLocal(CLE_OUVERTS, [...ouverts]);
      await chargerArbre();
      message("Dossier « " + d.chemin + " » créé.", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  function ouvrirDeplacer() {
    if (!note) return;
    const z = $("obs-dep");
    if (!z.hidden) { z.hidden = true; return; }
    $("obs-dep-nom").value = note.titre;
    const sel = $("obs-dep-dossier");
    sel.innerHTML = '<option value="">racine du coffre</option>' +
      arbre.dossiers.slice().sort((a, b) => a.localeCompare(b, "fr", { sensitivity: "base" }))
        .map((d) => '<option value="' + escA(d) + '">' + esc(d) + "</option>").join("");
    sel.value = note.dossier || "";
    z.hidden = false;
    $("obs-dep-nom").focus();
  }

  async function deplacer() {
    if (!note) return;
    await sauver();
    try {
      const d = await api("/api/obsidian/deplacer", json("POST", { chemin: note.chemin, dossier: $("obs-dep-dossier").value, nom: $("obs-dep-nom").value }));
      $("obs-dep").hidden = true;
      await chargerArbre();
      await ouvrir(d.chemin);
      message("Note déplacée vers « " + d.chemin + " »" + (d.liens_mis_a_jour ? " · " + d.liens_mis_a_jour + " lien(s) mis à jour" : "") + ".", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  async function supprimer() {
    if (!note) return;
    if (!confirm("Supprimer « " + note.titre + " » ? Elle part dans la corbeille du coffre (.trash), restaurable ici ou dans Obsidian.")) return;
    clearTimeout(minuteur);
    try {
      await api("/api/obsidian/note?chemin=" + encodeURIComponent(note.chemin), { method: "DELETE" });
      const t = note.titre;
      fermer();
      await chargerArbre();
      message("« " + t + " » mise à la corbeille du coffre.", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  // Supprimer le dossier sélectionné (il part entier dans la corbeille du coffre).
  async function supprimerDossier(chemin) {
    if (!confirm("Supprimer le dossier « " + chemin + " » et tout son contenu ? Il part dans la corbeille du coffre (.trash).")) return;
    try {
      await api("/api/obsidian/note?chemin=" + encodeURIComponent(chemin), { method: "DELETE" });
      if (note && note.chemin.startsWith(chemin + "/")) fermer();
      dossierCourant = dossierDe(chemin);
      await chargerArbre();
      message("Dossier « " + chemin + " » mis à la corbeille du coffre.", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  async function renommerDossier(chemin) {
    const nom = prompt("Nouveau nom du dossier « " + chemin + " » :", chemin.split("/").pop());
    if (!nom || !nom.trim()) return;
    try {
      const d = await api("/api/obsidian/deplacer", json("POST", { chemin: chemin, nom: nom.trim() }));
      [...ouverts].forEach((o) => { if (o === chemin || o.startsWith(chemin + "/")) { ouverts.delete(o); ouverts.add(d.chemin + o.slice(chemin.length)); } });
      ecrireLocal(CLE_OUVERTS, [...ouverts]);
      dossierCourant = d.chemin;
      if (note && note.chemin.startsWith(chemin + "/")) note.chemin = d.chemin + note.chemin.slice(chemin.length);
      await chargerArbre();
      if (note) ouvrir(note.chemin);
      message("Dossier renommé" + (d.liens_mis_a_jour ? " · " + d.liens_mis_a_jour + " lien(s) mis à jour" : "") + ".", "ok");
    } catch (e) { message(e.message, "err"); }
  }

  // ---------------------------------------------------------------- Corbeille du coffre
  async function afficherCorbeille() {
    const z = $("obs-corbeille");
    if (!z.hidden) { z.hidden = true; return; }
    let liste = [];
    try { liste = await api("/api/obsidian/corbeille"); } catch (e) { message("Corbeille illisible.", "err"); return; }
    z.hidden = false;
    z.innerHTML = '<div class="no-histo-titre">Corbeille du coffre (.trash)</div>' + (liste.length
      ? liste.map((f) => '<div class="obs-corb-item"><span>' + esc(f.chemin) + '<small> · supprimée le ' + quand(f.supprime_le) + "</small></span>" +
          '<button type="button" class="sys-lien" data-rest="' + escA(f.chemin) + '">Restaurer</button></div>').join("") +
        '<button type="button" class="sys-lien obs-vider" id="obs-vider">Vider la corbeille (définitif)</button>'
      : '<div class="sys-aide">La corbeille est vide.</div>');
    z.querySelectorAll("[data-rest]").forEach((b) => b.addEventListener("click", async () => {
      try {
        const d = await api("/api/obsidian/corbeille/restaurer", json("POST", { chemin: b.getAttribute("data-rest") }));
        z.hidden = true;
        await chargerArbre();
        if (/\.md$/i.test(d.chemin)) ouvrir(d.chemin);
        message("Restaurée : " + d.chemin, "ok");
      } catch (e) { message(e.message, "err"); }
    }));
    const v = $("obs-vider");
    if (v) v.addEventListener("click", async () => {
      if (!confirm("Supprimer définitivement les " + liste.length + " élément(s) de la corbeille du coffre ? (Ils disparaîtront aussi du PC à la prochaine synchronisation.)")) return;
      try { await api("/api/obsidian/corbeille", { method: "DELETE" }); z.hidden = true; message("Corbeille vidée.", "ok"); }
      catch (e) { message(e.message, "err"); }
    });
  }

  // ---------------------------------------------------------------- Historique
  async function historique() {
    const z = $("obs-histo");
    if (!z.hidden) { z.hidden = true; return; }
    await sauver();
    if (!note) return;
    let versions = [];
    try { versions = await api("/api/obsidian/versions?chemin=" + encodeURIComponent(note.chemin)); }
    catch (e) { message("Historique indisponible.", "err"); return; }
    z.hidden = false;
    if (!versions.length) {
      z.innerHTML = '<div class="no-histo-titre">Historique</div><div class="sys-aide">Aucune version précédente pour l\'instant. ' +
        "Une version est gardée à chaque modification espacée de plus de 5 minutes et à chaque import qui change la note (50 au maximum).</div>";
      return;
    }
    const SOURCES = { hub: "modifiée dans le hub", "avant-import": "remplacée par un import", "hub-refuse": "ta saisie refusée (conflit)", externe: "modifiée hors du hub" };
    z.innerHTML = '<div class="no-histo-titre">Historique — ' + versions.length + " version(s) précédente(s)</div>" +
      versions.map((v) =>
        '<div class="no-version"><div class="no-version-tete"><span>' + quand(v.enregistre_le) + " · " + v.taille + " caractère(s) · " +
          esc(SOURCES[v.source] || v.source) + "</span>" +
          '<button type="button" class="sys-lien" data-voir="' + v.id + '">Voir</button>' +
          '<button type="button" class="sys-lien" data-rest="' + v.id + '">Restaurer</button></div>' +
          '<pre class="no-version-texte" id="obs-v-' + v.id + '" hidden></pre></div>').join("");
    versions.forEach((v) => { $("obs-v-" + v.id).textContent = v.contenu || "(vide)"; });
    z.querySelectorAll("[data-voir]").forEach((b) => b.addEventListener("click", () => {
      const pre = $("obs-v-" + b.getAttribute("data-voir")); pre.hidden = !pre.hidden;
      b.textContent = pre.hidden ? "Voir" : "Masquer";
    }));
    z.querySelectorAll("[data-rest]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("Remettre cette version ? Le texte actuel est gardé dans l'historique.")) return;
      try {
        remplir(await api("/api/obsidian/versions/" + b.getAttribute("data-rest") + "/restaurer", { method: "POST" }));
        basculerMode(false);
        message("Version restaurée.", "ok");
      } catch (e) { message(e.message, "err"); }
    }));
  }

  // ---------------------------------------------------------------- Import / export .zip
  // Lot 67 : import et export propres à l'onglet ouvert.
  const nomOnglet = (o) => ONGLETS.find((x) => x[0] === o)[1];
  function rendreEtatIO() {
    const i = (arbre.import || {})[onglet] || {}, aNavi = onglet === "navi";
    $("obs-import-nom").textContent = aNavi ? "Importer les notes de Navi (.zip)" : "Importer mes notes (.zip)";
    $("obs-export").textContent = aNavi ? "📤 Exporter les notes de Navi (.zip)" : "📤 Exporter mes notes (.zip)";
    const morceaux = [];
    if (i.date) morceaux.push("Dernier import : " + quand(i.date) + " (" + (i.notes || 0) + " notes)");
    else morceaux.push("Aucun import pour l'instant.");
    if (i.dernier_export) morceaux.push("dernier export : " + quand(i.dernier_export));
    $("obs-io-etat").textContent = morceaux.join(" · ");
    const n = i.modifiees_hub || 0;
    $("obs-export-modif").hidden = !(i.date && n);
    $("obs-export-modif").textContent = "📤 Exporter seulement les modifiées (" + n + " note" + (n > 1 ? "s" : "") + ")";
  }

  function liste(titre, chemins, total, classe, extra) {
    if (!total) return "";
    return '<details class="obs-ap-groupe ' + (classe || "") + '"><summary><b>' + total + "</b> " + esc(titre) + "</summary>" +
      (extra || "") + '<ul>' + chemins.map((c) => "<li>" + esc(c) + "</li>").join("") +
      (total > chemins.length ? "<li>… et " + (total - chemins.length) + " autre(s)</li>" : "") + "</ul></details>";
  }

  async function envoyerImport(apercu) {
    const fd = new FormData();
    fd.append("fichier", fichierImport);
    fd.append("partie", partieImport);
    fd.append("apercu", apercu ? "1" : "0");
    fd.append("supprimer_absentes", !apercu && $("obs-ap-suppr") && $("obs-ap-suppr").checked ? "1" : "0");
    return api("/api/obsidian/import", { method: "POST", body: fd });
  }

  async function apercuImport() {
    const f = $("obs-import-fichier").files[0];
    $("obs-import-fichier").value = "";
    if (!f) return;
    await sauver();
    fichierImport = f; partieImport = onglet;
    const z = $("obs-apercu");
    z.hidden = false;
    z.innerHTML = '<div class="sys-aide">Lecture de « ' + esc(f.name) + " »…</div>";
    let d;
    try { d = await envoyerImport(true); }
    catch (e) { z.innerHTML = '<div class="obs-alerte">Import impossible : ' + esc(e.message) + "</div>"; return; }
    const r = d.resume, det = d.details;
    const changements = r.nouvelles + r.modifiees + r.modifiees_aussi_hub;
    z.innerHTML = '<div class="no-histo-titre">Aperçu de l\'import dans « ' + esc(nomOnglet(partieImport)) + " » — " + esc(f.name) + "</div>" +
      '<div class="obs-ap-resume">' + d.nb_notes_zip + " note(s) à importer ici" +
        (d.racine_retiree ? " (dossier « " + esc(d.racine_retiree) + " » pris comme racine du coffre)" : "") +
        " · " + r.identiques + " identique(s), inchangée(s)" + (d.ignores ? " · " + d.ignores + " fichier(s) autres que .md ignoré(s)" : "") + "</div>" +
      '<div class="sys-aide">' + (d.autre_partie ? d.autre_partie + " note(s) du zip vont dans « " + esc(nomOnglet(partieImport === "navi" ? "miennes" : "navi")) +
        " » : laissée(s) de côté, à importer depuis cet onglet. " : "") + "L'autre onglet n'est pas touché.</div>" +
      liste("nouvelle(s) note(s) à ajouter", det.nouvelles, r.nouvelles, "nouv") +
      liste("note(s) modifiée(s) dans Obsidian, à mettre à jour", det.modifiees, r.modifiees, "modif") +
      liste("note(s) modifiée(s) aussi dans le hub depuis le dernier import", det.modifiees_aussi_hub, r.modifiees_aussi_hub, "attention",
        '<div class="sys-aide">La version du zip remplacera celle du hub. La version du hub reste dans l\'historique 🕘 de chaque note.</div>') +
      liste("note(s) absente(s) du zip (supprimées ou renommées dans Obsidian ?)", det.absentes, r.absentes, "abs",
        '<label class="inv-check"><input type="checkbox" id="obs-ap-suppr"> Les mettre dans la corbeille du coffre (restaurables)</label>') +
      liste("note(s) créée(s) dans le hub, absente(s) du zip : gardée(s)", det.creees_hub, r.creees_hub, "",
        '<div class="sys-aide">Pense à les exporter pour les retrouver dans Obsidian.</div>') +
      (r.contacts ? '<div class="sys-aide">' + r.contacts + " fiche(s) de contact différente(s) dans le zip : celles du hub sont gardées. Elles se modifient dans la page Contacts.</div>" : "") +
      '<div class="obs-ap-actions">' + (changements || r.absentes
        ? '<button type="button" class="inv-add" id="obs-ap-ok" style="background:var(--obsidian)">Appliquer l\'import</button>'
        : '<span class="sys-aide">Rien à mettre à jour : le hub est déjà à jour.</span>') +
      '<button type="button" class="sys-lien" id="obs-ap-annuler">' + (changements || r.absentes ? "Annuler" : "Fermer") + "</button></div>";
    $("obs-ap-annuler").addEventListener("click", () => { z.hidden = true; fichierImport = null; });
    const ok = $("obs-ap-ok");
    if (ok) ok.addEventListener("click", appliquerImport);
  }

  async function appliquerImport() {
    const z = $("obs-apercu");
    $("obs-ap-ok").disabled = true;
    try {
      const d = await envoyerImport(false);
      const r = d.resume;
      z.hidden = true; fichierImport = null;
      await chargerArbre();
      if (note) {
        try { remplir(await api("/api/obsidian/note?chemin=" + encodeURIComponent(note.chemin))); basculerMode(false); }
        catch (e) { fermer(); }
      }
      message("Import dans « " + nomOnglet(partieImport) + " » terminé : " + r.nouvelles + " ajoutée(s), " + (r.modifiees + r.modifiees_aussi_hub) + " mise(s) à jour" +
        (d.supprimees ? ", " + d.supprimees + " mise(s) à la corbeille" : "") + ".", "ok");
    } catch (e) { $("obs-ap-ok").disabled = false; message("Import impossible : " + e.message, "err"); }
  }

  async function exporter(modifiees) {
    const p = onglet;
    await sauver();
    try {
      const r = await fetch("/api/obsidian/export?partie=" + p + (modifiees ? "&modifiees=1" : ""));
      if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || "Erreur " + r.status); }
      const nom = (/filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "") || [])[1] || "Obsidian.zip";
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a");
      a.href = url; a.download = nom; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      message("Export prêt : « " + nom + " ». Décompresse-le dans le dossier de ton coffre Obsidian et accepte de remplacer les fichiers.", "ok");
      chargerArbre();
    } catch (e) { message("Export impossible : " + e.message, "err"); }
  }

  // ---------------------------------------------------------------- Branchements
  // Menu « Plus » (lot 32) : se ferme après un choix, un clic ailleurs ou Échap.
  const menu = $("obs-io");
  menu.addEventListener("click", (e) => { if (e.target.closest("button.obs-menu-item")) menu.open = false; });
  $("obs-import-fichier").addEventListener("change", () => { menu.open = false; });
  document.addEventListener("click", (e) => { if (menu.open && !menu.contains(e.target)) menu.open = false; });
  menu.addEventListener("keydown", (e) => { if (e.key === "Escape") { menu.open = false; menu.querySelector("summary").focus(); } });
  $("obs-import-fichier").addEventListener("change", apercuImport);
  $("obs-export").addEventListener("click", () => exporter(false));
  $("obs-export-modif").addEventListener("click", () => exporter(true));
  $("obs-contenu").addEventListener("input", programmer);
  $("obs-contenu").addEventListener("blur", () => sauver());
  $("obs-contenu").addEventListener("keydown", (e) => {
    if (e.key === "Tab") {                       // tabulation = indentation (listes), comme dans Obsidian
      e.preventDefault();
      const t = e.target, d = t.selectionStart, f = t.selectionEnd;
      t.setRangeText("\t", d, f, "end");
      programmer();
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); sauver(); }
    if (e.key === "Escape") basculerMode(false);
  });
  $("obs-onglets").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    if (!choisirOnglet(b.dataset.onglet)) return;
    majDossierCourant();
    if ($("obs-recherche").value.trim() || filtreTag) rechercher(); else rendreArbre();
  }));
  $("obs-mode").addEventListener("click", async () => { if (edition) await sauver(); basculerMode(!edition); });
  $("obs-deplacer").addEventListener("click", ouvrirDeplacer);
  $("obs-dep-ok").addEventListener("click", deplacer);
  $("obs-dep-annuler").addEventListener("click", () => { $("obs-dep").hidden = true; });
  $("obs-dep-nom").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); deplacer(); } });
  $("obs-histo-btn").addEventListener("click", historique);
  $("obs-suppr").addEventListener("click", supprimer);
  $("obs-retour").addEventListener("click", async () => { await sauver(); modeNote(false); });
  $("obs-nouvelle").addEventListener("click", () => nouvelleNote());
  $("obs-nouveau-dossier").addEventListener("click", nouveauDossier);
  $("obs-tags-btn").addEventListener("click", afficherTags);
  $("obs-corbeille-btn").addEventListener("click", afficherCorbeille);
  $("obs-replier").addEventListener("click", () => { ouverts.clear(); ecrireLocal(CLE_OUVERTS, []); rendreArbre(); });
  $("obs-recherche").addEventListener("input", () => { clearTimeout(minuteurRecherche); minuteurRecherche = setTimeout(rechercher, 300); });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") sauver(true);
    else if (actif && document.visibilityState === "visible") chargerArbre();
  });
  // Rafraîchit l'arborescence toutes les 60 s (notes ajoutées dans Obsidian), sans toucher à la note en cours.
  setInterval(() => { if (actif && document.visibilityState === "visible" && !$("obs-card").closest("details:not([open])")) chargerArbre(); }, 60000);

  // Accès depuis la recherche globale et les notes rapides.
  let charge = false, demande = null;
  window.HubObsidian = {
    actif: () => actif,
    dossierCourant: () => dossierCourant,
    rafraichir: () => chargerArbre(),
    ouvrir: function (chemin) { if (charge) chargerArbre().then(() => ouvrir(chemin)); else demande = chemin; },
    nouvelle: function (titre) { if (charge) creerDehors(titre); else demandeNouvelle = titre; },
  };
  let demandeNouvelle = null;
  // Demandée depuis la barre de recherche : c'est une note à toi, jamais dans le dossier de Navi.
  function creerDehors(titre) { choisirOnglet("miennes"); majDossierCourant(); nouvelleNote(titre); }

  Hub.auChargement("notes", async function () {
    await chargerArbre();
    charge = true;
    if (demande) { ouvrir(demande); demande = null; }
    if (demandeNouvelle) { creerDehors(demandeNouvelle); demandeNouvelle = null; }
  });
})();
