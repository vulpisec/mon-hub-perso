/* =========================================================
   MODULE DOCUMENTS — dossiers, sous-dossiers et fichiers
   ========================================================= */
(function () {
  const $ = (id) => document.getElementById(id);

  // Dossier actuellement ouvert. null = on est a la racine (« Coffre »).
  let courantId = null;
  let fichiersCourants = [];   // fichiers du dossier ouvert (navigation dans l'aperçu)
  let apercuIndex = -1;        // fichier affiché dans l'aperçu (-1 = fermé)

  // ---- Petits utilitaires ----
  function tailleLisible(o) {
    if (o < 1024) return o + " o";
    if (o < 1024 * 1024) return (o / 1024).toFixed(0) + " Ko";
    return (o / (1024 * 1024)).toFixed(1) + " Mo";
  }
  function extension(nom) {
    const p = (nom || "").split(".");
    return p.length > 1 ? p.pop().slice(0, 4).toUpperCase() : "FIC";
  }
  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function message(texte, type) {
    const z = $("doc-msg");
    z.textContent = texte || "";
    z.className = "doc-msg" + (type ? " " + type : "");
  }
  function compteDossier(d) {
    const parts = [];
    if (d.nb_sous) parts.push(d.nb_sous + (d.nb_sous > 1 ? " dossiers" : " dossier"));
    if (d.nb_fichiers) parts.push(d.nb_fichiers + (d.nb_fichiers > 1 ? " fichiers" : " fichier"));
    return parts.length ? parts.join(" · ") : "vide";
  }

  // ---- Affichage du fil d'Ariane ----
  function renduFil(crumbs) {
    // crumbs : [{id, nom}], le dernier = dossier courant. id null = racine.
    const fil = $("doc-fil");
    fil.innerHTML = "";
    crumbs.forEach((c, i) => {
      if (i > 0) {
        const s = document.createElement("span");
        s.className = "sep";
        s.textContent = "›";
        fil.appendChild(s);
      }
      const el = document.createElement("span");
      const dernier = i === crumbs.length - 1;
      el.className = "crumb" + (dernier ? " current" : "");
      el.textContent = c.nom;
      if (!dernier) {
        el.addEventListener("click", () => { courantId = c.id; rafraichir(); });
      }
      fil.appendChild(el);
    });
  }

  // ---- Affichage des dossiers (grille) ----
  function renduFolders(dossiers) {
    const g = $("doc-folders");
    g.innerHTML = "";
    dossiers.forEach((d) => {
      const el = document.createElement("div");
      el.className = "folder";
      el.innerHTML =
        '<div class="fdel" title="Supprimer ce dossier">✕</div>' +
        '<div class="fic"></div>' +
        '<div class="fname">' + esc(d.nom) + "</div>" +
        '<div class="fcount">' + compteDossier(d) + "</div>";
      el.addEventListener("click", () => { courantId = d.id; rafraichir(); });
      el.querySelector(".fdel").addEventListener("click", (ev) => {
        ev.stopPropagation();
        supprimerDossier(d);
      });
      g.appendChild(el);
    });
  }

  // ---- Affichage des fichiers (liste) ----
  function renduFichiers(fichiers) {
    const zone = $("doc-files");
    fichiersCourants = fichiers || [];
    if (!fichiers || fichiers.length === 0) { zone.innerHTML = ""; return; }
    let html = '<div class="file-list" style="margin-top:12px">';
    fichiers.forEach((f, i) => {
      const date = new Date(f.created_at).toLocaleDateString("fr-FR");
      html +=
        '<div class="file-row">' +
          '<button type="button" class="file-ouvrir" data-ap="' + i + '" title="Aperçu">' +
            '<span class="ic">' + esc(extension(f.nom)) + "</span>" +
            '<span class="file-txt">' +
              '<span class="fnm">' + esc(f.nom) + "</span>" +
              '<span class="fmt">' + tailleLisible(f.taille) + " · ajouté le " + date + "</span>" +
            "</span>" +
          "</button>" +
          '<div class="acts">' +
            '<a class="icon-btn" title="Télécharger" href="/api/fichiers/' + f.id + '/download">⬇</a>' +
            '<button class="icon-btn danger" title="Supprimer" data-del="' + f.id + '">✕</button>' +
          "</div>" +
        "</div>";
    });
    html += "</div>";
    zone.innerHTML = html;
    zone.querySelectorAll("[data-del]").forEach((b) => {
      b.addEventListener("click", () => supprimerFichier(b.getAttribute("data-del")));
    });
    zone.querySelectorAll("[data-ap]").forEach((b) => {
      b.addEventListener("click", () => ouvrirApercu(+b.getAttribute("data-ap")));
    });
  }

  // ---- Aperçu d'un fichier (fenêtre par-dessus la page) ----
  // Mêmes listes que le serveur (documents.py) : le reste se télécharge.
  const AP_IMAGE = ["jpg", "jpeg", "png", "webp", "gif", "bmp"];
  const AP_AUDIO = ["mp3", "m4a", "ogg", "wav"];
  const AP_VIDEO = ["mp4", "webm", "mov"];
  const AP_TEXTE = ["txt", "md", "csv", "json", "log", "xml", "yml", "yaml", "ini", "conf", "cfg",
    "py", "sh", "js", "css", "html", "htm", "svg", "sql", "toml", "env"];
  const TEXTE_MAX = 300 * 1024;   // au-delà, seul le début est affiché

  function typeApercu(nom) {
    const p = (nom || "").toLowerCase().split(".");
    const e = p.length > 1 ? p.pop() : "";
    if (e === "pdf") return "pdf";
    if (AP_IMAGE.includes(e)) return "image";
    if (AP_AUDIO.includes(e)) return "audio";
    if (AP_VIDEO.includes(e)) return "video";
    if (AP_TEXTE.includes(e)) return "texte";
    return null;
  }

  function ouvrirApercu(i) {
    const f = fichiersCourants[i];
    if (!f) return;
    apercuIndex = i;
    const url = "/api/fichiers/" + f.id + "/apercu";
    const type = typeApercu(f.nom);
    $("ap-nom").textContent = f.nom;
    $("ap-meta").textContent = tailleLisible(f.taille) + " · " + (i + 1) + " / " + fichiersCourants.length;
    $("ap-dl").href = "/api/fichiers/" + f.id + "/download";
    $("ap-onglet").href = url;
    $("ap-onglet").hidden = !type;
    $("ap-prec").disabled = i === 0;
    $("ap-suiv").disabled = i === fichiersCourants.length - 1;
    const c = $("ap-corps");
    c.innerHTML = "";
    c.className = "apercu-corps" + (type ? " " + type : "");
    if (type === "pdf") {
      // Les navigateurs de téléphone (Chrome Android) n'affichent pas les PDF intégrés.
      if (navigator.pdfViewerEnabled === false) {
        c.innerHTML = '<div class="apercu-info">Ce navigateur n\'affiche pas les PDF dans la page.<br>' +
          '<a class="inv-add" href="' + url + '" target="_blank" rel="noopener">Ouvrir le PDF</a></div>';
      } else {
        const fr = document.createElement("iframe");
        fr.src = url; fr.title = f.nom;
        c.appendChild(fr);
      }
    } else if (type === "image") {
      const im = document.createElement("img");
      im.src = url; im.alt = f.nom;
      c.appendChild(im);
    } else if (type === "audio" || type === "video") {
      const m = document.createElement(type);
      m.src = url; m.controls = true; m.preload = "metadata";
      if (type === "video") m.playsInline = true;
      c.appendChild(m);
    } else if (type === "texte") {
      const pre = document.createElement("pre");
      pre.textContent = "Chargement…";
      c.appendChild(pre);
      fetch(url).then((r) => { if (!r.ok) throw new Error(); return r.text(); }).then((t) => {
        if (apercuIndex !== i) return;
        pre.textContent = t.length > TEXTE_MAX ? t.slice(0, TEXTE_MAX) + "\n\n[… fichier tronqué : télécharge-le pour tout voir]" : (t || "(fichier vide)");
      }).catch(() => { pre.textContent = "Impossible d'afficher ce fichier."; });
    } else {
      c.innerHTML = '<div class="apercu-info">Pas d\'aperçu pour ce format (' + esc(extension(f.nom)) + ").<br>" +
        '<a class="inv-add" href="/api/fichiers/' + f.id + '/download">⬇ Télécharger</a></div>';
    }
    $("doc-apercu").hidden = false;
    document.body.classList.add("apercu-ouvert");
  }

  function fermerApercu() {
    if (apercuIndex < 0) return;
    apercuIndex = -1;
    $("doc-apercu").hidden = true;
    $("ap-corps").innerHTML = "";        // arrête une vidéo ou un son en cours
    document.body.classList.remove("apercu-ouvert");
  }

  // ---- Rafraichir l'affichage selon le dossier courant ----
  async function rafraichir() {
    message("");
    if (courantId === null) {
      // Racine : on n'affiche que des dossiers, pas de fichiers ni de téléversement.
      renduFil([{ id: null, nom: "Coffre" }]);
      $("btn-televerser").style.display = "none";
      $("btn-nouveau-dossier").textContent = "＋ Nouveau dossier";
      $("doc-files").innerHTML = "";
      try {
        const rep = await fetch("/api/dossiers");
        const dossiers = await rep.json();
        renduFolders(dossiers);
        if (dossiers.length === 0) {
          $("doc-folders").innerHTML =
            '<div class="empty" style="grid-column:1/-1">Aucun dossier pour l\'instant. Crée ton premier dossier ci-dessous.</div>';
        }
        $("doc-sub").textContent = dossiers.length + (dossiers.length > 1 ? " dossiers" : " dossier");
      } catch (e) {
        message("Impossible de charger les dossiers.", "err");
      }
    } else {
      // Dans un dossier : sous-dossiers + fichiers + téléversement possible.
      $("btn-televerser").style.display = "";
      $("btn-nouveau-dossier").textContent = "＋ Nouveau sous-dossier";
      try {
        const rep = await fetch("/api/dossiers/" + courantId + "/contenu");
        if (!rep.ok) throw new Error();
        const data = await rep.json();
        renduFil([{ id: null, nom: "Coffre" }].concat(
          data.chemin.map((c) => ({ id: c.id, nom: c.nom }))
        ));
        renduFolders(data.sous_dossiers);
        renduFichiers(data.fichiers);
        if (data.sous_dossiers.length === 0 && data.fichiers.length === 0) {
          $("doc-folders").innerHTML =
            '<div class="empty" style="grid-column:1/-1">Dossier vide. Ajoute un sous-dossier ou téléverse un fichier.</div>';
        }
        const n = data.sous_dossiers.length + data.fichiers.length;
        $("doc-sub").textContent = n + (n > 1 ? " éléments" : " élément");
      } catch (e) {
        // Le dossier a peut-etre ete supprime : on revient a la racine.
        courantId = null;
        message("Ce dossier n'existe plus.", "err");
        rafraichir();
      }
    }
  }

  // ---- Actions ----
  async function creerDossier() {
    const racine = courantId === null;
    const nom = prompt(racine ? "Nom du nouveau dossier :" : "Nom du nouveau sous-dossier :");
    if (!nom || !nom.trim()) return;
    try {
      const rep = await fetch("/api/dossiers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nom: nom.trim(), parent_id: courantId }),
      });
      if (!rep.ok) throw new Error();
      await rafraichir();
      message("Dossier « " + nom.trim() + " » créé.", "ok");
    } catch (e) {
      message("Échec de la création du dossier.", "err");
    }
  }

  async function supprimerDossier(d) {
    if (!confirm("Supprimer « " + d.nom + " » ainsi que tout son contenu (sous-dossiers et fichiers) ? Il ira à la corbeille (restaurable 30 jours, dans Réglages, page Corbeille).")) return;
    try {
      const rep = await fetch("/api/dossiers/" + d.id, { method: "DELETE" });
      if (rep.status === 409) { message((await rep.json()).detail, "err"); return; }
      if (!rep.ok) throw new Error();
      await rafraichir();
      message("Dossier supprimé.", "ok");
    } catch (e) {
      message("Échec de la suppression.", "err");
    }
  }

  async function televerser(fichiers) {
    if (courantId === null || !fichiers || fichiers.length === 0) return;
    let ok = 0, ko = 0;
    for (const file of fichiers) {
      message("Envoi de « " + file.name + " »…", null);
      try {
        const form = new FormData();
        form.append("file", file);
        const rep = await fetch("/api/dossiers/" + courantId + "/fichiers", { method: "POST", body: form });
        if (!rep.ok) throw new Error();
        ok++;
      } catch (e) { ko++; }
    }
    await rafraichir();
    if (ko === 0) message(ok + " fichier(s) envoyé(s).", "ok");
    else message(ok + " envoyé(s), " + ko + " en échec.", "err");
  }

  async function supprimerFichier(id) {
    if (!confirm("Supprimer ce fichier ? Il ira à la corbeille (restaurable 30 jours).")) return;
    try {
      const rep = await fetch("/api/fichiers/" + id, { method: "DELETE" });
      if (!rep.ok) throw new Error();
      await rafraichir();
      message("Fichier supprimé.", "ok");
    } catch (e) {
      message("Échec de la suppression.", "err");
    }
  }

  // ---- Branchements ----
  $("ap-fermer").addEventListener("click", fermerApercu);
  $("ap-prec").addEventListener("click", () => ouvrirApercu(apercuIndex - 1));
  $("ap-suiv").addEventListener("click", () => ouvrirApercu(apercuIndex + 1));
  $("doc-apercu").addEventListener("click", (e) => { if (e.target === $("doc-apercu")) fermerApercu(); });
  document.addEventListener("keydown", (e) => {
    if (apercuIndex < 0) return;
    if (e.key === "Escape") fermerApercu();
    else if (e.key === "ArrowLeft" && apercuIndex > 0) ouvrirApercu(apercuIndex - 1);
    else if (e.key === "ArrowRight" && apercuIndex < fichiersCourants.length - 1) ouvrirApercu(apercuIndex + 1);
  });
  $("btn-nouveau-dossier").addEventListener("click", creerDossier);
  $("btn-televerser").addEventListener("click", () => $("doc-input-fichier").click());
  $("doc-input-fichier").addEventListener("change", (e) => {
    televerser(e.target.files);
    e.target.value = ""; // permet de re-choisir le meme fichier ensuite
  });

  // Accès depuis la recherche globale : ouvrir un dossier (et l'aperçu d'un fichier).
  window.HubDocuments = {
    rafraichir: function () { return rafraichir(); },
    ouvrir: async function (dossierId, fichierId) {
      courantId = dossierId;
      await rafraichir();
      if (fichierId != null) {
        const i = fichiersCourants.findIndex((f) => String(f.id) === String(fichierId));
        if (i >= 0) ouvrirApercu(i);
      }
    },
  };

  // Chargé à la première ouverture du secteur.
  Hub.auChargement("notes", rafraichir);
})();
