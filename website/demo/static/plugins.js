// Karte „Plugins“ und „Sprachpakete“ im Tab Module. Server: plugins.py (GET /api/plugins, PUT /api/plugins/<id>, POST/DELETE …/datei).
// Helfer aus anlage.js (esc, api, badge, showMsg). Lädt erst beim Öffnen.
(() => {
  const karte = document.getElementById("plugins-card");
  if (!karte) return;
  let D = null, meldung = null, neuLaden = false;

  const zustand = (p) => p.fehler ? badge("bad", "Fehler") : badge(p.laeuft ? "ok" : "neutral", p.laeuft ? "an" : "aus");
  const zeile = (p) => `<tr><td><b>${esc(p.name)}</b> ${zustand(p)}
      ${p.beschreibung ? `<div class="hint">${esc(p.beschreibung)}</div>` : ""}
      ${p.art === "sprache" ? `<div class="hint">${p.texte} von ${D.texte} Texten übersetzt</div>${p.ansagen ? `<div class="hint">Mit Ansagen, wählbar unter <a href="#vmansagen">Voicemail-Ansagen</a></div>` : ""}` : ""}
      ${p.fehler ? `<div class="msg bad">${esc(p.fehler)}</div>` : ""}</td>
    <td>${esc(p.version)}${p.autor ? `<div class="muted">${esc(p.autor)}</div>` : ""}</td>
    <td><div class="actions">${p.tab ? `<a href="#${esc(p.tab)}">Einstellungen</a>` : ""}
      ${p.art ? `<button type="button" class="small ${p.an ? "" : "primary"}" data-plugin="${esc(p.id)}" data-an="${p.an ? "0" : "1"}">${p.an ? "Ausschalten" : "Einschalten"}</button>` : ""}
      ${p.eigen ? "" : `<button type="button" class="small danger" data-plugin-weg="${esc(p.id)}">Entfernen</button>`}</div></td></tr>`;
  const tabelle = (liste, leer) => `<table><thead><tr><th>Name</th><th>Version</th><th></th></tr></thead><tbody>
    ${liste.map(zeile).join("") || `<tr><td colspan="3" class="empty">${leer}</td></tr>`}</tbody></table>`;

  function malen() {
    karte.innerHTML = `<h2>Plugins</h2><div class="body">
        <div class="hint">Funktionen für besondere Fälle. Ausgeschaltet verschwinden sie aus Oberfläche und Wählplan, ihre Einstellungen bleiben.</div>
        ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}
        ${neuLaden ? '<div class="actions"><button type="button" class="primary" data-neu-laden="1">Seite neu laden</button></div>' : ""}</div>
      ${tabelle(D.plugins.filter(p => p.art !== "sprache"), "Keine Plugins.")}
      <h2>Sprachpakete</h2><div class="body"><div class="hint">Weitere Sprachen für Oberfläche, Mails, Cisco-Telefone und Voicemail-Ansagen. Deutsch und Englisch sind immer dabei.</div></div>
      ${tabelle(D.plugins.filter(p => p.art === "sprache"), "Keine Sprachpakete.")}
      <form class="body" style="border-top:1px solid var(--line)"><div class="row"><div><label>Plugin oder Sprachpaket (ZIP)</label>
        <input type="file" name="datei" accept=".zip" required></div></div>
        <div class="actions"><button type="submit">Hochladen</button></div>
        <div class="hint">Ein hochgeladenes Plugin ist zuerst aus. Mit zwei Servern bitte an beiden hochladen.</div><div class="msg"></div></form>`;
  }
  async function laden() {
    const r = await api("/api/plugins");
    if (!r.ok) { karte.innerHTML = `<h2>Plugins</h2><div class="body"><div class="msg bad">${esc(r.error || "Fehler beim Laden")}</div></div>`; return; }
    D = r;
    malen();
  }
  const fertig = (ok, text, neu = false) => { meldung = { ok, text }; neuLaden = neuLaden || neu; return laden(); };

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.neuLaden) { location.reload(); return; }
    const p = D.plugins.find(x => x.id === (b.dataset.plugin || b.dataset.pluginWeg));
    if (!p) return;
    if (b.dataset.pluginWeg) {
      if (!confirm(`${p.name} entfernen? Die Einstellungen bleiben erhalten.`)) return;
      b.disabled = true;
      const r = await api(`/api/plugins/datei/${encodeURIComponent(p.id)}`, { method: "DELETE" });
      await fertig(r.ok, r.ok ? `${p.name} ist entfernt.` : r.error || "Fehler", r.ok && p.laeuft);
      return;
    }
    const an = b.dataset.an === "1", senden = (mehr) => api(`/api/plugins/${encodeURIComponent(p.id)}`, { method: "PUT", body: JSON.stringify({ an, ...mehr }) });
    b.disabled = true;
    let r = await senden({});
    if (r.bestaetigen) {
      if (!confirm(r.error)) { b.disabled = false; return; }
      r = await senden({ bestaetigt: true });
    }
    if (r.ok && r.fehler) await fertig(false, `${p.name} startet nicht.`);
    else await fertig(r.ok, r.ok ? `${p.name} ist ${an ? "an" : "aus"}.${r.warnung ? " " + r.warnung : ""}` : r.error || "Fehler", r.ok);
  });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, knopf = f.querySelector("[type=submit]");
    knopf.disabled = true;
    try {
      const r = await (await fetch("/api/plugins/datei", { method: "POST", body: new FormData(f), headers: { "X-Telrise-Request": "1" } })).json();
      if (!r.ok) { showMsg(f.querySelector(".msg"), false, r.error || "Fehler"); return; }
      await fertig(true, `${r.name} ist hochgeladen.`);
    } catch { showMsg(f.querySelector(".msg"), false, "telrise ist nicht erreichbar."); } finally { knopf.disabled = false; }
  });
  const oeffnen = () => { if (location.hash === "#module" && !D) laden(); };
  addEventListener("hashchange", oeffnen);
  oeffnen();
})();
