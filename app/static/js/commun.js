/* =========================================================
   commun.js — chargé en premier par index.html.
   1) Hub.auChargement(secteur, fonction) : lance la fonction d'un module
      à la première visite de sa catégorie (tout de suite si elle est déjà
      affichée). Une catégorie jamais ouverte ne fait donc aucune requête.
   2) Hub.ouvrirSecteur(secteur, idCible) : va à la catégorie, sur la page
      qui contient la carte (accueil, recherche, Navi). Voir navigation.js.
   3) Hub.message(texte, erreur) : petit message en bas de l'écran.
   4) Lectures de /api/ (lot 45) : redemandées une fois si le hub redémarre ou si le réseau
      coupe ; session expirée : dite en clair, sans quitter la page (une saisie serait perdue).
   Lot 42 : les secteurs repliables sont remplacés par le menu de gauche ;
   leur ancien état ouvert/fermé n'est plus gardé.
   ========================================================= */
(function () {
  "use strict";
  try { localStorage.removeItem("hub-secteurs-v1"); } catch (e) { /* stockage indisponible */ }

  function lancer(fn, secteur) {
    try {
      var r = fn();
      if (r && typeof r.catch === "function") r.catch(function (e) { console.error("Chargement " + secteur, e); });
    } catch (e) { console.error("Chargement " + secteur, e); }
  }

  // Affiche la bonne page, puis met brièvement la carte visée en évidence.
  function ouvrirSecteur(secteur, cibleId) {
    if (!window.HubNav) return;
    window.HubNav.aller(secteur, null, cibleId);
    var cible = cibleId && document.getElementById(cibleId);
    if (!cible) return;
    cible.classList.remove("hub-repere");
    void cible.offsetWidth;            // relance l'animation si elle vient d'avoir lieu
    cible.classList.add("hub-repere");
  }

  var minuterie = null;
  function message(texte, erreur) {
    var z = document.getElementById("hub-message");
    if (!z) return;
    z.textContent = texte;
    z.classList.toggle("err", !!erreur);
    z.hidden = false;
    clearTimeout(minuterie);
    minuterie = setTimeout(function () { z.hidden = true; }, erreur ? 5000 : 2600);
  }

  // Lot 40 : recherche d'aliments en deux temps. Les aliments de base (CIQUAL, dans le hub) sont
  // rendus tout de suite, puis la liste complète avec les produits du commerce (Open Food Facts,
  // plusieurs secondes parfois). afficher(liste, fini) est appelée une ou deux fois ; la liste
  // complète commence toujours par les aliments déjà affichés, dans le même ordre.
  async function chercherAliments(q, afficher) {
    var url = "/api/aliments/recherche?q=" + encodeURIComponent(q) + "&source=";
    function lire(source) {
      return fetch(url + source).then(function (r) { if (!r.ok) throw new Error("recherche"); return r.json(); });
    }
    var enLigne = lire("off").catch(function () { return null; });
    var local = await lire("local").catch(function () { return []; });
    if (local.length) afficher(local, false);
    var suite = await enLigne;
    if (!suite && !local.length) throw new Error("recherche");
    afficher(local.concat(suite || []), true);
  }

  var demander = window.fetch.bind(window);
  var passagere = function (r) { return r.status === 502 || r.status === 504 || (r.status === 503 && r.headers.has("Retry-After")); };
  window.fetch = async function (url, options) {
    if (typeof url !== "string" || url.indexOf("/api/") !== 0) return demander(url, options);
    var lecture = !options || !options.method || options.method.toUpperCase() === "GET";
    var r = null;
    try { r = await demander(url, options); }
    catch (e) { if (!lecture || (e && e.name === "AbortError")) throw e; }
    if (lecture && (!r || passagere(r))) {
      await new Promise(function (ok) { setTimeout(ok, 1500); });
      r = await demander(url, options);
    }
    if (r.status === 401 && url.indexOf("/api/auth/") !== 0) message("Ta session a expiré. Recharge la page (F5) pour te reconnecter.", true);
    return r;
  };

  window.Hub = {
    chercherAliments: chercherAliments,
    ouvrirSecteur: ouvrirSecteur,
    message: message,
    auChargement: function (secteur, fn) {
      var d = document.querySelector('details.secteur[data-secteur="' + secteur + '"]');
      if (!d || d.open) { lancer(fn, secteur); return; }
      var surOuverture = function () {
        if (!d.open) return;
        d.removeEventListener("toggle", surOuverture);
        lancer(fn, secteur);
      };
      d.addEventListener("toggle", surOuverture);
    },
  };
})();
