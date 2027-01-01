/* navi_tout.js — bouton « Claude gère tout Navi » (lot 79), partagé par le hub et le téléphone.
   API : /api/navi/tout. Allumer demande deux gestes : ce qui part est écrit avant le deuxième.
   Prévient le reste de la page par l'évènement « hub:tout ». Styles : css/navi_tout.css. */
(function () {
  "use strict";
  const zone = document.getElementById("navi-tout");
  if (!zone) return;
  let etat = null, ouvert = false, occupe = false, dit = "", erreur = false;

  function el(tag, cls, texte) { const e = document.createElement(tag); if (cls) e.className = cls; if (texte != null) e.textContent = texte; return e; }
  function bouton(texte, cls, action) { const b = el("button", cls, texte); b.type = "button"; b.disabled = occupe; b.addEventListener("click", action); return b; }
  const dollars = (n) => Number(n).toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";

  async function appel(corps) {
    let r;
    try { r = await fetch("/api/navi/tout", corps && { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps) }); }
    catch (e) { throw new Error("Hub injoignable (VPN actif ?)"); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Le hub a répondu " + r.status + ".");
    return d;
  }

  async function regler(actif) {
    occupe = true; erreur = false; dit = actif ? "Essai de la clé d'API…" : "";
    dessiner();
    try {
      etat = await appel({ actif: actif });
      ouvert = false;
      dit = actif ? "" : "Tes réglages d'avant sont revenus.";
    } catch (e) { dit = e.message; erreur = true; }
    occupe = false;
    dessiner();
    if (!erreur) document.dispatchEvent(new CustomEvent("hub:tout"));
  }

  function dessiner() {
    zone.textContent = "";
    zone.className = "nt" + (etat.actif ? " actif" : "");
    const ligne = el("div", "nt-ligne"), texte = el("div", "nt-texte");
    texte.appendChild(el("b", null, etat.actif ? "Claude gère tout Navi" : "Laisser Claude gérer tout Navi"));
    texte.appendChild(el("span", null, etat.actif ? etat.modele + " · " + dollars(etat.mois.cout) + " ce mois-ci, plafond " + dollars(etat.plafond)
      : "Plus rapide, sans ton PC de jeu"));
    ligne.appendChild(texte);
    if (etat.actif) ligne.appendChild(bouton("Éteindre", "nt-btn doux", () => regler(false)));
    else if (!ouvert) ligne.appendChild(bouton("Allumer…", "nt-btn", () => { ouvert = true; dit = ""; dessiner(); zone.querySelector(".nt-oui").focus(); }));
    zone.appendChild(ligne);
    if (ouvert && !etat.actif) {
      const plus = el("div", "nt-plus");
      plus.appendChild(el("p", null, "La conversation, les mails, les messages, les fiches de contact, l'argent, le menu, le récap et la veille passeront par l'API de Claude."));
      plus.appendChild(el("p", null, "Ce que Navi lit partira chez Anthropic : tes comptes, ton agenda du travail, tes notes, même privées, et les mails et messages de tes proches. Les photos et les mots de passe restent chez toi."));
      plus.appendChild(el("p", null, "L'API se paie à part, dans la limite de " + dollars(etat.plafond) + " par mois. En éteignant, tu retrouves tes réglages d'avant."));
      const choix = el("div", "nt-choix");
      choix.append(bouton("Allumer, tout envoyer à Claude", "nt-btn nt-oui", () => regler(true)), bouton("Annuler", "nt-btn doux", () => { ouvert = false; dit = ""; dessiner(); }));
      plus.appendChild(choix);
      zone.appendChild(plus);
    }
    const probleme = etat.actif && (etat.manque || etat.panne);
    if (probleme) zone.appendChild(el("p", "nt-dit err", probleme));
    if (dit) { const p = el("p", "nt-dit" + (erreur ? " err" : ""), dit); p.setAttribute("role", erreur ? "alert" : "status"); zone.appendChild(p); }
  }

  async function charger() {
    if (occupe || ouvert) return;
    try { etat = await appel(); } catch (e) { return; }       // le reste de la page dit déjà que le hub ne répond pas
    if (occupe || ouvert) return;
    dessiner();
  }

  window.HubTout = { charger: charger };
  if (window.Hub && window.Hub.auChargement) window.Hub.auChargement("navi", charger);
})();
