// Tab "Einrichtung": Statusseite mit Einrichtungs-Assistent (setupstatus.py).
// Jede Zeile zeigt den Zustand eines Einrichtungsschritts; wo telrise an der CME schreiben darf, gibt es
// "Einrichten" mit Vorschau der Befehle. Nutzt die Helfer aus index.html ($, esc, badge, api, showMsg).
(() => {
  let card = document.getElementById("setup-card");
  if (!card) {
    card = document.createElement("section");
    card.className = "card";
    card.id = "setup-card";
    document.querySelector("main").appendChild(card);
  }
  const STATE = { ok: ["ok", "ok"], info: ["neutral", "Hinweis"], off: ["neutral", "aus"], manual: ["warn", "von Hand"],
                  warn: ["warn", "prüfen"], bad: ["bad", "fehlt"] };
  const TABS = { voicemail: "Voicemail", recording: "Aufzeichnung", jitsi: "Jitsi", softphone: "Softphone", anlage: "Anlage",
                 module: "Module", einstellungen: "Einstellungen", rand: "Proxy" };
  const ohneCme = typeof META !== "undefined" && META.anlage === "asterisk";
  let rows = [], preview = null, loading = false, ts = 0;   // preview: {id, config}

  function counts() {
    const n = (s) => rows.filter(r => r.state === s).length;
    const bad = n("bad"), warn = n("warn");
    const el = document.getElementById("n-setup");
    if (el) el.textContent = bad ? `(${bad})` : "";
    return bad ? badge("bad", `${bad} fehlt`) + (warn ? " " + badge("warn", `${warn} prüfen`) : "")
               : warn ? badge("warn", `${warn} prüfen`) : rows.length ? badge("ok", "alles eingerichtet") : "";
  }

  function render() {
    let area = "";
    card.innerHTML = `
      <h2>Einrichtung <span class="count">${counts()}</span>
        <span class="right"><span class="muted" style="font-weight:400;font-size:12px">${ts ? "Stand " + new Date(ts * 1000).toLocaleTimeString("de-DE") : ""}</span>
          <button class="small" data-act="reload" ${loading ? "disabled" : ""}>Neu prüfen</button>
          <button class="small" data-act="dns" ${loading ? "disabled" : ""}>Mit DNS prüfen</button></span></h2>
      <div class="body hint" style="padding-top:0">${ohneCme
        ? "Zeigt, ob die Anlage vollständig eingerichtet ist: Zertifikat, Leitungen, Notruf, Push und Server. „Öffnen“ führt zum Schritt, der noch fehlt."
        : "Prüft die Schritte für eine neue Umgebung. „Einrichten“ zeigt zuerst die Befehle für die CME; übernommen wird erst auf Knopfdruck, gespeichert wie sonst über „Konfiguration speichern“."}</div>
      <table><thead><tr><th>Bereich</th><th>Schritt</th><th>Zustand</th><th>Details</th><th></th></tr></thead><tbody>
        ${rows.map(r => {
          const [cls, txt] = STATE[r.state] || ["neutral", r.state];
          const head = r.area !== area ? esc(r.area) : "";
          area = r.area;
          const act = r.link ? `<button class="small primary" data-link="${esc(r.link)}">Öffnen</button>` : r.fix ? `<button class="small primary" data-fix="${esc(r.id)}">Einrichten</button>`
                    : r.tab ? `<button class="small" data-tab-go="${esc(r.tab)}">Tab ${esc(TABS[r.tab] || r.tab)}</button>` : "";
          const pv = preview?.id === r.id ? `<tr><td></td><td colspan="4">
              <div class="muted" style="margin:4px 0">${esc(preview.target || "Befehle für die CME")}:</div>
              <pre class="mono" style="font-size:12px;margin:0 0 8px;white-space:pre">${esc(preview.config.join("\n"))}</pre>
              <div class="actions"><button class="primary small" data-apply="${esc(r.id)}">Am Router übernehmen</button>
                <button class="small" data-act="close">Abbrechen</button></div>
              <div class="msg" id="m-setup"></div></td></tr>` : "";
          return `<tr><td>${head}</td><td>${esc(r.title)}</td><td>${badge(cls, txt)}</td>
            <td style="font-size:13px">${esc(r.detail || "")}${r.hint ? `<div class="hint mono" style="font-size:11px">${esc(r.hint)}</div>` : ""}</td>
            <td>${act}</td></tr>${pv}`;
        }).join("") || `<tr><td colspan="5" class="empty">${loading ? "Wird geprüft …" : "Keine Daten."}</td></tr>`}
      </tbody></table>`;
  }

  async function load(dns = false) {
    loading = true;
    render();
    const j = await api("/api/setup" + (dns ? "?dns=1" : ""));
    loading = false;
    if (j.ok) { rows = j.rows; ts = j.ts; }
    else rows = [{ id: "err", area: "telrise", title: "Statusseite", state: "bad", detail: j.error }];
    render();
  }

  card.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.act === "reload") return load(false);
    if (b.dataset.act === "dns") return load(true);
    if (b.dataset.act === "close") { preview = null; return render(); }
    if (b.dataset.link) { demoHinweis("Den Assistenten gibt es in der Demo nicht."); return; }
    if (b.dataset.tabGo) { location.hash = b.dataset.tabGo; return; }
    if (b.dataset.fix) {
      const j = await api(`/api/setup/fix/${encodeURIComponent(b.dataset.fix)}`, { method: "POST", body: "{}" });
      if (!j.ok) { alert(j.error); return; }
      preview = { id: b.dataset.fix, config: j.config, target: j.target };
      return render();
    }
    if (b.dataset.apply) {
      b.disabled = true;
      const j = await api(`/api/setup/fix/${encodeURIComponent(b.dataset.apply)}`,
                          { method: "POST", body: JSON.stringify({ apply: true }) });
      if (!j.ok) { showMsg(document.getElementById("m-setup"), false, j.error || "Fehler"); b.disabled = false; return; }
      preview = null;
      if (j.output && b.dataset.apply === "dns") alert(j.output);
      if (typeof window.load === "function") window.load(true);   // Speichern-Knopf zeigt "ungespeichert"
      await load(false);
    }
  });

  load(false);
})();
