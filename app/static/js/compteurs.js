/* =========================================================
   MODULE COMPTEURS — énergie & eau
   Relevés d'index → conso (écart entre deux relevés) + coût
   (conso × prix + abonnement au prorata des jours). Tarif simple
   + abonnement mensuel, réglables ici. Calculs faits côté serveur.
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);

  const TYPES = {
    electricite: { libelle: "Électricité", unite: "kWh" },
    eau:         { libelle: "Eau",         unite: "m³"  },
  };
  let typeActif = "electricite";
  let tarifs = {};        // { electricite: {...}, eau: {...} }
  let editionId = null;   // relevé en cours d'édition (ou null)

  function euro(v) {
    return (v == null ? 0 : v).toLocaleString("fr-FR", { maximumFractionDigits: 2 }) + " €";
  }
  function num(v, dec) {
    return (v == null ? 0 : v).toLocaleString("fr-FR", { maximumFractionDigits: dec == null ? 2 : dec });
  }
  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function dateFr(iso) {
    const p = String(iso).slice(0, 10).split("-");
    return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : iso;
  }
  function message(texte, type) {
    const z = $("cmpt-msg");
    z.textContent = texte || "";
    z.className = "doc-msg" + (type ? " " + type : "");
  }

  async function chargerTarifs() {
    try {
      const rep = await fetch("/api/compteurs/tarifs");
      tarifs = await rep.json();
    } catch (e) { tarifs = {}; }
  }

  function uniteActive() {
    return (tarifs[typeActif] && tarifs[typeActif].unite) || TYPES[typeActif].unite;
  }

  function majFormTarif() {
    const t = tarifs[typeActif] || { prix_unitaire: 0, abonnement_mensuel: 0 };
    $("cmpt-prix").value = t.prix_unitaire ? t.prix_unitaire : "";
    $("cmpt-abo").value = t.abonnement_mensuel ? t.abonnement_mensuel : "";
    $("cmpt-unite-prix").textContent = "€/" + uniteActive();
    $("cmpt-index").placeholder = "Index relevé (" + uniteActive() + ")";
  }

  async function enregistrerTarif() {
    const prix = parseFloat($("cmpt-prix").value) || 0;
    const abo = parseFloat($("cmpt-abo").value) || 0;
    if (prix < 0 || abo < 0) { message("Les tarifs ne peuvent pas être négatifs.", "err"); return; }
    try {
      const rep = await fetch("/api/compteurs/tarifs/" + typeActif, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prix_unitaire: prix, abonnement_mensuel: abo }),
      });
      if (!rep.ok) throw new Error();
      await chargerTarifs();
      majFormTarif();
      charger();
      message("Tarif enregistré.", "ok");
    } catch (e) {
      message("Échec de l'enregistrement du tarif.", "err");
    }
  }

  async function charger() {
    majFormTarif();
    const unite = uniteActive();
    try {
      const rep = await fetch("/api/compteurs/releves/" + typeActif);
      const releves = await rep.json();
      const zone = $("cmpt-list");

      if (!releves.length) {
        zone.innerHTML = '<div class="empty">Aucun relevé pour ce compteur. Saisis un premier index ci-dessus pour démarrer.</div>';
        $("cmpt-sub").textContent = TYPES[typeActif].libelle + " · 0 relevé";
        return;
      }

      // conso maximale (hors anomalies) pour dimensionner les barres
      let consoMax = 0;
      releves.forEach((r) => { if (!r.anomalie && r.conso != null && r.conso > consoMax) consoMax = r.conso; });

      let html = "";
      releves.forEach((r) => {
        html += '<div class="cmpt-row">';
        html += '<div class="haut"><span class="date">' + dateFr(r.date_releve) + "</span>";
        html += '<span class="idx">index ' + num(r.index_valeur, 3) + " " + unite + "</span></div>";

        if (r.conso == null) {
          html += '<div class="cmpt-baseline">Relevé de référence (point de départ des calculs)</div>';
        } else if (r.anomalie) {
          html += '<div class="conso anomalie">⚠ Index en baisse (' + num(r.conso, 3) + " " + unite +
                  ") — compteur changé ou saisie à corriger. Coût non calculé.</div>";
        } else {
          html += '<div class="conso">Conso <b>' + num(r.conso, 2) + " " + unite + "</b>" +
                  (r.jours ? ' <span class="detail">sur ' + r.jours + " j</span>" : "") + "</div>";
          html += '<div class="conso cout">Coût <b>' + euro(r.cout_total) + "</b>" +
                  ' <span class="detail">(conso ' + euro(r.cout_conso) + " + abo " + euro(r.cout_abo) + ")</span></div>";
          const largeur = consoMax > 0 ? Math.max(2, Math.round((r.conso / consoMax) * 100)) : 2;
          html += '<div class="cmpt-barre" style="width:' + largeur + '%"></div>';
        }
        if (r.note) html += '<div class="detail">' + esc(r.note) + "</div>";
        html += '<div class="actions">' +
                '<button class="icon-btn" data-edit="' + r.id + '" title="Modifier">✎</button>' +
                '<button class="icon-btn danger" data-del="' + r.id + '" title="Supprimer">✕</button>' +
                "</div>";
        html += "</div>";
      });
      zone.innerHTML = html;

      // Résumé de la dernière période dans le sous-titre de la carte
      const dernier = releves.find((r) => r.conso != null && !r.anomalie);
      $("cmpt-sub").textContent = TYPES[typeActif].libelle + " · " +
        releves.length + (releves.length > 1 ? " relevés" : " relevé") +
        (dernier ? " · dernière période " + euro(dernier.cout_total) : "");

      zone.querySelectorAll("[data-del]").forEach((b) =>
        b.addEventListener("click", () => supprimer(b.getAttribute("data-del"))));
      zone.querySelectorAll("[data-edit]").forEach((b) =>
        b.addEventListener("click", () => lancerEdition(releves, b.getAttribute("data-edit"))));
    } catch (e) {
      message("Impossible de charger les relevés.", "err");
    }
  }

  function lancerEdition(releves, id) {
    const r = releves.find((x) => String(x.id) === String(id));
    if (!r) return;
    editionId = r.id;
    $("cmpt-date").value = String(r.date_releve).slice(0, 10);
    $("cmpt-index").value = r.index_valeur;
    $("cmpt-note").value = r.note || "";
    $("cmpt-add").textContent = "✓ Modifier";
    message("Modification du relevé du " + dateFr(r.date_releve) + ".", "");
    $("cmpt-index").focus();
  }

  function reinitForm() {
    editionId = null;
    $("cmpt-index").value = "";
    $("cmpt-note").value = "";
    $("cmpt-add").textContent = "＋ Relevé";
  }

  async function valider() {
    const dateStr = $("cmpt-date").value;
    const idxStr = $("cmpt-index").value;
    if (!dateStr) { message("Choisis la date du relevé.", "err"); return; }
    if (idxStr === "") { message("Saisis l'index affiché sur le compteur.", "err"); return; }
    const index_valeur = parseFloat(idxStr);
    if (isNaN(index_valeur) || index_valeur < 0) { message("Index invalide.", "err"); return; }
    const note = $("cmpt-note").value.trim();
    try {
      let rep;
      if (editionId) {
        rep = await fetch("/api/compteurs/releves/" + editionId, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ date_releve: dateStr, index_valeur, note }),
        });
      } else {
        rep = await fetch("/api/compteurs/releves", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ type: typeActif, date_releve: dateStr, index_valeur, note }),
        });
      }
      if (!rep.ok) throw new Error();
      const enEdition = !!editionId;
      reinitForm();
      charger();
      message(enEdition ? "Relevé modifié." : "Relevé ajouté.", "ok");
    } catch (e) {
      message("Échec de l'enregistrement du relevé.", "err");
    }
  }

  async function supprimer(id) {
    if (!confirm("Supprimer ce relevé ?")) return;
    try {
      const rep = await fetch("/api/compteurs/releves/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      if (String(editionId) === String(id)) reinitForm();
      charger();
      message("Relevé supprimé.", "ok");
    } catch (e) {
      message("Échec de la suppression.", "err");
    }
  }

  function changerType(type) {
    if (!TYPES[type]) return;
    typeActif = type;
    reinitForm();
    document.querySelectorAll(".cmpt-onglet").forEach((b) =>
      b.classList.toggle("actif", b.getAttribute("data-cmpt") === type));
    message("", "");
    charger();
  }

  // Événements
  document.querySelectorAll(".cmpt-onglet").forEach((b) =>
    b.addEventListener("click", () => changerType(b.getAttribute("data-cmpt"))));
  $("cmpt-tarif-save").addEventListener("click", enregistrerTarif);
  $("cmpt-add").addEventListener("click", valider);
  ["cmpt-index", "cmpt-note"].forEach((id) =>
    $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") valider(); }));

  // Date du jour par défaut dans le formulaire
  (function () {
    const d = new Date();
    $("cmpt-date").value = d.getFullYear() + "-" +
      String(d.getMonth() + 1).padStart(2, "0") + "-" +
      String(d.getDate()).padStart(2, "0");
  })();

  // Chargé à la première ouverture du secteur.
  Hub.auChargement("maison", async function () {
    await chargerTarifs();
    charger();
  });
})();
