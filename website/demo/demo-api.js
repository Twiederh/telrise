// Demo der Telrise-Oberfläche ohne Server: beantwortet Abfragen aus window.DEMO_DATEN (daten-*.js).
// Lesen liefert die aufgezeichneten Antworten, Ändern wird nicht gespeichert (Hinweis unten rechts).
(() => {
  const D = window.DEMO_DATEN || {};
  const echt = window.fetch.bind(window);
  const API = /^\/(api|client|auth|hooks|login|logout)(\/|$|\?)/;

  let toastZeit = null;
  function hinweis(text) {
    let t = document.getElementById("demo-toast");
    if (!t) {
      t = document.createElement("div");
      t.id = "demo-toast";
      document.body.appendChild(t);
    }
    t.textContent = text;
    t.classList.add("zeigen");
    clearTimeout(toastZeit);
    toastZeit = setTimeout(() => t.classList.remove("zeigen"), 3200);
  }
  window.demoHinweis = hinweis;

  function suchen(pfad) {
    if (D[pfad]) return D[pfad];
    const ohne = pfad.split("?")[0];
    if (D[ohne]) return D[ohne];
    const k = Object.keys(D).find(x => x.split("?")[0] === ohne);
    return k ? D[k] : null;
  }

  function antwort(status, body) {
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }

  window.fetch = async (eingabe, opt = {}) => {
    const url = new URL(typeof eingabe === "string" ? eingabe : eingabe.url, location.href);
    const pfad = url.pathname + url.search;
    if (url.origin !== location.origin || !API.test(pfad)) return echt(eingabe, opt);
    const methode = (opt.method || (eingabe.method) || "GET").toUpperCase();
    await new Promise(r => setTimeout(r, 60));
    if (methode !== "GET") {
      hinweis("Demo: Änderungen werden nicht gespeichert.");
      return antwort(200, { ok: true, demo: true, gesendet: true });
    }
    const r = suchen(pfad);
    if (r) return antwort(r.status, JSON.parse(JSON.stringify(r.body)));
    return antwort(200, { ok: false, error: "In der Demo nicht verfügbar." });
  };

  // Hochladen über XMLHttpRequest (Firmware, Sicherungen): nicht in der Demo
  const xOpen = XMLHttpRequest.prototype.open, xSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u, ...r) { this._demo = API.test(new URL(u, location.href).pathname); return xOpen.call(this, m, u, ...r); };
  XMLHttpRequest.prototype.send = function (b) {
    if (!this._demo) return xSend.call(this, b);
    hinweis("Demo: Hochladen ist nicht möglich.");
    setTimeout(() => { try { this.abort(); } catch (e) { /* egal */ } }, 0);
  };

  // Abspielen und Herunterladen gibt es nicht
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    if (API.test(new URL(this.currentSrc || this.src || location.href, location.href).pathname)) {
      hinweis("Demo: Ansagen und Aufnahmen lassen sich hier nicht abspielen.");
      return Promise.resolve();
    }
    return play.call(this);
  };
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    const u = new URL(a.getAttribute("href"), location.href);
    if (u.origin === location.origin && API.test(u.pathname)) {
      e.preventDefault();
      hinweis("Demo: Herunterladen ist nicht möglich.");
    }
  }, true);
  // Sicherheitsabfragen (Löschen, Neustart) beantworten wir mit Ja: es passiert ohnehin nichts
  window.confirm = () => true;
  window.alert = (t) => hinweis(String(t));

  // Leiste oben
  document.addEventListener("DOMContentLoaded", () => {
    const b = document.createElement("div");
    b.id = "demo-leiste";
    const hier = location.pathname.includes("/benutzer/") ? "benutzer" : "verwaltung";
    b.innerHTML = `<b>Telrise Demo</b><span>Fiktive Daten · Änderungen werden nicht gespeichert</span>
      <nav><a href="../verwaltung/" class="${hier === "verwaltung" ? "an" : ""}">Ansicht Administrator</a>
      <a href="../benutzer/" class="${hier === "benutzer" ? "an" : ""}">Ansicht Benutzer</a>
      <a href="../../">Zur Produktseite</a></nav>`;
    document.body.prepend(b);
  });
})();
