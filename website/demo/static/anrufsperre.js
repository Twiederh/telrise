// Karte „Anrufer sperren“ im Tab Sperren (nur ohne CME): Sperrliste, Sperre von selbst, Ausnahmen, KI-Assistent für unterdrückte
// und entfernte Nummern. Server: anrufsperre.py. Helfer aus anlage.js ($, esc, api, badge, showMsg). Lädt erst beim Öffnen.
// Anrufernummern und Adressen kommen von draußen: nur über esc().
(() => {
  const karte = document.getElementById("anrufsperre-card");
  if (!karte) return;
  window.tabZeigen("tab-sperren");
  const offen = () => location.hash === "#sperren";
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
  const wahl = (name, wert, liste) => `<select name="${name}">${liste.map(([k, v]) => `<option value="${k}" ${k === wert ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`;
  const knopf = (akt, wert, text) => `<button class="small" type="button" data-as="${akt}" data-wert="${esc(wert)}">${text}</button>`;
  let D = null;

  const tabelle = (art, leer) => `<table><thead><tr><th>Anrufer</th><th>Bemerkung</th><th>Seit</th><th></th></tr></thead><tbody>
    ${D[art].map(e => `<tr><td class="mono">${esc(e.wert)}</td><td>${esc(e.name)}</td><td>${esc(zeit(e.seit))}</td>
      <td><div class="actions">${knopf(`${art}/entfernen`, e.wert, "Entfernen")}</div></td></tr>`).join("") || `<tr><td class="empty" colspan="4">${leer}</td></tr>`}</tbody></table>
    <form class="body" data-asform="${art}" autocomplete="off"><div class="row">
      <div class="field"><label>Rufnummer, Bereich oder Adresse</label><input name="wert" required placeholder="0170 1234567, 0900* oder @domain.de"></div>
      <div class="field"><label>Bemerkung</label><input name="name" maxlength="80"></div></div>
      <div class="actions"><button class="primary small" type="submit">Hinzufügen</button></div><div class="msg"></div></form>`;

  function zeigen() {
    const ohneKi = D.ki ? "" : `<div class="hint">Der KI-Assistent ist ausgeschaltet (Tab Zusätzliche Leistungsmerkmale), Anrufe klingeln deshalb direkt.</div>`;
    const ki = (w) => D.ki || w;
    const zu = new Set([...D.liste, ...D.gesperrt].map(e => e.wert)), frei = new Set([...D.frei.map(e => e.wert), ...D.eigene]);
    karte.innerHTML = `<h2>Anrufer sperren</h2>
      <form class="body" data-asform="" autocomplete="off">
        <div class="hint">Gesperrte Anrufer hören „besetzt“. Nie gesperrt werden die eigenen Rufnummern und die Ausnahmen, von selbst auch
          keine Anrufer, die im Telefonbuch einen Namen haben.</div>
        <div class="row"><div class="field"><label>Wer ständig wieder anruft</label>${wahl("auto", D.auto ? "1" : "", [["1", "wird gesperrt"], ["", "wird nicht gesperrt"]])}</div>
          <div class="field"><label>ab so vielen Anrufen</label><input name="anzahl" type="number" min="3" max="100" value="${D.anzahl}" required></div>
          <div class="field"><label>innerhalb von Minuten</label><input name="minuten" type="number" min="1" max="1440" value="${D.minuten}" required></div>
          <div class="field"><label>Sperre in Minuten</label><input name="dauer" type="number" min="1" max="43200" value="${D.dauer}" required></div></div>
        <div class="hint">Ruft jemand nach der Sperre so weiter, dauert die nächste doppelt so lange, höchstens 30 Tage.</div>
        <div class="row"><div class="field"><label>Unterdrückte Rufnummer</label>${wahl("anonym", D.anonym, [["", "klingelt normal"],
            ...(ki(D.anonym === "ki") ? [["ki", "geht an den KI-Assistenten"]] : []), ["sperren", "wird abgewiesen"]])}</div>
          <div class="field"><label>Anrufe aus der Ferne</label>${wahl("fern", D.fern, [["", "klingeln normal"],
            ...(ki(D.fern) ? [["ausland", "Ausland: an den KI-Assistenten"], ["fern", "Alles außer nahen Vorwahlen: an den KI-Assistenten"]] : [])])}</div>
          <div class="field" data-nah ${D.fern === "fern" ? "" : "hidden"}><label>Nahe Vorwahlen</label><input name="nah" placeholder="069, 06109"
            value="${esc(D.nah.map(n => n.replace(/\*$/, "").replace(/^\+49/, "0")).join(", "))}"></div></div>
        <div class="hint">Gilt für Rufnummern, die an einen Anschluss oder eine Gruppe gehen. Deutsche Handynummern, Ausnahmen und Anrufer mit Namen
          im Telefonbuch klingeln immer direkt.</div>${ohneKi}
        <div class="actions"><button class="primary small" type="submit">Speichern</button></div><div class="msg"></div></form>
      <h2>Zurzeit gesperrt</h2><table><thead><tr><th>Anrufer</th><th>Anrufe</th><th>Seit</th><th>Bis</th><th></th></tr></thead><tbody>
        ${D.gesperrt.map(s => `<tr><td class="mono">${esc(s.wert)}</td><td>${s.anzahl}</td><td>${esc(zeit(s.seit))}</td><td>${esc(zeit(s.bis))}</td>
          <td><div class="actions">${knopf("gesperrt/entfernen", s.wert, "Entsperren")}${knopf("liste", s.wert, "Dauerhaft sperren")}</div></td></tr>`).join("")
          || `<tr><td class="empty" colspan="5">Zurzeit ist niemand von selbst gesperrt.</td></tr>`}</tbody></table>
      <h2>Sperrliste</h2>${tabelle("liste", "Noch niemand gesperrt.")}
      <h2>Ausnahmen (nie gesperrt)</h2><div class="body"><div class="hint">Immer dabei, die eigenen Rufnummern:
        <span class="mono">${D.eigene.map(esc).join(", ") || "noch keine"}</span></div></div>${tabelle("frei", "Keine weiteren Ausnahmen.")}
      <h2>Letzte Anrufe von draußen</h2><table><thead><tr><th>Zeit</th><th>Anrufer</th><th></th></tr></thead><tbody>
        ${D.letzte.map(a => `<tr><td>${esc(zeit(a.zeit))}</td><td class="mono">${a.wert ? esc(a.wert) : window.T("unterdrückt")} ${a.gesperrt ? badge("bad", "abgewiesen") : ""}</td>
          <td><div class="actions">${a.wert && !zu.has(a.wert) && !frei.has(a.wert) ? knopf("liste", a.wert, "Sperren") : ""}</div></td></tr>`).join("")
          || `<tr><td class="empty" colspan="3">Keine Anrufe seit dem letzten Start.</td></tr>`}</tbody></table><div class="body"><div class="msg" data-asmsg></div></div>`;
  }

  const beschaeftigt = () => [...karte.querySelectorAll("input,select")].some(f => f === document.activeElement
    || (f.tagName === "SELECT" ? [...f.options].some(o => o.selected !== o.defaultSelected) && f.value !== (f.querySelector("[selected]") || f.options[0]).value : f.value !== f.defaultValue));
  async function laden() {
    if (!offen() || (D && (document.hidden || beschaeftigt()))) return;
    const j = await api("/api/anrufsperre");
    if (!j.ok) { karte.innerHTML = `<h2>Anrufer sperren</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler")}</div></div>`; return; }
    D = j; zeigen();
  }
  async function senden(url, methode, daten, msg) {
    const j = await api(url, { method: methode, body: JSON.stringify(daten) });
    if (!j.ok) { showMsg(msg, false, j.error || "Fehler"); return false; }
    D = j; zeigen(); return true;
  }

  karte.addEventListener("click", (e) => {
    const b = e.target.closest("[data-as]");
    if (!b) return;
    b.disabled = true;
    senden(`/api/anrufsperre/${b.dataset.as}`, "POST", { wert: b.dataset.wert }, karte.querySelector("[data-asmsg]")).then(ok => { if (!ok) b.disabled = false; });
  });
  karte.addEventListener("change", (e) => { if (e.target.name === "fern") karte.querySelector("[data-nah]").hidden = e.target.value !== "fern"; });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, art = f.dataset.asform, w = Object.fromEntries(new FormData(f)), b = f.querySelector("[type=submit]");
    b.disabled = true;
    const ok = art ? await senden(`/api/anrufsperre/${art}`, "POST", w, f.querySelector(".msg"))
      : await senden("/api/anrufsperre", "PUT", { ...w, auto: !!w.auto, anzahl: +w.anzahl, minuten: +w.minuten, dauer: +w.dauer }, f.querySelector(".msg"));
    if (ok && !art) showMsg(karte.querySelector("form .msg"), true, "Gespeichert.");
    b.disabled = false;
  });
  addEventListener("hashchange", laden);
  setInterval(laden, 30000);
  laden();
})();
