// Tab „Module“ (Server: modul.py, GET /api/module, PUT /api/module/<id>): Module ein- und ausschalten mit ihrem Bedarf.
// window.ModulKarte(el) zeichnet die Liste in ein Element (der Assistent benutzt sie ebenfalls).
(() => {
  const mb = (n) => n >= 1024 ? (n / 1024).toFixed(1).replace(".", ",") + " GB" : n + " MB";
  const bedarf = (m) => {
    const b = m.bedarf || {}, teile = [];
    if (b.speicher_mb) teile.push(`Arbeitsspeicher ${mb(b.speicher_mb)}`);
    if (b.platz_mb) teile.push(`Platz ${mb(b.platz_mb)}`);
    if ((b.ports || []).length) teile.push(`Ports ${b.ports.join(", ")}`);
    return teile.join(" · ") || "kein nennenswerter Bedarf";
  };
  const warnung = (m, D) => {
    const b = m.bedarf || {}, w = [];
    if (b.platz_mb && D.frei != null && b.platz_mb > D.frei) w.push(`Zu wenig freier Platz (${mb(D.frei)} frei).`);
    if (b.speicher_mb && D.speicher_frei != null && b.speicher_mb > D.speicher_frei) w.push(`Zu wenig freier Arbeitsspeicher (${mb(D.speicher_frei)} frei).`);
    return w;
  };

  window.ModulKarte = async function (el) {
    let meldung = null, arbeitet = "";
    async function laden() {
      const D = await api("/api/module");
      if (!D.ok) { el.innerHTML = `<h2>Module</h2><div class="body"><div class="msg bad">${esc(D.error || "Fehler beim Laden")}</div></div>`; return; }
      zeichnen(D);
    }
    function zeichnen(D) {
      el.innerHTML = `<h2>Module</h2><div class="body">
        <div class="hint">Ausgeschaltete Module verschwinden aus der Oberfläche und aus dem Wählplan; ihre Daten bleiben erhalten.</div>
        ${D.agent_fehler ? `<div class="msg bad">Dienste-Agent nicht erreichbar: ${esc(D.agent_fehler)}</div>` : ""}
        ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}</div>
        <table><thead><tr><th>Modul</th><th>Bedarf</th><th></th></tr></thead><tbody>
        ${D.module.map(m => {
          const nurInst = m.container && !D.agent, w = m.an ? [] : warnung(m, D);
          const lauf = arbeitet === m.id;
          return `<tr><td><b>${esc(m.name)}</b> ${badge(m.an ? "ok" : "neutral", m.an ? "an" : "aus")}
              ${m.bedarf.hinweis ? `<div class="hint">${esc(m.bedarf.hinweis)}</div>` : ""}
              ${m.an && (m.nutzer || []).length ? `<div class="hint">Wird benutzt: ${m.nutzer.map(esc).join(", ")}</div>` : ""}
              ${m.id === "abschrift" && D.agent && window.UMGEBUNG ? '<div data-umgebung="VM_WHISPER_MODEL"></div>' : ""}</td>
            <td>${esc(bedarf(m))}${w.map(t => `<div class="msg bad">${esc(t)}</div>`).join("")}</td>
            <td>${nurInst ? '<span class="muted">nur in der Installation</span>'
              : lauf ? `<span class="muted">${m.an ? "Wird ausgeschaltet …" : "Wird eingeschaltet …"}</span>`
              : `<button type="button" class="small ${m.an ? "" : "primary"}" data-modul-id="${esc(m.id)}" data-an="${m.an ? "0" : "1"}" ${arbeitet ? "disabled" : ""}>${m.an ? "Ausschalten" : "Einschalten"}</button>`}</td></tr>`;
        }).join("")}</tbody></table>`;
      if (window.UMGEBUNG) window.UMGEBUNG.einbauen(el);
      el.querySelectorAll("button[data-modul-id]").forEach(b => b.addEventListener("click", async () => {
        const m = D.module.find(x => x.id === b.dataset.modulId), ein = b.dataset.an === "1";
        const frage = ein ? `${m.name} einschalten?${m.container ? " Der Dienst wird dazu gestartet." : ""}`
                          : `${m.name} ausschalten? ${m.container ? "Der Dienst wird angehalten." : "Die Daten bleiben erhalten."}`;
        // Abschrift setzt WHISPER_URL: Asterisk startet neu (agent.UMGEBUNG_DIENSTE)
        if (!confirm(frage + (m.id === "abschrift" ? " Asterisk startet dabei neu, laufende Gespräche brechen ab." : ""))) return;
        arbeitet = m.id; meldung = null; zeichnen(D);
        const r = await api(`/api/module/${encodeURIComponent(m.id)}`, { method: "PUT", body: JSON.stringify({ an: ein }) });
        arbeitet = "";
        if (r.ok) meldung = { ok: true, text: `${m.name} ist ${ein ? "an" : "aus"}.${r.warnung ? " " + r.warnung : ""}` };
        else if (/arbeitet noch/.test(r.error || "")) meldung = { ok: true, text: r.error };   // Zeitablauf: der Auftrag läuft weiter
        else meldung = { ok: false, text: r.error || "Fehler" };
        if (window.anlageLaden) window.anlageLaden();      // Karten und Tabs sofort ein- oder ausblenden
        await laden();
      }));
    }
    await laden();
  };

  const karte = document.getElementById("module-card");
  if (karte) {
    const oeffnen = () => { if (location.hash === "#module") window.ModulKarte(karte); };
    addEventListener("hashchange", oeffnen);
    oeffnen();
  }
})();
