/* =========================================================
   VALIDATION DES CONNEXIONS (lot 69) — Réglages, page Accès (/api/auth/double…).
   Le téléphone, la tablette ou un code papier valident une connexion, en plus du mot de passe.
   La protection ne s'allume qu'après un essai réussi de chaque moyen. Rien n'est gardé dans la page.
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);
  function esc(s) { const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  function message(zone, t, type) { const z = $(zone); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function dateHeure(iso) {
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) + " " + d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  async function demander(methode, chemin, corps) {
    const r = await fetch("/api/auth/double" + chemin, { method: methode, headers: corps ? { "Content-Type": "application/json" } : {},
      body: corps ? JSON.stringify(corps) : undefined });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "erreur " + r.status);
    return d;
  }

  let etat = null, suivi = null, effacer = null;

  function ligne(nom, detail, droite) {
    return '<div class="row"><div><div class="name">' + esc(nom) + '</div><div class="meta">' + esc(detail) + '</div></div><div class="inv-right">' + droite + "</div></div>";
  }
  const pastille = (essaye) => essaye ? '<span class="pill ok">essayé</span>' : "";
  const bouton = (actif) => '<button type="button" class="bt-vide" data-essai' + (actif ? "" : " disabled") + ">Essayer</button>";

  async function charger() {
    try { etat = await demander("GET", ""); }
    catch (e) { message("da-msg", "Impossible de lire l'état. " + e.message, "err"); return; }
    const e = etat, code = e.code_tablette;
    $("da-sub").textContent = e.active ? "allumée" : "éteinte";
    $("da-aide").textContent = e.active
      ? "Allumée depuis le " + dateHeure(e.activee_le) + ". Chaque nouvelle connexion demande ton mot de passe, puis une validation. Elle dure ensuite 30 jours."
      : "Éteinte : ton mot de passe suffit pour ouvrir le hub. Prépare et essaie les trois moyens ci-dessous, puis allume-la.";
    let h = e.telephones.map((t) => ligne(t.nom, "relié le " + dateHeure(t.cree_le) + (t.vue_le ? " · a validé le " + dateHeure(t.vue_le) : ""),
      pastille(e.essais.telephone) + bouton(true) + '<button type="button" class="bt-vide" data-perdu="' + t.id + '">Téléphone perdu</button>')).join("");
    if (!e.telephones.length) h += ligne("Téléphone", "aucun téléphone relié : ouvre « Relier un téléphone »", "");
    h += ligne("Tablette", code.bloque ? "code bloqué : choisis-en un autre plus haut" : code.defini ? "bouton « Valider une connexion », puis son code" : "choisis d'abord son code, plus haut",
      pastille(e.essais.tablette) + bouton(code.defini && !code.bloque));
    h += ligne("Codes papier", e.codes.total ? e.codes.restants + " sur " + e.codes.total + " restants" : "pas encore faits : ouvre « Codes papier »", pastille(e.essais.papier));
    $("da-liste").innerHTML = '<div class="list">' + h + "</div>";
    $("da-papier-etat").textContent = e.codes.total ? e.codes.restants + " restants" : "pas encore faits";
    $("da-verif-form").hidden = !e.codes.restants;
    $("da-etat-titre").textContent = e.active ? "Éteindre la protection" : "Allumer la protection";
    $("da-etat-aide").textContent = e.active ? "Ton mot de passe suffira de nouveau. Les téléphones reliés et les codes restent prêts."
      : e.manque.length ? "À essayer d'abord : " + e.manque.join(", ") + "." : "Tout est prêt. Les autres appareils seront déconnectés : ils devront se reconnecter et être validés.";
    $("da-etat-ok").textContent = e.active ? "Éteindre" : "Allumer";
    $("da-etat-ok").disabled = !e.active && e.manque.length > 0;
    $("da-liste").querySelectorAll("[data-essai]").forEach((b) => b.addEventListener("click", essayer));
    $("da-liste").querySelectorAll("[data-perdu]").forEach((b) => b.addEventListener("click", () => perdu(Number(b.getAttribute("data-perdu")))));
  }

  function finEssai(texte, type) {
    clearInterval(suivi);
    suivi = null;
    $("da-essai").hidden = true;
    message("da-msg", texte, type);
    charger();
  }
  async function essayer() {
    let d;
    try { d = await demander("POST", "/essai"); } catch (e) { message("da-msg", e.message, "err"); return; }
    message("da-msg", "");
    $("da-numero").textContent = d.numero;
    $("da-essai-texte").textContent = "Valide sur le téléphone en tapant ce numéro, ou sur la tablette avec « Valider une connexion ». Deux minutes.";
    $("da-essai").hidden = false;
    clearInterval(suivi);
    const ici = suivi = setInterval(async () => {
      let r;
      try { r = await demander("GET", "/essai/" + encodeURIComponent(d.id)); } catch (e) { return; }
      if (suivi !== ici) return;
      if (r.etat === "validee") finEssai(r.par === "tablette" ? "Essai réussi avec la tablette." : "Essai réussi avec le téléphone.", "ok");
      else if (r.etat === "refusee") finEssai("Essai refusé.", "err");
      else if (r.etat === "expiree") finEssai("Personne n'a validé à temps.", "err");
    }, 1500);
  }

  async function perdu(id) {
    if (!confirm("Téléphone perdu ? Il ne pourra plus valider de connexion ni recevoir de notifications, et ses sessions seront fermées.")) return;
    try {
      const d = await demander("DELETE", "/telephones/" + id);
      message("da-msg", "C'est coupé. Sessions fermées : " + d.sessions + ". Relie ton nouveau téléphone quand tu l'auras. Pense aussi à retirer l'ancien de WireGuard.", "ok");
    } catch (e) { message("da-msg", e.message, "err"); }
    charger();
    document.dispatchEvent(new CustomEvent("hub:connexions"));       // la liste des appareils connectés a changé
  }

  function formulaire(form, champ, zone, envoyer) {
    $(form).addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const b = $(form).querySelector("button"), valeur = $(champ).value;
      b.disabled = true;
      message(zone, "Vérification…");
      try { message(zone, await envoyer(valeur), "ok"); }
      catch (e) { message(zone, e.message, "err"); }
      $(champ).value = "";
      b.disabled = false;
      charger();
    });
  }
  formulaire("da-lien-form", "da-lien-mdp", "da-lien-msg", async (mot_de_passe) => {
    const d = await demander("POST", "/lien", { mot_de_passe });
    $("da-lien-code").textContent = d.code.slice(0, 4) + " " + d.code.slice(4);
    $("da-lien-code").hidden = false;
    clearTimeout(effacer);
    effacer = setTimeout(() => { $("da-lien-code").hidden = true; $("da-lien-code").textContent = ""; message("da-lien-msg", ""); charger(); }, d.minutes * 60000);
    return "Tape ce code dans l'appli dans les " + d.minutes + " minutes.";
  });
  formulaire("da-papier-form", "da-papier-mdp", "da-papier-msg", async (mot_de_passe) => {
    const d = await demander("POST", "/codes", { mot_de_passe });
    $("da-papier-liste").innerHTML = d.codes.map((c) => "<li>" + esc(c) + "</li>").join("");
    $("da-papier-codes").hidden = false;
    return "Imprime ou recopie-les, puis vérifie-en un.";
  });
  formulaire("da-verif-form", "da-verif-code", "da-papier-msg", async (code) => {
    await demander("POST", "/essai-papier", { code });
    $("da-papier-codes").hidden = true;
    $("da-papier-liste").innerHTML = "";
    return "Ce code est bon, et il reste utilisable.";
  });
  formulaire("da-etat-form", "da-etat-mdp", "da-etat-msg", async (mot_de_passe) => {
    if (etat && etat.active) { await demander("POST", "/eteindre", { mot_de_passe }); return "Protection éteinte."; }
    const d = await demander("POST", "/activer", { mot_de_passe });
    document.dispatchEvent(new CustomEvent("hub:connexions"));
    return "Protection allumée." + (d.sessions ? " Sessions fermées ailleurs : " + d.sessions + "." : "");
  });
  $("da-imprimer").addEventListener("click", () => {
    document.documentElement.classList.add("da-impression");
    window.print();
    document.documentElement.classList.remove("da-impression");
  });

  Hub.auChargement("systeme", charger);
  document.addEventListener("hub:double", charger);
  document.addEventListener("hub:page", (e) => {
    if (e.detail.page === "acces") { charger(); return; }
    // On quitte la page : les codes ne restent pas affichés derrière.
    $("da-papier-codes").hidden = true; $("da-papier-liste").innerHTML = "";
    $("da-lien-code").hidden = true; $("da-lien-code").textContent = "";
  });
})();
