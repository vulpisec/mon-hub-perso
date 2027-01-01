/* navi_seule.js — carte « Navi travaille seule » (lot 48). API : /api/navi/seule.
   Pause générale, tâches, séances regardées, séance de demain, historique avec « Annuler ».
   Tout est décidé et vérifié par le hub (navi_seule.py) : la page affiche et transmet. */
(function () {
  "use strict";
  const carte = document.getElementById("navi-seule-card");
  if (!carte) return;
  const API = "/api/navi/seule";
  const el = (id) => document.getElementById("ns-" + id);

  const SEUILS = [["pluie_pct", "Pluie dès (%)"], ["vent_kmh", "Vent dès (km/h)"], ["rafales_kmh", "Rafales dès (km/h)"], ["chaleur_c", "Chaud dès (°C ressentis)"],
    ["gel_c", "Froid dès (°C ressentis)"], ["horizon_jours", "Jours regardés"]];

  carte.innerHTML =
    '<div class="card-head">' +
      '<div class="tag" style="background:color-mix(in srgb,var(--navi) 15%,transparent);color:var(--navi)">↻</div>' +
      '<h3>Navi travaille seule</h3><span class="sub" id="ns-sub">…</span>' +
    '</div>' +
    '<div class="navi-alerte" id="ns-pause-msg" role="status" hidden>Tout est en pause : Navi ne fait rien seule. Elle répond toujours quand tu lui écris.</div>' +
    '<div class="navi-alerte" id="ns-sport-msg" role="status" hidden>Le sport est suspendu : aucune séance déplacée, proposée, rappelée ou envoyée. À toi de dire quand il reprend.</div>' +
    '<div class="navi-reglages">' +
      '<button type="button" class="inv-add" id="ns-sport">Suspendre le sport</button>' +
      '<button type="button" class="inv-add" id="ns-pause">Mettre en pause</button>' +
      '<p class="sys-aide navi-diag">« Mettre en pause » arrête tout ce que Navi fait seule : les deux tâches ci-dessous, le récap du matin, le débrief du soir, la veille tech et le tri des mails.</p>' +
      '<div class="navi-recap"><div class="navi-recap-titre">🌦 Sorties du week-end selon la météo</div>' +
        '<label class="navi-coche"><input type="checkbox" id="ns-meteo"> Regarder la météo des sorties, toutes les heures de 7 h à 21 h</label>' +
        '<label class="navi-coche"><input type="checkbox" id="ns-home_trainer"> À vélo, passer sur home trainer s\'il n\'y a pas de bon créneau</label>' +
        '<p class="sys-aide navi-diag">Run et Bike du samedi et du dimanche, calendrier Sport. À plus de 24 h, Navi change l\'heure ou le jour et te prévient. ' +
          'À 24 h ou moins, elle te le propose. En semaine, tes trajets ne bougent pas.</p></div>' +
      '<details class="navi-recap ns-seuils"><summary>Ce qui te gêne dehors</summary><div class="ns-grille">' +
        SEUILS.map((s) => '<label class="court">' + s[1] + '<input class="inv-input" id="ns-' + s[0] + '" type="number" step="1"></label>').join("") + '</div></details>' +
      '<div class="navi-recap"><div class="navi-recap-titre">🏃 Séance complète la veille</div>' +
        '<label class="navi-coche"><input type="checkbox" id="ns-veille"> Envoyer la séance du lendemain</label>' +
        '<label class="court">Heure<input class="inv-input" id="ns-heure" type="time"></label>' +
        '<label class="navi-coche"><input type="checkbox" id="ns-phrase"> Avec un mot de Navi</label>' +
        '<p class="sys-aide navi-diag" id="ns-par"></p></div>' +
      '<button type="button" class="inv-add" id="ns-enregistrer">Enregistrer</button>' +
      '<button type="button" class="sys-lien" id="ns-verifier">Regarder la météo maintenant</button>' +
      '<button type="button" class="sys-lien" id="ns-demain">Voir la séance de demain</button>' +
      '<button type="button" class="sys-lien" id="ns-envoyer" hidden>L\'envoyer sur mon téléphone</button>' +
      '<pre class="navi-resultat navi-recap-texte" id="ns-texte" hidden></pre>' +
    '</div>' +
    '<div class="doc-msg" id="ns-msg" role="status"></div>' +
    '<details class="ns-item"><summary>Tes 7 prochains jours, lus dans ta note</summary><div id="ns-semaine"></div></details>' +
    '<div class="navi-recap-titre ns-titre">Sorties surveillées</div><div id="ns-seances"></div>' +
    '<div class="navi-recap-titre ns-titre">Ce que Navi a fait</div><div id="ns-histo"></div>';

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
  // Bloc « titre, détails, note », sans jamais passer par du HTML : raisons et lieux sont du texte.
  function bloc(titre, lignes, note) {
    const b = document.createElement("div"), t = document.createElement("div");
    b.className = "ns-item"; t.className = "ns-t"; t.textContent = titre; b.appendChild(t);
    lignes.filter(Boolean).forEach((l) => { const p = document.createElement("div"); p.className = "ns-l"; p.textContent = l; b.appendChild(p); });
    if (note) { const n = document.createElement("div"); n.className = "ns-n"; n.textContent = note; b.appendChild(n); }
    return b;
  }
  function remplir(zone, blocs, vide) {
    zone.textContent = "";
    if (blocs.length) blocs.forEach((b) => zone.appendChild(b));
    else { const p = document.createElement("p"); p.className = "sys-aide"; p.textContent = vide; zone.appendChild(p); }
  }

  let pause = false, suspendu = true;
  function afficher(d) {
    pause = d.pause;
    ["meteo", "home_trainer", "veille", "phrase"].forEach((k) => { el(k).checked = d.reglages[k]; });
    el("heure").value = d.reglages.heure;
    SEUILS.forEach((s) => { el(s[0]).value = d.reglages[s[0]]; });
    suspendu = d.suspendu;
    el("sport").textContent = suspendu ? "Reprendre le sport" : "Suspendre le sport";
    el("sport-msg").hidden = !suspendu;
    el("sub").textContent = pause ? "en pause" : suspendu ? "sport suspendu" : d.reglages.meteo || d.reglages.veille ? "en marche" : "tâches coupées";
    el("pause").textContent = pause ? "Reprendre" : "Mettre en pause";
    el("pause-msg").hidden = !pause;
    el("verifier").disabled = pause || suspendu;
    el("par").textContent = (d.plan ? "Séances lues dans ta note " + d.plan.note + " (version du " + d.plan.modifiee + ")." :
      "⚠ Note Sport/calendrier.md absente du coffre : le hub écrit des séances simples à la place des tiennes.") + " Le mot est écrit par " + d.phrase_par + ".";
    remplir(el("histo"), d.historique.map((a) => {
      if (a.tache === "veille") {
        const b = bloc(a.titre, [], "Envoyée le " + a.quand), x = document.createElement("details"), s = document.createElement("summary"), p = document.createElement("pre");
        s.textContent = "Lire la séance"; p.className = "navi-resultat"; p.textContent = a.raison;
        x.appendChild(s); x.appendChild(p); b.appendChild(x);
        return b;
      }
      const b = bloc((a.titre === "Bike" ? "Vélo" : "Course") + " : " + a.avant + " → " + a.apres, ["Raison : " + a.raison], "Le " + a.quand + " · " + a.etat);
      if (a.annulable) {
        const n = document.createElement("button");
        n.type = "button"; n.className = "sys-lien"; n.textContent = "Annuler"; n.dataset.annuler = a.id;
        n.setAttribute("aria-label", "Annuler : remettre la séance au " + a.avant);
        b.appendChild(n);
      }
      return b;
    }), "Rien pour l'instant.");
  }
  async function seances() {
    try {
      const d = await appel("GET", "/seances");
      remplir(el("semaine"), d.semaine.map((j) => bloc(j.jour, j.seances.length || j.incompris.length ? j.seances : ["Repos"],
        j.incompris.length ? "⚠ Non compris : " + j.incompris.join(" ; ") : "")), "Aucun jour lu : note Sport/calendrier.md absente du coffre, ou semaine non écrite.");
      remplir(el("seances"), d.seances.map((s) => bloc(s.titre + " · " + s.quand, [s.meteo, s.probleme && "⚠ " + s.probleme], s.etat)),
        suspendu ? "Aucune : le sport est suspendu." : "Aucune sortie Run ou Bike ce week-end dans les prochains jours.");
    } catch (e) { remplir(el("seances"), [], "Illisible : " + e.message); }
  }
  async function charger() {
    try { afficher(await appel("GET")); } catch (e) { el("sub").textContent = "illisible"; message(e.message, "err"); return; }
    await seances();
  }
  // Un bouton à la fois : grisé pendant la demande, message d'erreur lisible.
  function action(id, faire) {
    el(id).addEventListener("click", async () => {
      el(id).disabled = true;
      try { await faire(); } catch (e) { message(e.message, "err"); }
      el(id).disabled = id === "verifier" && (pause || suspendu);
    });
  }

  action("pause", async () => { afficher(await appel("PUT", "", { pause: !pause })); message(pause ? "Navi est en pause." : "Navi reprend son travail.", "ok"); });
  action("sport", async () => { afficher(await appel("PUT", "", { suspendu: !suspendu })); message(suspendu ? "Le sport est suspendu." : "Le sport reprend.", "ok"); await seances(); });
  action("enregistrer", async () => {
    const corps = { heure: el("heure").value };
    ["meteo", "home_trainer", "veille", "phrase"].forEach((k) => { corps[k] = el(k).checked; });
    SEUILS.forEach((s) => { if (el(s[0]).value !== "") corps[s[0]] = Number(el(s[0]).value); });
    afficher(await appel("PUT", "", corps));
    message("Réglages enregistrés.", "ok");
    await seances();
  });
  action("verifier", async () => {
    message("Navi regarde la météo…");
    const d = await appel("POST", "/verifier");
    await charger();
    message(d.faits.length ? d.faits.length + (d.faits.length > 1 ? " séances changées ou proposées." : " séance changée ou proposée.") : "Rien à changer.", "ok");
  });
  action("demain", async () => {
    const d = await appel("GET", "/demain"), z = el("texte");
    z.textContent = d.seances.length ? d.seances.map((s) => s.titre + "\n\n" + s.texte).join("\n\n────────\n\n") : suspendu ? "Le sport est suspendu : rien n'est prévu." : "Rien demain : repos, ou aucune séance au plan.";
    z.hidden = false;
    el("envoyer").hidden = !d.seances.length;
  });
  action("envoyer", async () => {
    message("Envoi…");
    const d = await appel("POST", "/demain/envoyer"), rate = d.envoyees.find((x) => !x.notifie);
    afficher(await appel("GET"));
    message(rate ? "Écrite dans le journal, mais la notification n'est pas partie : " + rate.info : "Envoyée.", rate ? "err" : "ok");
  });
  el("histo").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-annuler]");
    if (!b) return;
    b.disabled = true;
    try {
      afficher(await appel("POST", "/actions/" + b.dataset.annuler + "/annuler"));
      message("La séance est revenue à son ancienne place. Navi n'y touchera plus.", "ok");
      await seances();
    } catch (x) { message(x.message, "err"); b.disabled = false; }
  });

  // Chargée à l'ouverture de sa page seulement : la météo des séances n'a pas à être lue à chaque visite de Navi.
  document.addEventListener("hub:page", (e) => { if (e.detail && e.detail.cat === "navi" && e.detail.page === "seule") charger(); });
})();
