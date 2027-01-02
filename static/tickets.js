// Tab „Support-Tickets“ (Server: support_tickets.py): Tickets an den Support schreiben, mit Protokollen und Bildschirmfotos.
// Texte und Namen in Tickets kommen von anderen: nur über esc().
(() => {
  const karte = $("#tickets-card");
  const ZUSTAND = { offen: ["warn", "beim Support"], wartet: ["ok", "Antwort da"], erledigt: ["neutral", "erledigt"] };
  const ART = { frage: "Frage", fehler: "Fehler", wunsch: "Wunsch" };
  const MAX = 10, MB = 1048576;
  const offen = () => !$("#tab-tickets").hidden;
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
  const groesse = (n) => n > MB ? (n / MB).toFixed(1) + " MB" : Math.ceil(n / 1024) + " KB";
  const kannFoto = window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia;
  let S = null, T1 = null, ansicht = "liste", bilder = [], meldung = "";       // bilder: {datei, url} der angefangenen Nachricht

  const leeren = () => { bilder.forEach(b => b.url && URL.revokeObjectURL(b.url)); bilder = []; };

  function formular(neu) {
    return `<form id="f-ticket" class="body">
      ${neu ? `<div class="row"><div><label for="tk-betreff">Betreff</label><input id="tk-betreff" name="betreff" maxlength="150" required></div>
        <div><label for="tk-art">Art</label><select id="tk-art" name="art">${Object.entries(ART).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></div></div>` : ""}
      <label for="tk-text">${neu ? "Beschreibung" : "Ihre Antwort"}</label>
      <textarea id="tk-text" name="text" rows="7" style="width:100%;box-sizing:border-box;font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px" maxlength="20000" ${neu ? `required placeholder="Was ist passiert, wann, an welchem Gerät?"` : ""}></textarea>
      <label for="tk-datei">Bildschirmfotos und Dateien</label>
      <div class="actions" style="justify-content:flex-start"><input type="file" id="tk-datei" multiple>
        ${kannFoto ? `<button type="button" data-tk="foto">Bildschirmfoto aufnehmen</button>` : ""}</div>
      <div class="hint">Bilder lassen sich auch aus der Zwischenablage einfügen (Strg+V, am Mac ⌘V) oder hierher ziehen. Höchstens 10 Anhänge, 15 MB je Datei.</div>
      <div id="tk-bilder" style="display:flex;flex-wrap:wrap;gap:10px;margin:8px 0"></div>
      <details id="tk-protokolle"><summary>Protokolle mitschicken</summary>
        <div class="hint">Die letzten 2000 Zeilen je Dienst. Kennwörter und Schlüssel macht Telrise unkenntlich, Rufnummern, Namen und IP-Adressen stehen darin. „Ansehen“ zeigt, was geschickt wird.</div>
        ${["zustand", ...S.dienste].map(d => `<div style="display:flex;gap:10px;align-items:center;padding:2px 0"><label style="display:flex;gap:6px;align-items:center;margin:0;min-width:200px">
          <input type="checkbox" name="protokoll" value="${esc(d)}" style="width:auto">${d === "zustand" ? "Zustand aller Dienste" : `<span class="mono" translate="no">${esc(d)}</span>`}</label>
          <button type="button" class="small" data-tk="zeigen" data-d="${esc(d)}">Ansehen</button></div>`).join("")}
        <pre id="tk-vorschau" class="mono" hidden style="max-height:320px;overflow:auto;white-space:pre-wrap" translate="no"></pre></details>
      <div class="actions"><button class="primary" type="submit">${neu ? "Ticket abschicken" : "Antworten"}</button>
        ${!neu && T1.zustand !== "erledigt" ? `<button type="button" data-tk="erledigt">Ticket ist erledigt</button>` : ""}
        ${neu ? `<button type="button" data-tk="liste">Abbrechen</button>` : ""}</div><div class="msg"></div></form>`;
  }

  function anhaenge() {
    const z = $("#tk-bilder");
    if (z) z.innerHTML = bilder.map((b, i) => `<figure style="margin:0;max-width:180px">${b.url ? `<img src="${b.url}" alt="" style="max-width:180px;max-height:120px;border:1px solid var(--line);border-radius:6px">` : ""}
      <figcaption class="muted"><span translate="no">${esc(b.datei.name)}</span> (${groesse(b.datei.size)}) <button type="button" class="small" data-tk="bild-weg" data-i="${i}">Entfernen</button></figcaption></figure>`).join("");
  }
  function dazu(dateien) {
    for (const d of dateien) {
      if (bilder.length >= MAX || d.size > 15 * MB) { showMsg(karte.querySelector("#f-ticket .msg"), false, "Höchstens 10 Anhänge, 15 MB je Datei."); break; }
      bilder.push({ datei: d, url: /^image\/(png|jpeg|gif|webp)$/.test(d.type) ? URL.createObjectURL(d) : "" });
    }
    anhaenge();
  }

  function render() {
    zaehler();
    const kopf = `<h2>Support-Tickets</h2>${meldung ? `<div class="body"><div class="msg bad">${esc(meldung)}</div></div>` : ""}`;
    if (!S) { karte.innerHTML = kopf; return; }
    if (S.zustand === "gesperrt") { karte.innerHTML = `${kopf}<div class="body">Der Support nimmt von dieser Anlage keine Tickets an.</div>`; return; }
    if (!S.zustand || ansicht === "anmelden") {
      karte.innerHTML = `${kopf}<form id="f-tk-anmelden" class="body"><div class="hint">Mit Tickets erreichen Sie den Telrise-Support direkt von hier, auch mit Protokollen und Bildschirmfotos.
          Dafür muss der Support diese Anlage einmal freigeben. Name und E-Mail-Adresse gehen an <span class="mono" translate="no">${esc(S.server)}</span>, die Tickets ebenso.</div>
        <div class="row"><div><label for="tk-name">Name oder Firma</label><input id="tk-name" name="name" maxlength="80" required value="${esc(S.name)}"></div>
          <div><label for="tk-mail">E-Mail-Adresse für Antworten</label><input id="tk-mail" name="mail" type="email" maxlength="200" required value="${esc(S.mail)}"></div></div>
        <div class="actions"><button class="primary" type="submit">${S.zustand ? "Speichern" : "Beim Support anmelden"}</button>
          ${S.zustand ? `<button type="button" data-tk="liste">Abbrechen</button>` : ""}</div><div class="msg"></div></form>`;
      return;
    }
    if (S.zustand === "neu") {
      karte.innerHTML = `${kopf}<div class="body"><p>${badge("warn", "wartet auf Freigabe")} Der Support muss diese Anlage noch freigeben. Danach lassen sich hier Tickets schreiben.</p>
        <button type="button" data-tk="anmelden">Name und E-Mail-Adresse ändern</button></div>`;
      return;
    }
    if (ansicht === "neu") { karte.innerHTML = `<h2>Neues Ticket</h2>${formular(true)}`; anhaenge(); return; }
    if (ansicht === "eins" && T1) {
      karte.innerHTML = `<h2><span translate="no">#${T1.nr} ${esc(T1.betreff)}</span></h2><div class="body">
        <p><button type="button" class="small" data-tk="liste">Zurück</button> ${badge(...ZUSTAND[T1.zustand])}</p>
        ${T1.beitraege.map(b => `<div style="border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin:10px 0;${b.von === "support" ? "margin-left:28px;border-color:var(--accent)" : ""}">
          <div class="muted">${b.von === "support" ? badge("ok", "Support") : ""} <span translate="no">${esc(b.name)}</span> · ${esc(zeit(b.zeit))}</div>
          <div style="white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0" translate="no">${esc(b.text)}</div>
          <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">${b.anhaenge.map(a => a.typ.startsWith("image/")
            ? `<a href="/api/tickets/anhang/${esc(a.id)}" target="_blank" rel="noopener"><img src="/api/tickets/anhang/${esc(a.id)}" alt="${esc(a.name)}" style="max-width:220px;max-height:160px;border:1px solid var(--line);border-radius:6px"></a>`
            : `<a href="/api/tickets/anhang/${esc(a.id)}" download="${esc(a.name)}" translate="no">${esc(a.name)} (${groesse(a.groesse)})</a>`).join("")}</div></div>`).join("")}
        </div>${formular(false)}`;
      anhaenge();
      return;
    }
    karte.innerHTML = `${kopf}<div class="body"><button type="button" class="primary" data-tk="neu">Neues Ticket</button>
        <button type="button" data-tk="anmelden">Name und E-Mail-Adresse ändern</button></div>
      <table><thead><tr><th>Nr.</th><th>Betreff</th><th>Art</th><th>Stand</th><th>Geändert</th><th></th></tr></thead><tbody>
      ${S.tickets.map(t => `<tr><td>#${t.nr}</td><td translate="no">${t.neu ? `<b>${esc(t.betreff)}</b>` : esc(t.betreff)}</td><td>${ART[t.art] || ""}</td>
        <td>${badge(...(ZUSTAND[t.zustand] || ["neutral", t.zustand]))} ${t.neu ? badge("bad", "neu") : ""}</td><td>${esc(zeit(t.geaendert))}</td>
        <td><button type="button" class="small" data-tk="eins" data-nr="${t.nr}">Öffnen</button></td></tr>`).join("") || `<tr><td class="empty" colspan="6">Noch keine Tickets.</td></tr>`}</tbody></table>
      <div class="body hint">Anhänge löscht der Support-Server 90 Tage, nachdem ein Ticket erledigt ist.</div>`;
  }

  // ungelesene Antworten am Reiter
  function zaehler() {
    const k = document.querySelector('nav.tabs button[data-tab="tickets"]');
    if (!k) return;
    let z = k.querySelector(".badge");
    const n = S ? S.tickets.filter(t => t.neu).length : 0;
    if (!n) { if (z) z.remove(); return; }
    if (!z) { z = document.createElement("span"); z.className = "badge bad"; z.style.cssText = "margin-left:6px;pointer-events:none"; k.append(z); }
    z.textContent = n;
  }

  async function laden(frisch) {
    const j = await api("/api/tickets" + (frisch ? "?frisch=1" : ""));
    if (j.ok) { S = j; meldung = ""; } else meldung = j.error || "Fehler";
    if (j.ok ? j.moeglich : j.error && !/^HTTP/.test(j.error)) window.tabZeigen("tab-tickets");
    if (ansicht === "liste" || !S) render(); else zaehler();
  }
  async function eins(nr) {
    const j = await api("/api/tickets/" + nr);
    if (!j.ok) {
      ansicht = "liste";
      if (j.weg) await laden(true);           // vom Support gelöscht: auch hier aus der Liste
      meldung = j.weg ? "Der Support hat dieses Ticket gelöscht." : j.error || "Fehler";
      render(); return;
    }
    T1 = j.ticket; ansicht = "eins"; leeren();
    const t = S.tickets.find(x => x.nr === nr); if (t) t.neu = 0;
    render();
  }

  async function foto() {
    let strom;
    try { strom = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false }); } catch { return; }     // abgebrochen
    try {
      const v = document.createElement("video");
      v.muted = true; v.srcObject = strom;
      await v.play();
      await new Promise(r => setTimeout(r, 400));             // der Auswahldialog ist dann vom Bild verschwunden
      const c = document.createElement("canvas");
      c.width = v.videoWidth; c.height = v.videoHeight;
      c.getContext("2d").drawImage(v, 0, 0);
      const b = await new Promise(r => c.toBlob(r, "image/png"));
      if (b) dazu([new File([b], `bildschirmfoto-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.png`, { type: "image/png" })]);
    } finally { strom.getTracks().forEach(t => t.stop()); }
  }

  async function senden(f, zustand) {
    const msg = f.querySelector(".msg"), knoepfe = f.querySelectorAll(".actions button"), d = new FormData(), neu = ansicht === "neu";
    d.append("daten", JSON.stringify({ betreff: f.betreff ? f.betreff.value : "", art: f.art ? f.art.value : "", text: f.text.value, zustand,
      protokolle: [...f.querySelectorAll("[name=protokoll]:checked")].map(x => x.value) }));
    bilder.forEach(b => d.append("datei", b.datei, b.datei.name));
    knoepfe.forEach(b => { b.disabled = true; }); showMsg(msg, true, "Wird geschickt …");
    let j;
    try { j = await (await fetch("/api/tickets" + (neu ? "" : "/" + T1.nr), { method: "POST", headers: { "X-Telrise-Request": "1" }, body: d })).json(); }
    catch { j = { ok: false, error: "telrise ist nicht erreichbar." }; }
    knoepfe.forEach(b => { b.disabled = false; });
    if (!j.ok) { showMsg(msg, false, j.error || "Fehler"); return; }
    await laden(true); await eins(j.nr);
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-tk]");
    if (!b) return;
    const was = b.dataset.tk;
    if (was === "liste") { leeren(); ansicht = "liste"; meldung = ""; render(); laden(true); }
    else if (was === "neu" || was === "anmelden") { leeren(); ansicht = was; meldung = ""; render(); }
    else if (was === "eins") eins(+b.dataset.nr);
    else if (was === "foto") foto();
    else if (was === "bild-weg") { const [x] = bilder.splice(+b.dataset.i, 1); if (x && x.url) URL.revokeObjectURL(x.url); anhaenge(); }
    else if (was === "erledigt") senden(b.closest("form"), "erledigt");
    else if (was === "zeigen") {
      b.disabled = true;
      const j = await api("/api/tickets/protokoll/" + b.dataset.d), v = $("#tk-vorschau");
      b.disabled = false;
      if (v) { v.hidden = false; v.textContent = j.ok ? j.text : j.error; v.scrollTop = v.scrollHeight; }
    }
  });
  karte.addEventListener("change", (e) => { if (e.target.id === "tk-datei") { dazu([...e.target.files]); e.target.value = ""; } });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (e.target.id === "f-ticket") { senden(e.target, ""); return; }
    const f = e.target, k = f.querySelector("button[type=submit]");
    k.disabled = true;
    const j = await api("/api/tickets/anmelden", { method: "POST", body: JSON.stringify({ name: f.elements.name.value, mail: f.mail.value, sprache: document.documentElement.lang }) });
    k.disabled = false;
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    S = j; ansicht = "liste"; render();
  });
  addEventListener("paste", (e) => {
    if (!offen() || !$("#f-ticket")) return;
    const d = [...(e.clipboardData ? e.clipboardData.files : [])];
    if (d.length) { e.preventDefault(); dazu(d); }
  });
  karte.addEventListener("dragover", (e) => { if ($("#f-ticket")) e.preventDefault(); });
  karte.addEventListener("drop", (e) => { if ($("#f-ticket") && e.dataTransfer.files.length) { e.preventDefault(); dazu([...e.dataTransfer.files]); } });

  laden();
  let takt = 0;                               // Tab offen: jede Minute, sonst alle fünf
  setInterval(() => { if (!document.hidden && S && S.zustand && (++takt % 5 === 0 || offen())) laden(offen()); }, 60000);
  addEventListener("hashchange", () => { if (location.hash === "#tickets" && ansicht === "liste") laden(true); });
})();
