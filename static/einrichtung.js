// Einrichtungsassistent (/einrichtung, nur ohne CME). Server: einrichtung.py; die Schritte benutzen die vorhandenen
// Schnittstellen (/api/acme, /api/anlage, /api/phoneapp, /api/users, /api/sharedline). Der Stand kommt immer vom Server.
// Die Helfer esc, badge und api braucht auch static/module.js (ModulKarte), deshalb stehen sie hier global.
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (cls, txt) => `<span class="badge ${cls}">${esc(txt)}</span>`;

async function api(path, opts = {}) {
  let r;
  try { r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts }); }
  catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  if (r.status === 401) {   // Sitzung abgelaufen -> zur Anmeldung
    location.href = "/login?next=" + encodeURIComponent(location.pathname);
    return { ok: false, error: "Nicht angemeldet" };
  }
  let j; try { j = await r.json(); } catch { j = { ok: false, error: `HTTP ${r.status}` }; }
  if (!r.ok && j.ok === undefined) j.ok = false;
  return j;
}

(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const senden = (path, methode, body) => api(path, { method: methode, body: JSON.stringify(body ?? {}) });
  const meldung = (el, ok, text) => { if (el) { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; } };
  const warte = (ms) => new Promise(r => setTimeout(r, ms));
  const e164 = (t) => {
    const n = t.replace(/[\s/().-]/g, "");
    return n.startsWith("+") ? n : n.startsWith("00") ? "+" + n.slice(2) : n.startsWith("0") ? "+49" + n.slice(1) : n;
  };
  const feld = (name, titel, wert = "", extra = "") =>
    `<div><label>${esc(titel)}</label><input name="${esc(name)}" value="${esc(wert)}" ${extra}></div>`;
  const auswahl = (name, titel, werte, gewaehlt) =>
    `<div><label>${esc(titel)}</label><select name="${esc(name)}">${werte.map(([w, t]) =>
      `<option value="${esc(w)}" ${String(w) === String(gewaehlt) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></div>`;
  const WO = { name: ["einstellungen", "Tab Einstellungen, Karte „Zertifikat“"], anbindung: ["anlage", "Tab Anlage, Karte „Leitungen“"],
    nummern: ["anlage", "Tab Anlage"], module: ["module", "Tab Module"], push: ["einstellungen", "Tab Einstellungen"],
    mail: ["einstellungen", "Tab Einstellungen, Karte „E-Mail-Versand“"], ad: ["anmeldung", "Tab Anmeldung"],
    testanruf: ["einstellungen", "Tab Einstellungen"] };
  const ANLAGE = "/?anlage=1";      // Oberfläche der Anlage ohne Umleitung in den Assistenten (anlage_asterisk.index)

  let S = null;            // Antwort von GET /api/einrichtung
  let bedarfOffen = false; // Übersicht im Kopf aufgeklappt; der Kopf wird oft neu gezeichnet
  let cur = "";            // Kennung des gezeigten Schritts
  let gen = 0;             // zählt die Anzeigen: laufende Abfragen alter Anzeigen hören auf

  const idx = () => S.schritte.findIndex(s => s.id === cur);
  const schritt = () => S.schritte[idx()];

  async function neuLaden() {
    const r = await api("/api/einrichtung");
    const fehler = $("#errors");
    if (!r.ok) { if (fehler) { fehler.className = "msg bad"; fehler.textContent = (r.error || "Fehler beim Laden") + " Nächster Versuch folgt."; } return false; }
    if (fehler) { fehler.className = "errors"; fehler.textContent = ""; }
    S = r;
    return true;
  }

  // ---------- Was gebraucht wird ----------
  const BRAUCHT = {       // Schritt -> [nötig?, was bereitliegen sollte]
    name: [true, "Ihre Domain (z. B. example.de) und ein Name für diesen Server (z. B. telefon.example.de), der im DNS auf ihn zeigt. Für das Zertifikat Port 80 von außen oder die Zugangsdaten des DNS-Anbieters."],
    anbindung: [true, "Zugangsdaten des Telefonanbieters: Server, Benutzer, Kennwort. Wer nur intern telefoniert, braucht nichts."],
    ad: [false, "Server, Lesekonto mit Kennwort und Suchbasis, bei eigener Zertifizierungsstelle deren Zertifikat als Datei."],
    nummern: [true, "Interne Nummer und Name für jeden Anschluss, die Rufnummern Ihres Anbieters, E-Mail-Adressen der Benutzer."],
    module: [false, "Nichts, Sie wählen nur aus."],
    push: [false, "Eigener APNs-Schlüssel von Apple oder Adresse und Schlüssel eines zentralen Push-Dienstes. Ohne Push klingeln iPhones nur bei geöffneter App."],
    mail: [false, "Mailserver, Benutzer, Kennwort und Absender. Nötig für QR-Codes und Sprachnachrichten per E-Mail."],
    testanruf: [false, "Ein Telefon oder ein Smartphone mit der Telrise-App."] };
  const bedarf = () => `<table><thead><tr><th>Schritt</th><th></th><th>Das sollte bereitliegen</th></tr></thead><tbody>${S.schritte.map((s, i) => {
    const [noetig, was] = BRAUCHT[s.id];
    return `<tr><td>${i + 1}. ${esc(s.titel)}</td><td>${s.erfuellt ? badge("ok", "erledigt") : badge(noetig ? "warn" : "neutral", noetig ? "nötig" : "optional")}</td><td>${esc(was)}</td></tr>`;
  }).join("")}</tbody></table>
    <div class="hint">Jeder Schritt lässt sich überspringen und später nachholen.</div>`;

  // ---------- Rahmen ----------
  function kopf() {
    const abg = S.stand.abgeschlossen;
    $("#kopf-card").innerHTML = `<div class="body">
      ${abg ? `<div class="msg ok">Der Assistent ist abgeschlossen. <a href="/">Zur Anlage</a>
        <button type="button" class="small" id="nochmal">Noch einmal durchlaufen</button></div>` : ""}
      ${S.installation && !abg ? `<div class="hint">Bis zum Zertifikat warnt der Browser vor der Adresse. Im Heimnetz geht die Anlage weiterhin
        über http://${esc(S.adresse || S.host_ip || "IP-Adresse-der-Anlage")}:8080.</div>` : ""}
      <div class="actions" style="flex-wrap:wrap">${S.schritte.map((s, i) => `<button type="button" class="small ${s.id === cur ? "primary" : ""}"
        ${s.erfuellt && s.id !== cur ? 'style="background:var(--ok-bg);color:var(--ok);border-color:var(--ok)"' : ""}
        data-schritt="${esc(s.id)}">${i + 1}. ${esc(s.titel)} ${s.erfuellt ? "✓" : s.zustand === "uebersprungen" ? "–" : ""}</button>`).join("")}</div>
      ${abg ? "" : `<details style="margin-top:10px" ${bedarfOffen ? "open" : ""}><summary>Welche Angaben werden gebraucht?</summary>${bedarf()}</details>`}</div>`;
    const bd = $("#kopf-card details");
    if (bd) bd.addEventListener("toggle", () => { bedarfOffen = bd.open; });
    $("#kopf-card").querySelectorAll("button[data-schritt]").forEach(b => b.addEventListener("click", () => gehe(b.dataset.schritt)));
    const n = $("#nochmal");
    if (n) n.addEventListener("click", async () => { await senden("/api/einrichtung/neu", "POST"); await neuLaden(); kopf(); });
  }

  // Grün, sobald der Schritt ausgefüllt ist, nicht erst nach „Weiter“
  const zustand = (s) => s.erfuellt ? badge("ok", "erledigt") : s.zustand === "uebersprungen" ? badge("neutral", "übersprungen") : badge("warn", "offen");

  function fuss() {
    const s = schritt(), letzter = idx() === S.schritte.length - 1;
    const el = $("#fuss");
    if (!el) return;
    if ($("#schritt-zustand")) $("#schritt-zustand").innerHTML = zustand(s);
    const frei = s.erfuellt || s.id === "module";          // Module: „Weiter“ bestätigt die Auswahl
    el.innerHTML = `<div class="actions" style="margin-top:14px">
      <button type="button" data-nav="zurueck" ${idx() === 0 ? "disabled" : ""}>Zurück</button>
      <button type="button" data-nav="ueberspringen">Überspringen</button>
      <button type="button" class="primary" data-nav="weiter" ${frei ? "" : "disabled"}>${letzter ? "Fertig" : "Weiter"}</button></div>
      <div class="hint">Später finden Sie das hier: <a href="${ANLAGE}#${esc(WO[s.id][0])}" target="_blank" rel="noopener">${esc(WO[s.id][1])}</a>.
        ${s.erfuellt ? "" : "„Weiter“ geht, sobald der Schritt erledigt ist."}</div><div class="msg" id="fuss-msg"></div>`;
    el.querySelectorAll("button[data-nav]").forEach(b => b.addEventListener("click", () => navigieren(b.dataset.nav)));
  }

  async function navigieren(wie) {
    const s = schritt(), i = idx();
    if (wie === "zurueck") { if (i > 0) gehe(S.schritte[i - 1].id); return; }
    const r = await senden(`/api/einrichtung/schritt/${encodeURIComponent(s.id)}`, "PUT", { zustand: wie === "weiter" ? "erledigt" : "uebersprungen" });
    if (!r.ok) { meldung($("#fuss-msg"), false, r.error || "Fehler"); return; }
    if (i === S.schritte.length - 1) { await beenden(); return; }
    await neuLaden();
    gehe(S.schritte[i + 1].id);
  }

  async function beenden() {
    const r = await senden("/api/einrichtung/abschliessen", "POST");
    if (!r.ok) { meldung($("#fuss-msg"), false, r.error || "Fehler"); return; }
    location.href = "/";
  }

  async function gehe(id) {
    gen++;
    const g = gen;
    cur = id;
    if (!await neuLaden()) { await warte(3000); if (g === gen) gehe(id); return; }
    if (g !== gen) return;
    kopf();
    const s = schritt();
    $("#schritt-card").innerHTML = `<h2>${idx() + 1}. ${esc(s.titel)} <span id="schritt-zustand">${zustand(s)}</span></h2>
      <div class="body" id="inhalt"><div class="empty">Lädt …</div></div><div class="body" id="fuss"></div>`;
    fuss();
    await SCHRITTE[id]($("#inhalt"), g);
  }

  const aktuell = (g) => g === gen;
  let standTimer = null;            // höchstens ein Neuversuch gleichzeitig
  async function stand() {          // nach einer Änderung: Haken und Weiter neu; scheitert das Laden, nach 3 s noch einmal
    const g = gen;
    clearTimeout(standTimer); standTimer = null;
    if (await neuLaden()) { kopf(); fuss(); return; }
    standTimer = setTimeout(() => { standTimer = null; if (aktuell(g)) stand(); }, 3000);
  }

  // ---------- 1. Name und Zertifikat ----------
  async function schrittName(el, g) {
    let A = await api("/api/acme");
    if (!aktuell(g)) return;
    if (!A.ok) { el.innerHTML = `<div class="msg bad">${esc(A.error || "Fehler")}</div>`; return; }
    const st = A.settings, c = A.cert;
    const vorlage = (p) => ((A.providers[p] || {}).vars || []).map(k => `${k}=`).join("\n");
    const dns = Object.entries(A.providers).filter(([k]) => !["duckdns", "ipv64"].includes(k));
    const prov = dns.some(([k]) => k === st.provider) ? st.provider : (dns[0] || [""])[0];
    const N = S.namen || {}, name0 = N.name || (st.domains || [])[0] || "";
    el.innerHTML = `
      <div class="hint">Telefone, Apps und Adressen benutzen Namen statt IP-Adressen: Ihre Domain und den Namen dieses Servers.</div>
      <form id="f-namen" autocomplete="off">
        <div class="row">${feld("domain", "Domain", N.domain || "", 'required placeholder="example.de" autocapitalize="none" spellcheck="false"')}
          ${feld("name", "Name dieses Servers", name0, 'required placeholder="telefon.example.de" autocapitalize="none" spellcheck="false"')}</div>
        <div class="hint">Die Domain steht in den Adressen (name@example.de) und ist die SIP-Domain der Geräte. Der Name muss im DNS Ihres Netzes auf
          ${esc(S.host_ip || "")} zeigen.</div>
        <div class="actions"><button type="submit" class="primary">Speichern</button></div>
        <div class="msg" id="namen-msg"></div><div id="namen-dns"></div></form>
      <h4 style="margin:16px 0 4px">Zertifikat</h4>
      <div class="hint">Für verschlüsselte Verbindungen und Apps unterwegs braucht die Anlage ein Zertifikat (Let's Encrypt).</div>
      <div>Zertifikat: ${c ? badge(c.days > 30 ? "ok" : "warn", `gültig bis ${new Date(c.until * 1000).toLocaleDateString("de-DE")}`) + " " + esc(c.names.join(", "))
        : badge("neutral", "noch keins")}</div>
      <form id="f-name" autocomplete="off">
        <div class="row">${auswahl("art", "Ich habe", [["eigen", "Einen eigenen Namen"], ["duckdns", "DuckDNS"], ["ipv64", "IPv64"]], "eigen")}
          ${feld("name", "Name im Zertifikat", name0, 'required placeholder="telefon.example.de" autocapitalize="none" spellcheck="false"')}</div>
        <div id="teil-eigen">
          ${A.http_moeglich ? `<div class="row">${auswahl("pruefung", "Prüfung", [["http", "Über Port 80 (HTTP)"], ["dns", "Über den DNS-Anbieter"]],
              st.methode === "dns" && (st.env || c) ? "dns" : "http")}<div></div></div>
            <div class="hint" id="teil-http">Die Prüfung läuft über Port 80: Der Name muss auf diese Anlage zeigen, und Port 80 muss von außen ankommen.</div>` : ""}
          <div id="teil-dns">
            <div class="hint">Die Prüfung läuft über einen TXT-Eintrag beim DNS-Anbieter (lego); Port 80 ist dafür nicht nötig.</div>
            <div class="row">${auswahl("provider", "DNS-Anbieter", dns.map(([k, p]) => [k, p.name]), prov)}<div></div></div>
            <div><label>Zugangsdaten (NAME=Wert, eine Zeile je Variable)</label>
              <textarea name="env" class="mono" rows="3" spellcheck="false" style="width:100%">${esc(st.env || vorlage(prov))}</textarea></div>
          </div>
        </div>
        <div id="teil-duckdns" hidden>${feld("duckdns", "DuckDNS-Token", "", 'type="password" autocomplete="new-password"')}</div>
        <div id="teil-ipv64" hidden>${feld("ipv64", "IPv64-API-Schlüssel", "", 'type="password" autocomplete="new-password"')}</div>
        <div class="row">${feld("email", "E-Mail-Adresse für Let's Encrypt (Hinweise bei Problemen)", st.email || "", 'type="email"')}<div></div></div>
        <div class="actions"><button type="button" id="pruefen">Prüfen</button>
          <button type="submit" class="primary" id="ausstellen">Ausstellen</button></div>
        <div id="dns-out"></div><div class="msg" id="name-msg"></div><div id="acme-out"></div></form>`;
    const fn = $("#f-namen", el);
    // Domain und Name speichern, die Domain wird auch SIP-Domain. true: gilt jetzt, false: Fehler steht in m, null: Schritt verlassen
    const namenSpeichern = async (m, ersatz) => {
      const r = await senden("/api/einrichtung/namen", "PUT", { domain: fn.elements.domain.value, name: fn.elements.name.value.trim() || ersatz });
      if (!aktuell(g)) return null;
      if (!r.ok) { meldung(m, false, r.error || "Fehler"); return false; }
      fn.elements.domain.value = r.domain; fn.elements.name.value = r.name;
      st.domains = [r.name, ...(st.domains || []).filter(d => d !== r.name && d !== name0)];
      $("#namen-dns", el).innerHTML = r.da ? "" : `<div class="msg warn">Der Name ${esc(r.name)} zeigt im DNS noch nicht auf diesen Server. Bitte dort eintragen: ${esc(r.name)}, Typ A, ${esc(S.host_ip || "")}. Bis dahin bekommen Telefone die IP-Adresse.</div>`;
      const U = S.installation && N.sip_domain !== r.domain ? await umgebungSetzen({ SIP_DOMAIN: r.domain }, m, g, S.leer) : "";
      if (!aktuell(g) || U === null) return null;
      if (U) { meldung(m, false, U); return false; }
      N.sip_domain = N.domain = r.domain;
      return true;
    };
    fn.addEventListener("submit", async (e) => {
      e.preventDefault();
      const m = $("#namen-msg", el), knopf = $("button[type=submit]", fn);
      knopf.disabled = true;
      try {
        if (!await namenSpeichern(m)) return;
        $("#f-name", el).elements.name.value = fn.elements.name.value;
        meldung(m, true, "Gespeichert.");
        await stand();
      } finally { knopf.disabled = false; }
    });
    fn.elements.name.addEventListener("change", () => {        // telefon.example.de -> example.de vorschlagen
      const t = fn.elements.name.value.trim().split(".");
      if (!fn.elements.domain.value && t.length > 2) fn.elements.domain.value = t.slice(1).join(".");
    });
    const f = $("#f-name", el);
    const zeige = () => { const a = f.elements.art.value;
      ["eigen", "duckdns", "ipv64"].forEach(k => { $(`#teil-${k}`, el).hidden = k !== a; });
      const http = !!f.elements.pruefung && f.elements.pruefung.value === "http";
      $("#teil-dns", el).hidden = http;
      if (f.elements.pruefung) $("#teil-http", el).hidden = !http; };
    f.elements.art.addEventListener("change", zeige);
    if (f.elements.pruefung) f.elements.pruefung.addEventListener("change", zeige);
    f.elements.provider.addEventListener("change", () => {
      f.elements.env.value = f.elements.provider.value === st.provider && st.env ? st.env : vorlage(f.elements.provider.value); });
    $("#pruefen", el).addEventListener("click", async () => {
      const out = $("#dns-out", el), name = f.elements.name.value.trim();
      const r = await api("/api/einrichtung/dns?name=" + encodeURIComponent(name));
      if (!aktuell(g)) return;
      out.innerHTML = r.ok ? `<div class="msg ${r.warnung ? "bad" : "ok"}"></div>` : `<div class="msg bad"></div>`;
      $(".msg", out).textContent = r.ok ? `${(r.ips || []).length ? "Zeigt auf " + r.ips.join(", ") + ". " : "Der Name hat noch keine Adresse. "}${r.hinweis || ""}` : (r.error || "Fehler");
    });
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (verfolgtGen === g) return;            // es wird schon ausgestellt
      const knopf = $("#ausstellen", el);
      if (knopf) knopf.disabled = true;
      const art = f.elements.art.value, name = f.elements.name.value.trim(), m = $("#name-msg", el);
      let methode = "dns", provider = "", env = "";
      if (art === "duckdns") { provider = "duckdns"; env = "DUCKDNS_TOKEN=" + f.elements.duckdns.value.trim(); }
      else if (art === "ipv64") { provider = "ipv64"; env = "IPV64_API_KEY=" + f.elements.ipv64.value.trim(); }
      else if (f.elements.pruefung && f.elements.pruefung.value === "http") methode = "http";
      else { provider = f.elements.provider.value; env = f.elements.env.value; }
      meldung(m, true, "Wird gespeichert …");
      // Wer oben nicht auf „Speichern“ gedrückt hat, behielte sonst die IP-Adresse als SIP-Domain
      if (!N.domain || N.domain !== fn.elements.domain.value.trim().toLowerCase() || S.installation && N.sip_domain !== N.domain) {
        const da = await namenSpeichern(m, name);
        if (!da) { if (da === false && knopf) knopf.disabled = false; return; }
        meldung(m, true, "Wird gespeichert …");
      }
      const s = await senden("/api/acme", "POST", { domains: [name, ...(st.domains || []).slice(1).filter(d => d !== name)].join(", "), methode, provider, env, email: f.elements.email.value.trim(),
        resolver: st.resolver || "", wait: st.wait, staging: false, auto: true });
      if (!s.ok) { meldung(m, false, s.error || "Fehler"); if (knopf) knopf.disabled = false; return; }
      const i = await senden("/api/acme/issue", "POST");
      if (!i.ok) { meldung(m, false, i.error || "Fehler"); if (knopf) knopf.disabled = false; return; }
      m.className = "msg"; m.textContent = "";
      await verfolgen(el, g);
    });
    zeige();
    if (A.state && A.state.running) verfolgen(el, g);
  }

  let verfolgtGen = -1;
  async function verfolgen(el, g) {          // alle 3 s fragen, bis lego fertig ist; telrise startet danach kurz neu
    if (verfolgtGen === g) return;
    verfolgtGen = g;
    const knopf = $("#ausstellen", el);       // gesperrt, solange gefragt wird (auch beim Öffnen mit laufendem lego)
    if (knopf) knopf.disabled = true;
    const fertig = () => { verfolgtGen = -1; if (knopf && aktuell(g)) knopf.disabled = false; };
    const out = $("#acme-out", el);
    const t0 = Date.now();
    for (;;) {
      const A = await api("/api/acme");
      if (!aktuell(g)) return;
      const s = A.state || {};
      if (!A.ok) {
        out.innerHTML = `<div class="msg ok" id="acme-msg"></div>`;
        $("#acme-msg", out).textContent = Date.now() - t0 > 180000 ? "telrise antwortet nicht. Bitte die Seite neu laden."
          : "telrise startet neu …";
        if (Date.now() - t0 > 180000) { fertig(); return; }
        await warte(3000);
        if (!aktuell(g)) return;
        continue;
      }
      out.innerHTML = `<div class="msg ${s.running ? "ok" : s.ok === false ? "bad" : "ok"}" id="acme-msg"></div><pre class="mono" id="acme-log" hidden
        style="white-space:pre-wrap;font-size:11.5px;max-height:260px;overflow:auto"></pre>`;
      $("#acme-msg", out).textContent = s.running ? "Das Zertifikat wird ausgestellt, das dauert bis zu einigen Minuten …"
        : s.ok === false ? "Das Ausstellen ist fehlgeschlagen. Protokoll siehe unten." : A.cert ? "Das Zertifikat ist da." : "";
      if (s.log && s.ok === false) { const l = $("#acme-log", out); l.hidden = false; l.textContent = s.log; }
      if (!s.running) { fertig(); await stand(); return; }
      await warte(3000);
      if (!aktuell(g)) return;
    }
  }

  // ---------- 2. Anbindung ----------
  const ZUSTAND = { "angemeldet": ["ok", "angemeldet"], "ohne Anmeldung": ["neutral", "ohne Anmeldung"], "abgelehnt": ["bad", "abgelehnt – Benutzername oder Kennwort falsch?"],
    "nicht erreichbar": ["bad", "nicht erreichbar"], "meldet sich an": ["warn", "meldet sich an …"], "": ["warn", "wird geprüft …"] };
  const NAMEN = { provider: "Festnetz", siptrunk: "SIP-Trunk", fritzbox: "Fritz!Box", trunk: "TK-Anlage" };

  async function schrittAnbindung(el, g) {
    const D = await api("/api/anlage");
    if (!aktuell(g)) return;
    if (!D.ok) { el.innerHTML = `<div class="msg bad">${esc(D.error || "Fehler")}</div>`; return; }
    const bereits = D.leitungen.length > 0;
    el.innerHTML = `<div class="hint">Die Anlage braucht eine Verbindung nach draußen: zu einem Provider, einer Fritz!Box oder einer anderen TK-Anlage.
        Ohne sie sind keine Anrufe nach draußen möglich, auch nicht 110 und 112.</div>
      <div id="leitungen"></div><div id="gegenstelle"></div><div id="leitung-form"></div>`;
    const tk = D.leitungen.find(l => l.art === "trunk");
    if (tk) $("#gegenstelle", el).innerHTML = gegenstelle(D, tk);
    leitungenZeigen(el, D, (l) => leitungForm(el, g, D, l));
    if (bereits) { pruefenLeitungen(el, g, (l) => leitungForm(el, g, D, l)); return; }
    leitungForm(el, g, D, null);
    if (S.stand.anbindung === "intern") {
      $("#leitungen", el).insertAdjacentHTML("beforebegin", `<div class="msg bad">Nur intern: Es gibt keinen Notruf (110, 112) und keine Anrufe nach draußen.</div>`);
    }
  }

  // Was die andere TK-Anlage eintragen muss: Asterisk nimmt Leitungen nur auf UDP 5080 an (installation/docker-compose.yml)
  // und erkennt sie an der Adresse (identify), Codecs und DTMF wie waehlplan.pjsip
  function gegenstelle(D, l) {
    const ip = D.adresse || D.host_ip || "<IP dieser Anlage>", istIp = /^[\d.]+$/.test(ip);
    const beispiel = `dial-peer voice <Nummer> voip\n destination-pattern <Rufnummern dieser Anlage>\n session protocol sipv2\n` +
      ` session target ${istIp ? "ipv4" : "dns"}:${ip}:5080\n session transport udp\n codec g711alaw`;     // ohne Codec-Zeile nähme die CME G.729
    return `<div class="hint"><b>Auf der anderen TK-Anlage eintragen</b>
      <ul style="margin:6px 0 6px 18px;padding:0">
        <li>Gegenstelle <b>${esc(ip)}</b>, Port <b>5080</b>, <b>UDP</b>, ohne Anmeldung. Diese Anlage erkennt die andere an ihrer Adresse${l ? ` (${esc(l.host)})` : ""}.</li>
        <li>Anrufe hierher an die Rufnummern, die in dieser Anlage angelegt sind (Schritt „Nummern und Benutzer“), mit der Nummer in der Zieladresse (Request-URI).</li>
        <li>Anrufe von hier kommen von ${esc(ip)}; die andere Anlage muss sie annehmen.</li>
        <li>Codecs G.722 oder G.711; Tasten (DTMF) nach RFC 2833.</li>
      </ul>
      Bei der Cisco CME zum Beispiel ein Dial-Peer (er macht die Adresse zugleich vertrauenswürdig):
      <pre style="margin:6px 0 0;white-space:pre-wrap">${esc(beispiel)}</pre></div>`;
  }

  // Formular für eine neue (l = null) oder vorhandene Leitung; Kennwort leer = unverändert
  function leitungForm(el, g, D, l) {
    const box = $("#leitung-form", el);
    const arten = [["provider", "Provider (SIP-Anschluss)"], ["siptrunk", "SIP-Trunk (ein Konto, mehrere Rufnummern)"], ["fritzbox", "Fritz!Box"], ["trunk", "TK-Anlage (feste Adresse)"]];
    const startArt = l && arten.some(([k]) => k === l.art) ? l.art : "provider";
    box.innerHTML = `<form id="f-leitung" autocomplete="off">
        ${l ? `<h4 style="margin:12px 0 4px"></h4>` : ""}
        <div class="row">${auswahl("art", "Verbindung", arten, startArt)}
          ${feld("name", "Name", l ? l.name : NAMEN.provider, 'required maxlength="60"')}</div>
        <div class="row">${feld("host", "Server", l ? l.host : "", 'required autocapitalize="none" spellcheck="false"')}${feld("port", "Port", l ? l.port : D.vorgaben.provider.port, 'type="number" min="1" max="65535" required')}</div>
        <div class="row" id="zugang">${feld("benutzer", "Benutzername", l ? l.benutzer || "" : "", 'autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="100"')}
          <div><label>Kennwort</label><input name="kennwort" type="password" autocomplete="new-password" maxlength="128"
            ${l && l.kennwort_gesetzt ? 'placeholder="gesetzt – leer lassen = unverändert"' : ""}></div></div>
        <div class="hint" id="art-hinweis"></div>
        ${!l && !D.standorte[0].notruf_leitung ? `<div class="hint">Auch 110 und 112 gehen über diese Leitung. Ändern lässt sich das im Schritt „Nummern und Benutzer“.</div>` : ""}
        <div class="actions"><button type="submit" class="primary">${l ? "Speichern" : "Anlegen"}</button>
          ${l ? `<button type="button" id="abbrechen">Abbrechen</button>` : `<button type="button" id="intern">Nur intern, ohne Verbindung nach draußen</button>`}</div>
        <div class="msg" id="leitung-msg"></div></form>`;
    const f = $("#f-leitung", box);
    if (l) { $("h4", f).textContent = `Leitung ${l.name} ändern`; f.scrollIntoView({ block: "nearest" }); }
    const art = () => f.elements.art.value;
    const hinweis = () => {
      const v = D.vorgaben[art()] || D.vorgaben.provider;
      $("#zugang", f).hidden = !v.anmelden && art() === "trunk";
      $("#art-hinweis", el).textContent = art() === "fritzbox"
        ? "In der Fritz!Box ein Telefoniegerät „Telefon (mit und ohne Anrufbeantworter)“ mit Anschluss „LAN/WLAN“ anlegen. Dessen Benutzername und Kennwort gehören hierher."
        : art() === "trunk" ? "Die andere TK-Anlage muss diese Anlage als Gegenstelle eintragen; es wird keine Anmeldung nötig."
        : "Server, Benutzername und Kennwort stehen in den Zugangsdaten Ihres Providers.";
      // Bei einer neuen TK-Anlage steht über dem Formular, was drüben einzutragen ist
      if (!l) $("#gegenstelle", el).innerHTML = art() === "trunk" ? gegenstelle(D, null) : "";
    };
    f.elements.art.addEventListener("change", () => {       // andere Art: Vorgaben für Name und Port
      f.elements.name.value = NAMEN[art()]; f.elements.port.value = (D.vorgaben[art()] || D.vorgaben.provider).port; hinweis(); });
    hinweis();
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const m = $("#leitung-msg", f), v = D.vorgaben[art()] || D.vorgaben.provider;
      const b = { art: art(), name: f.elements.name.value, host: f.elements.host.value.trim(),
        benutzer: f.elements.benutzer.value.trim(), kennwort: f.elements.kennwort.value, port: f.elements.port.value };
      if (!l || art() !== l.art) b.transport = v.transport;   // beim Ändern bleibt der Transport, sonst Vorgabe der Art
      // TK-Anlage ohne Anmeldung (Formular ohne Zugang): Anmeldung aus. Stand sie noch an (früher von der Fritz!Box
      // übernommen), passen auch Format, gerufene Nummer und Absender nicht: dann die Vorgaben der TK-Anlage.
      if (art() === "trunk" && !v.anmelden) {
        b.anmelden = 0;
        if (l && l.anmelden) for (const k of ["format", "gerufen", "absender"]) b[k] = v[k];
      }
      if (!l) b.standort = D.standorte[0].id;
      const r = await senden(`/api/anlage/leitung/${l ? l.id : "neu"}`, "PUT", b);
      if (!r.ok) { meldung(m, false, r.error || "Fehler"); return; }
      const ort = D.standorte[0];                             // erste Leitung: zugleich Notrufleitung, eine gewählte bleibt
      const n = !l && !ort.notruf_leitung ? await senden(`/api/anlage/standort/${encodeURIComponent(ort.id)}`, "PUT",
        { name: ort.name, vorwahl: ort.vorwahl || "", notruf_leitung: r.id }) : { ok: true };
      await senden("/api/einrichtung/schritt/anbindung", "PUT", { zustand: schritt().zustand, wahl: "leitung" });
      await stand();
      if (!aktuell(g)) return;
      await schrittAnbindung(el, g);
      if (!n.ok && aktuell(g)) $("#leitungen", el).insertAdjacentHTML("beforebegin",
        `<div class="msg bad">Die Notrufleitung wurde nicht eingetragen. Bitte im Schritt „Nummern und Benutzer“ wählen.</div>`);
    });
    if (l) { $("#abbrechen", f).addEventListener("click", () => { box.textContent = ""; }); return; }
    $("#intern", f).addEventListener("click", async () => {
      if (!confirm("Ohne Verbindung nach draußen gibt es keine Anrufe nach draußen und keinen Notruf (110, 112). Trotzdem nur intern einrichten?")) return;
      const r = await senden("/api/einrichtung/schritt/anbindung", "PUT", { zustand: "erledigt", wahl: "intern" });
      if (!r.ok) { meldung($("#leitung-msg", f), false, r.error || "Fehler"); return; }
      await stand();
      if (aktuell(g)) await schrittAnbindung(el, g);
    });
  }

  function leitungenZeigen(el, D, aendern) {
    const box = $("#leitungen", el);
    box.textContent = "";
    for (const l of D.leitungen) {
      const z = ZUSTAND[l.zustand] || ["warn", l.zustand];
      const zeile = document.createElement("div");
      zeile.style.padding = "4px 0";
      zeile.innerHTML = `<b></b> <span class="muted"></span> ${badge(z[0], z[1])} <button type="button" class="small">Ändern</button>`;
      zeile.querySelector("b").textContent = l.name;
      zeile.querySelector(".muted").textContent = l.host;
      zeile.querySelector("button").addEventListener("click", () => aendern(l));
      for (const h of D.hinweise.filter(h => h.stufe !== "info" && h.text.startsWith(`Leitung ${l.name}:`))) {
        const m = document.createElement("div");
        m.className = "msg bad";
        m.textContent = h.text;
        zeile.appendChild(m);
      }
      box.appendChild(zeile);
    }
  }

  async function pruefenLeitungen(el, g, aendern) {      // Zustand alle 2 s, bis alle angemeldet sind, längstens 60 s
    for (let t = 0; t < 30; t++) {
      await warte(2000);
      if (!aktuell(g)) return;
      const D = await api("/api/anlage");
      if (!aktuell(g) || !D.ok) return;
      leitungenZeigen(el, D, aendern);
      if (D.leitungen.every(l => ["angemeldet", "ohne Anmeldung", "abgelehnt"].includes(l.zustand))) return;
    }
  }

  // ---------- 4. Nummern und Benutzer ----------
  async function schrittNummern(el, g) {
    const [D, U] = await Promise.all([api("/api/anlage"), api("/api/users")]);
    if (!aktuell(g)) return;
    if (!D.ok) { el.innerHTML = `<div class="msg bad">${esc(D.error || "Fehler")}</div>`; return; }
    const ort = D.standorte[0], mitLeitung = D.leitungen.length > 0;
    const an = D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}`]);
    // Benutzer aus dem AD (Schritt davor) lassen sich auswählen statt eintippen
    const ausAd = (U.ok ? U.users || [] : []).filter(u => u.ad && !u.gesperrt).sort((a, b) => (a.name || a.key).localeCompare(b.name || b.key));
    // Nur Nummern, zu denen es noch einen Anschluss gibt: Nach dem Löschen steht der Benutzer wieder zur Auswahl
    const nummern = (u) => (u.numbers || []).filter(n => an.some(x => x[0] === n));
    const person = (u) => [u.key, `${u.name || u.key} (${nummern(u).join(", ") || u.ad_nummer || u.key})`];
    // Wem welcher Anschluss gehört; zuordnen lassen sich hier nur die übrigen (mehrere Benutzer je Anschluss: Tab Benutzer)
    const belegt = (U.ok ? U.users || [] : []).flatMap(u => nummern(u).map(n => [n, u]));
    const frei = an.filter(x => !belegt.some(b => b[0] === x[0]));
    const muster = D.kurz_muster || (D.anschluesse.length ? "" : "XXX");
    const ohneNummer = ausAd.filter(u => !nummern(u).length);
    el.innerHTML = `
      <h3>Erster Anschluss</h3>
      <div class="hint">Ein Anschluss ist eine Nummer, unter der Telefon und App erreichbar sind, zum Beispiel 21.</div>
      ${D.anschluesse.length ? `<div id="liste-an"></div>` : ""}
      <form id="f-anschluss" autocomplete="off">
        ${ohneNummer.length ? `<div class="row">${auswahl("person", "Für Benutzer aus dem Active Directory", [["", "– keinen –"], ...ohneNummer.map(person)], "")}<div></div></div>` : ""}
        <div class="row">${feld("rufnummer", mitLeitung ? "Rufnummer mit Vorwahl (leer = nur intern)" : "Rufnummer mit Vorwahl (nur für das Muster)", "", 'inputmode="tel" placeholder="03027 1111"')}
          ${mitLeitung ? auswahl("leitung", "Leitung", D.leitungen.map(l => [l.id, l.name])) : "<div></div>"}</div>
        <div class="row">${feld("muster", "Muster für die interne Nummer", muster, 'class="mono" maxlength="4" placeholder="z. B. XXX oder 1XX" autocapitalize="characters"')}<div></div></div>
        <div class="hint">Jedes X steht für eine Ziffer vom Ende der Rufnummer: XXX macht aus …4191286 die interne Nummer 286, 1XX aus …4191078 die 178.</div>
        <div class="row">${feld("nummer", "Interne Nummer (2 bis 5 Ziffern)", "", 'required inputmode="numeric" placeholder="21"')}
        ${feld("name", "Name", "", 'required maxlength="60" placeholder="Empfang"')}</div>
        <div class="actions"><button type="submit" class="primary">${D.anschluesse.length ? "Weiteren Anschluss anlegen" : "Anschluss anlegen"}</button></div><div class="msg"></div></form>
      ${mitLeitung ? `<h3>Weitere Rufnummern</h3>
        <div class="hint">Nur für zusätzliche Nummern. Die eigene Rufnummer eines Anschlusses tragen Sie oben ein.</div>
        ${D.rufnummern.length ? `<div id="liste-ruf"></div>` : ""}
        <form id="f-ruf" autocomplete="off"><div class="row">${feld("nummer", "Rufnummer mit Vorwahl", "", 'required inputmode="tel" placeholder="03027 1111"')}
          ${auswahl("leitung", "Leitung", D.leitungen.map(l => [l.id, l.name]))}</div>
          <div class="row">${auswahl("ziel", "Klingelt bei", an)}<div></div></div>
          <div class="actions"><button type="submit" class="primary" ${an.length ? "" : "disabled"}>Rufnummer anlegen</button></div><div class="msg"></div></form>
        <h3>Notruf</h3>
        <div class="hint">Über diese Leitung gehen 110 und 112 hinaus. Ohne Auswahl nimmt die Anlage eine der angemeldeten Leitungen.</div>
        <form id="f-notruf"><div class="row">${auswahl("notruf", `Notrufleitung für ${ort.name}`, [["", "keine feste Leitung"], ...D.leitungen.map(l => [l.id, l.name])], ort.notruf_leitung ?? "")}<div></div></div>
          <div class="actions"><button type="submit">Speichern</button></div><div class="msg"></div></form>` : ""}
      <h3>Benutzer</h3>
      <div class="hint">Der Benutzer bekommt den QR-Code zum Einrichten der App per Mail, wenn dafür ein Mailserver eingerichtet ist.</div>
      ${belegt.length ? `<div id="liste-benutzer"></div>` : ""}
      ${!an.length ? `<div class="hint">Legen Sie zuerst oben einen Anschluss an.</div>` : !frei.length ? `<div class="hint">Jeder Anschluss hat einen Benutzer.</div>` : `
      <form id="f-benutzer" autocomplete="off">
        <div class="row">${auswahl("nummer", "Anschluss ohne Benutzer", frei)}
        ${ausAd.length ? auswahl("person", "Gehört", [["", "– bitte wählen –"], ...ausAd.map(person), ["@", "– anderer, mit E-Mail-Adresse –"]], "") : "<div></div>"}</div>
        <div class="row" id="teil-email"><div><label>E-Mail-Adresse</label><input name="email" type="email" placeholder="name@example.de"></div><div></div></div>
        <div class="actions"><button type="submit" class="primary">Zuordnen</button></div><div class="msg"></div></form>`}`;
    const fa = $("#f-anschluss", el).elements, fb = $("#f-benutzer", el) ? $("#f-benutzer", el).elements : null;
    // Interne Nummer aus der Rufnummer wie kurznummer.aus_muster; selbst Getipptes bleibt stehen
    let selbst = false;
    const internVorschlagen = () => {
      const m = fa.muster.value.trim().toUpperCase(), z = e164(fa.rufnummer.value).replace(/[^0-9]/g, "");
      if (selbst || !/^[1-9X][0-9X]{2,3}$/.test(m)) return;
      const ende = z.slice(-m.length), n = [...m].map((c, i) => c === "X" ? ende[i] : c).join("");
      fa.nummer.value = z.length >= 6 && /^[1-9]\d+$/.test(n) ? n : "";
    };
    fa.rufnummer.addEventListener("input", internVorschlagen);
    fa.muster.addEventListener("input", internVorschlagen);
    fa.nummer.addEventListener("input", () => { selbst = fa.nummer.value.trim() !== ""; });
    if (fa.person) fa.person.addEventListener("change", () => {
      const u = ausAd.find(x => x.key === fa.person.value);
      if (!u) return;
      fa.name.value = (u.name || u.key).slice(0, 60);
      const nr = String(u.ad_nummer || "").replace(/\(0\)/g, "").replace(/[\s/().\-\u00a0\u2010-\u2015]/g, "");      // wie adsync.nummer_finden
      selbst = /^[1-9]\d{1,4}$/.test(nr);         // steht im AD schon eine interne Nummer
      fa.rufnummer.value = /^(\+|0)\d{5,}$/.test(nr) ? e164(nr) : "";
      fa.nummer.value = selbst ? nr : "";
      internVorschlagen();
    });
    if (fb) {
      const emailZeigen = () => { const von_hand = !fb.person || fb.person.value === "@"; $("#teil-email", el).hidden = !von_hand; fb.email.required = von_hand; };
      if (fb.person) { fb.person.required = true; fb.person.addEventListener("change", emailZeigen); }
      emailZeigen();
    }
    const zuordnen = async (key, nummer) => {
      const L = await api("/api/users");              // vorhandene Nummern und SIP-Domain des Benutzers behalten
      if (!L.ok) return L;
      const alt = (L.users || []).find(u => u.key === key) || {};
      return senden(`/api/users/${encodeURIComponent(key)}`, "PUT",
        { numbers: [...new Set([...(alt.numbers || []), nummer])], sip_domain: alt.sip_domain || "" });
    };
    const weiter = async () => { await stand(); if (aktuell(g)) await schrittNummern(el, g); };
    // Vorhandenes mit „Löschen“: Falsch Eingetipptes lässt sich so im Assistenten korrigieren (löschen, neu anlegen)
    const liste = (box, eintraege, art) => {
      if (!box) return;
      box.textContent = "";
      for (const [key, text] of eintraege) {
        const z = document.createElement("div");
        z.style.padding = "2px 0";
        z.innerHTML = `<span></span> <button type="button" class="small">Löschen</button> <span class="msg" style="display:inline"></span>`;
        z.firstElementChild.textContent = text;
        z.querySelector("button").addEventListener("click", async () => {
          if (!confirm(`${text} löschen?`)) return;
          const r = await senden(`/api/anlage/${art}/${encodeURIComponent(key)}`, "DELETE");
          if (!r.ok) { meldung(z.querySelector(".msg"), false, r.error || "Fehler"); return; }
          await weiter();
        });
        box.appendChild(z);
      }
    };
    liste($("#liste-an", el), D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}`]), "anschluss");
    liste($("#liste-ruf", el), D.rufnummern.map(r => [r.e164, `${r.e164} → ${r.ziel}`]), "rufnummer");
    const lb = $("#liste-benutzer", el);
    if (lb) for (const [nr, u] of belegt) {
      const z = document.createElement("div");
      z.style.padding = "2px 0";
      z.innerHTML = `<span></span> <button type="button" class="small">Lösen</button> <span class="msg" style="display:inline"></span>`;
      z.firstElementChild.textContent = `${nr} → ${u.name || u.key}`;
      z.querySelector("button").addEventListener("click", async () => {
        const r = await senden(`/api/users/${encodeURIComponent(u.key)}`, "PUT", { numbers: u.numbers.filter(n => n !== nr), sip_domain: u.sip_domain || "" });
        if (!r.ok) { meldung(z.querySelector(".msg"), false, r.error || "Fehler"); return; }
        await weiter();
      });
      lb.appendChild(z);
    }
    const absenden = (form, tun) => $(form, el) && $(form, el).addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target, m = $(".msg", f);
      const r = await tun(f);
      if (!r.ok) { meldung(m, false, r.error || "Fehler"); return; }
      await weiter();
      const neu = $(form, el);
      if (neu) meldung($(".msg", neu), true, "Gespeichert.");
    });
    absenden("#f-anschluss", async f => {
      const nummer = f.elements.nummer.value.trim(), key = f.elements.person ? f.elements.person.value : "";
      const m = f.elements.muster.value.trim().toUpperCase(), ruf = f.elements.rufnummer.value.trim();
      if (m !== (D.kurz_muster || "")) {
        const k = await senden("/api/kurznummern", "PUT", { muster: m });
        if (!k.ok) return k;
      }
      const r = await senden(`/api/anlage/anschluss/${encodeURIComponent(nummer)}`, "PUT", { neu: true, name: f.elements.name.value, standort: ort.id,
        ...(mitLeitung && ruf ? { rufnummer: e164(ruf), leitung: f.elements.leitung.value } : {}) });
      return r.ok && key ? zuordnen(key, nummer) : r;
    });
    absenden("#f-ruf", f => senden(`/api/anlage/rufnummer/${encodeURIComponent(e164(f.elements.nummer.value))}`, "PUT",
      { neu: true, leitung: f.elements.leitung.value, ziel: f.elements.ziel.value }));
    absenden("#f-notruf", f => senden(`/api/anlage/standort/${encodeURIComponent(ort.id)}`, "PUT",
      { name: ort.name, vorwahl: ort.vorwahl || "", notruf_leitung: f.elements.notruf.value || null }));
    absenden("#f-benutzer", f => zuordnen(f.elements.person && f.elements.person.value !== "@" ? f.elements.person.value : f.elements.email.value.trim().toLowerCase(), f.elements.nummer.value));
  }

  // ---------- 5. Module ----------
  async function schrittModule(el) {
    el.innerHTML = `<div class="hint">Wählen Sie, was die Anlage können soll. Das lässt sich später im Tab Module ändern.</div>
      <section class="card" id="modul-karte"></section>`;
    if (window.ModulKarte) await window.ModulKarte($("#modul-karte", el));
    else $("#modul-karte", el).textContent = "Die Modulliste konnte nicht geladen werden.";
  }

  // Werte der .env (Push-Dienst, Mailversand) ändert der Dienste-Agent (umgebung.py). telrise startet dabei neu, Fehler beim
  // Nachfragen sind so lange erwartet. Gibt den Fehlertext zurück, "" = übernommen, null = abgebrochen.
  // ohneFrage: Der Neustart steht schon als Hinweis im Schritt. Ein vom Browser unterdrücktes confirm() gälte sonst als Abbruch
  async function umgebungSetzen(werte, m, g, ohneFrage) {
    const put = (mehr) => senden("/api/umgebung", "PUT", { werte, ...mehr });
    let r = await put(ohneFrage ? { bestaetigt: true } : {});
    if (!r.ok && r.bestaetigen) {
      if (!confirm(r.bestaetigen.join("\n\n") + "\n\nTrotzdem speichern?")) return "Nicht gespeichert: Die Rückfrage wurde abgebrochen.";
      r = await put({ bestaetigt: true });
    }
    if (!r.ok) return r.error || "Fehler";
    if (!r.auftrag) return "";                     // steht schon so in der .env
    for (let fehler = 0; aktuell(g);) {
      await warte(2000);
      const j = await api(`/api/dienste/auftrag/${encodeURIComponent(r.auftrag)}`);
      if (j.ok && j.auftrag) {
        fehler = 0;
        if (j.auftrag.zustand === "fertig") return "";
        if (j.auftrag.zustand === "fehler") return j.auftrag.meldung || "Fehlgeschlagen.";
        meldung(m, true, "Wird übernommen …");
      } else if (j.error === "Auftrag unbekannt") return "Auftrag nicht mehr abrufbar.";
      else if (++fehler > 150) return "Die Anlage antwortet nicht mehr. Bitte die Seite neu laden.";
      else meldung(m, true, "Dienste starten neu, einen Moment …");
    }
    return null;
  }

  // ---------- 6. Push ----------
  async function schrittPush(el, g) {
    const [P, Z, U] = await Promise.all([api("/api/phoneapp"), api("/api/push-zentrale"), api("/api/umgebung")]);
    if (!aktuell(g)) return;
    const mitAdresse = U.ok && (U.aenderbar || []).includes("PUSH_ZENTRALE_URL");      // ohne Dienste-Agent nicht änderbar
    const da = P.ok && P.apns && P.apns.configured;
    const zz = Z.ok ? (Z.zustand || {}) : {};
    const zustand = !Z.ok ? badge("bad", Z.error || "Zustand unbekannt")
      : !Z.gesetzt ? badge("neutral", "kein Schlüssel eingetragen")
      : zz.ok === true ? badge("ok", "erreichbar") : zz.ok === false ? badge("bad", "nicht erreichbar: " + (zz.fehler || "unbekannt"))
      : badge("neutral", "noch nicht geprüft");
    el.innerHTML = `<div class="hint">Damit das iPhone auch bei geschlossener App klingelt, braucht die Anlage einen Push-Dienst von Apple (APNs).
        Ohne eigenen APNs-Schlüssel weckt der zentrale Push-Dienst die iPhones; dafür brauchen Sie einen Schlüssel für diese Anlage.</div>
      <div>${da ? badge("ok", "eigener APNs-Schlüssel vorhanden") : badge("neutral", "kein eigener APNs-Schlüssel")}</div>
      ${da || P.ok ? "" : `<div class="msg bad">${esc(P.error || "Fehler")}</div>`}
      <form id="f-zentrale" autocomplete="off">
        <div class="hint">Zentraler Push-Dienst${Z.url && !mitAdresse ? ` (${esc(Z.url)})` : ""}: ${zustand}${Z.gesetzt && Z.name ? ` – Anlage „${esc(Z.name)}“` : ""}</div>
        ${da ? `<div class="hint">Mit eigenem APNs-Schlüssel ist der zentrale Push-Dienst nicht nötig.</div>` : ""}
        <div class="row">${mitAdresse ? `<div><label>Adresse des zentralen Push-Dienstes</label>
          <input name="adresse" value="${esc(Z.url || "")}" inputmode="url" autocomplete="off" spellcheck="false" autocapitalize="none" placeholder="https://…"></div>` : ""}
          <div><label>Schlüssel für den zentralen Push-Dienst</label>
          <input name="schluessel" type="password" autocomplete="off" spellcheck="false" autocapitalize="none" maxlength="100"
            placeholder="${Z.gesetzt ? "eingetragen – zum Ändern neu eingeben" : "cpz1.…"}"></div></div>
        <div class="actions"><button type="submit" class="primary">Speichern</button></div>
        <div class="msg" id="zentrale-msg"></div></form>
      <div class="hint">Einen eigenen APNs-Schlüssel laden Sie im Tab Einstellungen hoch.</div>
      <div class="actions"><a href="${ANLAGE}#einstellungen" target="_blank" rel="noopener">Tab Einstellungen öffnen</a></div>`;
    const f = $("#f-zentrale", el);
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const m = $("#zentrale-msg", el), knopf = f.querySelector("button[type=submit]");
      const schluessel = f.elements.schluessel.value.trim();
      const bisher = Z.url || "";
      let adresse = f.elements.adresse ? f.elements.adresse.value.trim().replace(/\/+$/, "") : bisher;
      if (adresse && !/^https?:\/\//i.test(adresse)) adresse = "https://" + adresse;
      if (mitAdresse && !adresse) { meldung(m, false, "Bitte die Adresse des Push-Dienstes eingeben."); return; }
      if (!schluessel && !(Z.gesetzt && adresse !== bisher)) { meldung(m, false, "Bitte den Schlüssel eingeben."); return; }
      knopf.disabled = true;
      try {
        if (adresse !== bisher) {                  // zuerst die Adresse: Der Schlüssel wird dort geprüft
          meldung(m, true, "Wird übernommen …");
          const grund = await umgebungSetzen({ PUSH_ZENTRALE_URL: adresse }, m, g);
          if (!aktuell(g)) return;
          if (grund === null) { meldung(m, true, ""); return; }
          if (grund) { meldung(m, false, grund); return; }
          Z.url = adresse;                         // scheitert danach der Schlüssel, startet beim zweiten Mal nichts mehr neu
        }
        if (schluessel) {
          meldung(m, true, "Prüfe den Schlüssel …");
          const r = await senden("/api/push-zentrale", "PUT", { schluessel });
          if (!r.ok) { meldung(m, false, r.error || "Fehler"); return; }
        }
      } finally { knopf.disabled = false; }
      if (!aktuell(g)) return;
      await stand();
      if (aktuell(g)) await schrittPush(el, g);
    });
  }

  // ---------- 7. E-Mail ----------
  async function schrittMail(el, g, gespeichert, testAn) {
    const U = await api("/api/umgebung");
    if (!aktuell(g)) return;
    if (!U.ok) { el.innerHTML = `<div class="msg bad">${esc(U.error || "Fehler")}</div>`; return; }
    const w = U.werte || {}, kennwort = (U.gesetzt || {}).SMTP_PASSWORD, da = !!(w.SMTP_HOST && w.SMTP_USER);
    el.innerHTML = `<div class="hint">Über dieses Postfach verschickt die Anlage Sprachnachrichten, Aufzeichnungen, QR-Codes der Apps und Meldungen.
        Beim Speichern startet Asterisk neu, laufende Gespräche brechen ab.</div>
      <form id="f-mail" autocomplete="off">
        <div class="row">${feld("SMTP_HOST", "Mailserver", w.SMTP_HOST, 'placeholder="smtp.example.de" spellcheck="false" autocapitalize="none"')}
          ${auswahl("SMTP_PORT", "Port", [["587", "587 (STARTTLS)"], ["465", "465 (TLS)"],
            ...(["", "587", "465"].includes(w.SMTP_PORT || "") ? [] : [[w.SMTP_PORT, w.SMTP_PORT]])], w.SMTP_PORT || "587")}</div>
        <div class="row">${feld("SMTP_USER", "Benutzer", w.SMTP_USER, 'spellcheck="false" autocapitalize="none" autocomplete="off"')}
          <div><label>Kennwort</label><input name="SMTP_PASSWORD" type="password" autocomplete="new-password"
            placeholder="${kennwort ? "gesetzt – leer lassen = unverändert" : ""}"></div></div>
        <div class="row">${feld("SMTP_FROM", "Absender", w.SMTP_FROM, 'placeholder="Telefonanlage <anlage@example.de>" spellcheck="false" autocapitalize="none"')}<div></div></div>
        <div class="hint">Ohne Absender gilt der Benutzer. Viele Mailserver nehmen nur die Adresse des Postfachs an.</div>
        <div class="actions"><button type="submit" class="primary">Speichern</button></div>
        <div class="msg" id="mail-stand"></div></form>
      ${da ? `<form id="f-testmail" autocomplete="off"><div class="row"><div><label>Empfänger der Testmail</label><input name="an" type="email"></div><div></div></div>
        <div class="actions"><button type="submit">Testmail senden</button></div>
        <div class="hint">Geänderte Angaben werden vorher gespeichert.</div><div class="msg" id="testmail-msg"></div></form><div id="mail-zert"></div>` : ""}`;
    const f = $("#f-mail", el), m = $("#mail-stand", el), t = $("#f-testmail", el);
    if (gespeichert) meldung(m, true, "Gespeichert. Schicken Sie sich am besten gleich eine Testmail.");
    const geaendert = () => !!f.elements.SMTP_PASSWORD.value || ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_FROM"].some(k =>
      f.elements[k].value.trim() !== (w[k] || (k === "SMTP_PORT" ? "587" : "")));
    const speichern = async (danachAn) => {
      const x = f.elements, knopf = f.querySelector("button[type=submit]");
      const werte = { SMTP_HOST: x.SMTP_HOST.value.trim(), SMTP_PORT: x.SMTP_PORT.value, SMTP_USER: x.SMTP_USER.value.trim(), SMTP_FROM: x.SMTP_FROM.value.trim() };
      const teile = werte.SMTP_HOST.match(/^(?:[a-z]+:\/\/)?([^\/:]+)(?::(\d+))?\/?$/i);      // „ssl://server:465/“ → Server und Port
      if (teile) { werte.SMTP_HOST = teile[1]; if (teile[2]) werte.SMTP_PORT = teile[2]; }
      if (x.SMTP_PASSWORD.value) werte.SMTP_PASSWORD = x.SMTP_PASSWORD.value;
      if (!werte.SMTP_HOST || !werte.SMTP_USER) { meldung(m, false, "Bitte Mailserver und Benutzer eingeben."); return; }
      if (!kennwort && !werte.SMTP_PASSWORD) { meldung(m, false, "Bitte das Kennwort eingeben."); return; }
      knopf.disabled = true;
      meldung(m, true, "Wird übernommen …");
      const grund = await umgebungSetzen(werte, m, g, true);
      if (!aktuell(g)) return;
      if (grund !== "") { knopf.disabled = false; meldung(m, false, grund || "Fehler"); return; }
      await stand();
      if (aktuell(g)) await schrittMail(el, g, true, danachAn);
    };
    f.addEventListener("submit", (e) => { e.preventDefault(); speichern(); });
    // Nach „Vertrauen“ gleich noch einmal senden
    const zertifikat = (r) => MailZertifikat($("#mail-zert", el), r, (an) => { if (an) t.requestSubmit(); else { $("#testmail-msg", el).textContent = ""; $("#testmail-msg", el).className = "msg"; zertifikat(null); } });
    if (t) zertifikat(null);
    if (t) t.addEventListener("submit", async (e) => {
      e.preventDefault();
      const tm = $("#testmail-msg", el), knopf = t.querySelector("button"), an = t.elements.an.value.trim();
      if (!an) { meldung(tm, false, "Bitte eine E-Mail-Adresse angeben."); return; }
      if (geaendert()) { await speichern(an); return; }       // sendet danach, sonst ginge die Mail mit den alten Angaben hinaus
      knopf.disabled = true;
      meldung(tm, true, "Wird gesendet …");
      const r = await senden("/api/umgebung/testmail", "POST", { an });
      if (!aktuell(g)) return;
      knopf.disabled = false;
      meldung(tm, r.ok, r.ok ? "Testmail gesendet." : r.error || "Fehler");
      zertifikat(r);
    });
    if (t && testAn) { t.elements.an.value = testAn; t.requestSubmit(); }
  }

  // ---------- 3. Active Directory ----------
  // Kurzfassung der Karte im Tab Anmeldung (anmeldung.js); was hier fehlt (Einrichten, Admin-Gruppen …), bleibt, wie es ist
  const AD_BLEIBT = ["feld", "admin_gruppen", "verwalter_gruppen", "prov_an", "prov_gruppe", "prov_von", "prov_bis", "prov_standort"];
  const AD_ART = { neu: ["ok", "neu"], zurueck: ["ok", "wieder da"], umgezogen: ["warn", "neue E-Mail-Adresse"],
    geaendert: ["neutral", "geändert"], gesperrt: ["bad", "wird gesperrt"] };
  async function schrittAd(el, g, fertig) {
    const A = await api("/api/anmeldung/ad");
    if (!aktuell(g)) return;
    if (!A.ok) { el.innerHTML = `<div class="msg bad">${esc(A.error || "Fehler")}</div>`; return; }
    const z = (A.stand || {}).zahlen || {};
    el.innerHTML = `<div class="hint">Nur nötig, wenn Ihre Benutzer in einem Active Directory stehen (Windows Server oder Samba), sonst überspringen.
        Telrise übernimmt Name, E-Mail-Adresse und Telefonnummer und ordnet jedem den Anschluss mit dieser Nummer zu, danach jede Stunde von
        selbst. Das AD wird nur gelesen. Anschlüsse legen Sie im nächsten Schritt an und wählen dort die Benutzer aus.</div>
      <div>${A.an && A.frei ? badge("ok", "an") : A.an ? badge("warn", "wartet auf die erste Übernahme") : badge("neutral", "aus")}
        ${A.an && A.frei && A.stand.ok ? `<span class="muted">${z.gelesen || 0} Benutzer gelesen, ${z.neu || 0} neu, ${z.gesperrt || 0} gesperrt, ${z.ohne_anschluss || 0} ohne passenden Anschluss</span>` : ""}</div>
      ${A.stand && A.stand.fehler ? `<div class="msg bad">${esc(A.stand.fehler)}</div>` : ""}
      <form id="f-ad" autocomplete="off">
        <div class="row">${feld("server", "Server (mehrere mit Komma)", A.server.join(", "), 'placeholder="dc1.example.com" spellcheck="false" autocapitalize="none"')}
          ${auswahl("tls", "Verschlüsselung", [["ldaps", "LDAPS (Port 636)"], ["starttls", "StartTLS (Port 389)"]], A.tls)}</div>
        <div class="row">${feld("konto", "Lesekonto", A.konto, 'placeholder="leser@example.com" spellcheck="false" autocapitalize="none"')}
          <div><label>Kennwort des Lesekontos</label><input name="kennwort" type="password" autocomplete="new-password"
            placeholder="${A.kennwort_gesetzt ? "gespeichert – leer lassen = unverändert" : ""}"></div></div>
        <div class="row">${feld("basis", "Suchbasis", A.basis, 'placeholder="OU=Benutzer,DC=example,DC=com" spellcheck="false" autocapitalize="none"')}
          ${feld("gruppe", "Nur Mitglieder der Gruppe", A.gruppe, 'placeholder="alle Benutzer unter der Suchbasis" spellcheck="false" autocapitalize="none"')}</div>
        <label class="check"><input type="checkbox" name="anmelden" ${A.anmelden ? "checked" : ""}> Anmeldung mit dem AD-Kennwort einschalten</label>
        <div class="hint">Benutzer melden sich mit ihrem Windows-Benutzernamen und Kennwort an. Das geht nur aus dem eigenen Netz und nur über
          HTTPS. Nach drei falschen Kennwörtern fragt Telrise das AD 30 Minuten lang nicht mehr, damit es das Konto nicht sperrt.</div>
        <details ${A.ca ? "open" : ""}><summary>Eigene Zertifizierungsstelle</summary>
          <label>Zertifikat der Stelle, wenn das AD kein öffentlich gültiges Zertifikat hat (Datei .crt, .cer oder .pem)</label>
          <div class="actions" style="margin:4px 0 8px"><input type="file" data-zertifikat="ca" accept=".crt,.cer,.pem,.der,application/x-x509-ca-cert"></div>
          <textarea name="ca" data-zertifikat-ziel rows="5" class="mono" style="width:100%;font-size:12px;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:7px"
            placeholder="-----BEGIN CERTIFICATE-----">${esc(A.ca)}</textarea></details>
        <div class="actions"><button type="submit" class="primary">Speichern und Vorschau</button>
          <button type="button" id="ad-testen">Testen</button></div>
        <div class="msg" id="ad-msg"></div></form>
      <div id="ad-vorschau"></div>
      <div class="hint">Im Tab Anmeldung geht mehr: Administratoren aus dem AD, Windows-Anmeldung ohne Kennwort, Pocket ID. Dort kann Telrise auch
        Anschluss, App und Mail mit QR-Code für die Mitglieder einer Gruppe selbst anlegen, am besten erst nach dem Testanruf.</div>`;
    const f = $("#f-ad", el), m = $("#ad-msg", el);
    if (fertig) meldung(m, true, "Übernommen.");
    const werte = () => {
      const w = { an: true };
      for (const k of AD_BLEIBT) w[k] = A[k];
      for (const k of ["server", "tls", "konto", "kennwort", "basis", "gruppe", "ca"]) w[k] = f.elements[k].value;
      w.anmelden = f.elements.anmelden.checked;
      return w;
    };
    const knoepfe = (aus) => el.querySelectorAll("button").forEach(b => { b.disabled = aus; });
    const mit = async (tun) => { knoepfe(true); try { await tun(); } finally { knoepfe(false); } };
    $("#ad-testen", el).addEventListener("click", () => mit(async () => {
      meldung(m, true, "Wird geprüft …");
      const r = await senden("/api/anmeldung/ad/pruefen", "POST", werte());
      meldung(m, r.ok, r.ok ? r.text : r.error || "Fehler");
    }));
    f.addEventListener("submit", (e) => {
      e.preventDefault();
      mit(async () => {
        $("#ad-vorschau", el).textContent = "";
        meldung(m, true, "Wird geprüft …");
        const r = await senden("/api/anmeldung/ad", "PUT", werte());
        if (!r.ok) { meldung(m, false, r.error || "Fehler"); return; }
        meldung(m, true, "Gespeichert. Die Vorschau wird gelesen …");
        const V = await senden("/api/anmeldung/ad/vorschau", "POST");
        if (!aktuell(g)) return;
        if (!V.ok) { meldung(m, false, V.error || "Fehler"); return; }
        meldung(m, true, "Die Vorschau steht unten. Erst „Übernehmen“ ändert die Benutzer.");
        vorschauAd(el, g, V, mit);
      });
    });
  }

  function vorschauAd(el, g, V, mit) {
    const box = $("#ad-vorschau", el), z = V.zahlen;
    box.innerHTML = `<h3>Vorschau</h3>
      <div>${z.gelesen} Benutzer gelesen, ${z.neu} neu, ${z.geaendert + z.umgezogen} geändert, ${z.zurueck} wieder da, ${z.gesperrt} gesperrt, ${z.ohne_anschluss} ohne passenden Anschluss.</div>
      ${V.massensperre ? `<div class="msg bad">Mehr als die Hälfte der Benutzer würde gesperrt. Stimmen Suchbasis und Gruppe?</div>` : ""}
      ${z.von_aussen ? `<div class="hint">${z.von_aussen} Benutzer werden dadurch neu unter ihrer E-Mail-Adresse als SIP-Adresse von außen erreichbar.</div>` : ""}
      ${V.hinweise.length ? `<details open><summary>${V.hinweise.length} Hinweise</summary>${V.hinweise.map(h => `<div>${esc(h)}</div>`).join("")}</details>` : ""}
      ${V.zeilen.length ? `<table><thead><tr><th>Benutzer</th><th>Änderung</th><th>Nummer im AD</th><th>Anschluss</th></tr></thead><tbody>
        ${V.zeilen.map(r => `<tr><td>${esc(r.name || r.key)}<br><span class="muted mono" style="font-size:12px">${esc(r.key)}</span></td>
          <td>${badge(...(AD_ART[r.art] || ["neutral", r.art]))}</td><td class="mono">${esc(r.nummer) || '<span class="muted">keine</span>'}</td>
          <td class="mono">${esc(r.anschluss) || '<span class="muted">keiner</span>'}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Keine Änderungen.</div>`}
      ${V.einrichten.length ? `<div><b>Automatisch einrichten</b>: ${V.einrichten.length} Benutzer bekommen beim Übernehmen eine Mail mit dem QR-Code.</div>` : ""}
      <div class="actions"><button type="button" class="primary" id="ad-uebernehmen">Übernehmen</button></div><div class="msg" id="ad-vmsg"></div>`;
    $("#ad-uebernehmen", box).addEventListener("click", () => {
      if (z.gesperrt && !confirm(`${z.gesperrt} Benutzer werden gesperrt. Übernehmen?`)) return;
      if (V.einrichten.length && !confirm(`${V.einrichten.length} Benutzer bekommen jetzt eine Mail mit dem QR-Code. Übernehmen?`)) return;
      mit(async () => {
        const r = await senden("/api/anmeldung/ad/abgleich", "POST", { kennung: V.kennung });
        if (!r.ok) { meldung($("#ad-vmsg", box), false, r.error || "Fehler"); return; }
        await stand();
        if (aktuell(g)) await schrittAd(el, g, true);
      });
    });
  }

  // ---------- 8. Testanruf ----------
  async function schrittTest(el, g) {
    const [D, M] = await Promise.all([api("/api/anlage"), api("/api/phoneapp/mobiles")]);
    if (!aktuell(g)) return;
    if (!D.ok || !M.ok) { el.innerHTML = `<div class="msg bad">${esc(D.error || M.error || "Fehler")}</div>`; return; }
    const an = D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}`]);
    el.innerHTML = `<div class="hint">Zum Schluss ein Echotest: Sie wählen *43 und hören sich selbst mit kurzer Verzögerung.</div>
      ${an.length ? `<form id="f-test" autocomplete="off">
        ${M.devices.length ? auswahl("vorhanden", "Gerät", [["", "– neues Gerät anlegen –"], ...M.devices.map(d => [d.name, `${d.name} (${d.number})`])], "") : ""}
        <div id="neu-geraet"><div class="row">${auswahl("art", "Ich teste mit", [["app", "App (QR-Code)"], ["telefon", "Telefon (Zugangsdaten)"]], "app")}
          ${feld("name", "Name des Geräts", "MOBtest", 'maxlength="20"')}</div>
          <div class="row">${auswahl("dn", "Anschluss", an)}<div></div></div></div>
        <div class="actions"><button type="submit" class="primary">Testanruf vorbereiten</button></div><div class="msg" id="test-msg"></div></form>`
      : `<div class="msg bad">Es gibt noch keinen Anschluss. Legen Sie ihn im Schritt „Nummern und Benutzer“ an.</div>`}
      <div id="test-out"></div>`;
    const f = $("#f-test", el);
    if (!f) return;
    const neuZeigen = () => { $("#neu-geraet", el).hidden = !!(f.elements.vorhanden && f.elements.vorhanden.value); };
    if (f.elements.vorhanden) f.elements.vorhanden.addEventListener("change", neuZeigen);
    neuZeigen();
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const m = $("#test-msg", el), bestehend = f.elements.vorhanden ? f.elements.vorhanden.value : "";
      let name = bestehend, art = "app", neuesGeraet = false;
      if (bestehend) art = (M.devices.find(d => d.name === bestehend) || {}).art || "app";
      else {
        name = f.elements.name.value.trim(); art = f.elements.art.value;
        const r = await senden("/api/phoneapp/mobiles", "POST", { name, dn: f.elements.dn.value, art });
        if (!r.ok) { meldung(m, false, r.error || "Fehler"); return; }
        neuesGeraet = true;
      }
      m.className = "msg"; m.textContent = "";
      const out = $("#test-out", el);
      const t = await senden("/api/einrichtung/testanruf", "POST", { geraet: name });
      if (!t.ok) {
        if (neuesGeraet) {                          // Gerät ist angelegt: Liste neu laden, es lässt sich nun wählen
          await schrittTest(el, g);
          if (!aktuell(g)) return;
          meldung($("#test-msg", el), false, t.error || "Fehler");      // nach dem Neuzeichnen, sonst gleich wieder weg
        } else meldung(m, false, t.error || "Fehler");
        return;
      }
      out.innerHTML = `<div id="zugang-box"></div>`;
      await zugangZeigen($("#zugang-box", out), name, art);
      out.insertAdjacentHTML("beforeend", `<div id="warten"></div>`);
      f.querySelectorAll("button,input,select").forEach(x => { x.disabled = true; });
      await auf_echo($("#warten", out), name, g);
    });
  }

  async function zugangZeigen(box, name, art) {
    if (art === "app") {
      const r = await senden(`/api/phoneapp/mobiles/${encodeURIComponent(name)}/onboarding`, "POST");
      if (!r.ok) { box.innerHTML = `<div class="msg bad"></div>`; $(".msg", box).textContent = r.error || "Fehler"; return; }
      box.innerHTML = `<div class="hint">Scannen Sie den QR-Code mit der App „Telrise Softphone“.</div><img alt="QR-Code zum Einrichten der App" width="220" height="220">
        <div class="msg" id="mail-msg"></div>`;
      if (r.svg) $("img", box).src = "data:image/svg+xml;base64," + btoa(unescape(encodeURIComponent(r.svg)));
      else $("img", box).remove();
      const mail = r.mail || {};
      if (mail.sent) meldung($("#mail-msg", box), true, "Der QR-Code ging auch per Mail an: " + (mail.to || []).join(", "));
      else if (mail.error) { const x = $("#mail-msg", box); x.className = "msg bad"; x.textContent = mail.error; }
      return;
    }
    const r = await api(`/api/phoneapp/mobiles/${encodeURIComponent(name)}/zugang`);
    if (!r.ok) {
      // Kennwort schon einmal angezeigt (vorhandenes Telefon): kein Fehler, nur auf Wunsch ein neues
      box.innerHTML = `<div class="hint"></div><div class="actions"><button type="button" class="btn">Neues Kennwort erzeugen</button></div><div class="msg"></div>`;
      $(".hint", box).textContent = (r.error || "Fehler") + " Ist das Telefon schon eingerichtet, wählen Sie einfach *43.";
      $("button", box).addEventListener("click", async () => {
        if (!confirm("Neues Kennwort für " + name + " erzeugen? Das alte gilt dann nicht mehr.")) return;
        const p = await senden(`/api/phoneapp/mobiles/${encodeURIComponent(name)}/password`, "POST");
        if (!p.ok) { const m = $(".msg", box); m.className = "msg bad"; m.textContent = p.error || "Fehler"; return; }
        await zugangZeigen(box, name, art);
      });
      return;
    }
    const z = [["Server", r.server], ["Port", r.port], ["Domain", r.domain], ["Benutzer", r.username], ["Kennwort", r.password]];
    box.innerHTML = `<div class="hint">Diese Zugangsdaten tragen Sie am Telefon ein. Das Kennwort wird nur dieses eine Mal angezeigt.</div>
      <div class="hint">Ein neu angelegtes Gerät kann sich erst nach bis zu 20 Sekunden anmelden.</div>
      <table><tbody>${z.map(([k]) => `<tr><td>${esc(k)}</td><td class="mono"></td></tr>`).join("")}</tbody></table>`;
    box.querySelectorAll("td.mono").forEach((td, i) => { td.textContent = z[i][1] ?? ""; });
  }

  async function auf_echo(box, name, g) {
    box.innerHTML = `<div>${badge("warn", "wartet auf die Anmeldung des Geräts")}</div><div class="msg" id="echo-msg"></div>`;
    let angemeldet = 0, start = Date.now();
    for (;;) {
      await warte(2000);
      if (!aktuell(g)) return;
      const [T, Sl] = await Promise.all([api("/api/einrichtung/testanruf"), api("/api/sharedline")]);
      if (!aktuell(g)) return;
      if (T.ok && T.echo) {
        box.innerHTML = `<div class="msg ok"></div><div class="actions"><a href="/" class="btn primary" style="text-decoration:none">Zur Anlage</a></div>`;
        $(".msg", box).textContent = "Fertig: Der Echotest hat funktioniert. Die Anlage ist eingerichtet.";
        await stand();
        return;
      }
      const da = Sl.ok && (Sl.apps || []).some(a => String(a.name).toLowerCase() === name.toLowerCase() && a.state === "angemeldet");
      if (da && !angemeldet) angemeldet = Date.now();
      const warnung = (angemeldet ? Date.now() - angemeldet : Date.now() - start) > 60000;
      box.innerHTML = `<div>${badge(da ? "ok" : "warn", da ? "Gerät angemeldet" : "wartet auf die Anmeldung des Geräts")}</div>
        ${da ? `<div class="msg ok" id="echo-msg"></div>` : `<div class="msg" id="echo-msg"></div>`}
        ${warnung ? `<div class="msg bad" id="echo-warn"></div>` : ""}`;
      if (da) $("#echo-msg", box).textContent = "Wählen Sie jetzt *43. Sie hören sich selbst mit kurzer Verzögerung.";
      if (warnung) $("#echo-warn", box).textContent = da
        ? "Noch kein Ton? Dann sind vermutlich die Ports UDP 40000 bis 40399 und 5062 in der Firewall des Anbieters nicht freigegeben."
        : "Das Gerät hat sich noch nicht angemeldet. Prüfen Sie Zugangsdaten und Netzverbindung.";
    }
  }

  const SCHRITTE = { name: schrittName, anbindung: schrittAnbindung, nummern: schrittNummern, module: schrittModule, push: schrittPush, mail: schrittMail, ad: schrittAd, testanruf: schrittTest };

  // ---------- Vorab: erster oder zweiter Server ----------
  // Der zweite bekommt alles vom ersten: dort gibt es nur den Schlüssel einzutragen, keine weiteren Schritte
  function frageServer() {
    $("#kopf-card").hidden = true;
    const el = $("#schritt-card");
    el.innerHTML = `<h2>Ist das der erste Telrise-Server?</h2><div class="body">
      <div class="hint">Ein zweiter Server übernimmt alle Einstellungen vom ersten und springt ein, wenn dieser ausfällt.</div>
      <div class="actions" style="margin-top:14px"><button type="button" class="primary" data-server="erster">Ja, neu einrichten</button>
        <button type="button" data-server="zweiter">Nein, es gibt schon einen</button></div></div>
      <h3>Das brauchen Sie für die Einrichtung des ersten Servers</h3><div class="body">${bedarf()}
      <div class="hint">Für einen zweiten Server brauchen Sie nur den Schlüssel vom ersten und einen eigenen Namen im DNS.</div></div>`;
    $("[data-server=erster]", el).addEventListener("click", () => { $("#kopf-card").hidden = false; gehe(S.schritte[0].id); });
    $("[data-server=zweiter]", el).addEventListener("click", zweiterServer);
  }

  function zweiterServer() {
    const el = $("#schritt-card");
    el.innerHTML = `<h2>Zweiter Server</h2><div class="body">
      <div class="hint">Am ersten Server im Tab Redundanz auf „Schlüssel erzeugen“ klicken und den Schlüssel hier eintragen. Er gilt 30 Minuten.</div>
      <form id="f-zweiter" autocomplete="off"><div class="row">${feld("schluessel", "Schlüssel vom ersten Server", "", 'required type="password" autocomplete="off" spellcheck="false"')}
          ${feld("name", "Name dieses Servers", (S.namen || {}).name || "", 'placeholder="telefon2.example.de" autocapitalize="none" spellcheck="false"')}</div>
        <div class="hint">Mit dem Namen stellt sich dieser Server nach dem Koppeln ein eigenes Zertifikat aus, die Zugangsdaten dafür kommen vom ersten. Der Name muss im DNS auf ihn zeigen.</div>
        <div class="hint">Alle Einstellungen dieses Servers werden durch die des ersten ersetzt, auch das Passwort. Vorher wird gesichert.</div>
        <div class="actions" style="margin-top:14px"><button type="button" data-zurueck>Zurück</button><button class="primary">Koppeln</button></div>
        <div class="msg" id="zweiter-msg"></div></form></div>`;
    $("[data-zurueck]", el).addEventListener("click", frageServer);
    const koppeln = $("#f-zweiter button.primary");
    let geprueft = "";                          // Name, der trotz Warnung bleiben soll
    $("#f-zweiter").elements.name.addEventListener("input", () => { geprueft = ""; koppeln.textContent = "Koppeln"; $("#zweiter-msg").textContent = ""; $("#zweiter-msg").className = "msg"; });
    $("#f-zweiter").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const f = ev.target, knoepfe = f.querySelectorAll("button");
      knoepfe.forEach(b => { b.disabled = true; });
      $("#zweiter-msg").className = "msg"; $("#zweiter-msg").textContent = "Koppelt …";
      const name = f.elements.name.value.trim();
      if (geprueft !== name || !name) {         // einmal warnen, der zweite Klick koppelt trotzdem
        const d = name ? await api("/api/einrichtung/dns?name=" + encodeURIComponent(name)) : null;
        const text = !name ? "Ohne Namen bekommt dieser Server kein Zertifikat. Sie können ihn später am ersten Server nachtragen (Tab Einstellungen, Karte Zertifikat)."
          : !d.ok ? "" : !d.ips.length ? `Der Name ${name} steht nicht im DNS. Bitte prüfen oder dort eintragen: Typ A, ${S.host_ip || ""}.`
          : !d.ips.includes(S.host_ip) ? `Der Name ${name} zeigt im DNS auf ${d.ips.join(", ")}, dieser Server hat die Adresse ${S.host_ip || ""}. Bitte den Namen prüfen.` : "";
        if (text && !(geprueft === "-" && !name)) {
          geprueft = name || "-";
          knoepfe.forEach(b => { b.disabled = false; });
          koppeln.textContent = name ? "Trotzdem koppeln" : "Ohne Namen koppeln";
          $("#zweiter-msg").className = "msg warn"; $("#zweiter-msg").textContent = text;
          return;
        }
      }
      let r = name ? await senden("/api/einrichtung/namen", "PUT", { name, zweiter: true }) : { ok: true };
      if (r.ok) r = await senden("/api/redundanz/koppeln", "POST", { schluessel: f.schluessel.value.trim() });
      if (!r.ok) { knoepfe.forEach(b => { b.disabled = false; }); meldung($("#zweiter-msg"), false, r.error || "Fehler"); return; }
      $("#ende").hidden = true;
      el.innerHTML = `<h2>Gekoppelt</h2><div class="body">
        <div class="msg ok">Dieser Server übernimmt jetzt alle Einstellungen vom ersten. Das dauert ein bis zwei Minuten, er startet dabei einmal neu.</div>
        <p>Ab jetzt gilt das Passwort des ersten Servers.</p>
        ${name ? `<div class="msg" id="zweiter-zert">Danach stellt er sein Zertifikat für ${esc(name)} aus. Das dauert einige Minuten.</div>`
          : `<div class="msg warn">Das Zertifikat fehlt noch: Bitte am ersten Server im Tab Einstellungen, Karte Zertifikat, den Namen dieses Servers eintragen.</div>`}
        <div class="actions"><a href="/?anlage=1#redundanz" class="btn primary" style="text-decoration:none">Zur Anlage</a></div></div>`;
      if (name) zertifikatStand(name.toLowerCase());
    });
    $("#f-zweiter").schluessel.focus();
  }

  // Nach dem Koppeln: Wie weit ist das Zertifikat? Der Server startet dabei neu, und mit dem neuen Passwort endet diese Sitzung
  async function zertifikatStand(name) {
    for (let i = 0; i < 240; i++) {
      await warte(5000);
      const el = $("#zweiter-zert");
      if (!el) return;
      const zeige = (art, text) => { el.className = "msg " + art; el.textContent = text; };
      let r, g;
      try { r = await fetch("/api/redundanz"); g = r.ok ? (await r.json()).gemeinsam : null; } catch { continue; }
      if (r.status === 401) return zeige("", `Das Zertifikat für ${name} wird im Hintergrund ausgestellt. Den Stand zeigt der Tab Redundanz, dafür bitte mit dem Passwort des ersten Servers anmelden.`);
      if (!g) continue;
      if (g.zertifikat_laeuft) zeige("", `Das Zertifikat für ${name} wird gerade ausgestellt.`);
      else if (g.fehler.length) zeige("bad", g.fehler.join(" "));
      else if (g.namen.length && !(g.zertifikat_offen || []).length) return zeige("ok", `Fertig: Das Zertifikat gilt für ${g.namen.join(", ")}.`);
    }
  }

  // ---------- Start ----------
  (async () => {
    $("#ende").addEventListener("click", async () => {
      if (confirm("Den Assistenten beenden? Offene Schritte gelten als übersprungen und stehen später in den Tabs der Anlage.")) await beenden();
    });
    api("/api/me").then(me => { if (me.user) { $("#user-name").textContent = me.user.name + (me.user.provider ? ` (${me.user.provider})` : ""); $("#user").hidden = false; } });
    if (!await neuLaden()) return;
    if (!S.stand.abgeschlossen && window.SPRACHE && SPRACHE.kuerzel !== "de") {      // Mails und Telefone beim ersten Mal wie die Oberfläche
      const s = await api("/api/sprache");
      if (s.ok && !s.gewaehlt) await senden("/api/sprache", "PUT", { anlage: SPRACHE.kuerzel });
    }
    if (S.frage_server) { frageServer(); return; }
    const offen = S.schritte.find(s => s.id === location.hash.slice(1)) || S.schritte.find(s => s.zustand === "offen");
    await gehe(offen ? offen.id : S.schritte[0].id);
  })();
})();
