// Karte „Fax-API“: Benutzerseite /me und Tab „Zusätzliche Leistungsmerkmale“. Server: fax_api.py.
(() => {
  const karte = document.getElementById("faxapi-card");
  if (!karte) return;
  const e = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";
  let J = null;
  async function ruf(pfad = "", methode) {
    let j;
    try {
      const r = await fetch(`/api/fax-api${pfad}`, methode ? { method: methode, headers: { "Content-Type": "application/json" }, body: "{}" } : {});
      j = await r.json();
    } catch { j = { ok: false, error: "Keine Verbindung" }; }
    if (j.ok) J = j;
    karte.hidden = !J || !(J.absender || J.verbindungen.length);
    if (J) zeigen(j.ok ? "" : j.error || "Fehler");
  }
  function zeigen(fehler) {
    karte.innerHTML = `<h2>Fax-API</h2><div class="body">
      <div class="hint">Programme wie die Scanner-App DR-Scan (Mac) schicken damit ein PDF direkt als Fax. Der Schlüssel gilt nur für
        deine eigenen Nummern. <a href="https://github.com/Twiederh/telrise/blob/main/docs/fax-api.md" target="_blank" rel="noopener">Beschreibung der Fax-API</a></div>
      ${J.name ? `<ol style="padding-left:20px;line-height:1.7">
        <li>Hier einen Schlüssel erzeugen und kopieren</li>
        <li>Im Programm einfügen, in DR-Scan unter „Einstellungen“, „Fax über Telrise“</li></ol>
        ${J.neu ? `<div class="msg ok" style="display:block">Schlüssel erzeugt. Er ist nur jetzt sichtbar.</div>
          <input class="mono" id="faxapi-neu" readonly value="${e(J.neu)}" aria-label="Schlüssel">` : ""}
        ${fehler ? `<div class="msg bad" style="display:block">${e(fehler)}</div>` : ""}
        <div class="actions">${J.neu ? '<button type="button" data-faxapi="kopieren">Kopieren</button> ' : ""}<button type="button" class="primary" data-faxapi="neu">Schlüssel erzeugen</button></div>`
        : '<p>Dafür braucht die Anlage einen Namen mit Zertifikat (Tab Einstellungen).</p>'}</div>
      ${J.verbindungen.length ? `<table><thead><tr><th>Angelegt</th><th>Zuletzt benutzt</th><th></th></tr></thead><tbody>${J.verbindungen.map(v => `<tr>
        <td>${e(zeit(v.angelegt))}</td><td>${e(zeit(v.zuletzt))}</td>
        <td><button type="button" class="small danger" data-faxapi="weg" data-id="${e(v.id)}">Trennen</button></td></tr>`).join("")}</tbody></table>` : ""}`;
  }
  karte.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-faxapi]");
    if (!b) return;
    if (b.dataset.faxapi === "kopieren") {
      const f = document.getElementById("faxapi-neu"); f.select();
      try { await navigator.clipboard.writeText(f.value); } catch { document.execCommand("copy"); }   // HTTP: keine Zwischenablage
      b.textContent = "Kopiert";
      return;
    }
    b.disabled = true;
    if (b.dataset.faxapi === "neu") await ruf("", "POST");
    else if (confirm("Verbindung trennen? Das Programm braucht dann einen neuen Schlüssel.")) await ruf(`/${b.dataset.id}`, "DELETE");
    b.disabled = false;
  });
  ruf();
})();
