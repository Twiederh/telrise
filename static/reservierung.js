// Konferenz reservieren: Tab „Reservierungen“ (Administrator) und Karte auf der Benutzerseite /me. Server: reservierung.py.
// Titel stammen von Benutzern: nur über esc().
(() => {
  const karte = document.getElementById("reservierung-card");
  if (!karte) return;
  const e = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { weekday: "short", dateStyle: undefined, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const lokal = (d) => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  let R = null;
  async function ruf(url, methode, b) {
    const r = await fetch(url, methode ? { method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) } : {});
    try { return await r.json(); } catch { return { ok: false, error: `HTTP ${r.status}` }; }
  }
  const raumName = (nr) => { const r = R.raeume.find(x => x.nummer === nr); return r ? `${r.name} (${nr})` : nr; };

  const STAND = { gesendet: "Link per E-Mail geschickt", unterwegs: "E-Mail ist unterwegs", fehler: "E-Mail nicht verschickt, Link bitte selbst weitergeben" };
  const moderatoren = (r) => !r.moderatoren ? "" : `<details data-res-mod="${e(r.id)}"><summary>Moderatoren (${r.moderatoren.length})</summary>
      ${r.moderatoren.map((m, i) => `<div style="margin:6px 0">${e(m.name)}${m.ich ? ' <span class="muted">(lädt ein)</span>' : ""}<br><span class="muted">${e(m.mail || "keine E-Mail-Adresse")}${STAND[m.stand] ? ` · ${STAND[m.stand]}` : ""}</span><br>
        ${m.link ? `<button type="button" class="small" data-res-mlink="${i}">Moderator-Link kopieren</button>` : ""} ${m.ich ? "" : `<button type="button" class="small danger" data-res-mweg="${i}">Entfernen</button>`}</div>`).join("")}
      <div class="row"><div><label>Name</label><input data-res-mname maxlength="40"></div><div><label>E-Mail</label><input data-res-mmail type="email" maxlength="254"></div></div>
      <button type="button" class="small" data-res-mneu="1">Co-Moderator hinzufügen</button> <span class="muted" role="status"></span>
      <div class="hint">Jeder Moderator hat einen eigenen Link. Im Kalendereintrag steht nur der Link für Teilnehmer. Wer entfernt wird, dessen Link gilt nicht mehr.</div></details>`;

  function zeigen() {
    const von = new Date(Math.ceil(Date.now() / 1800000) * 1800000);
    karte.innerHTML = `<h2>Konferenz reservieren</h2><div class="body">
      <div class="hint">Die Reservierung hält einen Raum der Audio- oder Videobrücke frei und liefert einen Kalendereintrag zum Verschicken. Zum Beginn ruft die Anlage
        die eingetragenen Nummern an; mit der Taste 1 ist man in der Konferenz.
        Mit der Mac-App stehen die Räume auch im Apple-Kalender unter „Videoanruf“; die Zeit gilt dann laut Kalender, der Raum ist dadurch nicht gegen andere gesperrt.</div>
      ${R.raeume.length ? `<form id="f-res"><div class="row">
        <div><label>Raum</label><select name="raum">${R.raeume.map(r => `<option value="${e(r.nummer)}">${r.webinar ? "Webinar" : r.art === "video" ? "Video" : "Audio"}: ${e(r.name)} (${e(r.nummer)})</option>`).join("")}</select></div>
        <div><label>Titel</label><input name="titel" maxlength="120" placeholder="Besprechung"></div></div>
        <div class="row"><div><label>Beginn</label><input name="beginn" type="datetime-local" required value="${lokal(von)}"></div>
          <div><label>Ende</label><input name="ende" type="datetime-local" required value="${lokal(new Date(+von + 3600000))}"></div></div>
        <div class="row"><div><label>Zum Beginn anrufen (Nummern, mit Komma getrennt)</label><input name="anwahl" placeholder="21, 0171 1234567"></div>
          <div><label>über den Anschluss</label><select name="absender">${R.anschluesse.map(a => `<option value="${e(a.nummer)}">${e(a.nummer)} ${e(a.name)}</option>`).join("")}</select></div></div>
        <div class="actions"><button class="primary" type="submit">Reservieren</button></div><div class="msg"></div></form>` : "<p>Noch kein Raum zum Reservieren.</p>"}</div>
      <table><thead><tr><th>Beginn</th><th>Ende</th><th>Raum</th><th>Titel</th><th></th></tr></thead><tbody>
      ${R.liste.map(r => `<tr><td>${r.beginn ? e(zeit(r.beginn)) : r.kalender ? e(zeit(r.kalender)) : '<span class="muted">laut Kalender</span>'}</td><td>${r.beginn ? e(zeit(r.ende)) : ""}</td><td>${e(raumName(r.raum))}</td><td>${r.id ? e(r.titel) : '<span class="muted">belegt</span>'}
        ${r.anwahl && r.anwahl.length ? `<br><span class="muted">ruft an: ${e(r.anwahl.join(", "))}</span>` : ""}${moderatoren(r)}</td>
        <td style="white-space:nowrap">${r.id ? `${r.beginn ? `<a class="small" href="/api/reservierung/${e(r.id)}.ics">Kalendereintrag</a>` : ""}
          <button type="button" class="small" data-res-text="${e(r.id)}">Text kopieren</button> <button type="button" class="small danger" data-res-weg="${e(r.id)}">Löschen</button>` : ""}</td></tr>`).join("")
        || '<tr><td class="empty" colspan="5">Keine Reservierungen.</td></tr>'}</tbody></table>
      ${R.anschluesse.length ? `<div class="body"><h3>Automatisch einwählen</h3><div class="hint">Steht eine reservierte Konferenz im Kalender eines Anschlusses (Karte Besetztanzeige), ruft
        die Anlage ihn zum Beginn an. Es gilt die Zeit im Kalender.</div>${R.anschluesse.map(a => `<label style="font-weight:normal;display:block">
        <input type="checkbox" data-res-auto="${e(a.nummer)}" ${a.auto ? "checked" : ""}> ${e(a.nummer)} ${e(a.name)}</label>`).join("")}</div>` : ""}
      ${R.admin && R.raeume.length ? `<div class="body"><h3>Für Benutzer freigegeben</h3><div class="hint">Diese Räume dürfen alle Benutzer reservieren. Die Einladung enthält die PIN des Raums.</div>
        ${R.raeume.map(r => `<label style="font-weight:normal;display:block"><input type="checkbox" data-res-frei="${e(r.nummer)}" ${r.frei ? "checked" : ""}> ${e(raumName(r.nummer))} ${r.pin ? "(mit PIN)" : ""}</label>`).join("")}</div>` : ""}`;
  }
  async function laden() {
    const j = await ruf("/api/reservierung");
    if (!j.ok) { karte.hidden = true; return; }
    R = j; karte.hidden = !j.admin && !j.raeume.length; zeigen();
  }
  karte.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target, iso = (n) => new Date(f[n].value).toISOString();
    const j = await ruf("/api/reservierung", "POST", { raum: f.raum.value, titel: f.titel.value, beginn: iso("beginn"), ende: iso("ende"),
      anwahl: f.anwahl.value.split(/[,;]/).map(s => s.trim()).filter(Boolean), absender: f.absender.value });
    if (!j.ok) { const m = f.querySelector(".msg"); m.textContent = j.error || "Fehler"; m.className = "msg bad"; m.style.display = "block"; return; }
    await laden();
    location.href = `/api/reservierung/${j.id}.ics`;
  });
  /** Co-Moderatoren ersetzen; die Karte bleibt offen */
  async function moderatorenSetzen(kasten, r, neu) {
    const j = await ruf(`/api/reservierung/${r.id}/moderatoren`, "PUT", { moderatoren: neu.map(m => ({ name: m.name, mail: m.mail })) });
    if (!j.ok) { kasten.querySelector("[role=status]").textContent = j.error || "Fehler"; return; }
    r.moderatoren = j.moderatoren; zeigen(); karte.querySelector(`[data-res-mod="${r.id}"]`).open = true;
  }
  karte.addEventListener("click", async (ev) => {
    const d = ev.target.dataset, kasten = ev.target.closest("[data-res-mod]"), w = kasten && R.liste.find(r => r.id === kasten.dataset.resMod);
    if (d.resMlink) { await navigator.clipboard.writeText(w.moderatoren[d.resMlink].link); ev.target.textContent = "Kopiert"; return; }
    if (d.resMweg) { await moderatorenSetzen(kasten, w, w.moderatoren.filter((m, i) => !m.ich && i !== +d.resMweg)); return; }
    if (d.resMneu) {
      ev.target.disabled = true;
      await moderatorenSetzen(kasten, w, [...w.moderatoren.filter(m => !m.ich), { name: kasten.querySelector("[data-res-mname]").value, mail: kasten.querySelector("[data-res-mmail]").value }]);
      ev.target.disabled = false; return;
    }
    if (d.resWeg) { if (confirm("Reservierung löschen? Der Kalendereintrag bleibt bestehen.")) { await ruf(`/api/reservierung/${d.resWeg}`, "DELETE"); await laden(); } }
    else if (d.resText) { await navigator.clipboard.writeText(R.liste.find(r => r.id === d.resText).text); ev.target.textContent = "Kopiert"; }
  });
  karte.addEventListener("change", async (ev) => {
    const d = ev.target.dataset;
    let j = null;
    if (d.resAuto) j = await ruf(`/api/reservierung/auto/${d.resAuto}`, "PUT", { an: ev.target.checked });
    else if (d.resFrei) j = await ruf("/api/reservierung/raeume", "PUT", { raeume: [...karte.querySelectorAll("[data-res-frei]:checked")].map(c => c.dataset.resFrei) });
    if (j && !j.ok) { alert(j.error || "Fehler"); await laden(); }
  });
  laden();
})();
