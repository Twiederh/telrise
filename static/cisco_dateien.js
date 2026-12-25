// Tab „Cisco-Telefone“ ohne CME: Telefon-Konfiguration, Sprache der Telefone, Telefon-Firmware, Hintergrundbilder und
// Klingeltöne wie in der alten Oberfläche mit CME. Server: cisco_medien.py; Helfer $, esc, badge, api, showMsg aus anlage.js.
(() => {
  if (!document.getElementById("cisco-fw-card")) return;
  let K = null, S = null, F = null, M = null, offen = null, geladen = false, laeuft = false;
  let hits = [], cur = -1, felder = null, ansicht = "felder";
  const EDSTYLE = "font:12px/1.45 ui-monospace,Menlo,Consolas,monospace;padding:8px;border:1px solid var(--line);border-radius:7px;" +
                  "white-space:pre;overflow-wrap:normal;tab-size:8;margin:0;";
  const groesse = (b) => b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`;
  const fehlerZeile = (n, t) => `<tr><td colspan="${n}" class="empty bad-text">${esc(t || "Fehler beim Laden")}</td></tr>`;

  // Hochladen per multipart mit Fortschritt (api() schickt JSON)
  function hochladen(url, daten, msg) {
    return new Promise((fertig) => {
      const x = new XMLHttpRequest();
      x.open("POST", url);
      x.setRequestHeader("X-Telrise-Request", "1");
      x.upload.onprogress = (e) => { if (e.lengthComputable && msg) showMsg(msg, true, `Wird hochgeladen … ${Math.round(e.loaded * 100 / e.total)} %`); };
      x.onload = () => {
        if (x.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname); return; }
        let j; try { j = JSON.parse(x.responseText); } catch { j = { ok: false, error: x.status === 413 ? "Datei zu groß." : `HTTP ${x.status}` }; }
        if (x.status >= 400 && j.ok === undefined) j.ok = false;
        fertig(j);
      };
      x.onerror = () => fertig({ ok: false, error: "telrise ist nicht erreichbar." });
      x.send(daten);
    });
  }

  // ---------------- Kennwort der Verwaltereinstellungen ----------------
  function renderVerwalter(wert) {
    $("#cisco-verwalter-card").innerHTML = `<h2>Kennwort für die Verwaltereinstellungen</h2><div class="body">
      <form id="f-cverwalter" class="geraet"><div class="row">
        <div><label>Kennwort (4 bis 15 Buchstaben oder Ziffern)</label><input name="kennwort" type="password" autocapitalize="none" pattern="[A-Za-z0-9]{4,15}" maxlength="15"
          autocomplete="off" value="${esc(wert)}" title="4 bis 15 Buchstaben (ohne Umlaute) oder Ziffern"></div>
        <div><label><input type="checkbox" name="neustart" checked> Telefone jetzt neu starten</label></div></div>
        <div class="hint">Gilt für alle Cisco-Telefone mit Menü und wird am Telefon vor den Verwaltereinstellungen abgefragt. Erlaubt sind Buchstaben ohne Umlaute und Ziffern.
          Kleinbuchstaben sind mit der Wähltastatur am schnellsten eingegeben; Groß- und Kleinschreibung zählt. Leer: kein Kennwort. Wirksam nach dem Neustart eines Telefons; ein Neustart bricht
          ein laufendes Gespräch ab. Eine Abweichung in der Telefon-Konfiguration geht vor.</div>
        <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div></form></div>`;
  }
  $("#cisco-verwalter-card").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, knopf = f.querySelector("button[type=submit]");
    knopf.disabled = true;
    const r = await api("/api/cisco/verwalterkennwort", { method: "PUT", body: JSON.stringify({ kennwort: f.kennwort.value, neustart: f.neustart.checked }) });
    knopf.disabled = false;
    showMsg(f.querySelector(".msg"), r.ok, r.ok ? `Gespeichert für ${r.telefone} Telefon(e).` : r.error || "Fehler");
  });

  // ---------------- Telefon-Konfiguration ----------------
  function renderKonfig() {
    const k = $("#cisco-konfig-card");
    const liste = K ? K.dateien : [];
    const ed = $("#ckonfig-editor");
    const edOffen = ed && !ed.hidden ? ed : null;
    k.innerHTML = `<h2>Telefon-Konfiguration <span class="count">${liste.length ? `(${liste.length})` : ""}</span></h2>
      <div class="body"><div class="hint">Die Telefondateien (SEP&lt;MAC&gt;.cnf.xml, ATA…) erzeugt telrise aus den Geräten und ihren Telefonvorlagen. Was mehrere Telefone betrifft, gehört in die Telefonvorlage. Was du hier änderst,
        gilt nur für dieses eine Telefon:
        Die Seite merkt es sich als Abweichung (Wert setzen, Element entfernen, Attribut ändern) und schreibt es bei jedem Erzeugen
        wieder hinein. „Felder“ zeigt die Optionen als Text- und Auswahlfelder, „XML“ die ganze Datei. Das Telefon übernimmt eine geänderte Datei erst nach einem Neustart.</div></div>
      <table><thead><tr><th>Datei</th><th>Telefon</th><th>Abweichungen</th><th></th></tr></thead><tbody>
      ${!K ? `<tr><td colspan="4" class="empty">Lädt …</td></tr>` : K.ok === false ? fehlerZeile(4, K.error) :
        liste.map(f => `<tr><td class="mono" style="font-size:12px">${esc(f.datei)}</td>
          <td>${esc(f.geraet)} <span class="muted mono">${esc(f.nummern.join(", "))} · ${esc(f.typ === "ata" ? "ATA" : f.typ)}</span>${f.template ? `<br><span class="muted">Telefonvorlage ${esc(f.template)}</span>` : ""}</td>
          <td style="font-size:13px">${f.regeln.length ? f.regeln.slice(0, 6).map(CISCO_FELDER.regelHtml(f.typ)).join("<br>") + (f.regeln.length > 6 ? `<br><span class="muted">… und ${f.regeln.length - 6} weitere</span>` : "")
            : '<span class="muted">keine</span>'}</td>
          <td><div class="actions"><button class="small" data-ck-edit="${esc(f.datei)}">Bearbeiten</button>
            ${f.regeln.length ? `<button class="small danger" data-ck-reset="${esc(f.datei)}">Abweichungen entfernen</button>` : ""}</div></td></tr>`).join("")
        || `<tr><td colspan="4" class="empty">Noch kein Cisco-Telefon.</td></tr>`}</tbody></table>
      <div class="body" id="ckonfig-editor" style="border-top:1px solid var(--line)" hidden></div>`;
    if (edOffen) k.replaceChild(edOffen, $("#ckonfig-editor"));
  }

  async function bearbeiten(datei) {
    const ed = $("#ckonfig-editor");
    ed.hidden = false;
    ed.innerHTML = `<div class="empty">Lädt ${esc(datei)} …</div>`;
    const j = await api(`/api/cisco/konfig/${encodeURIComponent(datei)}`);
    if (!j.ok) { ed.innerHTML = `<div class="msg bad" style="display:block">${esc(j.error || "Fehler")}</div>`; return; }
    offen = j;
    ed.innerHTML = `
      <form id="f-ckonfig">
        <label style="font-weight:600;color:var(--text);font-size:13px;margin-bottom:8px">${esc(datei)}
          <span class="muted" style="font-weight:400">${esc(j.geraet)}</span></label>
        <div class="actions" style="margin-bottom:8px"><button type="button" class="small" data-ck-ansicht="felder">Felder</button>
          <button type="button" class="small" data-ck-ansicht="xml">XML</button></div>
        <div id="ck-felder" class="cf-box"></div>
        <div id="ck-xml">
        <div style="display:flex;gap:6px;align-items:center;margin-bottom:6px">
          <input type="search" id="ck-q" placeholder="Suchen … (Enter: nächster, Umschalt+Enter: vorheriger)" autocomplete="off" style="flex:1;max-width:420px">
          <button type="button" class="small" id="ck-prev" title="Vorheriger Treffer">▲</button>
          <button type="button" class="small" id="ck-next" title="Nächster Treffer">▼</button>
          <span class="muted mono" id="ck-hits" style="font-size:12px;min-width:70px"></span>
        </div>
        <div style="position:relative">
          <div id="ck-hl" aria-hidden="true" style="position:absolute;inset:0;overflow:hidden;pointer-events:none;box-sizing:border-box;${EDSTYLE}color:transparent;
            background:var(--bg2, transparent)"></div>
          <textarea name="text" spellcheck="false" rows="28" style="position:relative;display:block;width:100%;box-sizing:border-box;${EDSTYLE}
            background:transparent;color:inherit;resize:vertical">${esc(j.text)}</textarea>
        </div>
        </div>
        <label class="check"><input type="checkbox" name="neustart" checked> Telefon ${esc(j.geraet)} danach neu starten</label>
        <div class="actions"><button class="primary" type="submit">Speichern</button>
          <button type="button" id="ck-orig">Erzeugte Fassung einsetzen</button>
          <button type="button" id="ck-close">Schließen</button></div>
        <div class="msg" id="m-ckonfig"></div>
      </form>`;
    hits = []; cur = -1;
    const ta = $("#f-ckonfig").text;
    ta.addEventListener("scroll", syncScroll);
    ta.addEventListener("input", () => suchen(false));
    new ResizeObserver(syncSize).observe(ta);
    syncSize();
    $("#ck-q").addEventListener("input", () => suchen(true));
    $("#ck-q").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); schritt(ev.shiftKey ? -1 : 1); }
      else if (ev.key === "Escape" && hits.length) {
        ev.preventDefault();
        const h = hits[cur];
        ta.focus(); ta.setSelectionRange(h, h + $("#ck-q").value.length); zeigen(h);
      }
    });
    ta.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "f") {
        ev.preventDefault();
        const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
        const q = $("#ck-q");
        if (sel && !sel.includes("\n")) { q.value = sel; suchen(true); }
        q.focus(); q.select();
      }
    });
    malen();
    const typ = ((K && K.dateien || []).find(f => f.datei === datei) || {}).typ || "";
    felder = CISCO_FELDER.anzeigen({ box: $("#ck-felder"), ta, original: j.original, typ, geaendert: () => { suchen(false); showMsg($("#m-ckonfig"), true, "Noch nicht gespeichert."); } });
    ansichtSetzen(ansicht);
    ed.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function ansichtSetzen(a) {
    ansicht = a;
    $("#ck-felder").hidden = a !== "felder"; $("#ck-xml").hidden = a !== "xml";
    document.querySelectorAll("[data-ck-ansicht]").forEach(b => { b.classList.toggle("primary", b.dataset.ckAnsicht === a); b.setAttribute("aria-pressed", b.dataset.ckAnsicht === a); });
    if (a === "felder") felder.malen(); else { syncSize(); malen(); }
  }

  // Suche: Treffer werden in einer Ebene hinter dem (durchsichtigen) Textfeld markiert
  function suchen(springen) {
    const ta = $("#f-ckonfig")?.text; if (!ta) return;
    const q = $("#ck-q").value.toLowerCase(), t = ta.value.toLowerCase(), alt = hits[cur];
    hits = [];
    if (q) for (let i = t.indexOf(q); i >= 0; i = t.indexOf(q, i + q.length)) hits.push(i);
    if (!hits.length) cur = -1;
    else if (springen) { const ab = ta.selectionStart || 0; cur = hits.findIndex(h => h >= ab); if (cur < 0) cur = 0; }
    else { cur = Math.max(0, hits.findIndex(h => h >= (alt ?? 0))); }
    malen();
    if (springen && cur >= 0) zeigen(hits[cur]);
  }
  function schritt(d) {
    if (!hits.length) { suchen(true); return; }
    cur = (cur + d + hits.length) % hits.length;
    malen(); zeigen(hits[cur]);
  }
  function malen() {
    const ta = $("#f-ckonfig")?.text, hl = $("#ck-hl"); if (!ta || !hl) return;
    const q = $("#ck-q").value, v = ta.value;
    let html = "", pos = 0;
    hits.forEach((h, i) => {
      html += esc(v.slice(pos, h)) +
        `<mark style="color:transparent;border-radius:2px;background:${i === cur ? "rgba(255,140,0,.75)" : "rgba(255,215,0,.45)"}">${esc(v.slice(h, h + q.length))}</mark>`;
      pos = h + q.length;
    });
    hl.innerHTML = html + esc(v.slice(pos)) + "\n ";
    $("#ck-hits").textContent = q ? (hits.length ? `${cur + 1} / ${hits.length}` : "kein Treffer") : "";
    $("#ck-hits").classList.toggle("bad-text", !!q && !hits.length);
    syncScroll();
  }
  function syncScroll() {
    const ta = $("#f-ckonfig")?.text, hl = $("#ck-hl"); if (!ta || !hl) return;
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
  }
  function syncSize() {
    const ta = $("#f-ckonfig")?.text, hl = $("#ck-hl"); if (!ta || !hl) return;
    hl.style.height = ta.offsetHeight + "px";
    hl.style.width = ta.offsetWidth + "px";
    hl.style.borderRightWidth = (ta.offsetWidth - ta.clientWidth - 1) + "px";
    hl.style.borderBottomWidth = (ta.offsetHeight - ta.clientHeight - 1) + "px";
    syncScroll();
  }
  const _cw = {};
  function zeichenBreite(font) {
    if (!_cw[font]) { const c = document.createElement("canvas").getContext("2d"); c.font = font; _cw[font] = c.measureText("0000000000").width / 10; }
    return _cw[font];
  }
  function zeigen(idx) {
    const ta = $("#f-ckonfig").text, v = ta.value;
    const zeile = v.slice(0, idx).split("\n").length - 1, spalte = idx - (v.lastIndexOf("\n", idx - 1) + 1);
    const cs = getComputedStyle(ta), lh = parseFloat(cs.lineHeight) || 17, x = spalte * zeichenBreite(cs.font);
    ta.scrollTop = Math.max(0, zeile * lh - ta.clientHeight / 3);
    ta.scrollLeft = x < ta.clientWidth - 60 ? 0 : x - ta.clientWidth / 3;
    syncScroll();
  }

  // ---------------- Sprache der Telefone ----------------
  // Länder im Paket combined_network -> Kürzel; den Namen in der Sprache der Seite kennt der Browser
  const LAND = Object.fromEntries(`algeria DZ argentina AR australia AU austria AT bahrain BH belgium BE brazil BR bulgaria BG canada CA chile CL
    china CN colombia CO croatia HR cyprus CY czech_republic CZ denmark DK egypt EG estonia EE finland FI france FR germany DE ghana GH greece GR
    hong_kong HK hungary HU iceland IS india IN indonesia ID iraq IQ ireland IE israel IL italy IT japan JP jordan JO kenya KE korea_republic KR
    kuwait KW latvia LV lebanon LB lithuania LT luxembourg LU malaysia MY mauritania MR mexico MX morocco MA nepal NP netherlands NL new_zealand NZ
    nigeria NG norway NO oman OM pakistan PK panama PA peru PE philippines PH poland PL portugal PT qatar QA republic_of_montenegro ME
    republic_of_serbia RS romania RO russian_federation RU saudi_arabia SA singapore SG slovakia SK slovenia SI south_africa ZA spain ES sudan SD
    sweden SE switzerland CH taiwan TW thailand TH tunisia TN turkey TR turkiye TR ukraine UA united_arab_emirates AE united_kingdom GB
    venezuela VE vietnam VN yemen YE zimbabwe ZW`.trim().split(/\s+/).reduce((a, x, i, l) => (i % 2 ? a : [...a, [x, l[i + 1]]]), []));
  function landName(l) {
    try { if (LAND[l]) return new Intl.DisplayNames([document.documentElement.lang || "de"], { type: "region" }).of(LAND[l]); } catch (e) { /* älterer Browser */ }
    return l.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
  }

  function renderSprache() {
    const k = $("#cisco-sprache-card");
    if (!S) { k.innerHTML = `<h2>Sprache der Telefone</h2><div class="body muted">Lädt …</div>`; return; }
    if (S.ok === false) { k.innerHTML = `<h2>Sprache der Telefone</h2><div class="body bad-text">${esc(S.error || "Fehler")}</div>`; return; }
    const paket = S.auswahl.filter(a => a.installiert);
    k.innerHTML = `<h2>Sprache der Telefone</h2>
      <div class="body"><div class="hint">Menüs und Texte der Telefone. Die Sprache kommt aus einem Sprachpaket von Cisco, am besten dem für den CUCM
        (<span class="mono">po-locale-de_DE-….cop.sha512</span> oder <span class="mono">cm-locale-…</span>). Das für CME (<span class="mono">CME-locale-de_DE-German_Germany-….tar</span>) geht auch, nur nehmen die 79xx neuere davon nicht an; telrise legt die Dateien im Ordner
        <span class="mono">SIP_&lt;Sprache&gt;</span> ab und trägt die Sprache in alle Telefondateien ein. Englisch ist in den Telefonen eingebaut.
        Töne (Freizeichen, Besetzt) sind ab Werk deutsch; andere Länder bringt das Paket <span class="mono">cm-locale-combined_network-….cop.sha512</span> mit, hochladen im selben Feld.</div>
        <form id="f-csprache" class="geraet"><div class="row">
          <div><label>Sprache</label><select name="sprache">${S.auswahl.map(a => `<option value="${esc(a.code)}" ${a.code === S.sprache ? "selected" : ""}>${esc(a.code)} ${esc(a.name.replace(/_/g, " "))}${a.eingebaut ? " (eingebaut)" : a.installiert ? "" : " (Paket fehlt)"}</option>`).join("")}</select></div>
          <div><label>Töne</label><select name="toene"><option value="">Deutschland (eingebaut)</option>${S.toene.laender.map(l => [l, landName(l)]).sort((a, b) => a[1].localeCompare(b[1]))
            .map(([l, n]) => `<option value="${esc(l)}" ${l === S.toene.land ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
            ${S.toene.paket ? `<div class="hint mono" style="font-size:12px">${esc(S.toene.paket)}</div>` : ""}</div>
          <div><label>&nbsp;</label><label class="check"><input type="checkbox" name="neustart"> Alle Cisco-Telefone neu starten</label></div></div>
          <div class="actions"><button class="primary" type="submit">Übernehmen</button></div><div class="msg"></div></form></div>
      <table><thead><tr><th>Sprache</th><th>Ordner</th><th>Paket</th><th>Dateien</th><th></th></tr></thead><tbody>
      ${paket.map(a => `<tr><td class="mono">${esc(a.code)}</td><td class="mono">SIP_${esc(a.name)}</td><td class="mono" style="font-size:12px">${esc(a.paket || "")}</td>
        <td>${esc(a.dateien ?? "")}</td><td>${a.code === S.sprache ? badge("ok", "eingestellt") : `<button class="small danger" data-cs-weg="${esc(a.code)}">Löschen</button>`}</td></tr>`).join("")
        || `<tr><td colspan="5" class="empty">Noch kein Sprachpaket hochgeladen.</td></tr>`}</tbody></table>
      <div class="body" style="border-top:1px solid var(--line)">
        <form id="f-csprache-hoch" class="geraet"><input type="file" name="file" required>
          <label class="check"><input type="checkbox" name="setzen" checked> gleich einstellen</label>
          <label class="check"><input type="checkbox" name="neustart"> Telefone neu starten</label>
          <button class="primary" type="submit">Sprachpaket hochladen</button><div class="msg"></div></form></div>`;
  }

  // ---------------- Telefon-Firmware ----------------
  function renderFirmware() {
    const k = $("#cisco-fw-card");
    if (!F) { k.innerHTML = `<h2>Telefon-Firmware</h2><div class="body muted">Lädt …</div>`; return; }
    if (F.ok === false) { k.innerHTML = `<h2>Telefon-Firmware</h2><div class="body bad-text">${esc(F.error || "Fehler")}</div>`; return; }
    const name = (t) => F.namen[t] || t;
    // Dateiauswahl ohne accept: macOS graut sonst Pakete aus, geprüft wird auf dem Server
    k.innerHTML = `<h2>Telefon-Firmware <span class="count">(${F.firmware.length})</span></h2>
      <div class="body"><div class="hint">Je Telefontyp eine Firmware. Ein Telefon lädt sie beim nächsten Neustart; ohne zugewiesene Firmware
        behält es seine eigene. Hochladen als ZIP, TAR oder COP (<span class="mono">.cop.sgn</span>) von Cisco oder als einzelne Dateien (<span class="mono">.loads</span> und die darin genannten).
        ${F.frei != null ? `Frei im Ablageordner: ${esc(groesse(F.frei))}.` : ""}</div></div>
      <table><thead><tr><th>Telefontyp</th><th>Telefone</th><th>Zugewiesene Firmware</th><th>Neue Firmware</th><th></th></tr></thead><tbody>
      ${F.typen.map(t => `<tr><td>${esc(name(t.typ))}</td><td>${t.geraete.length ? t.geraete.map(esc).join(", ") : '<span class="muted">keine</span>'}</td>
        <td class="mono" style="font-size:12px">${t.load ? esc(t.load) + (t.load_ok ? "" : " " + badge("bad", "Datei fehlt")) : '<span class="muted">keine (Telefon behält seine)</span>'}</td>
        <td><select data-cf-wahl="${esc(t.typ)}"><option value="">– keine –</option>${t.auswahl.map(l => `<option ${l === t.load ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
          <label class="check" style="margin:4px 0 0"><input type="checkbox" data-cf-neu="${esc(t.typ)}" checked> Telefone neu starten</label></td>
        <td><button class="small primary" data-cf-zuweisen="${esc(t.typ)}">Zuweisen</button></td></tr>`).join("")
        || `<tr><td colspan="5" class="empty">Noch kein Cisco-Telefon.</td></tr>`}</tbody></table>
      <div class="body" style="border-top:1px solid var(--line)"><h3>Vorhanden</h3></div>
      <table><thead><tr><th>Firmware</th><th>Für</th><th>Ablage</th><th>Zugewiesen</th><th></th></tr></thead><tbody>
      ${F.firmware.map(f => `<tr><td class="mono" style="font-size:12px">${esc(f.load)}</td>
        <td>${f.fuer.length ? f.fuer.map(esc).join(", ") : '<span class="muted">unbekannt</span>'}</td>
        <td>${esc(f.dateien)} Dateien, ${esc(groesse(f.groesse))}</td>
        <td>${f.zugewiesen.length || f.templates.length ? [...f.zugewiesen.map(name), ...f.templates.map(t => `Telefonvorlage ${t}`)].map(esc).join(", ") : '<span class="muted">–</span>'}</td>
        <td>${f.zugewiesen.length || f.templates.length ? "" : `<button class="small danger" data-cf-weg="${esc(f.load)}">Löschen</button>`}</td></tr>`).join("")
        || `<tr><td colspan="5" class="empty">Noch keine Firmware hochgeladen.</td></tr>`}</tbody></table>
      <div class="body" style="border-top:1px solid var(--line)"><h3>Headsets</h3><div class="hint">Für Cisco-Headsets an den 88xx.
        Das Telefon holt die Dateien nach einem Neustart und bietet dann an, das Headset zu aktualisieren. Hochladen wie die Telefon-Firmware, z. B.
        <span class="mono">cmterm-headset….cop.sha512</span> oder das ZIP; ein neues Paket ersetzt das alte.</div></div>
      <table><thead><tr><th>Headset</th><th>Version</th><th>Datei</th><th></th></tr></thead><tbody>
      ${F.headsets.map(h => `<tr><td>${esc(h.name)}</td><td class="mono" style="font-size:12px">${esc(h.version)}</td>
        <td class="mono" style="font-size:12px">${esc(h.datei)}</td><td>${h.groesse == null ? badge("bad", "Datei fehlt") : esc(groesse(h.groesse))}</td></tr>`).join("")
        || `<tr><td colspan="4" class="empty">Noch keine Headset-Firmware hochgeladen.</td></tr>`}</tbody></table>
      ${F.headsets.length ? `<div class="body"><button class="small danger" data-chs-weg="1">Headset-Firmware löschen</button></div>` : ""}
      <div class="body" style="border-top:1px solid var(--line)">
        <form id="f-cfw-hoch" class="geraet"><input type="file" name="datei" required multiple>
          <button class="primary" type="submit">Hochladen</button>
          <span class="hint" style="margin:0">ZIP, TAR, COP oder einzelne Dateien, entpackt höchstens 300 MB. Ein Typ ohne Firmware bekommt die neue gleich zugewiesen.</span>
          <div class="msg"></div></form></div>`;
  }

  // ---------------- Hintergrundbilder und Klingeltöne ----------------
  function renderMedien() {
    const h = $("#cisco-hg-card"), r = $("#cisco-kt-card");
    if (!M || M.ok === false) {
      const t = M ? `<div class="body bad-text">${esc(M.error || "Fehler")}</div>` : `<div class="body muted">Lädt …</div>`;
      h.innerHTML = `<h2>Hintergrundbilder</h2>${t}`; r.innerHTML = `<h2>Klingeltöne</h2>${t}`; return;
    }
    const bild = (n) => `/api/cisco/medien/bild/${encodeURIComponent(n)}`;
    h.innerHTML = `<h2>Hintergrundbilder <span class="count">(${M.hintergruende.length})</span></h2>
      <div class="walls">${M.hintergruende.map(w => `<div class="wall"><div class="img">${w.da ? `<img src="${bild(w.thumb)}" alt="" loading="lazy">` : "fehlt"}</div>
        <div class="cap"><span title="${esc(w.datei)}${w.von ? ` von ${esc(w.von)}` : ""}">${esc(w.name)}</span>
          <a class="small" href="${bild(w.datei)}" target="_blank" title="Groß ansehen">↗</a>
          <button class="small danger" data-ch-weg="${esc(w.datei)}" title="Löschen">✕</button></div></div>`).join("")
        || `<div class="muted">Noch keine Hintergrundbilder.</div>`}</div>
      <div class="body" style="border-top:1px solid var(--line)">
        <form id="f-chg" class="geraet"><div class="row">
          <div><label>Bild</label><input type="file" name="file" required accept="image/*"></div>
          <div><label>Name</label><input name="name" maxlength="40" placeholder="aus dem Dateinamen"></div></div>
          <div class="hint">Das Bild wird mittig auf 800×480 zugeschnitten, dazu entsteht ein Vorschaubild in 139×109.
            Am Telefon unter Einstellungen → Hintergrundbild auswählen (8845/8865 und 88xx mit Farbdisplay).</div>
          <div class="actions"><button class="primary" type="submit">Hochladen</button></div><div class="msg"></div></form></div>`;
    r.innerHTML = `<h2>Klingeltöne <span class="count">(${M.klingeltoene.length})</span></h2>
      <table><thead><tr><th>Name</th><th>Datei</th><th>Anhören</th><th></th></tr></thead><tbody>
      ${M.klingeltoene.map(t => `<tr><td>${esc(t.name)}${t.von ? ` <span class="muted">von ${esc(t.von)}</span>` : ""}</td><td class="mono" style="font-size:12px">${esc(t.datei)}${t.da ? "" : " " + badge("bad", "fehlt")}</td>
        <td>${t.da && /\.raw$/i.test(t.datei) ? `<button class="small" data-ck-hoeren="${esc(t.datei)}">▶</button>` : ""}</td>
        <td><button class="small danger" data-ck-weg="${esc(t.datei)}">Löschen</button></td></tr>`).join("")
        || `<tr><td colspan="4" class="empty">Noch keine Klingeltöne.</td></tr>`}</tbody></table>
      <div class="body" style="border-top:1px solid var(--line)">
        <form id="f-ckt" class="geraet"><div class="row">
          <div><label>Ton</label><input type="file" name="file" required accept="audio/*,video/*,.raw"></div>
          <div><label>Name am Telefon</label><input name="name" maxlength="40" placeholder="aus dem Dateinamen"></div>
          <div><label>Start ab Sekunde</label><input name="start" type="number" min="0" step="0.1" value="0" style="width:90px"></div></div>
          <div class="hint">Wird auf das Cisco-Format umgerechnet (8 kHz, µ-law, mono) und auf höchstens 2 Sekunden gekürzt;
            das Telefon spielt ihn in Schleife. Am Telefon unter Einstellungen → Klingelton auswählen. Die Softphones bekommen bis zu
            28 Sekunden in besserer Qualität; welchen Ton sie nehmen, wählt jeder Benutzer auf seiner Seite.</div>
          <div class="actions"><button class="primary" type="submit">Hochladen</button></div><div class="msg"></div></form>
        <label class="check" style="margin-top:10px"><input type="checkbox" id="cm-benutzer" ${M.benutzer ? "checked" : ""}> Benutzer dürfen eigene Klingeltöne und Hintergrundbilder hochladen (höchstens 20 je Benutzer, für alle auswählbar)</label></div>`;
    $("#cm-benutzer").addEventListener("change", async (e) => {
      const j = await api("/api/cisco/medien/benutzer", { method: "PUT", body: JSON.stringify({ an: e.target.checked }) });
      if (!j.ok) { e.target.checked = !e.target.checked; alert(j.error || "Fehler"); }
    });
  }

  // ---------------- Laden ----------------
  async function laden(was = ["konfig", "sprache", "fw", "medien"]) {
    if (laeuft) return;
    laeuft = true;
    try {
      const [k, s, f, m] = await Promise.all([
        was.includes("konfig") ? api("/api/cisco/konfig") : null, was.includes("sprache") ? api("/api/cisco/sprache") : null,
        was.includes("fw") ? api("/api/cisco/firmware") : null, was.includes("medien") ? api("/api/cisco/medien") : null]);
      if (k) { K = k; renderKonfig(); }
      if (s) { S = s; renderSprache(); }
      if (f) { F = f; renderFirmware(); }
      if (m) { M = m; renderMedien(); }
    } finally { laeuft = false; }
  }
  const oeffnen = () => {
    if (location.hash !== "#cisco") return;
    if (!geladen) { geladen = true; renderKonfig(); renderSprache(); renderFirmware(); renderMedien();
      api("/api/cisco").then(j => { if (j.ok) renderVerwalter(j.verwalter || ""); }); }
    laden();
  };
  addEventListener("cisco-geaendert", () => laden(["konfig", "fw"]));      // Telefonvorlage geändert (cisco_templates.js)
  addEventListener("hashchange", oeffnen);
  oeffnen();

  const tab = $("#tab-cisco");
  tab.addEventListener("submit", async (e) => {
    const f = e.target;
    if (!["f-ckonfig", "f-csprache", "f-csprache-hoch", "f-cfw-hoch", "f-chg", "f-ckt"].includes(f.id)) return;
    e.preventDefault();
    const msg = f.querySelector(".msg"), btn = f.querySelector("button[type=submit]");
    btn.disabled = true;
    let r;
    try {
      if (f.id === "f-ckonfig") {
        r = await api(`/api/cisco/konfig/${encodeURIComponent(offen.datei)}`, { method: "PUT",
          body: JSON.stringify({ text: f.text.value, neustart: f.neustart.checked }) });
        if (r.ok) {
          offen = r;
          f.text.value = r.text; felder.original(r.original); felder.malen(); suchen(false);
          await laden(["konfig"]);
          showMsg($("#m-ckonfig"), true, r.regeln.length ? `Gespeichert. ${r.regeln.length} Anpassung(en):\n${r.regeln.map(CISCO_FELDER.regelText(r.typ || "")).join("\n")}`
                                                           : "Gespeichert – keine Abweichung von der erzeugten Fassung.");
          return;
        }
      } else if (f.id === "f-csprache") {
        r = await api("/api/cisco/sprache", { method: "PUT", body: JSON.stringify({ sprache: f.sprache.value, toene: f.toene.value, neustart: f.neustart.checked }) });
        if (r.ok) { S = r; renderSprache(); await laden(["konfig"]); showMsg($("#f-csprache .msg"), true, "Übernommen."); return; }
      } else if (f.id === "f-csprache-hoch") {
        const d = new FormData();
        d.append("file", f.file.files[0]);
        if (f.setzen.checked) d.append("setzen", "1");
        if (f.neustart.checked) d.append("neustart", "1");
        r = await hochladen("/api/cisco/sprache", d, msg);
        if (r.ok) { S = r; renderSprache(); await laden(["konfig"]); showMsg($("#f-csprache-hoch .msg"), true, r.laender ? `Töne von ${r.laender} Ländern installiert.` : `${r.dateien} Sprachdateien installiert.`); return; }
      } else if (f.id === "f-cfw-hoch") {
        let n = 0;
        for (const datei of f.datei.files) {
          const d = new FormData();
          d.append("datei", datei);
          r = await hochladen("/api/cisco/dateien", d, msg);
          if (!r.ok) { r.error = `${datei.name}: ${r.error || "Fehler"}`; break; }
          n += r.dateien || 0;
        }
        if (r.ok) { await laden(["fw", "konfig"]); showMsg($("#f-cfw-hoch .msg"), true, `${n} Datei${n === 1 ? "" : "en"} abgelegt.`); return; }
      } else {
        const d = new FormData(f);
        r = await hochladen(f.id === "f-chg" ? "/api/cisco/hintergrund" : "/api/cisco/klingelton", d, msg);
        if (r.ok) {
          await laden(["medien"]);
          showMsg($(`#${f.id} .msg`), true, f.id === "f-chg" ? `Hintergrundbild ${r.name} abgelegt.` : `Klingelton ${r.file} abgelegt (${r.seconds} s).`);
          return;
        }
      }
      showMsg(msg, false, r.error || "Fehler");
    } finally { btn.disabled = false; }
  });

  let ton = null;
  tab.addEventListener("click", async (e) => {
    const d = e.target.dataset || {};
    let r = null;
    if (d.ckEdit) bearbeiten(d.ckEdit);
    else if (d.ckAnsicht) ansichtSetzen(d.ckAnsicht);
    else if (d.ckReset) {
      if (!confirm(`Alle Anpassungen an ${d.ckReset} entfernen und die erzeugte Fassung schreiben?`)) return;
      r = await api(`/api/cisco/konfig/${encodeURIComponent(d.ckReset)}`, { method: "DELETE" });
      if (r.ok) { $("#ckonfig-editor").hidden = true; offen = null; laden(["konfig"]); }
    } else if (e.target.id === "ck-prev" || e.target.id === "ck-next") schritt(e.target.id === "ck-next" ? 1 : -1);
    else if (e.target.id === "ck-orig" && offen) { $("#f-ckonfig").text.value = offen.original; suchen(false); felder.malen(); showMsg($("#m-ckonfig"), true, "Noch nicht gespeichert."); }
    else if (e.target.id === "ck-close") { $("#ckonfig-editor").hidden = true; offen = null; }
    else if (d.csWeg) {
      if (!confirm(`Sprachpaket ${d.csWeg} löschen?`)) return;
      r = await api(`/api/cisco/sprache/${encodeURIComponent(d.csWeg)}`, { method: "DELETE" });
      if (r.ok) { S = r; renderSprache(); }
    } else if (d.cfZuweisen) {
      const typ = d.cfZuweisen, wahl = tab.querySelector(`[data-cf-wahl="${CSS.escape(typ)}"]`).value;
      const neu = tab.querySelector(`[data-cf-neu="${CSS.escape(typ)}"]`).checked;
      e.target.disabled = true;
      r = await api(`/api/cisco/firmware/${encodeURIComponent(typ)}`, { method: "PUT", body: JSON.stringify({ load: wahl, neustart: neu }) });
      e.target.disabled = false;
      if (r.ok) { F = r; renderFirmware(); laden(["konfig"]); }
    } else if (d.cfWeg) {
      if (!confirm(`Firmware ${d.cfWeg} mit allen nur von ihr benutzten Dateien löschen?`)) return;
      r = await api(`/api/cisco/firmware-datei/${encodeURIComponent(d.cfWeg)}`, { method: "DELETE" });
      if (r.ok) { F = r; renderFirmware(); }
    } else if (d.chsWeg) {
      if (!confirm("Headset-Firmware löschen? Die Headsets behalten ihre Version.")) return;
      r = await api("/api/cisco/headset-firmware", { method: "DELETE" });
      if (r.ok) { F = r; renderFirmware(); }
    } else if (d.chWeg) {
      if (!confirm(`Hintergrundbild ${d.chWeg} löschen?`)) return;
      r = await api(`/api/cisco/hintergrund/${encodeURIComponent(d.chWeg)}`, { method: "DELETE" });
      if (r.ok) laden(["medien"]);
    } else if (d.ckWeg) {
      if (!confirm(`Klingelton ${d.ckWeg} löschen?`)) return;
      r = await api(`/api/cisco/klingelton/${encodeURIComponent(d.ckWeg)}`, { method: "DELETE" });
      if (r.ok) laden(["medien"]);
    } else if (d.ckHoeren) {
      if (ton) ton.pause();
      ton = new Audio(`/api/cisco/klingelton/${encodeURIComponent(d.ckHoeren)}`);
      ton.play().catch(() => alert("Abspielen nicht möglich."));
    }
    if (r && !r.ok) alert(r.error || "Fehler");
  });
})();
