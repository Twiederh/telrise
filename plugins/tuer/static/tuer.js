// Tab des Plugins Türöffner: Türklingeln und ihr Schalter in Home Assistant. Server: ../__init__.py.
// Helfer aus anlage.js (esc, api, badge, showMsg). Lädt erst beim Öffnen.
(() => {
  const karte = document.getElementById("plugin-tuer-card");
  if (!karte) return;
  const SEITE = [["ohne_video", "an Telefonen ohne Video"], ["alle", "an allen Cisco 88xx (verdeckt das Video)"], ["nie", "nie"]];
  let D = null, T = [], E = [];
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
  const feld = (name, wert, titel, mehr = "") => `<div class="field"><label>${titel}</label><input name="${name}" value="${esc(wert || "")}" ${mehr}></div>`;

  const tuer = (t, i) => `<fieldset data-tuer="${i}" style="border:1px solid var(--line);border-radius:8px;margin:0 0 12px;padding:12px">
    <div class="row">${feld("name", t.name, "Name", 'required maxlength="30" placeholder="Haustür"')}
      <div class="field"><label>Anschluss der Türklingel</label><select name="nummer" required><option value="">wählen</option>
        ${D.anschluesse.map(a => `<option value="${esc(a.nummer)}" ${a.nummer === t.nummer ? "selected" : ""}>${esc(a.nummer)} ${esc(a.name)}</option>`).join("")}</select></div>
      ${feld("entitaet", t.entitaet, "Schloss oder Schalter in Home Assistant", 'required list="tuer-ha" placeholder="lock.haustuer"')}</div>
    <div class="row">${feld("bild_url", t.bild_url, "Standbild der Kamera", 'placeholder="https://192.0.2.10/snapshot/view0.jpg"')}
      ${feld("bild_user", t.bild_user, "Benutzer der Kamera", 'autocomplete="off"')}
      ${feld("bild_kennwort_neu", "", "Kennwort der Kamera", `type="password" autocomplete="new-password" placeholder="${t.bild_kennwort ? "gesetzt, leer = unverändert" : ""}"`)}</div>
    <div class="row"><div class="field"><label>Seite mit „Tür öffnen“ beim Annehmen zeigen</label><select name="seite">
      ${SEITE.map(([k, v]) => `<option value="${k}" ${k === (t.seite || "ohne_video") ? "selected" : ""}>${v}</option>`).join("")}</select></div></div>
    <label class="check"><input type="checkbox" name="code" ${t.code ? "checked" : ""}> ${esc(D.code)} im Gespräch gibt die Tür frei (an jedem Telefon und in den Apps)</label>
    <div class="actions">${t.id && t.bild_url ? `<button class="small" type="button" data-bild="${esc(t.id)}">Bild ansehen</button>` : ""}
      <button class="small danger" type="button" data-weg="${i}">Entfernen</button></div><div data-bildplatz></div></fieldset>`;

  function malen() {
    karte.innerHTML = `<h2>Türöffner</h2><form class="body" autocomplete="off">
      <div class="hint">Wer mit der Türklingel spricht, gibt am Telefon die Tür frei. Cisco 88xx zeigen dafür nach dem Annehmen eine Seite mit dem Softkey
        „Tür öffnen“ und, wenn eingetragen, dem Bild der Kamera; sie steht im Gespräch auch unter „Dienste“. Eine feste Taste legst du im Tab
        Cisco-Telefone als Art „Tür öffnen“ in eine Leitungsvorlage. Ohne Gespräch mit der Türklingel öffnet nichts davon.</div>
      ${T.map(tuer).join("") || '<div class="muted">Noch keine Tür.</div>'}
      <datalist id="tuer-ha">${E.map(e => `<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("")}</datalist>
      <div class="actions"><button class="small" type="button" data-neu="1">Tür hinzufügen</button></div>
      <h3>Home Assistant</h3><div class="hint">Gilt auch für KI-Empfang und KI-Assistent.</div>
      <div class="row">${feld("ha_url", D.ha_url, "Adresse", 'placeholder="http://homeassistant.local:8123"')}
        ${feld("ha_token", "", "Langlebiger Zugangstoken", `type="password" autocomplete="new-password" placeholder="${D.ha_token ? "gesetzt, leer = unverändert" : ""}"`)}</div>
      <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div></form>
      <h2>Zuletzt</h2><table><thead><tr><th>Zeit</th><th>Tür</th><th>Von</th><th>Ergebnis</th></tr></thead><tbody>
      ${D.letzte.map(l => `<tr><td>${esc(zeit(l.zeit))}</td><td>${esc(l.tuer)}</td><td>${esc(l.wer)}</td><td>${l.ok ? badge(true, "freigegeben") : badge(false, l.text)}</td></tr>`).join("")
        || '<tr><td colspan="4" class="empty">Seit dem letzten Start noch nichts.</td></tr>'}</tbody></table>`;
  }

  function merken() {                     // Eingaben behalten, bevor neu gemalt wird
    const f = karte.querySelector("form");
    f.querySelectorAll("[data-tuer]").forEach(z => {
      const t = T[+z.dataset.tuer];
      z.querySelectorAll("[name]").forEach(x => { t[x.name] = x.type === "checkbox" ? x.checked : x.value; });
    });
    D.ha_url = f.ha_url.value;
  }
  const uebernehmen = (r) => { D = r; T = r.tueren.map(t => ({ ...t })); malen(); };

  async function laden() {
    if (location.hash !== "#plugin-tuer" || D) return;
    karte.innerHTML = '<h2>Türöffner</h2><div class="body">Lädt …</div>';
    const r = await api("/api/plugin/tuer/");
    if (!r.ok) { karte.innerHTML = `<h2>Türöffner</h2><div class="body"><span class="bad-text">${esc(r.error || "Fehler beim Laden")}</span></div>`; return; }
    uebernehmen(r);
    entitaeten();
  }
  async function entitaeten() {
    if (!D.ha_token) return;
    const r = await api("/api/plugin/tuer/entitaeten"), dl = document.getElementById("tuer-ha");
    if (!r.ok) { showMsg(karte.querySelector("form .msg"), false, r.error || "Home Assistant antwortet nicht."); return; }
    E = r.entitaeten;
    if (dl) dl.innerHTML = E.map(e => `<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("");
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.neu) { merken(); T.push({ code: true }); malen(); }
    else if (b.dataset.weg) { merken(); T.splice(+b.dataset.weg, 1); malen(); }
    else if (b.dataset.bild) {
      const platz = b.closest("fieldset").querySelector("[data-bildplatz]");
      platz.textContent = "Lädt …";
      const r = await fetch(`/api/plugin/tuer/${encodeURIComponent(b.dataset.bild)}/bild?${Date.now()}`);
      if (r.ok) { const i = new Image(); i.src = URL.createObjectURL(await r.blob()); i.alt = "Bild der Kamera"; platz.replaceChildren(i); }
      else platz.innerHTML = `<span class="bad-text">${esc((await r.json().catch(() => ({}))).error || "Fehler")}</span>`;
    }
  });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, knopf = f.querySelector("[type=submit]");
    merken();
    knopf.disabled = true;
    try {
      const r = await api("/api/plugin/tuer/", { method: "PUT", body: JSON.stringify({ tueren: T, ha_url: f.ha_url.value, ha_token: f.ha_token.value }) });
      if (!r.ok) { showMsg(f.querySelector(".msg"), false, r.error || "Fehler"); return; }
      uebernehmen(r);
      showMsg(karte.querySelector("form .msg"), true, "Gespeichert.");
      entitaeten();
    } finally { knopf.disabled = false; }
  });
  addEventListener("hashchange", laden);
  laden();
})();
