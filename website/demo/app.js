// Demo der App: Kollegen mit Gruppen, Chat und Gruppenchat, Aufbau wie auf dem iPhone (softphone/Telrise/UI/NachrichtenView.swift,
// KollegenView.swift). Alles nur im Speicher der Seite, die Antworten der Kollegen sind vorgegeben.
// Texte: T("deutsch"), Englisch aus der App (Localizable.xcstrings) und demo_englisch.json ("app"), eingesetzt von demo_bauen.py.
(() => {
  const EN = window.DEMO_SPRACHE === "en", W = window.DEMO_APP_EN || {};
  const T = (t, ...w) => w.reduce((s, x) => s.replace(/%(@|lld)/, x), EN ? W[t] ?? t : t);
  const min = 60e3, std = 60 * min, jetzt = Date.now();
  const ICH = "210", MAX = 2000;
  const NORDLICHT = "service@nordlicht.example";

  const kollegen = [
    { nr: "220", name: "Jonas Keller", zustand: "frei", gruppe: T("Vertrieb"), app: true },
    { nr: "230", name: "Mira Schneider", zustand: "spricht", gruppe: T("Vertrieb"), app: true },
    { nr: "240", name: "Lukas Hoffmann", zustand: "termin", bis: "16:30", gruppe: T("Technik"), app: true },
    { nr: "260", name: "Sophie Wagner", zustand: "frei", gruppe: "", app: true },
    { nr: "250", name: T("Empfang"), zustand: "klingelt", gruppe: "", app: false },
    { nr: "270", name: T("Besprechungsraum"), zustand: "unbekannt", gruppe: "", app: false },
  ];
  let reihen = [T("Vertrieb"), T("Technik")];         // Gruppen der Kollegenliste
  const zu = new Set();
  let chatGruppen = [
    { id: "g1", name: T("Umzug Neubau"), leute: ["220", "240", "260"] },
    { id: "g2", name: T("Messe-Team"), leute: ["220", "230"] },
  ];
  let id = 0;
  // status: 1 gesendet, 2 zugestellt, 3 gelesen
  const m = (mit, von, text, vor, status = 3) => ({ id: ++id, mit, von, text, zeit: jetzt - vor, status, neu: false });
  let nachrichten = [
    m("260", "260", T("Die Rechnung von der Druckerei ist da."), 26 * std),
    m("260", ICH, T("Danke, ich gebe sie heute frei."), 25.8 * std),
    m(NORDLICHT, ICH, T("Passt der Wartungstermin am Donnerstag noch?"), 5 * std),
    m(NORDLICHT, NORDLICHT, T("Ja, wir sind um 14 Uhr bei Ihnen."), 4.7 * std),
    m("g2", "230", T("Die Standfläche ist bestätigt."), 3.2 * std),
    m("g2", ICH, T("Sehr gut. Wer kümmert sich um die Prospekte?"), 3.1 * std),
    m("g2", "220", T("Mache ich."), 3 * std),
    m("220", ICH, T("Hast du die Nummer von Bäckerei Sonnenschein?"), 52 * min),
    m("220", "220", T("Steht im Telefonbuch, einfach den Namen eintippen."), 49 * min),
    m("g1", "240", T("Die Räume sind fertig, im ersten Stock fehlt noch die Verkabelung."), 34 * min),
    m("g1", ICH, T("Bis wann ist das erledigt?"), 31 * min),
    m("g1", "240", T("Bis Freitag."), 12 * min),
    m("g1", "260", T("Dann bestelle ich die Möbel für Montag."), 6 * min),
  ];
  nachrichten.slice(-2).forEach((x) => { x.neu = true; });
  let papierkorb = new Set();
  const ANTWORT = {
    220: [T("Alles klar, mache ich."), T("Gute Idee. Ich melde mich nachher kurz."), T("Passt für mich.")],
    230: [T("Bin gerade im Gespräch, ich schaue es mir gleich an."), T("Ja, gerne."), T("Das kläre ich mit dem Kunden.")],
    240: [T("Bin im Termin, danach kümmere ich mich darum."), T("Ist notiert."), T("Kann ich bis morgen erledigen.")],
    260: [T("Danke für die Info!"), T("Schicke ich dir gleich zu."), T("Einverstanden.")],
    [NORDLICHT]: [T("Vielen Dank, wir melden uns."), T("Das haben wir eingetragen.")],
  };
  const zaehler = {};
  const antwort = (wer) => { const l = ANTWORT[wer]; if (!l) return ""; zaehler[wer] = (zaehler[wer] ?? -1) + 1; return l[zaehler[wer] % l.length]; };

  // ---------------------------------------------------------------- Hilfen
  const S = {
    phone: '<path d="M6 3h3l2 5-2.500 1.500a12 12 0 0 0 6 6L16 13l5 2v3a3 3 0 0 1-3 3A15 15 0 0 1 3 6a3 3 0 0 1 3-3z"/>',
    leute: '<circle cx="9" cy="8" r="3.500"/><path d="M2.500 20a6.500 6.500 0 0 1 13 0M16 4.700a3.500 3.500 0 0 1 0 6.600M18 14.500a6.500 6.500 0 0 1 3.500 5.500"/>',
    dazu: '<circle cx="9" cy="8" r="3.500"/><path d="M2.500 20a6.500 6.500 0 0 1 13 0M19 7v6M16 10h6"/>',
    chat: '<path d="M4 4h16v12H10l-5 4v-4H4z"/>', stift: '<path d="M12 4H5v15h15v-7M9 15l1-4 9-9 3 3-9 9z"/>',
    korb: '<path d="M4 6h16M9 6V4h6v2M6 6l1 14h10l1-14M10 10v6M14 10v6"/>', zurueck: '<path d="M15 5l-7 7 7 7"/>', auf: '<path d="M9 5l7 7-7 7"/>',
    hoch: '<path d="M12 19V5M6 11l6-6 6 6"/>', holen: '<path d="M4 9h11a5 5 0 0 1 0 10H8M8 5L4 9l4 4"/>', ordner: '<path d="M3 6h6l2 2h10v11H3z"/>',
    mehr: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    haken: '<path d="M5 12l5 5 9-10"/>', at: '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 5 1 9 9 0 1 0-4 5.500"/>',
  };
  const bild = (n) => { const s = document.createElement("span"); s.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${S[n]}</svg>`; return s.firstChild; };
  // e("button.klasse", {…}, kinder…): Texte immer als Textknoten, nie als HTML
  const e = (art, attr = {}, ...kinder) => {
    const [tag, ...kl] = art.split("."), x = document.createElement(tag);
    if (kl.length) x.className = kl.join(" ");
    if (tag === "button") x.type = "button";
    for (const [k, v] of Object.entries(attr)) if (k.startsWith("on") || k in x) x[k] = v; else x.setAttribute(k, v);
    x.append(...kinder.flat().filter((k) => k != null && k !== false));
    return x;
  };
  const knopf = (n, titel, onclick, kl = "") => e("button" + kl, { title: titel, "aria-label": titel, onclick }, bild(n));
  const kollege = (nr) => kollegen.find((k) => k.nr === nr);
  const gruppe = (x) => chatGruppen.find((g) => g.id === x);
  const name = (x) => gruppe(x)?.name ?? kollege(x)?.name ?? x;
  const anzeige = (x) => gruppe(x) ? T("%lld Mitglieder", gruppe(x).leute.length + 1) : x;
  const zustand = (k) => ({ frei: T("frei"), klingelt: T("klingelt"), spricht: T("spricht"), gehalten: T("gehalten"),
    termin: k.bis ? T("im Termin bis %@", k.bis) : T("im Termin"), unbekannt: T("Status unbekannt") })[k.zustand];
  const uhr = (z) => new Date(z).toLocaleTimeString(EN ? "en-GB" : "de-DE", { hour: "2-digit", minute: "2-digit" });
  const kurz = (z) => {
    const tag = (d) => new Date(d).toDateString();
    if (tag(z) === tag(Date.now())) return uhr(z);
    if (tag(z) === tag(Date.now() - 24 * std)) return T("gestern");
    return new Date(z).toLocaleDateString(EN ? "en-GB" : "de-DE", { day: "2-digit", month: "2-digit" });
  };
  const symbol = (x) => {
    const k = kollege(x);
    return e("span.symbol", {}, gruppe(x) ? bild("leute") : k ? e("span.punkt." + k.zustand, { title: zustand(k), role: "img", "aria-label": zustand(k) }) : bild("at"));
  };
  const verlauf = (x) => nachrichten.filter((n) => n.mit === x);
  const ungelesen = (x) => nachrichten.filter((n) => n.neu && !papierkorb.has(n.mit) && (x === undefined || n.mit === x)).length;
  const vorschau = (x) => { const n = verlauf(x).at(-1); return !n ? anzeige(x) : gruppe(x) ? `${n.von === ICH ? "Anna Berger" : name(n.von)}: ${n.text}` : n.text; };
  const unterhaltungen = () => [...new Set([...chatGruppen.map((g) => g.id), ...nachrichten.map((n) => n.mit)])]
    .map((x) => ({ x, zeit: verlauf(x).at(-1)?.zeit ?? gruppe(x)?.seit ?? 0 })).sort((a, b) => b.zeit - a.zeit);

  // ---------------------------------------------------------------- Zustand der Ansicht
  const geraet = document.getElementById("geraet");
  let tab = "chat", offen = null, seite = "", bearbeiten = false, menue = null, entwurf = {}, form = null;

  function kopf(links, titel, rechts) { return e("div.oben", {}, e("div", {}, links), e("b", {}, titel), e("div", {}, rechts)); }
  const textknopf = (t, onclick, disabled = false) => e("button", { onclick, disabled }, t);
  const zurueck = (f) => knopf("zurueck", T("Zurück"), f);

  function oeffnen(x) {
    tab = "chat"; offen = x; seite = ""; form = null; menue = null; bearbeiten = false;
    papierkorb.delete(x);
    nachrichten.forEach((n) => { if (n.mit === x) n.neu = false; });
    zeichnen();
    if (matchMedia("(pointer: fine)").matches) geraet.querySelector("textarea")?.focus({ preventScroll: true });
  }

  // ---------------------------------------------------------------- Kollegen
  function ansichtKollegen() {
    const zeile = (k) => e("div.zeile", {}, symbol(k.nr),
      e("span.mitte", {}, e("span", {}, k.name), e("span.klein", {}, `${k.nr} · ${zustand(k)}`)),
      bearbeiten ? knopf("ordner", `${T("Gruppe")}: ${k.name}`, () => gruppenWahl(k), ".rund")
        : [k.app && knopf("chat", `${T("Nachricht")}: ${k.name}`, () => oeffnen(k.nr), ".rund"),
          knopf("phone", `${T("Anrufen")}: ${k.name}`, keinAnruf, ".rund.gruen")]);
    const inhalt = [];
    for (const g of [...reihen, ""]) {
      const leute = kollegen.filter((k) => k.gruppe === g);
      if (!leute.length) continue;
      if (reihen.length) inhalt.push(e("div.gruppe", {},
        e("button" + (zu.has(g) ? "" : ".auf"), { "aria-expanded": String(!zu.has(g)), onclick: () => { if (!zu.delete(g)) zu.add(g); zeichnen(); } },
          bild("auf"), g || T("Ohne Gruppe"), e("span.klein", {}, String(leute.length))),
        bearbeiten && g && knopf("mehr", `${T("Gruppe bearbeiten")}: ${g}`, () => gruppenMenue(g), ".rund")));
      if (!zu.has(g)) inhalt.push(...leute.map(zeile));
    }
    return [kopf([], T("Kollegen"), textknopf(bearbeiten ? T("Fertig") : T("Bearbeiten"), () => { bearbeiten = !bearbeiten; zeichnen(); })),
      e("div.inhalt", {}, inhalt)];
  }
  const keinAnruf = () => window.demoHinweis(T("Anrufe gibt es in der Demo nicht."));

  /** Karte von unten: Titel, Text, Knöpfe [Beschriftung, Aufruf, Klasse]; mit eingabe ein Textfeld */
  function karte(titel, text, knoepfe, eingabe) {
    const vorher = document.activeElement?.getAttribute?.("aria-label");
    const schluss = (f) => () => { menue = null; if (f) f(feld?.value.trim()); zeichnen(); if (vorher) geraet.querySelector(`[aria-label="${CSS.escape(vorher)}"]`)?.focus(); };
    const feld = eingabe !== undefined ? e("input", { value: eingabe, maxLength: 40, placeholder: T("Name der Gruppe"), "aria-label": T("Name der Gruppe") }) : null;
    const tasten = knoepfe.map(([t, f, kl = ""]) => e("button" + kl, { onclick: schluss(f) }, t));
    if (feld) {
      const pruefen = () => { tasten[0].disabled = !feld.value.trim(); };
      feld.oninput = pruefen; pruefen();
      feld.onkeydown = (ev) => { if (ev.key === "Enter" && feld.value.trim()) tasten[0].click(); };
    }
    menue = e("div.schirm", { onclick: (ev) => { if (ev.target === menue) schluss()(); }, onkeydown: (ev) => { if (ev.key === "Escape") schluss()(); } },
      e("div.menue", { role: "dialog", "aria-modal": "true", "aria-label": titel }, e("p", {}, e("b", {}, titel)), text && e("p.klein", {}, text), feld, tasten,
        e("button", { onclick: schluss() }, T("Abbrechen"))));
    zeichnen();
    (feld || tasten[0]).focus();
  }
  const aufraeumen = () => { reihen = reihen.filter((g) => kollegen.some((k) => k.gruppe === g)); };
  function gruppenWahl(k) {
    karte(`${T("Gruppe")}: ${k.name}`, "", [
      ...reihen.map((g) => [g === k.gruppe ? g + " ✓" : g, () => { k.gruppe = g; aufraeumen(); }]),
      ...(k.gruppe ? [[T("Aus der Gruppe nehmen"), () => { k.gruppe = ""; aufraeumen(); }]] : []),
      [T("Neue Gruppe …"), () => setTimeout(() => karte(T("Neue Gruppe"), k.name, [[T("Speichern"), (n) => { if (!reihen.includes(n)) reihen.push(n); k.gruppe = n; aufraeumen(); }]], ""))]]);
  }
  function gruppenMenue(g) {
    const i = reihen.indexOf(g), tausch = (j) => () => { [reihen[i], reihen[j]] = [reihen[j], reihen[i]]; };
    const um = (n) => {
      kollegen.forEach((k) => { if (k.gruppe === g) k.gruppe = n; });
      if (n && !reihen.includes(n)) reihen[i] = n;
      aufraeumen();
    };
    karte(g, "", [[T("Umbenennen …"), () => setTimeout(() => karte(T("Gruppe umbenennen"), "", [[T("Speichern"), um]], g))],
      ...(i > 0 ? [[T("Nach oben"), tausch(i - 1)]] : []), ...(i < reihen.length - 1 ? [[T("Nach unten"), tausch(i + 1)]] : []),
      [T("Gruppe auflösen"), () => um(""), ".rot"]]);
  }

  // ---------------------------------------------------------------- Nachrichten
  function ansichtListe() {
    const liste = unterhaltungen().filter(({ x }) => !papierkorb.has(x));
    return [kopf(papierkorb.size ? knopf("korb", T("Papierkorb"), () => { seite = "korb"; zeichnen(); }) : [], T("Nachrichten"),
      knopf("stift", T("Neue Nachricht"), () => { seite = "neu"; zeichnen(); })),
    e("div.inhalt", {}, liste.length ? liste.map(({ x, zeit }) => e("div.zeile", {}, e("button.haupt", { onclick: () => oeffnen(x) }, symbol(x),
      e("span.mitte", {}, e(ungelesen(x) ? "b" : "span", {}, name(x)), e("span.klein", {}, vorschau(x))),
      e("span.klein", {}, zeit ? kurz(zeit) : ""), ungelesen(x) > 0 && e("span.zahl", {}, String(ungelesen(x)))),
    verlauf(x).length > 0 && knopf("korb", `${T("In den Papierkorb")}: ${name(x)}`, () => { papierkorb.add(x); zeichnen(); }, ".symbol")))
      : e("div.leer", {}, T("Keine Nachrichten")))];
  }
  function ansichtKorb() {
    const weg = (x) => karte(T("Endgültig löschen?"), T("Die Unterhaltung mit %@ lässt sich danach nicht wiederherstellen.", name(x)),
      [[T("Löschen"), () => { nachrichten = nachrichten.filter((n) => n.mit !== x); papierkorb.delete(x); }, ".rot"]]);
    return [kopf([], T("Papierkorb"), textknopf(T("Fertig"), () => { seite = ""; zeichnen(); })),
      e("div.inhalt", {}, papierkorb.size ? [...[...papierkorb].map((x) => e("div.zeile", {}, symbol(x),
        e("span.mitte", {}, e("span", {}, name(x)), e("span.klein", {}, vorschau(x))),
        knopf("holen", `${T("Wiederherstellen")}: ${name(x)}`, () => { papierkorb.delete(x); zeichnen(); }, ".rund"),
        knopf("korb", `${T("Endgültig löschen")}: ${name(x)}`, () => weg(x), ".rund.rot"))),
      e("div.titel", {}, T("Unterhaltungen werden nach 30 Tagen im Papierkorb endgültig gelöscht."))] : e("div.leer", {}, T("Papierkorb ist leer")))];
  }
  function ansichtNeu() {
    const feld = e("input", { type: "email", placeholder: "name@domain", "aria-label": T("Adresse draußen"), autocapitalize: "none" });
    const gueltig = () => /^[a-z0-9+][a-z0-9._+-]*@[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(feld.value.trim());
    const weiter = e("button.knopf", { disabled: true, onclick: () => oeffnen(feld.value.trim().toLowerCase()) }, T("Weiter"));
    feld.oninput = () => { weiter.disabled = !gueltig(); };
    feld.onkeydown = (ev) => { if (ev.key === "Enter" && gueltig()) weiter.click(); };
    const ziel = (x) => e("button.zeile", { onclick: () => oeffnen(x) }, symbol(x), e("span.mitte", {}, e("span", {}, name(x))), e("span.klein", {}, anzeige(x)));
    return [kopf(textknopf(T("Abbrechen"), () => { seite = ""; zeichnen(); }), T("Neue Nachricht an …"), []),
      e("div.inhalt", {}, e("button.zeile", { onclick: () => gruppeOeffnen(null) }, e("span.symbol", {}, bild("dazu")), T("Neue Gruppe")),
        chatGruppen.map((g) => ziel(g.id)),
        e("div.titel", {}, T("Adresse draußen")), e("div.feld", {}, feld, weiter),
        e("div.titel", {}, T("Kollegen")), kollegen.filter((k) => k.app).map((k) => ziel(k.nr)))];
  }

  /** g = Gruppe ändern, sonst neue; mit = schon angehakt (Gruppe aus einem Einzelchat) */
  function gruppeOeffnen(g, mit) {
    form = { g, name: g?.name ?? "", leute: new Set(g?.leute ?? (mit ? [mit] : [])) };
    seite = "gruppe";
    zeichnen();
  }
  function ansichtGruppe() {
    const { g } = form;
    const feld = e("input", { value: form.name, maxLength: 60, placeholder: T("Name der Gruppe"), "aria-label": T("Name der Gruppe") });
    const speichern = textknopf(T("Speichern"), () => {
      const neu = { id: g?.id ?? "g" + Date.now(), name: form.name.trim(), leute: [...form.leute], seit: g?.seit ?? Date.now() };
      chatGruppen = g ? chatGruppen.map((x) => x === g ? neu : x) : [...chatGruppen, neu];
      oeffnen(neu.id);
    });
    const pruefen = () => { speichern.disabled = !form.name.trim() || !form.leute.size; };
    feld.oninput = () => { form.name = feld.value; pruefen(); };
    pruefen();
    const wahl = kollegen.filter((k) => k.app).map((k) => {
      const haken = e("span.symbol", {});
      const b = e("button.zeile", { role: "checkbox", onclick: () => { if (!form.leute.delete(k.nr)) form.leute.add(k.nr); setzen(); pruefen(); } },
        e("span.mitte", {}, e("span", {}, k.name)), haken);
      const setzen = () => { const an = form.leute.has(k.nr); b.setAttribute("aria-checked", String(an)); haken.replaceChildren(...(an ? [bild("haken")] : [])); haken.style.color = "var(--blau)"; };
      setzen();
      return b;
    });
    const raus = () => karte(T("Gruppe verlassen?"), T("Du bekommst danach keine Nachrichten dieser Gruppe mehr."), [[T("Verlassen"), () => {
      chatGruppen = chatGruppen.filter((x) => x !== g);
      nachrichten = nachrichten.filter((n) => n.mit !== g.id);
      offen = null; seite = ""; form = null;
    }, ".rot"]]);
    return [kopf(textknopf(T("Abbrechen"), () => { seite = offen ? "" : "neu"; form = null; zeichnen(); }), g ? T("Gruppe") : T("Neue Gruppe"), speichern),
      e("div.inhalt", {}, e("div.feld", {}, feld), e("div.titel", {}, T("Mitglieder")), wahl,
        g && e("button.zeile.rot", { onclick: raus }, T("Gruppe verlassen")))];
  }

  function ansichtChat() {
    const x = offen, g = gruppe(x);
    const haken = (n) => e("span" + (n.status === 3 ? ".gelesen" : ""), { title: [T("Gesendet"), T("Zugestellt"), T("Gelesen")][n.status - 1], role: "img",
      "aria-label": [T("Gesendet"), T("Zugestellt"), T("Gelesen")][n.status - 1] }, n.status === 1 ? "✓" : "✓✓");
    const feld = e("textarea", { rows: 1, value: entwurf[x] ?? "", maxLength: MAX, placeholder: T("Nachricht"), "aria-label": T("Nachricht") });
    const los = knopf("hoch", T("Senden"), () => { const t = feld.value.trim(); if (!t) return; entwurf[x] = ""; senden(x, t); });
    const pruefen = () => { entwurf[x] = feld.value; los.disabled = !feld.value.trim(); feld.style.height = "40px"; feld.style.height = Math.min(120, feld.scrollHeight + 2) + "px"; };
    feld.oninput = pruefen;
    los.disabled = !feld.value.trim();
    feld.onkeydown = (ev) => { if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); los.click(); } };
    return [kopf(zurueck(() => { offen = null; zeichnen(); }), name(x),
      g ? knopf("leute", T("Gruppe bearbeiten"), () => gruppeOeffnen(g))
        : [kollege(x) && knopf("dazu", T("Neue Gruppe"), () => gruppeOeffnen(null, x)), knopf("phone", T("Anrufen"), keinAnruf)]),
    e("div.inhalt", { "aria-live": "polite" }, e("div.verlauf", {}, verlauf(x).map((n) => e("div.blase" + (n.von === ICH ? ".eigen" : ""), {},
      g && n.von !== ICH && e("small", {}, name(n.von)), e("p", {}, n.text), e("small", {}, uhr(n.zeit), " ", n.von === ICH && haken(n)))))),
    e("div.eingabe", {}, feld, los)];
  }

  // Gelesen gilt in einer Gruppe erst, wenn alle gelesen haben; danach antwortet jemand
  function senden(x, text) {
    const n = { id: ++id, mit: x, von: ICH, text, zeit: Date.now(), status: 1, neu: false };
    nachrichten.push(n);
    zeichnen();
    geraet.querySelector("textarea")?.focus({ preventScroll: true });
    const g = gruppe(x), wer = g ? g.leute : ANTWORT[x] ? [x] : [];
    setTimeout(() => { n.status = 2; zeichnen(); }, 700);
    if (!wer.length) return;
    setTimeout(() => { n.status = 3; zeichnen(); }, g ? 2200 : 1500);
    const i = nachrichten.filter((k) => k.mit === x && k.von === ICH).length;
    [wer[i % wer.length], wer.length > 1 ? wer[(i + 1) % wer.length] : null].forEach((w, j) => {
      if (w) setTimeout(() => empfangen(x, w, antwort(w)), 3000 + j * 2200);
    });
  }
  function empfangen(x, von, text) {
    const g = gruppe(x);
    if (!text || (/^g\d/.test(x) && !g?.leute.includes(von))) return;        // Gruppe inzwischen verlassen oder geändert
    nachrichten.push({ id: ++id, mit: x, von, text, zeit: Date.now(), status: 3, neu: !(tab === "chat" && offen === x) });
    papierkorb.delete(x);
    if (tab !== "chat" || offen !== x) window.demoHinweis(`${name(x)}: ${g ? name(von) + ": " : ""}${text}`);
    zeichnen();
  }

  // ---------------------------------------------------------------- Zeichnen
  let zuletzt = "";
  function zeichnen() {
    const wo = [tab, offen, seite, bearbeiten].join("|"), gleich = wo === zuletzt, alt = geraet.querySelector(".inhalt");
    const stelle = alt?.scrollTop ?? 0, unten = !alt || alt.scrollHeight - alt.scrollTop - alt.clientHeight < 60;
    const f = document.activeElement, marke = f && geraet.contains(f) ? f.getAttribute("aria-label") : null, von = f?.selectionStart, bis = f?.selectionEnd;
    zuletzt = wo;
    // Karte offen oder Formular in Arbeit: eine eintreffende Nachricht darf die Eingabe nicht neu zeichnen
    const reiter = (t, b, text, zahl) => e("button" + (tab === t ? ".an" : ""), { "aria-current": tab === t ? "page" : "false",
      onclick: () => { if (t === "telefon") return keinAnruf(); if (tab === t) { offen = null; seite = ""; } tab = t; if (t === "chat" && offen) return oeffnen(offen); zeichnen(); } },
    bild(b), text, zahl > 0 && e("span.zahl", {}, String(zahl)));
    if (gleich && !menue && geraet.querySelector(".schirm") === null && (seite === "neu" || seite === "gruppe")) return;
    const ansicht = tab === "kollegen" ? ansichtKollegen() : seite === "gruppe" ? ansichtGruppe() : seite === "neu" ? ansichtNeu() : seite === "korb" ? ansichtKorb()
      : offen ? ansichtChat() : ansichtListe();
    if (menue && geraet.contains(menue)) return;
    geraet.replaceChildren(...ansicht, e("nav.reiter", { "aria-label": "Telrise Softphone" }, reiter("telefon", "phone", T("Telefon")), reiter("kollegen", "leute", T("Kollegen")),
      reiter("chat", "chat", T("Nachrichten"), ungelesen())), ...(menue ? [menue] : []));
    const neu = geraet.querySelector(".inhalt"), chat = tab === "chat" && offen && !seite;
    neu.scrollTop = chat && (!gleich || unten) ? neu.scrollHeight : gleich ? stelle : 0;
    if (gleich && marke && !menue) {
      const z = geraet.querySelector(`[aria-label="${CSS.escape(marke)}"]`);
      z?.focus({ preventScroll: true });
      if (z && von != null && z.setSelectionRange && z.type !== "email") z.setSelectionRange(von, bis);
    }
  }

  // ---------------------------------------------------------------- Text daneben
  document.documentElement.lang = EN ? "en" : "de";
  document.title = T("Telrise Demo – Softphone");
  const hier = (s) => (s === "en" ? "?lang=en" : "./");
  document.getElementById("text").append(
    e("div.wahl", { role: "group", "aria-label": T("Sprache") }, EN ? e("a", { href: hier("de"), lang: "de", hreflang: "de" }, "Deutsch") : e("b", { "aria-current": "true" }, "Deutsch"),
      EN ? e("b", { "aria-current": "true" }, "English") : e("a", { href: hier("en"), lang: "en", hreflang: "en" }, "English")),
    e("h1", {}, T("Kollegen, Chat und Gruppen in der App")),
    e("p", {}, T("Nachgebaut nach dem Telrise Softphone auf dem iPhone. Sie sind Anna Berger, die Antworten der Kollegen sind vorgegeben.")),
    e("h2", {}, T("Das können Sie ausprobieren")),
    e("ul", {}, [T("Schreiben Sie Jonas Keller oder in die Gruppe „Umzug Neubau“. Die Haken zeigen gesendet, zugestellt und gelesen."),
      T("Legen Sie über „Neue Nachricht“ eine Gruppe an, oder machen Sie aus einem Einzelchat eine Gruppe."),
      T("Ändern Sie Name und Mitglieder einer Gruppe, oder verlassen Sie sie."),
      T("Ordnen Sie unter „Kollegen“ Ihre Liste in Gruppen zum Auf- und Zuklappen: „Bearbeiten“, dann auf den Ordner."),
      T("Schreiben Sie an eine Adresse außerhalb der Firma (XMPP).")].map((t) => e("li", {}, t))),
    e("h2", {}, T("Überall derselbe Stand")),
    e("p", {}, T("Chat und Gruppen gibt es auf iPhone, iPad, Mac, Windows und Android; in Cisco Jabber stehen Gruppen als Kontakt. Gelesen auf einem Gerät heißt gelesen auf allen.")));
  // eigene Leiste der Demo (demo-api.js) übersetzen, hier läuft i18n.js nicht
  document.addEventListener("DOMContentLoaded", () => document.querySelectorAll("#demo-leiste b, #demo-leiste span, #demo-leiste a").forEach((x) => { x.textContent = T(x.textContent); }));
  zeichnen();
  // nach einer Weile meldet sich von selbst jemand
  setTimeout(() => { if (gruppe("g2")) empfangen("g2", "230", T("Die Prospekte kommen am Dienstag.")); }, 20000);
})();
