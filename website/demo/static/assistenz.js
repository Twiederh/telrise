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
  let KI = {}, D = null, edit = "", stand_ = "", offen = false;     // offen: jemand ändert gerade etwas
  async function api(pfad, daten) {
    try {
      const r = await fetch(pfad, { method: daten ? "PUT" : "GET", headers: { "Content-Type": "application/json", "X-Telrise-Request": "1" }, body: daten && JSON.stringify(daten) });
      const j = await r.json();
      return r.ok ? j : { ok: false, error: j.error || `HTTP ${r.status}` };
    } catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  }
  const name = (n) => { const a = D.alle.find(x => x.nummer === n); return a && a.name ? `${a.name} (${n})` : n; };

  const person = (n, a) => `<div data-person="${esc(n)}" style="display:flex;gap:12px;align-items:center;margin-bottom:4px;flex-wrap:wrap">
    <label style="font-weight:normal;margin:0"><input type="checkbox" data-an style="width:auto" ${a.aus.includes(n) ? "" : "checked"}> <span>${esc(name(n))}</span></label>
    ${a.chef ? "" : `<label class="muted" style="font-weight:normal;margin:0"><input type="checkbox" data-darf style="width:auto" ${a.darf.includes(n) ? "checked" : ""}> darf diese Assistenz ändern</label>`}
    <button type="button" class="small danger" data-weg>Entfernen</button></div>`;
  const nummer = (x) => `<div data-durch style="display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap">
    <input name="d_nummer" list="ass-buch" style="flex:1 1 150px" value="${esc(x.nummer)}" placeholder="Name suchen oder Nummer" aria-label="Nummer">
    <input name="d_name" maxlength="60" style="flex:1 1 150px" value="${esc(x.name)}" placeholder="Name" aria-label="Name">
    <button type="button" class="small danger" data-weg>Entfernen</button></div>`;
  const wahl = (a, da) => `<option value="">+ Person hinzufügen</option>` + D.alle.filter(x => x.nummer !== a.nummer && !da.includes(x.nummer))
    .map(x => `<option value="${esc(x.nummer)}">${esc(name(x.nummer))}</option>`).join("");
  const stand = (a) => a.umleitung.length ? a.umleitung.map(x => `<span>${ARTEN[x]}</span>`).join(", ") : "";

  // Texte des KI-Assistenten, nur auf der Benutzerseite; der Administrator kann sie dort ausblenden (Karte KI-Empfang und KI-Assistent)
  const kiFelder = (nr) => KI[nr] ? `<div data-ki-texte>
      <div class="field"><label>Begrüßung</label><input name="begruessung" maxlength="4000" value="${esc(KI[nr].begruessung)}" placeholder="Leer = „Guten Tag, hier ist der digitale Assistent von …“"></div>
      <div class="field"><label>Anweisung</label><textarea name="anweisung" rows="4" maxlength="4000" style="width:100%;box-sizing:border-box" placeholder="Leer = eingebauter Text: Sie-Form, kurz, bietet Nachricht oder Handy an, nennt nie Gründe.">${esc(KI[nr].anweisung)}</textarea></div></div>` : "";
  const nurKi = (a) => `<h3>${esc(a.nummer)} ${esc(a.name)}</h3><form data-ass="${esc(a.nummer)}" data-nur-ki autocomplete="off">${kiFelder(a.nummer)}
      <div class="actions"><button class="primary small" type="submit">Speichern</button></div><div class="msg"></div></form>`;
  async function kiSpeichern(f) {
    const nr = f.dataset.ass, neu = {}, t = f.querySelector("[data-ki-texte]");
    if (!t) return { ok: true };
    for (const { name: k } of t.querySelectorAll("[name]")) if (f.elements[k].value.trim() !== KI[nr][k]) neu[k] = f.elements[k].value.trim();
    return Object.keys(neu).length ? api(`/api/ki/mein/${nr}`, neu) : { ok: true };
  }

  const form = (a) => `<form data-ass="${esc(a.nummer)}" ${a.chef ? "data-chef" : ""} autocomplete="off">
      ${a.ki_da || a.ki ? `<div class="field"><label style="font-weight:normal"><input type="checkbox" name="ki" style="width:auto" ${a.ki ? "checked" : ""}> <b>KI-Assistent</b></label>
        <div class="muted">An: Er geht dran und bietet die eingeschalteten Personen mit an. Aus: Die Personen klingeln direkt.</div></div>` : ""}
      ${a.chef ? "" : kiFelder(a.nummer)}
      <div class="field"><label>Personen</label><div data-personen>${a.personen.map(n => person(n, a)).join("")}</div>
        <select data-neu aria-label="Person hinzufügen" style="max-width:320px">${wahl(a, a.personen)}</select>
        <div class="muted">Ohne KI-Assistent gehen die Anrufe reihum an sie. Wer innerhalb einer Stunde wieder anruft, kommt zur gleichen Person. Nimmt sie nicht ab, klingelt die nächste.</div></div>
      <div class="field"><label>Klingeln je Person <span class="muted">(Sekunden, ohne KI-Assistent)</span></label><input name="sekunden" type="number" min="5" max="120" style="max-width:120px" value="${esc(a.sekunden)}"></div>
      <div class="field"><label>Kommt direkt durch</label>
        <div class="muted">Anrufe von diesen Nummern klingeln trotz Umleitung „Immer“ auf die Assistenz am Anschluss selbst. Interne Nummern gehen auch, unterdrückte nie.
          Die Personen der Assistenz und Anrufe, die sie weitergeben, kommen immer durch.</div>
        <label style="font-weight:normal"><input type="checkbox" name="buch" style="width:auto" ${a.buch ? "checked" : ""}> Alle aus dem Telefonbuch</label>
        <div class="muted">Zentrales und persönliches Telefonbuch des Anschlusses, ohne automatisch nachgeschlagene Namen. Weitere Nummern:</div>
        <div data-durch-liste>${a.durch.map(nummer).join("")}</div><button type="button" class="small" data-durch-neu>+ Nummer</button></div>
      ${a.chef ? `<div class="hint">${stand(a) ? `<b>Eingeschaltet:</b> ${stand(a)}` : "Noch nicht eingeschaltet."}</div>` : `<div class="field"><label>Wann nimmt die Assistenz an?</label>
        <div style="display:flex;gap:16px;flex-wrap:wrap">${Object.entries(ARTEN).map(([k, t]) => `<label style="font-weight:normal;margin:0"><input type="checkbox" name="wann" value="${k}" style="width:auto" ${a.umleitung.includes(k) ? "checked" : ""}> <span>${t}</span></label>`).join("")}</div>
        <div class="muted">Stellt die Rufumleitung mit um. Ohne „Immer“ klingelt es zuerst am Anschluss selbst. Was hier ausgeht, übernimmt das Postfach.</div></div>`}
      <div class="actions"><button class="primary small" type="submit">Speichern</button>${admin ? '<button class="small" type="button" data-zu>Abbrechen</button>' : ""}</div><div class="msg"></div></form>`;

  const ERKLAERUNG = "Der KI-Assistent, Personen oder beide nehmen Anrufe entgegen, jeder lässt sich einzeln ein- und ausschalten. Am Telefon der Assistenz steht vor dem Anrufer, für wen der Anruf ist. Nimmt niemand ab, geht er ins Postfach.";

  function zeigen() {
    if (!admin) {
      const rest = Object.values(KI).filter(k => !D.anschluesse.some(a => a.nummer === k.nummer && !a.chef));     // Assistenz stellt der Administrator ein
      karte.hidden = !D.anschluesse.length && !rest.length;
      karte.innerHTML = `<h2>Assistenz</h2><div class="body"><div class="hint">${ERKLAERUNG}</div>
        ${D.anschluesse.map(a => `${D.anschluesse.length > 1 || a.chef ? `<h3>${a.chef ? "<span>Assistenz von</span> " : ""}<span>${esc(a.nummer)} ${esc(a.name)}</span></h3>` : ""}${form(a)}`).join("")}${rest.length ? `<h2>KI-Assistent</h2>${rest.map(nurKi).join("")}` : ""}</div>`;
      return;
    }
    karte.innerHTML = `<h2>Assistenz (Chef und Sekretariat)</h2><div class="body"><div class="hint">${ERKLAERUNG}</div>
      <label style="font-weight:normal"><input type="checkbox" data-benutzer style="width:auto" ${D.benutzer ? "checked" : ""}> Benutzer dürfen ihre Assistenz auf ihrer Seite selbst einstellen</label>
      <div class="msg" data-m-benutzer></div></div>
      <table><thead><tr><th>Anschluss</th><th>Assistenz</th><th>Kommt direkt durch</th><th>Eingeschaltet</th><th></th></tr></thead><tbody>
      ${D.anschluesse.map(a => `<tr><td><span class="mono">${esc(a.nummer)}</span> ${esc(a.name)}</td>
        <td>${[...(a.ki ? ["<span>KI-Assistent</span>"] : []), ...a.personen.filter(n => !a.aus.includes(n)).map(n => `<span>${esc(name(n))}</span>`)].join(", ") || '<span class="muted">–</span>'}</td>
        <td>${[...(a.buch ? ["<span>Telefonbuch</span>"] : []), ...a.durch.map(x => esc(x.name || x.nummer))].join(", ") || '<span class="muted">–</span>'}</td>
        <td>${stand(a) || '<span class="muted">nein</span>'}</td>
        <td><div class="actions"><button class="small" data-auf="${esc(a.nummer)}">Bearbeiten</button></div></td></tr>
        ${edit === a.nummer ? `<tr><td colspan="5">${form(a)}</td></tr>` : ""}`).join("") || '<tr><td colspan="5"><div class="empty">Noch keine Anschlüsse.</div></td></tr>'}</tbody></table>`;
  }

  async function laden() {
    if (admin && location.hash !== "#assistenz") return;
    const j = await api(PFAD);
    if (!j.ok) { if (admin) karte.innerHTML = `<h2>Assistenz</h2><div class="body"><div class="msg bad">${esc(j.error)}</div></div>`; return; }
    if (!admin) {
      const k = await api("/api/ki/mein");
      KI = Object.fromEntries(((k.ok && k.assistenten) || []).map(x => [x.nummer, x]));
    }
    D = j; stand_ = JSON.stringify(j); offen = false; zeigen();
  }
  const personen = (f) => [...f.querySelectorAll("[data-person]")].map(x => x.dataset.person);
  const haken = (f, art, an) => [...f.querySelectorAll("[data-person]")].filter(x => x.querySelector(`[data-${art}]`).checked === an).map(x => x.dataset.person);
  const wahlNeu = (f) => { f.querySelector("[data-neu]").innerHTML = wahl({ nummer: f.dataset.ass }, personen(f)); };

  // Telefonbuch als Vorschlagsliste: erst laden, wenn jemand eine Nummer einträgt
  let buch = null;
  async function buchLaden() {
    if (buch) return;
    buch = [];
    const j = await api("/api/assistenz/buch");
    if (!j.ok) { buch = null; return; }
    buch = j.buch;
    const dl = document.createElement("datalist");
    dl.id = "ass-buch";
    dl.innerHTML = buch.map(x => `<option value="${esc(x.nummer)}">${esc(x.name)}</option>`).join("");
    document.body.appendChild(dl);
  }
  karte.addEventListener("focusin", (e) => { if (e.target.name === "d_nummer") buchLaden(); });

  karte.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.type !== "submit") offen = true;
    if (b.dataset.auf) { edit = edit === b.dataset.auf ? "" : b.dataset.auf; zeigen(); }
    else if (b.dataset.zu !== undefined) { edit = ""; zeigen(); }
    else if (b.dataset.durchNeu !== undefined) { buchLaden(); b.previousElementSibling.insertAdjacentHTML("beforeend", nummer({ nummer: "", name: "" })); }
    else if (b.dataset.weg !== undefined) { const f = b.closest("form"); b.parentElement.remove(); wahlNeu(f); }
  });
  karte.addEventListener("change", async (e) => {
    const t = e.target;
    offen = true;
    if (t.dataset.neu !== undefined && t.value) {
      const f = t.closest("form");
      f.querySelector("[data-personen]").insertAdjacentHTML("beforeend", person(t.value, { aus: [], darf: [], chef: f.dataset.chef !== undefined }));
      wahlNeu(f);
    } else if (t.name === "d_nummer") {
      const x = (buch || []).find(x => x.nummer === t.value.trim()), n = t.parentElement.querySelector("[name=d_name]");
      if (x && !n.value) n.value = x.name;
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
    const k = await kiSpeichern(f);
    const j = !k.ok || f.dataset.nurKi !== undefined ? k : await api(`${f.dataset.chef === undefined ? PFAD : "/api/assistenz/chef"}/${nr}`, { personen: personen(f), aus: haken(f, "an", false), ...(f.dataset.chef === undefined ? { darf: haken(f, "darf", true), wann: [...f.querySelectorAll("[name=wann]:checked")].map(x => x.value) } : {}), ...(f.elements.ki ? { ki: f.elements.ki.checked } : {}), sekunden: f.elements.sekunden.value, buch: f.elements.buch.checked,
      durch: [...f.querySelectorAll("[data-durch]")].map(z => ({ nummer: z.querySelector("[name=d_nummer]").value.trim(), name: z.querySelector("[name=d_name]").value.trim() })).filter(x => x.nummer || x.name) });
    b.disabled = false;
    if (!j.ok) { msg(f.querySelector(".msg"), false, j.error); return; }
    await laden();
    msg(karte.querySelector(`form[data-ass="${nr}"] .msg`), !j.warnung, j.warnung || "Gespeichert.");
    dispatchEvent(new Event("assistenz-geaendert"));
  });
  if (admin) addEventListener("hashchange", laden);
  else {                    // Schalter lassen sich auch in den Softphones ändern
    karte.addEventListener("input", () => { offen = true; });
    setInterval(async () => {
      if (!D || document.hidden || offen) return;
      const j = await api(PFAD);
      if (j.ok && !offen && JSON.stringify(j) !== stand_) { D = j; stand_ = JSON.stringify(j); zeigen(); }
    }, 5000);
  }
  laden();
})();
