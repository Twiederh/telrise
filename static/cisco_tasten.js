// Tab „Cisco-Telefone“ ohne CME: Karte „Leitungsvorlagen“ – Leitungen, BLF und Kurzwahl. Server: cisco_tasten.py.
(() => {
  const karte = document.getElementById("cisco-btn-card"), tab = document.getElementById("tab-cisco");
  if (!karte || !tab) return;
  const ART = { leitung: "Leitungstaste", blf: "BLF-Kurzwahl", blf_holen: "BLF-Kurzwahl mit Heranholen", kurzwahl: "Kurzwahl", tuer: "Tür öffnen", leer: "frei" };
  let S = null, offen = null, belegt = "";
  const url = (id) => `/api/cisco/tasten/${encodeURIComponent(id)}`;
  const zahl = (t, f) => t.tasten.filter(x => f(x.art)).length;

  function malen() {
    if (!S || S.ok === false) {
      karte.innerHTML = `<h2>Leitungsvorlagen</h2><div class="body">${S ? `<span class="bad-text">${esc(S.error || "Fehler beim Laden")}</span>` : "Lädt …"}</div>`;
      return;
    }
    karte.innerHTML = `<h2>Leitungsvorlagen <span class="count">${S.templates.length ? `(${S.templates.length})` : ""}</span></h2>
      <div class="body"><div class="hint">Art der zehn Tasten neben dem Display der Cisco 88xx: Leitung, BLF-Kurzwahl (zeigt, ob ein Anschluss
        spricht) oder Kurzwahl. Welche Nummer darauf liegt, legst du darunter je Telefon fest. Ohne Leitungsvorlage kommen erst die Leitungen des Telefons, dann seine Kurzwahlen aus dem Tab Telefonbuch.</div></div>
      <table><thead><tr><th>Name</th><th>Telefone</th><th>Leitungen</th><th>BLF</th><th>Kurzwahl</th><th></th></tr></thead><tbody>
      ${S.templates.map(t => `<tr><td>${esc(t.name)} ${t.standard ? badge(true, "Standard") : ""}</td>
        <td class="mono">${S.geraete.filter(g => g.wirksam === t.id).map(g => esc(g.name)).join("<br>") || '<span class="muted">keine</span>'}</td>
        <td>${zahl(t, a => a === "leitung")}</td><td>${zahl(t, a => a.startsWith("blf"))}</td><td>${zahl(t, a => a === "kurzwahl")}</td>
        <td><div class="actions"><button class="small" data-bt-edit="${esc(t.id)}">Bearbeiten</button>
          <button class="small danger" data-bt-weg="${esc(t.id)}">Löschen</button></div></td></tr>`).join("") || `<tr><td colspan="6" class="empty">Noch keine Leitungsvorlage.</td></tr>`}
      </tbody></table>
      <div class="body" style="border-top:1px solid var(--line)"><form id="f-bt-neu"><div class="row">
        <div><label>Name</label><input name="name" required maxlength="40" placeholder="z. B. Büro"></div>
        <div><label>Ausgangspunkt</label><select name="vorlage"><option value="">Eine Leitung</option>
          ${S.templates.map(t => `<option value="${esc(t.id)}">Kopie von ${esc(t.name)}</option>`).join("")}</select></div></div>
        <div class="actions"><button class="primary" type="submit">Leitungsvorlage anlegen</button></div><div class="msg"></div></form></div>
      <div class="body" id="bt-editor" style="border-top:1px solid var(--line)" hidden></div>
      ${S.geraete.length ? `<h2>Tasten je Telefon</h2><table><thead><tr><th>Telefon</th><th>Leitungsvorlage</th><th>Leitungen</th><th>Belegt</th><th></th></tr></thead><tbody>
      ${S.geraete.map(g => { const t = S.templates.find(x => x.id === g.wirksam), b = g.belegung || [];
        return `<tr><td class="mono">${esc(g.name)}</td><td>${t ? esc(t.name) : '<span class="muted">keins</span>'}</td><td class="mono">${esc(g.leitungen.join(", "))}</td>
          <td>${t ? `${b.filter(x => x.number).length} von ${b.length} BLF/Kurzwahl` : ""}${(g.ohne_platz || []).length ? `<br><span class="bad-text">Kein Platz für: ${esc(g.ohne_platz.join(", "))}</span>` : ""}${g.modul.length ? `${t ? "<br>" : ""}Beistellmodul: ${g.modul.filter(x => x.number).length} von ${g.modul.length}` : ""}</td>
          <td>${t || g.modul.length ? `<button class="small" data-bel="${esc(g.name)}">Tasten belegen</button>` : '<span class="muted">erst eine Leitungsvorlage zuordnen</span>'}</td></tr>`; }).join("")}</tbody></table>` : ""}
      <div class="body" id="bt-belegen" hidden></div>`;
    if (offen) editor();
    if (belegt) belegen(belegt);
  }

  function hinweise() {
    const n = offen.tasten.filter(t => t.art === "leitung").length;
    return S.geraete.filter(g => offen.telefone.includes(g.name) && g.leitungen.length > n)
      .map(g => `<div class="hint">${esc(g.name)} hat ${g.leitungen.length} Nummern, die Leitungsvorlage ${n}: Die übrigen fehlen am Telefon.</div>`).join("");
  }

  // Tasten eines Telefons belegen: Die Art kommt aus der Leitungsvorlage, hier nur Nummer und Beschriftung
  function belegenZeile(g, t, i, stelle) {
    const kopf = `<td>${i + 1} <span class="muted">${i < 5 ? "links" : "rechts"}</span></td><td>${ART[t.art]}</td>`;
    const wahl = (wert, leer, liste) => `<option value="">${leer}</option>${wert && !liste.some(a => a.nummer === wert) ? `<option value="${esc(wert)}" selected>${esc(wert)} (gibt es nicht mehr)</option>` : ""}
      ${liste.map(a => `<option value="${esc(a.nummer)}" ${a.nummer === wert ? "selected" : ""}>${esc(a.nummer)} ${esc(a.name || "")}</option>`).join("")}`;
    if (t.art === "leer") return "";
    if (t.art === "tuer") return `<tr>${kopf}<td class="muted">im Gespräch mit der Türklingel (Tab Türöffner)</td><td></td></tr>`;
    if (t.art === "leitung") return `<tr>${kopf}<td>${stelle === 0 ? `<span class="mono">${esc(g.nummer)}</span> <span class="muted">Nummer des Telefons</span>`
      : `<select data-bel-l aria-label="Taste ${i + 1}: Leitung">${wahl(g.leitungen[stelle] || "", "keine", S.anschluesse.filter(a => a.nummer !== g.nummer))}</select>`}</td><td></td></tr>`;
    const k = (g.belegung || []).find(x => x.taste === i + 1) || { number: "", label: "" };
    return `<tr data-bel-t="${i + 1}">${kopf}<td>${t.art === "kurzwahl"
      ? `<input data-bel-n list="bel-dl" value="${esc(k.number)}" maxlength="40" placeholder="Name suchen oder Nummer" aria-label="Taste ${i + 1}: Nummer">`
      : `<select data-bel-n aria-label="Taste ${i + 1}: Anschluss">${wahl(k.number, "keine", S.anschluesse)}</select>`}</td>
      <td><input data-bel-b value="${esc(k.label)}" maxlength="30" placeholder="wie Nummer" aria-label="Taste ${i + 1}: Beschriftung"></td></tr>`;
  }

  // Tasten hinter der Leitungsvorlage und am Beistellmodul: auch die Art ist wählbar
  const freieZeile = (x, m) => `<tr ${m ? "data-bel-m" : "data-bel-t"}="${x.taste}"><td>${x.taste}${m ? "" : ` <span class="muted">${x.taste <= 5 ? "links" : "rechts"}</span>`}</td><td><select data-bel-a aria-label="Taste ${x.taste}: Art">${["kurzwahl", "blf", "blf_holen"].map(a => `<option value="${a}" ${a === x.art ? "selected" : ""}>${ART[a]}</option>`).join("")}</select></td>
          <td><input data-bel-n list="bel-dl" value="${esc(x.number)}" maxlength="40" placeholder="Name suchen oder Nummer" aria-label="Taste ${x.taste}: Nummer"></td>
          <td><input data-bel-b value="${esc(x.label)}" maxlength="30" placeholder="wie Nummer" aria-label="Taste ${x.taste}: Beschriftung"></td></tr>`;

  function belegen(name) {
    const ed = document.getElementById("bt-belegen"), g = S.geraete.find(x => x.name === name);
    const t = g && S.templates.find(x => x.id === g.wirksam);
    const da = !!g && (!!t || g.modul.length > 0);
    belegt = da ? name : "";
    ed.hidden = !da;
    if (!da) { ed.innerHTML = ""; return; }
    let n = -1;
    ed.innerHTML = `<form id="f-bel"><h3>Tasten von ${esc(name)} belegen</h3>
      <div class="hint">${t ? `Die Art der Tasten am Telefon kommt aus der Leitungsvorlage „${esc(t.name)}“, dahinter ist sie frei wählbar.` : "Die Tasten am Telefon selbst belegst du mit einer Leitungsvorlage oder im Tab Telefonbuch."} Nach dem Speichern startet das Telefon neu.</div>
      <table><thead><tr><th>Taste</th><th>Art</th><th>Belegung</th><th>Beschriftung</th></tr></thead><tbody>
      ${t ? t.tasten.map((x, i) => belegenZeile(g, x, i, x.art === "leitung" ? ++n : 0)).join("") + (g.belegung || []).filter(x => x.frei).map(x => freieZeile(x)).join("") : ""}
      ${g.modul.map((x, i) => `${i === 0 || g.modul[i - 1].modul !== x.modul ? `<tr><td colspan="4"><b>Beistellmodul${g.modul.at(-1).modul > 1 ? " " + x.modul : ""}</b></td></tr>` : ""}
        ${freieZeile(x, true)}`).join("")}</tbody></table>
      <datalist id="bel-dl">${[...S.anschluesse, ...S.telefonbuch].map(a => `<option value="${esc(a.nummer)}">${esc(a.name || "intern")}</option>`).join("")}</datalist>
      <div class="actions"><button class="primary" type="submit">Speichern und neu starten</button><button type="button" data-bel-zu="1">Schließen</button></div><div class="msg"></div></form>`;
  }

  function editor() {
    const ed = document.getElementById("bt-editor");
    ed.hidden = false;
    ed.innerHTML = `<form id="f-bt"><h3>Leitungsvorlage „${esc(offen.name)}“</h3>
      <div class="row"><div><label>Name</label><input name="name" required maxlength="40" value="${esc(offen.name)}"></div></div>
      <label class="check"><input type="checkbox" name="standard" ${offen.standard ? "checked" : ""}> Standard: gilt für alle Cisco 88xx ohne eigene Auswahl</label>
      <h3>Telefone</h3>
      ${S.geraete.map(g => `<label class="check"><input type="checkbox" name="telefon" value="${esc(g.name)}" ${offen.telefone.includes(g.name) ? "checked" : ""}>
        <span class="mono">${esc(g.name)}</span>&nbsp;(${esc(g.nummer)})${!g.tasten && g.template ? `<span class="muted">&nbsp;– aus Telefonvorlage ${esc(g.template)}</span>` : ""}</label>`).join("") || '<div class="muted">Noch kein Cisco 88xx angelegt.</div>'}
      <div id="bt-hinweise">${hinweise()}</div>
      <h3>Tasten</h3>
      <div class="hint">Taste 1–5 links, 6–10 rechts neben dem Display, jeweils von oben. Die Nummern dazu stehen unten unter „Tasten je Telefon“.
        Auf die Tasten hinter der letzten hier belegten kommen die übrigen BLF- und Kurzwahltasten des Telefons, sie rücken also mit. „frei“ dazwischen bleibt leer.
        „Mit Heranholen“: Klingelt der Anschluss, nimmt ein Druck auf die Taste den Anruf an.</div>
      <table><thead><tr><th>Taste</th><th>Art</th></tr></thead><tbody>
      ${offen.tasten.map((t, i) => `<tr data-bt-i="${i}"><td>${i + 1} <span class="muted">${i < 5 ? "links" : "rechts"}</span></td>
        <td><select data-bt-f="art" aria-label="Taste ${i + 1}: Art">${Object.keys(ART).map(a => `<option value="${a}" ${a === t.art ? "selected" : ""}>${ART[a]}</option>`).join("")}</select></td></tr>`).join("")}
      </tbody></table>
      <label class="check"><input type="checkbox" name="neustart" ${offen.neustart ? "checked" : ""}> Betroffene Telefone danach neu starten</label>
      <div class="actions"><button class="primary" type="submit">Speichern</button><button type="button" data-bt-zu="1">Schließen</button></div><div class="msg"></div></form>`;
  }

  function merken() {                        // Eingaben behalten, bevor der Editor neu gemalt wird
    const f = document.getElementById("f-bt");
    if (!f) return;
    Object.assign(offen, { name: f.name.value, standard: f.standard.checked, neustart: f.neustart.checked,
      telefone: [...f.querySelectorAll("[name=telefon]:checked")].map(x => x.value) });
    f.querySelectorAll("[data-bt-i]").forEach(z => z.querySelectorAll("[data-bt-f]").forEach(x => { offen.tasten[+z.dataset.btI][x.dataset.btF] = x.value; }));
  }

  function bearbeiten(id) {
    const t = structuredClone(S.templates.find(x => x.id === id));
    while (t.tasten.length < S.max) t.tasten.push({ art: "leer" });
    offen = { ...t, telefone: S.geraete.filter(g => g.tasten === id).map(g => g.name), neustart: true };
    editor();
    document.getElementById("bt-editor").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function laden() { const r = await api("/api/cisco/tasten"); if (offen) merken(); S = r; malen(); }

  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]"), msg = f.querySelector(".msg");
    btn.disabled = true;
    try {
      if (f.id === "f-bt-neu") {
        const r = await api("/api/cisco/tasten", { method: "POST", body: JSON.stringify({ name: f.name.value, vorlage: f.vorlage.value }) });
        if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
        S = r; offen = null; malen(); bearbeiten(r.id); dispatchEvent(new Event("cisco-sets"));
        return;
      }
      if (f.id === "f-bel") {
        const name = belegt;
        const r = await api(`/api/cisco/belegung/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({
          leitungen: [...f.querySelectorAll("[data-bel-l]")].map(x => x.value).filter(Boolean),
          speed: [...f.querySelectorAll("[data-bel-t]")].map(z => ({ taste: +z.dataset.belT, art: z.querySelector("[data-bel-a]")?.value, number: z.querySelector("[data-bel-n]").value.trim(),
            label: z.querySelector("[data-bel-b]").value.trim() })).filter(x => x.number),
          modul: [...f.querySelectorAll("[data-bel-m]")].map(z => ({ taste: +z.dataset.belM, art: z.querySelector("[data-bel-a]").value,
            number: z.querySelector("[data-bel-n]").value.trim(), label: z.querySelector("[data-bel-b]").value.trim() })).filter(x => x.number) }) });
        if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
        if (offen) merken();
        S = r; malen();
        showMsg(document.querySelector("#f-bel .msg"), true, "Gespeichert, das Telefon startet neu.");
        dispatchEvent(new Event("cisco-geaendert"));
        return;
      }
      merken();
      const { id, name, standard, tasten, telefone, neustart } = offen;
      const r = await api(url(id), { method: "PUT", body: JSON.stringify({ name, standard, tasten, telefone, neustart }) });
      if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
      S = r; malen();
      showMsg(document.querySelector("#f-bt .msg"), true, r.neu_gestartet.length ? `Gespeichert, Neustart: ${r.neu_gestartet.join(", ")}.` : "Gespeichert.");
      dispatchEvent(new Event("cisco-geaendert")); dispatchEvent(new Event("cisco-sets"));
    } finally { btn.disabled = false; }
  });

  karte.addEventListener("change", (e) => {
    const x = e.target;
    if (x.name === "telefon" && x.closest("#f-bt")) { merken(); document.getElementById("bt-hinweise").innerHTML = hinweise(); return; }
    if (x.dataset.btF) { merken(); document.getElementById("bt-hinweise").innerHTML = hinweise(); return; }
    if (x.dataset.belN === undefined) return;
    const b = x.closest("tr").querySelector("[data-bel-b]");      // Beschriftung aus dem Namen vorschlagen
    if (!b.value) b.value = ([...S.anschluesse, ...S.telefonbuch].find(a => a.nummer === x.value.trim()) || {}).name?.slice(0, 30) || "";
  });

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const d = b.dataset;
    if (d.btEdit) bearbeiten(d.btEdit);
    else if (d.bel) { belegen(d.bel); document.getElementById("bt-belegen").scrollIntoView({ behavior: "smooth", block: "start" }); }
    else if (d.belZu) { belegt = ""; document.getElementById("bt-belegen").hidden = true; }
    else if (d.btZu) { offen = null; document.getElementById("bt-editor").hidden = true; }
    else if (d.btWeg) {
      if (!confirm("Leitungsvorlage löschen?")) return;
      const r = await api(url(d.btWeg), { method: "DELETE" });
      if (!r.ok) { alert(r.error || "Fehler"); return; }
      if (offen && offen.id === d.btWeg) offen = null;
      S = r; malen(); dispatchEvent(new Event("cisco-sets"));
    }
  });

  const oeffnen = () => { if (location.hash === "#cisco") { if (!S) malen(); laden(); } };
  addEventListener("hashchange", oeffnen);
  addEventListener("cisco-templates", laden);
  addEventListener("cisco-set", async (e) => {              // „Bearbeiten“ in der Telefonvorlage (cisco_templates.js)
    if (e.detail.feld !== "tasten") return;
    await laden();
    if (S.ok !== false && S.templates.some(t => t.id === e.detail.id)) bearbeiten(e.detail.id);
  });
  addEventListener("cisco-modul", laden);
  oeffnen();
})();
