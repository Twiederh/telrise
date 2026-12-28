// Karte „Voicemail-Ansagen“ im gleichnamigen Tab (nur ohne CME): Stimme mit Hörprobe, Begrüßung je Postfach.
// Server: vm_ansagen.py. Helfer aus anlage.js ($, esc, api, badge, showMsg). Lädt erst beim Öffnen.
(() => {
  const karte = document.getElementById("vmansagen-card");
  if (!karte) return;
  const offen = () => location.hash === "#vmansagen";
  const ton = new Audio();
  let D = null, spielt = null;

  const stopp = () => { ton.pause(); if (spielt) spielt.textContent = "▶ Anhören"; spielt = null; };
  ton.onended = stopp;
  const zustand = (p) => p.eigene ? badge("neutral", "selbst aufgenommen, geht vor") : !D.stimme ? ""
    : p.fertig ? badge("ok", "fertig") : D.laeuft ? badge("warn", "wird erzeugt …") : badge("warn", "allgemeine Begrüßung ohne Namen");
  const anhoeren = (url) => `<button class="small" type="button" data-ton="${esc(url)}">▶ Anhören</button>`;

  const sprache = (id) => D.stimmen.find(s => s.id === id)?.sprache ?? "de";

  function zeigen() {
    stopp();
    karte.innerHTML = `<h2>Voicemail-Ansagen</h2><form class="body" autocomplete="off">
      <div class="hint">Stimme für Begrüßung und Menü der Voicemail. Die Hörprobe klingt wie am Telefon in HD.</div>
      <table><tbody>
        <tr><td><label class="check"><input type="radio" name="stimme" value="" ${D.stimme ? "" : "checked"}> Asterisk-Ansagen (wie bisher)</label></td><td></td></tr>
        ${D.stimmen.map(s => `<tr><td><label class="check"><input type="radio" name="stimme" value="${esc(s.id)}" ${s.id === D.stimme ? "checked" : ""}> ${esc(s.name)} <span class="muted">${esc(s.sprachname || (s.sprache === "en" ? "Englisch" : "Deutsch"))}</span></label></td>
          <td>${anhoeren(`/api/voicemail-ansagen/probe/${s.id}`)}</td></tr>`).join("")}</tbody></table>
      <h3>Begrüßungen</h3>
      <div class="hint">${D.schluessel ? "Die Texte gehen zum Vorlesen an Google, auch die Namen darin. Leer lassen = Standardtext."
        : "Mit Namen nur, wenn im KI-Empfang ein Schlüssel für Gemini eingetragen ist. Ohne ihn hören Anrufer eine allgemeine Begrüßung in der gewählten Stimme."}</div>
      <div class="hint">Eigene Texte bitte in der Sprache der gewählten Stimme schreiben, sie werden nicht übersetzt.</div>
      <table><thead><tr><th>Postfach</th><th>Begrüßung</th><th></th></tr></thead><tbody>
        ${D.postfaecher.map(p => `<tr><td><span class="mono">${esc(p.nummer)}</span> ${esc(p.name)}</td>
          <td><textarea rows="3" maxlength="500" data-nr="${esc(p.nummer)}" placeholder="${esc(p.standards[sprache(D.stimme)])}" style="width:100%">${esc(p.text)}</textarea></td>
          <td>${zustand(p)} ${p.fertig ? anhoeren(`/api/voicemail-ansagen/gruss/${p.nummer}?t=${Date.now()}`) : ""}</td></tr>`).join("")
          || `<tr><td class="empty" colspan="3">Noch kein Postfach eingeschaltet.</td></tr>`}</tbody></table>
      <div class="actions"><button class="primary" type="submit">Speichern</button></div>
      <div class="msg ${D.fehler ? "bad" : ""}">${D.fehler ? esc(`Begrüßung noch nicht erzeugt: ${D.fehler} Telrise versucht es stündlich selbst, bis dahin gilt die allgemeine Begrüßung.`) : ""}</div></form>`;
  }

  const geaendert = () => [...karte.querySelectorAll("textarea,input")].some(f => f.type === "radio" ? f.checked !== f.defaultChecked : f.value !== f.defaultValue);
  async function laden() {
    if (!offen() || (D && (document.hidden || spielt || geaendert() || karte.contains(document.activeElement)))) return;
    const j = await api("/api/voicemail-ansagen");
    if (!j.ok) { karte.innerHTML = `<h2>Voicemail-Ansagen</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler")}</div></div>`; return; }
    D = j; zeigen();
  }

  karte.addEventListener("click", (e) => {
    const b = e.target.closest("[data-ton]");
    if (!b) return;
    const war = spielt === b;
    stopp();
    if (war) return;
    spielt = b; b.textContent = "■ Stopp"; ton.src = b.dataset.ton;
    ton.play().catch(f => { if (f.name !== "AbortError") { stopp(); showMsg(karte.querySelector(".msg"), false, "Die Ansage lässt sich nicht abspielen."); } });
  });
  karte.addEventListener("change", (e) => {       // Standardtext in der Sprache der Stimme
    if (e.target.name === "stimme") for (const t of karte.querySelectorAll("[data-nr]"))
      t.placeholder = D.postfaecher.find(p => p.nummer === t.dataset.nr).standards[sprache(e.target.value)];
  });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, b = f.querySelector("[type=submit]");
    b.disabled = true;
    const texte = Object.fromEntries([...f.querySelectorAll("[data-nr]")].map(t => [t.dataset.nr, t.value]));
    const j = await api("/api/voicemail-ansagen", { method: "PUT", body: JSON.stringify({ stimme: f.elements.stimme.value, texte }) });
    b.disabled = false;
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    D = j; zeigen();
    showMsg(karte.querySelector(".msg"), true, j.stimme && j.schluessel ? "Gespeichert. Neue Begrüßungen entstehen in wenigen Sekunden." : "Gespeichert.");
    setTimeout(laden, 8000);
  });
  addEventListener("hashchange", laden);
  setInterval(laden, 15000);
  laden();
})();
