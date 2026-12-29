// Administration, Tab Benutzer: welche Rufnummern (Durchwahlen, Faxnummern) zu welchem angemeldeten Benutzer
// gehoeren. Die Benutzer sehen auf /me nur ihre eigene Voicemail, Faxe und Kurzwahlen (portal.py).
// Nutzt die Helfer aus index.html ($, esc, badge, api, showMsg).
(() => {
  let card = document.getElementById("users-card");
  if (!card) {
    card = document.createElement("section");
    card.className = "card";
    card.id = "users-card";
    document.querySelector("main").appendChild(card);
  }
  // Link zur eigenen Benutzerseite im Kopf
  const hdr = document.querySelector("header .user");
  if (hdr && !document.getElementById("me-link")) {
    hdr.insertAdjacentHTML("beforebegin", `<a id="me-link" href="/me" style="color:var(--accent);text-decoration:none;font-size:13px">Meine Seite</a>`);
  }
  let D = { users: [], numbers: [], vorlagen: [], merkmale: [] }, open = null;
  const fmt = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";
  const numLabel = (n) => `${n.number}${n.name ? " – " + n.name : ""}${n.kind === "fax" ? " (Fax)" : ""}`;

  // Anlage ohne CME (D.anmeldung): Abgleich mit dem AD und Anmeldung über Pocket ID, siehe anmeldung.js
  const HINWEIS = `Wie sich Benutzer anmelden und woher sie kommen, steht im Tab <a href="#anmeldung">Anmeldung</a>. Sie sehen nur
        <b>Mein Telefon</b>: die Voicemail ihrer Rufnummern, Faxe senden und empfangen, die Besetztanzeige und das gemeinsame Telefonbuch.
        Rufnummern, die hier gespeichert werden, ändert der Abgleich mit dem AD nicht mehr.
        <b>Verwalter</b> dürfen alles außer Updates, <b>Administratoren</b> auch die. Wer Administrator ist, bestimmen die Gruppen im Tab Anmeldung.`;
  const herkunft = (u) => !D.anmeldung ? "" : `<br>${u.ad ? badge("neutral", "AD") : D.ad_an ? '<span class="muted" style="font-size:12px">nicht aus dem AD</span>' : ""}
    ${u.gesperrt ? badge("bad", "gesperrt") : ""}`;
  const adNummer = (u) => !u.ad ? "" : `<br><span class="muted" style="font-size:12px">im AD: ${esc(u.ad_nummer) || "keine Nummer"}${u.hand ? ", von Hand zugeordnet" : ""}</span>
    ${u.kein_anschluss ? "<br>" + badge("warn", "kein Anschluss zugeordnet") : ""}`;
  // Benutzervorlage: welche Leistungsmerkmale die Benutzerseite zeigt; gilt sofort
  const standard = () => D.vorlagen.find(v => v.standard);
  const vorlageWahl = (u) => !D.vorlagen.length ? '<span class="muted">alles sichtbar</span>'
    : `<select data-uvorlage="${esc(u.key)}" aria-label="Vorlage" style="max-width:220px">
      <option value="">${standard() && !u.admin ? "Standard" : "alles sichtbar"}</option>
      ${D.vorlagen.map(v => `<option value="${v.id}" ${u.vorlage === v.id ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select>`;
  // Drei Stufen: Administrator (aus den Gruppen im Tab Anmeldung oder lokal), Verwalter (Gruppe oder hier gewählt), Benutzer.
  // Die Auswahl sieht nur ein Administrator, und nur bei Benutzern, die nicht schon aus einer Gruppe mehr sind.
  const ROLLEN = { admin: ["ok", "Administrator"], verwalter: ["warn", "Verwalter"], benutzer: ["neutral", "Benutzer"] };
  const rolle = (u) => {
    const r = ROLLEN[u.rolle] ? u.rolle : u.admin ? "admin" : "benutzer";
    if (D.rolle !== "admin" || u.gesperrt || r === "admin" || (r === "verwalter" && !u.verwalter)) return badge(...ROLLEN[r]);
    return `<select data-urolle="${esc(u.key)}" aria-label="Rolle"><option value="benutzer">Benutzer</option>
      <option value="verwalter" ${u.verwalter ? "selected" : ""}>Verwalter</option></select>`;
  };
  const entfernbar = (u) => u.key !== D.me && !(u.ad && D.ad_an && !u.gesperrt);

  function render() {
    card.innerHTML = `<h2>Benutzer <span class="count">(${D.users.length})</span>
        <span class="right muted" style="font-weight:400;font-size:12px">Benutzerseite: /me</span></h2>
      <div class="body"><div class="hint">${D.anmeldung ? HINWEIS : `Wer zur Gruppe <span class="mono">telrise-admins</span> gehört (TELRISE_ADMIN_GROUPS) oder sich lokal
        anmeldet, ist Administrator und sieht diese Seite. Alle anderen sehen nur <b>Mein Telefon</b>: die Voicemail ihrer
        Rufnummern, Faxe senden und empfangen, die Kurzwahltasten ihrer Telefone und das gemeinsame Telefonbuch.
        Benutzer erscheinen hier nach der ersten Anmeldung – oder vorab mit ihrer E-Mail-Adresse eintragen.`}</div></div>
      <table><thead><tr><th>Benutzer</th><th>Rolle</th><th>Zuletzt angemeldet</th><th>Rufnummern</th><th>Vorlage</th><th></th></tr></thead><tbody>
      ${D.users.map(u => `<tr><td>${esc(u.name || u.key)}<br><span class="muted mono" style="font-size:12px">${esc(u.key)}</span>${herkunft(u)}</td>
        <td>${rolle(u)}</td>
        <td>${fmt(u.ts)}${u.provider ? ` <span class="muted">${esc(u.provider)}</span>` : ""}</td>
        <td class="mono">${u.numbers.length ? u.numbers.map(esc).join("<br>") : '<span class="muted">keine</span>'}${u.sip_domain
          ? `<br><span class="muted" style="font-size:12px">Absender @${esc(u.sip_domain)}</span>` : ""}${adNummer(u)}</td>
        <td>${vorlageWahl(u)}</td>
        <td><div class="actions">${u.gesperrt ? "" : `<button class="small" data-uedit="${esc(u.key)}">${open === u.key ? "Schließen" : "Bearbeiten"}</button>`}
          ${u.gebunden ? `<button class="small" data-ubindung="${esc(u.key)}">Bindung lösen</button>` : ""}
          ${entfernbar(u) ? `<button class="small danger" data-udel="${esc(u.key)}">Entfernen</button>` : ""}</div></td></tr>
        ${open === u.key ? `<tr><td colspan="6"><form data-uform="${esc(u.key)}">
          <div style="display:flex;flex-wrap:wrap;gap:4px 18px;margin:4px 0 10px">${D.numbers.map(n => `<label class="check" style="margin:0">
            <input type="checkbox" name="n" value="${esc(n.number)}" ${u.numbers.includes(n.number) ? "checked" : ""}> ${esc(numLabel(n))}</label>`).join("")
            || '<span class="muted">Noch keine Rufnummern angelegt.</span>'}</div>
          ${D.domains && D.domains.length ? `<div class="row"><div><label>Absender bei Anrufen nach draußen (SIP-Adresse)</label>
            <select name="sd"><option value="">wie die E-Mail-Adresse (${esc(u.key.split("@")[0])}@${esc(u.key.split("@").pop())})</option>
            ${D.domains.map(d => `<option value="${esc(d)}" ${u.sip_domain === d ? "selected" : ""}>${esc(u.key.split("@")[0])}@${esc(d)}</option>`).join("")}
            </select></div><div></div></div>` : ""}
          <div class="actions"><button class="primary small" type="submit">Speichern</button>
            ${u.hand ? `<button class="small" type="button" data-uzuordnung="${esc(u.key)}">Zuordnung wieder aus dem AD</button>` : ""}</div>
          <div class="msg"></div></form></td></tr>` : ""}`).join("")
        || `<tr><td colspan="6" class="empty">Noch niemand angemeldet.</td></tr>`}</tbody></table>
      <div class="body" style="border-top:1px solid var(--line)">
        <form id="f-uadd"><div class="row">
          <div><label>Benutzer vorab eintragen (E-Mail-Adresse wie im Identity Provider)</label>
            <input name="key" type="email" required placeholder="name@example.de"></div><div></div></div>
          <div class="actions"><button class="primary" type="submit">Hinzufügen</button></div>
          <div class="msg" id="m-uadd"></div></form>
      </div>`;
  }

  async function load() {
    const j = await api("/api/users");
    if (!j.ok) { card.innerHTML = `<h2>Benutzer</h2><div class="empty">${esc(j.error || "Fehler")}</div>`; return; }
    D = j;
    render();
    vZeigen();
  }

  card.addEventListener("change", async (e) => {
    if (e.target.dataset.urolle !== undefined) {
      const k = e.target.dataset.urolle;
      const j = await api(`/api/users/${encodeURIComponent(k)}/rolle`, { method: "PUT", body: JSON.stringify({ rolle: e.target.value }) });
      if (!j.ok) alert(j.error || "Fehler");
      return load();
    }
    const key = e.target.dataset.uvorlage;
    if (key === undefined) return;
    const j = await api(`/api/users/${encodeURIComponent(key)}/vorlage`, { method: "PUT", body: JSON.stringify({ vorlage: e.target.value }) });
    if (!j.ok) alert(j.error || "Fehler");
    const u = D.users.find(x => x.key === key);
    if (j.ok) u.vorlage = e.target.value; else e.target.value = u.vorlage || "";
    vZeigen();
  });

  card.addEventListener("click", async (e) => {
    const d = e.target.dataset || {};
    if (d.uedit) {
      open = open === d.uedit ? null : d.uedit;
      render();
    } else if (d.udel) {
      if (!confirm(`${d.udel} entfernen? Die Zuordnung der Rufnummern geht verloren.`)) return;
      const j = await api(`/api/users/${encodeURIComponent(d.udel)}`, { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      load();
    } else if (d.ubindung || d.uzuordnung) {
      if (d.ubindung && !confirm(`Bindung von ${d.ubindung} an das Pocket-ID-Konto lösen? Die nächste Anmeldung mit dieser E-Mail-Adresse bindet das dann benutzte Konto.`)) return;
      const j = await api(`/api/users/${encodeURIComponent(d.ubindung || d.uzuordnung)}/${d.ubindung ? "bindung" : "zuordnung"}`, { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      if (d.uzuordnung) open = null;
      load();
    }
  });
  document.addEventListener("benutzer-geaendert", load);

  card.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    if (f.dataset.uform) {
      const key = f.dataset.uform;
      const numbers = [...f.querySelectorAll("input[name=n]:checked")].map(i => i.value);
      const sip_domain = f.sd ? f.sd.value : "";
      const j = await api(`/api/users/${encodeURIComponent(key)}`, { method: "PUT", body: JSON.stringify({ numbers, sip_domain }) });
      if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
      open = null;
      await load();
    } else if (f.id === "f-uadd") {
      const key = f.key.value.trim().toLowerCase();
      if (!D.users.some(u => u.key === key)) D.users.push({ key, name: "", numbers: [], admin: false, rolle: "benutzer", ts: 0 });
      open = key;
      render();
    }
  });

  // ---------------- Karte „Benutzervorlagen“ ----------------

  const vKarte = document.createElement("section");
  vKarte.className = "card";
  vKarte.id = "vorlagen-card";
  card.after(vKarte);
  let vOffen = null;        // id der Vorlage im Formular, "" = neue
  const vForm = (v) => `<form data-vform="${esc(v.id || "")}" autocomplete="off">
      <div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${esc(v.name || "")}"></div><div></div></div>
      <label>Auf der Benutzerseite sichtbar</label>
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:6px 18px;margin:6px 0 12px">
        ${["Voicemail", "Rufumleitung"].map(n => `<label class="check" style="margin:0"><input type="checkbox" checked disabled> <span>${n}</span> <span class="muted">immer</span></label>`).join("")}
        ${D.merkmale.map(m => `<label class="check" style="margin:0"><input type="checkbox" name="m" value="${m.id}" ${!v.id || v.merkmale.includes(m.id) ? "checked" : ""}> <span>${esc(m.name)}</span></label>`).join("")}</div>
      <label class="check"><input type="checkbox" name="standard" ${v.standard ? "checked" : ""}> <span>Standard: gilt für alle Benutzer ohne eigene Vorlage</span></label>
      <div class="actions"><button class="primary small" type="submit">Speichern</button><button class="small" type="button" data-vzu>Abbrechen</button></div>
      <div class="msg"></div></form>`;
  function vZeigen() {
    const f = vKarte.querySelector("form");
    if (f && f.dataset.vform === vOffen) return;       // nicht mitten in der Eingabe neu zeichnen
    const alle = D.merkmale.length, zahl = (v) => D.users.filter(u => u.vorlage === v.id).length;
    vKarte.innerHTML = `<h2>Benutzervorlagen <span class="count">(${D.vorlagen.length})</span></h2>
      <div class="body"><div class="hint">Eine Vorlage legt fest, welche Leistungsmerkmale ein Benutzer auf seiner Benutzerseite sieht. Voicemail und Rufumleitung
        sind immer dabei. Zugewiesen wird sie oben in der Spalte Vorlage. Ohne Vorlage gilt der Standard; gibt es keinen, sieht der Benutzer alles.
        Der Standard gilt nicht für Administratoren.</div></div>
      ${D.vorlagen.length ? `<table><thead><tr><th>Vorlage</th><th>Leistungsmerkmale</th><th>Benutzer</th><th></th></tr></thead><tbody>
      ${D.vorlagen.map(v => { const m = D.merkmale.filter(x => v.merkmale.includes(x.id)); return `<tr><td><span translate="no">${esc(v.name)}</span> ${v.standard ? badge("ok", "Standard") : ""}</td>
        <td>${m.length === alle ? "alle" : ["Voicemail", "Rufumleitung", ...m.map(x => x.name)].map(n => `<span>${esc(n)}</span>`).join(", ")}</td>
        <td>${zahl(v)}</td><td><div class="actions"><button class="small" data-vedit="${v.id}">Bearbeiten</button>
          <button class="small danger" data-vdel="${v.id}">Löschen</button></div></td></tr>
        ${vOffen === v.id ? `<tr><td colspan="4">${vForm(v)}</td></tr>` : ""}`; }).join("")}</tbody></table>` : ""}
      <div class="body">${vOffen === "" ? vForm({}) : '<div class="actions"><button class="primary" data-vneu>Vorlage anlegen</button></div>'}</div>`;
  }
  vKarte.addEventListener("click", async (e) => {
    const d = e.target.dataset;
    if (d.vedit) vOffen = vOffen === d.vedit ? null : d.vedit;
    else if (d.vneu !== undefined) vOffen = "";
    else if (d.vzu !== undefined) vOffen = null;
    else if (d.vdel) {
      const v = D.vorlagen.find(x => x.id === d.vdel);
      if (!confirm(`Vorlage „${v.name}“ löschen?`)) return;
      const j = await api(`/api/benutzervorlagen/${d.vdel}`, { method: "DELETE" });
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      if (vOffen === d.vdel) vOffen = null;
      return load();
    } else return;
    vZeigen();
  });
  vKarte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, id = f.dataset.vform;
    const j = await api(`/api/benutzervorlagen${id ? "/" + id : ""}`, { method: id ? "PUT" : "POST", body: JSON.stringify({
      name: f.elements.name.value, standard: f.standard.checked, merkmale: [...f.querySelectorAll("[name=m]:checked")].map(i => i.value) }) });
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    vOffen = null;
    await load();
  });

  // ---------------- Karte „Besetztanzeige“ (Administrator) ----------------
  let bzKarte = document.getElementById("praesenz-card");
  if (!bzKarte) {
    bzKarte = document.createElement("div");
    bzKarte.id = "praesenz-card";
    bzKarte.style.borderTop = "1px solid var(--line)";
    vKarte.after(bzKarte);
  }
  async function bzLaden() {
    const j = await api("/api/praesenz/admin");
    if (!j.ok) { bzKarte.innerHTML = `<h2>Besetztanzeige</h2><div class="empty">${esc(j.error || "Fehler")}</div>`; return; }
    bzKarte.className = "card";
    bzKarte.innerHTML = `<h2>Besetztanzeige</h2>
      <div class="body"><div class="hint"><b>Verfügbarkeit anzeigen</b>: Der Anschluss steht in der Liste „Kollegen“. <b>Fest unsichtbar</b>: Andere sehen immer
        „unbekannt“, der Benutzer kann es nicht ändern.</div>
        <div class="row"><div><label>Name der Liste</label><input id="bz-titel" maxlength="20" placeholder="Kollegen" value="${esc(j.titel || "")}"></div><div></div></div>
        <div><button class="small" data-bztitel>Speichern</button> <span class="msg" style="display:inline"></span></div>
        <div class="hint">So heißt „Kollegen“ in den Apps und in Jabber, zum Beispiel „Familie“ oder „Team“. Leer: „Kollegen“ in der Sprache der App.</div></div>
      <table><thead><tr><th>Anschluss</th><th>Verfügbarkeit anzeigen</th><th>Fest unsichtbar</th><th></th></tr></thead><tbody>
      ${j.anschluesse.map(a => `<tr data-bznr="${esc(a.nummer)}"><td>${esc(a.nummer)}${a.name ? " – " + esc(a.name) : ""}</td>
        <td><input type="checkbox" name="kollegen" ${a.verborgen ? "" : "checked"}></td>
        <td><input type="checkbox" name="fest" ${a.unsichtbar_fest ? "checked" : ""}></td>
        <td><button class="small" data-bzsave>Speichern</button> <span class="msg" style="display:inline"></span></td></tr>`).join("")
        || `<tr><td colspan="4" class="empty">Keine Anschlüsse.</td></tr>`}</tbody></table>`;
  }
  bzKarte.addEventListener("click", async (e) => {
    if (e.target.dataset.bztitel !== undefined) {
      const m = e.target.parentElement.querySelector(".msg");
      e.target.disabled = true;
      const j = await api("/api/praesenz/titel", { method: "PUT", body: JSON.stringify({ titel: document.getElementById("bz-titel").value }) });
      e.target.disabled = false;
      if (j.ok) document.getElementById("bz-titel").value = j.titel;
      showMsg(m, !!j.ok, j.ok ? "Gespeichert." : (j.error || "Fehler"));
      return;
    }
    if (e.target.dataset.bzsave === undefined) return;
    const tr = e.target.closest("tr"), m = tr.querySelector(".msg");
    e.target.disabled = true;
    const j = await api(`/api/praesenz/admin/${encodeURIComponent(tr.dataset.bznr)}`, { method: "PUT",
      body: JSON.stringify({ verborgen: !tr.querySelector("[name=kollegen]").checked, unsichtbar_fest: tr.querySelector("[name=fest]").checked }) });
    e.target.disabled = false;
    showMsg(m, !!j.ok, j.ok ? "Gespeichert." : (j.error || "Fehler"));
  });
  bzLaden();

  load();
})();
