window.DEMO_WEBINAR_EN = {"Neuheiten im Frühjahr":"What's new this spring","Kundenwebinar von Muster & Partner":"Customer webinar by Muster & Partner","mit Anna Berger und Mira Schneider":"with Anna Berger and Mira Schneider","Was Sie heute erwartet":"What we'll cover today","Der neue Kundenbereich":"The new customer area","Beratung per Video":"Advice by video","Längere Servicezeiten":"Longer service hours","Ihre Fragen":"Your questions","Alle Unterlagen an einem Ort":"All documents in one place","Termine selbst buchen":"Book appointments yourself","Ab März für alle Kunden":"From March for all customers","Anteil der Termine per Video":"Share of appointments by video","Montag bis Donnerstag: 8 bis 19 Uhr":"Monday to Thursday: 8 am to 7 pm","Freitag: 8 bis 16 Uhr":"Friday: 8 am to 4 pm","Samstag: 9 bis 12 Uhr, nur per Telefon":"Saturday: 9 am to 12 noon, by phone only","Schreiben Sie uns im Chat":"Write to us in the chat","oder melden Sie sich zu Wort.":"or raise your hand to speak.","Demo: Ihre Kamera wird nicht benutzt.":"Demo: your camera is not used.","Demo: Ihr Mikrofon wird nicht benutzt.":"Demo: your microphone is not used.","Demo: Statt Ihres Bildschirms wird eine Folie geteilt.":"Demo: a slide is shared instead of your screen.","Kanzlei Lindner":"Lindner Law Firm","Bekommen wir die Folien nach dem Webinar?":"Will we get the slides after the webinar?","Ja, wir schicken sie morgen allen per E-Mail.":"Yes, we will email them to everyone tomorrow.","Bäckerei Sonnenschein":"Sunshine Bakery","Kostet die Beratung per Video extra?":"Does advice by video cost extra?","Nein, sie kostet dasselbe wie vor Ort.":"No, it costs the same as in person.","Druckerei Hahn":"Hahn Printing","Können mehrere Kollegen denselben Zugang benutzen?":"Can several colleagues use the same account?","Jeder bekommt einen eigenen Zugang, das ist kostenlos.":"Everyone gets their own account, free of charge.","Gibt es eine Aufnahme zum Nachschauen?":"Will there be a recording to watch later?","Ja, das Webinar wird aufgenommen.":"Yes, the webinar is being recorded.","Danke für die Frage! Darauf gehen wir gleich noch ein.":"Thanks for the question! We'll come to that shortly.","Ja, genau so ist es geplant.":"Yes, that's exactly the plan.","Dazu melden wir uns nach dem Webinar persönlich bei Ihnen.":"We'll get in touch with you about that after the webinar.","Gast":"Guest","So sieht ein Webinar für alle aus, die den Link aus der Einladung öffnen: im Browser, ohne App und ohne Konto. Das Webinar ist nachgestellt und hat keinen Ton, Kamera und Mikrofon werden nicht benutzt.":"This is what a webinar looks like to anyone who opens the link in the invitation: in the browser, with no app and no account. The webinar is simulated and has no sound; your camera and microphone are not used.","Öffnen als:":"Open as:","Teilnehmer":"Participant","Präsentatorin":"Presenter","Als Präsentatorin beantworten Sie Fragen, geben Zuhörern das Wort und teilen den Bildschirm.":"As a presenter, you answer questions, let listeners speak and share your screen.","Stellen Sie eine Frage, oder melden Sie sich mit „Ich möchte sprechen“ zu Wort.":"Ask a question, or use “I would like to speak” to raise your hand.","Telrise Demo":"Telrise demo","Fiktive Daten · Änderungen werden nicht gespeichert":"Fictitious data · Changes are not saved","Ansicht Administrator":"Administrator view","Ansicht Benutzer":"User view","Softphone":"Softphone","Webinar":"Webinar","Zur Produktseite":"Product page"};
// Demo: Teilnehmerseite eines Webinars. Die Seite selbst ist die echte (static/webinar/), hier steht nur, was sonst die Videobrücke
// liefert: Nachrichten wie in konferenz/webinar.py und das Bild, gemalt statt übertragen. Kamera, Mikrofon und Bildschirm des Besuchers
// werden nie benutzt: getUserMedia und getDisplayMedia liefern gemalte Bilder und Stille.
(() => {
  "use strict";
  const EN = window.DEMO_SPRACHE === "en", W = window.DEMO_WEBINAR_EN || {};
  const T = (t) => EN ? W[t] ?? t : t;
  const TITEL = T("Neuheiten im Frühjahr"), ANNA = "Anna Berger", MIRA = "Mira Schneider";
  const LINKS = { "demo-teilnehmer": "", "demo-anna": ANNA, "demo-mira": MIRA };
  if (!location.hash) history.replaceState(null, "", "#demo-teilnehmer");
  const ich = () => LINKS[location.hash.slice(1)] ?? "";

  // ---- Bild: wie von der Brücke, geteilter Bildschirm oben, darunter die übrigen Kameras
  const FOLIEN = [
    [TITEL, [T("Kundenwebinar von Muster & Partner"), T("mit Anna Berger und Mira Schneider")]],
    [T("Was Sie heute erwartet"), [T("Der neue Kundenbereich"), T("Beratung per Video"), T("Längere Servicezeiten"), T("Ihre Fragen")]],
    [T("Der neue Kundenbereich"), [T("Alle Unterlagen an einem Ort"), T("Termine selbst buchen"), T("Ab März für alle Kunden")]],
    [T("Beratung per Video"), [T("Anteil der Termine per Video")], [["2024", 18], ["2025", 34], ["2026", 52]]],
    [T("Längere Servicezeiten"), [T("Montag bis Donnerstag: 8 bis 19 Uhr"), T("Freitag: 8 bis 16 Uhr"), T("Samstag: 9 bis 12 Uhr, nur per Telefon")]],
    [T("Ihre Fragen"), [T("Schreiben Sie uns im Chat"), T("oder melden Sie sich zu Wort.")]],
  ];
  const FARBE = { [ANNA]: "#2563eb", [MIRA]: "#0f766e" }, SCHRIFT = "system-ui, sans-serif";
  function person(c, x, y, b, h, name, spricht) {
    c.fillStyle = "#1d2430"; c.fillRect(x, y, b, h);
    const r = h * .27, mx = x + b / 2, my = y + h * .46;
    if (spricht) { c.fillStyle = "#ffffff30"; c.beginPath(); c.arc(mx, my, r * (1.12 + .1 * Math.abs(Math.sin(performance.now() / 260))), 0, 7); c.fill(); }
    c.fillStyle = FARBE[name] || "#475569"; c.beginPath(); c.arc(mx, my, r, 0, 7); c.fill();
    c.fillStyle = "#fff"; c.textAlign = "center"; c.textBaseline = "middle"; c.font = `600 ${r * .8}px ${SCHRIFT}`;
    c.fillText(name.split(" ").map(w => w[0]).join(""), mx, my);
    schild(c, x, y, h, name);
  }
  function schild(c, x, y, h, name) {
    const g = Math.min(20, h * .14), hoch = g * 1.6;
    c.textAlign = "left"; c.textBaseline = "alphabetic"; c.font = `700 ${g}px ${SCHRIFT}`;
    c.fillStyle = "#000a"; c.fillRect(x, y + h - hoch, c.measureText(name).width + g, hoch);
    c.fillStyle = "#fff"; c.fillText(name, x + g / 2, y + h - g / 2);
  }
  function folie(c, x, y, b, h, n) {
    const [titel, zeilen, werte] = FOLIEN[n], s = h / 576;
    c.fillStyle = "#fff"; c.fillRect(x, y, b, h);
    c.fillStyle = "#0f2a4a"; c.fillRect(x, y, 14 * s, h);
    c.textAlign = "left"; c.textBaseline = "alphabetic";
    c.font = `700 ${46 * s}px ${SCHRIFT}`; c.fillText(titel, x + 70 * s, y + 120 * s);
    c.fillStyle = "#334155"; c.font = `400 ${29 * s}px ${SCHRIFT}`;
    zeilen.forEach((z, i) => c.fillText((n && !werte ? "•  " : "") + z, x + 70 * s, y + (200 + i * 58) * s));
    (werte || []).forEach(([jahr, w], i) => {
      const bx = x + (90 + i * 190) * s, bh = w * 4.4 * s, unten = y + 500 * s;
      c.fillStyle = i === 2 ? "#2563eb" : "#93b4ee"; c.fillRect(bx, unten - bh, 120 * s, bh);
      c.fillStyle = "#334155"; c.textAlign = "center"; c.fillText(`${w} %`, bx + 60 * s, unten - bh - 12 * s); c.fillText(jahr, bx + 60 * s, unten + 38 * s); c.textAlign = "left";
    });
  }
  const beginn = performance.now(), folieJetzt = () => Math.floor((performance.now() - beginn) / 9000) % FOLIEN.length;
  let ws = null, teile = false;                  // teile: der Besucher teilt als Präsentator
  function malen() {
    const c = document.getElementById("bild")?.getContext("2d");
    if (ws && c && !document.getElementById("raum").hidden) {
      const ander = ich() === MIRA ? ANNA : MIRA, wechsel = Math.floor((performance.now() - beginn) / 27000) % 2;
      c.fillStyle = "#000"; c.fillRect(0, 0, 1280, 720);
      if (teile) person(c, 0, 0, 1280, 720, ander, false);
      else {
        const h = ich() ? 720 : 576, b = h * 16 / 9, x = (1280 - b) / 2;       // Präsentatoren sehen sich selbst nicht im großen Bild
        folie(c, x, 0, b, h, folieJetzt());
        person(c, x + b - 210, h - 122, 200, 112, ander, !!ich() || !wechsel);
        if (!ich()) person(c, 512, 576, 256, 144, ANNA, !!wechsel);
      }
    }
    requestAnimationFrame(malen);
  }
  requestAnimationFrame(malen);
  if (!("VideoDecoder" in window)) window.VideoDecoder = class {};     // das Bild kommt hier ohne Decoder, also kein Hinweis

  // ---- Kamera, Mikrofon, Bildschirm: nachgestellt
  function strom(zeichnen) {
    const l = document.createElement("canvas");
    l.width = 1280; l.height = 720;
    const c = l.getContext("2d"), s = l.captureStream(15), spur = s.getVideoTracks()[0];
    const t = setInterval(() => spur.readyState === "ended" ? clearInterval(t) : zeichnen(c), 100);
    zeichnen(c);
    return s;
  }
  function umriss(c) {                           // seitengleich, weil die Seite das eigene Bild spiegelt
    const y = 6 * Math.sin(performance.now() / 700);
    c.fillStyle = "#27344a"; c.fillRect(0, 0, 1280, 720);
    c.fillStyle = "#8fa3c4"; c.beginPath(); c.arc(640, 290 + y, 130, 0, 7); c.fill();
    c.beginPath(); c.ellipse(640, 720 + y, 290, 250, 0, Math.PI, 0); c.fill();
  }
  const geraete = {
    getUserMedia: async (w) => {
      if (w.video) { window.demoHinweis(T("Demo: Ihre Kamera wird nicht benutzt.")); return strom(umriss); }
      window.demoHinweis(T("Demo: Ihr Mikrofon wird nicht benutzt."));
      return new AudioContext().createMediaStreamDestination().stream;
    },
    getDisplayMedia: async () => {
      window.demoHinweis(T("Demo: Statt Ihres Bildschirms wird eine Folie geteilt."));
      return strom((c) => folie(c, 0, 0, 1280, 720, folieJetzt()));
    },
  };
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: geraete });

  // ---- Gegenstelle
  const FRAGEN = [
    [T("Kanzlei Lindner"), T("Bekommen wir die Folien nach dem Webinar?"), T("Ja, wir schicken sie morgen allen per E-Mail.")],
    [T("Bäckerei Sonnenschein"), T("Kostet die Beratung per Video extra?"), T("Nein, sie kostet dasselbe wie vor Ort.")],
    [T("Druckerei Hahn"), T("Können mehrere Kollegen denselben Zugang benutzen?"), T("Jeder bekommt einen eigenen Zugang, das ist kostenlos.")],
    ["Paul Richter", T("Gibt es eine Aufnahme zum Nachschauen?"), T("Ja, das Webinar wird aufgenommen.")],
  ];
  const ANTWORTEN = [T("Danke für die Frage! Darauf gehen wir gleich noch ein."), T("Ja, genau so ist es geplant."), T("Dazu melden wir uns nach dem Webinar persönlich bei Ihnen.")];

  window.WebSocket = class {
    constructor() {
      this.readyState = 0; this.bufferedAmount = 0; this.uhren = new Set(); this.nr = 0; this.antworten = 0; this.gefragt = [];
      this.nach(350, () => { this.readyState = 1; this.onopen?.(); });
    }
    nach(ms, f) { const t = setTimeout(() => { this.uhren.delete(t); f(); }, ms); this.uhren.add(t); return t; }
    her(d) { this.onmessage?.({ data: JSON.stringify(d) }); }
    close() { this.readyState = 3; this.uhren.forEach(clearTimeout); if (ws === this) { ws = null; teile = false; } this.onclose?.(); }
    send(d) {
      if (typeof d !== "string") return;         // Bild und Ton gehen nirgendwohin
      d = JSON.parse(d);
      if (d.code !== undefined) this.start(d); else this[`_${d.typ}`]?.(d);
    }
    start(d) {
      this.praesentator = LINKS[d.code];
      if (this.praesentator === undefined) { this.her({ typ: "fehler", grund: "code" }); this.close(); return; }
      this.name = this.praesentator || d.name.trim() || T("Gast");
      ws = this;
      this.her({ typ: "hallo", rolle: this.praesentator ? "praesentator" : "zuhoerer", id: "w1", name: this.name, raum: TITEL });
      this.leute = FRAGEN.map(([name], i) => ({ id: `w${i + 5}`, name, hand: i === 2, redet: false }))
        .concat(this.praesentator ? [] : [{ id: "w1", name: this.name, hand: false, redet: false }]);
      this.stand();
      FRAGEN.forEach(([name, frage, antwort], i) => this.nach(i ? 2000 + i * 14000 : 1500, () => {
        const f = this.chat(name, frage, true);
        if (!this.praesentator) this.nach(5000, () => this.chat(i % 2 ? ANNA : MIRA, antwort, false, f));
      }));
      if (this.praesentator) this.nach(20000, () => { this.leute[0].hand = true; this.stand(); });
    }
    stand() {
      this.her({ typ: "stand", laeuft: true, anzahl: 44 + this.leute.length, aufnahme: true, mitschrift: true, praesentatoren: [ANNA, MIRA],
        ...(this.praesentator ? { zuhoerer: this.leute.map(x => ({ ...x })), aufnahme_fehler: false } : {}) });
    }
    chat(name, text, frage, zu) {
      const z = { typ: "chat", id: ++this.nr, name, text, frage, ...(zu ? { zu: { id: zu.id, name: zu.name, text: zu.text } } : {}) };
      this.gefragt.push(z); this.her(z);
      return z;
    }
    _chat({ text, zu }) {
      if (this.praesentator) { this.chat(this.name, text, false, this.gefragt.find(x => x.id === zu)); return; }
      const jetzt = Date.now();
      this.meine = (this.meine || []).filter(t => jetzt - t < 30000);
      if (this.meine.length >= 3) { this.her({ typ: "langsam", text }); return; }
      this.meine.push(jetzt);
      const f = this.chat(this.name, text, true);
      this.nach(3500, () => this.chat(MIRA, ANTWORTEN[this.antworten++ % ANTWORTEN.length], false, f));
    }
    _hand({ an }) {                              // wer sich meldet, bekommt nach kurzer Zeit das Wort, später nimmt es der Präsentator zurück
      clearTimeout(this.meldung);
      if (an) this.meldung = this.nach(3500, () => {
        this.her({ typ: "rede", an: true });
        this.nach(25000, () => this.her({ typ: "rede", an: false }));
      });
    }
    _rede({ id, an }) {
      const x = this.leute.find(l => l.id === id);
      if (x) { x.redet = an; x.hand = false; this.stand(); }
    }
    _kamera({ schirm }) { teile = !!schirm; }
  };

  // ---- Erklärung unter der Anmeldung
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("#demo-leiste b, #demo-leiste span, #demo-leiste a").forEach((x) => { x.textContent = T(x.textContent); });
    const k = document.createElement("div"), p = (t) => { const e = document.createElement("p"); e.textContent = t; k.append(e); return e; };
    k.id = "demo-info";
    p(T("So sieht ein Webinar für alle aus, die den Link aus der Einladung öffnen: im Browser, ohne App und ohne Konto. Das Webinar ist nachgestellt und hat keinen Ton, Kamera und Mikrofon werden nicht benutzt."));
    const rollen = p(T("Öffnen als:"));
    for (const [h, t] of [["demo-teilnehmer", T("Teilnehmer")], ["demo-anna", T("Präsentatorin")]]) {
      const a = document.createElement("a");
      a.href = "#" + h; a.textContent = t; if ((h === "demo-teilnehmer") === !ich()) a.setAttribute("aria-current", "true");
      rollen.append(" ", a);
    }
    p(ich() ? T("Als Präsentatorin beantworten Sie Fragen, geben Zuhörern das Wort und teilen den Bildschirm.")
      : T("Stellen Sie eine Frage, oder melden Sie sich mit „Ich möchte sprechen“ zu Wort."));
    document.getElementById("start").after(k);
  });
})();
