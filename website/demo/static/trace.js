// Tab „SIP-Trace“ (nur ohne CME): Trace je Gerät oder Leitung starten, frühere Traces, Gesprächsliste (OPTIONS
// ausblendbar), Ablaufdiagramm je Gespräch, pcap. Server: sip_trace_web.py (/api/sip-trace). Helfer aus anlage.js
// ($, esc, api, badge, showMsg). Nachrichten kommen von Geräten und Anbietern: nur über esc() bzw. textContent.
(() => {
  const box = document.getElementById("trace-card");
  if (!box) return;
  let S = null, offenId = null, G = null, auswahl = null, nurOhneOptions = true, suche = "", waehle = "";
  const uhrzeit = (t) => t ? new Date(t * 1000).toLocaleTimeString("de-DE") : "";
  const datum = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
  const groesse = (b) => b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.ceil((b || 0) / 1024)} KB`;
  const GRUND = { ablauf: "Zeit abgelaufen", knopf: "beendet", groesse: "20 MB erreicht", unterbrochen: "telrise neu gestartet" };
  const offen = () => location.hash === "#trace";

  function style() {
    const s = document.createElement("style");
    s.textContent = `
      #trace-card .leiter { overflow-x: auto; border-top: 1px solid var(--line); }
      #trace-card .leiter svg text { font: 12px ui-monospace, SFMono-Regular, Menlo, monospace; fill: var(--fg, #222); }
      #trace-card .leiter svg .kopf { font-weight: 600; }
      #trace-card .leiter svg .pfeil { cursor: pointer; }
      #trace-card .leiter svg .pfeil:hover line, #trace-card .leiter svg .pfeil.an line { stroke: var(--accent); stroke-width: 2; }
      #trace-card .leiter svg .pfeil.an text { fill: var(--accent); }
      #trace-card pre.sip { white-space: pre-wrap; word-break: break-all; font-size: 12px; background: var(--bg-soft, #f6f6f6);
        padding: 10px; margin: 0; border-top: 1px solid var(--line); max-height: 420px; overflow: auto; }
      #trace-card tr.gespraech { cursor: pointer; } #trace-card tr.gespraech:hover td { background: var(--bg-soft, #f6f6f6); }
      #trace-card tr.gespraech.an td { background: var(--bg-soft, #eef); }
      #trace-card tr.kind td:first-child { padding-left: 24px; }
      #trace-card tr.luecke td { color: var(--bad, #b00); font-style: italic; }`;
    document.head.appendChild(s);
  }

  async function load() {
    S = await api("/api/sip-trace");
    if (S.ok && S.aktiv && offenId === S.aktiv.id) await ladeGespraeche();
    render();
  }

  async function ladeGespraeche() {
    G = await api(`/api/sip-trace/${encodeURIComponent(offenId)}/gespraeche?options=${nurOhneOptions ? 0 : 1}`);
    if (!G.ok) { offenId = null; G = null; }
  }

  function zielOptionen() {
    const g = S.ziele.geraete.map(x => `<option value="geraet:${esc(x.id)}" ${waehle === "geraet:" + x.id ? "selected" : ""}>${esc(x.name)}${x.nummer ? " – " + esc(x.nummer) : ""}</option>`).join("");
    const l = S.ziele.leitungen.map(x => `<option value="leitung:${esc(x.id)}" data-tls="${x.tls ? 1 : 0}" ${waehle === "leitung:" + x.id ? "selected" : ""}>${esc(x.name)}${x.tls ? " (TLS)" : ""}</option>`).join("");
    return (g ? `<optgroup label="Geräte">${g}</optgroup>` : "") + (l ? `<optgroup label="Leitungen">${l}</optgroup>` : "");
  }

  function kopf() {
    const a = S.aktiv;
    if (a) {
      const rest = Math.max(0, Math.round(a.bis - Date.now() / 1000));
      const luecke = a.luecken.some(l => l[1] === null);
      return `<div class="body"><div style="display:flex;flex-wrap:wrap;align-items:center;gap:16px">
          <div>${badge("ok", "läuft")} <b>${esc(a.ziel.name)}</b> <span class="muted">(${a.ziel.art === "leitung" ? "Leitung" : "Gerät"})</span></div>
          <div class="mono">noch ${Math.floor(rest / 60)}:${String(rest % 60).padStart(2, "0")} min</div>
          <div>${esc(a.anzahl)} Nachrichten, ${groesse(a.bytes)}</div>
          ${luecke ? `<div>${badge("warn", "Kamailio nicht erreichbar – Lücke")}</div>` : ""}
          <div class="actions"><button class="danger" data-trace-stopp="${esc(a.id)}">Beenden</button>
            ${offenId === a.id ? "" : `<button data-trace-oeffnen="${esc(a.id)}">Ansehen</button>`}</div></div>
        <div class="msg" id="m-trace"></div></div>`;
    }
    const ziele = zielOptionen();
    return `<div class="body"><form id="f-trace" autocomplete="off">
        <div class="row"><div><label>Gerät oder Leitung</label><select name="ziel" required>${ziele || '<option value="">(keine Geräte und Leitungen)</option>'}</select></div>
          <div><label>Dauer</label><select name="minuten">${[5, 10, 15, 30, 60].map(m => `<option value="${m}" ${m === 10 ? "selected" : ""}>${m} min</option>`).join("")}</select></div></div>
        <div class="hint" id="trace-tls" hidden>TLS-Leitungen laufen nicht über Kamailio und sind im Trace nicht zu sehen.</div>
        <div class="hint">Mitgeschnitten wird, was über Kamailio läuft: Anmeldungen, Gespräche und die zugehörigen Abschnitte zwischen
          Kamailio und Asterisk. Es läuft höchstens ein Trace, bis 60 min und 20 MB; die letzten 10 bleiben gespeichert.</div>
        <div class="actions"><button class="primary" type="submit">Trace starten</button></div><div class="msg" id="m-trace"></div></form></div>`;
  }

  function liste() {
    const t = S.traces;
    if (!t.length) return `<div class="body"><div class="empty">Noch keine Traces.</div></div>`;
    return `<table><thead><tr><th>Beginn</th><th>Ziel</th><th>Ende</th><th>Nachrichten</th><th></th></tr></thead><tbody>
      ${t.map(m => `<tr><td>${datum(m.start)}</td><td>${esc(m.ziel.name)} <span class="muted">${m.ziel.art === "leitung" ? "Leitung" : "Gerät"}</span></td>
        <td>${m.zustand === "laeuft" ? badge("ok", "läuft") : `${uhrzeit(m.ende)} <span class="muted">${esc(GRUND[m.grund] || m.grund)}</span>`}
          ${m.luecken.length ? badge("warn", `${m.luecken.length} Lücke${m.luecken.length > 1 ? "n" : ""}`) : ""}</td>
        <td>${esc(m.anzahl)} <span class="muted">(${groesse(m.bytes)})</span></td>
        <td><div class="actions"><button class="small" data-trace-oeffnen="${esc(m.id)}">${offenId === m.id ? "Geöffnet" : "Öffnen"}</button>
          <a class="btn" style="text-decoration:none;padding:2px 8px;font-size:12px" href="/api/sip-trace/${encodeURIComponent(m.id)}.pcap"
             title="Enthält Rufnummern, Namen und Anmeldedaten (keine Kennwörter)">pcap</a>
          <button class="small danger" data-trace-weg="${esc(m.id)}">Löschen</button></div></td></tr>`).join("")}
      </tbody></table>`;
  }

  function gespraeche() {
    if (!offenId || !G) return "";
    const m = G.trace, q = suche.trim().toLowerCase();
    const zeilen = G.gespraeche.filter(g => !q || [g.methode, g.von, g.an, g.call_id, String(g.status ?? "")].some(x => (x || "").toLowerCase().includes(q)))
      .map(g => ({ t: g.beginn, html: `<tr class="gespraech ${g.bezug ? "kind" : ""} ${auswahl === g.call_id ? "an" : ""}" data-callid="${esc(g.call_id)}">
        <td>${g.bezug ? "↳ " : ""}${uhrzeit(g.beginn)}</td><td>${esc(g.methode)}</td><td class="mono">${esc(g.von)}</td><td class="mono">${esc(g.an)}</td>
        <td>${g.status == null ? "" : badge(g.status < 300 ? "ok" : g.status < 400 ? "" : "bad", g.status)}</td><td>${esc(g.anzahl)}</td>
        <td class="mono muted" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${g.bezug ? "Abschnitt bei Asterisk" : esc(g.call_id)}</td></tr>` }));
    for (const l of m.luecken) zeilen.push({ t: l[0], html: `<tr class="luecke"><td>${uhrzeit(l[0])}</td><td colspan="6">Lücke bis ${l[1] ? uhrzeit(l[1]) : "jetzt"}:
      Kamailio war nicht erreichbar oder neu gestartet, hier fehlen Nachrichten.</td></tr>` });
    zeilen.sort((a, b) => a.t - b.t);
    return `<h2 style="border-top:1px solid var(--line)">${esc(m.ziel.name)} <span class="muted">${datum(m.start)}</span>
        <span class="count">(${G.gespraeche.length})</span></h2>
      <div class="body"><div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
        <label class="check" style="margin:0;white-space:nowrap"><input type="checkbox" id="trace-options" ${nurOhneOptions ? "checked" : ""}> OPTIONS ausblenden</label>
        <div style="flex:1"><input id="trace-suche" placeholder="Suchen: Nummer, Methode, Call-ID" value="${esc(suche)}"></div>
        <button class="small" data-trace-schliessen>Schließen</button></div></div>
      ${zeilen.length ? `<table><thead><tr><th>Zeit</th><th>Methode</th><th>Von</th><th>An</th><th>Status</th><th>Nachr.</th><th>Call-ID</th></tr></thead>
        <tbody>${zeilen.map(z => z.html).join("")}</tbody></table>` : `<div class="body"><div class="empty">Keine Gespräche${q ? " für diese Suche" : ""}.</div></div>`}
      <div id="trace-leiter"></div>`;
  }

  function render() {
    if (!S || !S.ok) { box.innerHTML = `<h2>SIP-Trace</h2><div class="body"><div class="msg bad" style="display:block">${esc((S && S.error) || "Fehler")}</div></div>`; return; }
    const fokus = document.activeElement && document.activeElement.id === "trace-suche";
    box.innerHTML = `<h2>SIP-Trace</h2>${kopf()}<h2 style="border-top:1px solid var(--line)">Traces <span class="count">(${S.traces.length})</span></h2>${liste()}${gespraeche()}`;
    tlsHinweis();
    if (fokus) { const e = $("#trace-suche"); e.focus(); e.setSelectionRange(e.value.length, e.value.length); }
    if (auswahl) zeigeGespraech(auswahl, false);
  }

  function tlsHinweis() {
    const sel = box.querySelector("#f-trace select[name=ziel]"), h = $("#trace-tls");
    if (sel && h) h.hidden = !(sel.selectedOptions[0] && sel.selectedOptions[0].dataset.tls === "1");
  }

  // ---------- Ablaufdiagramm ----------
  let N = null, NId = null, gewaehlt = -1;
  async function zeigeGespraech(callid, neu = true) {
    const ziel = $("#trace-leiter");
    if (!ziel) return;
    if (neu || NId !== offenId + "|" + callid) {
      const j = await api(`/api/sip-trace/${encodeURIComponent(offenId)}/gespraech?callid=${encodeURIComponent(callid)}`);
      if (!j.ok) { ziel.textContent = j.error || "Fehler"; return; }
      N = j.nachrichten; NId = offenId + "|" + callid; gewaehlt = -1;
    }
    leiter($("#trace-leiter"));
  }

  // Spalte im Diagramm: bekannte Adressen mit Namen; Kamailio nur an seinen Ports (Geräte der Testanlage und
  // telrise haben dieselbe IP), sonst die Adresse selbst
  function teilnehmer(adresse) {
    const namen = S.namen || {};
    if (namen[adresse]) return namen[adresse];
    const ip = adresse.replace(/:[0-9]+$/, "").replace(/^\[|\]$/g, "");
    const port = Number((adresse.match(/:([0-9]+)$/) || [])[1]);
    if (namen[ip] === "Kamailio" && S.kamailio_ports && !S.kamailio_ports.includes(port)) return adresse;
    return namen[ip] || adresse;
  }

  const kuerzen = (t, n) => t.length > n ? t.slice(0, n - 1) + "…" : t;

  function leiter(ziel) {
    const NS = "http://www.w3.org/2000/svg";
    const spalten = [];
    for (const n of N) for (const a of [n.quelle, n.ziel]) { const t = teilnehmer(a); if (!spalten.includes(t)) spalten.push(t); }
    const B = 230, links = 90, oben = 40, H = 26, breite = links + B * Math.max(1, spalten.length) + 20, hoehe = oben + H * N.length + 20;
    const x = (t) => links + B * spalten.indexOf(t) + B / 2;
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("width", breite); svg.setAttribute("height", hoehe);
    const el = (name, attrs, text) => {
      const e = document.createElementNS(NS, name);
      for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
      if (text != null) e.textContent = text;
      return e;
    };
    for (const t of spalten) {
      svg.appendChild(el("text", { x: x(t), y: 20, "text-anchor": "middle", class: "kopf" }, t));
      svg.appendChild(el("line", { x1: x(t), y1: 28, x2: x(t), y2: hoehe - 10, stroke: "#bbb", "stroke-dasharray": "4 4" }));
    }
    const t0 = N.length ? N[0].zeit : 0;
    N.forEach((n, i) => {
      const y = oben + H * i + 14, a = x(teilnehmer(n.quelle)), b = x(teilnehmer(n.ziel)), r = b >= a ? 1 : -1;
      const g = el("g", { class: "pfeil" + (i === gewaehlt ? " an" : ""), "data-i": i });
      g.appendChild(el("rect", { x: 0, y: y - 16, width: breite, height: H, fill: "transparent" }));
      g.appendChild(el("text", { x: 4, y: y + 4, fill: "#888" }, `+${(n.zeit - t0).toFixed(3)}`));
      if (a === b) {
        g.appendChild(el("path", { d: `M${a} ${y - 6} h40 v12 h-40`, fill: "none", stroke: "#555" }));
        g.appendChild(el("text", { x: a + 46, y: y + 4 }, kuerzen(n.erste, 40)));
      } else {
        g.appendChild(el("line", { x1: a, y1: y, x2: b - 6 * r, y2: y, stroke: "#555" }));
        g.appendChild(el("path", { d: `M${b} ${y} l${-8 * r} -4 v8 z`, fill: "#555" }));
        const kurz = n.erste.startsWith("SIP/2.0 ") ? n.erste.slice(8) : n.erste.split(" ")[0];
        // Text passt zwischen die Linien (etwa 7 px je Zeichen), Rest steht beim Anklicken darunter
        const platz = Math.max(8, Math.floor((Math.abs(b - a) - 20) / 7) - n.transport.length - 3);
        g.appendChild(el("text", { x: (a + b) / 2, y: y - 4, "text-anchor": "middle" }, `${kuerzen(kurz, platz)} (${n.transport})`));
        const port = (adr) => (adr.match(/:([0-9]+)$/) || [])[1] || "";
        g.appendChild(el("text", { x: a + 4 * r, y: y + 12, "text-anchor": r > 0 ? "start" : "end", fill: "#888", "font-size": 10 }, ":" + port(n.quelle)));
        g.appendChild(el("text", { x: b - 10 * r, y: y + 12, "text-anchor": r > 0 ? "end" : "start", fill: "#888", "font-size": 10 }, ":" + port(n.ziel)));
      }
      svg.appendChild(g);
    });
    svg.addEventListener("click", (e) => {
      const g = e.target.closest("g.pfeil");
      if (!g) return;
      gewaehlt = Number(g.dataset.i);
      leiter(ziel);
    });
    const huelle = document.createElement("div");
    huelle.className = "leiter";
    huelle.appendChild(svg);
    ziel.replaceChildren(huelle);
    if (gewaehlt >= 0) {
      const n = N[gewaehlt], pre = document.createElement("pre");
      pre.className = "sip";
      pre.textContent = `${new Date(n.zeit * 1000).toLocaleTimeString("de-DE")}.${String(Math.round((n.zeit % 1) * 1000)).padStart(3, "0")}  ${n.quelle} → ${n.ziel} (${n.transport})\n\n${n.text}`;
      ziel.appendChild(pre);
    }
  }

  // ---------- Ereignisse ----------
  box.addEventListener("change", async (e) => {
    if (e.target.name === "ziel") { waehle = e.target.value; tlsHinweis(); }
    if (e.target.id === "trace-options") { nurOhneOptions = e.target.checked; await ladeGespraeche(); render(); }
  });
  box.addEventListener("input", (e) => { if (e.target.id === "trace-suche") { suche = e.target.value; render(); } });

  box.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, [art, ...rest] = f.elements.ziel.value.split(":");
    if (!art) return;
    const btn = f.querySelector("button[type=submit]");
    btn.disabled = true;
    const j = await api("/api/sip-trace", { method: "POST", body: JSON.stringify({ art, id: rest.join(":"), minuten: Number(f.elements.minuten.value) }) });
    btn.disabled = false;
    if (!j.ok) { showMsg($("#m-trace"), false, j.error || "Fehler"); return; }
    offenId = j.trace.id; auswahl = null; suche = "";
    await load();
  });

  box.addEventListener("click", async (e) => {
    const d = e.target.dataset || {}, zeile = e.target.closest("tr.gespraech");
    if (d.traceStopp) {
      e.target.disabled = true;
      const j = await api(`/api/sip-trace/${encodeURIComponent(d.traceStopp)}/stopp`, { method: "POST", body: "{}" });
      if (!j.ok) alert(j.error || "Fehler");
      await load();
    } else if (d.traceOeffnen) {
      offenId = d.traceOeffnen; auswahl = null; suche = "";
      await ladeGespraeche(); render();
    } else if (d.traceWeg) {
      if (!confirm("Trace löschen?")) return;
      const j = await api(`/api/sip-trace/${encodeURIComponent(d.traceWeg)}`, { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      if (offenId === d.traceWeg) { offenId = null; G = null; auswahl = null; }
      await load();
    } else if (d.traceSchliessen !== undefined) {
      offenId = null; G = null; auswahl = null; render();
    } else if (zeile) {
      auswahl = zeile.dataset.callid;
      box.querySelectorAll("tr.gespraech.an").forEach(t => t.classList.remove("an"));
      zeile.classList.add("an");
      await zeigeGespraech(auswahl);
      $("#trace-leiter").scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  });

  // erst laden, wenn der Tab offen ist; solange ein Trace läuft, alle 2 s auffrischen
  style();
  addEventListener("hashchange", () => { if (offen()) load(); });
  document.addEventListener("click", (e) => { if (e.target.closest("button[data-tab='trace']")) setTimeout(() => offen() && load(), 0); });
  setInterval(() => { if (offen() && !document.hidden && S && S.ok && S.aktiv && !box.contains(document.activeElement)) load(); }, 2000);
  if (offen()) load();
})();
