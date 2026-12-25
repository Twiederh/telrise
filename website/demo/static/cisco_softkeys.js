// Tab „Cisco-Telefone“ ohne CME: Karte „Bedienungsvorlagen“ – Tasten am Display je Zustand. Server: cisco_softkeys.py.
(() => {
  const karte = document.getElementById("cisco-sk-card"), tab = document.getElementById("tab-cisco");
  if (!karte || !tab) return;
  const NAMEN = { Redial: "Wahlwiederholung", NewCall: "Neuer Anruf", Hold: "Halten", Transfer: "Übergabe", CFwdALL: "Rufumleitung", "<<": "Ziffer löschen",
    EndCall: "Auflegen", Resume: "Fortsetzen", Answer: "Annehmen", Join: "Verbinden (Join)", MeetMe: "MeetMe", PickUp: "Heranholen", GPickUp: "Heranholen (Gruppe)",
    RmLstC: "Letzten entfernen", DirTrfr: "Direkte Übergabe", Select: "Auswählen", Dial: "Wählen", DND: "Nicht stören", Mobility: "Mobilität", HLog: "Gruppe an/aus",
    Recents: "Anruflisten", Favorites: "Favoriten", Contacts: "Kontakte", Messages: "Nachrichten", Settings: "Einstellungen", Apps: "Anwendungen",
    Confrn: "Konferenz", Park: "Parken", iDivert: "Umleiten zur Voicemail" };
  const ZUSTAND = { "On Hook": "Ruhe", Connected: "Im Gespräch", "Ring In": "Eingehender Anruf", "On Hold": "Gehalten", "Off Hook": "Hörer abgehoben",
    "Digits After First": "Beim Wählen", "Ring Out": "Es klingelt beim anderen", "Remote In Use": "Leitung an anderem Gerät belegt", "Connected Transfer": "Während der Übergabe",
    "Connected Conference": "In der Konferenz", "Local Conferenced": "Eigene Konferenz", "Off Hook With Feature": "Abgehoben mit Funktion", "Connected No Feature": "Gespräch ohne Funktionen" };
  // Diese Tasten schicken eine Cisco-eigene Anfrage, die es nur am Cisco-Server gibt
  const OHNE = ["Confrn", "Park", "iDivert", "PickUp", "GPickUp", "MeetMe", "Join", "Mobility", "HLog", "RmLstC"];
  let S = null, offen = null;
  const url = (id) => `/api/cisco/softkeys/${encodeURIComponent(id)}`;
  const nam = (t) => `${NAMEN[t] || t}${OHNE.includes(t) ? " *" : ""}`;

  function malen() {
    if (!S || S.ok === false) {
      karte.innerHTML = `<h2>Bedienungsvorlagen</h2><div class="body">${S ? `<span class="bad-text">${esc(S.error || "Fehler beim Laden")}</span>` : "Lädt …"}</div>`;
      return;
    }
    karte.innerHTML = `<h2>Bedienungsvorlagen <span class="count">${S.templates.length ? `(${S.templates.length})` : ""}</span></h2>
      <div class="body"><div class="hint">Welche Tasten unten am Display der Cisco 88xx stehen, je nach Zustand des Telefons. Ohne Bedienungsvorlage gelten die Standardtasten.
        Telefone übernehmen Änderungen beim Neustart.</div></div>
      <table><thead><tr><th>Name</th><th>Telefone</th><th>Ruhe</th><th>Im Gespräch</th><th>Eingehend</th><th></th></tr></thead><tbody>
      ${S.templates.map(t => `<tr><td>${esc(t.name)} ${t.standard ? badge(true, "Standard") : ""}</td>
        <td class="mono">${S.geraete.filter(g => g.wirksam === t.id).map(g => esc(g.name)).join("<br>") || '<span class="muted">keine</span>'}</td>
        ${["On Hook", "Connected", "Ring In"].map(z => `<td>${t.sets[z].map(k => esc(NAMEN[k] || k)).join(", ")}</td>`).join("")}
        <td><div class="actions"><button class="small" data-sk-edit="${esc(t.id)}">Bearbeiten</button>
          <button class="small danger" data-sk-weg="${esc(t.id)}">Löschen</button></div></td></tr>`).join("") || `<tr><td colspan="6" class="empty">Noch keine Bedienungsvorlage.</td></tr>`}
      </tbody></table>
      <div class="body" style="border-top:1px solid var(--line)"><form id="f-sk-neu"><div class="row">
        <div><label>Name</label><input name="name" required maxlength="40" placeholder="z. B. Büro"></div>
        <div><label>Ausgangspunkt</label><select name="vorlage"><option value="klassisch">Klassisch (mit Konferenz, Parken, Umleiten)</option><option value="standard">Standardtasten</option>
          ${S.templates.map(t => `<option value="${esc(t.id)}">Kopie von ${esc(t.name)}</option>`).join("")}</select></div></div>
        <div class="actions"><button class="primary" type="submit">Bedienungsvorlage anlegen</button></div><div class="msg"></div></form></div>
      <div class="body" id="sk-editor" style="border-top:1px solid var(--line)" hidden></div>`;
    if (offen) editor();
  }

  function zustandHtml(z) {
    const t = offen.sets[z], frei = S.tasten.filter(k => !t.includes(k));
    return `<div data-sk-z="${esc(z)}" style="margin:12px 0"><b>${esc(ZUSTAND[z] || z)}</b>
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px">
      ${t.map((k, i) => `<span style="display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);border-radius:8px;padding:4px 6px">${i + 1}. ${esc(nam(k))}
        <button type="button" class="small" data-sk-tu="vor" data-i="${i}" ${i ? "" : "disabled"} aria-label="${esc(nam(k))} nach links">←</button>
        <button type="button" class="small" data-sk-tu="nach" data-i="${i}" ${i < t.length - 1 ? "" : "disabled"} aria-label="${esc(nam(k))} nach rechts">→</button>
        <button type="button" class="small" data-sk-tu="weg" data-i="${i}" aria-label="${esc(nam(k))} entfernen">×</button></span>`).join("") || '<span class="muted">keine Tasten</span>'}
      <select data-sk-dazu aria-label="Taste hinzufügen" style="width:auto"><option value="">+ Taste …</option>${frei.map(k => `<option value="${esc(k)}">${esc(nam(k))}</option>`).join("")}</select></div></div>`;
  }

  function editor() {
    const ed = document.getElementById("sk-editor"), arten = Object.keys(ZUSTAND).filter(z => offen.sets[z]);
    ed.hidden = false;
    ed.innerHTML = `<form id="f-sk"><h3>Bedienungsvorlage „${esc(offen.name)}“</h3>
      <div class="row"><div><label>Name</label><input name="name" required maxlength="40" value="${esc(offen.name)}"></div></div>
      <label class="check"><input type="checkbox" name="standard" ${offen.standard ? "checked" : ""}> Standard: gilt für alle Cisco 88xx ohne eigene Auswahl</label>
      <h3>Telefone</h3>
      ${S.geraete.map(g => `<label class="check"><input type="checkbox" name="telefon" value="${esc(g.name)}" ${offen.telefone.includes(g.name) ? "checked" : ""}>
        <span class="mono">${esc(g.name)}</span>&nbsp;(${esc(g.nummer)})${!g.softkeys && g.template ? `<span class="muted">&nbsp;– aus Telefonvorlage ${esc(g.template)}</span>` : ""}</label>`).join("") || '<div class="muted">Noch kein Cisco 88xx angelegt.</div>'}
      <h3>Tasten</h3>
      <div class="hint">Das Telefon zeigt die ersten Tasten direkt, weitere hinter der Taste „Mehr“. Mit * markierte Tasten sind Funktionen des Cisco-Servers; an dieser Anlage
        bewirken sie voraussichtlich nichts. Die Rufumleitung des Telefons ist nicht die aus der Oberfläche.</div>
      ${arten.slice(0, 4).map(zustandHtml).join("")}
      <details ${offen.mehr ? "open" : ""}><summary>Weitere Zustände</summary>${arten.slice(4).map(zustandHtml).join("")}</details>
      <label class="check"><input type="checkbox" name="neustart" ${offen.neustart ? "checked" : ""}> Betroffene Telefone danach neu starten</label>
      <div class="actions"><button class="primary" type="submit">Speichern</button><button type="button" data-sk-zu="1">Schließen</button></div><div class="msg"></div></form>`;
  }

  function merken() {                        // Eingaben behalten, bevor der Editor neu gemalt wird
    const f = document.getElementById("f-sk");
    if (!f) return;
    Object.assign(offen, { name: f.name.value, standard: f.standard.checked, neustart: f.neustart.checked, mehr: f.querySelector("details").open,
      telefone: [...f.querySelectorAll("[name=telefon]:checked")].map(x => x.value) });
  }

  function bearbeiten(id) {
    const t = S.templates.find(x => x.id === id);
    offen = { ...structuredClone(t), telefone: S.geraete.filter(g => g.softkeys === id).map(g => g.name), neustart: true, mehr: false };
    editor();
    document.getElementById("sk-editor").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function laden() { const r = await api("/api/cisco/softkeys"); if (offen) merken(); S = r; malen(); }

  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]"), msg = f.querySelector(".msg");
    btn.disabled = true;
    try {
      if (f.id === "f-sk-neu") {
        const r = await api("/api/cisco/softkeys", { method: "POST", body: JSON.stringify({ name: f.name.value, vorlage: f.vorlage.value }) });
        if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
        S = r; offen = null; malen(); bearbeiten(r.id); dispatchEvent(new Event("cisco-sets"));
        return;
      }
      merken();
      const { id, name, standard, sets, telefone, neustart } = offen;
      const r = await api(url(id), { method: "PUT", body: JSON.stringify({ name, standard, sets, telefone, neustart }) });
      if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
      S = r; malen();
      showMsg(document.querySelector("#f-sk .msg"), true, r.neu_gestartet.length ? `Gespeichert, Neustart: ${r.neu_gestartet.join(", ")}.` : "Gespeichert.");
      dispatchEvent(new Event("cisco-geaendert")); dispatchEvent(new Event("cisco-sets"));
    } finally { btn.disabled = false; }
  });

  karte.addEventListener("change", (e) => {
    if (!("skDazu" in e.target.dataset) || !e.target.value) return;
    const z = e.target.closest("[data-sk-z]").dataset.skZ;
    merken(); offen.sets[z].push(e.target.value); editor();
  });

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const d = b.dataset;
    if (d.skEdit) bearbeiten(d.skEdit);
    else if (d.skZu) { offen = null; document.getElementById("sk-editor").hidden = true; }
    else if (d.skTu) {
      const t = offen.sets[b.closest("[data-sk-z]").dataset.skZ], i = +d.i;
      merken();
      if (d.skTu === "weg") t.splice(i, 1);
      else { const j = i + (d.skTu === "vor" ? -1 : 1); [t[i], t[j]] = [t[j], t[i]]; }
      editor();
    } else if (d.skWeg) {
      if (!confirm("Bedienungsvorlage löschen?")) return;
      const r = await api(url(d.skWeg), { method: "DELETE" });
      if (!r.ok) { alert(r.error || "Fehler"); return; }
      if (offen && offen.id === d.skWeg) offen = null;
      S = r; malen(); dispatchEvent(new Event("cisco-sets"));
    }
  });

  const oeffnen = () => { if (location.hash === "#cisco") { if (!S) malen(); laden(); } };
  addEventListener("hashchange", oeffnen);
  addEventListener("cisco-templates", laden);
  addEventListener("cisco-set", async (e) => {              // „Bearbeiten“ in der Telefonvorlage (cisco_templates.js)
    if (e.detail.feld !== "softkeys") return;
    await laden();
    if (S.ok !== false && S.templates.some(t => t.id === e.detail.id)) bearbeiten(e.detail.id);
  });
  oeffnen();
})();
