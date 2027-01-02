// Startseite im Betrieb ohne CME (ANLAGE=asterisk, static/anlage.html): Helfer für die übrigen Karten, Reiter und
// der Tab „Anlage“ mit Anschlüssen, Geräten, Gruppen, Leitungen samt Rufnummern, im Tab „Einstellungen“ die Standorte. Server: anlage_asterisk.py, Geräte phoneapp.py
const META = { anlage: "asterisk" };
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (cls, txt) => `<span class="badge ${cls}">${esc(txt)}</span>`;
function showMsg(el, ok, text) { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; }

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

// ---------- Reiter ----------
(() => {
  const style = document.createElement("style");
  style.textContent = `
    nav.tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--line); margin: 0 0 18px; flex-wrap: wrap; }
    nav.tabs button { border: none; border-bottom: 2px solid transparent; border-radius: 0; background: none;
      padding: 10px 14px; color: var(--muted); font-weight: 500; }
    nav.tabs button.active { color: var(--accent); border-bottom-color: var(--accent); }
    .geraet { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; padding: 4px 0; }
    #hinweise-card li { display: flex; gap: 10px; align-items: baseline; padding: 4px 0; }
    :is(#tab-anlage, #tab-einstellungen, #tab-cisco) details { margin: 4px 0 12px; } :is(#tab-anlage, #tab-einstellungen, #tab-cisco) summary { cursor: pointer; color: var(--muted); margin-bottom: 10px; }
    .zugang td { padding: 4px 12px 4px 0; border: none; }
    @media (max-width: 600px) { :is(#tab-anlage, #tab-einstellungen, #tab-cisco) form .row { grid-template-columns: minmax(0, 1fr); } :is(#tab-anlage, #tab-einstellungen, #tab-cisco) form { max-width: calc(100vw - 84px); } }`;
  document.head.appendChild(style);
  const panels = [...document.querySelectorAll("section.tab-panel")], nav = $("nav.tabs");
  nav.innerHTML = panels.map(p => `<button type="button" data-tab="${p.id.slice(4)}">${esc(p.dataset.label)}</button>`).join("");
  // nicht erreichbar und nicht in der Reiterleiste: Tabs ausgeschalteter Module (data-modul); tab-anmeldung, bis
  // anmeldung.js da ist (gibt es nur mit eigenem Passwort, nicht mit TELRISE_WEB_PASS); tab-sperren zeigt anrufsperre.js, tab-dienste nur mit Dienste-Agent, tab-tickets tickets.js
  const weg = new Set(["tab-anmeldung", "tab-sperren", "tab-dienste", "tab-tickets"]);
  const knopf = (id) => nav.querySelector(`button[data-tab="${id.slice(4)}"]`);
  weg.forEach(id => { knopf(id).hidden = true; });
  window.tabZeigen = (id) => { weg.delete(id); knopf(id).hidden = false; show(); };
  const frei = (x) => !weg.has(x.id);
  // alte Tabs: Fax und KI-Empfang stehen jetzt unter „Zusätzliche Leistungsmerkmale“, Softphone unter Einstellungen
  const ALT = { "#fax": "#merkmale", "#ki": "#merkmale", "#softphone": "#einstellungen", "#tuer": "#plugin-tuer" };
  const umleiten = () => { if (ALT[location.hash]) history.replaceState(null, "", ALT[location.hash]); };
  umleiten();
  addEventListener("hashchange", umleiten);
  const show = () => {
    const p = panels.find(p => p.id === "tab-" + location.hash.slice(1) && frei(p)) || panels.find(frei);
    panels.forEach(x => { x.hidden = x !== p; });
    nav.querySelectorAll("button").forEach(b => b.classList.toggle("active", "tab-" + b.dataset.tab === p.id));
  };
  nav.addEventListener("click", (e) => { if (e.target.dataset.tab) location.hash = e.target.dataset.tab; });
  addEventListener("hashchange", show);
  show();
  // Module aus: Karten und Tabs mit data-modul verschwinden (m: {id: bool} aus /api/anlage)
  window.modulSichtbar = (m) => {
    document.querySelectorAll("[data-modul]").forEach(el => {
      const aus = m[el.dataset.modul] === false;
      el.dataset.modulAus = aus ? "1" : "";      // für die Suche (suche.js)
      if (el.classList.contains("tab-panel")) {
        aus ? weg.add(el.id) : weg.delete(el.id);
        knopf(el.id).hidden = aus;
      } else el.hidden = aus;
    });
    show();
  };
  (async () => {
    const [meta, me] = await Promise.all([api("/api/meta"), api("/api/me")]);
    $("#demo").hidden = !meta.demo;
    if ($("#version")) $("#version").textContent = meta.version ? `Telrise ${meta.version}` : "";
    if (me.user) {
      document.body.dataset.rolle = me.user.rolle || "admin";
      $("#user-name").textContent = me.user.name + (me.user.provider ? ` (${me.user.provider})` : "") + (me.user.rolle === "verwalter" ? " · Verwalter" : "");
      $("#user").hidden = false;
    }
  })();
})();

