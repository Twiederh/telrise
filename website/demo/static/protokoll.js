// Tab „Protokolle“ (nur ohne CME): KI-Bot in laufende Audio- und Videokonferenzen schicken, Protokolle ansehen, Einstellung.
// Server: protokoll.py (/api/protokoll…). Namen, Abschriften und Protokolle stammen aus Gesprächen: nur über esc().
(() => {
  const karte = document.getElementById("protokoll-card");
  if (!karte) return;
  const offen = () => location.hash === "#protokoll";
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
  const NAME = { claude: "Claude (Anthropic)", openai: "OpenAI", gemini: "Google Gemini" };
  const ZUSTAND = { abschrift: ["neutral", "Abschrift läuft"], zusammenfassen: ["neutral", "wird geschrieben"], fertig: ["ok", "fertig"], fehler: ["bad", "Fehler"] };
  let P = null, eines = null, laeuft = false;

  function zeigen() {
    const e = P.einstellung;
    karte.innerHTML = `<h2>KI-Protokoll</h2><div class="body"><div class="hint">Ein Bot schreibt in einer laufenden Konferenz mit und erstellt danach das
        Protokoll: Zusammenfassung, Beschlüsse, Aufgaben. Vorher hören alle eine Ansage; wer nicht einverstanden ist, muss das sagen können.
        Am Telefon schaltet ihn in Audiokonferenzen die Taste <span class="mono">8</span> ein und aus, in Videokonferenzen <span class="mono">*3</span>.
        Die Abschrift entsteht auf diesem Server (whisper), <b>der Text der Abschrift geht an den gewählten Anbieter</b>. Die Tonaufnahme wird danach gelöscht.</div>
        ${P.fehlt ? `<p>${badge("bad", "nicht bereit")} ${esc(P.fehlt)}</p>` : ""}</div>
      <h2>Laufende Konferenzen</h2>
      <table><thead><tr><th>Konferenz</th><th>Teilnehmer</th><th>KI-Protokoll</th><th></th></tr></thead><tbody>
      ${P.konferenzen.map(k => `<tr><td>${esc(k.name)}</td><td>${esc(k.teilnehmer)}</td><td>${k.protokoll ? badge("ok", "läuft") : badge("neutral", "aus")}</td>
        <td><button type="button" class="small ${k.protokoll ? "danger" : "primary"}" data-pk-bot="${esc(k.kennung)}" data-an="${k.protokoll ? "" : "1"}"
          ${P.fehlt && !k.protokoll ? "disabled" : ""}>${k.protokoll ? "Beenden" : "Bot dazuholen"}</button></td></tr>`).join("")
        || `<tr><td class="empty" colspan="4">Zurzeit keine.</td></tr>`}</tbody></table>
      <h2>Protokolle</h2>
      <table><thead><tr><th>Beginn</th><th>Konferenz</th><th>Dauer</th><th>Teilnehmer</th><th>Stand</th><th></th></tr></thead><tbody>
      ${P.protokolle.map(d => `<tr><td>${esc(zeit(d.beginn))}</td><td>${esc(d.raum)}</td><td>${esc(Math.max(1, Math.round((d.ende - d.beginn) / 60)))} min</td>
        <td>${esc((d.teilnehmer || []).join(", "))}</td><td>${badge(...(ZUSTAND[d.zustand] || ["neutral", d.zustand]))} ${d.mail ? "per Mail verschickt" : ""}
          ${d.fehler ? `<br><span class="bad-text">${esc(d.fehler)}</span>` : ""}</td>
        <td style="white-space:nowrap"><button type="button" class="small" data-pk-zeigen="${esc(d.id)}">Ansehen</button>
          <button type="button" class="small" data-pk-neu="${esc(d.id)}">Neu schreiben</button>
          <button type="button" class="small danger" data-pk-weg="${esc(d.id)}">Löschen</button></td></tr>`).join("")
        || `<tr><td class="empty" colspan="6">Noch keine Protokolle.</td></tr>`}</tbody></table>
      ${eines ? `<div class="body"><h3>${esc(eines.raum)}, ${esc(zeit(eines.beginn))}</h3>
        <pre style="white-space:pre-wrap;font:inherit">${esc(eines.protokoll || "Noch kein Protokoll.")}</pre>
        <details><summary>Abschrift</summary><pre class="mono" style="white-space:pre-wrap">${esc(eines.abschrift || "–")}</pre></details>
        <button type="button" class="small" data-pk-zu>Schließen</button></div>` : ""}
      <h2>Einstellung</h2><form id="f-protokoll" class="body">
        <div class="row"><div><label>Sprachmodell</label><select name="anbieter">${Object.keys(NAME).map(a =>
            `<option value="${a}" ${a === e.anbieter ? "selected" : ""}>${NAME[a]}</option>`).join("")}</select></div>
          <div><label>Modell-ID</label><input name="modell_id" class="mono" maxlength="100" value="${esc(e.modell_id)}" placeholder="${esc(e.standard_modell[e.anbieter] || "Textmodell des Anbieters")}"></div>
          <div><label>API-Schlüssel</label><input name="schluessel" type="password" autocomplete="off" placeholder="${schluesselText(e, e.anbieter)}">
            <div class="muted">OpenAI und Gemini: derselbe Schlüssel wie beim KI-Assistenten, einmal eintragen genügt.</div></div></div>
        <div class="row"><div><label>Protokoll per Mail an (mit Komma getrennt)</label><input name="mail" value="${esc(e.mail)}"></div>
          <div><label>Protokolle löschen nach Tagen (0 = nie)</label><input name="tage" type="number" min="0" max="3650" value="${esc(e.tage)}"></div></div>
        <label>Eigene Vorgaben (Aufbau, Stil)</label><textarea name="anweisung" rows="3" maxlength="4000">${esc(e.anweisung)}</textarea>
        <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div></form>`;
  }

  function schluesselText(e, a) { return e.schluessel[a] ? "gesetzt, leer = unverändert" : "fehlt"; }

  async function laden(zwingend) {
    if (laeuft || !offen() || document.hidden) return;
    laeuft = true;
    try {
      const j = await api("/api/protokoll");
      if (!j.ok) { karte.innerHTML = `<h2>KI-Protokoll</h2><div class="body bad-text">${esc(j.error || "Fehler")}</div>`; return; }
      P = j;
      const f = document.getElementById("f-protokoll");            // eine angefangene Eingabe nie überschreiben
      if (zwingend || !f || !f.dataset.offen) zeigen();
    } finally { laeuft = false; }
  }
  karte.addEventListener("input", (e) => {
    const f = e.target.closest("form");
    if (f) f.dataset.offen = "1";
    if (e.target.name === "anbieter") {
      const a = e.target.value;
      f.modell_id.value = ""; f.modell_id.placeholder = P.einstellung.standard_modell[a] || "Textmodell des Anbieters";
      f.schluessel.placeholder = schluesselText(P.einstellung, a);
    }
  });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, w = Object.fromEntries(new FormData(f));
    const j = await api("/api/protokoll", { method: "PUT", body: JSON.stringify(w) });
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    await laden(true);
    showMsg(karte.querySelector("#f-protokoll .msg"), true, "Gespeichert.");
  });
  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button"), d = b && b.dataset;
    if (!d) return;
    let j = null;
    if (d.pkBot) j = await api("/api/protokoll/bot", { method: "POST", body: JSON.stringify({ kennung: d.pkBot, an: !!d.an }) });
    else if (d.pkZeigen) { const x = await api(`/api/protokoll/${encodeURIComponent(d.pkZeigen)}`); if (x.ok) eines = x; j = x; }
    else if (d.pkNeu) j = await api(`/api/protokoll/${encodeURIComponent(d.pkNeu)}`, { method: "POST", body: "{}" });
    else if (d.pkWeg) { if (!confirm("Protokoll und Abschrift löschen?")) return; j = await api(`/api/protokoll/${encodeURIComponent(d.pkWeg)}`, { method: "DELETE" }); }
    else if (b.hasAttribute("data-pk-zu")) { eines = null; zeigen(); return; }
    else return;
    if (!j.ok) alert(j.error || "Fehler");
    await laden(true);
  });
  window.addEventListener("hashchange", () => laden(true));
  setInterval(() => laden(false), 5000);
  laden(true);
})();
