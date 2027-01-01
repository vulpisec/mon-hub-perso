/* =========================================================
   MODULE SPORT — séances .fit (course, vélo, natation)
   Fichier autonome : il crée sa propre carte dans le secteur
   « Santé & Sport » (chargée à la première ouverture du secteur) et parle à l'API /api/sport (sport_fit.py).
   Toutes les mesures affichées sont recalculées par le hub à partir
   des données brutes seconde par seconde (pas les totaux de l'appareil).
   ========================================================= */
(function () {
  "use strict";

  // ---------- Couleurs des courbes (palette validée, fond sombre) ----------
  const COUL = {
    vitesse: "#3987e5",   // allure / vitesse
    fc: "#d95926",        // fréquence cardiaque
    puissance: "#199e70", // puissance
    cadence: "#c98500",   // cadence
    altitude: "#8C9BAB",  // profil : neutre, ce n'est qu'un contexte
    trace: "#3987e5",
  };
  const ICONES = { course: "🏃", velo: "🚴", natation: "🏊", autre: "⏱" };
  // Identité des sports dans les vues multi-séances (3 premiers créneaux validés « toutes paires »).
  const COUL_SPORT = { course: "#3987e5", velo: "#d95926", natation: "#199e70", autre: "#8C9BAB" };
  const LIB_SPORT = { course: "Course", velo: "Vélo", natation: "Natation", autre: "Autre" };

  // ---------- Styles propres au module (préfixe spt-) ----------
  const css = `
  .spt-ligne.spt-montre{cursor:default}
  .spt-badge{font-family:var(--mono);font-size:10px;padding:1px 6px;border-radius:999px;border:1px solid var(--line-2);color:var(--muted);vertical-align:1px}
  .spt-barre{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
  .spt-barre .seg-toggle button{font-size:12px}
  .spt-barre .spt-droite{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap}
  .spt-reglages{display:none;flex-wrap:wrap;gap:10px;align-items:flex-end;background:color-mix(in srgb,var(--sport) 5%,transparent);border:1px dashed var(--line-2);border-radius:3px;padding:12px;margin-bottom:12px}
  .spt-reglages label{display:flex;flex-direction:column;gap:4px;font-family:var(--mono);font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;color:var(--faint)}
  .spt-reglages .inv-input{width:110px}
  .spt-reglages .spt-coche span:last-child{display:flex;align-items:center;gap:6px;height:36px;text-transform:none;letter-spacing:0;font-size:12px;color:var(--muted)}
  .spt-reglages p{flex-basis:100%;font-size:12px;color:var(--muted);line-height:1.5}
  .spt-ligne{background:var(--bg-2);display:flex;align-items:center;gap:12px;padding:11px 13px;cursor:pointer;border:none;width:100%;text-align:left;color:var(--txt);font:inherit}
  .spt-ligne:hover,.spt-ligne:focus-visible{background:var(--card-hi);outline:none}
  .spt-ligne .ic{font-size:20px;width:28px;text-align:center;flex:none}
  .spt-ligne .t{font-size:13.5px;font-weight:500}
  .spt-ligne .m{font-family:var(--mono);font-size:11px;color:var(--faint);margin-top:1px}
  .spt-ligne .v{margin-left:auto;text-align:right;font-family:var(--mono);font-size:12px;color:var(--muted);line-height:1.5;flex:none}
  .spt-ligne .v b{color:var(--txt);font-weight:700;font-size:13px}
  .spt-tete{display:flex;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:12px}
  .spt-tete .titre{font-family:var(--display);font-weight:600;font-size:16px}
  .spt-tete .sous{font-family:var(--mono);font-size:11px;color:var(--faint);margin-top:2px}
  .spt-tete .actions{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap}
  .spt-avert{background:color-mix(in srgb,var(--inventaire) 7%,transparent);border:1px solid color-mix(in srgb,var(--inventaire) 28%,transparent);border-radius:3px;padding:10px 12px;margin-bottom:12px;font-size:12.5px;color:var(--muted);line-height:1.55}
  .spt-avert div::before{content:"⚠ ";color:var(--inventaire)}
  .spt-tuiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(132px,1fr));gap:8px;margin-bottom:14px}
  .spt-tuile{background:var(--bg-2);border:1px solid var(--line);border-radius:3px;padding:11px 13px}
  .spt-tuile .k{font-family:var(--mono);font-size:10px;letter-spacing:.06em;text-transform:uppercase;color:var(--faint)}
  .spt-tuile .val{font-family:var(--mono);font-weight:700;font-size:19px;margin-top:4px;letter-spacing:-.01em;color:var(--txt)}
  .spt-tuile .val small{font-size:11px;color:var(--muted);font-weight:500}
  .spt-tuile .d{font-family:var(--mono);font-size:10.5px;color:var(--faint);margin-top:2px}
  .spt-titre-bloc{font-family:var(--mono);font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--faint);margin:18px 0 8px;display:flex;align-items:center;gap:10px}
  .spt-titre-bloc .seg-toggle{margin-left:auto}
  #spt-carte{height:300px;border-radius:3px;background:var(--bg-2);border:1px solid var(--line)}
  .spt-graphes{position:relative;user-select:none;-webkit-user-select:none}
  .spt-panneau{position:relative}
  .spt-panneau svg{display:block;width:100%;overflow:visible}
  .spt-panneau .nom{position:absolute;left:52px;top:2px;font-family:var(--mono);font-size:10.5px;color:var(--muted);pointer-events:none;display:flex;align-items:center;gap:6px}
  .spt-panneau .nom i{display:inline-block;width:14px;height:2px;border-radius:1px}
  .spt-axe text{font-family:var(--mono);font-size:10px;fill:var(--faint)}
  .spt-grille line{stroke:color-mix(in srgb,var(--txt) 6%,transparent);stroke-width:1}
  .spt-info{position:absolute;pointer-events:none;background:var(--card);border:1px solid var(--line-2);border-radius:3px;padding:8px 10px;font-family:var(--mono);font-size:11px;color:var(--muted);min-width:150px;box-shadow:0 8px 26px rgba(0,0,0,.45);display:none;z-index:5}
  .spt-info .ligne{display:flex;align-items:center;gap:8px;margin-top:3px}
  .spt-info .ligne i{display:inline-block;width:12px;height:2px;border-radius:1px;flex:none}
  .spt-info .ligne b{color:var(--txt);font-weight:700;margin-left:auto;padding-left:10px}
  .spt-info .x{color:var(--txt);font-weight:700;margin-bottom:2px}
  .spt-zones{display:flex;flex-direction:column;gap:7px}
  .spt-zone{display:grid;grid-template-columns:118px 1fr 92px;align-items:center;gap:10px;font-size:12px}
  .spt-zone .nz{color:var(--muted);font-family:var(--mono);font-size:11px;line-height:1.25}
  .spt-zone .nz small{display:block;color:var(--faint);font-size:10px}
  .spt-zone .piste{height:12px;position:relative}
  .spt-zone .piste span{position:absolute;left:0;top:0;bottom:0;border-radius:0 4px 4px 0;min-width:2px}
  .spt-zone .tz{font-family:var(--mono);font-size:11px;color:var(--txt);text-align:right}
  .spt-zone .tz small{color:var(--faint)}
  .spt-table{width:100%;border-collapse:collapse;font-family:var(--mono);font-size:11.5px}
  .spt-table th{font-weight:500;color:var(--faint);text-align:right;padding:6px 8px;border-bottom:1px solid var(--line-2);font-size:10.5px;letter-spacing:.04em;text-transform:uppercase}
  .spt-table td{padding:6px 8px;text-align:right;color:var(--txt);border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
  .spt-table th:first-child,.spt-table td:first-child{text-align:left}
  .spt-table td.barre{width:30%;padding-left:0}
  .spt-table td.barre span{display:block;height:8px;border-radius:0 4px 4px 0;background:var(--sommeil);opacity:.55}
  .spt-table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:3px;background:var(--bg-2)}
  .spt-comparer{margin-top:14px;font-family:var(--mono);font-size:11px;color:var(--faint)}
  .spt-comparer summary{cursor:pointer;color:var(--muted)}
  .spt-comparer .spt-table-wrap{margin-top:8px}
  .spt-retour{background:none;border:1px solid var(--line);border-radius:3px;color:var(--muted);font-family:var(--mono);font-size:12px;padding:6px 11px;cursor:pointer;margin-bottom:12px}
  .spt-retour:hover{border-color:var(--line-2);color:var(--txt)}
  .spt-colonnes{display:flex;align-items:flex-end;gap:2px;height:110px;margin-top:6px}
  .spt-colonnes span{flex:1;background:${COUL.vitesse};border-radius:4px 4px 0 0;min-height:2px;max-width:24px}
  .spt-colonnes span:hover{filter:brightness(1.25)}
  .spt-onglets{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:14px;overflow-x:auto}
  .spt-onglets button{background:none;border:none;border-bottom:2px solid transparent;color:var(--muted);font-family:var(--display);font-weight:600;font-size:13px;padding:8px 12px;cursor:pointer;white-space:nowrap}
  .spt-onglets button.actif{color:var(--txt);border-bottom-color:var(--sport)}
  .spt-onglets button:focus-visible{outline:2px solid color-mix(in srgb,var(--sport) 50%,transparent);outline-offset:-2px}
  .spt-filtres{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:14px}
  .spt-montre-etat{margin-left:auto}
  .spt-sous{margin:10px 0 0 14px;padding-left:12px;border-left:2px solid var(--line-2)}
  .spt-sous-titre{font-family:var(--mono);font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--faint);margin:8px 0 4px;display:flex;align-items:center;gap:8px}
  .spt-sous-ligne{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 0;border-top:1px dashed var(--line)}
  .spt-sous-ligne:first-of-type{border-top:none}
  .spt-sous-ligne .n{font-size:13px;font-weight:500}
  .spt-sous-ligne .meta{font-family:var(--mono);font-size:11px;color:var(--faint)}
  .spt-sous-ligne .actions{margin-left:auto;display:flex;gap:6px}
  .spt-etat-du{color:#e66767}.spt-etat-bientot{color:#c98500}.spt-etat-ok{color:#199e70}
  .spt-mini{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:6px 0}
  .spt-mini .inv-input{width:130px}
  .spt-mini .inv-input.court{width:90px}
  .spt-bt-txt{font:inherit;font-size:12px;padding:4px 10px;border-radius:3px;border:1px solid var(--line-2);background:var(--bg-2);color:var(--txt);cursor:pointer}
  .spt-bt-txt:hover{background:var(--card-hi)}
  .spt-bt-txt.plein{background:var(--sport);border-color:var(--sport);color:#fff}
  .spt-histo{font-family:var(--mono);font-size:11px;color:var(--faint);margin-top:4px}

  .spt-legende{display:flex;flex-wrap:wrap;gap:14px;font-family:var(--mono);font-size:11px;color:var(--muted);margin:2px 0 6px}
  .spt-legende span{display:inline-flex;align-items:center;gap:6px}
  .spt-legende i{display:inline-block;width:14px;height:2px;border-radius:1px}
  .spt-legende i.carre{width:10px;height:10px;border-radius:3px}
  .spt-legende i.rond{width:9px;height:9px;border-radius:50%}
  .spt-etat{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);font-size:11px;padding:3px 9px;border-radius:999px;border:1px solid var(--line-2);color:var(--txt);margin-top:4px}
  .spt-explique{font-size:12px;color:var(--muted);line-height:1.55;margin:6px 0 4px}
  .spt-graphe-simple{position:relative;user-select:none;-webkit-user-select:none}
  .spt-graphe-simple svg{display:block;width:100%;overflow:visible}
  .spt-badge{display:inline-block;font-family:var(--mono);font-size:9.5px;letter-spacing:.04em;color:var(--sur-c);background:var(--inventaire);border-radius:3px;padding:1px 6px;margin-left:6px;vertical-align:2px}
  .spt-mat{background:var(--bg-2);border-bottom:1px solid var(--line);padding:12px 14px}
  .spt-mat:last-child{border-bottom:none}
  .spt-mat .haut{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
  .spt-mat .nom{font-size:13.5px;font-weight:500}
  .spt-mat .meta{font-family:var(--mono);font-size:11px;color:var(--faint)}
  .spt-mat .actions{margin-left:auto;display:flex;gap:6px}
  .spt-jauge{height:8px;border-radius:4px;background:color-mix(in srgb,var(--txt) 7%,transparent);overflow:hidden;margin:8px 0 4px}
  .spt-jauge span{display:block;height:100%;border-radius:4px}
  .spt-form-mat{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
  .spt-form-mat .inv-input{flex:1 1 120px;min-width:90px}
  .spt-form-mat label{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);font-size:11px;color:var(--muted)}
  .spt-materiel-choix{display:flex;align-items:center;gap:8px;font-family:var(--mono);font-size:11px;color:var(--muted);margin:-4px 0 12px}
  .spt-materiel-choix select{background:var(--bg-2);color:var(--txt);border:1px solid var(--line-2);border-radius:3px;padding:5px 8px;font:inherit;font-size:12px}
  .spt-lien{background:none;border:none;color:var(--sommeil);cursor:pointer;font:inherit;text-decoration:underline;padding:0}
  .spt-tuile .spt-lien{font-family:var(--mono);font-size:11px;margin-top:6px;display:inline-block;text-align:left}
  .spt-saisie{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;background:color-mix(in srgb,var(--frigo) 6%,transparent);border:1px dashed color-mix(in srgb,var(--frigo) 45%,transparent);border-radius:3px;padding:12px;margin-bottom:12px}
  .spt-saisie label{display:flex;flex-direction:column;gap:4px;font-family:var(--mono);font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;color:var(--faint)}
  .spt-saisie .inv-input{width:120px}
  .spt-saisie p{flex-basis:100%;font-size:12px;color:var(--muted);line-height:1.5;margin:0}
  .spt-a-saisir{color:var(--inventaire);font-weight:700}
  @media (max-width:680px){ .spt-table td,.spt-table th{white-space:nowrap} .spt-ligne{flex-wrap:wrap} .spt-ligne > div:not(.v){flex:1;min-width:0} .spt-ligne .v{flex-basis:100%;margin-left:40px;text-align:left} .spt-zone{grid-template-columns:92px 1fr 78px} #spt-carte{height:240px} .spt-onglets button{padding:8px 9px} }
  `;
  const style = document.createElement("style");
  style.id = "spt-style";
  style.textContent = css;
  document.head.appendChild(style);

  // ---------- Construction de la carte dans le secteur Santé & Sport ----------
  const corps = document.querySelector('details.secteur[data-secteur="sante"] .secteur-corps');
  if (!corps) return;
  const sourcil = document.createElement("div");
  sourcil.className = "eyebrow";
  sourcil.textContent = "Séances · montre et fichiers .fit, .gpx, .tcx";
  const carteEl = document.createElement("article");
  carteEl.className = "card reveal";
  carteEl.id = "spt-card";
  carteEl.innerHTML = `
    <div class="card-head">
      <div class="tag" style="background:color-mix(in srgb,var(--sport) 15%,transparent);color:var(--sport)">⌁</div>
      <h3>Mes séances</h3>
      <span class="sub" id="spt-sub">…</span>
    </div>
    <div class="spt-onglets" id="spt-onglets" role="tablist" aria-label="Vues du module sport">
      <button data-v="seances" class="actif" role="tab">Séances</button>
      <button data-v="tendances" role="tab">Tendances</button>
      <button data-v="records" role="tab">Records</button>
      <button data-v="materiel" role="tab">Matériel</button>
    </div>
    <div class="spt-barre">
      <div class="seg-toggle" id="spt-filtre" role="tablist" aria-label="Filtrer par sport">
        <button data-f="" class="actif">Tout</button>
        <button data-f="course">🏃 Course</button>
        <button data-f="velo">🚴 Vélo</button>
        <button data-f="natation">🏊 Natation</button>
      </div>
      <div class="spt-droite">
        <input type="file" id="spt-fichiers" accept=".fit,.gpx,.tcx,.FIT,.GPX,.TCX" multiple style="display:none" aria-label="Choisir des fichiers .fit, .gpx ou .tcx">
        <button class="inv-add" id="spt-importer" style="background:var(--sport)">＋ Importer .fit, .gpx, .tcx</button>
        <button class="inv-add" id="spt-btn-reglages" style="background:var(--card-hi);color:var(--txt);border:1px solid var(--line-2)">⚙ Réglages</button>
      </div>
    </div>
    <div class="spt-reglages" id="spt-reglages">
      <label>FC max (bpm)<input class="inv-input" id="spt-fcmax" type="number" min="100" max="240" step="1"></label>
      <label>FC repos (bpm)<input class="inv-input" id="spt-fcrepos" type="number" min="25" max="120" step="1"></label>
      <label class="spt-coche"><span>Repos auto</span><span><input type="checkbox" id="spt-fcrepos-auto"> suit les nuits</span></label>
      <label>FTP vélo (W)<input class="inv-input" id="spt-ftp" type="number" min="30" max="600" step="1"></label>
      <button class="inv-add" id="spt-reg-save" style="background:var(--sport)">Enregistrer</button>
      <p>Ces valeurs servent aux zones cardio (méthode de Karvonen si la FC de repos est renseignée), aux zones de puissance, à l'IF et au TSS. Elles s'appliquent aussitôt à toutes les séances, anciennes comprises. « Repos auto » : la FC de repos est recalculée après chaque synchro de la montre (médiane, sur les 14 dernières nuits, de la FC la plus basse de chaque nuit).</p>
    </div>
    <div id="spt-vue-seances">
      <div id="spt-liste"></div>
      <div id="spt-detail" style="display:none"></div>
    </div>
    <div id="spt-vue-tendances" style="display:none"></div>
    <div id="spt-vue-records" style="display:none"></div>
    <div id="spt-vue-materiel" style="display:none"></div>
    <div class="doc-msg" id="spt-msg"></div>`;
  // Placée avant la partie Nutrition si on la trouve, sinon à la fin du secteur.
  const reperes = Array.from(corps.querySelectorAll(":scope > .eyebrow"));
  const nutrition = reperes.find((e) => /nutrition/i.test(e.textContent));
  if (nutrition) {
    corps.insertBefore(sourcil, nutrition);
    corps.insertBefore(carteEl, nutrition);
  } else {
    corps.appendChild(sourcil);
    corps.appendChild(carteEl);
  }

  const $ = (id) => document.getElementById(id);
  const etat = { filtre: "", seances: [], detail: null, axe: "km", vue: "seances", fenetre: 180,
                 volumeMetrique: "km", recordsData: null, recordsSport: null };
  let carte = null, traceCouche = null, marqueur = null, leafletPret = null;

  // ---------- Formatage ----------
  function message(t, type) { const z = $("spt-msg"); z.textContent = t || ""; z.className = "doc-msg" + (type ? " " + type : ""); }
  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function nb(v, dec) { return v == null ? "—" : Number(v).toLocaleString("fr-FR", { minimumFractionDigits: dec || 0, maximumFractionDigits: dec || 0 }); }
  function duree(s) {
    if (s == null) return "—";
    s = Math.round(s);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return h > 0 ? h + "h" + String(m).padStart(2, "0") + "'" + String(x).padStart(2, "0") : m + "'" + String(x).padStart(2, "0") + '"';
  }
  function mmss(s) { if (s == null || !isFinite(s)) return "—"; s = Math.round(s); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); }
  function allure(vms) { return vms && vms > 0.3 ? mmss(1000 / vms) : "—"; }          // min/km
  function kmh(vms) { return vms == null ? "—" : nb(vms * 3.6, 1); }
  function km(m) { return m == null ? "—" : nb(m / 1000, 2); }
  function dateLongue(iso) {
    if (!iso) return "date inconnue";
    const d = new Date(iso);
    const s = d.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    return s.charAt(0).toUpperCase() + s.slice(1) + " · " + d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  function dateCourte(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short" }) + " · " +
      d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  }

  // ---------- Liste ----------
  async function chargerListe() {
    let d;
    try {
      const r = await fetch("/api/sport/seances" + (etat.filtre ? "?sport=" + etat.filtre : ""));
      if (!r.ok) throw new Error();
      d = await r.json();
    } catch (e) { message("Impossible de charger les séances.", "err"); return; }
    etat.seances = d.seances;
    const total = Object.values(d.compte || {}).reduce((a, v) => a + v, 0);
    $("spt-sub").textContent = total + (total > 1 ? " séances" : " séance");
    const zone = $("spt-liste");
    zone.innerHTML = "";
    if (!d.seances.length) {
      zone.appendChild(el("div", "empty", etat.filtre
        ? "Aucune séance de ce sport. Importe un fichier .fit, .gpx ou .tcx avec le bouton ci-dessus."
        : "Aucune séance pour l'instant. Les séances de la montre arrivent seules ; pour le détail seconde par seconde, importe aussi le fichier de la séance (.fit, .gpx ou .tcx)."));
      return;
    }
    const liste = el("div", "list");
    d.seances.forEach((s) => {
      // Séance de la montre sans fichier .fit : résumé seulement (pas de détail seconde par seconde).
      if (s.source === "montre") {
        const p = el("div", "spt-ligne spt-montre");
        p.appendChild(el("span", "ic", ICONES[s.sport] || "⏱"));
        const mil = el("div");
        const t = el("div", "t", s.sport_libelle + " ");
        t.appendChild(el("span", "spt-badge", "⌚ Montre"));
        mil.appendChild(t);
        mil.appendChild(el("div", "m", dateCourte(s.debut) + " · sans fichier .fit"));
        p.appendChild(mil);
        const v = el("div", "v");
        const l1 = el("div");
        if (s.distance_m) { l1.appendChild(el("b", null, km(s.distance_m) + " km")); l1.appendChild(document.createTextNode(" · ")); }
        l1.appendChild(document.createTextNode(duree(s.duree_mouvement_s)));
        v.appendChild(l1);
        const l2 = [];
        if (s.kcal) l2.push(nb(s.kcal) + " kcal");
        if (s.fc_moy) l2.push(s.fc_moy + " bpm");
        v.appendChild(el("div", null, l2.join(" · ")));
        p.appendChild(v);
        p.title = "Séance de la montre. Importe son fichier .fit pour avoir les courbes, la carte et les zones.";
        liste.appendChild(p);
        return;
      }
      const b = el("button", "spt-ligne");
      b.type = "button";
      b.appendChild(el("span", "ic", ICONES[s.sport] || "⏱"));
      const mil = el("div");
      mil.appendChild(el("div", "t", s.sport_libelle + (s.sous_sport ? " · " + s.sous_sport : "")));
      mil.appendChild(el("div", "m", dateCourte(s.debut) + (s.appareil ? " · " + s.appareil : "")));
      b.appendChild(mil);
      const v = el("div", "v");
      const l1 = el("div");
      const aSaisir = s.sport === "natation" && s.distance_m == null;
      l1.appendChild(aSaisir ? el("span", "spt-a-saisir", "distance à saisir") : el("b", null, km(s.distance_m) + " km"));
      l1.appendChild(document.createTextNode(" · " + duree(s.duree_mouvement_s)));
      v.appendChild(l1);
      let l2 = "";
      if (s.sport === "course") l2 = allure(s.vitesse_moy) + " /km";
      else if (s.sport === "natation") l2 = s.allure_100m_s ? mmss(s.allure_100m_s) + " /100 m" : "";
      else l2 = kmh(s.vitesse_moy) + " km/h";
      const plus = [];
      if (s.puissance_moy) plus.push(s.puissance_moy + " W");
      if (s.fc_moy) plus.push(s.fc_moy + " bpm");
      if (s.kcal) plus.push(nb(s.kcal) + " kcal");
      const ressenti = window.Ressenti && window.Ressenti.texte(s);       // lot 60
      if (ressenti) plus.push(ressenti);
      l2 = [l2].concat(plus).filter((x) => x).join(" · ");
      v.appendChild(el("div", null, l2));
      b.appendChild(v);
      b.addEventListener("click", () => ouvrirDetail(s.id));
      liste.appendChild(b);
    });
    zone.appendChild(liste);
  }

  // ---------- Import ----------
  async function importer(fichiers) {
    if (!fichiers || !fichiers.length) return;
    const btn = $("spt-importer"); btn.disabled = true;
    btn.textContent = "Analyse de " + fichiers.length + " fichier" + (fichiers.length > 1 ? "s" : "") + "…";
    try {
      const fd = new FormData();
      [...fichiers].forEach((f) => fd.append("files", f));
      const r = await fetch("/api/sport/fit", { method: "POST", body: fd });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      const ok = d.resultats.filter((x) => x.statut === "ajoutee");
      const dbl = d.resultats.filter((x) => x.statut === "doublon");
      const err = d.resultats.filter((x) => x.statut === "erreur");
      let t = ok.length + " séance" + (ok.length > 1 ? "s" : "") + " importée" + (ok.length > 1 ? "s" : "");
      if (dbl.length) t += " · " + dbl.length + " déjà présente" + (dbl.length > 1 ? "s" : "");
      if (err.length) t += " · erreur : " + err.map((x) => x.fichier + " (" + x.message + ")").join(", ");
      const recs = [].concat(...ok.map((x) => x.records || []));
      if (recs.length) t += " · 🏆 Nouveau record : " + recs.join(" ; ");
      message(t, err.length && !ok.length ? "err" : "ok");
      await chargerListe();
      if (ok.length === 1) ouvrirDetail(ok[0].id);
    } catch (e) { message("Échec de l'import." + (e.message ? " " + e.message : ""), "err"); }
    finally {
      btn.disabled = false; btn.textContent = "＋ Importer .fit, .gpx, .tcx"; $("spt-fichiers").value = "";
    }
  }

  // ---------- Réglages ----------
  async function chargerReglages() {
    try {
      const p = await (await fetch("/api/sport/parametres")).json();
      $("spt-fcmax").value = p.fc_max != null ? p.fc_max : "";
      $("spt-fcrepos").value = p.fc_repos != null ? p.fc_repos : "";
      $("spt-ftp").value = p.ftp != null ? p.ftp : "";
      $("spt-fcrepos-auto").checked = !!p.fc_repos_auto;
      $("spt-fcrepos").disabled = !!p.fc_repos_auto;
    } catch (e) { /* silencieux */ }
  }
  async function sauverReglages() {
    const auto = $("spt-fcrepos-auto").checked;
    const corpsReq = { fc_max: $("spt-fcmax").value, ftp: $("spt-ftp").value, fc_repos_auto: auto };
    if (!auto) corpsReq.fc_repos = $("spt-fcrepos").value;
    try {
      const r = await fetch("/api/sport/parametres", {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpsReq),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "");
      message("Réglages enregistrés.", "ok");
      chargerReglages();
      if (etat.detail) ouvrirDetail(etat.detail.id, true);
      if (etat.vue !== "seances") afficherVue(etat.vue);
    } catch (e) { message("Réglages refusés." + (e.message ? " " + e.message : ""), "err"); }
  }

  // ---------- Détail ----------
  async function ouvrirDetail(id, garderPosition) {
    let d;
    try {
      const r = await fetch("/api/sport/seances/" + id);
      if (!r.ok) throw new Error();
      d = await r.json();
    } catch (e) { message("Impossible d'ouvrir la séance.", "err"); return; }
    etat.detail = d;
    $("spt-liste").style.display = "none";
    $("spt-filtre").style.visibility = "hidden";
    const z = $("spt-detail");
    z.style.display = "";
    z.innerHTML = "";
    rendreDetail(z, d);
    if (!garderPosition) carteEl.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  function fermerDetail() {
    etat.detail = null;
    $("spt-detail").style.display = "none";
    $("spt-detail").innerHTML = "";
    $("spt-liste").style.display = "";
    $("spt-filtre").style.visibility = "";
    if (carte) { carte.remove(); carte = null; }
  }

  function tuile(parent, cle, valeur, unite, detail, badge) {
    const t = el("div", "spt-tuile");
    const k = el("div", "k", cle);
    if (badge) k.appendChild(el("span", "spt-badge", badge));
    t.appendChild(k);
    const v = el("div", "val", valeur);
    if (unite) { const s = el("small", null, " " + unite); v.appendChild(s); }
    t.appendChild(v);
    if (detail) t.appendChild(el("div", "d", detail));
    parent.appendChild(t);
  }

  function rendreDetail(z, d) {
    const r = d.resume || {}, c = d.calculs || {};
    const retour = el("button", "spt-retour", "← Toutes les séances");
    retour.type = "button";
    retour.addEventListener("click", fermerDetail);
    z.appendChild(retour);

    const tete = el("div", "spt-tete");
    const gauche = el("div");
    gauche.appendChild(el("div", "titre", (ICONES[d.sport] || "") + " " + d.sport_libelle + (d.sous_sport ? " · " + d.sous_sport : "")));
    gauche.appendChild(el("div", "sous", dateLongue(d.debut) + (d.appareil ? " · " + d.appareil : "")));
    tete.appendChild(gauche);
    const act = el("div", "actions");
    const dl = el("a", "inv-add", "⬇ Fichier");
    dl.href = "/api/sport/seances/" + d.id + "/fichier";
    dl.style.cssText = "background:var(--card-hi);color:var(--txt);border:1px solid var(--line-2);text-decoration:none";
    act.appendChild(dl);
    const sup = el("button", "inv-add", "Supprimer");
    sup.type = "button"; sup.style.background = "#c0455a";
    sup.addEventListener("click", () => supprimer(d.id));
    act.appendChild(sup);
    tete.appendChild(act);
    z.appendChild(tete);

    if (d.materiels && d.materiels.length) {
      const ch = el("div", "spt-materiel-choix");
      ch.appendChild(document.createTextNode(d.sport === "velo" ? "Vélo utilisé :" : "Matériel :"));
      const sel = el("select");
      sel.setAttribute("aria-label", "Matériel utilisé pour cette séance");
      const o0 = el("option", null, "— aucun —"); o0.value = ""; sel.appendChild(o0);
      d.materiels.forEach((m) => { const o = el("option", null, m.nom + (m.actif ? "" : " (retiré)")); o.value = m.id; sel.appendChild(o); });
      sel.value = d.materiel_id != null ? String(d.materiel_id) : "";
      sel.addEventListener("change", async () => {
        try {
          const rr = await fetch("/api/sport/seances/" + d.id, { method: "PATCH", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ materiel_id: sel.value === "" ? null : +sel.value }) });
          if (!rr.ok) throw new Error();
          d.materiel_id = sel.value === "" ? null : +sel.value;
          message("Matériel de la séance mis à jour.", "ok");
        } catch (e) { message("Impossible de changer le matériel.", "err"); }
      });
      ch.appendChild(sel);
      z.appendChild(ch);
    }

    if (d.avertissements && d.avertissements.length) {
      const a = el("div", "spt-avert");
      d.avertissements.forEach((t) => a.appendChild(el("div", null, t)));
      z.appendChild(a);
    }

    if (d.sport === "natation" && r.sans_longueurs) saisieNatation(z, d);

    // Tuiles de résumé, propres à chaque sport.
    const g = el("div", "spt-tuiles");
    if (d.sport === "natation" && r.sans_longueurs) {
      if (r.distance_m != null) tuile(g, "Distance", nb(r.distance_m), "m");
      else tuile(g, "Distance", "à saisir", null, "voir ci-dessus");
      tuile(g, "Durée", duree(r.duree_mouvement_s), null, "pauses comprises");
      tuile(g, "Allure", mmss(r.allure_100m_s), "/100 m", r.allure_100m_s ? "pauses comprises" : null);
      tuile(g, "Longueurs", r.nb_longueurs != null ? nb(r.nb_longueurs) : "—", null, "bassin " + nb(r.longueur_bassin_m) + " m");
    } else if (d.sport === "natation") {
      tuile(g, "Distance", km(r.distance_m), "km");
      tuile(g, "Temps de nage", duree(r.duree_mouvement_s), null, r.duree_repos_s ? "repos " + duree(r.duree_repos_s) : null);
      tuile(g, "Allure", mmss(r.allure_100m_s), "/100 m");
      tuile(g, "Longueurs", nb(r.nb_longueurs), null, r.longueur_bassin_m ? "bassin " + nb(r.longueur_bassin_m) + " m" : null);
      if (r.swolf_moy != null) tuile(g, "SWOLF moyen", nb(r.swolf_moy, 1), null, "temps + coups / longueur");
      if (r.coups_par_longueur != null) tuile(g, "Coups / longueur", nb(r.coups_par_longueur, 1));
    } else {
      tuile(g, "Distance", km(r.distance_m), "km");
      tuile(g, "Temps en mouvement", duree(r.duree_mouvement_s), null,
        r.duree_totale_s ? "total " + duree(r.duree_totale_s) : null);
      if (d.sport === "course") {
        tuile(g, "Allure moyenne", allure(r.vitesse_moy), "/km", "max " + allure(r.vitesse_max) + " /km");
        const mk = (r.meilleurs_temps || []).find((x) => x.distance_m === 1000);
        if (mk) tuile(g, "Meilleur km", mmss(mk.temps_s), "/km");
      } else {
        tuile(g, "Vitesse moyenne", kmh(r.vitesse_moy), "km/h", "max " + kmh(r.vitesse_max) + " km/h");
      }
      if (r.d_plus != null) tuile(g, "Dénivelé", "+" + nb(r.d_plus), "m", "−" + nb(r.d_moins) + " m");
      if (r.puissance_moy != null) {
        tuile(g, "Puissance moyenne", nb(r.puissance_moy), "W", "en pédalant " + nb(r.puissance_moy_pedalage) + " W");
        tuile(g, "Puissance normalisée", nb(r.puissance_np), "W", r.vi ? "variabilité " + nb(r.vi, 2) : null);
        tuile(g, "Travail", nb(r.travail_kj), "kJ", r.kcal_calculees ? "≈ " + nb(r.kcal_calculees) + " kcal dépensées" : null);
      }
      if (c.if != null) tuile(g, "IF · TSS", nb(c.if, 2), null, "TSS " + nb(c.tss));
      if (r.cadence_moy != null) tuile(g, "Cadence", nb(r.cadence_moy), d.sport === "course" ? "pas/min" : "tr/min");
      if (r.temperature_moy != null) tuile(g, "Température", nb(r.temperature_moy, 1), "°C");
    }
    if (r.fc_moy != null) tuile(g, "FC moyenne", nb(r.fc_moy), "bpm", "max " + nb(r.fc_max) + " bpm");
    if (c.trimp != null) tuile(g, "Charge (TRIMP)", nb(c.trimp), null, "minutes × zone cardio");
    if (c.decouplage_pct != null) tuile(g, "Dérive cardiaque", nb(c.decouplage_pct, 1), "%",
      c.decouplage_pct < 5 ? "< 5 % : endurance solide" : "≥ 5 % : fatigue / chaleur");
    if (r.kcal_calculees == null && d.kcal != null) {
      tuile(g, "Calories", nb(d.kcal), "kcal", "montre");
    } else if (r.kcal_calculees == null && r.appareil_dit && r.appareil_dit.kcal) {
      tuile(g, "Calories", nb(r.appareil_dit.kcal), "kcal", "estimation de l'appareil");
    }
    z.appendChild(g);

    // Carte du tracé.
    if (d.trace && d.trace.length > 1) {
      z.appendChild(el("div", "spt-titre-bloc", "Tracé"));
      const mapDiv = el("div"); mapDiv.id = "spt-carte";
      z.appendChild(mapDiv);
      afficherCarte(d.trace);
    }

    // Courbes.
    if (d.courbes && d.courbes.tm && d.courbes.tm.length > 2) {
      const tb = el("div", "spt-titre-bloc", "Courbes");
      const bascule = el("div", "seg-toggle");
      [["km", "Distance"], ["tm", "Temps"]].forEach(([k, lib]) => {
        const b = el("button", k === etat.axe ? "actif" : "", lib);
        b.type = "button";
        b.addEventListener("click", () => {
          etat.axe = k;
          bascule.querySelectorAll("button").forEach((x) => x.classList.toggle("actif", x === b));
          dessinerGraphes(zoneG, d);
        });
        bascule.appendChild(b);
      });
      tb.appendChild(bascule);
      z.appendChild(tb);
      const zoneG = el("div", "spt-graphes");
      z.appendChild(zoneG);
      dessinerGraphes(zoneG, d);
    }

    // Zones.
    if (c.zones_fc) zones(z, "Zones cardio" + (c.zones_fc.methode === "karvonen" ? " · Karvonen" : " · % FC max"),
      c.zones_fc, COUL.fc, "bpm");
    if (c.zones_puissance) zones(z, "Zones de puissance · FTP " + nb(d.parametres.ftp) + " W", c.zones_puissance, COUL.puissance, "W");

    // Splits.
    if (d.splits && d.splits.length) splitsTable(z, d);

    // Meilleurs efforts.
    meilleurs(z, d);

    // Natation : longueurs.
    if (d.longueurs && d.longueurs.length) longueursBloc(z, d);

    // Comparaison avec l'appareil.
    comparaison(z, d);
  }

  // ---------- Natation sans longueurs : saisie de la distance ----------
  function saisieNatation(z, d) {
    const r = d.resume || {}, s = r.saisie || {};
    const f = el("div", "spt-saisie");
    const champ = (lib, id, val, ph, min, max, pas) => {
      const l = el("label", null, lib);
      const i = el("input", "inv-input"); i.type = "number"; i.id = id; i.min = min; i.max = max; i.step = pas;
      i.inputMode = "numeric"; i.placeholder = ph; i.value = val != null ? val : "";
      l.appendChild(i); f.appendChild(l); return i;
    };
    const iDist = champ("Distance nagée (m)", "spt-nat-dist", s.distance_m, "ex. 1000", 25, 20000, r.longueur_bassin_m || 25);
    const iBas = champ("Bassin (m)", "spt-nat-bassin", s.longueur_bassin_m, nb(r.longueur_bassin_fichier || 25), 10, 100, 1);
    const b = el("button", "inv-add", "Enregistrer"); b.type = "button"; b.style.background = "var(--sport)";
    f.appendChild(b);
    f.appendChild(el("p", null, "Le fichier ne contient ni longueurs ni distance (aucun capteur de natation) : " +
      "la durée, la fréquence cardiaque et les calories viennent du fichier et de la montre. " +
      "L'allure est calculée sur la durée totale, pauses comprises. Bassin vide = " +
      nb(r.longueur_bassin_fichier || 25) + " m" + (r.source_bassin === "defaut" ? " (valeur par défaut)." : " (lu dans le fichier).")));
    const envoyer = async () => {
      b.disabled = true;
      try {
        const rr = await fetch("/api/sport/seances/" + d.id, { method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ distance_m: iDist.value.trim() || null, longueur_bassin_m: iBas.value.trim() || null }) });
        const dd = await rr.json();
        if (!rr.ok) throw new Error(dd.detail || "");
        message(dd.distance_m ? "Distance enregistrée : " + nb(dd.distance_m) + " m · " + mmss(dd.allure_100m_s) + " /100 m." : "Distance effacée.", "ok");
        await ouvrirDetail(d.id, true);
        chargerListe();
      } catch (e) { message("Saisie refusée." + (e.message ? " " + e.message : ""), "err"); b.disabled = false; }
    };
    b.addEventListener("click", envoyer);
    [iDist, iBas].forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") envoyer(); }));
    z.appendChild(f);
  }

  // ---------- Carte Leaflet ----------
  function chargerLeaflet() {
    if (window.L) return Promise.resolve();
    if (leafletPret) return leafletPret;
    leafletPret = new Promise((ok, ko) => {
      if (!document.querySelector('link[href="/vendor/leaflet/leaflet.min.css"]')) {
        const l = document.createElement("link"); l.rel = "stylesheet"; l.href = "/vendor/leaflet/leaflet.min.css";
        document.head.appendChild(l);
      }
      const s = document.createElement("script"); s.src = "/vendor/leaflet/leaflet.min.js";
      s.onload = ok; s.onerror = () => { leafletPret = null; ko(new Error("leaflet")); };
      document.head.appendChild(s);
    });
    return leafletPret;
  }
  async function afficherCarte(trace) {
    try { await chargerLeaflet(); } catch (e) { $("spt-carte").textContent = "Carte indisponible."; return; }
    if (carte) { carte.remove(); carte = null; }
    carte = L.map("spt-carte", { scrollWheelZoom: false });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "© OpenStreetMap", referrerPolicy: "strict-origin-when-cross-origin",
    }).addTo(carte);
    traceCouche = L.polyline(trace, { color: COUL.trace, weight: 3, opacity: .95, lineJoin: "round" }).addTo(carte);
    const pt = (ll, coul) => L.circleMarker(ll, { radius: 6, color: "#FFFFFF", weight: 2, fillColor: coul, fillOpacity: 1 }).addTo(carte);
    pt(trace[0], "#7BD88F").bindTooltip("Départ");
    pt(trace[trace.length - 1], "#FF8A8A").bindTooltip("Arrivée");
    marqueur = L.circleMarker(trace[0], { radius: 7, color: "#FFFFFF", weight: 2, fillColor: "#1F2933", fillOpacity: 1 });
    carte.fitBounds(traceCouche.getBounds(), { padding: [20, 20] });
    setTimeout(() => carte && carte.invalidateSize(), 60);
  }
  function placerMarqueur(lat, lon) {
    if (!carte || !marqueur || lat == null || lon == null) return;
    marqueur.setLatLng([lat, lon]);
    if (!carte.hasLayer(marqueur)) marqueur.addTo(carte);
  }
  function retirerMarqueur() { if (carte && marqueur && carte.hasLayer(marqueur)) carte.removeLayer(marqueur); }

  // ---------- Courbes (petits multiples, un seul curseur) ----------
  const SVGNS = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs) { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; }

  function ticksPropres(min, max, n) {
    if (min === max) { min -= 1; max += 1; }
    const brut = (max - min) / n;
    const p = Math.pow(10, Math.floor(Math.log10(brut)));
    const pas = [1, 2, 2.5, 5, 10].map((m) => m * p).find((x) => x >= brut) || 10 * p;
    const t = [];
    for (let v = Math.ceil(min / pas) * pas; v <= max + 1e-9; v += pas) t.push(+v.toFixed(6));
    return t;
  }

  function definitionPanneaux(d) {
    const cb = d.courbes, P = [];
    if (d.sport === "course") {
      const allures = cb.vit.map((v) => (v && v > 1.1 ? 1000 / v : null));   // > 15:00 /km = arrêt
      P.push({ cle: "allure", nom: "Allure (min/km)", vals: allures, coul: COUL.vitesse, inverse: true,
        fmt: (v) => mmss(v), fmtTick: (v) => mmss(v) });
    } else {
      P.push({ cle: "vitesse", nom: "Vitesse (km/h)", vals: cb.vit.map((v) => (v == null ? null : v * 3.6)), coul: COUL.vitesse,
        fmt: (v) => nb(v, 1) + " km/h", fmtTick: (v) => nb(v) });
    }
    if (cb.pw) P.push({ cle: "pw", nom: "Puissance (W, lissée 5 s)", vals: cb.pw, coul: COUL.puissance, zero: true,
      fmt: (v) => nb(v) + " W", fmtTick: (v) => nb(v) });
    if (cb.fc && cb.fc.some((v) => v != null)) P.push({ cle: "fc", nom: "Fréquence cardiaque (bpm)", vals: cb.fc, coul: COUL.fc,
      fmt: (v) => nb(v) + " bpm", fmtTick: (v) => nb(v) });
    if (cb.alt) P.push({ cle: "alt", nom: "Altitude (m)", vals: cb.alt, coul: COUL.altitude, aire: true,
      fmt: (v) => nb(v) + " m", fmtTick: (v) => nb(v) });
    if (cb.cad) P.push({ cle: "cad", nom: d.sport === "course" ? "Cadence (pas/min)" : "Cadence (tr/min)",
      vals: cb.cad.map((v) => (v ? v : null)), coul: COUL.cadence,
      fmt: (v) => nb(v), fmtTick: (v) => nb(v) });
    return P;
  }

  function dessinerGraphes(zone, d) {
    zone.innerHTML = "";
    const cb = d.courbes;
    const X = etat.axe === "km" ? cb.km : cb.tm;
    const fmtX = etat.axe === "km" ? (v) => nb(v, v < 10 ? 1 : 0) + " km" : (v) => duree(v);
    const largeur = Math.max(280, zone.clientWidth || 600);
    const H = 104, mg = 48, md = 10, hautBas = 22;
    const xmin = X[0], xmax = X[X.length - 1] || 1;
    const sx = (v) => mg + (v - xmin) / (xmax - xmin || 1) * (largeur - mg - md);
    const panneaux = definitionPanneaux(d);
    const curseurs = [];

    panneaux.forEach((p, k) => {
      const dernier = k === panneaux.length - 1;
      const h = H + (dernier ? hautBas : 0);
      const div = el("div", "spt-panneau");
      const nom = el("div", "nom"); const cle = el("i"); cle.style.background = p.coul;
      nom.appendChild(cle); nom.appendChild(document.createTextNode(p.nom));
      div.appendChild(nom);
      const svg = svgEl("svg", { viewBox: "0 0 " + largeur + " " + h, height: h, role: "img", "aria-label": p.nom });
      const valides = p.vals.filter((v) => v != null);
      if (!valides.length) return;
      // Échelle robuste : percentiles 1–99 pour ne pas écraser la courbe à cause d'un pic.
      const tri = valides.slice().sort((a, b) => a - b);
      let ymin = tri[Math.floor(tri.length * 0.01)], ymax = tri[Math.ceil(tri.length * 0.99) - 1];
      if (p.zero) ymin = 0;
      const marge = (ymax - ymin) * 0.08 || 1;
      ymin = p.zero ? 0 : ymin - marge; ymax = ymax + marge;
      const haut = 18, bas = H - 6;
      const sy = (v) => {
        const f = (Math.min(Math.max(v, ymin), ymax) - ymin) / (ymax - ymin);
        return p.inverse ? haut + f * (bas - haut) : bas - f * (bas - haut);
      };
      // Grille et graduations Y (3 niveaux)
      const g = svgEl("g", { class: "spt-grille" }), ga = svgEl("g", { class: "spt-axe" });
      ticksPropres(ymin, ymax, 3).forEach((t) => {
        const y = sy(t);
        if (y < haut - 1 || y > bas + 1) return;
        g.appendChild(svgEl("line", { x1: mg, x2: largeur - md, y1: y, y2: y }));
        const tx = svgEl("text", { x: mg - 6, y: y + 3, "text-anchor": "end" });
        tx.textContent = p.fmtTick(t);
        ga.appendChild(tx);
      });
      svg.appendChild(g);
      // Tracé : segments interrompus aux trous (null)
      let dPath = "", dAire = "", ouvert = false, debutX = 0;
      for (let i = 0; i < X.length; i++) {
        const v = p.vals[i];
        if (v == null) {
          if (ouvert && p.aire) dAire += "L" + sx(X[i - 1]).toFixed(1) + "," + bas + "L" + debutX.toFixed(1) + "," + bas + "Z";
          ouvert = false; continue;
        }
        const x = sx(X[i]).toFixed(1), y = sy(v).toFixed(1);
        if (!ouvert) { dPath += "M" + x + "," + y; if (p.aire) { dAire += "M" + x + "," + bas + "L" + x + "," + y; debutX = +x; } ouvert = true; }
        else { dPath += "L" + x + "," + y; if (p.aire) dAire += "L" + x + "," + y; }
      }
      if (ouvert && p.aire) dAire += "L" + sx(X[X.length - 1]).toFixed(1) + "," + bas + "L" + debutX.toFixed(1) + "," + bas + "Z";
      if (p.aire && dAire) svg.appendChild(svgEl("path", { d: dAire, fill: p.coul, "fill-opacity": .12, stroke: "none" }));
      svg.appendChild(svgEl("path", { d: dPath, fill: "none", stroke: p.coul, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
      // Axe X (dernier panneau seulement)
      if (dernier) {
        ticksPropres(xmin, xmax, Math.max(3, Math.floor(largeur / 110))).forEach((t) => {
          const x = sx(t);
          if (x < mg - 1 || x > largeur - md + 1) return;
          const tx = svgEl("text", { x: x, y: H + 14, "text-anchor": "middle" });
          tx.textContent = fmtX(t);
          ga.appendChild(tx);
        });
      }
      svg.appendChild(ga);
      // Curseur
      const ligne = svgEl("line", { y1: haut - 4, y2: bas, stroke: "var(--muted)", "stroke-width": 1, visibility: "hidden" });
      const point = svgEl("circle", { r: 4, fill: p.coul, stroke: "var(--card)", "stroke-width": 2, visibility: "hidden" });
      svg.appendChild(ligne); svg.appendChild(point);
      curseurs.push({ p, ligne, point, sy });
      div.appendChild(svg);
      zone.appendChild(div);
    });

    // Couche de survol commune : le curseur trouve le X le plus proche.
    const info = el("div", "spt-info");
    zone.appendChild(info);
    zone.tabIndex = 0;
    zone.setAttribute("aria-label", "Courbes de la séance : survole ou utilise les flèches pour lire les valeurs");
    let indexCourant = null;
    function trouverIndex(xpx) {
      const v = xmin + (xpx - mg) / (largeur - mg - md) * (xmax - xmin);
      let lo = 0, hi = X.length - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (X[m] < v) lo = m + 1; else hi = m; }
      if (lo > 0 && Math.abs(X[lo - 1] - v) < Math.abs(X[lo] - v)) lo--;
      return lo;
    }
    function montrer(i) {
      indexCourant = i;
      const x = sx(X[i]);
      info.innerHTML = "";
      info.appendChild(el("div", "x", fmtX(X[i]) + (etat.axe === "km" ? " · " + duree(cb.tm[i]) : " · " + nb(cb.km[i], 2) + " km")));
      curseurs.forEach((c) => {
        const v = c.p.vals[i];
        c.ligne.setAttribute("x1", x); c.ligne.setAttribute("x2", x); c.ligne.setAttribute("visibility", "visible");
        if (v != null) { c.point.setAttribute("cx", x); c.point.setAttribute("cy", c.sy(v)); c.point.setAttribute("visibility", "visible"); }
        else c.point.setAttribute("visibility", "hidden");
        const lg = el("div", "ligne"); const k = el("i"); k.style.background = c.p.coul;
        lg.appendChild(k); lg.appendChild(document.createTextNode(c.p.nom.replace(/ \(.*\)$/, "")));
        lg.appendChild(el("b", null, v != null ? c.p.fmt(v) : "—"));
        info.appendChild(lg);
      });
      info.style.display = "block";
      const lw = info.offsetWidth || 170;
      let left = x + 14; if (left + lw > largeur) left = x - lw - 14;
      info.style.left = Math.max(0, left) + "px";
      info.style.top = "22px";
      placerMarqueur(cb.lat[i], cb.lon[i]);
    }
    function cacher() {
      indexCourant = null;
      info.style.display = "none";
      curseurs.forEach((c) => { c.ligne.setAttribute("visibility", "hidden"); c.point.setAttribute("visibility", "hidden"); });
      retirerMarqueur();
    }
    zone.addEventListener("pointermove", (e) => {
      const r = zone.getBoundingClientRect();
      const xpx = (e.clientX - r.left) * (largeur / r.width);
      if (xpx < mg || xpx > largeur - md) { cacher(); return; }
      montrer(trouverIndex(xpx));
    });
    zone.addEventListener("pointerleave", cacher);
    zone.addEventListener("blur", cacher);
    zone.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault();
      const pas = Math.max(1, Math.round(X.length / 100));
      let i = indexCourant == null ? 0 : indexCourant + (e.key === "ArrowRight" ? pas : -pas);
      montrer(Math.max(0, Math.min(X.length - 1, i)));
    });
  }

  // ---------- Zones (barres horizontales, une teinte, du clair au soutenu) ----------
  function zones(z, titre, zn, coul, unite) {
    z.appendChild(el("div", "spt-titre-bloc", titre));
    const total = zn.temps_s.reduce((a, v) => a + v, 0) || 1;
    const max = Math.max.apply(null, zn.temps_s.concat([1]));
    const bloc = el("div", "spt-zones");
    const nbz = zn.temps_s.length;
    zn.temps_s.forEach((t, i) => {
      const lg = el("div", "spt-zone");
      const nz = el("div", "nz", zn.noms[i]);
      let borne;
      if (zn.bornes.length === nbz) {             // FC : limite haute de chaque zone
        borne = i === 0 ? "< " + zn.bornes[0] + " " + unite : zn.bornes[i - 1] + "–" + zn.bornes[i] + " " + unite;
      } else {                                      // puissance : 6 limites pour 7 zones
        borne = i === 0 ? "< " + zn.bornes[0] + " " + unite
          : i === nbz - 1 ? "> " + zn.bornes[i - 1] + " " + unite
          : zn.bornes[i - 1] + "–" + zn.bornes[i] + " " + unite;
      }
      nz.appendChild(el("small", null, borne));
      lg.appendChild(nz);
      const piste = el("div", "piste");
      const barre = el("span");
      barre.style.width = (t / max * 100) + "%";
      barre.style.background = coul;
      barre.style.opacity = (0.35 + 0.65 * (i / (nbz - 1 || 1))).toFixed(2);
      barre.title = zn.noms[i] + " : " + duree(t) + " (" + Math.round(t / total * 100) + " %)";
      piste.appendChild(barre);
      lg.appendChild(piste);
      const tz = el("div", "tz", duree(t));
      tz.appendChild(el("small", null, " · " + Math.round(t / total * 100) + " %"));
      lg.appendChild(tz);
      bloc.appendChild(lg);
    });
    z.appendChild(bloc);
  }

  // ---------- Splits par km ----------
  function splitsTable(z, d) {
    z.appendChild(el("div", "spt-titre-bloc", "Découpage par kilomètre"));
    const course = d.sport === "course";
    const aPw = d.splits.some((s) => s.puissance_moy != null);
    const aDp = d.splits.some((s) => s.d_plus != null);
    const wrap = el("div", "spt-table-wrap");
    const t = el("table", "spt-table");
    const th = el("tr");
    ["Km", course ? "Allure" : "Vitesse", "", "Temps", "FC moy"].concat(aPw ? ["Puiss."] : []).concat(aDp ? ["D+ / D−"] : [])
      .forEach((h) => th.appendChild(el("th", null, h)));
    const thead = el("thead"); thead.appendChild(th); t.appendChild(thead);
    const vmax = Math.max.apply(null, d.splits.map((s) => s.vitesse || 0).concat([0.1]));
    const tb = el("tbody");
    d.splits.forEach((s) => {
      const tr = el("tr");
      tr.appendChild(el("td", null, s.distance_m < 990 ? s.km + " (" + s.distance_m + " m)" : String(s.km)));
      tr.appendChild(el("td", null, course ? allure(s.vitesse) + " /km" : kmh(s.vitesse) + " km/h"));
      const tdB = el("td", "barre"); const b = el("span"); b.style.width = ((s.vitesse || 0) / vmax * 100) + "%"; tdB.appendChild(b);
      tr.appendChild(tdB);
      tr.appendChild(el("td", null, duree(s.temps_s)));
      tr.appendChild(el("td", null, s.fc_moy != null ? s.fc_moy + " bpm" : "—"));
      if (aPw) tr.appendChild(el("td", null, s.puissance_moy != null ? s.puissance_moy + " W" : "—"));
      if (aDp) tr.appendChild(el("td", null, s.d_plus != null ? "+" + s.d_plus + " / −" + s.d_moins : "—"));
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); z.appendChild(wrap);
  }

  // ---------- Meilleurs efforts ----------
  function meilleurs(z, d) {
    const r = d.resume || {};
    const pw = r.meilleurs_puissance || [], tp = r.meilleurs_temps || [];
    if (!pw.length && !tp.length) return;
    z.appendChild(el("div", "spt-titre-bloc", "Meilleurs efforts de la séance"));
    const g = el("div", "spt-tuiles");
    const libD = (s) => s < 60 ? s + " s" : s < 3600 ? (s / 60) + " min" : (s / 3600) + " h";
    const rec = d.records || { temps: [], puissance: [] };
    pw.forEach((x) => tuile(g, "Puissance " + libD(x.duree_s), nb(x.watts), "W",
      d.parametres && d.parametres.ftp ? Math.round(x.watts / d.parametres.ftp * 100) + " % FTP" : null,
      rec.puissance.indexOf(x.duree_s) >= 0 ? "RECORD" : null));
    const libDist = { 400: "400 m", 1000: "1 km", 5000: "5 km", 10000: "10 km", 21097.5: "Semi", 42195: "Marathon" };
    tp.forEach((x) => tuile(g, libDist[x.distance_m] || (x.distance_m + " m"), duree(x.temps_s), null,
      allure(x.distance_m / x.temps_s) + " /km", rec.temps.indexOf(x.distance_m) >= 0 ? "RECORD" : null));
    z.appendChild(g);
  }

  // ---------- Natation : longueurs ----------
  function longueursBloc(z, d) {
    const actives = d.longueurs.filter((l) => l.active && l.allure_100m_s);
    if (actives.length) {
      z.appendChild(el("div", "spt-titre-bloc", "Allure par longueur (/100 m)"));
      const cols = el("div", "spt-colonnes");
      const vmax = Math.max.apply(null, actives.map((l) => 100 / l.allure_100m_s));
      actives.forEach((l, i) => {
        const s = el("span");
        s.style.height = (100 / l.allure_100m_s / vmax * 100) + "%";
        s.title = "Longueur " + (i + 1) + " : " + mmss(l.allure_100m_s) + " /100 m" + (l.swolf ? " · SWOLF " + l.swolf : "") + (l.nage ? " · " + l.nage : "");
        cols.appendChild(s);
      });
      z.appendChild(cols);
    }
    z.appendChild(el("div", "spt-titre-bloc", "Détail des longueurs"));
    const wrap = el("div", "spt-table-wrap");
    const t = el("table", "spt-table");
    const th = el("tr");
    ["#", "Nage", "Temps", "Allure /100 m", "Coups", "SWOLF"].forEach((h) => th.appendChild(el("th", null, h)));
    const thead = el("thead"); thead.appendChild(th); t.appendChild(thead);
    const tb = el("tbody"); let n = 0;
    d.longueurs.forEach((l) => {
      const tr = el("tr");
      if (l.active) n++;
      tr.appendChild(el("td", null, l.active ? String(n) : "repos"));
      tr.appendChild(el("td", null, l.nage || "—"));
      tr.appendChild(el("td", null, duree(l.duree_s)));
      tr.appendChild(el("td", null, l.allure_100m_s ? mmss(l.allure_100m_s) : "—"));
      tr.appendChild(el("td", null, l.coups != null ? String(l.coups) : "—"));
      tr.appendChild(el("td", null, l.swolf != null ? String(l.swolf) : "—"));
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); z.appendChild(wrap);
  }

  // ---------- Comparaison hub / appareil ----------
  function comparaison(z, d) {
    const r = d.resume || {}, a = r.appareil_dit || {};
    const lignes = [
      ["Distance", km(r.distance_m) + " km", a.distance_m != null ? km(a.distance_m) + " km" : null],
      ["Temps chrono", duree(r.duree_chrono_s), a.duree_chrono_s != null ? duree(a.duree_chrono_s) : null],
      ["Temps en mouvement", duree(r.duree_mouvement_s), null],
      [d.sport === "course" ? "Allure moyenne" : "Vitesse moyenne",
        d.sport === "course" ? allure(r.vitesse_moy) + " /km" : kmh(r.vitesse_moy) + " km/h",
        a.vitesse_moy != null ? (d.sport === "course" ? allure(a.vitesse_moy) + " /km" : kmh(a.vitesse_moy) + " km/h") : null],
      ["FC moyenne", r.fc_moy != null ? r.fc_moy + " bpm" : null, a.fc_moy != null ? a.fc_moy + " bpm" : null],
      ["Dénivelé +", r.d_plus != null ? r.d_plus + " m" : null, a.d_plus != null ? a.d_plus + " m" : null],
      ["Puissance moyenne", r.puissance_moy != null ? r.puissance_moy + " W" : null, a.puissance_moy != null ? a.puissance_moy + " W" : null],
      ["Puissance normalisée", r.puissance_np != null ? r.puissance_np + " W" : null, a.puissance_np != null ? a.puissance_np + " W" : null],
      ["Calories", r.kcal_calculees != null ? "≈ " + r.kcal_calculees + " kcal" : null, a.kcal != null ? a.kcal + " kcal" : null],
    ].filter((l) => l[1] != null || l[2] != null);
    if (!lignes.length) return;
    const det = el("details", "spt-comparer");
    det.appendChild(el("summary", null, "Comparer avec les chiffres annoncés par l'appareil"));
    const wrap = el("div", "spt-table-wrap");
    const t = el("table", "spt-table");
    const th = el("tr");
    ["Mesure", "Calcul du hub", "Appareil"].forEach((h) => th.appendChild(el("th", null, h)));
    const thead = el("thead"); thead.appendChild(th); t.appendChild(thead);
    const tb = el("tbody");
    lignes.forEach((l) => {
      const tr = el("tr");
      tr.appendChild(el("td", null, l[0]));
      tr.appendChild(el("td", null, l[1] || "—"));
      tr.appendChild(el("td", null, l[2] || "—"));
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); det.appendChild(wrap);
    det.appendChild(el("div", null, "Le hub recalcule tout depuis les mesures seconde par seconde : temps en mouvement (arrêts exclus), "
      + "dénivelé filtré, puissance pondérée par le temps. Les écarts viennent des méthodes de l'appareil, non documentées."));
    det.lastChild.style.cssText = "margin-top:8px;line-height:1.5";
    z.appendChild(det);
  }

  async function supprimer(id) {
    if (!confirm("Supprimer cette séance et son fichier .fit ?")) return;
    try {
      const r = await fetch("/api/sport/seances/" + id, { method: "DELETE" });
      if (!r.ok) throw new Error();
      fermerDetail();
      await chargerListe();
      message("Séance supprimée.", "ok");
    } catch (e) { message("Échec de la suppression.", "err"); }
  }

  // =========================================================
  //  VUES MULTI-SÉANCES : tendances, records, matériel
  // =========================================================
  function afficherVue(v) {
    etat.vue = v;
    $("spt-onglets").querySelectorAll("button").forEach((b) => {
      const a = b.getAttribute("data-v") === v;
      b.classList.toggle("actif", a);
      b.setAttribute("aria-selected", a ? "true" : "false");
    });
    ["seances", "tendances", "records", "materiel"].forEach((k) => {
      $("spt-vue-" + k).style.display = k === v ? "" : "none";
    });
    $("spt-filtre").style.display = v === "seances" ? "" : "none";
    message("");
    if (v === "tendances") chargerTendances();
    else if (v === "records") chargerRecords();
    else if (v === "materiel") chargerMateriel();
  }

  function dateJour(iso, opts) {
    return new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", opts || { day: "numeric", month: "short" });
  }

  // Petit graphique à lignes (un ou plusieurs panneaux, un seul curseur).
  // cfg = { x:[nombres], fmtX(v), ticksX(min,max,largeur)->[{v,t}], titreInfo(i),
  //         panneaux:[{ h, series:[{nom, vals, coul, fmt}], fmtTick, bandes:[{de,a,t}], zero, ymin, ymax }],
  //         clic(i) }
  function graphiqueLignes(zone, cfg) {
    zone.innerHTML = "";
    zone.classList.add("spt-graphe-simple");
    const X = cfg.x;
    const largeur = Math.max(280, zone.clientWidth || 600);
    const mg = 48, md = 12;
    const xmin = Math.min.apply(null, X), xmax = Math.max.apply(null, X);
    const sx = (v) => mg + (v - xmin) / (xmax - xmin || 1) * (largeur - mg - md);
    const curseurs = [];
    cfg.panneaux.forEach((p, k) => {
      const dernier = k === cfg.panneaux.length - 1;
      const H = p.h || 150, bas = H - 6, haut = 10;
      const svg = svgEl("svg", { viewBox: "0 0 " + largeur + " " + (H + (dernier ? 22 : 0)), height: H + (dernier ? 22 : 0) });
      const toutes = [].concat(...p.series.map((s) => s.vals.filter((v) => v != null)));
      if (!toutes.length) return;
      let ymin = p.ymin != null ? p.ymin : Math.min.apply(null, toutes);
      let ymax = p.ymax != null ? p.ymax : Math.max.apply(null, toutes);
      if (p.zero) { ymin = Math.min(ymin, 0); ymax = Math.max(ymax, 0); }
      const marge = (ymax - ymin) * 0.08 || 1;
      if (p.ymin == null) ymin -= marge;
      if (p.ymax == null) ymax += marge;
      const sy = (v) => bas - (Math.min(Math.max(v, ymin), ymax) - ymin) / (ymax - ymin) * (bas - haut);
      // Bandes d'interprétation (fond très léger + libellé à droite)
      (p.bandes || []).forEach((b, i) => {
        const y1 = sy(Math.min(b.a, ymax)), y2 = sy(Math.max(b.de, ymin));
        if (y2 - y1 < 1) return;
        svg.appendChild(svgEl("rect", { x: mg, y: y1, width: largeur - mg - md, height: y2 - y1,
          fill: i % 2 ? "color-mix(in srgb,var(--txt) 3.5%,transparent)" : "color-mix(in srgb,var(--txt) 1.2%,transparent)" }));
        const t = svgEl("text", { x: largeur - md - 4, y: y1 + 11, "text-anchor": "end", class: "spt-bande" });
        t.textContent = b.t;
        t.setAttribute("style", "font-family:var(--mono);font-size:9.5px;fill:var(--faint)");
        if (y2 - y1 > 13) svg.appendChild(t);
      });
      const g = svgEl("g", { class: "spt-grille" }), ga = svgEl("g", { class: "spt-axe" });
      ticksPropres(ymin, ymax, p.nbTicks || 3).forEach((t) => {
        const y = sy(t); if (y < haut - 1 || y > bas + 1) return;
        g.appendChild(svgEl("line", { x1: mg, x2: largeur - md, y1: y, y2: y }));
        const tx = svgEl("text", { x: mg - 6, y: y + 3, "text-anchor": "end" });
        tx.textContent = p.fmtTick ? p.fmtTick(t) : nb(t); ga.appendChild(tx);
      });
      if (p.zero && ymin < 0) svg.appendChild(svgEl("line", { x1: mg, x2: largeur - md, y1: sy(0), y2: sy(0), stroke: "var(--muted)", "stroke-width": 1 }));
      svg.appendChild(g);
      p.series.forEach((s) => {
        let d = "", ouvert = false;
        for (let i = 0; i < X.length; i++) {
          const v = s.vals[i];
          if (v == null) { ouvert = false; continue; }
          d += (ouvert ? "L" : "M") + sx(X[i]).toFixed(1) + "," + sy(v).toFixed(1); ouvert = true;
        }
        svg.appendChild(svgEl("path", { d, fill: "none", stroke: s.coul, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
        // Étiquette directe en bout de courbe (≤ 4 séries)
        if (p.etiquettes) {
          let i = s.vals.length - 1; while (i >= 0 && s.vals[i] == null) i--;
          if (i >= 0) svg.appendChild(svgEl("circle", { cx: sx(X[i]), cy: sy(s.vals[i]), r: 4, fill: s.coul, stroke: "var(--card)", "stroke-width": 2 }));
        }
      });
      if (dernier) {
        cfg.ticksX(xmin, xmax, largeur).forEach((t) => {
          const x = sx(t.v); if (x < mg - 1 || x > largeur - md + 1) return;
          const tx = svgEl("text", { x, y: H + 14, "text-anchor": "middle" }); tx.textContent = t.t; ga.appendChild(tx);
        });
      }
      svg.appendChild(ga);
      const ligne = svgEl("line", { y1: haut, y2: bas, stroke: "var(--muted)", "stroke-width": 1, visibility: "hidden" });
      svg.appendChild(ligne);
      const points = p.series.map((s) => { const c = svgEl("circle", { r: 4, fill: s.coul, stroke: "var(--card)", "stroke-width": 2, visibility: "hidden" }); svg.appendChild(c); return c; });
      curseurs.push({ p, ligne, points, sy });
      if (p.titre) zone.appendChild(el("div", "spt-explique", p.titre));
      zone.appendChild(svg);
    });
    const info = el("div", "spt-info"); zone.appendChild(info);
    zone.tabIndex = 0;
    let courant = null;
    function idx(xpx) {
      const v = xmin + (xpx - mg) / (largeur - mg - md) * (xmax - xmin);
      let best = 0; for (let i = 1; i < X.length; i++) if (Math.abs(X[i] - v) < Math.abs(X[best] - v)) best = i;
      return best;
    }
    function montrer(i) {
      courant = i; const x = sx(X[i]);
      info.innerHTML = ""; info.appendChild(el("div", "x", cfg.titreInfo(i)));
      curseurs.forEach((c) => {
        c.ligne.setAttribute("x1", x); c.ligne.setAttribute("x2", x); c.ligne.setAttribute("visibility", "visible");
        c.p.series.forEach((s, k) => {
          const v = s.vals[i];
          if (v != null) { c.points[k].setAttribute("cx", x); c.points[k].setAttribute("cy", c.sy(v)); c.points[k].setAttribute("visibility", "visible"); }
          else c.points[k].setAttribute("visibility", "hidden");
          const lg = el("div", "ligne"); const key = el("i"); key.style.background = s.coul;
          lg.appendChild(key); lg.appendChild(document.createTextNode(s.nom));
          lg.appendChild(el("b", null, v != null ? (s.fmt ? s.fmt(v) : nb(v)) : "—")); info.appendChild(lg);
        });
      });
      (cfg.lignesInfo ? cfg.lignesInfo(i) : []).forEach((t) => info.appendChild(el("div", "ligne", t)));
      info.style.display = "block";
      const lw = info.offsetWidth || 170; let left = x + 14; if (left + lw > largeur) left = x - lw - 14;
      info.style.left = Math.max(0, left) + "px"; info.style.top = "8px";
    }
    function cacher() {
      courant = null; info.style.display = "none";
      curseurs.forEach((c) => { c.ligne.setAttribute("visibility", "hidden"); c.points.forEach((p) => p.setAttribute("visibility", "hidden")); });
    }
    zone.addEventListener("pointermove", (e) => {
      const r = zone.getBoundingClientRect(); const xpx = (e.clientX - r.left) * (largeur / r.width);
      if (xpx < mg || xpx > largeur - md) { cacher(); return; }
      montrer(idx(xpx));
    });
    zone.addEventListener("pointerleave", cacher);
    zone.addEventListener("blur", cacher);
    zone.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault();
      const i = courant == null ? X.length - 1 : courant + (e.key === "ArrowRight" ? 1 : -1);
      montrer(Math.max(0, Math.min(X.length - 1, i)));
    });
  }

  function ticksDates(min, max, largeur) {
    const n = Math.max(3, Math.floor(largeur / 90)), out = [];
    for (let k = 0; k <= n; k++) {
      const v = min + (max - min) * k / n;
      out.push({ v, t: new Date(v).toLocaleDateString("fr-FR", { day: "numeric", month: "short" }) });
    }
    return out;
  }

  // ---------- Tendances ----------
  function etatForme(pct) {
    if (pct == null) return { t: "Indéterminé", d: "historique trop court", i: "·" };
    if (pct > 25) return { t: "Transition", d: "peu d'entraînement récent", i: "◌" };
    if (pct > 5) return { t: "Frais", d: "bon moment pour un objectif", i: "▲" };
    if (pct >= -10) return { t: "Neutre", d: "entretien", i: "■" };
    if (pct >= -30) return { t: "Optimal", d: "charge qui fait progresser", i: "✓" };
    return { t: "Surcharge", d: "risque de fatigue : récupère", i: "⚠" };
  }

  async function chargerTendances() {
    const z = $("spt-vue-tendances");
    z.style.opacity = z.childNodes.length ? ".55" : "1";
    let d;
    try {
      const r = await fetch("/api/sport/tendances?jours=" + etat.fenetre);
      if (!r.ok) throw new Error();
      d = await r.json();
    } catch (e) { z.style.opacity = "1"; message("Impossible de charger les tendances.", "err"); return; }
    z.style.opacity = "1";
    etat.tendances = d;
    rendreTendances(z, d);
  }

  // Statut de charge cardio de la montre (déplacé ici au lot 32, depuis la carte « Charge d'entraînement »).
  const ETATS_CARDIO = {
    PRODUCTIVE: { txt: "Productif", c: "var(--frigo)" }, MAINTAINING: { txt: "Maintien", c: "var(--sommeil)" },
    OVERREACHING: { txt: "Surcharge", c: "var(--sport)" }, DETRAINING: { txt: "Désentraînement", c: "var(--inventaire)" },
  };
  async function statutMontre(b) {
    let d;
    try { const r = await fetch("/api/montre/cardio"); if (!r.ok) return; d = await r.json(); } catch (e) { return; }
    if (!d || !d.disponible || !d.statut) return;
    const brut = String(d.statut).toUpperCase().replace(/^LOAD_STATUS_/, "");
    const e = ETATS_CARDIO[brut];
    if (!e && /NOT_AVAILABLE|UNKNOWN/.test(brut)) return;
    const quand = new Date(d.date + "T00:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
    b.textContent = "● Montre : " + (e ? e.txt : String(d.statut).toLowerCase()) + " · " + quand;
    b.style.color = e ? e.c : "var(--muted)";
    b.style.borderColor = "color-mix(in srgb, " + (e ? e.c : "var(--muted)") + " 35%, transparent)";
    b.hidden = false;
  }

  function rendreTendances(z, d) {
    z.innerHTML = "";
    // Filtre de période (une seule rangée, au-dessus de tout)
    const f = el("div", "spt-filtres");
    const seg = el("div", "seg-toggle");
    [[90, "90 jours"], [180, "6 mois"], [365, "1 an"]].forEach(([j, t]) => {
      const b = el("button", j === etat.fenetre ? "actif" : "", t); b.type = "button";
      b.addEventListener("click", () => { etat.fenetre = j; chargerTendances(); });
      seg.appendChild(b);
    });
    f.appendChild(seg);
    const badge = el("span", "verdict spt-montre-etat"); badge.hidden = true; badge.title = "Statut de charge cardio calculé par la montre";
    f.appendChild(badge);
    z.appendChild(f);
    statutMontre(badge);
    if (d.avertissements && d.avertissements.length) {
      const a = el("div", "spt-avert"); d.avertissements.forEach((t) => a.appendChild(el("div", null, t))); z.appendChild(a);
    }

    // --- Forme / fatigue / fraîcheur ---
    const fo = d.forme;
    if (fo && fo.jours.length) {
      const der = fo.dernier;
      const g = el("div", "spt-tuiles");
      tuile(g, "Forme (42 j)", nb(der.ctl, 0), "pts", "charge moyenne de fond");
      tuile(g, "Fatigue (7 j)", nb(der.atl, 0), "pts", "charge récente");
      const e = etatForme(der.forme_pct);
      const t = el("div", "spt-tuile");
      t.appendChild(el("div", "k", "Fraîcheur"));
      const v = el("div", "val", der.forme_pct != null ? (der.forme_pct > 0 ? "+" : "") + nb(der.forme_pct, 0) : "—");
      v.appendChild(el("small", null, " %")); t.appendChild(v);
      t.appendChild(el("div", "spt-etat", e.i + " " + e.t));
      t.appendChild(el("div", "d", e.d));
      g.appendChild(t);
      z.appendChild(g);
      z.appendChild(el("div", "spt-titre-bloc", "Forme et fatigue"));
      const leg = el("div", "spt-legende");
      [["Forme (moyenne 42 j)", COUL_SPORT.course], ["Fatigue (moyenne 7 j)", COUL_SPORT.velo]].forEach(([t2, c]) => {
        const s = el("span"); const i = el("i"); i.style.background = c; s.appendChild(i); s.appendChild(document.createTextNode(t2)); leg.appendChild(s);
      });
      z.appendChild(leg);
      const zg = el("div"); z.appendChild(zg);
      const X = fo.jours.map((j) => new Date(j.jour + "T12:00:00").getTime());
      graphiqueLignes(zg, {
        x: X, ticksX: ticksDates,
        titreInfo: (i) => dateJour(fo.jours[i].jour, { weekday: "short", day: "numeric", month: "short" }),
        lignesInfo: (i) => ["charge du jour : " + nb(fo.jours[i].charge)],
        panneaux: [
          { h: 150, etiquettes: true, series: [
            { nom: "Forme", vals: fo.jours.map((j) => j.ctl), coul: COUL_SPORT.course },
            { nom: "Fatigue", vals: fo.jours.map((j) => j.atl), coul: COUL_SPORT.velo }], ymin: 0 },
          { h: 140, zero: true, nbTicks: 4, titre: "Fraîcheur = (forme − fatigue) ÷ forme. Les bandes indiquent l'état.",
            series: [{ nom: "Fraîcheur", vals: fo.jours.map((j) => j.forme_pct), coul: "var(--txt)",
              fmt: (v) => (v > 0 ? "+" : "") + nb(v, 0) + " %" }],
            ymin: -45, ymax: 35, fmtTick: (v) => nb(v) + " %",
            bandes: [{ de: -45, a: -30, t: "surcharge" }, { de: -30, a: -10, t: "optimal" },
                     { de: -10, a: 5, t: "neutre" }, { de: 5, a: 25, t: "frais" }, { de: 25, a: 35, t: "transition" }] },
        ],
      });
      z.appendChild(el("div", "spt-explique",
        "Charge de chaque séance = TRIMP d'Edwards (minutes passées dans chaque zone cardio × numéro de la zone). " +
        "La forme est sa moyenne lissée sur 42 jours, la fatigue sur 7 jours (modèle de Banister). " +
        "La fraîcheur est exprimée en % de la forme pour ne pas dépendre de l'unité de charge."));
    }

    // --- Volume par semaine ---
    if (d.volume && d.volume.length) {
      const tb = el("div", "spt-titre-bloc", "Volume par semaine");
      const sw = el("div", "seg-toggle");
      [["km", "km"], ["heures", "heures"], ["d_plus", "D+"]].forEach(([k, t]) => {
        const b = el("button", k === etat.volumeMetrique ? "actif" : "", t); b.type = "button";
        b.addEventListener("click", () => { etat.volumeMetrique = k; rendreTendances(z, d); });
        sw.appendChild(b);
      });
      tb.appendChild(sw); z.appendChild(tb);
      colonnesVolume(z, d.volume);
    }

    // --- Efficacité ---
    ["course", "velo"].forEach((sp) => {
      const pts = (d.efficacite || {})[sp] || [];
      if (!pts.length) return;
      const titre = sp === "course" ? "Efficacité en course (vitesse ÷ FC)" : "Efficacité à vélo (puissance normalisée ÷ FC)";
      z.appendChild(el("div", "spt-titre-bloc", titre));
      const tend = (d.tendance_efficacite || {})[sp];
      let txt = sp === "course"
        ? "Mètres parcourus par minute pour chaque battement cardiaque. Plus c'est haut, plus tu vas vite pour le même effort cardiaque."
        : "Watts produits par battement cardiaque. Plus c'est haut, plus tu produis de puissance pour le même effort cardiaque.";
      if (tend) txt += " Tendance sur la période : " + (tend.pct_par_mois > 0 ? "+" : "") + nb(tend.pct_par_mois, 1) + " % par mois.";
      else txt += " Tendance : il faut au moins 4 séances étalées sur 3 semaines.";
      const ec = (d.efficacite_ecartees || {})[sp];
      if (ec) txt += " " + ec + " séance" + (ec > 1 ? "s" : "") + " écartée" + (ec > 1 ? "s" : "") + " (trop courte, FC lacunaire" + (sp === "velo" ? ", sortie trop hachée ou sans puissance" : "") + ").";
      if (sp === "course") txt += " Le dénivelé, la chaleur et le vent le font varier : regarde la tendance plutôt qu'une séance isolée.";
      z.appendChild(el("div", "spt-explique", txt));
      nuageEfficacite(z, pts, tend, d, COUL_SPORT[sp], sp);
    });
  }

  function colonnesVolume(z, volume) {
    const met = etat.volumeMetrique;
    const sports = ["course", "velo", "natation"].filter((sp) => volume.some((w) => w.sports[sp]));
    const leg = el("div", "spt-legende");
    sports.forEach((sp) => { const s = el("span"); const i = el("i", "carre"); i.style.background = COUL_SPORT[sp]; s.appendChild(i); s.appendChild(document.createTextNode(LIB_SPORT[sp])); leg.appendChild(s); });
    z.appendChild(leg);
    const zone = el("div", "spt-graphe-simple"); z.appendChild(zone);
    const largeur = Math.max(280, z.clientWidth || 600);
    const H = 150, mg = 48, md = 8, bas = H - 6, haut = 8;
    const totaux = volume.map((w) => sports.reduce((a, sp) => a + ((w.sports[sp] || {})[met] || 0), 0));
    const ymax = Math.max(1, Math.max.apply(null, totaux)) * 1.08;
    const svg = svgEl("svg", { viewBox: "0 0 " + largeur + " " + (H + 22), height: H + 22 });
    const g = svgEl("g", { class: "spt-grille" }), ga = svgEl("g", { class: "spt-axe" });
    const sy = (v) => bas - v / ymax * (bas - haut);
    ticksPropres(0, ymax, 3).forEach((t) => {
      const y = sy(t); if (y < haut - 1) return;
      g.appendChild(svgEl("line", { x1: mg, x2: largeur - md, y1: y, y2: y }));
      const tx = svgEl("text", { x: mg - 6, y: y + 3, "text-anchor": "end" }); tx.textContent = nb(t); ga.appendChild(tx);
    });
    svg.appendChild(g);
    const pas = (largeur - mg - md) / volume.length;
    const lb = Math.min(24, pas * 0.6);
    const info = el("div", "spt-info");
    const unite = met === "km" ? " km" : met === "heures" ? " h" : " m";
    const fmtV = (v) => met === "heures" ? duree(v * 3600) : nb(v, met === "km" ? 1 : 0) + unite;
    volume.forEach((w, k) => {
      const x = mg + pas * k + (pas - lb) / 2;
      let y = bas;
      const empil = sports.filter((sp) => ((w.sports[sp] || {})[met] || 0) > 0);
      empil.forEach((sp, n) => {
        const v = w.sports[sp][met];
        const hgt = bas - sy(v);
        const dernierSeg = n === empil.length - 1;
        const h2 = Math.max(1, hgt - (n > 0 ? 2 : 0));       // 2 px d'écart entre segments
        const yTop = y - hgt;
        const path = dernierSeg
          ? "M" + x + "," + (yTop + h2) + "V" + (yTop + Math.min(4, h2)) + "Q" + x + "," + yTop + " " + (x + Math.min(4, lb / 2)) + "," + yTop +
            "H" + (x + lb - Math.min(4, lb / 2)) + "Q" + (x + lb) + "," + yTop + " " + (x + lb) + "," + (yTop + Math.min(4, h2)) + "V" + (yTop + h2) + "Z"
          : "M" + x + "," + (yTop + h2) + "V" + yTop + "H" + (x + lb) + "V" + (yTop + h2) + "Z";
        svg.appendChild(svgEl("path", { d: path, fill: COUL_SPORT[sp] }));
        y -= hgt;
      });
      // zone de survol : toute la colonne
      const hit = svgEl("rect", { x: mg + pas * k, y: haut, width: pas, height: bas - haut, fill: "transparent", tabindex: 0 });
      const montrer = () => {
        info.innerHTML = "";
        info.appendChild(el("div", "x", "Semaine du " + dateJour(w.semaine)));
        sports.forEach((sp) => {
          const v = (w.sports[sp] || {})[met] || 0;
          const lg = el("div", "ligne"); const i = el("i"); i.style.background = COUL_SPORT[sp];
          lg.appendChild(i); lg.appendChild(document.createTextNode(LIB_SPORT[sp] + ((w.sports[sp] || {}).nb ? " (" + w.sports[sp].nb + ")" : "")));
          lg.appendChild(el("b", null, fmtV(v))); info.appendChild(lg);
        });
        const lt = el("div", "ligne"); lt.appendChild(document.createTextNode("Total")); lt.appendChild(el("b", null, fmtV(totaux[k]))); info.appendChild(lt);
        info.style.display = "block";
        const xc = mg + pas * k + pas / 2, lw = info.offsetWidth || 170;
        info.style.left = Math.max(0, xc + lw + 14 > largeur ? xc - lw - 14 : xc + 14) + "px"; info.style.top = "8px";
      };
      hit.addEventListener("pointerenter", montrer); hit.addEventListener("focus", montrer);
      hit.addEventListener("pointerleave", () => { info.style.display = "none"; });
      hit.addEventListener("blur", () => { info.style.display = "none"; });
      svg.appendChild(hit);
      const tous = Math.max(1, Math.ceil(64 / pas));          // une date toutes les ~64 px
      if ((volume.length - 1 - k) % tous === 0) {
        const tx = svgEl("text", { x: mg + pas * k + pas / 2, y: H + 14, "text-anchor": "middle" });
        tx.textContent = dateJour(w.semaine); ga.appendChild(tx);
      }
    });
    svg.appendChild(ga);
    zone.appendChild(svg); zone.appendChild(info);
  }

  function nuageEfficacite(z, pts, tend, d, coul, sp) {
    const zone = el("div", "spt-graphe-simple"); z.appendChild(zone);
    const largeur = Math.max(280, z.clientWidth || 600);
    const H = 140, mg = 48, md = 12, bas = H - 6, haut = 10;
    const x0 = new Date(d.debut + "T12:00:00").getTime(), x1 = new Date(d.fin + "T12:00:00").getTime();
    const sx = (t) => mg + (t - x0) / (x1 - x0 || 1) * (largeur - mg - md);
    const vals = pts.map((p) => p.ef);
    let ymin = Math.min.apply(null, vals), ymax = Math.max.apply(null, vals);
    const m = (ymax - ymin) * 0.15 || ymax * 0.05 || 0.1; ymin -= m; ymax += m;
    const sy = (v) => bas - (v - ymin) / (ymax - ymin) * (bas - haut);
    const svg = svgEl("svg", { viewBox: "0 0 " + largeur + " " + (H + 22), height: H + 22 });
    const g = svgEl("g", { class: "spt-grille" }), ga = svgEl("g", { class: "spt-axe" });
    ticksPropres(ymin, ymax, 3).forEach((t) => {
      const y = sy(t); if (y < haut - 1 || y > bas + 1) return;
      g.appendChild(svgEl("line", { x1: mg, x2: largeur - md, y1: y, y2: y }));
      const tx = svgEl("text", { x: mg - 6, y: y + 3, "text-anchor": "end" }); tx.textContent = nb(t, 2); ga.appendChild(tx);
    });
    ticksDates(x0, x1, largeur).forEach((t) => {
      const tx = svgEl("text", { x: sx(t.v), y: H + 14, "text-anchor": "middle" }); tx.textContent = t.t; ga.appendChild(tx);
    });
    svg.appendChild(g); svg.appendChild(ga);
    if (tend) {
      // Droite de tendance, tracée seulement sur la plage couverte par les séances.
      const jx = (t) => (t - x0) / 86400000;
      const ts = pts.map((p) => new Date(p.jour + "T12:00:00").getTime());
      const ta = Math.min.apply(null, ts), tb = Math.max.apply(null, ts);
      const yA = tend.moyenne + tend.pente_par_jour * (jx(ta) - tend.x_moyen);
      const yB = tend.moyenne + tend.pente_par_jour * (jx(tb) - tend.x_moyen);
      svg.appendChild(svgEl("line", { x1: sx(ta), y1: sy(yA), x2: sx(tb), y2: sy(yB), stroke: "var(--muted)", "stroke-width": 1.5 }));
    }
    const info = el("div", "spt-info");
    pts.forEach((p) => {
      const t = new Date(p.jour + "T12:00:00").getTime();
      const cx = sx(t), cy = sy(p.ef);
      const grp = svgEl("g", { tabindex: 0, style: "cursor:pointer" });
      grp.appendChild(svgEl("circle", { cx, cy, r: 12, fill: "transparent" }));          // zone de survol 24 px
      const pt = svgEl("circle", { cx, cy, r: 4.5, fill: coul, stroke: "var(--card)", "stroke-width": 2 });
      grp.appendChild(pt);
      const montrer = () => {
        pt.setAttribute("r", 6);
        info.innerHTML = "";
        info.appendChild(el("div", "x", dateJour(p.jour, { weekday: "short", day: "numeric", month: "short" })));
        const lignes = [["Efficacité", nb(p.ef, 3)],
          sp === "course" ? ["Allure", allure(p.vitesse_moy) + " /km"] : ["Puiss. normalisée", nb(p.puissance_np) + " W"],
          ["FC moyenne", nb(p.fc_moy) + " bpm"]];
        if (p.d_plus != null) lignes.push(["D+", nb(p.d_plus) + " m"]);
        lignes.forEach(([k, v]) => { const lg = el("div", "ligne"); lg.appendChild(document.createTextNode(k)); lg.appendChild(el("b", null, v)); info.appendChild(lg); });
        info.appendChild(el("div", "ligne", "clic : ouvrir la séance"));
        info.style.display = "block";
        const lw = info.offsetWidth || 170;
        info.style.left = Math.max(0, cx + lw + 14 > largeur ? cx - lw - 14 : cx + 14) + "px"; info.style.top = "8px";
      };
      const cacher = () => { pt.setAttribute("r", 4.5); info.style.display = "none"; };
      grp.addEventListener("pointerenter", montrer); grp.addEventListener("focus", montrer);
      grp.addEventListener("pointerleave", cacher); grp.addEventListener("blur", cacher);
      grp.addEventListener("click", () => { afficherVue("seances"); ouvrirDetail(p.id); });
      grp.addEventListener("keydown", (e) => { if (e.key === "Enter") { afficherVue("seances"); ouvrirDetail(p.id); } });
      svg.appendChild(grp);
    });
    zone.appendChild(svg); zone.appendChild(info);
  }

  // ---------- Records ----------
  async function chargerRecords() {
    const z = $("spt-vue-records");
    let d;
    try {
      const r = await fetch("/api/sport/records");
      if (!r.ok) throw new Error();
      d = await r.json();
    } catch (e) { message("Impossible de charger les records.", "err"); return; }
    etat.recordsData = d;
    rendreRecords(z, d);
  }

  function libDuree(s) { return s < 60 ? s + " s" : s < 3600 ? (s % 60 ? nb(s / 60, 1) : s / 60) + " min" : Math.floor(s / 3600) + " h" + (s % 3600 ? " " + String(Math.round(s % 3600 / 60)).padStart(2, "0") : ""); }

  const LIB_DIST = { 400: "400 m", 1000: "1 km", 3000: "3 km", 5000: "5 km", 10000: "10 km", 21097.5: "Semi-marathon", 42195: "Marathon" };

  // Petit tableau générique : entetes + lignes [cellules], la dernière cellule peut être un id de séance (lien « voir »).
  function tableau(z, entetes, lignes) {
    const wrap = el("div", "spt-table-wrap"); const t = el("table", "spt-table");
    const th = el("tr"); entetes.forEach((h) => th.appendChild(el("th", null, h)));
    const thead = el("thead"); thead.appendChild(th); t.appendChild(thead);
    const tb = el("tbody");
    lignes.forEach((l) => {
      const tr = el("tr");
      l.forEach((c) => {
        if (c && typeof c === "object" && c.voir != null) {
          const td = el("td"); const b = el("button", "spt-lien", "voir"); b.type = "button";
          b.addEventListener("click", () => { afficherVue("seances"); ouvrirDetail(c.voir); });
          td.appendChild(b); tr.appendChild(td);
        } else tr.appendChild(el("td", null, c == null ? "—" : String(c)));
      });
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); z.appendChild(wrap);
  }
  const jourCourt = (j) => dateJour(j, { day: "numeric", month: "short", year: "numeric" });

  // Tuile de record avec date et lien vers la séance.
  function tuileRecord(g, cle, valeur, unite, ref, detail) {
    if (!ref) return;
    tuile(g, cle, valeur, unite, (detail ? detail + " · " : "") + "le " + jourCourt(ref.jour));
    const b = el("button", "spt-lien", "voir la séance"); b.type = "button";
    b.addEventListener("click", () => { afficherVue("seances"); ouvrirDetail(ref.id); });
    g.lastChild.appendChild(b);
  }

  function bilanBloc(z, bilan, avecDistance) {
    if (!bilan) return;
    z.appendChild(el("div", "spt-titre-bloc", "Bilan"));
    const lignes = [["Cette année", bilan.annee], ["12 derniers mois", bilan.mois_12], ["Depuis le début", bilan.total]]
      .map(([lib, v]) => [lib, nb(v.nb), avecDistance ? nb(v.km, 1) + " km" : null, duree(v.heures * 3600)]);
    tableau(z, ["Période", "Séances", "Distance", "Durée"], lignes);
  }

  function rendreRecords(z, d) {
    z.innerHTML = "";
    const dispo = ["course", "velo", "natation"].filter((sp) => d[sp]);
    if (!dispo.length) { z.appendChild(el("div", "empty", "Pas encore de records : importe des séances.")); return; }
    if (!etat.recordsSport || !d[etat.recordsSport]) etat.recordsSport = dispo[0];

    // Réglages communs : FC max observée, FC de repos mesurée la nuit (lot 32).
    const g = el("div", "spt-tuiles");
    if (d.fc_repos_nuits) {
      const fr = d.fc_repos_nuits;
      const t = el("div", "spt-tuile");
      t.appendChild(el("div", "k", "FC de repos (nuits)"));
      const v = el("div", "val", nb(fr.bpm)); v.appendChild(el("small", null, " bpm")); t.appendChild(v);
      t.appendChild(el("div", "d", "médiane de " + fr.nuits + " nuits · réglage : " +
        (d.parametres.fc_repos ? nb(d.parametres.fc_repos) + " bpm" : "aucun") + (d.parametres.fc_repos_auto ? " (auto)" : "")));
      if (!d.parametres.fc_repos_auto) {
        const b = el("button", "spt-lien", "Suivre les nuits automatiquement"); b.type = "button";
        b.addEventListener("click", () => appliquerReglage({ fc_repos_auto: true }));
        t.appendChild(b);
      }
      g.appendChild(t);
    }
    if (d.fc_max_observee) {
      const t = el("div", "spt-tuile");
      t.appendChild(el("div", "k", "FC max observée (12 mois)"));
      const v = el("div", "val", nb(d.fc_max_observee.bpm)); v.appendChild(el("small", null, " bpm")); t.appendChild(v);
      t.appendChild(el("div", "d", "le " + dateJour(d.fc_max_observee.jour, { day: "numeric", month: "long" }) +
        " · réglage actuel : " + (d.parametres.fc_max ? nb(d.parametres.fc_max) + " bpm" : "aucun")));
      if (!d.parametres.fc_max || d.fc_max_observee.bpm > d.parametres.fc_max) {
        const b = el("button", "spt-lien", "Utiliser comme FC max"); b.type = "button";
        b.addEventListener("click", () => appliquerReglage({ fc_max: d.fc_max_observee.bpm }));
        t.appendChild(b);
      }
      g.appendChild(t);
    }
    if (g.childNodes.length) z.appendChild(g);

    // Choix du sport.
    const f = el("div", "spt-filtres");
    const seg = el("div", "seg-toggle"); seg.setAttribute("role", "tablist"); seg.setAttribute("aria-label", "Records par sport");
    dispo.forEach((sp) => {
      const b = el("button", sp === etat.recordsSport ? "actif" : "", ICONES[sp] + " " + LIB_SPORT[sp]); b.type = "button";
      b.addEventListener("click", () => { etat.recordsSport = sp; rendreRecords(z, d); });
      seg.appendChild(b);
    });
    f.appendChild(seg); z.appendChild(f);

    const zone = el("div"); z.appendChild(zone);
    if (etat.recordsSport === "course") recordsCourse(zone, d.course);
    else if (etat.recordsSport === "velo") recordsVelo(zone, d);
    else recordsNatation(zone, d.natation);
  }

  function recordsCourse(z, c) {
    const g = el("div", "spt-tuiles");
    if (c.plus_longue) tuileRecord(g, "Plus longue sortie", km(c.plus_longue.valeur), "km", c.plus_longue, duree(c.plus_longue.duree_s));
    if (c.plus_long_temps) tuileRecord(g, "Plus longue durée", duree(c.plus_long_temps.valeur), null, c.plus_long_temps, km(c.plus_long_temps.distance_m) + " km");
    if (c.plus_gros_dplus) tuileRecord(g, "Plus gros dénivelé", "+" + nb(c.plus_gros_dplus.valeur), "m", c.plus_gros_dplus, km(c.plus_gros_dplus.distance_m) + " km");
    if (c.allure_10km_plus) tuileRecord(g, "Meilleure allure (≥ 10 km)", allure(c.allure_10km_plus.valeur), "/km", c.allure_10km_plus, km(c.allure_10km_plus.distance_m) + " km");
    if (g.childNodes.length) { z.appendChild(el("div", "spt-titre-bloc", "Records personnels")); z.appendChild(g); }

    if (c.vma || c.cooper) {
      z.appendChild(el("div", "spt-titre-bloc", "Capacités estimées"));
      const g2 = el("div", "spt-tuiles");
      if (c.vma) tuileRecord(g2, "VMA estimée", nb(c.vma.kmh, 1), "km/h", c.vma, allure(c.vma.kmh / 3.6) + " /km");
      if (c.cooper) tuileRecord(g2, "VO2max estimée", nb(c.cooper.vo2max, 1), "ml/kg/min", c.cooper, nb(c.cooper.distance_m) + " m en 12 min");
      z.appendChild(g2);
      z.appendChild(el("div", "spt-explique", [c.vma && "VMA : " + c.vma.methode + ".", c.cooper && "VO2max : " + c.cooper.methode + ".",
        (c.vma || c.cooper).remarque].filter(Boolean).join(" ")));
    }

    if (c.temps.length) {
      z.appendChild(el("div", "spt-titre-bloc", "Meilleurs temps sur distance"));
      tableau(z, ["Distance", "Temps", "Allure", "Date", ""], c.temps.map((x) =>
        [LIB_DIST[x.distance_m] || x.distance_m + " m", duree(x.temps_s), allure(x.distance_m / x.temps_s) + " /km", jourCourt(x.jour), { voir: x.id }]));
      z.appendChild(el("div", "spt-explique", "Meilleur temps sur la distance, pris n'importe où dans une séance (pas forcément une course officielle)."));
    }

    if (c.vitesse.length) {
      z.appendChild(el("div", "spt-titre-bloc", "Meilleure allure tenue par durée"));
      tableau(z, ["Durée", "Distance", "Allure", "Date", ""], c.vitesse.map((x) =>
        [libDuree(x.duree_s), nb(x.distance_m) + " m", allure(x.vitesse) + " /km", jourCourt(x.jour), { voir: x.id }]));
      z.appendChild(el("div", "spt-explique", "Pour chaque durée, la plus grande distance que tu as couverte d'une traite (arrêts exclus). " +
        "Les anciennes séances sont relues automatiquement au démarrage du hub pour remplir ce tableau."));
    }

    z.appendChild(el("div", "spt-titre-bloc", "Prédictions de temps"));
    if (c.predictions.length) {
      const ref = c.reference_prediction;
      tableau(z, ["Distance", "Temps prédit", "Allure"], c.predictions.map((x) =>
        [LIB_DIST[x.distance_m], duree(x.temps_s), allure(x.distance_m / x.temps_s) + " /km"]));
      z.appendChild(el("div", "spt-explique", "Formule de Riegel à partir de ton meilleur " + LIB_DIST[ref.distance_m] + " des 12 derniers mois (" +
        duree(ref.temps_s) + "). Repère, pas une promesse : plus la distance prédite est loin de la référence, moins c'est fiable, " +
        "et un semi ou un marathon demandent un volume d'entraînement spécifique."));
    } else {
      z.appendChild(el("div", "spt-explique", "Il faut au moins un 5 km couru d'une traite dans les 12 derniers mois pour prédire tes temps."));
    }
    bilanBloc(z, c.bilan, true);
  }

  function recordsVelo(z, d) {
    const v = d.velo;
    const g = el("div", "spt-tuiles");
    if (d.ftp_estimee) {
      const t = el("div", "spt-tuile");
      t.appendChild(el("div", "k", "FTP estimée"));
      const vv = el("div", "val", nb(d.ftp_estimee.watts)); vv.appendChild(el("small", null, " W")); t.appendChild(vv);
      t.appendChild(el("div", "d", d.ftp_estimee.methode + " · réglage actuel : " + (d.parametres.ftp ? nb(d.parametres.ftp) + " W" : "aucun")));
      if (d.parametres.ftp !== d.ftp_estimee.watts) {
        const b = el("button", "spt-lien", "Utiliser comme FTP"); b.type = "button";
        b.addEventListener("click", () => appliquerReglage({ ftp: d.ftp_estimee.watts }));
        t.appendChild(b);
      }
      g.appendChild(t);
    }
    if (v.plus_longue) tuileRecord(g, "Plus longue sortie", km(v.plus_longue.valeur), "km", v.plus_longue, duree(v.plus_longue.duree_s));
    if (v.plus_long_temps) tuileRecord(g, "Plus longue durée", duree(v.plus_long_temps.valeur), null, v.plus_long_temps, km(v.plus_long_temps.distance_m) + " km");
    if (v.plus_gros_dplus) tuileRecord(g, "Plus gros dénivelé", "+" + nb(v.plus_gros_dplus.valeur), "m", v.plus_gros_dplus, km(v.plus_gros_dplus.distance_m) + " km");
    if (v.plus_gros_travail) tuileRecord(g, "Plus gros travail", nb(v.plus_gros_travail.valeur), "kJ", v.plus_gros_travail, km(v.plus_gros_travail.distance_m) + " km");
    if (v.vitesse_1h_plus) tuileRecord(g, "Meilleure vitesse (≥ 1 h)", kmh(v.vitesse_1h_plus.valeur), "km/h", v.vitesse_1h_plus, km(v.vitesse_1h_plus.distance_m) + " km");
    if (g.childNodes.length) { z.appendChild(el("div", "spt-titre-bloc", "Records personnels")); z.appendChild(g); }
    if (d.ftp_estimee) z.appendChild(el("div", "spt-explique", d.ftp_estimee.remarque));
    if (d.puissance_tout.length > 2) courbePuissance(z, d);
    bilanBloc(z, v.bilan, true);
  }

  function recordsNatation(z, n) {
    const g = el("div", "spt-tuiles");
    if (n.meilleure_allure) tuileRecord(g, "Meilleure allure (≥ 400 m)", mmss(n.meilleure_allure.valeur), "/100 m", n.meilleure_allure,
      nb(n.meilleure_allure.distance_m) + " m" + (n.meilleure_allure.pauses_comprises ? ", pauses comprises" : ""));
    if (n.plus_longue) tuileRecord(g, "Plus longue distance", nb(n.plus_longue.valeur), "m", n.plus_longue, duree(n.plus_longue.duree_s));
    if (n.plus_long_temps) tuileRecord(g, "Plus longue séance", duree(n.plus_long_temps.valeur), null, n.plus_long_temps,
      n.plus_long_temps.distance_m ? nb(n.plus_long_temps.distance_m) + " m" : "distance à saisir");
    if (g.childNodes.length) { z.appendChild(el("div", "spt-titre-bloc", "Records personnels")); z.appendChild(g); }
    if (n.seances_a_saisir) z.appendChild(el("div", "spt-avert", null)).appendChild(el("div", null,
      n.seances_a_saisir + " séance" + (n.seances_a_saisir > 1 ? "s" : "") + " sans distance : saisis-la dans le détail de la séance pour qu'elle compte dans les records."));
    z.appendChild(el("div", "spt-titre-bloc", "Meilleurs temps sur distance"));
    if (n.temps.length) {
      tableau(z, ["Distance", "Temps", "Allure /100 m", "Date", ""], n.temps.map((x) =>
        [nb(x.distance_m) + " m", duree(x.temps_s), mmss(x.temps_s / x.distance_m * 100), jourCourt(x.jour), { voir: x.id }]));
      z.appendChild(el("div", "spt-explique", "Temps de nage sur des longueurs enchaînées sans repos."));
    } else {
      z.appendChild(el("div", "spt-explique", "Ces temps (50 m, 100 m, 400 m…) demandent un fichier avec le détail des longueurs, enregistré par un capteur de natation. " +
        "Une appli seule ne donne que la durée : l'allure affichée au-dessus est une moyenne sur toute la séance."));
    }
    bilanBloc(z, n.bilan, true);
  }

  function courbePuissance(z, d) {
    z.appendChild(el("div", "spt-titre-bloc", "Courbe de puissance"));
    const leg = el("div", "spt-legende");
    [["Tout l'historique", COUL_SPORT.course], ["90 derniers jours", COUL_SPORT.velo]].forEach(([t2, c]) => {
      const s = el("span"); const i = el("i"); i.style.background = c; s.appendChild(i); s.appendChild(document.createTextNode(t2)); leg.appendChild(s);
    });
    z.appendChild(leg);
    const zg = el("div"); z.appendChild(zg);
    const durees = d.puissance_tout.map((x) => x.duree_s);
    const p90 = {}; d.puissance_90j.forEach((x) => { p90[x.duree_s] = x; });
    const ftp = d.parametres.ftp;
    graphiqueLignes(zg, {
      x: durees.map((s) => Math.log10(s)),
      ticksX: () => [1, 5, 15, 60, 300, 1200, 3600, 7200].filter((s) => s <= durees[durees.length - 1] && s >= durees[0])
        .map((s) => ({ v: Math.log10(s), t: libDuree(s) })),
      titreInfo: (i) => "Sur " + libDuree(durees[i]),
      lignesInfo: (i) => {
        const o = ["record le " + dateJour(d.puissance_tout[i].jour, { day: "numeric", month: "short", year: "numeric" })];
        if (ftp) o.push(Math.round(d.puissance_tout[i].watts / ftp * 100) + " % de ta FTP");
        return o;
      },
      panneaux: [{ h: 170, etiquettes: true, series: [
        { nom: "Historique", vals: d.puissance_tout.map((x) => x.watts), coul: COUL_SPORT.course, fmt: (v) => nb(v) + " W" },
        { nom: "90 jours", vals: durees.map((s) => p90[s] ? p90[s].watts : null), coul: COUL_SPORT.velo, fmt: (v) => nb(v) + " W" }],
        ymin: 0, fmtTick: (v) => nb(v) + " W" }],
    });
    const identiques = d.puissance_tout.every((x) => p90[x.duree_s] && p90[x.duree_s].watts === x.watts);
    z.appendChild(el("div", "spt-explique", "Pour chaque durée, la meilleure puissance moyenne que tu as tenue. " +
      (identiques ? "Les deux courbes se confondent : tous tes records datent des 90 derniers jours. "
                  : "L'écart entre les deux courbes montre ce que tu as perdu ou gagné récemment. ") +
      "Échelle horizontale logarithmique."));
    // Table équivalente (accessibilité / lecture sans survol)
    const det = el("details", "spt-comparer");
    det.appendChild(el("summary", null, "Voir les valeurs en tableau"));
    const wrap = el("div", "spt-table-wrap"); const t = el("table", "spt-table");
    const th = el("tr"); ["Durée", "Historique", "90 jours", "Date du record"].forEach((h) => th.appendChild(el("th", null, h)));
    const thead = el("thead"); thead.appendChild(th); t.appendChild(thead);
    const tb = el("tbody");
    d.puissance_tout.forEach((x) => {
      const tr = el("tr");
      tr.appendChild(el("td", null, libDuree(x.duree_s)));
      tr.appendChild(el("td", null, x.watts + " W"));
      tr.appendChild(el("td", null, p90[x.duree_s] ? p90[x.duree_s].watts + " W" : "—"));
      tr.appendChild(el("td", null, dateJour(x.jour, { day: "numeric", month: "short", year: "numeric" })));
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); det.appendChild(wrap); z.appendChild(det);
  }
  async function appliquerReglage(valeurs) {
    try {
      const r = await fetch("/api/sport/parametres", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(valeurs) });
      const dd = await r.json();
      if (!r.ok) throw new Error(dd.detail || "");
      message("Réglage mis à jour : il s'applique à toutes les séances.", "ok");
      chargerRecords();
      if ($("spt-reglages").style.display === "flex") chargerReglages();
    } catch (e) { message("Réglage refusé." + (e.message ? " " + e.message : ""), "err"); }
  }

  // ---------- Matériel ----------
  async function chargerMateriel() {
    const z = $("spt-vue-materiel");
    let liste;
    try {
      const r = await fetch("/api/sport/materiel");
      if (!r.ok) throw new Error();
      liste = await r.json();
    } catch (e) { message("Impossible de charger le matériel.", "err"); return; }
    rendreMateriel(z, liste);
  }

  function rendreMateriel(z, liste) {
    z.innerHTML = "";
    const f = el("div", "spt-form-mat");
    f.innerHTML = '<input class="inv-input" id="spt-mat-nom" type="text" placeholder="Nom (ex : Pegasus 41, vélo route)" aria-label="Nom du matériel">' +
      '<select class="inv-input" id="spt-mat-sport" aria-label="Sport"><option value="course">🏃 Course</option><option value="velo">🚴 Vélo</option><option value="natation">🏊 Natation</option></select>' +
      '<select class="inv-input" id="spt-mat-type" aria-label="Type"><option value="chaussures">Chaussures</option><option value="velo">Vélo</option><option value="autre">Autre</option></select>' +
      '<input class="inv-input" id="spt-mat-init" type="number" min="0" step="1" placeholder="km déjà faits" aria-label="Kilométrage de départ">' +
      '<input class="inv-input" id="spt-mat-alerte" type="number" min="1" step="10" placeholder="alerte à … km" aria-label="Alerte d\'usure en km">' +
      '<label><input type="checkbox" id="spt-mat-defaut" checked> par défaut</label>' +
      '<label><input type="checkbox" id="spt-mat-exist"> attribuer aux séances sans matériel</label>' +
      '<button class="inv-add" id="spt-mat-ajout" style="background:var(--sport)">＋ Ajouter</button>';
    z.appendChild(f);
    z.appendChild(el("div", "spt-explique", "Le matériel « par défaut » est attribué automatiquement aux nouvelles séances de son sport. " +
      "Repère d'usure courant : 600 à 800 km pour des chaussures de course. Sous un vélo, ajoute ses pièces (pneus, chaîne, cassette…) : " +
      "elles comptent les km du vélo depuis leur montage. Les entretiens (nettoyer la chaîne, réviser…) reviennent tous les X km et/ou X jours."));
    const selSport = f.querySelector("#spt-mat-sport"), selType = f.querySelector("#spt-mat-type"), alerte = f.querySelector("#spt-mat-alerte");
    const ajusterType = () => { selType.value = selSport.value === "velo" ? "velo" : selSport.value === "natation" ? "autre" : "chaussures"; alerte.placeholder = selSport.value === "course" ? "alerte à … km (ex. 700)" : "alerte (facultatif)"; };
    selSport.addEventListener("change", ajusterType); ajusterType();
    f.querySelector("#spt-mat-ajout").addEventListener("click", async () => {
      const corpsReq = {
        nom: f.querySelector("#spt-mat-nom").value, sport: selSport.value, type: selType.value,
        km_initial: f.querySelector("#spt-mat-init").value || 0, alerte_km: alerte.value || null,
        par_defaut: f.querySelector("#spt-mat-defaut").checked,
        attribuer_existantes: f.querySelector("#spt-mat-exist").checked,
      };
      const dd = await envoiMateriel("/api/sport/materiel", "POST", corpsReq, "Ajout refusé.");
      if (dd) { message("Matériel ajouté" + (dd.seances_attribuees ? " et attribué à " + dd.seances_attribuees + " séance" + (dd.seances_attribuees > 1 ? "s" : "") : "") + ".", "ok"); chargerMateriel(); }
    });

    const principaux = liste.filter((m) => !m.piece);
    if (!principaux.length) { z.appendChild(el("div", "empty", "Aucun matériel enregistré.")); return; }
    const bloc = el("div", "list");
    principaux.forEach((m) => {
      const row = el("div", "spt-mat");
      if (!m.actif) row.style.opacity = ".6";
      const haut = el("div", "haut");
      const g = el("div");
      const nom = el("div", "nom", (ICONES[m.sport] || "⏱") + " " + m.nom);
      if (m.par_defaut) nom.appendChild(el("span", "spt-badge", "PAR DÉFAUT"));
      if (!m.actif) nom.appendChild(el("span", "spt-badge", "RETIRÉ"));
      g.appendChild(nom);
      g.appendChild(el("div", "meta", nb(m.km_total, 0) + " km" + (m.alerte_km ? " / " + nb(m.alerte_km) + " km" : "") +
        " · " + m.nb_seances + " séance" + (m.nb_seances > 1 ? "s" : "") + (m.km_initial ? " · dont " + nb(m.km_initial) + " km de départ" : "") +
        (m.derniere ? " · dernière le " + new Date(m.derniere).toLocaleDateString("fr-FR") : "")));
      haut.appendChild(g);
      const act = el("div", "actions");
      const bouton = (txt, titre, fn, danger) => { const b = el("button", "icon-btn" + (danger ? " danger" : ""), txt); b.type = "button"; b.title = titre; b.setAttribute("aria-label", titre); b.addEventListener("click", fn); act.appendChild(b); };
      if (m.actif && !m.par_defaut) bouton("★", "Définir par défaut", () => majMateriel(m.id, { par_defaut: true }));
      bouton("✎", "Modifier le kilométrage de départ et l'alerte", () => {
        const ki = prompt("Kilométrage de départ (km déjà faits avant le hub) :", m.km_initial);
        if (ki === null) return;
        const al = prompt("Alerte d'usure en km (vide = aucune) :", m.alerte_km != null ? m.alerte_km : "");
        if (al === null) return;
        majMateriel(m.id, { km_initial: ki.replace(",", ".") || 0, alerte_km: al.trim() === "" ? null : al.replace(",", ".") });
      });
      bouton(m.actif ? "⏏" : "↺", m.actif ? "Retirer (ne plus utiliser)" : "Remettre en service", () => majMateriel(m.id, { actif: !m.actif }));
      bouton("✕", "Supprimer", async () => {
        if (!confirm("Supprimer « " + m.nom + " » avec ses pièces et entretiens ? Les séances sont conservées, sans matériel associé. (Récupérable 30 jours dans la corbeille.)")) return;
        try { const r = await fetch("/api/sport/materiel/" + m.id, { method: "DELETE" }); if (!r.ok) throw new Error(); chargerMateriel(); }
        catch (e) { message("Échec de la suppression.", "err"); }
      }, true);
      haut.appendChild(act);
      row.appendChild(haut);
      jauge(row, m);

      // Pièces et entretiens
      const sous = el("div", "spt-sous");
      const pieces = liste.filter((p) => p.parent_id === m.id);
      const actives = pieces.filter((p) => p.actif), retirees = pieces.filter((p) => !p.actif);
      const tP = el("div", "spt-sous-titre", "Pièces");
      const bP = el("button", "spt-bt-txt", "＋ Pièce"); bP.type = "button"; tP.appendChild(bP);
      sous.appendChild(tP);
      const formP = el("div", "spt-mini"); formP.hidden = true;
      formP.innerHTML = '<input class="inv-input" type="text" placeholder="Nom (ex : pneu arrière)" aria-label="Nom de la pièce" data-c="nom">' +
        '<input class="inv-input court" type="number" min="0" step="1" placeholder="km déjà faits" aria-label="Kilométrage de départ de la pièce" data-c="km">' +
        '<input class="inv-input court" type="number" min="1" step="10" placeholder="alerte km" aria-label="Alerte d\'usure de la pièce en km" data-c="alerte">' +
        '<input class="inv-input" type="date" aria-label="Montée le" title="Montée le (vide = aujourd\'hui)" data-c="date">' +
        '<button type="button" class="spt-bt-txt plein">Ajouter la pièce</button>';
      bP.addEventListener("click", () => { formP.hidden = !formP.hidden; if (!formP.hidden) formP.querySelector("input").focus(); });
      formP.querySelector("button").addEventListener("click", async () => {
        const v = (c) => formP.querySelector('[data-c="' + c + '"]').value;
        const dd = await envoiMateriel("/api/sport/materiel", "POST", { parent_id: m.id, nom: v("nom"), km_initial: v("km") || 0,
          alerte_km: v("alerte") || null, monte_le: v("date") || null }, "Ajout de la pièce refusé.");
        if (dd) { message("Pièce ajoutée.", "ok"); chargerMateriel(); }
      });
      sous.appendChild(formP);
      if (!actives.length) sous.appendChild(el("div", "spt-histo", "Aucune pièce suivie."));
      actives.forEach((p) => {
        const l = el("div", "spt-sous-ligne");
        const info = el("div");
        info.appendChild(el("div", "n", p.nom));
        info.appendChild(el("div", "meta", nb(p.km_total, 0) + " km" + (p.alerte_km ? " / " + nb(p.alerte_km) + " km" : "") +
          (p.monte_le ? " · montée le " + new Date(p.monte_le + "T00:00:00").toLocaleDateString("fr-FR") : "")));
        if (p.alerte_km) jauge(info, p);
        l.appendChild(info);
        const a2 = el("div", "actions");
        const bt = (txt, titre, fn, cls) => { const b = el("button", "spt-bt-txt" + (cls ? " " + cls : ""), txt); b.type = "button"; b.title = titre; b.addEventListener("click", fn); a2.appendChild(b); };
        bt("Remplacée", "La pièce part dans l'historique avec ses km ; une neuve repart de zéro aujourd'hui", async () => {
          if (!confirm("« " + p.nom + " » remplacée aujourd'hui ? L'ancienne est gardée dans l'historique (" + nb(p.km_total, 0) + " km).")) return;
          const dd = await envoiMateriel("/api/sport/materiel/" + p.id + "/remplacer", "POST", {}, "Remplacement refusé.");
          if (dd) { message("Pièce remplacée : le compteur repart de zéro.", "ok"); chargerMateriel(); }
        });
        bt("Modifier", "Kilométrage de départ et alerte", () => {
          const ki = prompt("Kilométrage de départ de la pièce :", p.km_initial);
          if (ki === null) return;
          const al = prompt("Alerte d'usure en km (vide = aucune) :", p.alerte_km != null ? p.alerte_km : "");
          if (al === null) return;
          majMateriel(p.id, { km_initial: ki.replace(",", ".") || 0, alerte_km: al.trim() === "" ? null : al.replace(",", ".") });
        });
        bt("Supprimer", "Supprimer la pièce (corbeille)", async () => {
          if (!confirm("Supprimer la pièce « " + p.nom + " » ? (Récupérable 30 jours dans la corbeille.)")) return;
          try { const r = await fetch("/api/sport/materiel/" + p.id, { method: "DELETE" }); if (!r.ok) throw new Error(); chargerMateriel(); }
          catch (e) { message("Échec de la suppression.", "err"); }
        });
        l.appendChild(a2);
        sous.appendChild(l);
      });
      if (retirees.length) {
        sous.appendChild(el("div", "spt-histo", "Historique : " + retirees.map((p) => p.nom + " " + nb(p.km_total, 0) + " km" +
          (p.retire_le ? " (jusqu'au " + new Date(p.retire_le + "T00:00:00").toLocaleDateString("fr-FR") + ")" : "")).join(" · ")));
      }

      const tE = el("div", "spt-sous-titre", "Entretiens");
      const bE = el("button", "spt-bt-txt", "＋ Entretien"); bE.type = "button"; tE.appendChild(bE);
      sous.appendChild(tE);
      const formE = el("div", "spt-mini"); formE.hidden = true;
      formE.innerHTML = '<input class="inv-input" type="text" placeholder="Nom (ex : nettoyer la chaîne)" aria-label="Nom de l\'entretien" data-c="nom">' +
        '<input class="inv-input court" type="number" min="1" step="10" placeholder="tous les … km" aria-label="Tous les combien de km" data-c="km">' +
        '<input class="inv-input court" type="number" min="1" step="1" placeholder="… jours" aria-label="Tous les combien de jours" data-c="jours">' +
        '<input class="inv-input" type="date" aria-label="Fait la dernière fois le" title="Fait la dernière fois le (vide = aujourd\'hui)" data-c="date">' +
        '<button type="button" class="spt-bt-txt plein">Ajouter l\'entretien</button>';
      bE.addEventListener("click", () => { formE.hidden = !formE.hidden; if (!formE.hidden) formE.querySelector("input").focus(); });
      formE.querySelector("button").addEventListener("click", async () => {
        const v = (c) => formE.querySelector('[data-c="' + c + '"]').value;
        const dd = await envoiMateriel("/api/sport/materiel/" + m.id + "/entretiens", "POST", { nom: v("nom"), tous_km: v("km") || null,
          tous_jours: v("jours") || null, fait_le: v("date") || null }, "Ajout de l'entretien refusé.");
        if (dd) { message("Entretien ajouté.", "ok"); chargerMateriel(); }
      });
      sous.appendChild(formE);
      const ents = (m.entretiens || []);
      if (!ents.length) sous.appendChild(el("div", "spt-histo", "Aucun entretien suivi."));
      ents.forEach((e) => {
        const l = el("div", "spt-sous-ligne");
        const info = el("div");
        const n = el("div", "n", e.nom);
        if (e.etat) n.appendChild(el("span", "spt-badge spt-etat-" + e.etat, e.etat === "du" ? "À FAIRE" : e.etat === "bientot" ? "BIENTÔT" : "OK"));
        info.appendChild(n);
        const freq = [e.tous_km ? "tous les " + nb(e.tous_km) + " km" : null, e.tous_jours ? "tous les " + e.tous_jours + " j" : null].filter(Boolean).join(" ou ");
        info.appendChild(el("div", "meta", freq + " · fait le " + new Date(e.fait_le + "T00:00:00").toLocaleDateString("fr-FR") +
          " · depuis : " + nb(e.km_depuis, 0) + " km, " + e.jours_depuis + " j" + (e.etat !== "du" && e.reste ? " · reste " + e.reste : "")));
        if (e.historique && e.historique.length > 1) {
          info.appendChild(el("div", "spt-histo", "Avant : " + e.historique.slice(1).map((h) =>
            new Date(h.fait_le + "T00:00:00").toLocaleDateString("fr-FR") + (h.km != null ? " (" + nb(h.km, 0) + " km)" : "")).join(" · ")));
        }
        l.appendChild(info);
        const a2 = el("div", "actions");
        const bt = (txt, titre, fn, cls) => { const b = el("button", "spt-bt-txt" + (cls ? " " + cls : ""), txt); b.type = "button"; b.title = titre; b.addEventListener("click", fn); a2.appendChild(b); };
        bt("Fait", "Fait aujourd'hui : le compteur repart de zéro", async () => {
          const dd = await envoiMateriel("/api/sport/entretiens/" + e.id + "/fait", "POST", {}, "Refusé.");
          if (dd) { message("« " + e.nom + " » noté fait aujourd'hui (" + nb(dd.km, 0) + " km depuis la fois d'avant).", "ok"); chargerMateriel(); }
        }, e.etat === "du" ? "plein" : "");
        bt("Modifier", "Changer la fréquence", async () => {
          const km = prompt("Tous les combien de km ? (vide = pas de seuil en km)", e.tous_km != null ? e.tous_km : "");
          if (km === null) return;
          const j = prompt("Tous les combien de jours ? (vide = pas de seuil en jours)", e.tous_jours != null ? e.tous_jours : "");
          if (j === null) return;
          const dd = await envoiMateriel("/api/sport/entretiens/" + e.id, "PATCH", { tous_km: km.trim() || null, tous_jours: j.trim() || null }, "Modification refusée.");
          if (dd) chargerMateriel();
        });
        bt("Supprimer", "Supprimer l'entretien (corbeille)", async () => {
          if (!confirm("Supprimer l'entretien « " + e.nom + " » ? (Récupérable 30 jours dans la corbeille.)")) return;
          try { const r = await fetch("/api/sport/entretiens/" + e.id, { method: "DELETE" }); if (!r.ok) throw new Error(); chargerMateriel(); }
          catch (er) { message("Échec de la suppression.", "err"); }
        });
        l.appendChild(a2);
        sous.appendChild(l);
      });
      row.appendChild(sous);
      bloc.appendChild(row);
    });
    z.appendChild(bloc);
  }

  function jauge(parent, m) {
    if (!m.alerte_km) return;
    const pct = Math.min(100, m.km_total / m.alerte_km * 100);
    const j = el("div", "spt-jauge"); const s = el("span");
    s.style.width = pct + "%";
    s.style.background = m.etat === "a_changer" ? "#e66767" : m.etat === "bientot" ? "#c98500" : "#199e70";
    j.appendChild(s); parent.appendChild(j);
    const txt = m.etat === "a_changer" ? "⚠ Usure atteinte : pense à remplacer" : m.etat === "bientot" ? "▲ Bientôt en fin de vie (plus de 90 %)" : "✓ " + nb(m.alerte_km - m.km_total, 0) + " km restants avant l'alerte";
    parent.appendChild(el("div", "meta", txt));
  }

  async function envoiMateriel(url, methode, corps, erreur) {
    try {
      const r = await fetch(url, { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) });
      const dd = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof dd.detail === "string" ? dd.detail : "");
      return dd;
    } catch (e) { message(erreur + (e.message ? " " + e.message : ""), "err"); return null; }
  }

  async function majMateriel(id, champs) {
    try {
      const r = await fetch("/api/sport/materiel/" + id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(champs) });
      const dd = await r.json();
      if (!r.ok) throw new Error(dd.detail || "");
      chargerMateriel();
    } catch (e) { message("Mise à jour refusée." + (e.message ? " " + e.message : ""), "err"); }
  }

  // ---------- Branchements ----------
  $("spt-importer").addEventListener("click", () => $("spt-fichiers").click());
  $("spt-fichiers").addEventListener("change", () => importer($("spt-fichiers").files));
  $("spt-btn-reglages").addEventListener("click", () => {
    const r = $("spt-reglages");
    const ouvert = r.style.display === "flex";
    r.style.display = ouvert ? "none" : "flex";
    if (!ouvert) chargerReglages();
  });
  $("spt-reg-save").addEventListener("click", sauverReglages);
  $("spt-filtre").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    etat.filtre = b.getAttribute("data-f");
    $("spt-filtre").querySelectorAll("button").forEach((x) => x.classList.toggle("actif", x === b));
    chargerListe();
  }));
  $("spt-onglets").querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => afficherVue(b.getAttribute("data-v"))));
  let minuterie = null;
  window.addEventListener("resize", () => {
    clearTimeout(minuterie);
    minuterie = setTimeout(() => {
      const zg = document.querySelector("#spt-detail .spt-graphes");
      if (zg && etat.detail && etat.vue === "seances") dessinerGraphes(zg, etat.detail);
      if (etat.vue === "tendances" && etat.tendances) rendreTendances($("spt-vue-tendances"), etat.tendances);
      if (etat.vue === "records" && etat.recordsData) rendreRecords($("spt-vue-records"), etat.recordsData);
    }, 200);
  });

  // Utilisé par l'import automatique pour afficher les nouvelles séances.
  window.HubSport = { rafraichir: chargerListe };

  Hub.auChargement("sante", chargerListe);
})();
