// Tab „Cisco-Telefone“ ohne CME: Karte „Telefonvorlagen“ – gemeinsame Einstellungen mehrerer Telefone.
// Server: cisco_templates.py; Felder-Ansicht aus cisco_felder.js, Helfer $, esc, badge, api, showMsg aus anlage.js.
(() => {
  const karte = document.getElementById("cisco-tpl-card"), tab = document.getElementById("tab-cisco");
  if (!karte || !tab) return;
  let T = null, offen = null, felder = null, ansicht = "felder", textNeu = false;
  const opt = (paare, w) => paare.map(([v, t]) => `<option value="${esc(v)}" ${v === w ? "selected" : ""}>${esc(t)}</option>`).join("");
  const url = (id) => `/api/cisco/templates/${encodeURIComponent(id)}`;

  // Leitungs- und Bedienungsvorlage in der Telefonvorlage (nur 88xx), bearbeitet in den Karten darunter
  const setName = (feld, id) => ((T[feld] || []).find(x => x.id === id) || {}).name;
  const setWahl = (feld, wert) => { const liste = T[feld] || [], std = liste.find(x => x.standard);
    return opt([["", std ? `Standard (${std.name})` : feld === "tasten" ? "keine (erst Leitungen, dann Kurzwahlen)" : "Standardtasten"], ...liste.map(x => [x.id, x.name])], wert); };
  const setFeld = (feld, titel, wert) => `<div><label>${titel}</label><select name="${feld}">${setWahl(feld, wert)}</select>
      <div class="actions" style="margin-top:6px"><button type="button" class="small" data-ct-set="${feld}">Bearbeiten</button>
        <button type="button" class="small" data-ct-setneu="${feld}">Neu anlegen</button></div></div>`;

  function malen() {
    const alt = document.getElementById("ct-editor"), behalten = alt && !alt.hidden ? alt : null;
    const liste = T && T.templates || [];
    karte.innerHTML = `<h2>Telefonvorlagen <span class="count">${liste.length ? `(${liste.length})` : ""}</span></h2>
      <div class="body"><div class="hint">Eine Telefonvorlage enthält, was mehrere Telefone eines Modells gemeinsam haben: Töne, Display, Tasten, Softkeys, Dienste,
        Leitungsoptionen, Sprache, Firmware und alle übrigen Optionen der Telefondatei. Am Telefon bleiben MAC-Adresse, Nummern, Name, Kennwort und
        einzelne Abweichungen (Karte „Telefon-Konfiguration“). Abweichungen am Telefon gelten vor der Telefonvorlage.</div></div>
      <table><thead><tr><th>Name</th><th>Modell</th><th>Telefone</th><th>Werte</th><th></th></tr></thead><tbody>
      ${!T ? `<tr><td colspan="5" class="empty">Lädt …</td></tr>` : T.ok === false ? `<tr><td colspan="5" class="empty bad-text">${esc(T.error || "Fehler beim Laden")}</td></tr>` :
        liste.map(t => `<tr><td>${esc(t.name)} ${t.standard ? badge(true, "Standard") : ""}</td><td>${esc(t.modell_name)}</td>
          <td class="mono">${t.telefone.length ? t.telefone.map(esc).join("<br>") : '<span class="muted">keine</span>'}</td>
          <td style="font-size:13px">${[...[...(t.sprache ? [`Sprache ${t.sprache}`] : []), ...(t.firmware ? [`Firmware ${t.firmware}`] : []),
              ...(setName("tasten", t.tasten) ? [`Tasten ${setName("tasten", t.tasten)}`] : []), ...(setName("softkeys", t.softkeys) ? [`Softkeys ${setName("softkeys", t.softkeys)}`] : []),
              ].map(esc), ...t.regeln.slice(0, 6).map(CISCO_FELDER.regelHtml(t.modell))].join("<br>") || '<span class="muted">wie erzeugt</span>'}${
              t.regeln.length > 6 ? `<br><span class="muted">… und ${t.regeln.length - 6} weitere</span>` : ""}</td>
          <td><div class="actions"><button class="small" data-ct-edit="${esc(t.id)}">Bearbeiten</button>
            ${t.telefone.length ? "" : `<button class="small danger" data-ct-weg="${esc(t.id)}">Löschen</button>`}</div></td></tr>`).join("")
        || `<tr><td colspan="5" class="empty">Noch keine Telefonvorlage.</td></tr>`}</tbody></table>
      ${T && T.ok !== false ? `<div class="body" style="border-top:1px solid var(--line)"><form id="f-ct-neu"><div class="row">
          <div><label>Name</label><input name="name" required maxlength="40" placeholder="z. B. Büro"></div>
          <div><label>Anlegen</label><select name="aus">${opt([...Object.entries(T.modelle).map(([k, n]) => ["m:" + k, `leer für ${n}`]),
              ...T.geraete.map(g => ["g:" + g.name, `aus Telefon ${g.name} (${g.nummer})`])], "m:8845")}</select></div></div>
          <div class="hint">„Aus Telefon“ übernimmt die Anpassungen dieses Telefons in die Telefonvorlage und ordnet sie ihm zu; seine Datei bleibt dabei gleich.</div>
          <div class="actions"><button class="primary" type="submit">Telefonvorlage anlegen</button></div><div class="msg"></div></form></div>` : ""}
      <div class="body" id="ct-editor" style="border-top:1px solid var(--line)" hidden></div>`;
    if (behalten) karte.replaceChild(behalten, document.getElementById("ct-editor"));
  }

  async function laden() { T = await api("/api/cisco/templates"); malen(); }

  async function bearbeiten(id) {
    const ed = document.getElementById("ct-editor");
    ed.hidden = false;
    ed.innerHTML = `<div class="empty">Lädt …</div>`;
    const t = await api(url(id));
    if (!t.ok) { ed.innerHTML = `<div class="msg bad" style="display:block">${esc(t.error || "Fehler")}</div>`; return; }
    offen = t; textNeu = false;
    const name = (tid) => (T.templates.find(x => x.id === tid) || {}).name;
    const passend = T.geraete.filter(g => g.modell === t.modell);
    ed.innerHTML = `<form id="f-ct"><h3>Telefonvorlage „${esc(t.name)}“ <span class="muted" style="font-weight:400">${esc(t.modell_name)}</span></h3>
        <div class="row"><div><label>Name</label><input name="name" required maxlength="40" value="${esc(t.name)}"></div>
          <div><label>Sprache</label><select name="sprache">${opt([["", "wie für alle Telefone"], ...T.sprachen.map(s => [s.code, s.name])], t.sprache)}</select></div>
          <div><label>Firmware</label><select name="firmware">${opt([["", "wie für alle Telefone"], ...T.firmwaren[t.modell].map(f => [f, f]),
              ...(t.firmware && !T.firmwaren[t.modell].includes(t.firmware) ? [[t.firmware, `${t.firmware} (fehlt)`]] : [])], t.firmware)}</select></div></div>
        <label class="check"><input type="checkbox" name="standard" ${t.standard ? "checked" : ""}> Standard: neue Telefone (${esc(t.modell_name)}) bekommen diese Telefonvorlage</label>
        <h3>Telefone</h3>
        ${passend.map(g => `<label class="check"><input type="checkbox" name="telefon" value="${esc(g.name)}" ${g.template === t.id ? "checked" : ""}>
            <span class="mono">${esc(g.name)}</span>&nbsp;(${esc(g.nummer)})${g.template && g.template !== t.id ? `<span class="muted">&nbsp;– jetzt ${esc(name(g.template) || "")}</span>` : ""}</label>`).join("")
          || `<div class="muted">Noch kein Telefon dieses Modells.</div>`}
        ${t.modell === "8845" ? `<h3>Tasten und Softkeys</h3>
        <div class="row">${setFeld("tasten", "Tasten neben dem Display (Leitungsvorlage)", t.tasten)}${setFeld("softkeys", "Tasten unter dem Display (Bedienungsvorlage)", t.softkeys)}</div>
        <div class="hint">Gilt für alle Telefone dieser Telefonvorlage. Eine neue Auswahl ersetzt, was an diesen Telefonen einzeln zugeordnet war. Nummern auf BLF- und Kurzwahltasten stehen
          weiter beim Telefon („Tasten je Telefon“).</div>` : ""}
        <h3>Einstellungen</h3>
        <div class="hint">Optionen der Leitung gelten für alle Leitungen des Telefons. Nummern, Namen, Kennwort und Server stehen hier nicht, sie kommen vom einzelnen Telefon.</div>
        <div class="actions" style="margin-bottom:8px"><button type="button" class="small" data-ct-ansicht="felder">Felder</button>
          <button type="button" class="small" data-ct-ansicht="xml">XML</button></div>
        <div id="ct-felder" class="cf-box"></div>
        <textarea name="text" id="ct-xml" spellcheck="false" rows="28" style="width:100%;box-sizing:border-box;font:12px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre;resize:vertical">${esc(t.text)}</textarea>
        <label class="check"><input type="checkbox" name="neustart" checked> Telefone mit dieser Telefonvorlage danach neu starten</label>
        <div class="actions"><button class="primary" type="submit">Speichern</button>
          <button type="button" data-ct-orig="1">Einstellungen zurücksetzen</button><button type="button" data-ct-zu="1">Schließen</button></div>
        <div class="msg"></div></form>`;
    const f = document.getElementById("f-ct");
    const geaendert = () => { textNeu = true; showMsg(f.querySelector(".msg"), true, "Noch nicht gespeichert."); };
    f.text.addEventListener("input", geaendert);
    felder = CISCO_FELDER.anzeigen({ box: document.getElementById("ct-felder"), ta: f.text, original: t.original,
      typ: t.modell === "8845" ? "8845" : t.modell, geaendert, gesperrt: t.gesperrt });
    ansichtSetzen(ansicht);
    ed.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function ansichtSetzen(a) {
    ansicht = a;
    document.getElementById("ct-felder").hidden = a !== "felder"; document.getElementById("ct-xml").hidden = a !== "xml";
    document.querySelectorAll("[data-ct-ansicht]").forEach(b => { b.classList.toggle("primary", b.dataset.ctAnsicht === a); b.setAttribute("aria-pressed", b.dataset.ctAnsicht === a); });
    if (a === "felder") felder.malen();
  }

  const zu = () => { document.getElementById("ct-editor").hidden = true; offen = null; };
  const andere = () => { dispatchEvent(new Event("cisco-geaendert")); dispatchEvent(new Event("cisco-templates")); if (window.anlageLaden) window.anlageLaden(); };      // Geräteliste, Konfiguration, Firmware neu laden

  tab.addEventListener("submit", async (e) => {
    const f = e.target;
    if (f.id !== "f-ct-neu" && f.id !== "f-ct") return;
    e.preventDefault();
    const btn = f.querySelector("button[type=submit]"), msg = f.querySelector(".msg");
    btn.disabled = true;
    try {
      if (f.id === "f-ct-neu") {
        const [art, wert] = [f.aus.value.slice(0, 1), f.aus.value.slice(2)];
        const r = await api("/api/cisco/templates", { method: "POST", body: JSON.stringify({ name: f.name.value, ...(art === "g" ? { aus: wert } : { modell: wert }) }) });
        if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
        T = r; malen(); andere(); bearbeiten(r.id);
        return;
      }
      const d = { name: f.name.value, sprache: f.sprache.value, firmware: f.firmware.value, standard: f.standard.checked, neustart: f.neustart.checked,
                  telefone: [...f.querySelectorAll("[name=telefon]:checked")].map(x => x.value) };
      if (f.tasten) Object.assign(d, { tasten: f.tasten.value, softkeys: f.softkeys.value });
      if (textNeu) d.text = f.text.value;
      const r = await api(url(offen.id), { method: "PUT", body: JSON.stringify(d) });
      if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
      const id = offen.id;
      T = r; malen(); andere();
      await bearbeiten(id);
      showMsg(document.querySelector("#f-ct .msg"), true, d.neustart && d.telefone.length ? "Gespeichert, die Telefone starten neu." : "Gespeichert. Telefone übernehmen es beim nächsten Neustart.");
    } finally { btn.disabled = false; }
  });

  tab.addEventListener("click", async (e) => {
    const d = e.target.dataset || {};
    if (d.ctEdit) bearbeiten(d.ctEdit);
    else if (d.ctSet || d.ctSetneu) {
      const f = document.getElementById("f-ct"), feld = d.ctSet || d.ctSetneu, msg = f.querySelector(".msg");
      let id = f[feld].value || (T[feld].find(x => x.standard) || {}).id;
      if (d.ctSetneu || !id) {
        const r = await api(`/api/cisco/${feld}`, { method: "POST", body: JSON.stringify({ name: f.name.value, vorlage: id || "" }) });
        if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
        id = r.id;
        await laden();
        f[feld].innerHTML = setWahl(feld, id);
        showMsg(msg, true, "Angelegt und hier ausgewählt. Zum Übernehmen die Telefonvorlage speichern.");
      }
      dispatchEvent(new CustomEvent("cisco-set", { detail: { feld, id } }));      // Karte darunter öffnet ihren Editor
    }
    else if (d.ctAnsicht) ansichtSetzen(d.ctAnsicht);
    else if (d.ctZu) zu();
    else if (d.ctOrig) {
      const f = document.getElementById("f-ct");
      f.text.value = offen.original; textNeu = true; felder.malen(); showMsg(f.querySelector(".msg"), true, "Noch nicht gespeichert.");
    } else if (d.ctWeg) {
      if (!confirm("Telefonvorlage löschen?")) return;
      const r = await api(url(d.ctWeg), { method: "DELETE" });
      if (!r.ok) { alert(r.error || "Fehler"); return; }
      if (offen && offen.id === d.ctWeg) zu();
      T = r; malen(); andere();
    }
  });

  // Auswahl „Telefonvorlage“ in der Geräteliste (anlage.js)
  tab.addEventListener("change", async (e) => {
    const name = e.target.dataset && e.target.dataset.ctGeraet;
    if (!name) return;
    const s = e.target, neu = confirm(`${name} gleich neu starten, damit es die Telefonvorlage übernimmt?`);
    s.disabled = true;
    const r = await api(`/api/cisco/template/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ template: s.value, neustart: neu }) });
    s.disabled = false;
    if (!r.ok) alert(r.error || "Fehler");
    const haken = r.ok && offen && document.querySelector(`#f-ct [name=telefon][value="${CSS.escape(name)}"]`);
    if (haken) haken.checked = s.value === offen.id;        // offener Editor: sonst ordnete Speichern das Telefon wieder zu
    await laden(); andere();
  });

  const oeffnen = () => { if (location.hash === "#cisco") { if (!T) malen(); laden(); } };
  addEventListener("hashchange", oeffnen);
  addEventListener("cisco-sets", async () => {              // Leitungs- oder Bedienungsvorlage geändert: Namen in Liste und Auswahl
    if (!T) return;
    await laden();
    const f = document.getElementById("f-ct");
    if (f && f.tasten && T.ok !== false) for (const feld of ["tasten", "softkeys"]) f[feld].innerHTML = setWahl(feld, f[feld].value);
  });
  oeffnen();
})();
