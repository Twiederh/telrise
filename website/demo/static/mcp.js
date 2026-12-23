// Karte „Zugriff für KI-Assistenten“ im Tab Einstellungen (Server: mcp_web.py). Helfer aus anlage.js ($, esc, api, badge).
(() => {
  const karte = $("#mcp-card");
  if (!karte) return;
  let J = null, neu = "";
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";

  function render(meldung = "") {
    const befehl = `claude mcp add --transport http telrise ${location.origin}/mcp --header "Authorization: Bearer ${neu}"`;
    karte.innerHTML = `<h2>Zugriff für KI-Assistenten (MCP)</h2><div class="body">
      <div class="hint">Damit fragt ein Assistent wie Claude die Anlage ab oder ändert Einstellungen. Nur aus dem eigenen Netz.
        Kennwörter und PINs bekommt er nie zu sehen. Was er liest, geht an den Anbieter des Assistenten, auch Namen und Rufnummern.</div>
      ${neu ? `<div class="msg ok">Schlüssel angelegt. Er ist nur jetzt sichtbar.</div>
        <label>Einrichten in Claude Code (Befehl im Terminal)</label>
        <textarea class="mono" id="mcp-befehl" rows="3" readonly style="width:100%">${esc(befehl)}</textarea>
        <div class="actions"><button type="button" data-mcp="kopieren">Kopieren</button> <button type="button" data-mcp="fertig">Fertig</button></div>` : ""}
      ${meldung ? `<div class="msg bad">${esc(meldung)}</div>` : ""}</div>
      ${J.schluessel.length ? `<table><thead><tr><th>Name</th><th>Darf</th><th>Angelegt</th><th>Zuletzt benutzt</th><th></th></tr></thead><tbody>
        ${J.schluessel.map(s => `<tr><td>${esc(s.name)}</td><td>${s.aendern ? badge("warn", "lesen und ändern") : badge("ok", "nur lesen")}</td>
          <td>${esc(zeit(s.angelegt))}</td><td>${esc(zeit(s.zuletzt))}</td>
          <td><button type="button" class="danger" data-mcp="weg" data-id="${esc(s.id)}">Löschen</button></td></tr>`).join("")}</tbody></table>` : ""}
      <div class="body"><div class="row"><div><label>Name</label><input id="mcp-name" maxlength="40" placeholder="Claude Code"></div>
        <div><label>Darf</label><select id="mcp-darf"><option value="">nur lesen</option><option value="1">lesen und ändern</option></select></div></div>
      <div class="actions"><button type="button" class="primary" data-mcp="neu">Schlüssel anlegen</button></div></div>`;
  }

  async function laden(pfad = "", opt) {
    const j = await api(`/api/mcp${pfad}`, opt);
    if (j.ok) { J = j; neu = j.neu || ""; }
    if (J) render(j.ok ? "" : j.error || "Fehler");
    else karte.innerHTML = `<h2>Zugriff für KI-Assistenten (MCP)</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler")}</div></div>`;
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-mcp]");
    if (!b) return;
    if (b.dataset.mcp === "neu") {
      b.disabled = true;
      await laden("", { method: "POST", body: JSON.stringify({ name: $("#mcp-name").value.trim() || "Claude Code", aendern: !!$("#mcp-darf").value }) });
    } else if (b.dataset.mcp === "weg") {
      const s = J.schluessel.find(x => x.id === b.dataset.id);
      if (confirm(`Schlüssel „${s.name}“ löschen? Der Assistent kommt dann nicht mehr herein.`)) await laden(`/${b.dataset.id}`, { method: "DELETE" });
    } else if (b.dataset.mcp === "fertig") { neu = ""; render(); }
    else {
      const f = $("#mcp-befehl"); f.select();
      try { await navigator.clipboard.writeText(f.value); } catch { document.execCommand("copy"); }   // HTTP: keine Zwischenablage
      b.textContent = "Kopiert";
    }
  });
  laden();
})();
