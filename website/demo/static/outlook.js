// Karte „Konferenzen im Kalender“: Tab „Reservierungen“ (Administrator) und Benutzerseite /me. Server: outlook_web.py.
(() => {
  const karte = document.getElementById("outlook-card");
  if (!karte) return;
  const e = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";
  let J = null;
  async function ruf(pfad = "", methode) {
    let j;
    try {
      const r = await fetch(`/api/outlook${pfad}`, methode ? { method: methode, headers: { "Content-Type": "application/json" }, body: "{}" } : {});
      j = await r.json();
    } catch { j = { ok: false, error: "Keine Verbindung" }; }
    if (j.ok) J = j;
    karte.hidden = !J;
    if (J) zeigen(j.ok ? "" : j.error || "Fehler");
  }
  function zeigen(fehler) {
    karte.innerHTML = `<h2>Konferenzen im Kalender</h2><div class="body"><h3>Outlook</h3>
      <div class="hint">Mit dem Add-in wählst du im Termin einen Raum oder ein Jitsi-Meeting aus; Einwahl und Ort stehen dann im Termin.
        Es läuft im neuen Outlook, im klassischen und im Browser, aber nur mit einem Konto von Microsoft 365 oder Outlook.com.</div>
      ${J.name ? `<ol style="padding-left:20px;line-height:1.7">
        <li><a href="/api/outlook/manifest.xml">Add-in herunterladen</a> (telrise-outlook.xml)</li>
        <li><a href="https://aka.ms/olksideload" target="_blank" rel="noopener">Add-Ins in Outlook öffnen</a>, dort „Meine Add-Ins“, unten „Benutzerdefiniertes Add-In hinzufügen“, „Aus Datei hinzufügen“</li>
        <li>Hier einen Schlüssel erzeugen und beim ersten Klick auf „Konferenz“ im Termin einfügen</li></ol>
        ${J.neu ? `<div class="msg ok" style="display:block">Schlüssel erzeugt. Er ist nur jetzt sichtbar.</div>
          <input class="mono" id="outlook-neu" readonly value="${e(J.neu)}" aria-label="Schlüssel">` : ""}
        ${fehler ? `<div class="msg bad" style="display:block">${e(fehler)}</div>` : ""}
        <div class="actions">${J.neu ? '<button type="button" data-outlook="kopieren">Kopieren</button> ' : ""}<button type="button" class="primary" data-outlook="neu">Schlüssel erzeugen</button></div>`
        : '<p>Dafür braucht die Anlage einen Namen mit Zertifikat (Tab Einstellungen).</p>'}</div>
      ${J.verbindungen.length ? `<table><thead><tr><th>Angelegt</th><th>Zuletzt benutzt</th><th></th></tr></thead><tbody>${J.verbindungen.map(v => `<tr>
        <td>${e(zeit(v.angelegt))}</td><td>${e(zeit(v.zuletzt))}</td>
        <td><button type="button" class="small danger" data-outlook="weg" data-id="${e(v.id)}">Trennen</button></td></tr>`).join("")}</tbody></table>` : ""}
      <div class="body"><h3>Apple-Kalender (Mac)</h3>
        <div class="hint">Das Plugin ist Teil der Mac-App Telrise Softphone (nur Macs mit Apple-Chip) und braucht keinen Schlüssel.</div>
        <ol style="padding-left:20px;line-height:1.7">
        <li><a href="https://github.com/Twiederh/telrise/releases?q=macOS" target="_blank" rel="noopener">Mac-App herunterladen</a> (Telrise.dmg der neuesten Version)</li>
        <li>App in den Ordner „Programme“ legen, öffnen und einrichten</li>
        <li>Im Termin auf „Ort oder Videoanruf hinzufügen“ klicken und unter „Videoanruf“ den Raum wählen</li></ol></div>`;
  }
  karte.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-outlook]");
    if (!b) return;
    if (b.dataset.outlook === "kopieren") {
      const f = document.getElementById("outlook-neu"); f.select();
      try { await navigator.clipboard.writeText(f.value); } catch { document.execCommand("copy"); }   // HTTP: keine Zwischenablage
      b.textContent = "Kopiert";
      return;
    }
    b.disabled = true;
    if (b.dataset.outlook === "neu") await ruf("", "POST");
    else if (confirm("Verbindung trennen? Das Add-in braucht dann einen neuen Schlüssel.")) await ruf(`/${b.dataset.id}`, "DELETE");
    b.disabled = false;
  });
  ruf();
})();
