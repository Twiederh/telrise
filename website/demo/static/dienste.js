// Karte „Dienste und Updates“ im Tab Einstellungen (Server: dienste.py, nur mit AGENT_URL; sonst bleibt die Karte weg).
// Status und Sicherungen alle 30 s; die Versionen getrennt (beim Agenten 10 min zwischengespeichert): beim Öffnen,
// nach einem Auftrag und mit „Nach Updates suchen“ (frisch).
(() => {
  const karte = $("#dienste-card");
  let D = null, V = null, vFehler = null, vSuche = false, auftrag = null, meldung = null, protokoll = null, takt = 0, laedt = false;

  const datum = (s) => { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleDateString("de-DE"); };
  const zeit = (s) => { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleString("de-DE"); };
  const mb = (n) => (n / 1048576).toFixed(1).replace(".", ",") + " MB";
  const kurz = (sha) => String(sha || "").slice(0, 7);
  const build = (v) => v.nr ? `Build ${v.nr} (${kurz(v.sha)})` : kurz(v.sha);    // Nummer = Anzahl Commits, wie bei den Apps
  // Dienst wg (Tunnel zu Standort-Proxys) beendet sich ohne Standorte mit Exit 0: kein Fehler
  const ruht = (d) => d.dienst === "wg" && d.zustand === "exited" && /\(0\)/.test(d.status || "");

  function render() {
    if (!D) return;
    const st = D.status, vs = (V && V.versionen) || [];
    const aktuell = vs.find(v => v.sha === st.version);
    const frei = vs.filter(v => v.sha !== st.version);
    const beschaeftigt = !!auftrag;
    const dis = beschaeftigt ? "disabled" : "";
    const neuer = st.neuer ? `<div class="hint">Neue Version verfügbar: <span class="mono">${esc(build(st.neuer))}</span> (${esc(datum(st.neuer.datum))}) ${esc(st.neuer.titel || "")}</div>` : "";
    const sichern = (D.sicherungen && D.sicherungen.sicherungen) || [];
    const dienste = st.dienste || [];
    const gewaehlt = ($("#dienste-version") || {}).value;
    karte.hidden = false;
    karte.innerHTML = `<h2>Dienste und Updates</h2><div class="body">
      <p>Version <span class="mono">${esc(build({ sha: st.version, nr: st.nr || (aktuell && aktuell.nr) }))}</span>${aktuell ? ` vom ${esc(datum(aktuell.datum))}` : ""}
        ${aktuell && aktuell.titel ? `<span class="muted">– ${esc(aktuell.titel)}</span>` : ""}</p>
      ${neuer}
      ${vFehler ? `<div class="hint">Versionen nicht abrufbar: ${esc(vFehler.replace(/^Versionen nicht abrufbar: /, ""))}</div>` : ""}
      <div class="geraet"><select id="dienste-version" ${dis}>${frei.map(v => `<option value="${esc(v.sha)}">${esc(build(v))} · ${esc(datum(v.datum))} · ${esc(v.titel || "")}</option>`).join("") || "<option value=''>keine andere Version</option>"}</select>
        <button type="button" class="primary" data-d="update" ${dis} ${frei.length ? "" : "disabled"}>Update auf diese Version</button>
        <button type="button" data-d="zurueck" ${dis} ${st.zurueck_moeglich ? "" : "disabled"}>Zurück zur vorigen Version</button>
        <button type="button" data-d="suchen" ${vSuche ? "disabled" : ""}>${vSuche ? "Suche …" : "Nach Updates suchen"}</button></div>
      <div class="hint">Vor jedem Update wird gesichert. Freier Platz: ${esc(mb(st.frei || 0))}.</div>
      ${window.UMGEBUNG ? '<div data-umgebung="UPDATE_BRANCH"></div>' : ""}
      ${auftrag ? fortschritt() : ""}
      ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}
    </div>
    <h3>Sicherungen</h3><div class="body">
      <div class="geraet"><button type="button" data-d="sicherung" ${dis}>Jetzt sichern</button>
        <button type="button" data-d="hochladen" ${dis || (laedt ? "disabled" : "")}>${laedt ? "Lädt hoch …" : "Sicherung hochladen"}</button>
        <input type="file" id="dienste-datei" accept=".gz,application/gzip" hidden></div>
      <div class="hint">Enthält Einstellungen, Kennwörter, Ansagen und Voicemails, keine Gesprächsaufnahmen und keine Cisco-Dateien (Firmware, Klingeltöne). Die 5 jüngsten bleiben, hochgeladene bis zum Löschen. Heruntergeladene Dateien sicher aufbewahren: Sie enthalten alle Zugangsdaten.</div>
      ${D.sicherungen_fehler ? `<div class="hint">${esc(D.sicherungen_fehler)}</div>` : ""}
      <table><tbody>${sichern.map(s => `<tr><td class="mono">${esc(s.name)}</td><td>${esc(zeit(s.zeit))}</td><td>${esc(mb(s.groesse))}</td>
        <td><button type="button" class="small" data-d="einspielen" data-name="${esc(s.name)}" ${dis}>Einspielen</button>
          <a class="btn" style="padding:2px 8px;font-size:12px" href="/api/dienste/sicherungen/${encodeURIComponent(s.name)}" download>Herunterladen</a>
          <button type="button" class="small" data-d="loeschen" data-name="${esc(s.name)}" ${dis}>Löschen</button></td></tr>`).join("")
        || `<tr><td class="empty">Noch keine Sicherung.</td></tr>`}</tbody></table></div>
    <h3>Dienste</h3><div class="body">${st.dienste_fehler ? `<div class="msg bad">${esc(st.dienste_fehler)}</div>` : ""}
      <table><thead><tr><th>Dienst</th><th>Zustand</th><th>Seit</th><th></th></tr></thead><tbody>
      ${dienste.map(d => `<tr><td class="mono">${esc(d.dienst)}</td>
        <td>${ruht(d) ? badge("ok", "aus (keine Standorte)") : badge(d.zustand === "running" && (!d.gesundheit || d.gesundheit === "healthy") ? "ok" : "bad", [d.zustand, d.gesundheit].filter(Boolean).join(", "))}${d.neustarts ? ` <span class="muted">${esc(d.neustarts)} Neustarts</span>` : ""}</td>
        <td>${esc(d.start ? zeit(d.start) : "")}</td>
        <td><button type="button" class="small" data-d="neustart" data-dienst="${esc(d.dienst)}" ${dis}>Neustart</button>
          <button type="button" class="small" data-d="protokoll" data-dienst="${esc(d.dienst)}">Protokoll</button></td></tr>`).join("")}</tbody></table>
      ${protokoll ? `<h3>Protokoll ${esc(protokoll.dienst)}</h3><pre style="max-height:320px;overflow:auto;white-space:pre-wrap">${esc(protokoll.text)}</pre>` : ""}</div>`;
    if (gewaehlt && $("#dienste-version")) $("#dienste-version").value = gewaehlt;
    if (window.UMGEBUNG) UMGEBUNG.einbauen(karte);
  }

  function fortschritt() {
    const a = auftrag;
    return `<div class="msg ok"><b>${esc({ update: "Update", zurueck: "Zurück zur vorigen Version", sicherung: "Sicherung", einspielen: "Sicherung einspielen" }[a.art] || a.art || "Auftrag")}</b> (${esc(a.zustand || "wartet")})
      <ul style="margin:4px 0 0">${(a.schritte || []).map(s => `<li>${esc(s)}</li>`).join("")}</ul>${a.neustart ? `<div>${esc(a.neustart)}</div>` : ""}</div>`;
  }

  async function laden() {
    const j = await api("/api/dienste");
    if (!j.ok) {
      if (!D) { karte.hidden = !/Dienste-Agent/.test(j.error || "") ; if (!karte.hidden) karte.innerHTML = `<h2>Dienste und Updates</h2><div class="body"><div class="msg bad">${esc(j.error)}</div></div>`; }
      else meldung = { ok: false, text: j.error };
      return;
    }
    D = j; window.tabZeigen && window.tabZeigen("tab-dienste"); render();
  }

  async function versionenLaden(frisch) {
    vSuche = true; render();
    const j = await api("/api/dienste/versionen" + (frisch ? "?frisch=1" : ""));
    vSuche = false;
    if (j.ok) { V = j; vFehler = null; } else vFehler = j.error || "Fehler";
    render();
  }

  // Fortschritt eines Auftrags alle 2 s abfragen, ohne aufzugeben: Update und Zurück starten telrise und den Agenten
  // neu und warten bis zu 5 min auf /healthz, ein Zurück danach noch einmal. Nur ein unbekannter Auftrag beendet es.
  async function verfolgen(id, art) {
    auftrag = { id, art, zustand: "wartet", schritte: [] }; meldung = null; render();
    let fehler = 0;
    for (;;) {
      await new Promise(r => setTimeout(r, 2000));
      const j = await api(`/api/dienste/auftrag/${id}`);
      if (!j.ok || !j.auftrag) {
        if (j.error === "Auftrag unbekannt") { auftrag = null; meldung = { ok: false, text: "Auftrag nicht mehr abrufbar." }; break; }
        ++fehler;
        auftrag = { ...auftrag, neustart: fehler > 30 ? `${j.error || "Der Dienste-Agent antwortet nicht"} – versuche es weiter …`
                                                       : "telrise startet neu, einen Moment …" };
        render(); continue;
      }
      fehler = 0; auftrag = j.auftrag; render();
      if (auftrag.zustand === "fertig" || auftrag.zustand === "fehler") {
        meldung = auftrag.zustand === "fertig" ? { ok: true, text: "Fertig." + (auftrag.meldung ? " " + auftrag.meldung : "") }
                                               : { ok: false, text: auftrag.meldung || "Fehlgeschlagen." };
        auftrag = null; break;
      }
    }
    await laden(); render();
    if (art !== "sicherung") versionenLaden(false);
  }

  async function starten(url, body, art) {
    meldung = null;
    const j = await api(url, { method: "POST", body: JSON.stringify(body || {}) });
    if (!j.ok) { meldung = { ok: false, text: j.error || "Fehler" }; render(); return; }
    await verfolgen(j.auftrag, art);
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-d]");
    if (!b) return;
    const was = b.dataset.d, dienst = b.dataset.dienst;
    if (was === "update") {
      const sel = $("#dienste-version"), sha = sel.value;
      if (!sha || !confirm(`Update auf ${kurz(sha)}?\n\nLaufende Gespräche brechen ab. Vorher wird gesichert.`)) return;
      await starten("/api/dienste/update", { version: sha }, "update");
    } else if (was === "zurueck") {
      if (!confirm("Zurück zur vorigen Version?\n\nÄnderungen seit dem Update gehen verloren. Laufende Gespräche brechen ab.")) return;
      await starten("/api/dienste/zurueck", {}, "zurueck");
    } else if (was === "suchen") {
      await versionenLaden(true);
    } else if (was === "sicherung") {
      await starten("/api/dienste/sicherung", {}, "sicherung");
    } else if (was === "einspielen") {
      if (!confirm(`Sicherung ${b.dataset.name} einspielen?\n\nAlle Einstellungen und Voicemails werden durch den Stand der Sicherung ersetzt, laufende Gespräche brechen ab. Der jetzige Stand wird vorher gesichert („Zurück zur vorigen Version“ führt dorthin).`)) return;
      await starten("/api/dienste/einspielen", { name: b.dataset.name }, "einspielen");
    } else if (was === "loeschen") {
      if (!confirm(`Sicherung ${b.dataset.name} löschen? Das lässt sich nicht rückgängig machen.`)) return;
      const j = await api(`/api/dienste/sicherungen/${encodeURIComponent(b.dataset.name)}`, { method: "DELETE" });
      meldung = j.ok ? { ok: true, text: "Sicherung gelöscht." } : { ok: false, text: j.error || "Fehler" };
      await laden(); render();
    } else if (was === "hochladen") {
      $("#dienste-datei").click();
    } else if (was === "neustart") {
      if (!confirm(`${dienst} neu starten? Laufende Gespräche können abbrechen.`)) return;
      b.disabled = true;
      const j = await api(`/api/dienste/neustart/${encodeURIComponent(dienst)}`, { method: "POST", body: "{}" });
      meldung = j.ok ? { ok: true, text: `${dienst} neu gestartet.` } : { ok: false, text: j.error || "Fehler" };
      await laden(); render();
    } else if (was === "protokoll") {
      const j = await api(`/api/dienste/protokoll/${encodeURIComponent(dienst)}?sprache=${window.SPRACHE?.kuerzel || "de"}`);
      if (j.ok) protokoll = { dienst, text: j.text || "(leer)" }; else meldung = { ok: false, text: j.error || "Fehler" };
      render();
    }
  });

  karte.addEventListener("change", async (e) => {
    const f = e.target.id === "dienste-datei" && e.target.files[0];
    if (!f) return;
    laedt = true; meldung = null; render();
    try {
      const r = await fetch("/api/dienste/sicherungen", { method: "PUT", body: f,
        headers: { "Content-Type": "application/gzip", "X-Telrise-Request": "1" } });
      const j = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
      meldung = j.ok ? { ok: true, text: `Hochgeladen als ${j.name}. Zum Wiederherstellen „Einspielen“ wählen.` } : { ok: false, text: j.error || "Fehler" };
    } catch { meldung = { ok: false, text: "Hochladen abgebrochen." }; }
    laedt = false; await laden(); render();
  });

  laden().then(() => { if (D) versionenLaden(false); });
  setInterval(() => {      // Zustand der Dienste auffrischen, wenn die Karte sichtbar ist und nichts läuft
    if (++takt % 10 || auftrag || document.hidden || $("#tab-dienste").hidden || !D) return;
    laden();
  }, 3000);
})();
