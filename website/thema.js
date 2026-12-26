// Darstellung Auto/Hell/Dunkel. Auto folgt dem System; die Wahl bleibt nur in diesem Browser (localStorage).
(function () {
  var wurzel = document.documentElement, en = wurzel.lang === "en";
  function wahl() { try { return localStorage.getItem("thema") || "auto"; } catch (e) { return "auto"; } }
  function setzen(w) {
    if (w === "hell" || w === "dunkel") wurzel.setAttribute("data-thema", w); else { w = "auto"; wurzel.removeAttribute("data-thema"); }
    document.querySelectorAll(".thema button").forEach(function (k) { k.setAttribute("aria-pressed", String(k.dataset.wahl === w)); });
  }
  setzen(wahl());                                          // vor dem ersten Zeichnen, sonst blitzt die Seite hell auf
  function einbauen(ziel) {
    var g = document.createElement("div");
    g.className = "thema"; g.setAttribute("role", "group"); g.setAttribute("aria-label", en ? "Appearance" : "Darstellung");
    [["auto", "Auto"], ["hell", en ? "Light" : "Hell"], ["dunkel", en ? "Dark" : "Dunkel"]].forEach(function (p) {
      var k = document.createElement("button");
      k.type = "button"; k.dataset.wahl = p[0]; k.textContent = p[1];
      k.onclick = function () {
        try { if (p[0] === "auto") localStorage.removeItem("thema"); else localStorage.setItem("thema", p[0]); } catch (e) {}
        setzen(p[0]);
      };
      g.appendChild(k);
    });
    ziel.appendChild(g);
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-themenwahl], header nav:not(.nav), .site-header .wrap, .site-footer .wrap").forEach(einbauen);
    setzen(wahl());
    // Sprachwechsel bleibt an derselben Stelle der Seite
    document.querySelectorAll(".sprache a").forEach(function (a) {
      var ziel = a.getAttribute("href");
      a.addEventListener("click", function () { a.setAttribute("href", ziel + location.search + location.hash); });
    });
  });
  // Seitenaufruf zählen: nur der Pfad, ohne Cookie und ohne Kennung (zaehler/index.php)
  if (/^(www\.)?telrise\.de$/.test(location.hostname) && !navigator.webdriver && navigator.sendBeacon)
    navigator.sendBeacon("/zaehler/", location.pathname.replace(/index\.html$/, ""));
  window.addEventListener("storage", function (e) { if (e.key === "thema") setzen(wahl()); });
})();
