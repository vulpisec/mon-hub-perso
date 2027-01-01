/* =========================================================
   SPORT — type et contenu d'une séance (lot 25).
   Complément de sport.js, sans le modifier : quand le détail d'une séance s'ouvre
   dans la carte « Mes séances », ce fichier ajoute sous l'en-tête un bloc
   « Type de séance » (liste propre au sport) et « Contenu » (ce qui a été fait).
   Enregistrement : PATCH /api/sport/seances/{id} {type_seance, contenu}.
   Lot 60 : le ressenti (effort, forme) se note au même endroit, voir ressenti.js.
   Navi lit ces deux champs (outil sport) et peut les remplir quand tu le lui dis.
   Chargé par navi.js (voir la fin de ce fichier-là) : index.html n'a pas été touché.
   ========================================================= */
(function () {
  "use strict";
  const css = `
  .sps-bloc{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-start;background:var(--bg-2);border:1px solid var(--line);border-radius:3px;padding:12px;margin-bottom:12px}
  .sps-bloc label{display:flex;flex-direction:column;gap:4px;font-family:var(--mono);font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;color:var(--faint)}
  .sps-bloc label.large{flex:1 1 260px;min-width:0}
  .sps-bloc select,.sps-bloc textarea{background:var(--bg);color:var(--txt);border:1px solid var(--line-2);border-radius:3px;padding:7px 9px;font:inherit;font-size:13px;text-transform:none;letter-spacing:0}
  .sps-bloc textarea{width:100%;min-height:92px;resize:vertical;line-height:1.45;box-sizing:border-box}
  .sps-bloc .sps-bas{flex-basis:100%;display:flex;gap:10px;align-items:center;font-size:12px;color:var(--muted)}
  `;
  const style = document.createElement("style");
  style.id = "sps-style";
  style.textContent = css;
  document.head.appendChild(style);

  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }

  function idSeance(detail) {
    const a = detail.querySelector('a[href^="/api/sport/seances/"]');
    const m = a && a.getAttribute("href").match(/\/seances\/(\d+)\//);
    return m ? Number(m[1]) : null;
  }

  async function ajouter(detail) {
    const id = idSeance(detail);
    const tete = detail.querySelector(".spt-tete");
    if (!id || !tete || detail.querySelector(".sps-bloc")) return;
    const bloc = el("div", "sps-bloc");
    bloc.dataset.id = String(id);
    tete.after(bloc);                       // posé tout de suite : évite un second ajout pendant le chargement
    let d;
    try {
      const r = await fetch("/api/sport/seances/" + id);
      if (!r.ok) throw new Error();
      d = await r.json();
    } catch (e) { bloc.remove(); return; }
    if (!bloc.isConnected) return;

    const lType = el("label", null, "Type de séance");
    const sel = el("select");
    sel.setAttribute("aria-label", "Type de séance");
    const o0 = el("option", null, "— non précisé —"); o0.value = ""; sel.appendChild(o0);
    (d.types_possibles || []).forEach((t) => { const o = el("option", null, t.charAt(0).toUpperCase() + t.slice(1)); o.value = t; sel.appendChild(o); });
    sel.value = d.type_seance || "";
    lType.appendChild(sel);
    bloc.appendChild(lType);

    const lCont = el("label", "large", "Contenu de la séance");
    const zone = el("textarea");
    zone.maxLength = 2000;
    zone.placeholder = "Ex. : 200 m échauffement · 4 × 50 m poing fermé, 20 s de récup · 8 × 25 m jambes · 200 m souple";
    zone.value = d.contenu || "";
    lCont.appendChild(zone);
    bloc.appendChild(lCont);

    const bas = el("div", "sps-bas");
    const bouton = el("button", "inv-add", "Enregistrer");
    bouton.type = "button";
    bouton.style.background = "var(--sport)";
    const etat = el("span", null, d.sport === "natation"
      ? "Le type règle la charge forfaitaire de la natation ; Navi lit le type et le contenu."
      : "Navi lit le type et le contenu. « Trajet » : compté dans la charge, pas dans les comparaisons.");
    bas.appendChild(bouton); bas.appendChild(etat);
    bloc.appendChild(bas);

    if (d.efforts && window.Ressenti) bloc.appendChild(window.Ressenti.choix(d, { efforts: d.efforts, formes: d.formes }));

    const enregistrer = async () => {
      bouton.disabled = true;
      try {
        const r = await fetch("/api/sport/seances/" + id, { method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ type_seance: sel.value, contenu: zone.value }) });
        const dd = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof dd.detail === "string" ? dd.detail : "Erreur " + r.status);
        etat.textContent = "Enregistré à " + new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) + ".";
      } catch (e) { etat.textContent = "Non enregistré : " + (e.message || "erreur"); }
      bouton.disabled = false;
    };
    bouton.addEventListener("click", enregistrer);
    sel.addEventListener("change", enregistrer);
  }

  function brancher() {
    const detail = document.getElementById("spt-detail");
    if (!detail) return false;
    new MutationObserver(() => ajouter(detail)).observe(detail, { childList: true });
    ajouter(detail);
    return true;
  }
  // sport.js crée la carte au chargement de la page : on attend qu'elle existe.
  if (!brancher()) {
    let essais = 0;
    const t = setInterval(() => { if (brancher() || ++essais > 120) clearInterval(t); }, 500);
  }
})();
