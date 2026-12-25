// Benutzerseite (/me): eigene Voicemail, Gespraechsaufzeichnungen, Fax senden/empfangen, Kurzwahltasten, gemeinsames Telefonbuch.
// Daten aus /api/user; Aktionen ueber die vorhandenen API-Aufrufe (portal.py prueft die Rechte).
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const badge = (cls, txt) => `<span class="badge ${cls}">${esc(txt)}</span>`;
  const showMsg = (el, ok, text) => { if (el) { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; } };
  async function api(path, opts = {}) {
    const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    if (r.status === 401) { location.href = "/login?next=/me"; return { ok: false, error: "Nicht angemeldet" }; }
    let j; try { j = await r.json(); } catch { j = { ok: false, error: `HTTP ${r.status}` }; }
    if (!r.ok && j.ok === undefined) j.ok = false;
    return j;
  }
  const fmtTime = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";
  const fmtDur = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const sub = (t) => `<h3 style="font-size:13px;margin:0;padding:10px 16px;border-top:1px solid var(--line);border-bottom:1px solid var(--line);color:var(--muted);font-weight:500">${t}</h3>`;
  const link = (href, text, title = "") => `<a class="btn" ${title ? `title="${esc(title)}"` : ""} style="text-decoration:none;padding:2px 8px;font-size:12px" target="_blank" href="${href}">${text}</a>`;

  let U = null, player = null, poll = null, pbFilter = "";

  // ---------------- Voicemail ----------------

  function renderVm() {
    const boxes = U.voicemail;
    $("#u-vm").hidden = !boxes.length;
    const nNew = boxes.reduce((a, b) => a + b.new, 0);
    $("#c-vm").textContent = nNew ? `(${nNew} neu)` : "";
    $("#u-vm-body").innerHTML = boxes.map(b => `
      ${boxes.length > 1 ? sub(`Postfach ${esc(b.number)}${b.name ? " – " + esc(b.name) : ""}`) : ""}
      ${b.messages.length ? `<table><thead><tr><th>Zeit</th><th>Von</th><th>Dauer</th><th></th><th></th></tr></thead><tbody>
        ${b.messages.map(m => {
          const ref = `${b.id}/${m.folder}/${m.file}`;
          return `<tr><td>${fmtTime(m.time)} ${m.folder === "INBOX" ? badge("ok", "neu") : ""}</td>
            <td>${m.caller_name ? `${esc(m.caller_name)} <span class="muted mono">${esc(m.caller)}</span>` : `<span class="mono">${esc(m.caller || "unbekannt")}</span>`}</td>
            <td class="mono">${fmtDur(m.duration)}</td>
            <td>${m.audio ? `<button class="small" data-play="${esc(ref)}">▶</button>
              ${m.video ? `<button class="small" data-vmvideo="${esc(ref)}" title="Videonachricht ansehen">▶ Video</button>` : ""}
              ${link(`/api/voicemail/audio/${esc(ref)}?download=1`, "⤓", "Herunterladen")}` : '<span class="muted">–</span>'}</td>
            <td><div class="actions"><button class="small" data-move="${esc(ref)}">${m.folder === "INBOX" ? "als gehört" : "als neu"}</button>
              <button class="small danger" data-vmdel="${esc(ref)}">Löschen</button></div></td></tr>`;
        }).join("")}</tbody></table>` : `<div class="empty">Keine Nachrichten.</div>`}`).join("")
      + `<div class="body" style="border-top:1px solid var(--line)"><div class="hint">Am Telefon: Taste <b>Nachrichten</b>.
        ${boxes.some(b => b.email) ? "Neue Nachrichten kommen zusätzlich per E-Mail." : ""}</div></div>`;
  }

  // ---------------- Gespraechsaufzeichnungen ----------------

  const DIR = { in: "↘ eingehend", out: "↗ ausgehend" };
  let recOpen = null;
  function otherSide(r) {
    const mine = new Set(U.numbers.map(n => n.number));
    const p = (r.parties || []).find(x => x.number && !mine.has(x.number) && x.number !== r.internal);
    const num = p ? p.number : (mine.has(r.internal) ? r.external : r.internal) || r.external;
    const name = p?.name && p.name !== num ? p.name : (U.phonebook.find(e => e.number === num)?.name || "");
    return name ? `${esc(name)} <span class="muted mono">${esc(num)}</span>` : `<span class="mono">${esc(num || "unbekannt")}</span>`;
  }
  function renderRec() {
    const R = U.recordings;
    $("#u-rec").hidden = !R || !R.length;      // nur zeigen, wenn es Aufnahmen gibt
    if ($("#u-rec").hidden) return;
    $("#c-rec").textContent = R.length ? `(${R.length})` : "";
    $("#u-rec-body").innerHTML = R.length ? `<table><thead><tr><th>Zeit</th><th>Richtung</th><th>Meine Nummer</th><th>Gesprächspartner</th><th>Dauer</th><th></th></tr></thead><tbody>
      ${R.map(r => `<tr><td>${fmtTime(r.start)}</td><td>${esc(DIR[r.direction] || "–")}</td>
        <td class="mono">${esc(r.internal || "–")}</td><td>${otherSide(r)}</td>
        <td class="mono">${fmtDur(Math.round(r.duration || 0))}${r.partial ? ` <span title="Während des Gesprächs aus- oder eingeschaltet; Pausen sind Stille">${badge("neutral", "teilweise")}</span>` : ""}</td>
        <td><div class="actions"><button class="small" data-recplay="${esc(r.id)}">▶</button>
          ${r.transcript ? `<button class="small" data-rectext="${esc(r.id)}">Text</button>` : (r.transcript_status === "pending" ? badge("neutral", "Abschrift läuft …") : "")}
          ${link(`/api/recording/files/${esc(r.id)}?download=1`, "⤓", "Herunterladen")}</div></td></tr>
        ${r.transcript ? `<tr data-recrow="${esc(r.id)}" ${recOpen === r.id ? "" : "hidden"}><td colspan="6">
          <div style="white-space:pre-wrap;font-size:13px;line-height:1.5">${esc(r.transcript)}</div></td></tr>` : ""}`).join("")}
      </tbody></table>` : `<div class="empty">Noch keine Aufzeichnungen.</div>`;
  }

  // ---------------- Fax ----------------

  function renderFax() {
    const F = U.fax;
    $("#u-fax").hidden = !F.enabled || !F.senders.length;
    if ($("#u-fax").hidden) return;
    const keep = $("#u-faxsend") ? { to: $("#u-faxsend").to.value, from: $("#u-faxsend").from.value, header: $("#u-faxsend").header.value,
                                     files: $("#u-faxsend").file.files } : null;
    const frei = F.senders.filter(s => !s.gesperrt), vorwahl = frei.find(s => F.numbers.some(x => x.number === s.number)) || frei[0];
    $("#u-fax-body").innerHTML = `
      <div class="body">
        <form id="u-faxsend">
          <div class="row">
            <div><label>An (Faxnummer) *</label><input name="to" class="mono" required placeholder="069123456"></div>
            <div><label>Absender *</label><select name="from">${F.senders.map(s =>
              `<option value="${esc(s.number)}" ${s.gesperrt ? "disabled" : s === vorwahl ? "selected" : ""}>${esc(s.number)}${s.name ? " – " + esc(s.name) : ""}${s.gesperrt ? " (keine Rufnummer nach draußen)" : ""}</option>`).join("")}</select></div>
          </div>
          <div class="row">
            <div><label>PDF *</label><input name="file" type="file" accept="application/pdf,.pdf" required></div>
            <div><label>Kopfzeile <span class="muted">(oben auf jeder Seite)</span></label><input name="header" maxlength="50"></div>
          </div>
          <div class="actions"><button class="primary" type="submit">Fax senden</button></div>
          <div class="msg" id="m-faxsend"></div>
        </form>
      </div>
      ${F.sent.length ? sub("Gesendet") + `<table><thead><tr><th>Zeit</th><th>An</th><th>Datei</th><th>Seiten</th><th>Status</th><th></th></tr></thead><tbody>
        ${F.sent.map(j => `<tr><td>${fmtTime(j.time)}</td><td class="mono">${esc(j.to)}</td><td>${esc(j.file)}</td>
          <td>${esc(j.status === "SUCCESS" ? (j.sent || j.pages) : j.pages)}</td>
          <td>${j.status === "calling" ? badge("neutral", "wird gesendet …") : j.status === "SUCCESS" ? badge("ok", "gesendet") : badge("bad", "fehlgeschlagen")}
            ${j.error && j.status !== "SUCCESS" ? `<span class="muted">${esc(j.error)}</span>` : ""}</td>
          <td><div class="actions">${j.pdf ? link(`/api/vmapps/fax/sent/${esc(j.id)}.pdf`, "PDF") : ""}
            ${j.status === "FAILED" ? `<button class="small" data-retry="${esc(j.id)}">Nochmal</button>` : ""}
            ${j.status !== "calling" ? `<button class="small danger" data-sentdel="${esc(j.id)}">Löschen</button>` : ""}</div></td></tr>`).join("")}
        </tbody></table>` : ""}
      ${F.numbers.length ? sub(`Empfangen <span style="font-weight:400">an ${F.numbers.map(x => esc(x.number)).join(", ")}</span>`) +
        (F.received.length ? `<table><thead><tr><th>Zeit</th><th>Von</th><th>Seiten</th><th>Status</th><th></th></tr></thead><tbody>
        ${F.received.map(r => `<tr><td>${fmtTime(r.time)}</td><td class="mono">${esc(r.caller || r.station || "unbekannt")}</td>
          <td>${esc(r.pages)}</td><td>${r.status === "SUCCESS" ? badge("ok", "empfangen") : badge("bad", r.status || "Fehler")}</td>
          <td><div class="actions">${r.pdf ? link(`/api/vmapps/fax/files/${esc(r.id)}.pdf`, "PDF") : ""}
            <button class="small danger" data-faxdel="${esc(r.id)}">Löschen</button></div></td></tr>`).join("")}</tbody></table>`
          : `<div class="empty">Noch keine Faxe empfangen.</div>`) : ""}`;
    if (keep) {
      const f = $("#u-faxsend");
      f.to.value = keep.to; f.from.value = keep.from; f.header.value = keep.header;
      if (keep.files.length) f.file.files = keep.files;
    }
  }

  // ---------------- Kurzwahlen ----------------

  const sdRow = (i, s) => `<tr><td class="muted">${i}</td>
    ${s.taste && !s.frei ? `<td data-taste="${s.taste}" data-art="${s.art === "kurzwahl" ? "" : s.art}">${{ kurzwahl: "Kurzwahl", blf: "Besetztanzeige (BLF)", blf_holen: "BLF mit Heranholen" }[s.art]}</td>` : U.intern ? `<td${s.taste ? ` data-taste="${s.taste}"` : ""}><select name="sd-art" aria-label="Art der Taste">${[["", "Kurzwahl"], ["blf", "Besetztanzeige (BLF)"], ["blf_holen", "BLF mit Heranholen"]]
      .map(([k, v]) => `<option value="${k}" ${(s.art === "kurzwahl" ? "" : s.art || "") === k ? "selected" : ""}>${v}</option>`).join("")}</select></td>` : ""}
    <td><input name="sd-number" list="u-dl" value="${esc(s.number)}" placeholder="Nummer" class="mono" style="width:180px"></td>
    <td><input name="sd-label" value="${esc(s.label)}" placeholder="Beschriftung" maxlength="30" style="width:200px"></td>
    <td>${s.taste ? "" : `<button type="button" class="small" data-sdrm title="Zeile entfernen">✕</button>`}</td></tr>`;

  // Tasten der Beistellmodule: Art, Nummer und Beschriftung frei wählbar, die Taste steht fest
  const sdModul = (p) => [...new Set((p.modul || []).map(x => x.modul))].map(m => { const T = p.modul.filter(x => x.modul === m); return `
    <details ${T.some(x => x.number) ? "open" : ""} style="margin:8px 0"><summary>Beistellmodul${m > 1 ? " " + m : ""} <span class="muted">Tasten ${T[0].taste} bis ${T.at(-1).taste}, ${T.filter(x => x.number).length} belegt</span></summary>
    <table style="width:auto"><thead><tr><th>#</th><th>Art</th><th>Nummer</th><th>Beschriftung</th></tr></thead><tbody>
    ${T.map(s => `<tr><td class="muted" data-mt="${s.taste}">${s.taste}</td>
      <td><select name="sd-art" aria-label="Taste ${s.taste}: Art">${[["", "Kurzwahl"], ["blf", "Besetztanzeige (BLF)"], ["blf_holen", "BLF mit Heranholen"]]
        .map(([k, v]) => `<option value="${k}" ${(s.art === "kurzwahl" ? "" : s.art) === k ? "selected" : ""}>${v}</option>`).join("")}</select></td>
      <td><input name="sd-number" list="u-dl" value="${esc(s.number)}" placeholder="Nummer" class="mono" style="width:180px"></td>
      <td><input name="sd-label" value="${esc(s.label)}" placeholder="Beschriftung" maxlength="30" style="width:200px"></td></tr>`).join("")}</tbody></table></details>`; }).join("");

  function renderSd() {
    $("#u-sd").hidden = !U.pools.length;
    $("#u-sd-body").innerHTML = `<div class="body"><div class="hint">Freie Tasten am Telefon mit einer Nummer belegen – so eintragen,
      wie man sie am Telefon wählt. ${U.intern ? `<b>Besetztanzeige (BLF)</b> zeigt zusätzlich, ob ein Kollege telefoniert, und nimmt die interne Nummer;
      mit <b>Heranholen</b> nimmt ein Druck beim Klingeln den Anruf an. ` : ""}Nach dem Speichern startet das Telefon neu (dauert etwa eine Minute).</div></div>` +
      U.pools.map(p => `${U.pools.length > 1 ? sub(`${esc(p.desc || "Telefon " + p.tag)} <span class="mono">${esc(p.lines.join(", "))}</span>`) : ""}
        <form data-pool="${esc(p.tag)}" class="body" style="padding-top:6px">
          <table style="width:auto"><thead><tr><th>#</th>${U.intern ? "<th>Art</th>" : ""}<th>Nummer</th><th>Beschriftung</th><th></th></tr></thead>
            <tbody>${p.tasten ? p.tasten.map(s => sdRow(s.taste, s)).join("") || '<tr><td colspan="5" class="muted">Für dieses Telefon sind keine Kurzwahltasten vorgesehen.</td></tr>'
              : [...p.speed, { number: "", label: "" }].map((s, i) => sdRow(i + 1, s)).join("")}</tbody></table>${sdModul(p)}
          ${p.frei === undefined || p.tasten ? "" : `<div class="hint">Frei für eigene Kurzwahlen: ${p.frei} Taste${p.frei === 1 ? "" : "n"} hinter den Leitungen und den vom Administrator belegten Tasten.</div>`}
          <div class="actions" style="margin-top:8px">${p.tasten ? "" : `<button type="button" class="small" data-sdadd>Zeile hinzufügen</button>`}
            <button class="primary" type="submit">Speichern</button></div>
          <div class="msg"></div>
        </form>`).join("");
  }

  // ---------------- Eigene Telefone und Voicemail-Einstellungen (nur Anlage ohne CME) ----------------

  function renderTel() {
    const T = U.telefone || [];
    $("#u-tel").hidden = !T.length;
    $("#u-tel-body").innerHTML = T.length ? `<table><thead><tr><th>Telefon</th><th>Nummern</th><th></th></tr></thead><tbody>
      ${T.map(t => `<tr><td>${esc(t.name)}</td><td class="mono">${esc(t.nummern.join(", "))}</td>
        <td><div class="actions"><button class="small" data-telneu="${esc(t.name)}">Neu starten</button></div></td></tr>`).join("")}</tbody></table>` : "";
  }

  function renderVe() {
    const P = U.postfaecher || [];
    $("#u-ve").hidden = !P.length;
    $("#u-ve-body").innerHTML = P.map(p => `${sub(`${esc(p.nummer)} ${esc(p.name)}`)}
      <form class="body" data-ve="${esc(p.nummer)}" autocomplete="off">
        <label class="check"><input type="checkbox" name="eingeschaltet" ${p.eingeschaltet ? "checked" : ""}> Voicemail eingeschaltet</label>
        <div class="row">
          <div><label>Anruf annehmen nach Sekunden</label><input name="sekunden" type="number" min="5" max="120" value="${esc(p.sekunden)}"></div>
          <div><label>Nachrichten zusätzlich per E-Mail an</label><input name="email" type="email" value="${esc(p.email)}" placeholder="leer = keine E-Mail"></div>
          <div><label>Neue PIN <span class="muted">(4 bis 10 Ziffern${p.pin ? ", leer = unverändert" : ""})</span></label>
            <input name="pin" type="password" inputmode="numeric" pattern="[0-9]{4,10}" autocomplete="new-password"></div></div>
        ${p.direkt && p.eingeschaltet ? `<div class="hint">Direkt ins Postfach, ohne Klingeln: <a class="mono" href="sip:${esc(p.direkt)}">${esc(p.direkt)}</a>.
          Zum Testen in der Telrise-App oder von außen mit Bild anrufen und mindestens zwei Sekunden sprechen, die Nachricht enthält dann ein Video.</div>` : ""}
        ${p.eingeschaltet ? `<div style="margin-top:10px"><label>Video-Ansage <span class="muted">(höchstens 60 Sekunden, nur für Videoanrufe)</span></label>
          <div class="actions">${p.video_ansage ? `<button class="small" type="button" data-vaplay="${esc(p.nummer)}">▶ Ansehen</button>` : ""}
            <button class="small" type="button" data-varec="${esc(p.nummer)}">● Aufnehmen</button>
            <button class="small" type="button" data-vafile="${esc(p.nummer)}">Datei hochladen</button>
            ${p.video_ansage ? `<button class="small danger" type="button" data-vadel="${esc(p.nummer)}">Löschen</button>` : ""}</div>
          <div class="msg" data-vamsg="${esc(p.nummer)}"></div>
          <div class="hint">Wer mit Bild anruft, sieht sie statt der gesprochenen Begrüßung. Alle anderen hören die übliche Begrüßung.</div></div>` : ""}
        <div class="actions"><button class="primary small" type="submit">Speichern</button></div><div class="msg"></div></form>`).join("");
  }

  // ---------------- Video-Ansage (nur Anlage ohne CME, video_ansage.py) ----------------

  function videoDialog(html) {
    const dlg = document.createElement("dialog");
    dlg.style.cssText = "padding:12px;border:1px solid var(--line);border-radius:10px;background:var(--card,#fff);color:inherit;max-width:min(94vw,900px)";
    dlg.innerHTML = html;
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    return dlg;
  }

  async function ansageSenden(nr, datei) {
    const m = document.querySelector(`[data-vamsg="${nr}"]`), text = (ok, t) => { m.className = "msg " + (ok ? "ok" : "bad"); m.textContent = t; };
    text(true, "Wird hochgeladen und umgewandelt …");
    const f = new FormData();
    f.append("datei", datei, "ansage");
    let j;
    try {
      const r = await fetch(`/api/voicemail/ansage/${nr}`, { method: "POST", headers: { "X-Telrise-Request": "1" }, body: f });
      j = r.status === 413 ? { error: "Datei zu groß." } : await r.json();
    } catch { j = { error: "Hochladen gescheitert." }; }
    if (!j.ok) { text(false, j.error || "Fehler"); return; }
    await load();
  }

  async function ansageAufnehmen(nr) {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      alert("Aufnehmen geht nur, wenn diese Seite über https geöffnet ist. Eine fertige Datei lässt sich trotzdem hochladen."); return;
    }
    let strom;
    try { strom = await navigator.mediaDevices.getUserMedia({ audio: true, video: { width: { ideal: 1280 }, height: { ideal: 720 } } }); }
    catch { alert("Der Browser gibt Kamera oder Mikrofon nicht frei."); return; }
    const dlg = videoDialog(`<video autoplay muted playsinline style="display:block;max-width:100%;max-height:70vh;background:#000;transform:scaleX(-1)"></video>
      <div class="actions" style="margin-top:10px"><button class="primary small" type="button" data-a="los">● Aufnahme starten</button>
      <button class="primary small" type="button" data-a="nehmen" hidden>Übernehmen</button><button class="small" type="button" data-a="zu">Abbrechen</button> <span class="muted"></span></div>`);
    const bild = dlg.querySelector("video"), zeit = dlg.querySelector("span"), los = dlg.querySelector("[data-a=los]"), nehmen = dlg.querySelector("[data-a=nehmen]");
    let rec = null, uhr = null, fertig = null, url = "";
    bild.srcObject = strom;
    dlg.addEventListener("close", () => { clearInterval(uhr); if (rec?.state === "recording") rec.stop(); strom.getTracks().forEach(t => t.stop()); if (url) URL.revokeObjectURL(url); });
    dlg.querySelector("[data-a=zu]").onclick = () => dlg.close();
    nehmen.onclick = () => { dlg.close(); ansageSenden(nr, fertig); };
    los.onclick = () => {
      if (rec?.state === "recording") { rec.stop(); return; }
      const teile = [], start = Date.now();
      bild.pause(); bild.removeAttribute("src"); bild.srcObject = strom; bild.muted = true; bild.controls = false; bild.style.transform = "scaleX(-1)"; bild.play();
      nehmen.hidden = true;
      rec = new MediaRecorder(strom);
      rec.ondataavailable = (e) => { if (e.data.size) teile.push(e.data); };
      rec.onstop = () => {
        clearInterval(uhr);
        if (!dlg.open) return;
        fertig = new Blob(teile, { type: rec.mimeType });
        if (url) URL.revokeObjectURL(url);
        url = URL.createObjectURL(fertig);
        bild.srcObject = null; bild.src = url; bild.muted = false; bild.controls = true; bild.style.transform = "";
        los.textContent = "Neu aufnehmen"; nehmen.hidden = false;
      };
      rec.start(1000);
      los.textContent = "■ Aufnahme beenden";
      zeit.textContent = "0:00";
      uhr = setInterval(() => {
        const s = Math.floor((Date.now() - start) / 1000);
        zeit.textContent = fmtDur(s);
        if (s >= 60) rec.stop();
      }, 250);
    };
  }

  // ---------------- Telefonbuch ----------------

  function renderPb() {
    const all = U.phonebook;
    const q = pbFilter.trim().toLowerCase(), qd = q.replace(/\D/g, "");
    const rows = all.filter(e => !q || (e.name || "").toLowerCase().includes(q) || (qd && e.number.replace(/\D/g, "").includes(qd)));
    const unnamed = all.filter(e => !e.name).length;
    $("#c-pb").textContent = `(${all.length}${unnamed ? `, ${unnamed} ohne Namen` : ""})`;
    $("#u-dl").innerHTML = [...(U.intern || []), ...all.filter(e => e.name)].map(e => `<option value="${esc(e.number)}">${esc(e.name || "intern")}</option>`).join("");
    const body = $("#u-pb-body");
    if (!body.querySelector("#u-pb-q")) {
      body.innerHTML = `<div class="body">
          <form id="u-pbadd"><div class="row">
            <div><label>Rufnummer</label><input name="number" class="mono" required placeholder="01701234567"></div>
            <div><label>Name</label><input name="name" required maxlength="60" placeholder="Max Muster"></div></div>
            <div class="actions"><button class="primary" type="submit">Eintragen</button></div>
            <div class="msg" id="m-pbadd"></div></form>
          <div style="margin-top:12px"><input id="u-pb-q" placeholder="Suchen (Name oder Nummer) …" style="max-width:320px"></div>
        </div>
        <table><thead><tr><th>Rufnummer</th><th>Name</th><th>Anrufe</th><th>Zuletzt</th><th></th></tr></thead><tbody id="u-pb-rows"></tbody></table>`;
      $("#u-pb-q").addEventListener("input", (e) => { pbFilter = e.target.value; renderPb(); });
    }
    const darf = U.zentral_aendern;          // sonst pflegt es nur der Administrator
    $("#u-pbadd").hidden = !darf;
    $("#u-pb-rows").innerHTML = rows.map(e => `<tr><td class="mono">${esc(e.number)}</td>
      <td>${darf ? `<input data-pbname="${esc(e.id)}" value="${esc(e.name)}" placeholder="Name eintragen" maxlength="60" style="max-width:280px">` : esc(e.name)}</td>
      <td>${esc(e.calls || 0)}</td><td>${fmtTime(e.last)}</td>
      <td>${darf ? `<button class="small danger" data-pbdel="${esc(e.id)}">Löschen</button>` : ""}</td></tr>`).join("")
      || `<tr><td colspan="5" class="empty">${all.length ? "Keine Treffer." : "Noch keine Einträge."}</td></tr>`;
  }

  // ---------------- Besetztanzeige ----------------

  let BZ = [];
  const HINWEIS_M365 = "Microsoft 365: Der veröffentlichte Kalender muss „alle Details“ freigeben, sonst greifen Schlagworte nicht. Ohne Titel zählt dann jeder Termin, wenn keine Schlagworte eingetragen sind, sonst keiner.";
  const hhmm = (t) => new Date(t * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const quelleStatus = (q) => q.ok ? badge("ok", "ok" + (q.stand ? `, Stand ${hhmm(q.stand)}` : ""))
    : q.fehler ? badge("bad", q.fehler) : badge("neutral", "noch nicht abgerufen");

  let bzEdit = "";
  const HINWEIS_ICLOUD = "iCloud: Als Adresse genügt https://caldav.icloud.com/, es zählen dann alle Kalender des Kontos. Als Benutzer die Apple-ID (E-Mail-Adresse) eintragen, als Kennwort ein app-spezifisches Passwort von account.apple.com. Das normale Passwort der Apple-ID lehnt iCloud ab.";
  const bzEditZeile = (q) => `<tr><td colspan="5"><form data-bzaendern="${esc(q.id)}" autocomplete="off">
      <div><label>Adresse</label><input name="url" class="mono" placeholder="https://${esc(q.host)}/… (leer = unverändert)"></div>
      ${q.art === "caldav" ? `<div class="row">
        <div><label>Benutzer</label><input name="benutzer" autocomplete="off" value="${esc(q.benutzer || "")}"></div>
        <div><label>Kennwort</label><input name="kennwort" type="password" autocomplete="new-password" placeholder="${q.kennwort_gesetzt ? "gesetzt (leer = unverändert)" : "nicht gesetzt"}"></div></div>
        <div class="hint">${esc(HINWEIS_ICLOUD)}</div>` : ""}
      <div class="actions"><button class="small" type="submit">Speichern</button> <button class="small" type="button" data-bzabbruch>Abbrechen</button></div>
      <div class="msg"></div></form></td></tr>`;

  function renderBz() {
    $("#u-bz").hidden = !BZ.length;
    if (!BZ.length) return;
    // Eingaben nicht verlieren, wenn neu gezeichnet wird: nur bei Aufruf nach Aktionen, Formulare sind dann leer
    $("#u-bz-body").innerHTML = BZ.map(n => `
      ${sub(`Anschluss ${esc(n.nummer)}${n.name ? " – " + esc(n.name) : ""}`)}
      <div class="body" data-bznr="${esc(n.nummer)}">
        <label class="check"><input type="checkbox" data-bzunsichtbar ${n.unsichtbar ? "checked" : ""} ${n.unsichtbar_fest ? "disabled" : ""}> Unsichtbar
          <span class="muted">${n.unsichtbar_fest ? "Vom Administrator festgelegt" : "Andere sehen dann „unbekannt“. Anrufen geht weiter."}</span></label>
        <h4 style="margin:14px 0 6px;font-size:13px">Kalender für die Besetztanzeige</h4>
        ${n.quellen.length ? `<table><thead><tr><th>Art</th><th>Host</th><th>Benutzer</th><th>Status</th><th></th></tr></thead><tbody>
          ${n.quellen.map(q => `<tr><td>${q.art === "caldav" ? "CalDAV" : "ICS-Link"}</td><td class="mono">${esc(q.host)}</td>
            <td>${esc(q.benutzer || "–")}</td><td>${quelleStatus(q)}</td>
            <td><button class="small" data-bzedit="${esc(q.id)}">Bearbeiten</button>
            <button class="small danger" data-bzweg="${esc(q.id)}">Entfernen</button></td></tr>${bzEdit === q.id ? bzEditZeile(q) : ""}`).join("")}</tbody></table>`
          : `<div class="empty">Kein Kalender eingetragen.</div>`}
        <form data-bzquelle style="margin-top:10px" autocomplete="off">
          <div class="row">
            <div><label>Quelle hinzufügen</label><select name="art"><option value="ics">ICS-Link</option><option value="caldav">CalDAV</option></select></div>
            <div><label>Adresse (https://…)</label><input name="url" class="mono" required placeholder="https://kalender.example.org/…"></div></div>
          <div class="row" data-bzcaldav hidden>
            <div><label>Benutzer</label><input name="benutzer" autocomplete="off"></div>
            <div><label>Kennwort</label><input name="kennwort" type="password" autocomplete="new-password"></div></div>
          <div class="hint" data-bzcaldav hidden>${esc(HINWEIS_ICLOUD)}</div>
          <div class="actions"><button class="small" type="submit">Hinzufügen</button></div>
          <div class="msg"></div></form>
        <form data-bzschlag style="margin-top:12px">
          <label>Schlagworte <span class="muted">(durch Komma getrennt; leer = jeder Termin mit Uhrzeit zählt; ganztägige nur mit passendem Schlagwort)</span></label>
          <input name="schlagworte" value="${esc((n.schlagworte || []).join(", "))}" placeholder="Besprechung, Kunde">
          <div class="actions"><button class="small" type="submit">Speichern</button></div>
          <div class="msg"></div></form>
        <div class="hint">${esc(HINWEIS_M365)}</div>
        <div class="msg" data-bzmsg></div>
      </div>`).join("");
  }

  // ---------------- Rufumleitung (nur Anlage ohne CME) ----------------

  let UM = null;
  const umFeld = (a, art, text) => {
    const w = !a[art] ? "" : ["voicemail", "ki"].includes(a[art]) ? a[art] : "nummer";
    return `<div class="field"><label>${text}</label><select data-um-wahl aria-label="${text}: Ziel">
      ${[["", "aus"], ["voicemail", "Voicemail"], ...(UM.ki || w === "ki" ? [["ki", "KI-Assistent"]] : []), ["nummer", "Nummer …"]].map(([k, v]) => `<option value="${k}" ${k === w ? "selected" : ""}>${v}</option>`).join("")}</select>
      <input name="${art}" list="u-um-ziele" value="${esc(a[art])}" placeholder="Name suchen oder Nummer" aria-label="${text}: Nummer" style="margin-top:4px" ${w === "nummer" ? "required" : "hidden"}></div>`;
  };
  async function ladeUm() {
    if (!U.umleitung) return;
    const j = await api("/api/umleitung/mein");
    UM = j.ok ? j : null;
    $("#u-um").hidden = !UM || !UM.anschluesse.length;
    if ($("#u-um").hidden) return;
    $("#u-um-body").innerHTML = `<datalist id="u-um-ziele">      ${UM.ziele.map(z => `<option value="${esc(z.nummer)}">${esc(z.name)}</option>`).join("")}</datalist>` + UM.anschluesse.map(a => `
      ${sub(`${esc(a.nummer)} ${esc(a.name)}`)}<form class="body" data-um="${esc(a.nummer)}" autocomplete="off"><div class="row">
        ${umFeld(a, "immer", "Immer")}${umFeld(a, "besetzt", "Wenn besetzt")}${umFeld(a, "keine", "Wenn niemand abnimmt")}
        <div class="field"><label>… nach Sekunden</label><input name="sekunden" type="number" min="5" max="120" value="${a.sekunden}"></div></div>
        <div class="hint">„Voicemail“ ist das eigene Postfach. ${UM.ki ? "Der KI-Assistent stellt an der Umleitung vorbei durch, gleich ans Handy (Telrise-App). " : ""}Am Telefon: *21*Ziel (immer), *67*Ziel (besetzt),
          *61*Ziel (niemand nimmt ab), ohne Ziel aus.</div>
        <div class="actions"><button class="primary small" type="submit">Speichern</button></div><div class="msg"></div></form>`).join("");
  }
  $("#u-um").addEventListener("change", (e) => {          // „aus“, „Voicemail“ und „KI-Assistent“ brauchen kein Nummernfeld
    const w = e.target;
    if (w.dataset.umWahl === undefined) return;
    const z = w.parentElement.querySelector("input");
    z.hidden = !(z.required = w.value === "nummer");
    z.value = ["voicemail", "ki"].includes(w.value) ? w.value : "";
    if (z.required) z.focus();
  });
  $("#u-um").addEventListener("submit", async (e) => {
    e.preventDefault(); e.stopPropagation();
    const f = e.target, btn = f.querySelector("button"), nr = f.dataset.um;
    btn.disabled = true;
    const j = await api(`/api/umleitung/mein/${nr}`, { method: "PUT", body: JSON.stringify(Object.fromEntries(new FormData(f))) });
    btn.disabled = false;
    if (j.ok) await ladeUm();
    showMsg(document.querySelector(`form[data-um="${nr}"] .msg`), j.ok, j.ok ? "Gespeichert." : j.error || "Fehler");
  });

  // ---------------- KI-Assistent der eigenen Anschlüsse (nur Anlage ohne CME, der Administrator kann ihn hier ausblenden) ----------------

  const kiDurch = (x) => `<div data-ki-durch style="display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap">
      <input name="d_nummer" inputmode="tel" style="flex:1 1 150px" value="${esc(x.nummer)}" placeholder="+491701234567" aria-label="Nummer">
      <input name="d_name" maxlength="60" style="flex:1 1 150px" value="${esc(x.name)}" placeholder="Name" aria-label="Name">
      <label style="font-weight:normal;margin:0"><input type="checkbox" name="d_nachts" style="width:auto" ${x.nachts ? "checked" : ""}> auch nachts</label>
      <button type="button" class="small danger" data-ki-durch-weg>Entfernen</button></div>`;
  async function ladeKi() {
    if (!U.umleitung) return;
    const j = await api("/api/ki/mein"), liste = (j.ok && j.assistenten) || [];
    $("#u-ki").hidden = !liste.length;
    $("#u-ki-body").innerHTML = liste.map(a => `
      ${sub(`${esc(a.nummer)} ${esc(a.name)}`)}<form class="body" data-ki="${esc(a.nummer)}" autocomplete="off">
        <div class="hint">Er nimmt Anrufe für dich an, wenn du deine Nummer auf ihn umleitest oder eine Rufnummer direkt zu ihm führt. Er verbindet, leitet ans Handy weiter oder nimmt eine Nachricht an.</div>
        <div class="field"><label>Begrüßung</label><input name="begruessung" maxlength="4000" value="${esc(a.begruessung)}" placeholder="Leer = „Guten Tag, hier ist der digitale Assistent von …“"></div>
        <div class="field"><label>Anweisung</label><textarea name="anweisung" rows="4" maxlength="4000" style="width:100%;box-sizing:border-box" placeholder="Leer = eingebauter Text: Sie-Form, kurz, bietet Nachricht oder Handy an, nennt nie Gründe.">${esc(a.anweisung)}</textarea></div>
        ${a.personen.length ? `<div class="field"><label>Zusätzlich erreichbar <span class="muted">(zu diesen Personen verbindet er auch, wenn du nicht erreichbar bist oder der Anrufer nach ihnen fragt)</span></label>
          ${a.personen.map(p => `<label style="font-weight:normal;display:block"><input type="checkbox" name="weitere" style="width:auto" value="${esc(p.nummer)}" ${a.weitere.includes(p.nummer) ? "checked" : ""}> ${esc(p.name)}</label>`).join("")}</div>` : ""}
        <div class="field"><label>Kommt direkt durch <span class="muted">(Anrufe von diesen Nummern klingeln am Assistenten vorbei an allen deinen Geräten, interne Nummern gehen auch)</span></label>
          <div data-ki-durch-liste>${a.durch.map(kiDurch).join("")}</div><button type="button" class="small" data-ki-durch-neu>+ Nummer</button></div>
        <div class="actions"><button class="primary small" type="submit">Speichern</button></div><div class="msg"></div></form>`).join("");
  }
  $("#u-ki").addEventListener("click", (e) => {
    if (e.target.hasAttribute("data-ki-durch-weg")) e.target.closest("[data-ki-durch]").remove();
    if (e.target.hasAttribute("data-ki-durch-neu")) e.target.previousElementSibling.insertAdjacentHTML("beforeend", kiDurch({ nummer: "", name: "", nachts: true }));
  });
  $("#u-ki").addEventListener("submit", async (e) => {
    e.preventDefault(); e.stopPropagation();
    const f = e.target, btn = f.querySelector("button[type=submit]");
    const durch = [...f.querySelectorAll("[data-ki-durch]")].map(z => ({ nummer: z.querySelector("[name=d_nummer]").value.trim(),
      name: z.querySelector("[name=d_name]").value.trim(), nachts: z.querySelector("[name=d_nachts]").checked }));
    btn.disabled = true;
    const j = await api(`/api/ki/mein/${f.dataset.ki}`, { method: "PUT", body: JSON.stringify({ begruessung: f.elements.begruessung.value,
      anweisung: f.elements.anweisung.value, weitere: new FormData(f).getAll("weitere"), durch }) });
    btn.disabled = false;
    showMsg(f.querySelector(".msg"), j.ok, j.ok ? "Gespeichert." : j.error || "Fehler");
  });

  async function ladeBz() {
    const j = await api("/api/praesenz/mein");
    BZ = j.ok && Array.isArray(j.nummern) ? j.nummern : [];
    renderBz();
  }

  (() => {
    const wurzel = $("#u-bz");
    const nr = (el) => el.closest("[data-bznr]").dataset.bznr;
    const url = (el, rest = "") => `/api/praesenz/mein/${encodeURIComponent(nr(el))}${rest}`;
    wurzel.addEventListener("change", async (e) => {
      if (e.target.dataset.bzunsichtbar === undefined) return;
      const j = await api(url(e.target), { method: "PUT", body: JSON.stringify({ unsichtbar: e.target.checked }) });
      if (!j.ok) { alert(j.error || "Fehler"); }
      await ladeBz();
    });
    wurzel.addEventListener("change", (e) => {
      if (e.target.name !== "art") return;
      e.target.closest("form").querySelectorAll("[data-bzcaldav]").forEach(x => { x.hidden = e.target.value !== "caldav"; });
    });
    wurzel.addEventListener("click", (e) => {
      if (e.target.dataset.bzedit) bzEdit = bzEdit === e.target.dataset.bzedit ? "" : e.target.dataset.bzedit;
      else if (e.target.dataset.bzabbruch !== undefined) bzEdit = "";
      else return;
      renderBz();
    });
    wurzel.addEventListener("submit", async (e) => {
      const f = e.target, id = f.dataset.bzaendern;
      if (!id) return;
      e.preventDefault();
      const btn = f.querySelector("button[type=submit]"), nummer = nr(f);
      btn.disabled = true;
      const j = await api(url(f, `/quellen/${encodeURIComponent(id)}`), { method: "PUT", body: JSON.stringify({
        url: f.url.value.trim(), benutzer: f.benutzer ? f.benutzer.value.trim() : "", kennwort: f.kennwort ? f.kennwort.value : "" }) });
      btn.disabled = false;
      if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
      if (j.quelle && !j.quelle.ok) {      // gespeichert, aber der Abruf scheitert: Formular offen lassen
        showMsg(f.querySelector(".msg"), false, `Gespeichert, aber der Abruf scheitert: ${j.quelle.fehler || "Fehler"}`);
        return;
      }
      bzEdit = "";
      await ladeBz();
      showMsg(document.querySelector(`[data-bznr="${CSS.escape(nummer)}"] [data-bzmsg]`), true, "Zugang geändert, Abruf ok.");
    });
    wurzel.addEventListener("click", async (e) => {
      const id = e.target.dataset.bzweg;
      if (!id) return;
      if (!confirm("Kalender entfernen?")) return;
      const j = await api(url(e.target, `/quellen/${encodeURIComponent(id)}`), { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      await ladeBz();
    });
    wurzel.addEventListener("submit", async (e) => {
      const f = e.target;
      if (f.dataset.bzquelle === undefined && f.dataset.bzschlag === undefined) return;
      e.preventDefault();
      const btn = f.querySelector("button[type=submit]"), m = f.querySelector(".msg");
      const nummer = nr(f);
      btn.disabled = true;
      if (f.dataset.bzquelle !== undefined) {
        const caldav = f.art.value === "caldav";
        const j = await api(url(f, "/quellen"), { method: "POST", body: JSON.stringify({
          art: f.art.value, url: f.url.value.trim(), benutzer: caldav ? f.benutzer.value.trim() : "", kennwort: caldav ? f.kennwort.value : "" }) });
        f.kennwort.value = "";
        btn.disabled = false;
        if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
        await ladeBz();
        showMsg(document.querySelector(`[data-bznr="${CSS.escape(nummer)}"] [data-bzmsg]`), true, "Kalender hinzugefügt.");
      } else {
        const w = f.schlagworte.value.split(",").map(x => x.trim()).filter(Boolean);
        const j = await api(url(f), { method: "PUT", body: JSON.stringify({ schlagworte: w }) });
        btn.disabled = false;
        if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
        await ladeBz();
        showMsg(document.querySelector(`[data-bznr="${CSS.escape(nummer)}"] [data-bzmsg]`), true, "Schlagworte gespeichert.");
      }
    });
  })();

  // ---------------- Laden ----------------

  async function load() {
    const j = await api("/api/user");
    if (!j.ok) { $("#errors").style.display = "block"; $("#errors").textContent = j.error || "Fehler"; return; }
    U = j;
    $("#user-name").textContent = j.user.name + (j.user.provider ? ` (${j.user.provider})` : "");
    $("#u-admin").hidden = !j.user.admin;
    $("#u-numbers").textContent = j.numbers.map(n => n.number + (n.name ? ` ${n.name}` : "")).join(" · ");
    $("#u-none").hidden = !!j.numbers.length;
    const err = $("#errors");
    err.style.display = j.error ? "block" : "none";
    err.textContent = j.error || "";
    renderVm(); renderRec(); renderFax(); renderSd(); renderTel(); renderVe(); renderPb(); ladeBz(); ladeUm(); ladeKi();
    if (U.eigenbuch) {                        // ohne CME: persönliches Telefonbuch, Klingeltöne (static/eigenes.js)
      if (!window.EIGENES) await new Promise((fertig) => {
        const s = document.createElement("script");
        s.src = "/static/eigenes.js"; s.onload = s.onerror = fertig;
        document.body.append(s);
      });
      window.EIGENES?.(U, load);
    }
    clearTimeout(poll);
    if (U.fax.enabled && U.fax.sent.some(x => x.status === "calling")) poll = setTimeout(load, 5000);
  }

  // ---------------- Ereignisse ----------------

  document.addEventListener("click", async (e) => {
    const d = e.target.dataset || {};
    if (d.play) {
      if (player) player.pause();
      player = new Audio(`/api/voicemail/audio/${d.play}`);
      player.play().catch(() => alert("Abspielen nicht möglich."));
    } else if (d.vaplay) {
      const dlg = videoDialog(`<video controls autoplay playsinline style="display:block;max-width:100%;max-height:75vh;background:#000" src="/api/voicemail/ansage/${esc(d.vaplay)}"></video>
        <div class="actions" style="margin-top:10px"><button class="small" type="button">Schließen</button></div>`);
      dlg.querySelector("button").onclick = () => dlg.close();
    } else if (d.varec) {
      ansageAufnehmen(d.varec);
    } else if (d.vafile) {
      const f = document.createElement("input");
      f.type = "file"; f.accept = "video/*";
      f.onchange = () => { if (f.files[0]) ansageSenden(d.vafile, f.files[0]); };
      f.click();
    } else if (d.vadel) {
      if (!confirm("Video-Ansage löschen?")) return;
      const j = await api(`/api/voicemail/ansage/${d.vadel}`, { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      load();
    } else if (d.vmvideo) {
      if (player) player.pause();
      const dlg = document.createElement("dialog");
      dlg.style.cssText = "padding:12px;border:1px solid var(--line);border-radius:10px;background:var(--card,#fff);color:inherit;max-width:min(94vw,900px)";
      dlg.innerHTML = `<video controls autoplay playsinline style="display:block;max-width:100%;max-height:75vh;background:#000" src="/api/voicemail/video/${esc(d.vmvideo)}"></video>
        <div class="actions" style="margin-top:10px">${link(`/api/voicemail/video/${esc(d.vmvideo)}?download=1`, "⤓ Herunterladen")}<button class="small" type="button">Schließen</button></div>`;
      dlg.querySelector("button").onclick = () => dlg.close();
      dlg.querySelector("video").onerror = () => { dlg.close(); alert("Das Video lässt sich nicht abspielen."); };
      dlg.onclose = () => dlg.remove();
      document.body.append(dlg);
      dlg.showModal();
    } else if (d.recplay) {
      if (player) player.pause();
      player = new Audio(`/api/recording/files/${encodeURIComponent(d.recplay)}`);
      player.play().catch(() => alert("Abspielen nicht möglich."));
    } else if (d.rectext) {
      const row = document.querySelector(`tr[data-recrow="${d.rectext}"]`);
      if (row) { row.hidden = !row.hidden; recOpen = row.hidden ? null : d.rectext; }
    } else if (d.move || d.vmdel) {
      if (d.vmdel && !confirm("Nachricht löschen?")) return;
      e.target.disabled = true;
      const j = d.vmdel ? await api(`/api/voicemail/messages/${d.vmdel}`, { method: "DELETE" })
                        : await api(`/api/voicemail/messages/${d.move}/move`, { method: "POST" });
      if (!j.ok) { e.target.disabled = false; alert(j.error || "Fehler"); return; }
      load();
    } else if (d.retry) {
      e.target.disabled = true;
      const j = await api(`/api/vmapps/fax/sent/${encodeURIComponent(d.retry)}/retry`, { method: "POST" });
      if (!j.ok) { e.target.disabled = false; alert(j.error || "Fehler"); return; }
      load();
    } else if (d.sentdel || d.faxdel) {
      if (!confirm("Fax löschen?")) return;
      const j = await api(d.sentdel ? `/api/vmapps/fax/sent/${encodeURIComponent(d.sentdel)}` : `/api/vmapps/fax/files/${encodeURIComponent(d.faxdel)}`,
                          { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      load();
    } else if (d.sdadd !== undefined) {
      const tb = e.target.closest("form").querySelector("tbody");
      tb.insertAdjacentHTML("beforeend", sdRow(tb.children.length + 1, { number: "", label: "" }));
    } else if (d.sdrm !== undefined) {
      const tb = e.target.closest("tbody");
      e.target.closest("tr").remove();
      [...tb.children].forEach((tr, i) => { tr.firstElementChild.textContent = i + 1; });
    } else if (d.telneu) {
      if (!confirm(`${d.telneu} neu starten? Das dauert etwa eine Minute.`)) return;
      e.target.disabled = true;
      const j = await api(`/api/cisco/neustart/${encodeURIComponent(d.telneu)}`, { method: "POST", body: "{}" });
      e.target.disabled = false;
      alert(!j.ok ? j.error || "Fehler" : j.gesendet ? "Das Telefon startet neu." : "Das Telefon ist nicht angemeldet.");
    } else if (d.pbdel) {
      const ent = U.phonebook.find(x => x.id === d.pbdel);
      if (!confirm(`${ent ? ent.number : "Eintrag"} aus dem Telefonbuch löschen?`)) return;
      const j = await api(`/api/phonebook/entries/${encodeURIComponent(d.pbdel)}`, { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      load();
    } else if (e.target.id === "u-refresh") {
      load();
    }
  });

  // Name im Telefonbuch: beim Verlassen des Feldes speichern
  document.addEventListener("change", async (e) => {
    const id = e.target.dataset?.pbname;
    if (!id) return;
    const j = await api(`/api/phonebook/entries/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ name: e.target.value }) });
    e.target.style.outline = j.ok ? "2px solid var(--ok)" : "2px solid var(--bad)";
    setTimeout(() => { e.target.style.outline = ""; }, 1500);
    if (!j.ok) { alert(j.error || "Fehler"); return; }
    const ent = U.phonebook.find(x => x.id === id);
    if (ent) ent.name = e.target.value.trim();
    if (j.router && j.router.ok === false) alert("Gespeichert, aber die Anzeige beim Klingeln konnte nicht aktualisiert werden: " + (j.router.error || ""));
  });

  document.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]");
    if (f.id === "u-faxsend") {
      const m = $("#m-faxsend");
      btn.disabled = true;
      showMsg(m, true, "PDF wird umgerechnet …");
      let j;
      try {
        const r = await fetch("/api/vmapps/fax/send", { method: "POST", body: new FormData(f), headers: { "X-Telrise-Request": "1" } });
        j = r.status === 413 ? { ok: false, error: "Datei zu groß." } : await r.json();
      } catch (err) { j = { ok: false, error: err.message }; }
      btn.disabled = false;
      if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
      f.reset();
      await load();
      showMsg($("#m-faxsend"), true, `Fax an ${j.job.to} (${j.job.pages} Seite${j.job.pages === 1 ? "" : "n"}) wird gesendet.`);
    } else if (f.dataset.pool) {
      const pool = f.dataset.pool;
      const speed = [...f.querySelectorAll("tbody tr")].filter(tr => tr.querySelector("[name=sd-number]")).map(tr => ({
        number: tr.querySelector("[name=sd-number]").value.trim(), label: tr.querySelector("[name=sd-label]").value.trim(),
        art: tr.querySelector("[data-taste]")?.dataset.art || tr.querySelector("[name=sd-art]")?.value || undefined,
        taste: +tr.querySelector("[data-taste]")?.dataset.taste || +tr.querySelector("[data-mt]")?.dataset.mt || undefined }))
        .filter(s => s.number);
      btn.disabled = true;
      const j = await api(`/api/phonebook/speeddials/${encodeURIComponent(pool)}`, { method: "PUT", body: JSON.stringify({ speed, restart: true }) });
      btn.disabled = false;
      if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
      await load();
      showMsg(document.querySelector(`form[data-pool="${CSS.escape(pool)}"] .msg`), true, `${speed.length} Kurzwahl(en) gespeichert, das Telefon startet neu.`);
    } else if (f.dataset.ve) {
      const nr = f.dataset.ve;
      btn.disabled = true;
      const j = await api(`/api/voicemail/mein/${nr}`, { method: "PUT", body: JSON.stringify({ eingeschaltet: f.eingeschaltet.checked,
        sekunden: f.sekunden.value, email: f.email.value.trim(), pin: f.pin.value }) });
      btn.disabled = false;
      if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
      await load();
      showMsg(document.querySelector(`form[data-ve="${nr}"] .msg`), !j.warnung, j.warnung || "Gespeichert.");
    } else if (f.id === "u-pbadd") {
      btn.disabled = true;
      const j = await api("/api/phonebook/entries", { method: "POST", body: JSON.stringify({ number: f.number.value, name: f.name.value }) });
      btn.disabled = false;
      if (!j.ok) { showMsg($("#m-pbadd"), false, j.error || "Fehler"); return; }
      f.reset();
      await load();
      showMsg($("#m-pbadd"), true, "Eingetragen.");
    }
  });

  load();
})();
