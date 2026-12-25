// Assistenz (Chef und Sekretariat, nur ohne CME): wer die Anrufe eines Anschlusses annimmt, Personen, KI-Assistent oder beides, und welche
// Nummern direkt durchkommen. Tab „Assistenz“ der Verwaltung (#assistenz-card) und Karte der Benutzerseite (#u-assistenz).
// Server: assistenz.py. Eingeschaltet wird sie mit der Rufumleitung auf „Assistenz“.
(() => {
  const admin = document.getElementById("assistenz-card"), karte = admin || document.getElementById("u-assistenz");
  if (!karte) return;
  const PFAD = admin ? "/api/assistenz" : "/api/assistenz/mein";
  const ARTEN = { immer: "Immer", besetzt: "Wenn besetzt", keine: "Wenn niemand abnimmt" };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const msg = (el, ok, text) => { if (el) { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; } };
  let D = null, edit = "";
  async function api(pfad, daten) {
    try {
      const r = await fetch(pfad, { method: daten ? "PUT" : "GET", headers: { "Content-Type": "application/json", "X-Telrise-Request": "1" }, body: daten && JSON.stringify(daten) });
      const j = await r.json();
      return r.ok ? j : { ok: false, error: j.error || `HTTP ${r.status}` };
    } catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  }
  const name = (n) => { const a = D.alle.find(x => x.nummer === n); return a && a.name ? `${a.name} (${n})` : n; };

  const person = (n) => `<div data-person="${esc(n)}" style="display:flex;gap:8px;align-items:center;margin-bottom:4px"><span>${esc(name(n))}</span>
    <button type="button" class="small danger" data-weg>Entfernen</button></div>`;
  const nummer = (x) => `<div data-durch style="display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap">
    <input name="d_nummer" inputmode="tel" style="flex:1 1 150px" value="${esc(x.nummer)}" placeholder="+491701234567" aria-label="Nummer">
    <input name="d_name" maxlength="60" style="flex:1 1 150px" value="${esc(x.name)}" placeholder="Name" aria-label="Name">
    <button type="button" class="small danger" data-weg>Entfernen</button></div>`;
  const wahl = (a, da) => `<option value="">+ Person hinzufügen</option>` + D.alle.filter(x => x.nummer !== a.nummer && !da.includes(x.nummer))
    .map(x => `<option value="${esc(x.nummer)}">${esc(name(x.nummer))}</option>`).join("");
  const stand = (a) => a.umleitung.length ? a.umleitung.map(x => `<span>${ARTEN[x]}</span>`).join(", ") : "";

  const form = (a) => `<form data-ass="${esc(a.nummer)}" autocomplete="off">
      <div class="field"><label>Anrufe nehmen an</label><div data-personen>${a.personen.map(person).join("")}</div>
        <select data-neu aria-label="Person hinzufügen" style="max-width:320px">${wahl(a, a.personen)}</select></div>
      ${a.ki_da || a.ki ? `<div class="field"><label style="font-weight:normal"><input type="checkbox" name="ki" style="width:auto" ${a.ki ? "checked" : ""}> KI-Assistent</label>
        <div class="muted">Mit Personen: Er geht dran, wenn von ihnen niemand abnimmt. Ohne Personen: sofort.</div></div>` : ""}
      <div class="field"><label>Klingeln bei den Personen <span class="muted">(Sekunden)</span></label><input name="sekunden" type="number" min="5" max="120" style="max-width:120px" value="${esc(a.sekunden)}"></div>
      <div class="field"><label>Kommt direkt durch</label>
        <div class="muted">Anrufe von diesen Nummern klingeln trotz Umleitung „Immer“ auf Assistenz oder KI-Assistent am Anschluss selbst. Interne Nummern gehen auch, unterdrückte nie.
          Die Personen der Assistenz und Anrufe, die sie weitergeben, kommen immer durch.</div>
        <div data-durch-liste>${a.durch.map(nummer).join("")}</div><button type="button" class="small" data-durch-neu>+ Nummer</button></div>
      <div class="hint">${stand(a) ? `<b>Eingeschaltet:</b> ${stand(a)}` : "Noch nicht eingeschaltet. Nach dem Speichern bei der Rufumleitung „Assistenz“ wählen."}</div>
      <div class="actions"><button class="primary small" type="submit">Speichern</button>${admin ? '<button class="small" type="button" data-zu>Abbrechen</button>' : ""}</div><div class="msg"></div></form>`;

  const ERKLAERUNG = "Personen, der KI-Assistent oder beide nehmen Anrufe entgegen. Am Telefon der Assistenz steht vor dem Anrufer, für wen der Anruf ist. Nimmt niemand ab, geht er ins Postfach.";

  function zeigen() {
    if (!admin) {
      karte.hidden = !D.anschluesse.length;
      karte.innerHTML = `<h2>Assistenz</h2><div class="body"><div class="hint">${ERKLAERUNG}</div>
        ${D.anschluesse.map(a => `${D.anschluesse.length > 1 ? `<h3>${esc(a.nummer)} ${esc(a.name)}</h3>` : ""}${form(a)}`).join("")}</div>`;
      return;
    }
    karte.innerHTML = `<h2>Assistenz (Chef und Sekretariat)</h2><div class="body"><div class="hint">${ERKLAERUNG}</div>
      <div class="hint">Einschalten: im Tab Rufumleitung und Rechte beim Anschluss „Assistenz“ wählen, immer, wenn besetzt oder wenn niemand abnimmt.</div>
      <label style="font-weight:normal"><input type="checkbox" data-benutzer style="width:auto" ${D.benutzer ? "checked" : ""}> Benutzer dürfen ihre Assistenz auf ihrer Seite selbst einstellen</label>
      <div class="msg" data-m-benutzer></div></div>
      <table><thead><tr><th>Anschluss</th><th>Assistenz</th><th>Kommt direkt durch</th><th>Eingeschaltet</th><th></th></tr></thead><tbody>
      ${D.anschluesse.map(a => `<tr><td><span class="mono">${esc(a.nummer)}</span> ${esc(a.name)}</td>
        <td>${[...a.personen.map(n => `<span>${esc(name(n))}</span>`), ...(a.ki ? ["<span>KI-Assistent</span>"] : [])].join(", ") || '<span class="muted">–</span>'}</td>
        <td>${a.durch.map(x => esc(x.name || x.nummer)).join(", ") || '<span class="muted">–</span>'}</td>
        <td>${stand(a) || '<span class="muted">nein</span>'}</td>
        <td><div class="actions"><button class="small" data-auf="${esc(a.nummer)}">Bearbeiten</button></div></td></tr>
        ${edit === a.nummer ? `<tr><td colspan="5">${form(a)}</td></tr>` : ""}`).join("") || '<tr><td colspan="5"><div class="empty">Noch keine Anschlüsse.</div></td></tr>'}</tbody></table>`;
  }

  async function laden() {
    if (admin && location.hash !== "#assistenz") return;
    const j = await api(PFAD);
    if (!j.ok) { if (admin) karte.innerHTML = `<h2>Assistenz</h2><div class="body"><div class="msg bad">${esc(j.error)}</div></div>`; return; }
    D = j; zeigen();
  }
  const personen = (f) => [...f.querySelectorAll("[data-person]")].map(x => x.dataset.person);
  const wahlNeu = (f) => { f.querySelector("[data-neu]").innerHTML = wahl({ nummer: f.dataset.ass }, personen(f)); };

  karte.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.auf) { edit = edit === b.dataset.auf ? "" : b.dataset.auf; zeigen(); }
    else if (b.dataset.zu !== undefined) { edit = ""; zeigen(); }
    else if (b.dataset.durchNeu !== undefined) b.previousElementSibling.insertAdjacentHTML("beforeend", nummer({ nummer: "", name: "" }));
    else if (b.dataset.weg !== undefined) { const f = b.closest("form"); b.parentElement.remove(); wahlNeu(f); }
  });
  karte.addEventListener("change", async (e) => {
    const t = e.target;
    if (t.dataset.neu !== undefined && t.value) {
      const f = t.closest("form");
      f.querySelector("[data-personen]").insertAdjacentHTML("beforeend", person(t.value));
      wahlNeu(f);
    } else if (t.dataset.benutzer !== undefined) {
      const j = await api(PFAD, { benutzer: t.checked });
      D.benutzer = t.checked;
      msg(karte.querySelector("[data-m-benutzer]"), j.ok, j.ok ? "Gespeichert." : j.error);
    }
  });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault(); e.stopPropagation();
    const f = e.target, nr = f.dataset.ass, b = f.querySelector("[type=submit]");
    b.disabled = true;
    const j = await api(`${PFAD}/${nr}`, { personen: personen(f), ...(f.elements.ki ? { ki: f.elements.ki.checked } : {}), sekunden: f.elements.sekunden.value,
      durch: [...f.querySelectorAll("[data-durch]")].map(z => ({ nummer: z.querySelector("[name=d_nummer]").value.trim(), name: z.querySelector("[name=d_name]").value.trim() })).filter(x => x.nummer || x.name) });
    b.disabled = false;
    if (!j.ok) { msg(f.querySelector(".msg"), false, j.error); return; }
    await laden();
    msg(karte.querySelector(`form[data-ass="${nr}"] .msg`), !j.warnung, j.warnung || "Gespeichert.");
    dispatchEvent(new Event("assistenz-geaendert"));
  });
  if (admin) addEventListener("hashchange", laden);
  laden();
})();