// ---------- Tab „Anlage“ ----------
(() => {
  let D = null, APPS = {}, CISCO = null, GESEHEN = [], SCANS = [], hochladend = false, offen = "", kopie = null;   // offen: welche Zeile ein Formular zeigt, z. B. "anschluss/21"; kopie: Werte für „Leitung anlegen“ nach „Kopieren“
  // Standort-Proxy: Zustand je Standort (alle 30 s), frisch erzeugte Kopplungen (der Befehl wird nur einmal herausgegeben) und Agent-Auftrag
  let AGENT = false, ZUSTAND = {}, ZUSTAND_UM = 0, AUFTRAG = null;
  const KOPPLUNG = {}, PMELDUNG = {};       // Standort-ID → {befehl, bis, seit} bzw. {ok, text}
  const uhrzeit = (t) => new Date(t * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const tunnelBadge = (z) => !z || z.tunnel === "unbekannt" ? badge("", "Tunnel unbekannt")
    : z.tunnel === "ok" ? badge("ok", "Tunnel steht")
    : badge("bad", `Tunnel weg seit ${z.seit ? uhrzeit(z.seit) : z.handshake ? uhrzeit(Date.now() / 1000 - z.handshake) : "Start"}`);
  function proxyZelle(s) {
    const sid = s.id, m = PMELDUNG[sid], knopf = (art, text, cls = "small") => `<button class="${cls}" data-proxy="${art}" data-id="${sid}" ${AUFTRAG ? "disabled" : ""}>${text}</button>`;
    const meld = m ? `<div class="msg ${m.ok ? "ok" : "bad"}">${esc(m.text)}</div>` : "";
    const auf = AUFTRAG && AUFTRAG.sid === sid ? `<div class="msg ok">${esc(AUFTRAG.text)}<ul style="margin:4px 0 0">${AUFTRAG.schritte.map(t => `<li>${esc(t)}</li>`).join("")}</ul></div>` : "";
    if (s.proxy) {
      const z = ZUSTAND[sid];
      return `<div>${tunnelBadge(z)} <span class="mono">${esc(s.wg_ip || "")}</span>${s.proxy_adresse ? ` <span class="muted">· Zentrale verbindet zu <span class="mono">${esc(s.proxy_adresse)}</span></span>` : ""}</div>
        <div class="muted">${z ? `Abruf ${z.abruf === "nie" ? "noch nie" : esc(z.zuletzt || "")}${z.abruf === "alt" ? " (zu alt)" : ""} · ${z.geraete === null ? "Geräte unbekannt" : `${z.geraete} Gerät${z.geraete === 1 ? "" : "e"} angemeldet`}`
          : s.zuletzt ? `Abruf ${esc(s.zuletzt)}` : "noch kein Abruf"}</div>
        ${z && !z.notruf ? '<div class="msg bad">Keine Notrufleitung vor Ort: Im Notbetrieb gibt es keinen Notruf.</div>' : ""}
        ${knopf("entkoppeln", "Entkoppeln", "small danger")}${meld}${auf}`;
    }
    const k = KOPPLUNG[sid], offenBis = s.kopplung_bis && s.kopplung_bis * 1000 > Date.now() ? s.kopplung_bis : 0;   // der Server entscheidet, ob ein Code offen ist
    if (offenBis) {
      return `<div class="muted">Code gültig bis ${uhrzeit(offenBis)}</div>
        ${k ? `<div class="geraet"><input class="mono" readonly value="${esc(k.befehl)}" style="flex:1;min-width:260px" onclick="this.select()"><button class="small" data-proxy="kopieren" data-id="${sid}">Kopieren</button></div>
          <div class="hint">Auf dem Rechner am Standort als root ausführen. Der Code gilt einmal; nach dem Koppeln ist er wertlos, auch wenn er im Verlauf der Shell steht. ${s.proxy_adresse
            ? `Die Zentrale verbindet sich mit ${esc(s.proxy_adresse)}: Dort muss UDP ${esc(s.proxy_adresse.includes(":") ? s.proxy_adresse.split(":")[1] : "51820")} von der Zentrale aus erreichbar sein.`
            : "An der Zentrale muss UDP 51820 von außen erreichbar sein (Portweiterleitung)."}</div>` : ""}
        ${knopf("verwerfen", "Verwerfen")}${meld}${auf}`;
    }
    return (AGENT ? knopf("koppeln", "Proxy koppeln") : '<span class="muted">–</span>') + meld + auf;
  }
  async function auftragVerfolgen(id, sid) {
    AUFTRAG = { id, sid, text: "Wird übernommen …", schritte: [] };
    render();
    for (let fehler = 0; ;) {
      await new Promise(r => setTimeout(r, 2000));
      const j = await api(`/api/dienste/auftrag/${id}`);
      if (!j.ok || !j.auftrag) {
        if (j.error === "Auftrag unbekannt" || ++fehler > 30) break;
        AUFTRAG.text = "Dienste starten neu, einen Moment …"; render(); continue;
      }
      fehler = 0;
      AUFTRAG.schritte = j.auftrag.schritte || [];
      AUFTRAG.text = "Wird übernommen …";
      if (j.auftrag.zustand === "fehler") { PMELDUNG[sid] = { ok: false, text: j.auftrag.meldung || "Einschalten des Tunnels fehlgeschlagen." }; break; }
      if (j.auftrag.zustand === "fertig") break;
      render();
    }
    AUFTRAG = null;
    await load();
  }
  async function zustandLaden() {
    ZUSTAND_UM = Date.now();
    const j = await api("/api/anlage/standorte/status");
    ZUSTAND = j.ok ? Object.fromEntries((j.standorte || []).map(z => [z.id, z])) : {};
  }
  async function proxyAktion(b) {
    const sid = Number(b.dataset.id), art = b.dataset.proxy, basis = `/api/anlage/standort/${sid}`;
    delete PMELDUNG[sid];
    if (art === "kopieren") { b.textContent = await kopieren(KOPPLUNG[sid].befehl) ? "Kopiert" : "Bitte markieren"; return; }
    if (art === "verwerfen") { await api(basis + "/kopplung", { method: "DELETE" }); delete KOPPLUNG[sid]; return load(); }
    if (art === "entkoppeln") {
      if (!confirm("Telefone dort gehen in den Notbetrieb, bis der Proxy neu gekoppelt ist.")) return;
      delete KOPPLUNG[sid];
      const r = await api(basis + "/proxy", { method: "DELETE" });
      if (!r.ok) PMELDUNG[sid] = { ok: false, text: r.error || "Fehler" };
      return load();
    }
    let j = await api(basis + "/kopplung", { method: "POST", body: "{}" });
    if (!j.ok && j.bestaetigen) {
      if (!confirm([].concat(j.bestaetigen).join("\n\n") + "\n\nTrotzdem fortfahren?")) return;
      j = await api(basis + "/kopplung", { method: "POST", body: JSON.stringify({ bestaetigt: true }) });
    }
    if (!j.ok) {
      PMELDUNG[sid] = { ok: false, text: j.error || "Fehler" };
      if (j.auftrag) return auftragVerfolgen(j.auftrag, sid);     // Tunnel wird gerade eingeschaltet, danach erneut koppeln
      return render();
    }
    KOPPLUNG[sid] = { befehl: j.befehl, bis: j.gueltig_bis, seit: Date.now() };
    await load();           // holt kopplung_bis vom Server, erst dann zeigt die Karte den Befehl
    if (j.auftrag) return auftragVerfolgen(j.auftrag, sid);
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("#standort-card button[data-proxy]");
    if (b) proxyAktion(b);
  });
  const url = (art, key) => `/api/anlage/${art}/${encodeURIComponent(key)}`;
  const geraetUrl = (name, was = "") => `/api/phoneapp/mobiles/${encodeURIComponent(name)}${was}`;
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const wahl = (liste, wert) => liste.map(([k, t]) =>
    `<option value="${esc(k)}" ${String(k) === String(wert ?? "") ? "selected" : ""}>${esc(t)}</option>`).join("");

  const zustand = (name) => {
    const a = APPS[name.toLowerCase()];
    if (!a) return badge("warn", "noch nie angemeldet");
    // Zwei Server (Tab Redundanz): statt „angemeldet“ der Name des Servers; gelb = nur am Server in Bereitschaft
    if (a.state === "angemeldet" && a.server) return `<span title="${a.server.some(s => s.aktiv) ? "Angemeldet am genannten Server"
      : "Nur am Server in Bereitschaft angemeldet: Anrufe über den aktiven Server erreichen das Gerät nicht"}">${
      a.server.map(s => badge(a.server.some(x => x.aktiv) ? "ok" : "warn", s.name)).join(" ")}</span>` + (a.ip ? ` <span class="muted mono">${esc(a.ip)}</span>` : "");
    if (a.state === "angemeldet") return badge("ok", "angemeldet") + (a.ip ? ` <span class="muted mono">${esc(a.ip)}</span>` : "");
    if (a.state === "abgemeldet") return badge("warn", "abgemeldet, klingelt nicht");
    return badge("bad", `abgelaufen seit ${zeit(a.until)}`) + (a.unbekannt ? ` <span class="muted">${esc(a.unbekannt)} unbekannt</span>` : "");
  };

  const alleGeraete = () => D.anschluesse.flatMap(a => a.geraete.map(g => ({ ...g, nummer: a.nummer })));
  // Nummer eines Geräts wechseln (App, Tischtelefon, Cisco): Auswahl aller Anschlüsse
  const nummerWahl = (g, nummer) => `<select class="geraet-nummer" data-name="${esc(g.name)}" data-alt="${esc(nummer)}" title="Nummer des Geräts ändern">${
    wahl(D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}`]), nummer)}</select>`;

  const geraet = (g) => `<div class="geraet"><span class="mono">${esc(g.name)}</span>
      <span class="muted">${g.cisco ? (g.cisco.modell === "webexboard" ? "WebexBoard" : `Cisco ${g.cisco.modell === "jabber" ? "Jabber" : g.cisco.modell === "ata" ? "ATA" : esc(g.cisco.typ || g.cisco.modell)}`) : g.art === "telefon" ? "Telefon" : "App"}</span> ${zustand(g.name)}
      ${g.art === "telefon" ? "" : `<button class="small" data-act="qr" data-name="${esc(g.name)}">QR-Code</button>
        <button class="small" data-act="app-admin" data-name="${esc(g.name)}" data-an="${g.admin ? "" : "1"}"
          title="Tab „Admin“ in der iPhone-App: Barcodes von Telefonen scannen">Admin-Tab ${g.admin ? "ausschalten" : "einschalten"}</button>`}
      ${offen === `nummer/${g.name}` ? nummerWahl(g, g.nummer || "") : `<button class="small" data-act="auf" data-id="nummer/${esc(g.name)}">Nummer ändern</button>`}
      <button class="small" data-act="kennwort" data-art="${esc(g.art)}" data-name="${esc(g.name)}">Neues Kennwort</button>
      <button class="small danger" data-act="geraet-weg" data-name="${esc(g.name)}">Entfernen</button></div>`;

  // Anschluss: eigene Rufnummer (E.164, Ziel = dieser Anschluss) und interne Nummer (Schattennummer, beim Anlegen aus dem Muster)
  // Rufnummern der Anbieter (Feld „Rufnummern“ der Leitung), die noch nicht vergeben sind
  const freieNummern = () => D.leitungen.flatMap(l => (l.nummern || []).map(n => ({ n, l })))
    .filter(({ n }) => !D.rufnummern.some(r => r.e164 === n));
  // Auswahl am Anschluss und am Fax: seine eigene Rufnummer, solche, die schon bei ihm klingeln, und die freien, nach Leitungen
  const rufnummerWahl = (a) => {
    const eigen = a && a.rufnummer, bei = a ? D.rufnummern.filter(r => r.ziel === a.nummer) : [];
    // „Nur der Kontoname“: Diese Leitung kann nur eine Rufnummer haben
    const voll = (l) => l.gerufen === "fest" && D.rufnummern.some(r => r.leitung === l.id && r.e164 !== eigen);
    const gruppen = D.leitungen.map(l => [l, [...new Set([...bei.filter(r => r.leitung === l.id).map(r => r.e164),
      ...(voll(l) ? [] : freieNummern().filter(x => x.l === l).map(x => x.n))])].sort()]).filter(([, n]) => n.length);
    return `<select name="rufnummer"><option value="">intern (keine Rufnummer)</option>${gruppen.map(([l, n]) =>
        `<optgroup label="${esc(l.name)}">${n.map(x => `<option value="${esc(x)}" data-leitung="${esc(l.id)}" ${x === eigen ? "selected" : ""}>${esc(x)}</option>`).join("")}</optgroup>`).join("")}</select>
      <div class="hint">${gruppen.length ? "Freie Rufnummern der Leitungen. Weitere trägt man an der Leitung ein (Feld „Rufnummern des Anbieters“)."
        : "Keine Rufnummer frei. Rufnummern trägt man an der Leitung ein (Feld „Rufnummern des Anbieters“)."}</div>`;
  };
  const formAnschluss = (a) => {
    const andere = D.rufnummern.filter(r => !a || r.e164 !== a.rufnummer);
    return `<form data-form="anschluss" data-key="${esc(a ? a.nummer : "")}">
      ${D.leitungen.length ? `<div class="row"><div><label>Rufnummer</label>${rufnummerWahl(a)}</div></div>` : ""}
      <div class="row"><div><label>Interne Nummer</label><input name="nummer" required inputmode="numeric" pattern="[1-9][0-9]{1,4}"
          title="2 bis 5 Ziffern" placeholder="${esc(D.kurz_muster || "24")}" value="${esc(a ? a.nummer : "")}">
          ${a ? `<div class="hint">Voicemail, Gruppen, Umleitungen und Geräte ziehen bei einer Änderung mit um.</div>` : `<div class="hint">${D.kurz_muster ? `Aus der Rufnummer nach dem Muster ${esc(D.kurz_muster)}.` : "2 bis 5 Ziffern."}</div>`}</div>
        <div><label>Name (zeigen die anderen Geräte an)</label><input name="name" required maxlength="60" value="${esc(a ? a.name : "")}"></div></div>
      <div class="row"><div><label>E-Mail (freiwillig)</label><input name="email" type="email" maxlength="200" value="${esc(a ? a.email || (postfach(a.nummer) || {}).email || "" : "")}">
          <div class="hint">Der Teil vor dem @ ist zugleich die Adresse des Anschlusses an allen eigenen SIP-Domains.</div></div>
        <div ${a && ((a.adressen || []).length || a.adresse_bei) ? 'class="hint"' : ""}>${a && (a.adressen || []).length ? `Erreichbar unter<br><b class="mono">${a.adressen.map(esc).join("<br>")}</b>` : ""}
          ${a && a.adresse_bei ? `<div>Diese Adresse klingelt bei ${esc(a.adresse_bei)}, dort ist der Name schon vergeben (Anschluss oder Tab Benutzer).</div>` : ""}</div></div>
      <div class="row"><div><label>Standort</label><select name="standort">${wahl(orte().map(s => [s.id, s.name]), a && a.standort)}</select></div>
        <div class="abgehend-wahl" ${a && a.rufnummer ? "hidden" : ""}>${andere.length ? `<label>Nummer nach draußen (ohne eigene Rufnummer)</label><select name="abgehend">${wahl([["", "keine, nur intern und Notruf"],
          ...andere.map(r => [r.e164, `${r.e164} (${leitungName(r.leitung)})`])], a && !a.rufnummer && a.abgehend)}</select>` : ""}</div></div>
      <label class="check"><input type="checkbox" name="kollegen" ${!a || a.kollegen !== false ? "checked" : ""}> Verfügbarkeit anzeigen</label>
      <div class="hint">Der Anschluss steht mit seinem Zustand in der Liste „Kollegen“ der Apps und in Jabber. Für Anschlüsse wie eine Haustür ausschalten;
        BLF-Tasten zeigen ihn dann auch nicht mehr an. Anrufe gehen weiter.</div>
      <div class="actions"><button class="primary" type="submit">${a ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;
  };
  // Muster wie kurznummer.aus_muster: jedes X ist die Ziffer an derselben Stelle vom Ende der Rufnummer
  const ausMuster = (muster, nummer) => {
    const z = nummer.replace(/[^0-9]/g, "").slice(-muster.length).padStart(muster.length, "0");
    return [...muster].map((c, i) => c === "X" ? z[i] : c).join("");
  };

  // Auswahl „Modell“ nennt den Telefontyp; eine Reihe teilt die Telefondatei (modell) und unterscheidet sich im Typ (Firmware).
  // Wie REIHEN in cisco_geraete.py, auch für die Karte „Telefon-Firmware“
  const REIHEN = { 6901: ["6901", "6911", "6921", "6941", "6945", "6961"], 7965: ["7942", "7945", "7962", "7965", "7975"],
    8845: ["8811", "8841", "8845", "8851", "8861", "8865"], 8945: ["8945"], 9971: ["9951", "9971"] };
  // Beistellmodule wie MODULE in cisco_geraete.py: Name, Tasten, Telefontyp -> höchstens so viele
  const MODULE = { BEKEM: ["BEKEM", 36, { 8851: 2, 8861: 3, 8865: 3 }], "CP-8800-Audio": ["CP-8800-A-KEM (Audio)", 28, { 8851: 2, 8861: 3 }],
    "CP-8800-Video": ["CP-8800-V-KEM (Video)", 28, { 8865: 3 }] };
  const modulArten = (c) => Object.keys(MODULE).filter(m => c.modell === "8845" && MODULE[m][2][c.typ]);
  const reihe = (t) => Object.keys(REIHEN).find(m => REIHEN[m].includes(t)) || t;
  const ciscoAngaben = (m, mac, port) => ({ modell: reihe(m), ...(reihe(m) !== m ? { typ: m } : {}),
    mac, ...(m === "ata" ? { port } : {}) });
  // Hat telrise das Telefon mit dieser MAC schon gesehen, steht sein Typ fest; die Auswahl gibt es nur für unbekannte
  const erkannt = (mac) => ((CISCO && CISCO.erkannt) || {})[String(mac || "").replace(/[^0-9a-f]/gi, "").toUpperCase()] || "";
  const erkanntText = (t) => `${t === "ata" ? "Cisco ATA" : `Cisco ${t}`} (erkannt)`;
  const modellFeld = (name, mac, liste, wert) => {
    const t = erkannt(mac);
    return `<div><label>Modell</label><select name="${name}" ${t ? 'style="display:none"' : ""}>${wahl(liste, t || wert)}</select>
      <div class="modell-erkannt" ${t ? "" : "hidden"}>${t ? esc(erkanntText(t)) : ""}</div></div>`;
  };
  function modellAnpassen(f) {
    const s = f.elements.modell || f.elements.typ, e = f.querySelector(".modell-erkannt");
    if (!s || !e) return;
    const t = erkannt(f.elements.mac.value), da = !!t && [...s.options].some(o => o.value === t);
    if (!da && !e.hidden && s.name === "modell") s.value = "";      // das Modell gehörte zur vorigen MAC
    s.style.display = da ? "none" : "";
    e.hidden = !da;
    e.textContent = da ? erkanntText(t) : "";
    if (da && s.value !== t) { s.value = t; s.dispatchEvent(new Event("change", { bubbles: true })); }
  }
  // Felder für Cisco-Telefone (Anlegen und „Übernehmen“ eines gesehenen Geräts); erscheinen nur bei Art „Cisco-Telefon“
  const ciscoFelder = (w = {}) => `<div class="row cisco-felder" ${w.sichtbar ? "" : "hidden"}>
      ${modellFeld("modell", w.mac, [["", "bitte wählen"], ...Object.values(REIHEN).flat().map(t => [t, "Cisco " + t]), ["ata", "Cisco ATA 191/192"], ["webexboard", "WebexBoard"]], w.modell || "")}
      <div><label>MAC-Adresse (12 Hexziffern)</label><input name="mac" maxlength="17" placeholder="00AABB112233" value="${esc(w.mac || "")}" ${w.sichtbar ? "required" : ""}></div>
      <div class="cisco-port" ${w.modell === "ata" ? "" : "hidden"}><label>Port am ATA</label><select name="port">${wahl([["1", "1"], ["2", "2"]], w.port || "1")}</select></div></div>
      ${w.hinweis ? `<div class="hint">${esc(w.hinweis)}</div>` : ""}`;

  const formGeraet = (a) => `<form data-form="geraet" data-key="${esc(a.nummer)}">
      <div class="row"><div><label>Art</label><select name="art">${wahl([["app", "App (iPhone, iPad, Mac, Android, Windows)"],
          ["telefon", "Telefon (Tischtelefon, DECT-Basis)"], ...(D.module && D.module.cisco !== false ? [["cisco", "Cisco-Telefon (69xx, 79xx, 88xx, 8945, 99xx, ATA, WebexBoard)"], ["jabber", "Cisco Jabber (Windows, macOS)"]] : [])], "app")}</select></div>
        <div><label>Gerätename (ohne Leerzeichen, eindeutig)</label><input name="name" required maxlength="20" pattern="[A-Za-z0-9]{3,20}"
          title="3 bis 20 Buchstaben und Ziffern" placeholder="iPhoneKueche"></div></div>
      ${D.module && D.module.cisco !== false ? ciscoFelder() : ""}
      <div class="actions"><button class="primary" type="submit">Gerät anlegen</button></div><div class="msg"></div></form>`;

  const formGruppe = (g) => `<form data-form="gruppe" data-key="${esc(g ? g.nummer : "")}">
      <div class="row"><div><label>Nummer</label><input name="nummer" required inputmode="numeric" pattern="[1-9][0-9]{1,4}" title="2 bis 5 Ziffern"
          placeholder="30" value="${esc(g ? g.nummer : "")}" ${g ? "disabled" : ""}></div>
        <div><label>Name</label><input name="name" required maxlength="60" value="${esc(g ? g.name : "")}"></div></div>
      <div class="row"><div><label>Klingelt bei</label><div style="display:flex;flex-wrap:wrap;gap:4px 18px">${D.anschluesse.map(a =>
          `<label class="check" style="margin:0"><input type="checkbox" name="m" value="${esc(a.nummer)}" ${g && g.mitglieder.includes(a.nummer)
            ? "checked" : ""}> ${esc(a.nummer)} ${esc(a.name)}</label>`).join("")}</div></div>
        <div><label>Klingeldauer in Sekunden</label><input name="sekunden" type="number" min="5" max="120" value="${esc(g ? g.sekunden : 30)}"></div></div>
      <div class="actions"><button class="primary" type="submit">${g ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  const postfach = (nr) => D.postfaecher.find(p => p.nummer === nr);
  const formPostfach = (nr, gruppe) => {
    if (D.module && D.module.voicemail === false) return "";       // Modul Voicemail aus
    const p = postfach(nr) || { eingeschaltet: false, sekunden: 25, email: "", neu: 0, alt: 0 }, neu = !postfach(nr);
    const a = D.anschluesse.find(x => x.nummer === nr) || {}, an = p.email || a.email;
    const hinweisMail = D.mail ? "" : '<div class="hint">E-Mail-Versand ist nicht eingerichtet.</div>';
    const mail = !gruppe ? `<div><label class="check"><input type="checkbox" name="mail" ${p.email ? "checked" : ""} ${an ? "" : "disabled"}> Neue Nachrichten per E-Mail schicken</label>
        <div class="hint">${an ? `An ${esc(an)}.` : "Dafür oben am Anschluss eine E-Mail eintragen und speichern."}</div>${hinweisMail}</div>`
      : `<div><label>E-Mail (freiwillig)</label><input name="email" type="email" maxlength="200" value="${esc(p.email)}">
        ${hinweisMail}</div>`;
    return `<form data-form="postfach" data-key="${esc(nr)}" autocomplete="off" style="margin-top:18px">
      <div class="row"><div><label class="check"><input type="checkbox" name="eingeschaltet" ${p.eingeschaltet ? "checked" : ""}> Postfach</label>
          ${neu ? "" : `<span class="muted">${esc(p.neu)} neue, ${esc(p.alt)} alte Nachrichten</span>`}</div>
        <div class="hint">Abhören am Telefon mit <b class="mono">*98${gruppe ? esc(nr) : ""}</b>${gruppe ? " und PIN" : ""}.</div></div>
      <div class="row">${gruppe ? "" : `<div><label>Klingelzeit in Sekunden</label><input name="sekunden" type="number" min="5" max="120" required
          value="${esc(p.sekunden)}"></div>`}
        <div><label>PIN (4–10 Ziffern)</label><input name="pin" type="password" inputmode="numeric" autocomplete="new-password" maxlength="10"
          placeholder="${neu ? "" : "gespeichert, leer lassen zum Behalten"}"></div>${gruppe ? mail : ""}</div>
      ${gruppe ? "" : `<div class="row">${mail}<div></div></div>`}
      <div class="actions"><button class="primary" type="submit">Postfach speichern</button></div><div class="msg"></div></form>`;
  };

  const formStandort = (s) => `<form data-form="standort" data-key="${esc(s ? s.id : "neu")}">
      <div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${esc(s ? s.name : "")}"></div>
        <div><label>Vorwahl (für Anrufe ohne Vorwahl)</label><input name="vorwahl" inputmode="numeric" placeholder="03027"
          value="${esc(s && s.vorwahl ? "0" + s.vorwahl : "")}"></div></div>
      ${D.leitungen.length ? `<div class="row"><div><label>Notrufleitung (110 und 112)</label><select name="notruf_leitung">${wahl([["", "nicht gewählt"],
          ...D.leitungen.map(l => [l.id, l.name])], s && s.notruf_leitung)}</select></div>
        <div class="hint">Die Leitstelle richtet sich nach dem Anschluss der Leitung. Hier gehört die Leitung hin, die an diesem Standort gemeldet ist.</div></div>` : ""}
      ${AGENT || (s && (s.proxy || s.proxy_adresse)) ? `<div class="row"><div><label>Adresse des Proxys (die Zentrale verbindet sich)</label>
          <input name="proxy_adresse" class="mono" maxlength="259" placeholder="leer = der Proxy verbindet sich" value="${esc(s && s.proxy_adresse ? s.proxy_adresse : "")}"></div>
        <div class="hint">Nur nötig, wenn der Proxy die Zentrale nicht erreicht, die Zentrale aber ihn (z. B. Standortnetz ohne Weg nach draußen).
          IPv4-Adresse oder DNS-Name, optional mit :Port (Standard 51820, UDP am Proxy). Leer lassen, wenn der Proxy die Zentrale über ihren öffentlichen Namen erreicht.</div></div>` : ""}
      <div class="actions"><button class="primary" type="submit">${s ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  // Der Rand-Proxy (art rand) ist kein Standort für Anschlüsse; er hat einen eigenen Tab (static/rand.js)
  const orte = () => D.standorte.filter(s => s.art !== "rand");
  const ARTEN = [["provider", "Provider (SIP-Anschluss)"], ["siptrunk", "SIP-Trunk (ein Konto, mehrere Rufnummern)"], ["fritzbox", "Fritz!Box"], ["sip", "Anderes SIP-Konto"], ["trunk", "TK-Anlage (feste Adresse)"]];
  const leitungName = (id) => (D.leitungen.find(l => l.id === id) || {}).name || "";
  const zustandLeitung = (l) => !l.kennwort_lesbar ? badge("bad", "Kennwort neu eingeben")
    : badge({ angemeldet: "ok", "ohne Anmeldung": "ok", "meldet sich an": "warn", "": "neutral" }[l.zustand] || "bad", l.zustand || "unbekannt")
      + (D.standorte.some(s => s.art === "rand" && s.id === l.standort) ? ' <span class="muted">über den Proxy</span>' : "");

  // Standort-Proxys, die eine Leitung mit Mehrfachanmeldung ohne Zentrale selbst beim Anbieter anmelden
  const orteFeld = (w) => {
    const orte = (w.orte || []).map(Number), da = D.standorte.filter(s => s.art !== "rand" && (s.proxy || orte.includes(s.id)));
    return !da.length ? "" : `<div class="row"><div><label>Auch an diesen Standort-Proxys</label>${da.map(s => `<label class="check">
        <input type="checkbox" name="ort" value="${s.id}" ${orte.includes(s.id) ? "checked" : ""}> <span translate="no">${esc(s.name)}</span></label>`).join("")}</div>
      <div class="hint">Nur mit Mehrfachanmeldung. Erreicht der Standort die Zentrale nicht, meldet sein Proxy die Leitung selbst beim Anbieter an und telefoniert
        darüber hinaus und herein. Ohne Notrufleitung am Standort geht auch der Notruf darüber: Der Anbieter ordnet ihn dann nach der Rufnummer zu, nicht nach dem Standort.
        Geht mit UDP und TCP, nicht mit TLS.</div></div>`;
  };

  // w: Werte der Felder. Bei einer neuen Leitung die Vorgaben der gewählten Art, dazu was schon eingetippt ist.
  const formLeitung = (l, w = l || { ...D.vorgaben.provider, art: "provider" }) => {
    const feld = (n, t, extra = "") => `<div><label>${t}</label><input name="${n}" value="${esc(w[n] ?? "")}" ${extra}></div>`;
    const liste = (n, t, werte) => `<div><label>${t}</label><select name="${n}">${wahl(werte, w[n])}</select></div>`;
    const proxy = `<div class="row">${feld("proxy", "Outbound Proxy", 'autocapitalize="none" spellcheck="false" maxlength="253" placeholder="leer = wie Server"')}
        <div class="hint">Nur nötig, wenn der Anbieter neben Server bzw. Registrar einen anderen Namen dafür nennt. Es gilt derselbe Port.</div></div>`;
    return `<form data-form="leitung" data-key="${esc(l ? l.id : "neu")}" autocomplete="off">
      <div class="row">${liste("art", "Art", ARTEN)}${feld("name", "Name", 'required maxlength="60" placeholder="Festnetz"')}</div>
      <div class="row">${feld("host", w.art === "fritzbox" ? "Adresse der Fritz!Box" : "Server", 'required autocapitalize="none" spellcheck="false"')}
        ${liste("standort", D.standorte.some(s => s.art === "rand") ? "Ort" : "Standort", D.standorte.filter((s, i, a) => s.art !== "rand" || !a.some(x => x.art === "rand" && x.id < s.id))
          .map(s => [s.id, s.art !== "rand" ? s.name : D.standorte.filter(x => x.art === "rand").length > 1 ? "Proxy (beide)" : `Proxy (${s.name})`]))}</div>
      <div class="row">${feld("benutzer", w.art === "siptrunk" ? "Benutzername (SIP-ID)" : "Benutzername", 'autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="100"')}
        <div><label>Kennwort</label><input name="kennwort" type="password" autocomplete="new-password" maxlength="128"
          placeholder="${l && l.kennwort_gesetzt ? (l.kennwort_lesbar ? "gespeichert, leer lassen zum Behalten" : "bitte neu eingeben") : ""}"></div></div>
      ${w.art === "fritzbox" ? `<div class="hint">In der Fritz!Box ein Telefoniegerät „Telefon (mit und ohne Anrufbeantworter)“ mit Anschluss „LAN/WLAN“
        anlegen. Dessen Benutzername und Kennwort gehören hierher. Je Leitung geht eine Rufnummer.</div>` : ""}
      ${w.art === "siptrunk" ? proxy : ""}
      <div class="row"><div><label>Grenzen</label><label class="check"><input type="checkbox" name="ausland" ${w.ausland ? "checked" : ""}>
          Ausland, 0900 und 118xx erlauben</label></div><div class="row" style="margin:0">
        ${feld("minuten", "Minuten je Tag", 'type="number" min="1" max="1440" required')}
        ${feld("gleichzeitig", "Gespräche gleichzeitig", 'type="number" min="1" max="50" required')}</div></div>
      <div class="row"><div><label>Rufnummern des Anbieters (durch Komma getrennt)</label>
          <textarea name="rufnummern" rows="2" class="mono" spellcheck="false" placeholder="+4930271111, +4930271112">${esc((w.nummern || []).join(", "))}</textarea>
          ${/sipgate/i.test(w.host || "") || w.art === "siptrunk" ? '<button type="button" class="small" data-act="sipgate-nummern" style="margin-top:4px">Von sipgate holen</button>' : ""}</div>
        <div class="hint">Diese Nummern stehen bei den Anschlüssen im Feld „Rufnummer“ zur Auswahl. Gruppen, Ansagemenüs und anderen Zielen ordnet man sie in der Liste der Leitungen unter „Rufnummern“ zu. Erst zugeordnet klingeln sie.
          sipgate: Personal Access Token mit Scope „numbers:read“ (sipgate-App → Einstellungen → Personal Access Tokens), er wird nicht gespeichert.</div></div>
      <div class="row">${liste("gerufen", "Gerufene Nummer bei Anrufen von draußen", [["to", "Rufnummer steht im To"],
          ["ruri", "Rufnummer steht in der Zieladresse"], ["fest", "Nur der Kontoname, immer die eine Rufnummer der Leitung"]])}
        <div class="hint">Klingelt es bei Anrufen von draußen nicht, obwohl die Leitung angemeldet ist, meldet der Provider vermutlich nur den Namen
          des Kontos. Dann „Nur der Kontoname“ wählen. Die Leitung kann in dem Fall nur eine Rufnummer haben.</div></div>
      <details ${w.offen ? "open" : ""}><summary>Weitere Einstellungen</summary>
        <div class="row">${liste("transport", "Transport", [["udp", "UDP (unverschlüsselt)"], ["tcp", "TCP (unverschlüsselt)"], ["tls", "TLS (verschlüsselt)"]])}
          ${feld("port", "Port", 'type="number" min="1" max="65535" required')}</div>
        <div class="row">${liste("format", "Rufnummern wählen als", [["e164", "+49…"], ["ohneplus", "49…"], ["national", "0…"]])}
          ${liste("absender", "Eigene Nummer melden in", [["pai", "P-Asserted-Identity"], ["ppi", "P-Preferred-Identity"], ["from", "From"], ["konto", "gar nicht, das Konto bestimmt sie"]])}</div>
        <div class="hint">Außer bei „From“ steht im From immer der Benutzername (SIP-ID) der Leitung.</div>
        ${w.art === "siptrunk" ? "" : proxy}
        <div class="row"><div><label>Anmeldung</label><label class="check"><input type="checkbox" name="anmelden" ${w.anmelden ? "checked" : ""}>
            bei der Gegenstelle anmelden</label></div>
          <div><label>Fax</label><label class="check"><input type="checkbox" name="t38" ${w.t38 ? "checked" : ""}>
            Fax mit T.38</label><div class="hint" style="margin:0">Kann der Anbieter kein T.38, geht das Fax von selbst als Ton (G.711). Ausschalten nur, wenn Faxe trotzdem scheitern.</div></div></div>
        <div class="row"><div><label>Proxy</label><label class="check"><input type="checkbox" name="mehrfach" ${w.mehrfach ? "checked" : ""}>
            Mehrfachanmeldung erlaubt</label><label class="check"><input type="checkbox" name="ersatz" ${w.ersatz ? "checked" : ""}>
            Ersatz Zentrale (nur ohne Mehrfachanmeldung)</label></div>
          <div class="hint">Mehrfachanmeldung: Der Anbieter erlaubt mehrere Anmeldungen desselben Kontos (z. B. Easybell). Liegt die Leitung am Proxy, sind
            alle Proxys und die Zentrale gleichzeitig angemeldet. Ersatz Zentrale: Ist der Proxy länger weg, meldet die Zentrale die Leitung selbst an.</div></div>
        ${orteFeld(w)}
        <div class="row"><div><label>Reserve</label><label class="check"><input type="checkbox" name="reserve" ${w.reserve ? "checked" : ""}>
            Reserveleitung</label></div><div class="hint">Anrufe über eine Reserveleitung klingeln bei allen Telefonen.</div></div></details>
      <div class="actions"><button class="primary" type="submit">${l ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;
  };
  const leitungWerte = (f) => ({ ...Object.fromEntries(["art", "name", "host", "proxy", "standort", "benutzer", "minuten", "gleichzeitig", "transport", "port",
      "format", "absender", "gerufen"].map(n => [n, f.elements[n].value.trim()])),
    ausland: f.elements.ausland.checked ? 1 : 0, anmelden: f.elements.anmelden.checked ? 1 : 0, t38: f.elements.t38.checked ? 1 : 0,
    kennwort: f.elements.kennwort.value, rufnummern: f.elements.rufnummern.value, nummern: f.elements.rufnummern.value.split(/[,;\n]+/).map(x => x.trim()).filter(Boolean),
    orte: [...f.querySelectorAll('[name="ort"]:checked')].map(x => +x.value),
    ...Object.fromEntries(["mehrfach", "ersatz", "reserve"].map(n => [n, f.elements[n].checked ? 1 : 0])) });

  // Rufnummern einer Leitung mit ihrem Ziel (Knopf „Rufnummern“ der Leitung): jede Änderung gilt sofort
  const ziele = () => [["Anschlüsse", D.anschluesse], ["Gruppen", D.gruppen],
    ["Ansagemenüs", D.menues.map(m => ({ nummer: m.number, name: m.name }))],
    ["Konferenzräume", D.konferenzen.map(k => ({ nummer: k.number, name: k.name }))], ["Faxnummern", D.faxe],
    ["Jitsi-Räume", D.jitsi.map(j => ({ nummer: j.number, name: j.name || j.room }))],
    ["Warteschlangen", D.module.warteschlangen === false ? [] : D.warteschlangen.map(q => ({ nummer: q.number, name: q.name }))],
    ["KI-Empfang und KI-Assistent", D.module.ki === false ? [] : [{ nummer: "ki", name: "" }, ...D.ki_personen.map(p => ({ nummer: "ki:" + p.anschluss, name: p.name }))]]]
    .filter(([, l]) => l.length);
  const nummernTabelle = (l) => {
    // Ersatzziel im Notbetrieb: bei einem Rand-Proxy (Apps) und bei Leitungen an einem Standort mit Proxy (Telefone dort)
    const amProxy = D.standorte.some(s => s.id === l.standort && s.proxy && s.art !== "rand"), rand = amProxy || D.standorte.some(s => s.art === "rand"), gruppen = ziele(), da = new Set(gruppen.flatMap(([, x]) => x.map(z => z.nummer)));
    return `<div class="hint">Eine Nummer klingelt dort, wo sie zugeordnet ist, auch mehrere Nummern an einem Ziel. Änderungen gelten sofort.
        Die eigene Rufnummer eines Anschlusses oder Faxes, unter der es auch nach draußen anruft, wählt man dort.</div>
      ${amProxy ? '<div class="hint">Im Notbetrieb an: Ist der Standort von der Zentrale getrennt, klingeln Anrufe auf dieser Nummer bei den Telefonen dieses Anschlusses am Standort. Anschlüsse und Gruppen klingeln dort auch ohne Auswahl.</div>'
        : rand ? '<div class="hint">Im Notbetrieb an: Ist der Proxy von der Zentrale getrennt, klingeln Anrufe auf dieser Nummer bei den Apps dieses Anschlusses.</div>' : ""}
      ${l.nummern.length ? `<table><thead><tr><th>Rufnummer</th><th>Klingelt bei</th>${rand ? "<th>Im Notbetrieb an</th>" : ""}</tr></thead><tbody>
      ${[...l.nummern].sort().map(n => {
        const r = D.rufnummern.find(x => x.e164 === n);
        if (r && r.leitung !== l.id) return `<tr><td class="mono">${esc(n)}</td><td colspan="2" class="muted">gehört zur Leitung ${esc(leitungName(r.leitung))}</td></tr>`;
        return `<tr><td class="mono">${esc(n)}</td><td><select class="ruf-ziel" data-nummer="${esc(n)}" data-leitung="${esc(l.id)}"><option value="">frei</option>
            ${r && !da.has(r.ziel) ? `<option value="${esc(r.ziel)}" selected>${esc(kiName(r.ziel) || r.ziel)}</option>` : ""}
            ${gruppen.map(([t, x]) => `<optgroup label="${t}">${wahl(x.map(z => [z.nummer, kiName(z.nummer) || `${z.nummer} ${z.name}`]), r && r.ziel)}</optgroup>`).join("")}</select></td>
          ${rand ? `<td>${r ? `<select class="ruf-notbetrieb" data-nummer="${esc(n)}" data-leitung="${esc(l.id)}">${wahl([["", amProxy ? "wie sonst (Anschluss oder Gruppe)" : "niemand (nur bei Anschlüssen: dessen Apps)"],
            ...D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}`])], r.notbetrieb_an)}</select>` : ""}</td>` : ""}</tr>`;
      }).join("")}</tbody></table>` : '<div class="empty">Noch keine Rufnummer. Man trägt sie unter „Bearbeiten“ im Feld „Rufnummern des Anbieters“ ein.</div>'}`;
  };
  // Ziel „ki“ (Assistent fragt nach der Person) oder „ki:<Anschluss>“ (Person vorgewählt)
  const kiName = (z) => z === "ki" ? "KI-Empfang" : z && z.startsWith("ki:")
    ? `KI-Assistent (${(D.ki_personen.find(p => "ki:" + p.anschluss === z) || { name: "Anschluss " + z.slice(3) }).name})` : "";
  const e164 = (t) => {
    const n = t.replace(/[\s/().-]/g, "");
    return n.startsWith("+") ? n : n.startsWith("00") ? "+" + n.slice(2) : n.startsWith("0") ? "+49" + n.slice(1) : n;
  };

  const knoepfe = (art, key) => `<div class="actions">
      <button class="small" data-act="auf" data-id="${art}/${esc(key)}">${offen === `${art}/${key}` ? "Schließen" : "Bearbeiten"}</button>
      ${art === "leitung" ? `<button class="small" data-act="auf" data-id="nummern/${esc(key)}">${offen === `nummern/${key}` ? "Schließen"
        : `Rufnummern (${esc(D.leitungen.find(l => l.id === key).nummern.length)})`}</button>
        <button class="small" data-act="kopie" data-key="${esc(key)}" title="Neue Leitung mit denselben Einstellungen, ohne Benutzername und Kennwort">Kopieren</button>` : ""}
      <button class="small danger" data-act="weg" data-art="${art}" data-key="${esc(key)}">Löschen</button></div>`;
  const neu = (art, text, form) => `<div class="body" style="border-top:1px solid var(--line)">${offen === `${art}/neu`
      ? form() + `<button class="small" data-act="auf" data-id="${art}/neu" style="margin-top:8px">Abbrechen</button>`
      : `<button class="primary" data-act="auf" data-id="${art}/neu">${text}</button>`}</div>`;

  function render() {
    const mehrere = D.standorte.length > 1, ort = Object.fromEntries(D.standorte.map(s => [s.id, s.name]));
    const name = Object.fromEntries(D.anschluesse.map(a => [a.nummer, a.name]));
    $("#anschluss-card").innerHTML = `<h2>Anschlüsse <span class="count">(${D.anschluesse.length})</span></h2>
      <div class="body"><div class="hint">Ein Anschluss ist eine interne Nummer. Alle seine Geräte klingeln gemeinsam, ein gehaltenes
        Gespräch lässt sich an jedem davon mit <b>Übernehmen</b> oder <b class="mono">*8</b> weiterführen. Die Rufnummer gilt von draußen
        und als Absender, intern wählt man die interne Nummer.</div>
        <form data-form="kurz-muster" class="row" style="align-items:flex-end">
          <div><label>Muster für die interne Nummer</label><input name="muster" class="mono" maxlength="4" placeholder="z. B. XXX oder 1XX"
            value="${esc(D.kurz_muster || "")}"></div>
          <div class="actions"><button class="small" type="submit">Muster speichern</button></div><div class="msg"></div></form>
        <div class="hint">Jedes X übernimmt die Ziffer an derselben Stelle vom Ende der Rufnummer: XXX macht aus …4191286 die 286,
          1XX aus …4191078 die 178. Das Muster füllt beim Anlegen die interne Nummer vor.</div>
        <label class="check"><input type="checkbox" id="hinweis-ruf" ${D.einstellungen.hinweis_ruf ? "checked" : ""}>
          Tischtelefone klingeln kurz, wenn ein Gespräch länger als 3 Sekunden gehalten wird. Abheben übernimmt es.</label>
        <label class="check"><input type="checkbox" id="amt" ${D.einstellungen.amt ? "checked" : ""}>
          Amtsholung: nach draußen mit einer 0 davor wählen.</label>
        <label>Anruf von draußen auf eine weitere Rufnummer des Anschlusses: vor dem Namen anzeigen
          <select id="fuer-nummer">${[["durchwahl", "Durchwahl (700: Name)"], ["ganz", "ganze Rufnummer (+496109508700: Name)"], ["aus", "nichts"]]
            .map(([v, t]) => `<option value="${v}" ${D.einstellungen.fuer_nummer === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <div class="hint">Ortsnummer 0 2345, mit Vorwahl 0 069 …, Ausland 0 00 43 …. Interne Nummern ohne 0. Der Notruf geht mit und ohne 0.
          Nummern ab 5 Stellen ohne 0 am Anfang gelten weiter als Ortsnummer. Nummern mit + und Mobilnummern gehen auch ohne Amts-0.</div></div>
      <table><thead><tr><th>Rufnummer</th><th>Intern</th><th>Name</th>${mehrere ? "<th>Standort</th>" : ""}<th>Geräte</th><th></th></tr></thead><tbody>
      ${D.anschluesse.map(a => `<tr><td class="mono">${[a.rufnummer, ...D.rufnummern.filter(r => r.ziel === a.nummer && r.e164 !== a.rufnummer).map(r => r.e164)]
        .filter(Boolean).map(n => n === a.rufnummer ? esc(n) : `<span class="muted" title="weitere Rufnummer, klingelt hier">${esc(n)}</span>`).join("<br>")}</td><td class="mono">${esc(a.nummer)}</td><td>${esc(a.name)}${a.kollegen !== false ? "" : '<div class="muted">nicht in „Kollegen“</div>'}</td>
        ${mehrere ? `<td>${esc(ort[a.standort])}</td>` : ""}
        <td>${a.geraete.map(g => geraet({ ...g, nummer: a.nummer })).join("") || (a.leitungen.length ? "" : '<span class="muted">noch keins</span>')}
          ${a.leitungen.map(l => `<div class="geraet"><span class="mono">${esc(l.geraet)}</span> <span class="muted">weitere Leitung</span> ${zustand(l.name)}</div>`).join("")}
          <div><button class="small" data-act="auf" data-id="geraet/${esc(a.nummer)}">${offen === `geraet/${a.nummer}` ? "Abbrechen" : "+ Gerät"}</button></div>
          ${offen === `geraet/${a.nummer}` ? formGeraet(a) : ""}</td>
        <td>${knoepfe("anschluss", a.nummer)}</td></tr>
        ${offen === `anschluss/${a.nummer}` ? `<tr><td colspan="6">${formAnschluss(a)}${formPostfach(a.nummer, false)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="6" class="empty">Noch kein Anschluss.</td></tr>`}</tbody></table>
      ${neu("anschluss", "Anschluss anlegen", formAnschluss)}`;
    $("#gruppe-card").innerHTML = `<h2>Gruppen <span class="count">(${D.gruppen.length})</span></h2>
      <div class="body"><div class="hint">Eine Gruppe klingelt bei mehreren Anschlüssen gleichzeitig.</div></div>
      <table><thead><tr><th>Nummer</th><th>Name</th><th>Klingelt bei</th><th>Dauer</th><th></th></tr></thead><tbody>
      ${D.gruppen.map(g => `<tr><td class="mono">${esc(g.nummer)}</td><td>${esc(g.name)}</td>
        <td>${g.mitglieder.map(m => `<span class="mono">${esc(m)}</span> ${esc(name[m])}`).join("<br>")}</td><td>${esc(g.sekunden)} s</td>
        <td>${knoepfe("gruppe", g.nummer)}</td></tr>
        ${offen === `gruppe/${g.nummer}` ? `<tr><td colspan="5">${formGruppe(g)}${formPostfach(g.nummer, true)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="5" class="empty">Noch keine Gruppe.</td></tr>`}</tbody></table>
      ${D.anschluesse.length ? neu("gruppe", "Gruppe anlegen", formGruppe) : ""}`;
    $("#hinweise-card").hidden = !D.hinweise.length;
    $("#hinweise-card").innerHTML = `<h2>Hinweise</h2><div class="body"><ul style="margin:0;padding:0">${D.hinweise.map(h =>
      `<li>${badge(h.stufe === "info" ? "neutral" : h.stufe, { bad: "Fehler", warn: "Achtung", info: "Info" }[h.stufe])} <span>${esc(h.text)}</span>
        ${h.ziel ? `<button class="small" data-act="hinweis" data-ziel="${esc(h.ziel)}" style="margin-left:auto;white-space:nowrap">Einstellen</button>` : ""}</li>`).join("")}</ul></div>`;
    $("#leitung-card").innerHTML = `<h2>Leitungen <span class="count">(${D.leitungen.length})</span></h2>
      <div class="body"><div class="hint">Über eine Leitung telefoniert die Anlage nach draußen. 110 und 112 gehen immer, auch wenn die Grenzen erreicht sind.</div></div>
      <table><thead><tr><th>Name</th><th>Art</th>${mehrere ? "<th>Standort</th>" : ""}<th>Zustand</th><th>Heute</th><th></th></tr></thead><tbody>
      ${D.leitungen.map(l => `<tr><td>${esc(l.name)}<br><span class="muted mono">${esc(l.host)}</span></td>
        <td>${esc((ARTEN.find(a => a[0] === l.art) || ["", l.art])[1])}</td>${mehrere ? `<td>${esc(ort[l.standort])}</td>` : ""}
        <td>${zustandLeitung(l)}</td><td>${Math.ceil(l.verbraucht / 60)} von ${esc(l.minuten)} min</td><td>${knoepfe("leitung", l.id)}</td></tr>
        ${offen === `leitung/${l.id}` ? `<tr><td colspan="6">${formLeitung(l)}</td></tr>` : ""}
        ${offen === `nummern/${l.id}` ? `<tr><td colspan="6">${nummernTabelle(l)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="6" class="empty">Noch keine Leitung.</td></tr>`}</tbody></table>
      ${neu("leitung", "Leitung anlegen", () => kopie ? formLeitung(null, kopie) : formLeitung())}`;
    renderCisco();
    renderMenues();
    renderKonferenzen();
    renderFaxe();
    // Standort-Proxy (standort_proxy.py, standort_status.py): Kopplung, Tunnel, Abruf, Geräte, Notrufweg
    const mitProxy = orte().some(s => s.proxy) || AGENT;
    $("#standort-card").innerHTML = `<h2>Standorte <span class="count">(${orte().length})</span></h2>
      <table><thead><tr><th>Name</th><th>Vorwahl</th><th>Notrufleitung</th>${mitProxy ? "<th>Proxy</th>" : ""}<th></th></tr></thead><tbody>
      ${orte().map(s => `<tr><td>${esc(s.name)}</td><td class="mono">${s.vorwahl ? "0" + esc(s.vorwahl) : '<span class="muted">–</span>'}</td>
        <td>${s.notruf_leitung === null ? badge("bad", "fehlt") : esc(leitungName(s.notruf_leitung))}</td>${mitProxy ? `<td>${proxyZelle(s)}</td>` : ""}<td>${knoepfe("standort", s.id)}</td></tr>
        ${offen === `standort/${s.id}` ? `<tr><td colspan="${mitProxy ? 5 : 4}">${formStandort(s)}</td></tr>` : ""}`).join("")}</tbody></table>
      ${neu("standort", "Standort anlegen", formStandort)}
      ${window.UMGEBUNG ? `<div class="body" id="standort-proxy-einst" hidden><h3>Standort-Proxys</h3>
        <div class="hint">Telefone und Leitungen eines zweiten Standorts über einen Proxy mit WireGuard-Tunnel (UDP 51820 an der Zentrale muss von außen offen sein).</div>
        <div data-umgebung="STANDORTE,WG_NETZ"></div></div>` : ""}`;
    // nur in der Installation (mit Agent): sonst bleibt der Abschnitt verborgen
    if (window.UMGEBUNG) window.UMGEBUNG.einbauen($("#standort-card")).then(() => {
      const b = $("#standort-proxy-einst");
      if (b && b.querySelector("form")) b.hidden = false;
    });
  }

  // Karte „Cisco-Telefone“: Geräte, gesehene Geräte, Dateien (Server: cisco_web.py)
  function renderCisco() {
    const k = $("#cisco-card");
    if (!CISCO) { k.innerHTML = `<h2>Cisco-Telefone</h2><div class="body muted">Wird geladen …</div>`; return; }
    if (!CISCO.modul_an) {
      k.innerHTML = `<h2>Cisco-Telefone</h2><div class="body muted">Modul Cisco-Telefone ist aus – Tab Module</div>`;
      return;
    }
    const geraete = D.anschluesse.flatMap(a => a.geraete.filter(g => g.cisco).map(g => ({ ...g, nummer: a.nummer })));
    const telefone = D.anschluesse.flatMap(a => a.geraete.filter(g => g.art === "telefon" && !g.cisco).map(g => g.name));
    const modellName = (c) => c.modell === "ata" ? "Cisco ATA" : c.modell === "webexboard" ? "WebexBoard" : c.modell === "jabber" ? "Cisco Jabber" : `Cisco ${c.typ || c.modell}`;
    const templateWahl = (g) => {
      const passend = (CISCO.templates || []).filter(t => t.modell === g.cisco.modell);
      return passend.length ? `<select data-ct-geraet="${esc(g.name)}" aria-label="Telefonvorlage von ${esc(g.name)}">${wahl([["", "keine"], ...passend.map(t => [t.id, t.name])], g.cisco.template || "")}</select>`
        : '<span class="muted">–</span>';
    };
    const gesehen = (g) => {
      const id = esc(g.mac), vor = g.datei.startsWith("ATA") ? "ata" : (g.typ || "");
      // Port 2 eines ATA fragt ATA<MAC ohne die ersten zwei Ziffern>01 an: echte MAC aus Port 1 (angelegt oder gesehen)
      let mac = g.mac, port = "1", hinweis = "";
      if (vor === "ata" && g.mac.endsWith("01")) {
        const p1 = [...D.anschluesse.flatMap(a => a.geraete.filter(x => x.cisco && x.cisco.modell === "ata").map(x => x.cisco.mac)),
          ...GESEHEN.filter(x => x.datei.startsWith("ATA") && x.mac !== g.mac).map(x => x.mac)].find(m => m.slice(2) === g.mac.slice(0, 10));
        if (p1) { mac = p1; port = "2"; hinweis = `Port 2 des ATA ${p1}.`; }
        else hinweis = "Ist das Port 2 eines ATA? Dann die MAC des ATA (Aufkleber, Port 1) eintragen und Port 2 wählen.";
      }
      if (offen === `cisco/${g.mac}`) return `<form data-form="cisco-anlegen" data-key="${id}" class="geraet" style="display:block">
        <div class="row"><div><label>Als</label><select name="wie"><option value="neu">neues Tischtelefon</option>${telefone.map(t =>
            `<option value="${esc(t)}">vorhandenes: ${esc(t)}</option>`).join("")}</select></div>
          <div class="neu-name"><label>Gerätename</label><input name="name" required maxlength="20" pattern="[A-Za-z0-9]{3,20}" title="3 bis 20 Buchstaben und Ziffern"></div>
          <div class="neu-nr"><label>Nummer</label><select name="nummer">${wahl(D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}`]))}</select></div></div>
        ${ciscoFelder({ sichtbar: true, modell: vor, mac, port, hinweis })}
        <div class="actions"><button class="primary" type="submit">Anlegen</button>
          <button type="button" class="small" data-act="auf" data-id="cisco/${id}">Abbrechen</button></div><div class="msg"></div></form>`;
      const typText = g.typ ? (g.typ === "ata" ? "Cisco ATA" : `Cisco ${g.typ}`)
        : g.modell_text ? `${g.modell_text} (nicht unterstützt)` : "Typ unbekannt";
      return `<div class="geraet">Neues Gerät gesehen: <b title="${esc(g.modell_text || "")}">${esc(typText)}</b> <span class="mono">${esc(g.mac)}</span>
        <span class="muted">${esc(g.datei)}${g.adresse ? `, ${esc(g.adresse)}` : ""}${g.standort ? `, Standort ${esc(g.standort)}` : ""}, ${esc(zeit(g.zeit))}</span>
        <button class="small primary" data-act="auf" data-id="cisco/${id}">Anlegen</button>
        <button class="small" data-act="cisco-ausblenden" data-key="${id}">Ausblenden</button></div>`;
    };
    // Telefon eintragen, bevor es angeschlossen ist: Die Telefondatei liegt dann schon bereit
    const formVorab = () => `<form data-form="cisco-vorab"><div class="row">
        <div><label>Nummer</label><select name="nummer" required>${wahl(D.anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name}${a.rufnummer ? ` (${a.rufnummer})` : ""}`]))}</select></div>
        <div><label>Gerätename (leer = Cisco und Nummer)</label><input name="name" maxlength="20" pattern="[A-Za-z0-9]{3,20}" title="3 bis 20 Buchstaben und Ziffern"></div></div>
      ${ciscoFelder({ sichtbar: true })}
      <div class="hint">Die MAC-Adresse steht auf dem Aufkleber des Telefons und auf der Verpackung. Sobald das Telefon am Netz ist, holt es seine Einstellungen
        und meldet sich mit der Nummer an. Dafür muss im DHCP die Option 150 auf diesen Server zeigen.</div>
      <div class="actions"><button class="primary" type="submit">Eintragen</button>
        <button type="button" class="small" data-act="auf" data-id="cisco-vorab">Abbrechen</button></div><div class="msg"></div></form>`;
    const formMac = (g) => `<form data-form="cisco-mac" data-key="${esc(g.name)}"><div class="row">
        <div><label>MAC-Adresse (12 Hexziffern)</label><input name="mac" required maxlength="17" value="${esc(g.cisco.mac)}"></div>
        ${REIHEN[g.cisco.modell] ? `${modellFeld("typ", g.cisco.mac, Object.values(REIHEN).flat().map(t => [t, "Cisco " + t]), g.cisco.typ || g.cisco.modell)}` : ""}</div>
      <div class="hint">Zum Beispiel nach einem Tausch des Telefons. Nummern, Telefonvorlage, Tasten, Kurzwahlen und Abweichungen bleiben. Das bisherige Telefon kann sich
        danach nicht mehr anmelden; ein laufendes Gespräch bricht ab. Das neue Telefon anschließen oder neu starten.${g.cisco.modell === "ata" ? " Beim ATA wechseln beide Ports." : ""}</div>
      <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div></form>`;
    const formModul = (g) => { const m = g.cisco.modul || {}; return `<form data-form="cisco-modul" data-key="${esc(g.name)}"><div class="row">
        <div><label>Beistellmodul</label><select name="art">${wahl([["", "keins"], ...modulArten(g.cisco).map(a => [a, `${MODULE[a][0]}, ${MODULE[a][1]} Tasten`])], m.art || "")}</select></div>
        <div><label>Anzahl</label><select name="anzahl">${wahl(["1", "2", "3"].slice(0, Math.max(...modulArten(g.cisco).map(a => MODULE[a][2][g.cisco.typ]))).map(n => [n, n]), String(m.anzahl || 1))}</select></div></div>
      <div class="hint">Mehrere Module müssen vom gleichen Typ sein. Nach dem Speichern startet das Telefon neu. Bleibt das Modul dunkel, das Telefon kurz
        vom Strom trennen; der Switch-Port braucht PoE+ (802.3at), sonst das Netzteil. Die Tasten belegst du unten unter
        „Tasten je Telefon“, sie zählen ab 11.</div>
      <div class="actions"><button class="primary" type="submit">Speichern und neu starten</button></div><div class="msg"></div></form>`; };
    const formLeitungen = (g) => `<form data-form="cisco-leitungen" data-key="${esc(g.name)}"><div class="row">${[0, 1, 2, 3].map(i =>
        `<div><label>Taste ${i + 2}</label><select name="l${i}">${wahl([["", "keine"], ...D.anschluesse.filter(a => a.nummer !== g.nummer)
          .map(a => [a.nummer, `${a.nummer} ${a.name}`])], (g.leitungen[i] || {}).nummer || "")}</select></div>`).join("")}</div>
      <div class="hint">Taste 1 ist die Nummer des Telefons (${esc(g.nummer)}). Nach dem Speichern startet das Telefon neu.</div>
      <div class="actions"><button class="primary" type="submit">Speichern und neu starten</button></div><div class="msg"></div></form>`;
    k.innerHTML = `<h2>Cisco-Telefone <span class="count">(${geraete.length})</span></h2>
      <table><thead><tr><th>Name</th><th>Modell</th><th>MAC</th><th>Nummer</th><th>Telefonvorlage</th><th>Weitere Leitungen</th><th>Verschlüsselung</th><th>Zustand</th><th></th></tr></thead><tbody>
      ${geraete.map(g => `<tr><td class="mono">${esc(g.name)}</td><td>${esc(modellName(g.cisco))}${g.cisco.port ? ` Port ${esc(g.cisco.port)}` : ""}${modulArten(g.cisco).length ? `<br>${g.cisco.modul ? `<span class="muted">+ ${esc(g.cisco.modul.anzahl)} × ${esc((MODULE[g.cisco.modul.art] || [g.cisco.modul.art])[0])}</span><br>` : ""}
          <button class="small" data-act="auf" data-id="modul/${esc(g.name)}">${offen === `modul/${g.name}` ? "Schließen" : "Beistellmodul"}</button>` : ""}</td>
        <td><span class="mono">${esc(g.cisco.mac)}</span>${g.cisco.modell === "jabber" ? "" : `<br><button class="small" data-act="auf" data-id="mac/${esc(g.name)}">${offen === `mac/${g.name}` ? "Schließen" : REIHEN[g.cisco.modell] ? "Modell/MAC ändern" : "MAC ändern"}</button>`}</td><td>${nummerWahl(g, g.nummer)}</td><td>${templateWahl(g)}</td>
        <td>${g.cisco.modell !== "8845" ? '<span class="muted">–</span>' : `${g.leitungen.map((l, i) =>
            `<div>Taste ${i + 2}: ${esc(l.nummer)} ${zustand(l.name)}</div>`).join("")}
          <button class="small" data-act="auf" data-id="leitungen/${esc(g.name)}">${offen === `leitungen/${g.name}` ? "Schließen" : "Leitungen ändern"}</button>`}</td>
        <td>${g.cisco.modell !== "8845" ? '<span class="muted">–</span>' : `<button class="small" data-act="cisco-sicher" data-name="${esc(g.name)}"
          data-an="${g.cisco.sicher ? "" : "1"}" title="Signalisierung über TLS, Sprache über SRTP">${g.cisco.sicher ? "🔒 Ein – ausschalten" : "Einschalten"}</button>`}</td>
        <td>${zustand(g.name)}</td>
        <td><button class="small" data-act="cisco-neustart" data-name="${esc(g.name)}" title="Das Telefon lädt seine Einstellungen neu">Neu starten</button>
          <button class="small danger" data-act="geraet-weg" data-name="${esc(g.name)}">Löschen</button></td></tr>${offen === `leitungen/${g.name}` ? `<tr><td colspan="9">${formLeitungen(g)}</td></tr>` : ""}${offen === `modul/${g.name}` ? `<tr><td colspan="9">${formModul(g)}</td></tr>` : ""}${offen === `mac/${g.name}` ? `<tr><td colspan="9">${formMac(g)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="9" class="empty">Noch kein Cisco-Telefon.</td></tr>`}</tbody></table>
      <div class="body">${offen === "cisco-vorab" ? formVorab() : D.anschluesse.length ? `<button class="primary" data-act="auf" data-id="cisco-vorab">+ Telefon eintragen</button>`
        : '<span class="muted">Zuerst im Tab Anlage einen Anschluss anlegen.</span>'}</div>
      ${SCANS.length && offen !== "cisco-vorab" ? `<div class="body">${SCANS.map(s => `<div class="geraet">Gescannt: <span class="mono">${esc(s.mac)}</span>
        <span class="muted">${s.typ ? `${s.typ === "ata" ? "Cisco ATA" : `Cisco ${esc(s.typ)}`}, ` : ""}${esc(s.von)}, ${esc(zeit(s.zeit))}</span>
        <button class="small primary" data-act="scan-nehmen" data-key="${esc(s.mac)}">Eintragen</button>
        <button class="small" data-act="scan-weg" data-key="${esc(s.mac)}">Verwerfen</button></div>`).join("")}</div>` : ""}
      ${GESEHEN.length ? `<div class="body">${GESEHEN.map(gesehen).join("")}</div>` : ""}
      <div class="body hint" style="border-top:1px solid var(--line)">DHCP-Option 150 = Adresse dieses Servers setzen. Firmware, Sprache, Klingeltöne,
        Hintergründe und Anpassungen der Telefondateien stehen in den Karten darunter.</div>
      ${(CISCO.standorte || []).map(s => `<div class="body hint"><div>Am Standort ${esc(s.name)} auf den Proxy dort: DHCP-Option 150 = <span class="mono">${esc(s.adresse)}</span></div>
        ${s.aktuell ? "" : `<div>Keine Verbindung zum Proxy, er liefert den letzten Stand aus.</div>`}
        ${s.fremd.map(f => `<div class="msg bad">${esc(f.geraet)} (${esc(f.nummer)}) fragt an diesem Standort an, der Anschluss gehört aber zum Standort ${esc(f.standort)}. Bitte im Tab Anlage den Standort des Anschlusses ändern.</div>`).join("")}</div>`).join("")}`;
  }

  // Karte „Ansagemenüs“; der Editor (static/menue.js) lebt in #menue-editor und wird mit jedem Zeichnen wieder geöffnet, solange offen = "menue/…"
  function renderMenues() {
    const ziel = (m) => D.rufnummern.filter(r => r.ziel === m.number).map(r => `<span class="mono">${esc(r.e164)}</span>`).join("<br>")
      || '<span class="muted">keine</span>';
    $("#menue-card").innerHTML = `<h2>Ansagemenüs <span class="count">(${D.menues.length})</span></h2>
      <div class="body"><div class="hint">Ein Anrufer hört eine vorgelesene Ansage und kommt mit einer Taste zu einem Anschluss, einer Gruppe, einem Postfach, einem Konferenzraum oder einem
        weiteren Menü. Eine Rufnummer führt zu einem Menü, indem man sie im Tab Anlage an der Leitung unter „Rufnummern“ dem Menü zuordnet. Ein Menü hat eine eigene interne Nummer.</div></div>
      <table><thead><tr><th>Name</th><th>Nummer</th><th>Ansage</th><th>Rufnummern</th><th></th></tr></thead><tbody>
      ${D.menues.map(m => `<tr><td>${esc(m.name)}</td><td class="mono">${esc(m.number)}</td>
        <td>${m.ansage ? `<button class="small" data-act="menue-hoeren" data-id="${m.id}">▶ Anhören</button>` : '<span class="muted">keine Ansage</span>'}
          ${m.ansage_veraltet ? `<br><button class="small" data-act="menue-ansage" data-id="${m.id}" title="Die Ansage gehört noch zum vorigen Text">Ansage veraltet – erneut erzeugen</button>` : ""}</td>
        <td>${ziel(m)}</td><td>${knoepfe("menue", m.id)}</td></tr>`).join("")
        || `<tr><td colspan="5" class="empty">Noch kein Ansagemenü.</td></tr>`}</tbody></table>
      <div class="body" style="border-top:1px solid var(--line)">${offen === "menue/neu" ? "" : `<button class="primary" data-act="auf" data-id="menue/neu">+ Neues Menü</button>`}
        <div id="menue-editor" hidden></div></div>`;
    if (!offen.startsWith("menue/")) return;
    const m = offen === "menue/neu" ? null : D.menues.find(x => String(x.id) === offen.slice(6));
    if (offen !== "menue/neu" && !m) { offen = ""; return; }
    const nr = (l) => l.map(x => ({ number: x.nummer, name: x.name }));
    MenueEditor.oeffnen($("#menue-editor"), {
      menue: m,
      menues: D.menues.map(x => ({ id: x.id, name: x.name })),
      ziele: { dial: nr([...D.anschluesse, ...D.gruppen]), conf: D.konferenzen.map(r => ({ id: String(r.id), name: r.name, number: r.number })),
        queue: D.warteschlangen, jitsi: D.jitsi.map(j => ({ number: j.number, name: j.room })), voicemail: D.postfaecher.filter(p => p.eingeschaltet).map(p => ({ number: p.nummer })) },
      neuMethode: "PUT", titelNeu: "Neues Ansagemenü", nummerPlatzhalter: "200", freieNummer: false, tasten: [..."1234567890*#"], sprache: D.sprache, hochladen: false, nummerPflicht: true, textImMenue: true,
      aktionen: ["dial", "ivr", "conf", ...(D.module.jitsi === false ? [] : ["jitsi"]), ...(D.module.warteschlangen === false ? [] : ["queue"]), "voicemail", "repeat", "hangup"],
      urls: {
        speichern: (id) => `/api/anlage/menue/${id ?? "neu"}`,
        ansageNeu: (id) => `/api/anlage/menue/${id}/ansage`,
        anhoeren: (id) => `/api/anlage/menue/${id}/ansage`,
        probe: "/api/anlage/sprache/probe",
      },
      nachSpeichern: async (id) => { offen = `menue/${id}`; await load(); },
      nachSchliessen: () => { offen = ""; render(); },
    });
  }

  const formKonferenz = (k) => `<form data-form="konferenz" data-key="${esc(k ? k.id : "neu")}" autocomplete="off">
      <div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${esc(k ? k.name : "")}"></div>
        <div><label>Nummer</label><input name="nummer" required inputmode="numeric" pattern="[1-9][0-9]{1,4}" title="2 bis 5 Ziffern"
          placeholder="500" value="${esc(k ? k.number : "")}"></div></div>
      <div class="row"><div><label>PIN (3–8 Ziffern, leer = ohne)</label><input name="pin" inputmode="numeric" pattern="[0-9]{3,8}" maxlength="8"
          autocomplete="off" value="${esc(k ? k.pin : "")}"></div>
        <div><label>Moderator-PIN (3–8 Ziffern, leer = ohne)</label><input name="mpin" inputmode="numeric" pattern="[0-9]{3,8}" maxlength="8"
          autocomplete="off" value="${esc(k ? k.mpin : "")}"></div></div>
      <div class="row"><div><label>Höchstzahl Teilnehmer (2–50, leer = unbegrenzt)</label><input name="max" type="number" min="2" max="50"
          value="${esc(k && k.max ? k.max : "")}"></div>
        <div><label>Musik, solange man allein im Raum ist</label><select name="music">${wahl([["default", "wie beim Halten"], ...D.musik.map(m => [m.id, m.name]),
            ["", "keine"]], k ? k.music : "default")}</select>
          <label class="check"><input type="checkbox" name="announce" ${k && !k.announce ? "" : "checked"}> Teilnehmerzahl ansagen</label>
          <label class="check"><input type="checkbox" name="aufzeichnen" ${k && k.aufzeichnen ? "checked" : ""}> Aufzeichnen</label>
          ${D.aufzeichnung && D.aufzeichnung.immer ? "" : `<div class="hint" style="margin:0 0 0 24px">Nur bei Aufzeichnung „immer“.</div>`}</div></div>
      <div class="actions"><button class="primary" type="submit">${k ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  function renderKonferenzen() {
    const ziel = (k) => D.rufnummern.filter(r => r.ziel === k.number).map(r => `<span class="mono">${esc(r.e164)}</span>`).join("<br>")
      || '<span class="muted">keine</span>';
    $("#konferenz-card").innerHTML = `<h2>Konferenzräume <span class="count">(${D.konferenzen.length})</span></h2>
      <div class="body"><div class="hint">Wer die Nummer eines Raums wählt, kommt in die Konferenz, auch von draußen, wenn eine Rufnummer darauf zeigt oder ein Ansagemenü
        den Raum als Ziel hat. Mit Moderator-PIN beginnt die Konferenz erst, wenn ein Moderator da ist.</div></div>
      <table><thead><tr><th>Name</th><th>Nummer</th><th>PIN</th><th>Jetzt drin</th><th>Rufnummern</th><th></th></tr></thead><tbody>
      ${D.konferenzen.map(k => `<tr><td>${esc(k.name)}</td><td class="mono">${esc(k.number)}</td>
        <td>${k.pin ? "gesetzt" : '<span class="muted">keine</span>'}${k.mpin ? ", Moderator" : ""}</td><td>${esc(k.aktiv)}</td>
        <td>${ziel(k)}</td><td>${knoepfe("konferenz", k.id)}</td></tr>
        ${offen === `konferenz/${k.id}` ? `<tr><td colspan="6">${formKonferenz(k)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="6" class="empty">Noch kein Konferenzraum.</td></tr>`}</tbody></table>
      ${neu("konferenz", "Konferenzraum anlegen", formKonferenz)}`;
  }

  const formFax = (x) => `<form data-form="fax" data-key="${esc(x ? x.nummer : "")}" autocomplete="off">
      ${D.leitungen.length ? `<div class="row"><div><label>Rufnummer</label>${rufnummerWahl(x)}
          <div class="hint">Unter dieser Nummer kommen Faxe an, und unter ihr wird gesendet.</div></div></div>` : ""}
      <div class="row"><div><label>Interne Nummer</label><input name="nummer" required inputmode="numeric" pattern="[1-9][0-9]{1,4}" title="2 bis 5 Ziffern"
          placeholder="810" value="${esc(x ? x.nummer : "")}" ${x ? "disabled" : ""}>${x ? "" : '<div class="hint">Muss frei sein, sie darf kein Anschluss sein.</div>'}</div>
        <div><label>Name</label><input name="name" required maxlength="60" value="${esc(x ? x.name : "")}" placeholder="Fax Büro"></div></div>
      <div class="row"><div><label>Empfangene Faxe per Mail an (leer = nur hier)</label><input name="mail" type="email" maxlength="200"
          autocapitalize="none" spellcheck="false" value="${esc(x ? x.mail : "")}"></div>
        <div class="abgehend-wahl" ${x && x.rufnummer ? "hidden" : ""}><label>Senden unter (ohne eigene Rufnummer)</label><select name="abgehend"><option value="">keine, nur empfangen</option>
          ${wahl(D.rufnummern.filter(r => !x || r.e164 !== x.rufnummer).map(r => [r.e164, r.e164]), x && !x.rufnummer && x.abgehend)}</select></div></div>
      ${D.mail ? "" : `<div class="hint">Der Mailversand ist nicht eingerichtet (Tab Einstellungen). Faxe liegen dann nur hier.</div>`}
      <div class="actions"><button class="primary" type="submit">${x ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  function renderFaxe() {
    const ziel = (x) => D.rufnummern.filter(r => r.ziel === x.nummer).map(r => `<span class="mono">${esc(r.e164)}</span>`).join("<br>")
      || '<span class="muted">keine</span>';
    $("#fax-card").innerHTML = `<h2>Faxnummern <span class="count">(${D.faxe.length})</span></h2>
      <div class="body"><div class="hint">Eine Faxnummer nimmt Faxe an, intern über ihre Nummer und von draußen über ihre Rufnummer.
        Empfangene Faxe stehen unten als PDF und gehen auf Wunsch per Mail weiter. Wer sie auf seiner Benutzerseite sehen darf, steht im Tab Benutzer.</div></div>
      <table><thead><tr><th>Intern</th><th>Name</th><th>Mail</th><th>Nach draußen als</th><th>Rufnummern</th><th></th></tr></thead><tbody>
      ${D.faxe.map(x => `<tr><td class="mono">${esc(x.nummer)}</td><td>${esc(x.name)}</td><td>${x.mail ? esc(x.mail) : '<span class="muted">–</span>'}</td>
        <td class="mono">${x.abgehend ? esc(x.abgehend) : '<span class="muted">nur empfangen</span>'}</td><td>${ziel(x)}</td><td>${knoepfe("fax", x.nummer)}</td></tr>
        ${offen === `fax/${x.nummer}` ? `<tr><td colspan="6">${formFax(x)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="6" class="empty">Noch keine Faxnummer.</td></tr>`}</tbody></table>
      ${neu("fax", "Faxnummer anlegen", formFax)}`;
  }

  function hinweis(text) {
    const e = $("#errors");
    e.textContent = text || "";
    e.style.display = text ? "block" : "none";
  }

  async function ladeCisco() {
    const ci = await api("/api/cisco");
    CISCO = ci.ok ? ci : null;
    const gs = CISCO && CISCO.modul_an ? await api("/api/cisco/gesehen") : [];
    GESEHEN = Array.isArray(gs) ? gs : [];
    const sc = CISCO && CISCO.modul_an && alleGeraete().some(g => g.admin) ? await api("/api/cisco/gescannt") : {};
    SCANS = sc.ok ? sc.liste : [];
  }

  // Mit der App gescannte MAC-Adresse gleich ins offene Formular übernehmen; ist keins offen, geht „Telefon eintragen“ auf
  let scanStand = null;
  async function scansHolen() {
    if (document.hidden || location.hash !== "#cisco" || !D || !CISCO || !CISCO.modul_an || !alleGeraete().some(g => g.admin)) return;
    const j = await api("/api/cisco/gescannt");
    if (!j.ok) return;
    SCANS = j.liste;
    const neuster = j.liste[0];
    const bisher = scanStand;
    scanStand = Math.max(bisher || 0, neuster ? neuster.nr : 0);
    if (bisher === null || !neuster || neuster.nr <= bisher) return;      // was beim Öffnen der Seite schon da war, steht nur in der Liste
    if (!offen && D.anschluesse.length) { offen = "cisco-vorab"; renderCisco(); }
    scanEinsetzen(neuster);
  }
  function scanEinsetzen(s) {
    const f = $("#cisco-card form[data-form=cisco-vorab]") || $("#cisco-card form[data-form=cisco-mac]");
    if (!f) return;
    f.elements.mac.value = s.mac;
    modellAnpassen(f);
    const t = f.elements.modell || f.elements.typ;
    if (t && !erkannt(s.mac)) {      // Modell vom Barcode; steht es nicht darauf, von Hand wählen
      if (s.typ && [...t.options].some(o => o.value === s.typ)) t.value = s.typ;
      else if (t.name === "modell") t.value = "";
      t.dispatchEvent(new Event("change", { bubbles: true }));
    }
    showMsg(f.querySelector(".msg"), true, `MAC-Adresse vom Scan mit ${s.von} übernommen.`);
    f.scrollIntoView({ block: "center" });
  }
  setInterval(scansHolen, 2500);

  async function load() {
    const beginn = Date.now();
    const [j, sl] = await Promise.all([api("/api/anlage"), api("/api/sharedline")]);
    if (!j.ok) { hinweis(j.error || "Fehler beim Laden"); return; }
    D = j;
    for (const sid of Object.keys(KOPPLUNG)) {      // gemerkte Befehle nur, solange der Server den Code noch als offen meldet (benutzt, verworfen, abgelaufen, entkoppelt, gelöscht)
      if (KOPPLUNG[sid].seit >= beginn) continue;   // Stand von vor dem Erzeugen (Takt lief schon): kennt den Code noch nicht
      const st = D.standorte.find(x => String(x.id) === sid);
      if (!st || st.proxy || !(st.kopplung_bis && st.kopplung_bis * 1000 > Date.now())) delete KOPPLUNG[sid];
    }
    if (window.UMGEBUNG && !AGENT) AGENT = !!(await window.UMGEBUNG.laden());
    if (D.standorte.some(s => s.proxy) && Date.now() - ZUSTAND_UM >= 30000) await zustandLaden();
    modulSichtbar(j.module || {});
    APPS = Object.fromEntries((sl.apps_alle || sl.apps || []).map(a => [a.name.toLowerCase(), a]));
    hinweis(j.meldung);
    if (location.hash === "#cisco") await ladeCisco();       // Daten des Tabs „Cisco-Telefone“ nur, wenn er offen ist
    render();
  }

  // Zugangsdaten gibt der Server nur einmal heraus
  async function zugang(name, app = false) {
    const z = await api(geraetUrl(name, "/zugang"));
    if (!z.ok) { alert(z.error || "Fehler"); return; }
    const jabber = (alleGeraete().find(g => g.name === name) || {}).cisco?.modell === "jabber";
    const zeilen = jabber ? [["Server", z.uds || z.server], ...(z.benutzer.length ? z.benutzer : [z.username]).map(b => ["Benutzername", b]), ["Kennwort", z.password]] : [["Registrar / Server", z.server], ["Port", z.port], ["Transport", "UDP"], ["Domain", z.domain],
                    ["Benutzername / Rufnummer", z.number], ["Anmeldename (Auth-Name)", z.username], ["Kennwort", z.password]];
    const box = document.createElement("div");
    box.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:1000";
    box.innerHTML = `<div role="dialog" style="background:var(--card);padding:20px;border-radius:10px;max-width:520px">
      <h3 style="margin-top:0">${esc(name)} einrichten</h3>
      ${app ? `<div class="hint"><b>App „Telrise Softphone“:</b> nichts zu tun, sie holt sich das Kennwort beim nächsten Abruf selbst.</div>
      <div class="hint"><b>Anderes Gerät</b> (z. B. Gigaset): diese Werte dort eintragen und das Gerät als Telefon führen.</div>` : ""}
      <div class="hint">${jabber ? "In Jabber unter <b>Erweiterte Einstellungen</b> als Kontotyp <b>Cisco Unified Communications Manager 9 oder höher</b> wählen, den Server eintragen und dann mit Benutzername und Kennwort anmelden. Führt der DNS-Eintrag _cisco-uds._tcp zu diesem Server, reichen Benutzername und Kennwort. " + (z.benutzer.length ? "" : "Im Tab Benutzer gehört die Nummer noch niemandem. Trage sie dort ein, dann gilt die E-Mail-Adresse des Benutzers als Benutzername. ") : app ? "" : "Diese Werte am Telefon eintragen. "}Nach bis zu 20 Sekunden gilt das neue Kennwort. Das Kennwort erscheint nur dieses eine Mal, danach hilft <b>Neues Kennwort</b>.</div>
      ${jabber ? `<div class="hint">Damit auch das Kennwort aus dem Active Directory zum Telefonieren reicht, im Tab Anmeldung die Anmeldeseite für Jabber einschalten.</div>` : ""}
      <table class="zugang">${zeilen.map(([t, w]) => `<tr><td class="muted">${t}</td><td class="mono">${esc(w)}</td>
        <td><button class="small" data-kopie="${esc(w)}">Kopieren</button></td></tr>`).join("")}</table>
      <div class="actions" style="margin-top:12px"><button class="primary" data-zu>Fertig</button>
        ${app ? `<button data-telefon>Als Telefon führen</button>` : ""}</div></div>`;
    box.addEventListener("click", async (e) => {
      if ("zu" in e.target.dataset) box.remove();
      else if ("telefon" in e.target.dataset) {
        const r = await api(geraetUrl(name, "/art"), { method: "POST", body: JSON.stringify({ art: "telefon" }) });
        if (!r.ok) { alert(r.error || "Fehler"); return; }
        e.target.disabled = true; e.target.textContent = "Wird als Telefon geführt";
        await load();
      }
      else if (e.target.dataset.kopie !== undefined) {
        e.target.textContent = await kopieren(e.target.dataset.kopie) ? "Kopiert" : "Bitte markieren";
      }
    });
    document.body.appendChild(box);
  }

  async function qr(name) {
    const r = await api(geraetUrl(name, "/onboarding"), { method: "POST", body: "{}" });
    if (r.ok) showOnboarding(r); else alert(r.error || "Fehler");
  }

  // Karten von anlage.js stehen in den Tabs Anlage, Einstellungen (Standorte), Cisco-Telefone und Fax (Faxnummern)
  const beide = (typ, f) => ["#tab-anlage", "#tab-einstellungen", "#tab-dienste", "#tab-cisco", "#tab-merkmale"].forEach(t => $(t).addEventListener(typ, f));
  const EIGENE_AKTE = new Set(["auf", "kopie", "menue-hoeren", "weg", "geraet-weg", "kennwort", "menue-ansage",
    "sipgate-nummern", "cisco-neustart", "cisco-sicher", "cisco-ausblenden", "app-admin", "scan-weg", "scan-nehmen", "cisco-fw-weg", "qr", "hinweis"]);
  beide("click", async (e) => {
    const b = e.target.closest("button[data-act]");
    // nur eigene Knöpfe: im Tab Einstellungen liegen auch Karten anderer Skripte (Softphone, Zertifikat) mit data-act
    if (!b || !EIGENE_AKTE.has(b.dataset.act)) return;
    const { act, name, art, key } = b.dataset;
    if (act === "auf") { offen = offen === b.dataset.id ? "" : b.dataset.id; kopie = null; return render(); }
    if (act === "hinweis") {     // Hinweis → Einstellung: Proxy im eigenen Tab, sonst Formular des Standorts bzw. der Leitung öffnen
      const ziel = b.dataset.ziel;
      if (ziel === "rand") { location.hash = "rand"; return; }
      offen = ziel; kopie = null;
      location.hash = ziel.startsWith("standort/") ? "einstellungen" : "anlage";
      render();
      const f = $(`form[data-form="${ziel.split("/")[0]}"][data-key="${ziel.split("/")[1]}"]`);
      setTimeout(() => { if (f) f.scrollIntoView({ block: "center" }); }, 50);   // erst, wenn der Tab sichtbar ist
      return;
    }
    if (act === "sipgate-nummern") {        // Rufnummern des Kontos über die REST-API von sipgate, Zugang nur für diesen Abruf
      const f = b.closest("form"), tid = prompt("sipgate: Token-ID des Personal Access Tokens");
      if (!tid) return;
      const tok = prompt("sipgate: Token");
      if (!tok) return;
      b.disabled = true;
      const r = await api("/api/anlage/sipgate-nummern", { method: "POST", body: JSON.stringify({ token_id: tid, token: tok }) });
      b.disabled = false;
      if (!r.ok) { alert(r.error || "Fehler"); return; }
      const da = f.elements.rufnummern.value.split(/[,;\n]+/).map(x => x.trim()).filter(Boolean);
      const alle = [...new Set([...da, ...r.nummern])];
      f.elements.rufnummern.value = alle.join(", ");
      alert(`${r.nummern.length} Rufnummern von sipgate, ${alle.length - da.length} neu. Zum Übernehmen speichern.`);
      return;
    }
    if (act === "kopie") {       // neue Leitung mit den Einstellungen dieser, z. B. weiteres Konto beim selben Provider
      const l = D.leitungen.find(x => String(x.id) === b.dataset.key);
      kopie = { ...l, name: `${l.name} (Kopie)`, benutzer: "", nummern: [], offen: true };
      offen = "leitung/neu";
      render();
      const f = $('#leitung-card form[data-key="neu"]');
      f.scrollIntoView({ block: "center" });
      f.elements.benutzer.focus();
      return;
    }
    if (act === "scan-nehmen") {
      const s = SCANS.find(x => x.mac === key);
      offen = "cisco-vorab";
      renderCisco();
      if (s) scanEinsetzen(s);
      return;
    }
    if (act === "menue-hoeren") { MenueEditor.abspielen(`/api/anlage/menue/${b.dataset.id}/ansage?t=${Date.now()}`).catch(() => alert("Abspielen nicht möglich.")); return; }
    let r = { ok: true };
    b.disabled = true;
    if (act === "weg") {
      const p = art === "anschluss" || art === "gruppe" ? postfach(key) : null, n = p ? p.neu + p.alt : 0;
      if (confirm(`${{ anschluss: "Anschluss", gruppe: "Gruppe", standort: "Standort", leitung: "Leitung", menue: "Ansagemenü", konferenz: "Konferenzraum", fax: "Faxnummer" }[art]} wirklich löschen?`
                  + (n ? ` Auch ${n} Nachricht${n === 1 ? " wird" : "en werden"} gelöscht.` : "")))
      {
        const weg = (extra) => api(url(art, key) + `?nachrichten=${n ? 1 : 0}${extra}`, { method: "DELETE" });
        r = await weg("");
        if (!r.ok && r.bestaetigen) r = confirm([].concat(r.bestaetigen).join("\n\n") + "\n\nTrotzdem löschen?") ? await weg("&rufnummern=1") : { ok: true };
      }
    } else if (act === "geraet-weg") {
      const g = alleGeraete().find(x => x.name === name) || {}, weitere = g.cisco ? g.leitungen || g.cisco.leitungen || [] : [];
      if (confirm(`${name} löschen?${g.nummer ? `\n\nDas Gerät hat noch die Nummer${weitere.length ? "n" : ""} ${[g.nummer, ...weitere.map(l => l.nummer)].join(", ")}. Der Anschluss und seine Rufnummer bleiben.` : ""}`
                  + "\n\nDas Gerät kann sich danach nicht mehr anmelden.")) r = await api(geraetUrl(name), { method: "DELETE" });
    } else if (act === "kennwort") {
      if (confirm(art === "telefon" ? `Neues Kennwort für ${name}? Das Telefon kann sich erst damit wieder anmelden.`
                                    : `Neues Kennwort für ${name}? Das alte gilt dann nicht mehr. Die neuen Zugangsdaten erscheinen danach.`)) {
        r = await api(geraetUrl(name, "/password"), { method: "POST", body: "{}" });
        if (r.ok) await zugang(name, art !== "telefon");
      }
    } else if (act === "menue-ansage") {
      const vorher = b.textContent;
      b.textContent = "Ansage wird erzeugt …";
      r = await api(`/api/anlage/menue/${b.dataset.id}/ansage`, { method: "POST", body: "{}" });
      b.textContent = vorher;
    } else if (act === "cisco-neustart") {
      r = await api(`/api/cisco/neustart/${encodeURIComponent(name)}`, { method: "POST", body: "{}" });
      if (r.ok) alert(r.gesendet ? "Neustart gesendet." : "Neustart ließ sich nicht senden (das Telefon ist nicht angemeldet).");
    } else if (act === "cisco-sicher") {
      const ein = !!b.dataset.an;
      if (confirm(ein ? `Verbindung von ${name} verschlüsseln?\n\nDas Telefon startet neu und merkt sich dabei das Zertifikat dieser Anlage. `
          + "Löschen lässt es sich nur am Telefon selbst: Einstellungen → Administratoreinstellungen → Einstellungen zurücksetzen → Sicherheitseinstellungen."
          : `Verschlüsselung von ${name} ausschalten? Das Telefon startet neu.`))
        r = await api(`/api/cisco/verschluesselung/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ an: ein }) });
    } else if (act === "app-admin") {
      if (!b.dataset.an || confirm(`Admin-Tab auf ${name} einschalten? Wer dieses Gerät benutzt, kann damit MAC-Adressen von Telefonen an diese Seite schicken.`))
        r = await api(geraetUrl(name, "/admin"), { method: "POST", body: JSON.stringify({ an: !!b.dataset.an }) });
    } else if (act === "scan-weg") {
      r = await api(`/api/cisco/gescannt/${encodeURIComponent(key)}`, { method: "DELETE" });
      SCANS = SCANS.filter(x => x.mac !== key);
    } else if (act === "cisco-ausblenden") {
      r = await api(`/api/cisco/gesehen/${encodeURIComponent(key)}/ausblenden`, { method: "POST", body: "{}" });
    } else if (act === "cisco-fw-weg") {
      if (confirm(`Firmware ${key} entfernen? Telefone dieses Modells laden dann keine neue Firmware mehr.`))
        r = await api(`/api/cisco/firmware/${encodeURIComponent(key)}`, { method: "DELETE" });
    } else if (act === "qr") await qr(name);
    b.disabled = false;
    if (!r.ok) { alert(r.error || "Fehler"); return; }
    if (act !== "qr") await load();
    if (act === "weg" && r.warnung) hinweis(r.warnung);      // z. B. Nachrichten ließen sich nicht löschen
  });

  beide("change", async (e) => {
    const f = e.target.form;
    if (e.target.matches(".ruf-ziel, .ruf-notbetrieb")) {        // Rufnummer an der Leitung zuordnen
      const { nummer, leitung } = e.target.dataset, r = D.rufnummern.find(x => x.e164 === nummer), zeile = e.target.closest("tr");
      const ziel = zeile.querySelector(".ruf-ziel").value, nb = zeile.querySelector(".ruf-notbetrieb");
      e.target.disabled = true;
      const x = ziel ? await api(url("rufnummer", nummer), { method: "PUT", body: JSON.stringify({ neu: !r, leitung, ziel, ...(nb ? { notbetrieb_an: nb.value } : {}) }) })
        : await api(url("rufnummer", nummer), { method: "DELETE" });
      if (!x.ok) alert(x.error || "Fehler");
      return load();
    }
    if (e.target.classList.contains("geraet-nummer")) {        // Nummer eines Geräts ändern
      const s = e.target, name = s.dataset.name, neu = s.value;
      const g = alleGeraete().find(x => x.name === name);
      const hinweis = g && g.cisco ? "Das Telefon startet dafür neu und meldet sich mit der neuen Nummer an."
        : g && g.art === "telefon" ? "Am Telefon muss die Nummer (Benutzername) danach ebenfalls geändert werden."
        : "Die App übernimmt die Nummer beim nächsten Abruf (iPhone/Mac: sonst in der App ändern).";
      if (!confirm(`${name} von ${s.dataset.alt} auf ${neu} umstellen? ${hinweis}`)) { s.value = s.dataset.alt; return; }
      s.disabled = true;
      const r = await api(geraetUrl(name, "/number"), { method: "POST", body: JSON.stringify({ dn: neu }) });
      if (!r.ok) { alert(r.error || "Fehler"); s.value = s.dataset.alt; s.disabled = false; return; }
      offen = "";
      return load();
    }
    if (e.target.name === "transport" && f && f.dataset.form === "leitung") {       // üblicher Port, außer er ist eigens gewählt
      const p = f.elements.port;
      if (["5060", "5061"].includes(p.value)) p.value = e.target.value === "tls" ? "5061" : "5060";
      return;
    }
    if (e.target.name === "art" && f && f.dataset.form === "leitung") {      // Vorgaben der Art einsetzen, Eingetipptes bleibt
      const l = D.leitungen.find(x => String(x.id) === f.dataset.key), w = leitungWerte(f);
      const { benutzer, proxy, ausland, minuten, gleichzeitig, ...technik } = D.vorgaben[w.art];
      // Grenzen nur ersetzen, wenn sie noch auf einer Vorgabe stehen
      for (const [n, wert] of [["minuten", minuten], ["gleichzeitig", gleichzeitig]])
        if (Object.values(D.vorgaben).some(v => String(v[n]) === w[n])) technik[n] = wert;
      f.outerHTML = formLeitung(l, { ...w, ...technik, offen: f.querySelector("details").open || !technik.anmelden });
      const k = $("#leitung-card form").elements;
      k.kennwort.value = w.kennwort;
      k.art.focus();
      return;
    }
    if (f && ["geraet", "cisco-anlegen", "cisco-vorab"].includes(f.dataset.form) && ["art", "modell", "wie"].includes(e.target.name)) {
      const felder = f.querySelector(".cisco-felder");
      if (f.dataset.form === "geraet" && felder) felder.hidden = f.elements.art.value !== "cisco";
      if (felder) felder.querySelector(".cisco-port").hidden = f.elements.modell.value !== "ata";
      if (f.dataset.form === "cisco-anlegen") {       // vorhandenes Tischtelefon: Name und Nummer stehen schon fest
        const neu = f.elements.wie.value === "neu";
        f.querySelector(".neu-name").hidden = f.querySelector(".neu-nr").hidden = !neu;
        f.elements.name.required = neu;
      }
      return;
    }
    const feld = { "hinweis-ruf": "hinweis_ruf", amt: "amt", "fuer-nummer": "fuer_nummer" }[e.target.id];
    if (!feld) return;
    const wert = e.target.type === "checkbox" ? e.target.checked : e.target.value;
    const r = await api("/api/anlage/einstellungen", { method: "PUT", body: JSON.stringify({ [feld]: wert }) });
    if (!r.ok) alert(r.error || "Fehler");
    load();
  });

  beide("input", (e) => {
    if (e.target.name === "mac" && e.target.form) modellAnpassen(e.target.form);
    const f = e.target.form;
    if (!f || !["anschluss", "fax"].includes(f.dataset.form)) return;
    if (e.target.name === "nummer") f.dataset.selbst = "1";        // selbst getippt: das Muster überschreibt nichts mehr
    if (e.target.name !== "rufnummer") return;
    const r = e.target.value.trim(), w = f.querySelector(".abgehend-wahl");
    if (w) w.hidden = !!r;
    if (!f.dataset.key && !f.dataset.selbst && D.kurz_muster) {
      const n = e164(r).replace(/[^0-9]/g, "").length >= D.kurz_muster.length ? ausMuster(D.kurz_muster, e164(r)) : "";
      // beim Fax nur eine freie Nummer vorschlagen, die aus dem Muster gehört oft schon einem Anschluss
      f.elements.nummer.value = f.dataset.form === "fax" && D.anschluesse.some(a => a.nummer === n) ? "" : n;
    }
  });

  beide("submit", async (e) => {
    e.preventDefault();
    // Formulare des Menü-Editors (static/menue.js) und der Einstellungen der Installation (static/umgebung.js) behandeln diese selbst
    if (!e.target.dataset.form || e.target.classList.contains("umgebung-form")) return;
    const f = e.target, art = f.dataset.form, btn = f.querySelector("button[type=submit]"), v = (n) => f[n] ? f[n].value.trim() : "";
    const key = f.dataset.key || v("nummer");
    let r;
    btn.disabled = true;
    if (art === "cisco-hochladen") {          // Datei oder ZIP: multipart, kein JSON
      const datei = f.elements.datei.files[0], msg = f.querySelector(".msg");
      hochladend = true;
      showMsg(msg, true, "Wird hochgeladen …");
      try {
        const x = await fetch("/api/cisco/dateien", { method: "POST", headers: { "X-Telrise-Request": "1" }, body: (() => { const d = new FormData(); d.append("datei", datei); return d; })() });
        if (x.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname); return; }
        r = await x.json().catch(() => ({ ok: false, error: x.status === 413 ? "Die Datei ist zu groß." : `HTTP ${x.status}` }));
      } catch { r = { ok: false, error: "telrise ist nicht erreichbar." }; }
      hochladend = false;
      btn.disabled = false;
      if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
      await load();
      showMsg($("#cisco-card form[data-form=cisco-hochladen] .msg"), true, `${r.dateien} Datei${r.dateien === 1 ? "" : "en"} abgelegt.`);
      return;
    }
    if (art === "kurz-muster") {
      r = await api("/api/kurznummern", { method: "PUT", body: JSON.stringify({ muster: v("muster") }) });
      btn.disabled = false;
      if (!r.ok) { showMsg(f.querySelector(".msg"), false, r.error || "Fehler"); return; }
      await load();
      showMsg($("#anschluss-card form[data-form=kurz-muster] .msg"), true, r.muster ? `Muster ${r.muster} gespeichert.` : "Kein Muster.");
      return;
    }
    if (art === "cisco-anlegen") {
      const c = ciscoAngaben(v("modell"), v("mac"), v("port"));
      r = v("wie") === "neu"
        ? await api("/api/phoneapp/mobiles", { method: "POST", body: JSON.stringify({ name: v("name"), dn: v("nummer"), art: "telefon", cisco: c }) })
        : await api("/api/cisco/uebernehmen", { method: "POST", body: JSON.stringify({ name: v("wie"), ...c }) });
    } else if (art === "cisco-vorab") {
      const da = new Set(alleGeraete().map(g => g.name.toLowerCase()));
      let name = v("name"), n = 2;
      if (!name) for (name = `Cisco${v("nummer")}`; da.has(name.toLowerCase()); n++) name = `Cisco${v("nummer")}x${n}`;
      if (v("name") && da.has(name.toLowerCase())) r = { ok: false, error: `Das Gerät ${name} gibt es schon.` };
      else r = await api("/api/phoneapp/mobiles", { method: "POST", body: JSON.stringify({ name, dn: v("nummer"), art: "telefon", cisco: ciscoAngaben(v("modell"), v("mac"), v("port")) }) });
    } else if (art === "cisco-mac") {
      const g = alleGeraete().find(x => x.name === key), typ = f.elements.typ ? v("typ") : "";
      if (g && typ && reihe(typ) !== g.cisco.modell && !confirm(`${key} auf Cisco ${typ} umstellen?\n\nDie Nummer ${g.nummer} bleibt. `
          + "Weitere Leitungen, Telefonvorlage, Tasten, Kurzwahlen, Verschlüsselung und eigene Anpassungen gehören zum bisherigen Modell und werden entfernt.")) { btn.disabled = false; return; }
      r = await api(`/api/cisco/mac/${encodeURIComponent(key)}`, { method: "PUT", body: JSON.stringify({ mac: v("mac"), typ: f.elements.typ ? v("typ") : "" }) });
    } else if (art === "cisco-leitungen") {
      r = await api(`/api/cisco/leitungen/${encodeURIComponent(key)}`, { method: "PUT",
        body: JSON.stringify({ nummern: [0, 1, 2, 3].map(i => v("l" + i)).filter(Boolean) }) });
    } else if (art === "cisco-modul") {
      r = await api(`/api/cisco/modul/${encodeURIComponent(key)}`, { method: "PUT", body: JSON.stringify({ art: v("art"), anzahl: +v("anzahl") }) });
      if (r.ok) dispatchEvent(new Event("cisco-modul"));
    } else if (art === "geraet") {
      const cisco = v("art") === "cisco", jabber = v("art") === "jabber";
      r = await api("/api/phoneapp/mobiles", { method: "POST", body: JSON.stringify({ name: v("name"), dn: key, art: cisco || jabber ? "telefon" : v("art"),
        ...(jabber ? { cisco: { modell: "jabber" } } : cisco ? { cisco: ciscoAngaben(v("modell"), v("mac"), v("port")) } : {}) }) });
    } else {
      const b = art === "leitung" ? leitungWerte(f) : { neu: !f.dataset.key, name: f.elements.name ? f.elements.name.value : "" };
      const rn = f.elements.rufnummer;       // Auswahl am Anschluss und am Fax, die Leitung steht an der Nummer
      const ruf = rn ? { rufnummer: rn.value, leitung: rn.selectedOptions[0].dataset.leitung || "" } : {};
      if (art === "anschluss") Object.assign(b, { standort: v("standort"), abgehend: v("abgehend"), email: v("email"), kollegen: f.elements.kollegen.checked,
        ...ruf });
      if (art === "anschluss" && key !== v("nummer")) {       // interne Nummer geändert
        const ger = ((D.anschluesse.find(x => x.nummer === key) || {}).geraete || []);
        const hand = ger.filter(g => g.art === "telefon" && !g.cisco).map(g => g.name);
        const frage = [`Interne Nummer ${key} in ${v("nummer")} ändern?`];
        if (ger.some(g => g.cisco)) frage.push("Cisco-Telefone starten neu.");
        if (ger.some(g => g.art !== "telefon")) frage.push("Apps übernehmen die neue Nummer von selbst.");
        if (hand.length) frage.push(`Am Gerät selbst eintragen, das Kennwort bleibt: ${hand.join(", ")}`);
        if (!confirm(frage.join("\n\n"))) { btn.disabled = false; return; }
        b.nummer = v("nummer");
      }
      if (art === "gruppe") Object.assign(b, { sekunden: v("sekunden"),
        mitglieder: [...f.querySelectorAll("input[name=m]:checked")].map(i => i.value) });
      if (art === "standort") Object.assign(b, { vorwahl: v("vorwahl"), notruf_leitung: v("notruf_leitung") || null,
        ...(f.elements.proxy_adresse ? { proxy_adresse: v("proxy_adresse") } : {}) });
      if (art === "postfach") Object.assign(b, { eingeschaltet: f.elements.eingeschaltet.checked, pin: v("pin"), ...(f.elements.mail ? { mail: f.elements.mail.checked } : { email: v("email") }),
        ...(f.elements.sekunden ? { sekunden: v("sekunden") } : {}) });
      if (art === "konferenz") Object.assign(b, { number: v("nummer"), pin: v("pin"), mpin: v("mpin"), max: v("max"),
        music: f.elements.music.value, announce: f.elements.announce.checked, aufzeichnen: f.elements.aufzeichnen.checked });
      if (art === "fax") Object.assign(b, { mail: v("mail"), abgehend: v("abgehend") || null, ...ruf });
      r = await api(url(art, key), { method: "PUT", body: JSON.stringify(b) });
    }
    btn.disabled = false;
    if (!r.ok) { showMsg(f.querySelector(".msg"), false, r.error || "Fehler"); return; }
    offen = "";
    kopie = null;
    const gname = v("name"), gart = v("art");
    await load();
    if (r.hinweis) alert(r.hinweis);
    if (art === "geraet" && gart !== "cisco") await (["telefon", "jabber"].includes(gart) ? zugang(gname) : qr(gname));
    if (art === "fax" && window.faxAblageLaden) window.faxAblageLaden();      // Absender im Formular „Fax senden“
  });

  window.anlageLaden = load;
  addEventListener("load", load);   // umgebung.js ist erst danach da (Agent erkennen)
  addEventListener("hashchange", () => {
    if (location.hash === "#cisco" && !CISCO) load();         // Tab wird erst jetzt sichtbar: laden, auch wenn anderswo ein Formular offen ist
    else if (["#anlage", "#einstellungen", "#cisco", "#merkmale"].includes(location.hash) && !offen) load();
  });
  load();
  if (window.domainKarte) window.domainKarte(document.getElementById("domain-card"));
  if (window.chatKarte) window.chatKarte(document.getElementById("chat-card"), true);
  if (window.spracheKarte) window.spracheKarte(document.getElementById("sprache-card"));
  // Anmeldungen auffrischen, solange niemand ein Formular offen hat. Meldet sich gerade eine Leitung an, öfter.
  let takt = 0;
  setInterval(() => {
    const bald = D && D.leitungen.some(l => l.zustand === "meldet sich an");
    if (++takt % 5 && !bald) return;
    const muster = $("#anschluss-card input[name=muster]");      // getipptes Muster nicht überschreiben
    const kurzOffen = muster && (muster === document.activeElement || muster.value.trim() !== (D.kurz_muster || ""));
    if (!document.hidden && !offen && !hochladend && !kurzOffen && !(($("#cisco-card input[type=file]") || {}).value) && !($("#tab-anlage").hidden && $("#tab-einstellungen").hidden && $("#tab-cisco").hidden && $("#tab-merkmale").hidden)) load();
  }, 3000);
})();
