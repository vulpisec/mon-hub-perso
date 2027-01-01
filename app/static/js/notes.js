/* =========================================================
   MODULE NOTES RAPIDES — notes multiples du hub (/api/notes)
   Liste avec recherche et étiquettes, note ouverte à droite (ou en plein
   écran sur téléphone), sauvegarde automatique, épingle, historique des
   versions avec restauration, suppression vers la corbeille, et rangement
   d'une note dans le coffre Obsidian (bouton ◆, si le coffre est synchronisé).
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  if (!$("no-card")) return;
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(t, type) { const z = $("no-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function etat(t) { $("no-etat").textContent = t || ""; }

  let notes = [];            // liste affichée (extraits)
  let filtre = "";           // étiquette sélectionnée
  let ouverte = null;        // note ouverte : {id, titre, contenu, etiquettes, epinglee, maj_le}
  let envoye = null;         // dernier état enregistré de la note ouverte (titre + contenu)
  let minuteur = null, minuteurRecherche = null;

  function quand(iso) {
    const d = new Date(iso), auj = new Date();
    if (d.toDateString() === auj.toDateString())
      return d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: d.getFullYear() === auj.getFullYear() ? undefined : "numeric" });
  }
  function quandLong(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short", year: "numeric" }) +
      " à " + d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }

  // Sur téléphone : soit la liste, soit la note (classe « edition » sur le cadre).
  function modeEdition(oui) { $("no-cadre").classList.toggle("edition", !!oui); }

  // ---------------------------------------------------------------- Liste
  function rendreListe(etiquettes) {
    const tags = $("no-etiquettes");
    if (etiquettes && etiquettes.length) {
      tags.innerHTML = '<button type="button" class="no-tag' + (filtre ? "" : " actif") + '" data-tag="">Toutes</button>' +
        etiquettes.map((e) => '<button type="button" class="no-tag' + (e === filtre ? " actif" : "") + '" data-tag="' + esc(e) + '">#' + esc(e) + "</button>").join("");
      tags.querySelectorAll("[data-tag]").forEach((b) => b.addEventListener("click", () => {
        filtre = b.getAttribute("data-tag"); chargerListe();
      }));
    } else tags.innerHTML = "";

    const z = $("no-liste");
    if (!notes.length) {
      z.innerHTML = '<div class="empty">' + ($("no-recherche").value.trim() || filtre ? "Aucune note ne correspond." : "Aucune note pour l'instant.") + "</div>";
      return;
    }
    z.innerHTML = notes.map((n) =>
      '<button type="button" class="no-item' + (ouverte && ouverte.id === n.id ? " actif" : "") + '" data-id="' + n.id + '">' +
        '<div class="no-item-tete"><span class="no-item-titre">' + (n.epinglee ? "📌 " : "") + esc(n.titre || "Sans titre") + "</span>" +
        '<span class="no-item-date">' + quand(n.maj_le) + "</span></div>" +
        (n.extrait ? '<div class="no-item-extrait">' + esc(n.extrait) + "</div>" : "") +
        (n.etiquettes && n.etiquettes.length ? '<div class="no-item-tags">' + n.etiquettes.map((e) => "#" + esc(e)).join(" ") + "</div>" : "") +
      "</button>").join("");
    z.querySelectorAll("[data-id]").forEach((b) => b.addEventListener("click", () => ouvrir(+b.getAttribute("data-id"))));
  }

  async function chargerListe() {
    const p = new URLSearchParams();
    const q = $("no-recherche").value.trim();
    if (q) p.set("q", q);
    if (filtre) p.set("etiquette", filtre);
    try {
      const r = await fetch("/api/notes" + (p.toString() ? "?" + p : ""));
      if (!r.ok) throw new Error();
      const d = await r.json();
      notes = d.notes || [];
      if (filtre && !(d.etiquettes || []).includes(filtre)) { filtre = ""; return chargerListe(); }
      rendreListe(d.etiquettes || []);
      if (!q && !filtre) $("no-sub").textContent = notes.length + (notes.length > 1 ? " notes" : " note");
    } catch (e) { message("Impossible de charger les notes.", "err"); }
  }

  // ---------------------------------------------------------------- Note ouverte
  function remplir(n) {
    ouverte = n;
    envoye = { titre: n.titre || "", contenu: n.contenu || "" };
    $("no-titre").value = n.titre || "";
    $("no-contenu").value = n.contenu || "";
    $("no-tags").value = (n.etiquettes || []).join(", ");
    $("no-epingle").classList.toggle("actif", !!n.epinglee);
    $("no-epingle").title = n.epinglee ? "Désépingler" : "Épingler en tête de liste";
    $("no-histo").hidden = true;
    $("no-vide").hidden = true;
    $("no-editeur").hidden = false;
    etat("modifiée " + quandLong(n.maj_le));
  }

  async function ouvrir(id) {
    await sauver();
    try {
      const r = await fetch("/api/notes/" + id);
      if (!r.ok) throw new Error();
      remplir(await r.json());
      modeEdition(true);
      chargerListe();
    } catch (e) { message("Cette note n'existe plus.", "err"); chargerListe(); }
  }

  function fermer() {
    ouverte = null; envoye = null;
    $("no-editeur").hidden = true; $("no-vide").hidden = false;
    modeEdition(false);
  }

  async function envoyer(champs, keepalive) {
    if (!ouverte) return null;
    const r = await fetch("/api/notes/" + ouverte.id, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(champs), keepalive: !!keepalive,
    });
    if (!r.ok) throw new Error();
    return r.json();
  }

  // Enregistre titre + contenu s'ils ont changé depuis le dernier envoi.
  async function sauver(keepalive) {
    clearTimeout(minuteur);
    if (!ouverte || !envoye) return;
    const titre = $("no-titre").value, contenu = $("no-contenu").value;
    if (titre === envoye.titre && contenu === envoye.contenu) return;
    const id = ouverte.id;
    if (!keepalive) etat("enregistrement…");
    try {
      const n = await envoyer({ titre: titre, contenu: contenu }, keepalive);
      if (keepalive || !n) return;
      if (ouverte && ouverte.id === id) {
        envoye = { titre: titre, contenu: contenu };
        ouverte.maj_le = n.maj_le;
        etat("enregistrée " + quand(n.maj_le));
      }
      chargerListe();
    } catch (e) { if (!keepalive) etat("échec de l'enregistrement — réessaie"); }
  }

  function programmer() { etat("modifiée…"); clearTimeout(minuteur); minuteur = setTimeout(sauver, 800); }

  async function enregistrerEtiquettes() {
    if (!ouverte) return;
    try {
      const n = await envoyer({ etiquettes: $("no-tags").value });
      ouverte.etiquettes = n.etiquettes;
      $("no-tags").value = n.etiquettes.join(", ");
      chargerListe();
    } catch (e) { message("Échec de l'enregistrement des étiquettes.", "err"); }
  }

  async function basculerEpingle() {
    if (!ouverte) return;
    try {
      const n = await envoyer({ epinglee: !ouverte.epinglee });
      ouverte.epinglee = n.epinglee;
      $("no-epingle").classList.toggle("actif", n.epinglee);
      $("no-epingle").title = n.epinglee ? "Désépingler" : "Épingler en tête de liste";
      chargerListe();
    } catch (e) { message("Échec.", "err"); }
  }

  async function nouvelle(titre) {
    await sauver();
    try {
      const r = await fetch("/api/notes", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ titre: typeof titre === "string" ? titre : "", contenu: "", etiquettes: filtre ? [filtre] : [] }),
      });
      if (!r.ok) throw new Error();
      remplir(await r.json());
      modeEdition(true);
      await chargerListe();
      if (typeof titre === "string" && titre) $("no-contenu").focus(); else $("no-titre").focus();
    } catch (e) { message("Impossible de créer la note.", "err"); }
  }

  async function supprimer() {
    if (!ouverte) return;
    const nom = $("no-titre").value.trim() || "Sans titre";
    if (!confirm("Supprimer la note « " + nom + " » ? Elle ira à la corbeille (restaurable 30 jours, avec son historique).")) return;
    clearTimeout(minuteur);
    try {
      const r = await fetch("/api/notes/" + ouverte.id, { method: "DELETE" });
      if (!r.ok) throw new Error();
      fermer();
      await chargerListe();
      message("Note « " + nom + " » mise à la corbeille.", "ok");
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  // ---------------------------------------------------------------- Historique
  async function historique() {
    const z = $("no-histo");
    if (!z.hidden) { z.hidden = true; return; }
    await sauver();
    if (!ouverte) return;
    let versions = [];
    try { versions = await (await fetch("/api/notes/" + ouverte.id + "/versions")).json(); }
    catch (e) { message("Historique indisponible.", "err"); return; }
    z.hidden = false;
    if (!versions.length) {
      z.innerHTML = '<div class="no-histo-titre">Historique</div><div class="sys-aide">Aucune version précédente pour l\'instant. ' +
        "Une version est gardée à chaque modification espacée de plus de 5 minutes (50 au maximum).</div>";
      return;
    }
    z.innerHTML = '<div class="no-histo-titre">Historique — ' + versions.length + " version(s) précédente(s)</div>" +
      versions.map((v) =>
        '<div class="no-version">' +
          '<div class="no-version-tete"><span>' + quandLong(v.enregistre_le) + " · " + v.taille + " caractère(s)" +
            (v.titre ? " · « " + esc(v.titre) + " »" : "") + "</span>" +
            '<button type="button" class="sys-lien" data-voir="' + v.id + '">Voir</button>' +
            '<button type="button" class="sys-lien" data-rest="' + v.id + '">Restaurer</button></div>' +
          '<pre class="no-version-texte" id="no-v-' + v.id + '" hidden></pre>' +
        "</div>").join("");
    versions.forEach((v) => { $("no-v-" + v.id).textContent = v.contenu || "(vide)"; });
    z.querySelectorAll("[data-voir]").forEach((b) => b.addEventListener("click", () => {
      const pre = $("no-v-" + b.getAttribute("data-voir")); pre.hidden = !pre.hidden;
      b.textContent = pre.hidden ? "Voir" : "Masquer";
    }));
    z.querySelectorAll("[data-rest]").forEach((b) => b.addEventListener("click", () => restaurer(b.getAttribute("data-rest"))));
  }

  async function restaurer(vid) {
    if (!ouverte || !confirm("Remettre cette version ? Le texte actuel est gardé dans l'historique.")) return;
    try {
      const r = await fetch("/api/notes/" + ouverte.id + "/versions/" + vid + "/restaurer", { method: "POST" });
      if (!r.ok) throw new Error();
      remplir(await r.json());
      chargerListe();
      message("Version restaurée.", "ok");
    } catch (e) { message("Échec de la restauration.", "err"); }
  }

  // ---------------------------------------------------------------- Vers le coffre Obsidian
  async function versObsidian() {
    if (!ouverte) return;
    await sauver();
    const nom = $("no-titre").value.trim() || "Sans titre";
    const dossier = prompt("Ranger « " + nom + " » dans le coffre Obsidian.\nDossier du coffre (ex. Inbox ou Tech/Réseau ; vide = racine) :",
      (window.HubObsidian && window.HubObsidian.dossierCourant()) || "");
    if (dossier === null) return;
    try {
      const r = await fetch("/api/obsidian/depuis-note/" + ouverte.id, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dossier: dossier.trim() }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
      fermer();
      await chargerListe();
      message("Note rangée dans le coffre : " + d.chemin + " (la note rapide est dans la corbeille du hub).", "ok");
      if (window.HubObsidian) window.HubObsidian.ouvrir(d.chemin);
    } catch (e) { message("Impossible de ranger la note dans le coffre. " + (e.message || ""), "err"); }
  }
  function majBoutonObsidian() { $("no-vers-obs").hidden = !(window.HubObsidian && window.HubObsidian.actif()); }
  document.addEventListener("hub:obsidian", majBoutonObsidian);

  // ---------------------------------------------------------------- Branchements
  $("no-titre").addEventListener("input", programmer);
  $("no-contenu").addEventListener("input", programmer);
  $("no-titre").addEventListener("blur", () => sauver());
  $("no-contenu").addEventListener("blur", () => sauver());
  $("no-tags").addEventListener("change", enregistrerEtiquettes);
  $("no-tags").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("no-tags").blur(); } });
  $("no-epingle").addEventListener("click", basculerEpingle);
  $("no-histo-btn").addEventListener("click", historique);
  $("no-suppr").addEventListener("click", supprimer);
  $("no-vers-obs").addEventListener("click", versObsidian);
  $("no-retour").addEventListener("click", async () => { await sauver(); modeEdition(false); });
  $("no-nouvelle").addEventListener("click", () => nouvelle());
  $("no-recherche").addEventListener("input", () => { clearTimeout(minuteurRecherche); minuteurRecherche = setTimeout(chargerListe, 300); });
  // Filet de sécurité : enregistrement quand l'onglet passe en arrière-plan ou se ferme.
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") sauver(true); });

  // Accès depuis la recherche globale : ouvrir une note précise, ou en créer une.
  let charge = false, demande = null;
  window.HubNotes = {
    ouvrir: function (id) { if (charge) ouvrir(id); else demande = { ouvrir: id }; },
    nouvelle: function (titre) { if (charge) nouvelle(titre); else demande = { nouvelle: titre }; },
  };

  // Au chargement : la liste, et sur grand écran la première note (épinglée ou la plus récente).
  Hub.auChargement("notes", async function () {
    await chargerListe();
    charge = true;
    if (demande && demande.ouvrir) ouvrir(demande.ouvrir);
    else if (demande && "nouvelle" in demande) nouvelle(demande.nouvelle);
    else if (notes.length && window.matchMedia("(min-width: 760px)").matches) ouvrir(notes[0].id);
    demande = null;
  });
})();
