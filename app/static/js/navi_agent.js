/* navi_agent.js — carte « Navi : moteur » et liste « Répondre avec » (lot 43).
   Moteur local (Ollama, modèle 8B) ou Hermes avec le modèle choisi ici. API : /api/navi/agent.
   Les clés d'API ne passent jamais par la page : elles sont dans le .env du serveur.
   window.HubMoteur sert à navi.js : choix() (« agent », « local » ou null) et pret() (réglages lus). */
(function () {
  "use strict";
  const carte = document.getElementById("navi-agent-card");
  const liste = document.getElementById("navi-moteur");
  if (!carte || !liste) return;
  const API = "/api/navi/agent";
  const el = (id) => document.getElementById("na-" + id);
  let etat = null;

  carte.innerHTML =
    '<div class="card-head">' +
      '<div class="tag" style="background:color-mix(in srgb,var(--navi) 15%,transparent);color:var(--navi)">⚙</div>' +
      '<h3>Navi : moteur</h3><span class="sub" id="na-sub">…</span>' +
    '</div>' +
    '<div class="navi-alerte" id="na-manque" role="status" hidden></div>' +
    '<p class="sys-aide navi-diag" id="na-tout" hidden>Claude gère tout Navi : tous les sujets partent en ligne, même ceux fermés dans « Ce qui peut sortir ». Pour changer de fournisseur, éteins d\'abord ce bouton, en haut de la conversation.</p>' +
    '<div class="navi-reglages">' +
      '<p class="sys-aide navi-diag">Navi garde ses règles, ses outils et tes accords, quel que soit le modèle. Avec un modèle en ligne, ' +
        'ton message et les sujets permis dans « Ce qui peut sortir » partent chez le fournisseur. La Navi locale reste sur ton PC de jeu et voit tout.</p>' +
      '<label>Fournisseur<select class="inv-input" id="na-fournisseur"></select></label>' +
      '<label>Modèle<input class="inv-input" id="na-modele" type="text" list="na-modeles" maxlength="120" autocomplete="off" spellcheck="false"><datalist id="na-modeles"></datalist></label>' +
      '<label class="court">Plafond ($ par mois)<input class="inv-input" id="na-plafond" type="number" min="0" max="1000" step="1"></label>' +
      '<div class="navi-recap" id="na-tarif-zone" hidden><div class="navi-recap-titre">Tarif du modèle, en dollars par million de jetons</div>' +
        '<label class="court">Lus<input class="inv-input" id="na-entree" type="number" min="0" max="1000" step="0.01"></label>' +
        '<label class="court">Écrits<input class="inv-input" id="na-sortie" type="number" min="0" max="1000" step="0.01"></label>' +
        '<p class="sys-aide navi-diag">Il est sur la page des tarifs du fournisseur. Sans lui, le plafond ne peut pas compter.</p></div>' +
      '<label class="navi-coche"><input type="checkbox" id="na-secours"> Si ce modèle ne répond pas, la Navi locale répond à sa place</label>' +
      '<button type="button" class="inv-add" id="na-enregistrer">Enregistrer</button>' +
      '<button type="button" class="sys-lien" id="na-liste">Voir les modèles du fournisseur</button>' +
      '<p class="sys-aide navi-diag" id="na-mois"></p>' +
    '</div>' +
    '<div class="doc-msg" id="na-msg" role="status"></div>';

  function message(texte, genre) {
    const m = el("msg");
    m.textContent = texte || "";
    m.className = "doc-msg" + (genre ? " " + genre : "");
  }
  async function appel(methode, chemin, corps) {
    const r = await fetch(API + (chemin || ""), corps === undefined ? { method: methode } :
      { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Le hub a répondu " + r.status + ".");
    return d;
  }
  const dollars = (n) => Number(n).toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";
  const fournisseur = (cle) => etat.fournisseurs.find((f) => f.cle === cle) || {};

  function afficherListe() {
    liste.textContent = "";
    liste.add(new Option("Navi locale (PC de jeu)", "local"));
    liste.add(new Option(etat.modele + (etat.en_ligne ? " (en ligne)" : " (chez moi)"), "agent"));
    liste.value = etat.moteur;
    liste.parentElement.hidden = !etat.configure || etat.tout;     // lot 79 : Claude gère tout, plus de choix à faire
    liste.title = etat.manque || "";
  }

  function choisirFournisseur() {
    const f = fournisseur(el("fournisseur").value);
    el("modeles").textContent = "";
    (f.suggestions || []).forEach((n) => el("modeles").appendChild(new Option(n, n)));
    const connu = f.cle === "anthropic" && (f.suggestions || []).includes(el("modele").value.trim());
    el("tarif-zone").hidden = !f.en_ligne || f.cle === "openrouter" || connu;
  }

  function afficher(d) {
    etat = d;
    const r = d.reglages, s = el("fournisseur");
    s.textContent = "";
    d.fournisseurs.forEach((f) => s.add(new Option(f.libelle + (f.pret ? "" : " · clé absente"), f.cle)));
    s.value = r.fournisseur;
    s.disabled = d.tout;
    el("modele").value = r.modele;
    el("plafond").value = r.plafond;
    el("secours").checked = r.secours;
    el("entree").value = d.tarif ? d.tarif[0] : "";
    el("sortie").value = d.tarif ? d.tarif[1] : "";
    choisirFournisseur();
    el("sub").textContent = !d.configure ? "à configurer sur le serveur" : !d.joignable ? "Hermes injoignable" : d.manque ? "pas prêt" : "prêt";
    el("tout").hidden = !d.tout;
    const alerte = d.manque || (d.joignable ? "" : "Hermes est injoignable : conteneur hub-hermes arrêté ou en cours de démarrage.");
    el("manque").textContent = alerte;
    el("manque").hidden = !alerte;
    el("mois").textContent = "Dépensé ce mois-ci : " + dollars(d.mois.cout) + " sur " + dollars(r.plafond) + " (" + d.mois.appels +
      " appels). C'est le compte du hub ; la facture du fournisseur fait foi.";
    afficherListe();
  }

  async function charger() {
    try { afficher(await appel("GET")); } catch (e) { el("sub").textContent = "illisible"; message(e.message, "err"); }
  }

  el("fournisseur").addEventListener("change", () => {
    const f = fournisseur(el("fournisseur").value);
    el("modele").value = f.cle === etat.reglages.fournisseur ? etat.reglages.modele : (f.suggestions || [""])[0] || "";
    el("entree").value = el("sortie").value = "";
    choisirFournisseur();
  });
  el("modele").addEventListener("input", choisirFournisseur);

  el("enregistrer").addEventListener("click", async () => {
    const corps = { fournisseur: el("fournisseur").value, modele: el("modele").value.trim(),
      plafond: Number(el("plafond").value), secours: el("secours").checked };
    if (!el("tarif-zone").hidden && el("entree").value !== "" && el("sortie").value !== "")
      corps.tarif = [Number(el("entree").value), Number(el("sortie").value)];
    try { afficher(await appel("PUT", "", corps)); message("Réglages enregistrés.", "ok"); } catch (e) { message(e.message, "err"); }
  });

  el("liste").addEventListener("click", async () => {
    try {
      const d = await appel("GET", "/modeles?fournisseur=" + encodeURIComponent(el("fournisseur").value));
      el("modeles").textContent = "";
      d.modeles.forEach((n) => el("modeles").appendChild(new Option(n, n)));
      message(d.modeles.length ? d.modeles.length + " modèles : clique dans « Modèle » et tape quelques lettres pour choisir." : "Aucun modèle : clé absente ?", d.modeles.length ? "ok" : "err");
    } catch (e) { message(e.message, "err"); }
  });

  liste.addEventListener("change", async () => {
    try { afficher(await appel("PUT", "", { moteur: liste.value })); document.dispatchEvent(new CustomEvent("hub:moteur")); }
    catch (e) { liste.value = etat.moteur; message(e.message, "err"); }
  });

  document.addEventListener("hub:tout", async () => { await charger(); document.dispatchEvent(new CustomEvent("hub:moteur")); });

  let premier = null;
  const pret = () => (premier = premier || charger());
  window.HubMoteur = { choix: () => (etat ? liste.value : null), pret: pret,
    etat: () => ({ modele: etat.modele, pret: etat.joignable && !etat.manque }) };
  Hub.auChargement("navi", pret);
})();
