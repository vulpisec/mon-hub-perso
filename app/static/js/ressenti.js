/* =========================================================
   ressenti.js — ressenti après chaque séance (lot 60), partagé par le hub et le téléphone.
   window.Ressenti :
     choix(seance, echelles, surNote) → bloc avec les deux échelles (effort 1 à 10, forme 1 à 5).
       Chaque touche s'enregistre aussitôt ; retoucher la même note l'efface.
     aNoter(zone, apres)              → « Comment c'était ? » : les séances des deux derniers jours sans réponse.
     texte(seance)                    → « effort 7 · forme 3 » pour les listes.
   Les notes sont enregistrées par PATCH /api/sport/seances/{id} ; tout le calcul est dans ressenti.py.
   Styles : css/ressenti.css. Aucun texte reçu n'est inséré comme du HTML.
   ========================================================= */
(function () {
  "use strict";
  const ICONES = { course: "🏃", velo: "🚴", natation: "🏊", autre: "⏱" };
  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }

  async function appel(url, corps) {
    let r;
    try { r = await fetch(url, corps && { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Erreur " + r.status);
    return d;
  }

  function echelle(titre, mots, bouts, valeur, choisir) {
    const z = el("div", "rs-echelle");
    z.setAttribute("role", "group");
    z.setAttribute("aria-label", titre);
    const tete = el("div", "rs-tete"), mot = el("span", "rs-mot");
    tete.appendChild(el("b", null, titre)); tete.appendChild(mot);
    z.appendChild(tete);
    const l = el("div", "rs-notes n" + mots.length), boutons = mots.map((m, i) => {
      const b = el("button", null, String(i + 1));
      b.type = "button"; b.title = m; b.setAttribute("aria-label", (i + 1) + " sur " + mots.length + ", " + m);
      b.addEventListener("click", () => choisir(valeur === i + 1 ? null : i + 1));
      l.appendChild(b);
      return b;
    });
    z.appendChild(l);
    const pied = el("div", "rs-bouts");
    bouts.forEach((t) => pied.appendChild(el("span", null, t)));
    z.appendChild(pied);
    z.fixer = (v) => {
      valeur = v;
      mot.textContent = v ? mots[v - 1] : "";
      boutons.forEach((b, i) => { b.setAttribute("aria-pressed", String(v === i + 1)); });
    };
    z.fixer(valeur);
    return z;
  }

  function choix(seance, echelles, surNote) {
    const bloc = el("div", "rs-choix"), etat = el("div", "rs-etat");
    etat.setAttribute("role", "status");
    const v = { effort: seance.effort || null, forme: seance.forme || null };
    // Une écriture à la fois, dans l'ordre des touches : deux touches rapides ne se croisent pas.
    let file = Promise.resolve();
    const noter = (cle, zone) => (n) => {
      const avant = v[cle];
      v[cle] = n; zone().fixer(n);
      file = file.then(async () => {
        try {
          const d = await appel("/api/sport/seances/" + seance.id, { [cle]: n });
          etat.className = "rs-etat";
          etat.textContent = d.charge_ressentie ? "Noté. Charge ressentie : " + d.charge_ressentie.toLocaleString("fr-FR") + "." : "Noté.";
          if (surNote) surNote({ effort: d.effort, forme: d.forme });
        } catch (e) {
          if (v[cle] === n) { v[cle] = avant; zone().fixer(avant); }
          etat.className = "rs-etat err";
          etat.textContent = "Non enregistré : " + e.message;
        }
      });
    };
    const e = echelle("Effort", echelles.efforts, ["très facile", "maximal"], v.effort, noter("effort", () => e));
    const f = echelle("Forme juste après", echelles.formes, ["très basse", "excellente"], v.forme, noter("forme", () => f));
    bloc.appendChild(e); bloc.appendChild(f); bloc.appendChild(etat);
    return bloc;
  }

  const quand = (debut) => {
    const d = new Date(debut), jour = (x) => x.toDateString(), h = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    const hier = new Date(); hier.setDate(hier.getDate() - 1);
    return (jour(d) === jour(new Date()) ? "aujourd'hui" : jour(d) === jour(hier) ? "hier" : d.toLocaleDateString("fr-FR", { weekday: "long" })) + " à " + h;
  };

  async function aNoter(zone, apres) {
    const tour = (zone.rsTour = (zone.rsTour || 0) + 1);
    let d;
    try { d = await appel("/api/ressenti/a-noter"); }
    catch (e) { return; }                       // hub injoignable : la page le dit déjà ailleurs
    // Deux lectures en même temps : seule la dernière s'affiche. Une question déjà commencée n'est pas effacée.
    if (tour !== zone.rsTour || zone.querySelector("[data-commence]")) return;
    zone.textContent = "";
    zone.hidden = !d.a_noter.length;
    if (!d.a_noter.length) return;
    zone.appendChild(el("div", "rs-titre", "Comment c'était ?"));
    // Une séance à la fois, la plus récente d'abord : la suivante arrive quand celle-ci est faite.
    d.a_noter.slice(0, 1).forEach((s) => {
      const c = el("div", "rs-seance"), t = el("div", "rs-quoi");
      t.appendChild(el("b", null, (ICONES[s.sport] || "⏱") + " " + s.texte));
      const reste = d.a_noter.length - 1;
      t.appendChild(el("span", null, quand(s.debut) + (reste ? " · encore " + reste + " à noter ensuite" : "")));
      const fermer = () => {
        if (!c.isConnected) return;
        c.remove();
        zone.hidden = true; zone.textContent = "";
        aNoter(zone, apres);
        if (apres) apres();
      };
      const passer = el("button", "rs-passer", "Ne pas noter");
      passer.type = "button";
      passer.addEventListener("click", async () => {
        passer.disabled = true;
        if (c.dataset.commence) { fermer(); return; }       // une seule des deux notes suffit : elle est gardée
        try { await appel("/api/sport/seances/" + s.id, { ressenti_passe: true }); fermer(); }
        catch (e) { passer.disabled = false; passer.textContent = "Réessayer (" + e.message + ")"; }
      });
      c.appendChild(t);
      c.appendChild(choix(s, d.echelles, (v) => {
        if (v.effort || v.forme) { c.dataset.commence = "1"; passer.textContent = "Terminer"; }
        else { delete c.dataset.commence; passer.textContent = "Ne pas noter"; }
        if (v.effort && v.forme) setTimeout(fermer, 1100);  // le temps de lire « Noté »
      }));
      c.appendChild(passer);
      zone.appendChild(c);
    });
  }

  const texte = (s) => [s.effort ? "effort " + s.effort : "", s.forme ? "forme " + s.forme : ""].filter(Boolean).join(" · ");
  window.Ressenti = { choix, aNoter, texte, el };
})();
