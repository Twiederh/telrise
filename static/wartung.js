// Karte „Automatische Sicherung und Updates“ im Tab Dienste und Updates (Server: dienste.py → Agent /wartung, wartung.py).
// Formular wird nur beim Laden und nach dem Speichern neu gezeichnet, der Stand darunter alle 60 s.
(() => {
  const karte = $("#wartung-card");
  if (!karte) return;
  const TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
  let W = null, meldung = null;
  const zeit = (s) => { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleString("de-DE"); };

  const tage = (art, liste) => TAGE.map((t, i) =>
    `<label style="margin-right:8px"><input type="checkbox" data-tag="${art}" value="${i}" ${liste.includes(i) ? "checked" : ""}> ${t}</label>`).join("");

  function standText(s) {
    if (!s || !s.zeit) return "noch nie";
    return `${zeit(s.zeit)}: ${s.ok === false ? "⚠ " : ""}${s.meldung || ""}`;
  }

  function render() {
    const s = W.sicherung, u = W.update, st = W.stand || {}, g = W.gemeinsam;
    // bei zwei Servern je Server eine Zeile, sonst nur „Zuletzt“
    const zuletzt = (art) => !g ? `Zuletzt: ${esc(standText(st[art]))}`
      : `Zuletzt<br>${esc(g.hier)} (dieser Server): ${esc(standText(st[art]))}<br>${esc(g.dort)}: ${g.stand ? esc(standText(g.stand[art])) : "nicht abrufbar"}`;
    karte.hidden = false;
    karte.innerHTML = `<h2>Automatische Sicherung und Updates</h2><div class="body">
      ${g ? `<div class="hint">Gilt für beide Server (${esc(g.hier)} und ${esc(g.dort)}). Jeder sichert sich selbst, die Dateien auf der Freigabe tragen die IP-Adresse des Servers im Namen.</div>` : ""}
      ${g && g.gesperrt ? `<div class="msg bad">${esc(g.gesperrt)}</div>` : ""}
      ${g && g.kennwort_lokal ? `<div class="msg bad">Das Kennwort der Freigabe kennt bisher nur dieser Server. Bitte einmal neu eingeben und speichern.</div>` : ""}
      <h3>Sicherung auf eine SMB-Freigabe</h3>
      <label><input type="checkbox" id="w-s-an" ${s.an ? "checked" : ""}> Täglich im Zeitfenster sichern und auf die Freigabe kopieren</label>
      <div class="geraet" style="margin-top:6px">Ziel <input id="w-s-ziel" size="34" placeholder="\\\\nas\\backup\\telefon" value="${esc(s.ziel)}">
        Benutzer <input id="w-s-benutzer" size="16" placeholder="DOMÄNE\\benutzer" value="${esc(s.benutzer)}" autocomplete="off">
        Kennwort <input id="w-s-kennwort" type="password" size="14" autocomplete="new-password" placeholder="${s.kennwort_gesetzt ? "gesetzt – leer = unverändert" : ""}"></div>
      <div class="geraet">Zeitfenster <input id="w-s-von" type="time" value="${esc(s.von)}"> bis <input id="w-s-bis" type="time" value="${esc(s.bis)}">
        Behalten <input id="w-s-behalten" type="number" min="1" max="365" style="width:60px" value="${esc(String(s.behalten))}"> Sicherungen auf der Freigabe</div>
      <div class="geraet">${tage("s", s.tage)}</div>
      <div class="geraet">Kennwort für Sicherungen <input id="w-s-archiv" type="password" size="20" autocomplete="new-password" placeholder="${s.archiv_kennwort_gesetzt ? "gesetzt – leer = unverändert" : "mindestens 8 Zeichen"}">
        ${s.archiv_kennwort_gesetzt ? `<label><input type="checkbox" id="w-s-archiv-weg"> Kennwort entfernen</label>` : ""}</div>
      ${s.archiv_kennwort_gesetzt
        ? `<div class="hint">Kopien auf der Freigabe und heruntergeladene Sicherungen sind mit diesem Kennwort verschlüsselt (Endung .tar.gz.tse). Ohne das Kennwort lassen sie sich nicht öffnen: Bitte getrennt von den Sicherungen aufbewahren. Nach einer Änderung brauchen ältere Kopien weiter das alte Kennwort. Öffnen ohne Anlage: python3 sicherung_krypto.py entschluesseln &lt;Datei&gt; &lt;Ziel&gt;.</div>`
        : `<div class="msg bad">Sicherungen auf der Freigabe und Downloads sind unverschlüsselt. Sie enthalten alle Zugangsdaten und Schlüssel der Anlage. Mit einem Kennwort für Sicherungen werden sie verschlüsselt.</div>`}
      <div class="geraet"><button type="button" data-w="pruefen">Verbindung prüfen</button>
        <button type="button" data-w="jetzt">${g ? "Diesen Server jetzt" : "Jetzt"} sichern und kopieren</button></div>
      <div class="hint">${zuletzt("sicherung")}</div>
      <div class="nur-admin"><h3>Automatische Updates</h3>
      <label><input type="checkbox" id="w-u-an" ${u.an ? "checked" : ""}> Neue Versionen aus dem eingestellten Branch im Zeitfenster einspielen</label>
      <div class="geraet" style="margin-top:6px">Zeitfenster <input id="w-u-von" type="time" value="${esc(u.von)}"> bis <input id="w-u-bis" type="time" value="${esc(u.bis)}"></div>
      <div class="geraet">${tage("u", u.tage)}</div>
      <div class="hint">Läuft ein Gespräch, wartet das Update bis es endet (höchstens bis Fensterende, dann am nächsten Tag). Vor jedem Update wird gesichert, scheitert es, geht es von selbst zurück. Bei zwei Servern kommt der Hauptserver 30 min nach dem Zweitserver dran (das Fenster muss deshalb länger als 30 min sein).</div>
      <div class="hint">${zuletzt("update")}</div></div>
      <div class="geraet"><button type="button" class="primary" data-w="speichern" ${g && g.gesperrt ? "disabled" : ""}>Speichern</button></div>
      ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}
    </div>`;
  }

  const gewaehlt = (art) => [...karte.querySelectorAll(`input[data-tag="${art}"]:checked`)].map(e => +e.value);
  function formular() {
    const v = (id) => $("#" + id).value;
    const s = { an: $("#w-s-an").checked, ziel: v("w-s-ziel"), benutzer: v("w-s-benutzer"), von: v("w-s-von"), bis: v("w-s-bis"),
                behalten: +v("w-s-behalten"), tage: gewaehlt("s") };
    if (v("w-s-kennwort")) s.kennwort = v("w-s-kennwort");
    if (v("w-s-archiv")) s.archiv_kennwort = v("w-s-archiv");
    else if ($("#w-s-archiv-weg") && $("#w-s-archiv-weg").checked) s.archiv_kennwort_loeschen = true;
    return { sicherung: s, update: { an: $("#w-u-an").checked, von: v("w-u-von"), bis: v("w-u-bis"), tage: gewaehlt("u") } };
  }

  async function laden() {
    const j = await api("/api/dienste/wartung");
    if (!j.ok) { if (W) { meldung = { ok: false, text: j.error }; } return false; }
    W = j; return true;
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-w]");
    if (!b) return;
    const was = b.dataset.w;
    b.disabled = true;
    try {
      if (was === "speichern") {
        const j = await api("/api/dienste/wartung", { method: "PUT", body: JSON.stringify(formular()) });
        if (j.ok) { W = j; meldung = { ok: true, text: "Gespeichert." }; } else meldung = { ok: false, text: j.error || "Fehler" };
      } else if (was === "pruefen") {
        meldung = { ok: true, text: "Prüfe …" }; render();
        const j = await api("/api/dienste/wartung/pruefen", { method: "POST", body: JSON.stringify({ sicherung: formular().sicherung }) });
        meldung = j.ok ? { ok: true, text: j.meldung } : { ok: false, text: j.error || "Fehler" };
      } else if (was === "jetzt") {
        const j = await api("/api/dienste/wartung/jetzt", { method: "POST", body: "{}" });
        meldung = j.ok ? { ok: true, text: "Sicherung läuft (Fortschritt in „Dienste und Updates“ nach dem Neuladen, Ergebnis hier unter „Zuletzt“)." }
                       : { ok: false, text: j.error || "Fehler" };
      }
    } finally { render(); }
  });

  laden().then(ok => { if (ok) render(); });
  setInterval(async () => {          // nur den Stand auffrischen, das Formular bleibt, wenn darin gerade getippt wird
    if (!W || document.hidden || karte.contains(document.activeElement)) return;
    const bild = () => JSON.stringify([W.stand, W.gemeinsam]), vorher = bild();
    if (await laden() && bild() !== vorher) render();
  }, 60000);
})();
