/* session.js — bouton de déconnexion. */
// Deconnexion : supprime la session cote serveur puis renvoie vers /login.
(function () {
  var b = document.getElementById("btn-logout");
  if (!b) return;
  b.addEventListener("click", async function () {
    try { await fetch("/api/auth/logout", { method: "POST" }); }
    catch (e) { /* on redirige quand meme */ }
    location.href = "/login";
  });
})();
