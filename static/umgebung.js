// Einstellungen der Installation (Server: umgebung.py, nur mit AGENT_URL; sonst 404 und die Karten bleiben verborgen).
// Karten „Server und Netz“ und „E-Mail-Versand“ im Tab Einstellungen; andere Karten bauen einzelne Felder ein:
// <div data-umgebung="SCHLUESSEL[,SCHLUESSEL]"></div> und danach window.UMGEBUNG.einbauen(karte).
// Speichern: PUT /api/umgebung; 409 = Rückfrage (confirm), 202 = Auftrag des Agenten, verfolgt über
// /api/dienste/auftrag/<id> (telrise startet dabei neu, Fehler in der Zeit sind erwartet).
(() => {
  const FELDER = {
    HOST_IP: { name: "Adresse des Servers im LAN", hinweis: "IPv4-Adresse dieses Servers. Telefone bekommen den Namen des Servers, sobald er im DNS hierher zeigt, sonst diese Adresse." },
    WEB_PORT: { name: "Port der Oberfläche im LAN", hinweis: "http://<Adresse>:<Port>/ – der Weg über den Namen (https) ist davon unabhängig." },
    TELRISE_PUBLIC_URL: { name: "Öffentliche Adresse der Oberfläche", hinweis: "Für die Anmeldung über Pocket ID und Links in E-Mails, z. B. https://anlage.example.de. Leer: Name aus dem Zertifikat, ohne Zertifikat die Adresse der Anfrage.", ph: "https://…" },
    SIP_DOMAIN: { name: "SIP-Domain (Realm)", hinweis: "Realm der Gerätekennwörter und Domain der Apps. Ändern betrifft fest eingerichtete Tischtelefone." },
    SIP_PUBLIC_IP: { name: "Öffentliche IP für Medien", hinweis: "Nur nötig, wenn die öffentliche Adresse nicht über den Gateway-Namen zu finden ist. Meist leer.", ph: "leer = automatisch" },
    KAMAILIO_LOG_LEVEL: { name: "Protokollstufe Kamailio", auswahl: [["-1", "-1 nur Fehler"], ["0", "0 Warnungen"], ["1", "1 Hinweise"], ["2", "2 Information (Standard)"], ["3", "3 Fehlersuche (viel)"]] },
    SIP_GW_NAME: { name: "Name des SIP-Gateways", hinweis: "Setzt die Karte Zertifikat." },
    SIP_PUBLIC_DOMAIN: { name: "Öffentliche SIP-Domain", hinweis: "Setzt die Karte Zertifikat." },
    SMTP_HOST: { name: "Mailserver", ph: "smtp.example.de" },
    SMTP_PORT: { name: "Port", hinweis: "587 (STARTTLS) oder 465 (TLS)." },
    SMTP_USER: { name: "Benutzer" },
    SMTP_PASSWORD: { name: "Kennwort", typ: "password" },
    SMTP_FROM: { name: "Absender", hinweis: "Leer: der Benutzer.", ph: "Telefonanlage <anlage@example.de>" },
    VERWALTUNG_NETZE: { name: "Verwaltungsnetze", hinweis: "Netze mit Komma, z. B. 192.168.10.0/24,10.8.0.0/24. Leer: alle privaten Netze. Die Adresse des Servers gehört immer dazu.", ph: "leer = private Netze" },
    PUSH_ZENTRALE_URL: { name: "Adresse des zentralen Push-Dienstes", ph: "https://…" },
    APNS_BUNDLE_ID: { name: "Kennung der iOS-App (Bundle-ID)", hinweis: "Nur bei einer selbst gebauten App ändern. Passt sie nicht zur App, lehnt Apple jeden Push ab und iPhones klingeln nicht.", ph: "org.telrise.softphone" },
    VM_WHISPER_MODEL: { name: "Modell der Abschrift", hinweis: "Größere Modelle erkennen besser, brauchen aber mehr Arbeitsspeicher und Zeit." },
    STANDORTE: { name: "Tunnel zu Standort-Proxys", auswahl: [["", "aus"], ["1", "an"]], hinweis: "An: Dienst wg baut den Tunnel auf, Kamailio und rtpengine hören darin. Kamailio und rtpengine starten neu." },
    WG_NETZ: { name: "Tunnelnetz", hinweis: "Drei Zahlen eines privaten Netzes, z. B. 10.99.0: Zentrale .1, Standorte ab .2. Nur ändern, solange kein Proxy gekoppelt ist.", ph: "10.99.0" },
    UPDATE_BRANCH: { name: "Updates aus Branch", auswahl: [["main", "main (Standard)"], ["telefon", "telefon"]], hinweis: "Nur Versionen dieses Branches werden angeboten. Nach dem Ändern „Nach Updates suchen“." },
  };
  let U = null, ladend = null, auftrag = null;
  const meldungen = {};          // Formular-Kennung → {ok, text, link}
  const entwurf = {};            // Formular-Kennung → {Feld: Eingabe}: bleibt beim Neuzeichnen stehen, bis gespeichert ist

  async function laden(neu) {
    if (U && !neu) return U;
    if (!ladend) ladend = api("/api/umgebung").then(j => { ladend = null; U = j.ok ? j : U; return j.ok ? U : null; });
    return ladend;
  }

  function feld(k, id) {
    const f = FELDER[k] || { name: k }, offen = entwurf[id] || {};
    const w = (k in offen ? offen[k] : auftrag && auftrag.werte && k in auftrag.werte ? auftrag.werte[k] : (U.werte || {})[k]) ?? "";   // während des Auftrags: das Gespeicherte
    const nur = (U.nur_anzeige || []).includes(k) || (U.vom_haupt || []).includes(k), dis = auftrag || nur ? "disabled" : "";
    let eingabe;
    if (k === "VM_WHISPER_MODEL") {
      eingabe = `<select name="${k}" ${dis}>${(U.modelle || []).map(m => `<option ${m === w ? "selected" : ""}>${esc(m)}</option>`).join("")}</select>`;
    } else if (f.auswahl) {
      const opts = f.auswahl.some(([v]) => v === w) ? f.auswahl : [[w, w], ...f.auswahl];
      eingabe = `<select name="${k}" ${dis}>${opts.map(([v, t]) => `<option value="${esc(v)}" ${v === w ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
    } else if (f.typ === "password") {
      const gesetzt = (U.gesetzt || {})[k];
      eingabe = `<input name="${k}" type="password" autocomplete="new-password" value="${esc(offen[k] || "")}" ${dis} placeholder="${gesetzt ? "gesetzt – leer lassen = unverändert" : "nicht gesetzt"}">
        ${gesetzt ? `<label class="check"><input type="checkbox" name="${k}_LOESCHEN" ${offen[k + "_LOESCHEN"] ? "checked" : ""} ${dis}> Kennwort löschen</label>` : ""}`;
    } else {
      eingabe = `<input name="${k}" value="${esc(w)}" ${dis} spellcheck="false" autocapitalize="none" placeholder="${esc(f.ph || "")}" class="mono">`;
    }
    return `<div><label>${esc(f.name)}</label>${eingabe}${f.hinweis ? `<div class="hint">${esc(f.hinweis)}</div>` : ""}</div>`;
  }

  function formular(id, schluessel) {
    const m = meldungen[id];
    const fest = schluessel.some(k => (U.vom_haupt || []).includes(k));
    const aenderbar = schluessel.filter(k => (U.aenderbar || []).includes(k) && !(U.vom_haupt || []).includes(k));
    return `<form class="umgebung-form" data-form="${esc(id)}" data-schluessel="${esc(aenderbar.join(","))}" autocomplete="off">
      <div class="row">${schluessel.map(k => feld(k, id)).join("")}</div>
      ${fest ? `<div class="hint">Das wird am Hauptserver eingestellt und gilt für beide Server.</div>` : ""}
      ${aenderbar.length ? `<div class="actions"><button class="primary" type="submit" ${auftrag ? "disabled" : ""}>Speichern</button></div>` : ""}
      ${auftrag && auftrag.form === id ? `<div class="msg ok">${esc(auftrag.text)}<ul style="margin:4px 0 0">${(auftrag.schritte || []).map(s => `<li>${esc(s)}</li>`).join("")}</ul></div>` : ""}
      ${m ? `<div class="msg ${m.ok ? "ok" : "bad"}">${esc(m.text)}${m.link ? ` <a href="${esc(m.link)}">${esc(m.link)}</a>` : ""}</div>` : ""}
    </form>`;
  }

  function stellenFuellen(wurzel) {
    wurzel.querySelectorAll("[data-umgebung]").forEach(s => {
      const schl = s.dataset.umgebung.split(",");
      s.innerHTML = formular("e-" + schl.join("-"), schl);
    });
  }

  // Platzhalter in einer anderen Karte füllen (nach deren Neuzeichnen)
  async function einbauen(wurzel) {
    if (!wurzel.querySelector("[data-umgebung]") || !(await laden())) return;
    stellenFuellen(wurzel);
  }

  async function verfolgen(id, form, neueAdresse, werte) {
    auftrag = { id, form, werte, text: "Wird übernommen …", schritte: [] };
    zeichnen();
    let fehler = 0;
    for (;;) {
      await new Promise(r => setTimeout(r, 2000));
      const j = await api(`/api/dienste/auftrag/${id}`);
      if (!j.ok || !j.auftrag) {
        if (j.error === "Auftrag unbekannt") { meldungen[form] = { ok: false, text: "Auftrag nicht mehr abrufbar." }; break; }
        ++fehler;
        // Neue Adresse oder neuer Port: Die alte antwortet danach nie wieder
        if (neueAdresse && fehler > 15) { meldungen[form] = { ok: true, text: "Keine Antwort unter dieser Adresse. Weiter unter", link: neueAdresse }; break; }
        auftrag.text = "Dienste starten neu, einen Moment …";
        zeichnen(); continue;
      }
      fehler = 0;
      auftrag.schritte = j.auftrag.schritte || [];
      auftrag.text = "Wird übernommen …";
      if (j.auftrag.zustand === "fertig") {
        delete entwurf[form];
        meldungen[form] = neueAdresse ? { ok: true, text: "Gespeichert. Die Oberfläche ist jetzt unter", link: neueAdresse } : { ok: true, text: "Gespeichert." };
        break;
      }
      if (j.auftrag.zustand === "fehler") { meldungen[form] = { ok: false, text: j.auftrag.meldung || "Fehlgeschlagen." }; break; }
      zeichnen();
    }
    auftrag = null;
    await laden(true);
    zeichnen();
  }

  async function speichern(form) {
    const id = form.dataset.form, werte = {};
    for (const k of form.dataset.schluessel.split(",").filter(Boolean)) {
      const el = form.elements[k];
      if (el) werte[k] = el.value;
      const weg = form.elements[k + "_LOESCHEN"];
      if (weg && weg.checked) werte[k + "_LOESCHEN"] = true;
    }
    entwurf[id] = { ...werte };
    if (werte.SMTP_HOST) {       // „ssl://server:465/“ → Server und Port
      const t = werte.SMTP_HOST.trim().match(/^(?:[a-z]+:\/\/)?([^\/:]+)(?::(\d+))?\/?$/i);
      if (t) { werte.SMTP_HOST = t[1]; if (t[2]) werte.SMTP_PORT = t[2]; }
    }
    delete meldungen[id];
    let j = await api("/api/umgebung", { method: "PUT", body: JSON.stringify({ werte }) });
    if (!j.ok && j.bestaetigen) {
      if (!confirm(j.bestaetigen.join("\n\n") + "\n\nTrotzdem speichern?")) { zeichnen(); return; }
      j = await api("/api/umgebung", { method: "PUT", body: JSON.stringify({ werte, bestaetigt: true }) });
    }
    if (!j.ok) { meldungen[id] = { ok: false, text: j.error || "Fehler" }; zeichnen(); return; }
    if (!j.auftrag) { delete entwurf[id]; meldungen[id] = { ok: true, text: "Nichts geändert." }; zeichnen(); return; }
    const sichtbar = { ...werte };
    delete sichtbar.SMTP_PASSWORD;
    await verfolgen(j.auftrag, id, j.neue_adresse, sichtbar);
  }

  document.addEventListener("input", (e) => {
    const f = e.target.closest("form.umgebung-form"), n = e.target.name;
    if (f && n) (entwurf[f.dataset.form] ||= {})[n] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  });

  document.addEventListener("submit", (e) => {
    const f = e.target.closest("form.umgebung-form");
    if (!f) return;
    e.preventDefault();
    speichern(f);
  });

  // ---- eigene Karten ----
  const server = document.getElementById("server-card"), mail = document.getElementById("mail-card");

  function zeichnen() {
    if (!U) return;
    if (server) {
      server.hidden = false;
      server.innerHTML = `<h2>Server und Netz</h2><div class="body">
        <div class="hint">Einstellungen der Installation. Beim Speichern startet der Dienste-Agent die betroffenen Dienste neu
          und nimmt die Änderung zurück, wenn sie danach nicht laufen.</div>
        ${formular("server", ["HOST_IP", "WEB_PORT", "TELRISE_PUBLIC_URL", "SIP_DOMAIN", "SIP_PUBLIC_IP", "KAMAILIO_LOG_LEVEL"])}
        <div class="hint"><a href="/einrichtung#name">Domain und Name dieses Servers eintragen</a></div>
        <h3>Vom Zertifikat gesetzt</h3>${formular("gateway", ["SIP_GW_NAME", "SIP_PUBLIC_DOMAIN"])}</div>`;
    }
    if (mail) {
      const an = ($("#umgebung-testmail") || {}).value || "";
      mail.hidden = false;
      mail.innerHTML = `<h2>E-Mail-Versand</h2><div class="body">
        <div class="hint">Für Sprachnachrichten, Aufzeichnungen, QR-Codes der Apps und Meldungen. Beim Speichern startet Asterisk neu, laufende Gespräche brechen ab.</div>
        ${formular("mail", ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"])}
        <div class="geraet"><input id="umgebung-testmail" type="email" placeholder="Empfänger der Testmail" value="${esc(an)}">
          <button type="button" data-umgebung-test ${auftrag ? "disabled" : ""}>Testmail senden</button></div>
        <div class="hint">Die Testmail benutzt die gespeicherten Werte.</div>
        ${meldungen.test ? `<div class="msg ${meldungen.test.ok ? "ok" : "bad"}">${esc(meldungen.test.text)}</div>` : ""}<div id="mail-zert"></div></div>`;
      MailZertifikat($("#mail-zert"), meldungen.test && meldungen.test.antwort, (an) => {
        delete meldungen.test;
        zeichnen();
        if (an) $("button[data-umgebung-test]").click();
      });
    }
    stellenFuellen(document);
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-umgebung-test]");
    if (!b) return;
    if (Object.entries(entwurf.mail || {}).some(([k, v]) => k === "SMTP_PASSWORD" ? v : v !== ((U.werte || {})[k] ?? "") && v !== false)) {
      meldungen.test = { ok: false, text: "Die Änderungen sind noch nicht gespeichert. Bitte erst speichern." };
      zeichnen();
      return;
    }
    b.disabled = true;
    const j = await api("/api/umgebung/testmail", { method: "POST", body: JSON.stringify({ an: $("#umgebung-testmail").value.trim() }) });
    meldungen.test = j.ok ? { ok: true, text: "Testmail gesendet." } : { ok: false, text: j.error || "Fehler", antwort: j };
    zeichnen();
  });

  window.UMGEBUNG = { laden, einbauen };
  laden().then(u => { if (u) zeichnen(); });
})();
