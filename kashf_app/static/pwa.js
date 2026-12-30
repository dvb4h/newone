/* تثبيت المنصة كتطبيق (PWA) */
(function () {
  if ("serviceWorker" in navigator) addEventListener("load", function () { navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {}); });
  var ev = null;
  function btn() { return document.getElementById("pwaBtn"); }
  addEventListener("beforeinstallprompt", function (e) { e.preventDefault(); ev = e; var b = btn(); if (b) b.hidden = false; });
  addEventListener("appinstalled", function () { ev = null; var b = btn(); if (b) b.hidden = true; });
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("#pwaBtn"); if (!b || !ev) return;
    ev.prompt(); ev.userChoice.finally(function () { ev = null; b.hidden = true; });
  });
  document.addEventListener("DOMContentLoaded", function () { var b = btn(); if (b && ev) b.hidden = false; });
})();
