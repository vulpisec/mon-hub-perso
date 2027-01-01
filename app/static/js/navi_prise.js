/* navi_prise.js — carte « Navi : ce qui peut sortir » (lot 41).
   Réglages de la prise MCP (/api/navi/prise) : active ou coupée, domaines ouverts à un modèle en
   ligne, notes choisies, jeton de l'agent, et aperçu exact de ce que recevrait le modèle.
   Carte autonome : tout son contenu est créé ici, dans <article id="navi-prise-card">. */
(function () {
  "use strict";
  const carte = document.getElementById("navi-prise-card");
  if (!carte) return;
  const API = "/api/navi/prise";
  const el = (id) => document.getElementById("np-" + id);
  let etat = null;

  carte.innerHTML =
    '<div class="card-head">' +
      '<div class="tag" style="background:color-mix(in srgb,var(--navi) 15%,transparent);color:var(--navi)">⇄</div>' +
      '<h3>Navi : ce qui peut sortir</h3>' +
      '<span class="sub" id="np-sub">…</span>' +
      '<button type="button" class="icon-btn" id="np-ouvrir" title="Régler la prise de Navi" aria-label="Régler la prise de Navi" aria-expanded="false" aria-controls="np-corps">⚙</button>' +
    '</div>' +
    '<p class="navi-alerte" id="np-tout" hidden>Claude gère tout Navi : ce tri est suspendu, tous les sujets sont ouverts. Tes choix ci-dessous sont gardés et reviendront quand tu éteindras le bouton.</p>' +
    '<div class="navi-reglages" id="np-corps" hidden>' +
      '<p class="sys-aide navi-diag">Cette prise permet à un agent (Hermes) de faire tourner Navi avec le modèle de ton choix. ' +
        'Avec un modèle en ligne, ce que ses outils lisent part chez le fournisseur. Un sujet décoché reste sur le serveur : c\'est le hub qui bloque, pas le modèle. ' +
        'La Navi locale garde tous ses outils.</p>' +
      '<label class="navi-coche"><input type="checkbox" id="np-active"> Prise active</label>' +
      '<div class="navi-recap"><div class="navi-recap-titre">Sujets permis à un modèle en ligne</div><div id="np-domaines" style="flex:1 1 100%"></div>' +
        '<p class="sys-aide navi-diag" id="np-travail"></p></div>' +
      '<div class="navi-recap"><div class="navi-recap-titre">Notes permises quand « Notes et documents » est décoché</div>' +
        '<textarea class="inv-input" id="np-notes" rows="2" style="flex:1 1 100%" placeholder="Un titre exact par ligne, par exemple : Moi - Entraînement" aria-label="Titres des notes permises"></textarea></div>' +
      '<div class="navi-recap"><div class="navi-recap-titre">Sécurité</div>' +
        '<label class="navi-coche"><input type="checkbox" id="np-exterieures"> L\'agent lit aussi ailleurs (mails, web) : toutes ses écritures attendent mon accord</label>' +
        '<p class="sys-aide navi-diag">Un modèle qui tourne chez toi (page « Moteur », Ollama) voit tous les sujets : rien ne sort alors de chez toi.</p></div>' +
      '<button type="button" class="inv-add" id="np-enregistrer">Enregistrer</button>' +
      '<div class="navi-recap"><div class="navi-recap-titre">Voir ce que recevrait le modèle</div>' +
        '<label>Outil<select class="inv-input" id="np-outil"></select></label>' +
        '<label>Mot cherché ou titre<input class="inv-input" id="np-texte" type="text" maxlength="200" placeholder="pour Recherche et Lecture d\'une note"></label>' +
        '<button type="button" class="sys-lien" id="np-apercu">Aperçu</button>' +
        '<pre class="navi-resultat navi-recap-texte" id="np-sortie" hidden></pre></div>' +
      '<div class="navi-recap"><div class="navi-recap-titre">Jeton pour un autre agent (Hermes a déjà le sien) <span id="np-jeton-etat"></span></div>' +
        '<button type="button" class="sys-lien" id="np-jeton-creer">Créer un jeton</button>' +
        '<button type="button" class="sys-lien" id="np-jeton-revoquer" hidden>Révoquer</button>' +
        '<div class="sys-nouveau" id="np-jeton-nouveau" style="flex:1 1 100%" hidden><div class="sys-nouveau-titre">⚠ Copie ce jeton maintenant : il ne sera plus jamais affiché.</div>' +
          '<div class="sys-nouveau-ligne"><code id="np-jeton-valeur"></code></div>' +
          '<button class="sys-lien" id="np-jeton-masquer" type="button">J\'ai copié le jeton, masquer</button></div></div>' +
    '</div>' +
    '<div class="doc-msg" id="np-msg" role="status"></div>';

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

  function dateHeure(iso) {
    return new Date(iso).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  function afficher(d) {
    etat = d;
    const r = d.reglages;
    const ouverts = d.domaines.filter((x) => x.ouvert).length;
    el("tout").hidden = !d.tout;
    el("sub").textContent = d.tout ? "tout est ouvert" : !r.active ? "prise coupée" :
      ouverts + " sujets permis sur " + d.domaines.length;
    el("active").checked = r.active;
    el("exterieures").checked = r.prises_exterieures;
    el("notes").value = r.notes_ouvertes.join("\n");
    const zone = el("domaines");
    zone.textContent = "";
    d.domaines.forEach((x) => {
      const l = document.createElement("label"), c = document.createElement("input"), t = document.createElement("span");
      l.className = "navi-coche";
      l.style.margin = "4px 0";
      c.type = "checkbox";
      c.checked = x.ouvert;
      c.dataset.domaine = x.cle;
      c.disabled = !!x.verrouille;
      const b = document.createElement("b");
      b.textContent = x.libelle;
      t.append(b, " · " + x.aide);
      l.append(c, t);
      zone.appendChild(l);
    });
    el("travail").textContent = d.calendriers_travail.length ?
      "Calendriers traités comme ceux du travail : " + d.calendriers_travail.join(", ") + "." :
      "Aucun calendrier du travail trouvé (calendrier externe, ou nom contenant « travail », « pro »…).";
    const s = el("outil"), choisi = s.value;
    s.textContent = "";
    d.outils_lecture.forEach((o) => s.add(new Option(o.libelle, o.nom)));
    if (choisi) s.value = choisi;
    el("jeton-etat").textContent = d.jeton ? "· créé le " + dateHeure(d.jeton.cree_le) +
      (d.jeton.derniere_utilisation ? " · utilisé le " + dateHeure(d.jeton.derniere_utilisation) : " · jamais utilisé") : "· aucun";
    el("jeton-creer").textContent = d.jeton ? "Remplacer le jeton" : "Créer un jeton";
    el("jeton-revoquer").hidden = !d.jeton;
  }

  async function charger() {
    try { afficher(await appel("GET")); } catch (e) { el("sub").textContent = "illisible"; message(e.message, "err"); }
  }

  el("ouvrir").addEventListener("click", () => {
    const z = el("corps");
    z.hidden = !z.hidden;
    el("ouvrir").setAttribute("aria-expanded", String(!z.hidden));
    if (!z.hidden) charger();
  });

  el("enregistrer").addEventListener("click", async () => {
    const domaines = {};
    carte.querySelectorAll("input[data-domaine]").forEach((c) => { domaines[c.dataset.domaine] = c.checked; });
    try {
      afficher(await appel("PUT", "", {
        active: el("active").checked, prises_exterieures: el("exterieures").checked, ou: "en_ligne",
        domaines: domaines, notes_ouvertes: el("notes").value.split("\n").map((x) => x.trim()).filter(Boolean),
      }));
      message("Réglages enregistrés.", "ok");
    } catch (e) { message(e.message, "err"); }
  });

  el("apercu").addEventListener("click", async () => {
    try {
      const d = await appel("GET", "/apercu?outil=" + encodeURIComponent(el("outil").value) + "&texte=" + encodeURIComponent(el("texte").value));
      el("sortie").textContent = d.texte;
      el("sortie").hidden = false;
      message("Aperçu avec les réglages enregistrés. Rien n'a été envoyé.", "ok");
    } catch (e) { message(e.message, "err"); }
  });

  el("jeton-creer").addEventListener("click", async () => {
    if (etat && etat.jeton && !confirm("Remplacer le jeton ? L'agent perdra l'accès jusqu'à ce que tu lui donnes le nouveau.")) return;
    try {
      const d = await appel("POST", "/jeton");
      el("jeton-valeur").textContent = d.jeton;
      el("jeton-nouveau").hidden = false;
      await charger();
    } catch (e) { message(e.message, "err"); }
  });
  el("jeton-masquer").addEventListener("click", () => { el("jeton-valeur").textContent = ""; el("jeton-nouveau").hidden = true; });
  el("jeton-revoquer").addEventListener("click", async () => {
    if (!confirm("Révoquer le jeton ? L'agent n'aura plus aucun accès au hub.")) return;
    try { await appel("DELETE", "/jeton"); await charger(); message("Jeton révoqué.", "ok"); } catch (e) { message(e.message, "err"); }
  });

  document.addEventListener("hub:tout", charger);
  charger();
})();
