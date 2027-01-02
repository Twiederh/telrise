// Karte „Dienste und Updates“ im Tab Einstellungen (Server: dienste.py, nur mit AGENT_URL; sonst bleibt die Karte weg).
// Status und Sicherungen alle 30 s; die Versionen getrennt (beim Agenten 10 min zwischengespeichert): beim Öffnen,
// nach einem Auftrag und mit „Nach Updates suchen“ (frisch).
// Bei zwei Servern (Redundanz) wählt man oben den Server; der andere antwortet über /api/dienste/partner/…, jeder mit eigenem
// Stand (S), damit ein Auftrag beim Umschalten weiterläuft.
(() => {
  const karte = $("#dienste-card");
  const neu = (basis) => ({ basis, D: null, V: null, vFehler: null, vSuche: false, auftrag: null, meldung: null, fehler: null, protokoll: null });
  const S = { hier: neu("/api/dienste"), dort: neu("/api/dienste/partner") };
  let wo = "hier", takt = 0, laedt = false;

  const datum = (s) => { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleDateString("de-DE"); };
  const zeit = (s) => { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleString("de-DE"); };
  const mb = (n) => (n / 1048576).toFixed(1).replace(".", ",") + " MB";
  const kurz = (sha) => String(sha || "").slice(0, 7);
  const build = (v) => v.nr ? `Build ${v.nr} (${kurz(v.sha)})` : kurz(v.sha);    // Nummer = Anzahl Commits, wie bei den Apps
  // Dienst wg (Tunnel zu Standort-Proxys) beendet sich ohne Standorte mit Exit 0: kein Fehler
  const ruht = (d) => ["wg", "support"].includes(d.dienst) && d.zustand === "exited" && /\(0\)/.test(d.status || "");

  const namen = () => (S.hier.D && S.hier.D.server) || null;
  const wahl = () => namen() ? `<div class="geraet"><label for="dienste-server" style="margin:0">Server</label>
      <select id="dienste-server" style="width:auto"><option value="hier">${esc(namen().hier || "–")} (dieser Server)</option><option value="dort">${esc(namen().dort || "–")} (anderer Server)</option></select></div>` : "";

  function render() {
    if (!namen()) wo = "hier";
    const { D, V, vFehler, vSuche, auftrag, meldung, fehler, protokoll } = S[wo], dort = wo === "dort";
    const anderer = S[dort ? "hier" : "dort"].auftrag;       // nie beide zugleich aktualisieren
    if (!D) {
      if (!dort) return;
      karte.innerHTML = `<h2>Dienste und Updates</h2><div class="body">${wahl()}${fehler ? `<div class="msg bad">${esc(fehler)}</div>
        <p><a class="btn" href="${esc(namen().dort_web)}/" target="_blank" rel="noopener">Anderen Server öffnen</a></p>` : `<div class="hint">Lädt …</div>`}</div>`;
      $("#dienste-server").value = wo;
      return;
    }
    const st = D.status, vs = (V && V.versionen) || [];
    const aktuell = vs.find(v => v.sha === st.version);
    const frei = vs.filter(v => v.sha !== st.version);
    const beschaeftigt = !!auftrag;
    const dis = beschaeftigt ? "disabled" : "", eingriff = beschaeftigt || anderer ? "disabled" : "";
    const neuer = st.neuer ? `<div class="hint">Neue Version verfügbar: <span class="mono">${esc(build(st.neuer))}</span> (${esc(datum(st.neuer.datum))}) ${esc(st.neuer.titel || "")}</div>` : "";
    const sichern = (D.sicherungen && D.sicherungen.sicherungen) || [];
    const dienste = st.dienste || [];
    const gewaehlt = ($("#dienste-version") || {}).value;
    karte.hidden = false;
    karte.innerHTML = `<h2>Dienste und Updates</h2><div class="body">${wahl()}
      ${fehler ? `<div class="msg bad">${esc(fehler)}</div>` : ""}
      <p>Version <span class="mono">${esc(build({ sha: st.version, nr: st.nr || (aktuell && aktuell.nr) }))}</span>${aktuell ? ` vom ${esc(datum(aktuell.datum))}` : ""}
        ${aktuell && aktuell.titel ? `<span class="muted">– ${esc(aktuell.titel)}</span>` : ""}</p>
      ${neuer}
      ${vFehler ? `<div class="hint">Versionen nicht abrufbar: ${esc(vFehler.replace(/^Versionen nicht abrufbar: /, ""))}</div>` : ""}
      <div class="geraet"><select id="dienste-version" ${dis}>${frei.map(v => `<option value="${esc(v.sha)}">${esc(build(v))} · ${esc(datum(v.datum))} · ${esc(v.titel || "")}</option>`).join("") || "<option value=''>keine andere Version</option>"}</select>
        <button type="button" class="primary nur-admin" data-d="update" ${eingriff} ${frei.length ? "" : "disabled"}>Update auf diese Version</button>
        <button type="button" class="nur-admin" data-d="zurueck" ${eingriff} ${st.zurueck_moeglich ? "" : "disabled"}>Zurück zur vorigen Version</button>
        <button type="button" data-d="suchen" ${vSuche ? "disabled" : ""}>${vSuche ? "Suche …" : "Nach Updates suchen"}</button></div>
      <div class="hint nur-verwalter">Updates, Zurück und das Einspielen einer Sicherung sind Administratoren vorbehalten.</div>
      <div class="hint">Vor jedem Update wird gesichert. Freier Platz: ${esc(mb(st.frei || 0))}.</div>
      ${anderer ? `<div class="hint">Am anderen Server läuft gerade ein Auftrag. Update, Zurück und Einspielen gehen hier erst danach.</div>` : ""}
      ${window.UMGEBUNG && !dort ? '<div data-umgebung="UPDATE_BRANCH"></div>' : ""}
      ${auftrag ? fortschritt(auftrag) : ""}
      ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}
    </div>
    <h3>Sicherungen</h3><div class="body">
      <div class="geraet"><button type="button" data-d="sicherung" ${dis}>Jetzt sichern</button>
        ${dort ? "" : `<button type="button" data-d="hochladen" ${dis || (laedt ? "disabled" : "")}>${laedt ? "Lädt hoch …" : "Sicherung hochladen"}</button>
        <input type="file" id="dienste-datei" accept=".gz,.tse,application/gzip" hidden>`}</div>
      ${dort ? `<div class="hint">Herunterladen und hochladen lassen sich Sicherungen nur <a href="${esc(namen().dort_web)}/" target="_blank" rel="noopener">am anderen Server selbst</a>.</div>` : ""}
      <div class="hint">Enthält Einstellungen, Kennwörter, Ansagen und Voicemails, keine Gesprächsaufnahmen und keine Cisco-Dateien (Firmware, Klingeltöne). Die 5 jüngsten bleiben, hochgeladene bis zum Löschen. Heruntergeladene Dateien sicher aufbewahren: Sie enthalten alle Zugangsdaten.</div>
      ${dort || !D.sicherungen || D.sicherungen.verschluesselt === undefined ? "" : D.sicherungen.verschluesselt
        ? `<div class="hint">Heruntergeladene Sicherungen sind mit dem Kennwort für Sicherungen verschlüsselt (Endung .tar.gz.tse). Hochladen geht mit und ohne Verschlüsselung.</div>`
        : `<div class="msg bad">Heruntergeladene Sicherungen sind unverschlüsselt. Ein Kennwort für Sicherungen lässt sich unter „Automatische Sicherung und Updates“ eintragen.</div>`}
      ${D.sicherungen_fehler ? `<div class="hint">${esc(D.sicherungen_fehler)}</div>` : ""}
      <table><tbody>${sichern.map(s => `<tr><td class="mono">${esc(s.name)}</td><td>${esc(zeit(s.zeit))}</td><td>${esc(mb(s.groesse))}</td>
        <td><button type="button" class="small nur-admin" data-d="einspielen" data-name="${esc(s.name)}" ${eingriff}>Einspielen</button>
          ${dort ? "" : `<a class="btn" style="padding:2px 8px;font-size:12px" href="/api/dienste/sicherungen/${encodeURIComponent(s.name)}" download>Herunterladen</a>`}
          <button type="button" class="small" data-d="loeschen" data-name="${esc(s.name)}" ${dis}>Löschen</button></td></tr>`).join("")
        || `<tr><td class="empty">Noch keine Sicherung.</td></tr>`}</tbody></table></div>
    <h3>Dienste</h3><div class="body">${st.dienste_fehler ? `<div class="msg bad">${esc(st.dienste_fehler)}</div>` : ""}
      <table><thead><tr><th>Dienst</th><th>Zustand</th><th>Seit</th><th></th></tr></thead><tbody>
      ${dienste.map(d => `<tr><td class="mono">${esc(d.dienst)}</td>
        <td>${ruht(d) ? badge("ok", d.dienst === "wg" ? "aus (keine Standorte)" : "aus") : badge(d.zustand === "running" && (!d.gesundheit || d.gesundheit === "healthy") ? "ok" : "bad", [d.zustand, d.gesundheit].filter(Boolean).join(", "))}${d.neustarts ? ` <span class="muted">${esc(d.neustarts)} Neustarts</span>` : ""}</td>
        <td>${esc(d.start ? zeit(d.start) : "")}</td>
        <td><button type="button" class="small" data-d="neustart" data-dienst="${esc(d.dienst)}" ${dis}>Neustart</button>
          <button type="button" class="small" data-d="protokoll" data-dienst="${esc(d.dienst)}">Protokoll</button></td></tr>`).join("")}</tbody></table>
      ${protokoll ? `<h3>Protokoll ${esc(protokoll.dienst)}</h3><pre style="max-height:320px;overflow:auto;white-space:pre-wrap">${esc(protokoll.text)}</pre>` : ""}</div>`;
    if (gewaehlt && $("#dienste-version")) $("#dienste-version").value = gewaehlt;
    if ($("#dienste-server")) $("#dienste-server").value = wo;
    if (window.UMGEBUNG) UMGEBUNG.einbauen(karte);
  }

  function fortschritt(a) {
    return `<div class="msg ok"><b>${esc({ update: "Update", zurueck: "Zurück zur vorigen Version", sicherung: "Sicherung", einspielen: "Sicherung einspielen" }[a.art] || a.art || "Auftrag")}</b> (${esc(a.zustand || "wartet")})
      <ul style="margin:4px 0 0">${(a.schritte || []).map(s => `<li>${esc(s)}</li>`).join("")}</ul>${a.neustart ? `<div>${esc(a.neustart)}</div>` : ""}</div>`;
  }

  async function laden(s) {
    const j = await api(s.basis);
    if (!j.ok) {
      if (s === S.hier && !s.D) { karte.hidden = !/Dienste-Agent/.test(j.error || "") ; if (!karte.hidden) karte.innerHTML = `<h2>Dienste und Updates</h2><div class="body"><div class="msg bad">${esc(j.error)}</div></div>`; }
      else { s.fehler = j.error || "Fehler"; render(); }
      return;
    }
    s.D = j; s.fehler = null; window.tabZeigen && window.tabZeigen("tab-dienste"); render();
  }

  async function versionenLaden(s, frisch) {
    s.vSuche = true; render();
    const j = await api(s.basis + "/versionen" + (frisch ? "?frisch=1" : ""));
    s.vSuche = false;
    if (j.ok) { s.V = j; s.vFehler = null; } else s.vFehler = j.error || "Fehler";
    render();
  }

  // Fortschritt eines Auftrags alle 2 s abfragen, ohne aufzugeben: Update und Zurück starten telrise und den Agenten
  // neu und warten bis zu 5 min auf /healthz, ein Zurück danach noch einmal. Nur ein unbekannter Auftrag beendet es,
  // am anderen Server auch eine ältere Version, die diese Abfrage nicht kennt.
  async function verfolgen(s, id, art) {
    s.auftrag = { id, art, zustand: "wartet", schritte: [] }; s.meldung = null; render();
    let fehler = 0;
    for (;;) {
      await new Promise(r => setTimeout(r, 2000));
      const j = await api(`${s.basis}/auftrag/${id}`);
      if (!j.ok || !j.auftrag) {
        if (j.error === "Auftrag unbekannt" || j.veraltet) { s.auftrag = null; s.meldung = { ok: false, text: j.veraltet ? j.error : "Auftrag nicht mehr abrufbar." }; break; }
        ++fehler;
        s.auftrag = { ...s.auftrag, neustart: fehler > 30 ? `${j.error || "Der Dienste-Agent antwortet nicht"} – versuche es weiter …`
                                                           : "telrise startet neu, einen Moment …" };
        render(); continue;
      }
      fehler = 0; const a = s.auftrag = j.auftrag; render();
      if (a.zustand === "fertig" || a.zustand === "fehler") {
        s.meldung = a.zustand === "fertig" ? { ok: true, text: "Fertig." + (a.meldung ? " " + a.meldung : "") }
                                           : { ok: false, text: a.meldung || "Fehlgeschlagen." };
        s.auftrag = null; break;
      }
    }
    await laden(s); render();
    if (art !== "sicherung") versionenLaden(s, false);
  }

  async function starten(s, url, body, art) {
    s.meldung = null; s.auftrag = { art, zustand: "wartet", schritte: [] }; render();     // eine Übergabe vorher dauert bis zu 1 min
    const j = await api(s.basis + url, { method: "POST", body: JSON.stringify(body || {}) });
    if (!j.ok && s === S.dort && !j.veraltet && /erreichbar|^HTTP 5/.test(j.error || "")) {
      // Vor dem Eingriff übergibt der andere Server hierher; dabei kann telrise hier neu starten und die Antwort fehlt
      s.auftrag.neustart = "Noch keine Antwort, ich frage weiter nach …"; render();
      for (const ende = Date.now() + 90000; Date.now() < ende;) {
        await new Promise(r => setTimeout(r, 3000));
        const st = await api(s.basis), id = st.ok && st.status.auftrag;
        if (id) { await verfolgen(s, typeof id === "object" ? id.id : id, art); return; }
      }
    }
    if (!j.ok) { s.auftrag = null; s.meldung = { ok: false, text: j.error || "Fehler" }; render(); return; }
    await verfolgen(s, j.auftrag, art);
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-d]");
    if (!b) return;
    const was = b.dataset.d, dienst = b.dataset.dienst, s = S[wo];
    const frage = (text) => confirm((namen() ? `Server ${namen()[wo]}:\n\n` : "") + T(text));      // nennt bei zwei Servern den gewählten
    if (was === "update") {
      const sel = $("#dienste-version"), sha = sel.value;
      if (!sha || !frage(`Update auf ${kurz(sha)}?\n\nLaufende Gespräche brechen ab. Vorher wird gesichert.`)) return;
      await starten(s, "/update", { version: sha }, "update");
    } else if (was === "zurueck") {
      if (!frage("Zurück zur vorigen Version?\n\nÄnderungen seit dem Update gehen verloren. Laufende Gespräche brechen ab.")) return;
      await starten(s, "/zurueck", {}, "zurueck");
    } else if (was === "suchen") {
      await versionenLaden(s, true);
    } else if (was === "sicherung") {
      await starten(s, "/sicherung", {}, "sicherung");
    } else if (was === "einspielen") {
      if (!frage(`Sicherung ${b.dataset.name} einspielen?\n\nAlle Einstellungen und Voicemails werden durch den Stand der Sicherung ersetzt, laufende Gespräche brechen ab. Der jetzige Stand wird vorher gesichert („Zurück zur vorigen Version“ führt dorthin).`)) return;
      await starten(s, "/einspielen", { name: b.dataset.name }, "einspielen");
    } else if (was === "loeschen") {
      if (!frage(`Sicherung ${b.dataset.name} löschen? Das lässt sich nicht rückgängig machen.`)) return;
      const j = await api(`${s.basis}/sicherungen/${encodeURIComponent(b.dataset.name)}`, { method: "DELETE" });
      s.meldung = j.ok ? { ok: true, text: "Sicherung gelöscht." } : { ok: false, text: j.error || "Fehler" };
      await laden(s); render();
    } else if (was === "hochladen") {
      $("#dienste-datei").click();
    } else if (was === "neustart") {
      if (!frage(`${dienst} neu starten? Laufende Gespräche können abbrechen.`)) return;
      b.disabled = true;
      const j = await api(`${s.basis}/neustart/${encodeURIComponent(dienst)}`, { method: "POST", body: "{}" });
      s.meldung = j.ok ? { ok: true, text: `${dienst} neu gestartet.` } : { ok: false, text: j.error || "Fehler" };
      await laden(s); render();
    } else if (was === "protokoll") {
      const j = await api(`${s.basis}/protokoll/${encodeURIComponent(dienst)}?sprache=${window.SPRACHE?.kuerzel || "de"}`);
      if (j.ok) s.protokoll = { dienst, text: j.text || "(leer)" }; else s.meldung = { ok: false, text: j.error || "Fehler" };
      render();
    }
  });

  karte.addEventListener("change", async (e) => {
    if (e.target.id === "dienste-server") {
      wo = e.target.value; render();
      if (wo === "dort") { await laden(S.dort); if (S.dort.D && !S.dort.V && !S.dort.vSuche) versionenLaden(S.dort, false); }
      return;
    }
    const s = S.hier;                    // Hochladen gibt es nur für diesen Server
    const f = e.target.id === "dienste-datei" && e.target.files[0];
    if (!f) return;
    laedt = true; s.meldung = null; render();
    try {
      const r = await fetch("/api/dienste/sicherungen", { method: "PUT", body: f,
        headers: { "Content-Type": "application/gzip", "X-Telrise-Request": "1" } });
      const j = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
      s.meldung = j.ok ? { ok: true, text: `Hochgeladen als ${j.name}. Zum Wiederherstellen „Einspielen“ wählen.` } : { ok: false, text: j.error || "Fehler" };
    } catch { s.meldung = { ok: false, text: "Hochladen abgebrochen." }; }
    laedt = false; await laden(s); render();
  });

  laden(S.hier).then(() => { if (S.hier.D) versionenLaden(S.hier, false); });
  setInterval(() => {      // Zustand der Dienste auffrischen, wenn die Karte sichtbar ist und nichts läuft
    if (++takt % 10 || S[wo].auftrag || document.hidden || $("#tab-dienste").hidden || !S.hier.D) return;
    laden(S[wo]);
  }, 3000);
})();
