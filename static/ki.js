// Karte „KI-Empfang und KI-Assistent“ der Anlage ohne CME. Empfang: fragt, wen man sprechen will. Assistent: gehört zu einer Person.
// Server: ki_einstellung.py (GET/PUT /api/ki, POST /api/ki/pruefen). Nutzt die Helfer aus anlage.js ($, esc, api, badge, showMsg).
// Schlüssel und Token liefert der Server nie aus, nur {"gesetzt": true|false}; leeres Feld = unverändert, „Löschen“ schickt null.
(() => {
  const box = document.getElementById("ki-card");
  if (!box) return;
  let K = null, anschluesse = [], loeschen = new Set(), pruefung = null;
  const STANDARD_ANWEISUNG = "Leer = eingebauter Text: Sie-Form, kurz, fragt nach der Person, verbindet mit „zu_hause“ (prüft auch, ob jemand da ist), "
    + "leitet ans Handy weiter oder nimmt eine Nachricht auf; nennt nie Gründe.";
  const STANDARD_BEGRUESSUNG = "Hallo, willkommen bei den Musters. Hier spricht der digitale Assistent.";
  const ASSISTENT_BEGRUESSUNG = "Leer = „Guten Tag, hier ist der digitale Assistent von …“";
  const ASSISTENT_ANWEISUNG = "Anweisung, leer = eingebauter Text: verbindet, wenn die Person verfügbar ist, sonst Nachricht oder Handy; nennt nie Gründe.";
  const ZIELE = [["zu_hause", "Tischtelefone"], ["handy", "Handy (App)"]];
  const opt = (liste, wert) => liste.map(([k, t]) => `<option value="${esc(k)}" ${k === wert ? "selected" : ""}>${esc(t)}</option>`).join("");

  async function load() {
    const [k, a] = await Promise.all([api("/api/ki"), api("/api/anlage")]);
    K = k;
    anschluesse = (a && a.anschluesse) || [];
    loeschen = new Set();
    render();
  }

  function geheim(feld, titel, platz) {
    const g = K[feld] && K[feld].gesetzt && !loeschen.has(feld);
    return `<div><label>${esc(titel)} ${g ? badge("ok", "gesetzt") : badge("neutral", "nicht gesetzt")}</label>
      <div style="display:flex;gap:6px"><input name="${feld}" type="password" autocomplete="new-password" placeholder="${g ? "unverändert – neuen Wert eingeben zum Ändern" : esc(platz)}">
      ${g ? `<button type="button" class="small danger" data-ki-loeschen="${feld}">Löschen</button>` : ""}</div></div>`;
  }

  const personZeile = (p, i) => `<tr data-ki-person="${i}">
      <td><input name="p_name" maxlength="30" value="${esc(p.name || "")}" placeholder="Max"></td>
      <td><select name="p_anschluss">${opt(anschluesse.map(a => [a.nummer, `${a.nummer} ${a.name || ""}`]), p.anschluss)}</select></td>
      <td><input name="p_entitaet" maxlength="100" value="${esc(p.entitaet || "")}" placeholder="person.max"></td>
      <td><label style="font-weight:normal"><input type="checkbox" name="p_ankuendigen" ${p.ankuendigen !== false ? "checked" : ""}> ankündigen</label></td>
      <td><button type="button" class="small danger" data-ki-weg="person" data-i="${i}">Entfernen</button></td></tr>`;

  const assistentZeile = (p, i) => `<tr data-ki-assistent="${i}">
      <td>${esc(p.name || "–")}<div class="muted">${esc(p.anschluss)}</div></td>
      <td><input name="p_begruessung" maxlength="4000" value="${esc(p.begruessung || "")}" placeholder="${esc(ASSISTENT_BEGRUESSUNG)}">
        <textarea name="p_anweisung" rows="2" maxlength="4000" style="width:100%;box-sizing:border-box" placeholder="${esc(ASSISTENT_ANWEISUNG)}">${esc(p.anweisung || "")}</textarea></td>
      <td>${K.personen.filter(x => x !== p && x.name).map(x => `<label style="font-weight:normal;display:block"><input type="checkbox" name="p_weitere" style="width:auto" value="${esc(x.anschluss)}" ${(p.weitere || []).includes(x.anschluss) ? "checked" : ""}> ${esc(x.name)}</label>`).join("") || "–"}</td></tr>`;

  const durchZeile = (x, i, k) => `<tr data-ki-durch="${i}">
      <td><select name="d_person">${opt(K.personen.map((p, j) => [String(j), p.name || p.anschluss]), String(k))}</select></td>
      <td><input name="d_nummer" inputmode="tel" value="${esc(x.nummer || "")}" placeholder="+491701234567"></td>
      <td><input name="d_name" maxlength="60" value="${esc(x.name || "")}"></td>
      <td><label style="font-weight:normal"><input type="checkbox" name="d_nachts" style="width:auto" ${x.nachts !== false ? "checked" : ""}> auch nachts</label></td>
      <td><button type="button" class="small danger" data-ki-weg="durch" data-i="${i}">Entfernen</button></td></tr>`;
  const durchAlle = () => K.personen.flatMap((p, k) => (p.durch || []).map(x => [x, k]));

  const listeZeile = (x, i, namen) => `<tr data-ki-liste="${i}">
      <td><input name="l_nummer" inputmode="tel" value="${esc(x.nummer || "")}" placeholder="+491701234567"></td>
      <td><input name="l_name" maxlength="60" value="${esc(x.name || "")}"></td>
      <td><select name="l_person">${opt(namen.map(n => [n, n]), x.person)}</select></td>
      <td><select name="l_ziel">${opt(ZIELE, x.ziel || "zu_hause")}</select></td>
      <td><label style="font-weight:normal"><input type="checkbox" name="l_nachts" ${x.nachts ? "checked" : ""}> auch nachts</label></td>
      <td><button type="button" class="small danger" data-ki-weg="liste" data-i="${i}">Entfernen</button></td></tr>`;

  const anruferZeile = (x, i, namen) => `<tr data-ki-anrufer="${i}">
      <td><input name="a_nummer" inputmode="tel" value="${esc(x.nummer || "")}" placeholder="29 oder +49170…"><input name="a_name" maxlength="60" value="${esc(x.name || "")}" placeholder="Türklingel"></td>
      <td><input name="a_begruessung" maxlength="4000" value="${esc(x.begruessung || "")}" placeholder="Hallo, zu wem möchten Sie?">
        <textarea name="a_anweisung" rows="2" maxlength="4000" style="width:100%;box-sizing:border-box" placeholder="Anweisung, z. B.: Du sprichst über die Türklingel. Frag nur, zu wem der Besucher möchte.">${esc(x.anweisung || "")}</textarea></td>
      <td>${namen.map(n => `<label style="font-weight:normal;display:block"><input type="checkbox" name="a_person" value="${esc(n)}" ${(x.personen || []).includes(n) ? "checked" : ""}> ${esc(n)}</label>`).join("")}</td>
      <td><label style="font-weight:normal"><input type="checkbox" name="a_alle" ${x.alle ? "checked" : ""}> an allen Geräten klingeln</label>
        <label style="font-weight:normal"><input type="checkbox" name="a_nachts" ${x.nachts ? "checked" : ""}> auch nachts</label></td>
      <td><button type="button" class="small danger" data-ki-weg="anrufer" data-i="${i}">Entfernen</button></td></tr>`;

  function render() {
    if (!K || K.ok === false) {
      box.innerHTML = `<h2>KI-Empfang und KI-Assistent</h2><div class="body"><div class="msg bad" style="display:block">${esc((K && K.error) || "Fehler")}</div></div>`;
      return;
    }
    const namen = K.personen.map(p => p.name).filter(Boolean);
    const n = K.nacht;
    const p = pruefung;
    box.innerHTML = `<h2>KI-Empfang und KI-Assistent ${K.an ? badge("ok", "an") : badge("neutral", "aus")}</h2>
      <form id="f-ki" autocomplete="off"><div class="body">
        <div class="hint"><b>KI-Empfang</b>: nimmt Anrufe an, fragt, wen der Anrufer sprechen möchte, und stellt durch.
          <b>KI-Assistent</b>: gehört zu einer Person, nimmt ihre Anrufe entgegen und verbindet, leitet ans Handy weiter oder nimmt eine Nachricht an.</div>
        <div class="hint">Der Ton der Gespräche geht an OpenAI bzw. Google. Die Gespräche werden nicht aufgezeichnet.</div>
        <div class="row"><div><label><input type="checkbox" name="an" ${K.an ? "checked" : ""}> Eingeschaltet</label>
            <div class="muted">Aus: Anrufe auf diese Rufnummern klingeln bei der Rückfall-Person.</div></div>
          <div><label>Gleichzeitig</label><input name="gleichzeitig" type="number" min="1" max="5" value="${esc(K.gleichzeitig)}">
            <div class="muted">Weitere Anrufer gehen an die Rückfall-Person.</div></div></div>
        <h3>Modell</h3>
        <div class="row"><div><label>Anbieter</label><select name="modell">${opt([["openai", "OpenAI Realtime"], ["gemini", "Google Gemini Live"]], K.modell)}</select></div>
          <div><label>Modell-ID <span class="muted">(leer = Standard)</span></label><input name="modell_id" maxlength="100" value="${esc(K.modell_id)}" placeholder="gpt-realtime-2.1 bzw. models/gemini-live-1"></div></div>
        <div class="row"><div><label>Stimme <span class="muted">(leer = Standard)</span></label><input name="stimme" maxlength="50" value="${esc(K.stimme)}" placeholder="marin bzw. Kore"></div><div></div></div>
        <div class="row">${geheim("schluessel_openai", "API-Schlüssel OpenAI", "sk-…")}${geheim("schluessel_gemini", "API-Schlüssel Google", "AIza…")}</div>
        <div class="muted">Die Schlüssel gelten auch für das KI-Protokoll (Tab Protokolle).</div>
        <h3>Home Assistant <span class="muted">(wer ist zu Hause)</span></h3>
        <div class="row"><div><label>Adresse</label><input name="ha_url" maxlength="200" value="${esc(K.ha_url)}" placeholder="http://homeassistant.local:8123"></div>
          ${geheim("ha_token", "Token (langlebig)", "Token aus dem Benutzerprofil")}</div>
        <h3>Personen</h3>
        <table><thead><tr><th>Name</th><th>Anschluss (Tischtelefone und App)</th><th>Entität in Home Assistant</th><th>Weiterleiten ans Handy</th><th></th></tr></thead>
          <tbody>${K.personen.map(personZeile).join("") || '<tr><td colspan="5" class="empty">Noch keine Person.</td></tr>'}</tbody></table>
        <div class="actions"><button type="button" class="small" data-ki-neu="person" ${anschluesse.length ? "" : "disabled"}>+ Person</button>
          ${anschluesse.length ? "" : '<span class="muted">Zuerst einen Anschluss anlegen.</span>'}</div>
        <div class="row"><div><label>Rückfall-Person <span class="muted">(Assistent nicht erreichbar, besetzt, Fehler)</span></label>
          <select name="rueckfall_person">${opt([["", namen.length ? "erste Person" : "–"], ...namen.map(x => [x, x])], K.rueckfall_person)}</select></div><div></div></div>
        <h3>KI-Assistent <span class="muted">(je Person)</span></h3>
        <div class="muted">Er meldet sich bei Rufnummern mit dem Ziel „KI-Assistent (Name)“ (Tab Anlage, Knopf „Rufnummern“ an der Leitung) und wenn die Person ihre Anrufe
          auf ihn umleitet. Bei einer Rufnummer prüft er, ob die Person verfügbar ist, und verbindet. Bei einer Umleitung bietet er gleich Nachricht oder Handy an.
          „Zusätzlich erreichbar“: Zu diesen Personen verbindet er auch, zum Beispiel zum Sekretariat, wenn der Chef nicht erreichbar ist.</div>
        <div><label style="font-weight:normal"><input type="checkbox" name="benutzer" style="width:auto" ${K.benutzer !== false ? "checked" : ""}> Benutzer dürfen ihren KI-Assistenten auf ihrer Seite selbst einstellen</label></div>
        <table><thead><tr><th>Person</th><th>Begrüßung und Anweisung</th><th>Zusätzlich erreichbar</th></tr></thead>
          <tbody>${K.personen.map(assistentZeile).join("") || '<tr><td colspan="3" class="empty">Noch keine Person.</td></tr>'}</tbody></table>
        <h4>Kommt direkt durch</h4>
        <div class="muted">Anrufe von diesen Nummern klingeln am KI-Assistenten vorbei an allen Geräten der Person, auch bei einer Umleitung auf ihn.
          Interne Nummern gehen auch, unterdrückte nie. Beim KI-Empfang gilt die Liste nicht.</div>
        <table><thead><tr><th>Person</th><th>Nummer</th><th>Name</th><th>Nachts</th><th></th></tr></thead>
          <tbody>${durchAlle().map(([x, k], i) => durchZeile(x, i, k)).join("") || '<tr><td colspan="5" class="empty">Keine Nummern.</td></tr>'}</tbody></table>
        <div class="actions"><button type="button" class="small" data-ki-neu="durch" ${K.personen.length ? "" : "disabled"}>+ Nummer</button></div>
        <h3>KI-Empfang <span class="muted">(für alle Personen)</span></h3>
        <div class="muted">Er meldet sich bei Rufnummern mit dem Ziel „KI-Empfang“ (Tab Anlage, Knopf „Rufnummern“ an der Leitung) und unter seiner internen Nummer.</div>
        <div><label>Begrüßung</label><input name="begruessung" maxlength="4000" value="${esc(K.begruessung)}" placeholder="${esc(STANDARD_BEGRUESSUNG)}"></div>
        <div><label>Anweisung</label><textarea name="anweisung" rows="6" maxlength="4000" style="width:100%;box-sizing:border-box;font:inherit;padding:8px;border:1px solid var(--line);border-radius:7px;background:var(--bg2, transparent);color:inherit" placeholder="${esc(STANDARD_ANWEISUNG)}">${esc(K.anweisung)}</textarea></div>
        <h3>Nummern, die direkt durchgestellt werden</h3>
        <div class="muted">Ohne Assistent: Tischtelefone oder Handy der Person. Nachts nur mit „auch nachts“, sonst Voicemail. Unterdrückte Nummern treffen nie. Beim KI-Assistenten gelten nur die Nummern seiner Person.</div>
        <table><thead><tr><th>Nummer</th><th>Name</th><th>Person</th><th>Ziel</th><th>Nachts</th><th></th></tr></thead>
          <tbody>${K.liste.map((x, i) => listeZeile(x, i, namen)).join("") || '<tr><td colspan="6" class="empty">Keine Nummern.</td></tr>'}</tbody></table>
        <div class="actions"><button type="button" class="small" data-ki-neu="liste" ${K.personen.length ? "" : "disabled"}>+ Nummer</button></div>
        <h3>Anrufer mit eigener Begrüßung <span class="muted">(z. B. SIP-Türklingel)</span></h3>
        <div class="muted">Der Assistent begrüßt diese Anrufer anders und folgt einer eigenen Anweisung. Ohne Auswahl gelten alle Personen. „An allen Geräten“: Tischtelefone und
          Apps klingeln zugleich, ohne Rückfrage bei Home Assistant. Diese Regel geht der Liste oben vor.</div>
        <div class="row"><div><label>Interne Nummer des KI-Empfangs <span class="muted">(die ruft die Türklingel an, leer = keine)</span></label>
          <input name="nummer" inputmode="numeric" maxlength="5" value="${esc(K.nummer || "")}" placeholder="280"></div><div></div></div>
        <table><thead><tr><th>Anrufer</th><th>Begrüßung und Anweisung</th><th>Personen</th><th>Klingeln</th><th></th></tr></thead>
          <tbody>${(K.anrufer || []).map((x, i) => anruferZeile(x, i, namen)).join("") || '<tr><td colspan="5" class="empty">Keine.</td></tr>'}</tbody></table>
        <div class="actions"><button type="button" class="small" data-ki-neu="anrufer" ${K.personen.length ? "" : "disabled"}>+ Anrufer</button></div>
        <h3>Nacht <span class="muted">(Anrufer hinterlassen eine Nachricht)</span></h3>
        <div class="row"><div><label><input type="checkbox" name="n_an" ${n.an ? "checked" : ""}> Nachtregel an</label></div><div></div></div>
        <div class="row"><div><label>Mo–Fr von – bis</label><div style="display:flex;gap:6px"><input name="n_wt_von" type="time" value="${esc(n.werktag[0])}"><input name="n_wt_bis" type="time" value="${esc(n.werktag[1])}"></div></div>
          <div><label>Sa–So von – bis</label><div style="display:flex;gap:6px"><input name="n_we_von" type="time" value="${esc(n.wochenende[0])}"><input name="n_we_bis" type="time" value="${esc(n.wochenende[1])}"></div></div></div>
        <div class="actions"><button class="primary" type="submit">Speichern</button>
          <button type="button" data-ki-pruefen>Verbindung prüfen</button></div>
        <div class="msg" id="m-ki"></div>
        ${p ? `<div class="hint">Dienst ki-agent: ${p.agent === null ? badge("neutral", "nicht eingerichtet") : p.agent ? badge("ok", "erreichbar") : badge("bad", "nicht erreichbar")}
          · Schlüssel: ${p.schluessel ? badge("ok", "gesetzt") : badge("bad", "fehlt")}
          ${Object.entries(p.ha || {}).map(([nm, z]) => ` · ${esc(nm)}: ${badge(z === "zu Hause" ? "ok" : z === "nicht zu Hause" ? "neutral" : "warn", z)}`).join("")}</div>` : ""}
      </div></form>`;
  }

  // Formular → Einstellung (ohne Geheimnisse, die kommen extra)
  function lesen(f) {
    const v = (n) => f.elements[n].value.trim();
    const personen = [...f.querySelectorAll("tr[data-ki-person]")].map(tr => ({
      name: tr.querySelector("[name=p_name]").value.trim(), anschluss: tr.querySelector("[name=p_anschluss]").value,
      entitaet: tr.querySelector("[name=p_entitaet]").value.trim(), ankuendigen: tr.querySelector("[name=p_ankuendigen]").checked,
      ...(a => ({ begruessung: a.querySelector("[name=p_begruessung]").value.trim(), anweisung: a.querySelector("[name=p_anweisung]").value.trim(),
        weitere: [...a.querySelectorAll("[name=p_weitere]:checked")].map(c => c.value),
        durch: [...f.querySelectorAll("tr[data-ki-durch]")].filter(d => d.querySelector("[name=d_person]").value === tr.dataset.kiPerson).map(d => ({
          nummer: d.querySelector("[name=d_nummer]").value.trim(), name: d.querySelector("[name=d_name]").value.trim(), nachts: d.querySelector("[name=d_nachts]").checked })) }))(
        f.querySelector(`tr[data-ki-assistent="${tr.dataset.kiPerson}"]`)) }));
    const liste = [...f.querySelectorAll("tr[data-ki-liste]")].map(tr => ({
      nummer: tr.querySelector("[name=l_nummer]").value.trim(), name: tr.querySelector("[name=l_name]").value.trim(),
      person: tr.querySelector("[name=l_person]").value, ziel: tr.querySelector("[name=l_ziel]").value,
      nachts: tr.querySelector("[name=l_nachts]").checked }));
    const anrufer = [...f.querySelectorAll("tr[data-ki-anrufer]")].map(tr => { const w = (n) => tr.querySelector(`[name=${n}]`); return {
      nummer: w("a_nummer").value.trim(), name: w("a_name").value.trim(), begruessung: w("a_begruessung").value.trim(), anweisung: w("a_anweisung").value.trim(),
      personen: [...tr.querySelectorAll("[name=a_person]:checked")].map(c => c.value), alle: w("a_alle").checked, nachts: w("a_nachts").checked }; });
    return { an: f.elements.an.checked, benutzer: f.elements.benutzer.checked, nummer: v("nummer"), anrufer, gleichzeitig: parseInt(v("gleichzeitig"), 10), modell: v("modell"), modell_id: v("modell_id"),
      stimme: v("stimme"), ha_url: v("ha_url"), personen, liste, rueckfall_person: v("rueckfall_person"),
      nacht: { an: f.elements.n_an.checked, werktag: [v("n_wt_von"), v("n_wt_bis")], wochenende: [v("n_we_von"), v("n_we_bis")] },
      begruessung: v("begruessung"), anweisung: f.elements.anweisung.value.trim() };
  }

  // Ungespeicherte Eingaben bleiben beim Hinzufügen/Entfernen von Zeilen erhalten
  function merken() {
    const f = $("#f-ki");
    if (f) Object.assign(K, lesen(f));
  }

  box.addEventListener("click", async (e) => {
    const t = e.target;
    if (t.dataset.kiNeu) {
      merken();
      if (t.dataset.kiNeu === "person") {
        const frei = anschluesse.find(a => !K.personen.some(p => p.anschluss === a.nummer));
        K.personen.push({ name: "", anschluss: (frei || anschluesse[0]).nummer, entitaet: "", ankuendigen: true });
      } else if (t.dataset.kiNeu === "durch") {
        (K.personen[0].durch = K.personen[0].durch || []).push({ nummer: "", name: "", nachts: true });
      } else if (t.dataset.kiNeu === "anrufer") {
        (K.anrufer = K.anrufer || []).push({ nummer: "", name: "", begruessung: "", anweisung: "", personen: [], alle: true, nachts: true });
      } else {
        const p = K.personen.find(x => x.name);
        if (!p) { showMsg($("#m-ki"), false, "Zuerst einer Person einen Namen geben."); return; }
        K.liste.push({ nummer: "", name: "", person: p.name, ziel: "zu_hause", nachts: false });
      }
      render();
    } else if (t.dataset.kiWeg) {
      merken();
      if (t.dataset.kiWeg === "durch") {
        const [x, k] = durchAlle()[parseInt(t.dataset.i, 10)];
        K.personen[k].durch = K.personen[k].durch.filter(y => y !== x);
      } else ({ person: K.personen, liste: K.liste, anrufer: K.anrufer }[t.dataset.kiWeg]).splice(parseInt(t.dataset.i, 10), 1);
      render();
    } else if (t.dataset.kiLoeschen) {
      merken();
      loeschen.add(t.dataset.kiLoeschen);
      render();
      showMsg($("#m-ki"), true, "Wird beim Speichern gelöscht.");
    } else if (t.hasAttribute("data-ki-pruefen")) {
      t.disabled = true;
      merken();
      pruefung = await api("/api/ki/pruefen", { method: "POST", body: "{}" });
      render();
      if (pruefung.ok === false) showMsg($("#m-ki"), false, pruefung.error || "Prüfen gescheitert.");
    }
  });

  box.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]");
    const b = lesen(f);
    for (const g of ["schluessel_openai", "schluessel_gemini", "ha_token"]) {
      if (loeschen.has(g)) b[g] = null;
      else if (f.elements[g].value.trim()) b[g] = f.elements[g].value.trim();
    }
    btn.disabled = true;
    showMsg($("#m-ki"), true, "Speichern … (Ansagen werden vorgelesen)");
    const j = await api("/api/ki", { method: "PUT", body: JSON.stringify(b) });
    btn.disabled = false;
    if (j.ok === false) { showMsg($("#m-ki"), false, j.error || "Speichern gescheitert."); return; }
    K = j;
    loeschen = new Set();
    render();
    showMsg($("#m-ki"), !j.ansage_fehler, j.ansage_fehler ? `Gespeichert. ${j.ansage_fehler}` : "Gespeichert.");
    if (window.anlageLaden) window.anlageLaden();      // Zielauswahl „KI-Assistent (<Person>)“ bei den Rufnummern der Leitungen
  });

  load();
})();
