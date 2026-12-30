// Karte „Kommandozeile“ im Tab Dienste und Updates (Server: dienste.py → agent.py → installation/zugang/telrise-zugang):
// SSH und Konsole des Linux-Servers sperren, befristet öffnen. Kennwort und Wartungsschlüssel stehen nur im Speicher der Seite.
(() => {
  const karte = $("#zugang-card");
  let Z = null, neu = null, schluessel = null, meldung = null, arbeitet = false;
  const uhr = (s) => new Date(s * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

  function render() {
    if (!Z) return;
    karte.hidden = false;
    const dis = arbeitet ? "disabled" : "", offen = Z.offen_bis * 1000 > Date.now();
    if (!offen) neu = null;
    const minuten = ($("#zugang-minuten") || {}).value || "60";
    karte.innerHTML = `<h2>Kommandozeile</h2><div class="body">
      <p>${!Z.gesperrt ? badge("warn", "offen") : offen ? badge("warn", "befristet offen") : badge("ok", "gesperrt")}
        ${offen ? `<span>bis ${esc(uhr(Z.offen_bis))}</span>` : ""}</p>
      ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}
      ${schluessel ? `<div class="msg ok"><b>Wartungsschlüssel</b>: <span class="mono">${esc(schluessel)}</span>
        <div>Bitte jetzt aufschreiben, er wird nicht noch einmal angezeigt. Antwortet diese Weboberfläche nicht mehr, öffnet nur er am Bildschirm des Servers eine Kommandozeile.</div>
        <button type="button" class="small" data-z="notiert">Ich habe ihn aufgeschrieben</button></div>` : ""}
      ${!Z.gesperrt ? `<div class="hint">Gesperrt gibt es auf diesem Linux-Server keine Anmeldung mehr, weder über SSH noch am Bildschirm, und das Startmenü lässt sich nicht verändern. Damit kommt auch niemand mehr an die Befehle in den Containern. Einen Zugang öffnen Sie dann hier für begrenzte Zeit. Telefonie, Updates und Sicherungen laufen weiter.</div>
        ${Z.moeglich ? `<div class="msg bad">${esc(Z.moeglich)}</div>` : ""}
        <button type="button" class="nur-admin" data-z="sperren" ${dis || (Z.moeglich ? "disabled" : "")}>Kommandozeile sperren</button>` : ""}
      ${Z.gesperrt && offen ? `${neu ? `<table><tbody>
          <tr><td>Befehl</td><td class="mono">ssh ${neu.port === 22 ? "" : `-p ${esc(neu.port)} `}${esc(neu.benutzer)}@${esc(neu.adresse)}</td></tr>
          <tr><td>Einmal-Kennwort</td><td class="mono">${esc(neu.kennwort)}</td></tr></tbody></table>
          <div class="hint">Das Kennwort gilt auch für sudo und wird nur jetzt angezeigt. Danach wird der Benutzer samt seinen Dateien gelöscht.</div>`
        : `<div class="hint">Geöffnet von: ${esc(Z.von || "–")}. Das Kennwort wurde nur beim Öffnen angezeigt.</div>`}
        <button type="button" class="nur-admin" data-z="zu" ${dis}>Zugang jetzt beenden</button>` : ""}
      ${Z.gesperrt && !offen ? `<div class="hint">Öffnet SSH und die Anmeldung am Bildschirm für einen einmaligen Benutzer. Nach Ablauf der Zeit und nach einem Neustart ist der Zugang wieder zu.</div>
        <div class="geraet"><select id="zugang-minuten" style="width:auto" ${dis}><option value="30">30 Minuten</option><option value="60">1 Stunde</option><option value="240">4 Stunden</option><option value="480">8 Stunden</option></select>
          <button type="button" class="primary nur-admin" data-z="auf" ${dis}>Befristeten Zugang öffnen</button></div>` : ""}
      ${Z.gesperrt ? `<div class="geraet"><button type="button" class="small nur-admin" data-z="schluessel" ${dis}>Neuer Wartungsschlüssel</button>
        ${Z.iso ? "" : `<button type="button" class="small nur-admin" data-z="entsperren" ${dis}>Sperre aufheben</button>`}</div>` : ""}
      ${(Z.weitere || []).length ? `<div class="msg bad">Auf dem Server laufen weitere Zugänge, die Telrise nicht sperrt: ${esc(Z.weitere.join(", "))}</div>` : ""}
      <div class="hint nur-verwalter">Sperren und Öffnen sind Administratoren vorbehalten.</div></div>`;
    if ($("#zugang-minuten")) $("#zugang-minuten").value = minuten;
  }

  async function laden() {
    const j = await api("/api/dienste/zugang");
    if (j.ok) { Z = j.zugang; render(); }
  }

  const FRAGE = {
    sperren: "Kommandozeile dieses Servers sperren?\n\nAlle SSH-Verbindungen und Anmeldungen enden sofort, samt der Programme, die dort laufen. Danach geht es nur noch mit einem befristeten Zugang.",
    entsperren: "Sperre aufheben?\n\nSSH und die Anmeldung am Bildschirm gehen dann wieder wie vorher.",
    schluessel: "Neuen Wartungsschlüssel erzeugen? Der bisherige gilt dann nicht mehr.",
    zu: "Zugang jetzt beenden? Laufende Sitzungen brechen ab.",
  };

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-z]");
    if (!b || arbeitet) return;
    const was = b.dataset.z;
    if (was === "notiert") { schluessel = null; render(); return; }
    if (FRAGE[was] && !confirm(T(FRAGE[was]))) return;
    const daten = { aktion: was, sprache: window.SPRACHE?.kuerzel || "de" };
    if (was === "auf") daten.minuten = Number($("#zugang-minuten").value);
    arbeitet = true; meldung = null; render();
    const j = await api("/api/dienste/zugang", { method: "POST", body: JSON.stringify(daten) });
    arbeitet = false;
    if (!j.ok) meldung = { ok: false, text: j.error || "Fehler" };
    if (j.schluessel) schluessel = j.schluessel;
    neu = j.ok && was === "auf" ? j : null;
    await laden(); render();
  });

  laden();
  setInterval(() => { if (Z && !arbeitet && !document.hidden && !$("#tab-dienste").hidden && !karte.contains(document.activeElement)) laden(); }, 60000);
})();
