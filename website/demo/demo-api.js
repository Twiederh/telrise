// Demo der Telrise-Oberfläche ohne Server: beantwortet Abfragen aus window.DEMO_DATEN (daten-*.js).
// Lesen liefert die aufgezeichneten Antworten, Ändern wird nicht gespeichert (Hinweis unten rechts).
(() => {
  // Zeitpunkte um ganze Tage bis heute verschieben, damit Termine und Sicherungen nicht veralten
  const STAND = window.DEMO_STAND || 0, TAGE = Math.max(0, Math.floor((Date.now() / 1000 - STAND) / 86400));
  const iso = /^\d{4}-\d\d-\d\d([T ]\d\d:\d\d)/;
  const p2 = (n) => String(n).padStart(2, "0");
  const heute = (w) => {
    if (typeof w === "number") return Math.abs(w - STAND) < 100 * 86400 ? w + TAGE * 86400 : w;
    if (typeof w === "string" && iso.test(w)) {
      const t = new Date(w.slice(0, 10) + "T12:00:00");
      t.setDate(t.getDate() + TAGE);
      return `${t.getFullYear()}-${p2(t.getMonth() + 1)}-${p2(t.getDate())}${w.slice(10)}`;
    }
    if (Array.isArray(w)) return w.map(heute);
    if (w && typeof w === "object") return Object.fromEntries(Object.entries(w).map(([k, v]) => [k, heute(v)]));
    return w;
  };
  // Sprache: ?lang=en, sonst deutsch; i18n.js übersetzt die Oberfläche, hier die Beispieldaten
  const SPRACHE = window.DEMO_SPRACHE = new URLSearchParams(location.search).get("lang") === "en" ? "en" : "de";
  const mitSprache = (u, s = SPRACHE) => { if (s === "de") u.searchParams.delete("lang"); else u.searchParams.set("lang", s); return u; };
  window.demoSprache = (s) => { location.href = mitSprache(new URL(location.href), s); };
  const EN = window.DEMO_EN || { daten: {}, teile: {} };
  const englisch = (w) => {
    if (typeof w === "string") return EN.daten[w] || Object.entries(EN.teile).reduce((t, [de, en]) => t.replaceAll(de, en), w);
    if (Array.isArray(w)) return w.map(englisch);
    if (w && typeof w === "object") return Object.fromEntries(Object.entries(w).map(([k, v]) => [k, englisch(v)]));
    return w;
  };
  window.demoText = (t) => SPRACHE === "en" ? englisch(t) : t;
  const daten = heute(window.DEMO_DATEN || {}), D = SPRACHE === "en" ? englisch(daten) : daten;
  // Links der Webinare führen auf die nachgestellte Teilnehmerseite
  const webinar = (w) => typeof w === "string" ? w.replaceAll("https://telefon.muster-partner.example/client/v1/webinar/", mitSprache(new URL("../webinar/", location.href.split(/[?#]/)[0])).href)
    : Array.isArray(w) ? w.map(webinar) : w && typeof w === "object" ? Object.fromEntries(Object.entries(w).map(([k, v]) => [k, webinar(v)])) : w;
  for (const p of ["/api/videokonferenz", "/api/reservierung"]) if (D[p]) D[p] = webinar(D[p]);
  const ansagen = D["/api/voicemail-ansagen"];
  if (SPRACHE === "en" && ansagen) ansagen.body.stimme = "en_sulafat";      // in der englischen Demo spricht die englische Stimme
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
      if (pfad.startsWith("/api/plugins") || methode === "POST" && pfad.startsWith("/api/dienste")) return antwort(200, { ok: false, error: "Demo: Änderungen werden nicht gespeichert." });
      // manche Karten zeichnen sich aus der Antwort neu: denselben Stand wie beim Lesen zurückgeben
      const alt = D[pfad.startsWith("/api/anrufsperre") ? "/api/anrufsperre" : pfad];
      return antwort(200, { ...(alt && !Array.isArray(alt.body) ? alt.body : {}), ok: true, demo: true, gesendet: true });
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
  document.addEventListener("error", (e) => {
    const v = e.target;
    if (v.localName !== "video" || !API.test(new URL(v.src || location.href, location.href).pathname)) return;
    e.stopImmediatePropagation();
    v.closest("dialog")?.close();
    hinweis("Demo: Ansagen und Aufnahmen lassen sich hier nicht abspielen.");
  }, true);
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    const u = new URL(a.getAttribute("href"), location.href);
    if (u.origin === location.origin && API.test(u.pathname)) {
      e.preventDefault();
      hinweis("Demo: Herunterladen ist nicht möglich.");
    } else if (/\/demo\/(verwaltung|benutzer|app|webinar)\//.test(u.pathname)) a.href = mitSprache(u);      // Sprache behalten
  }, true);
  // Sicherheitsabfragen (Löschen, Neustart) beantworten wir mit Ja: es passiert ohnehin nichts
  window.confirm = () => true;
  window.alert = (t) => hinweis(String(t));

  // Leiste oben
  // Seitenaufruf zählen: nur der Pfad, ohne Cookie und ohne Kennung (zaehler/index.php)
  if (/^(www\.)?telrise\.de$/.test(location.hostname) && !navigator.webdriver && navigator.sendBeacon)
    navigator.sendBeacon("/zaehler/", location.pathname.replace(/index\.html$/, ""));

  document.addEventListener("DOMContentLoaded", () => {
    const b = document.createElement("div");
    b.id = "demo-leiste";
    const hier = (location.pathname.match(/\/(benutzer|app|webinar)\//) || [])[1] || "verwaltung";
    const q = SPRACHE === "en" ? "?lang=en" : "";
    b.innerHTML = `<b>Telrise Demo</b><span>Fiktive Daten · Änderungen werden nicht gespeichert</span>
      <nav><a href="../verwaltung/${q}" class="${hier === "verwaltung" ? "an" : ""}">Ansicht Administrator</a>
      <a href="../benutzer/${q}" class="${hier === "benutzer" ? "an" : ""}">Ansicht Benutzer</a>
      <a href="../app/${q}" class="${hier === "app" ? "an" : ""}">Softphone</a>
      <a href="../webinar/${q}" class="${hier === "webinar" ? "an" : ""}">Webinar</a>
      <a href="${q ? "../../en/" : "../../"}">Zur Produktseite</a></nav>`;
    document.body.prepend(b);
  });
})();
