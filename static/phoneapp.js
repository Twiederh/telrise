// Tab "Softphone": Telrise Softphone (eigene App fuer iPhone, iPad, Mac) - APNs-Schluessel, Local Push, App-Schluessel,
// ohne CME zusaetzlich die Karte „Zentraler Push-Dienst“.
// Eigene Karte; nutzt die Helfer aus index.html ($, esc, api, badge, showMsg). Server: phoneapp.py
(() => {
  let card = document.getElementById("phoneapp-card");
  if (!card) {
    card = document.createElement("section");
    card.className = "card";
    card.id = "phoneapp-card";
    document.querySelector("main").appendChild(card);
  }
  card.innerHTML = `<h2>Telrise Softphone (Softphone)</h2><div class="body" id="pa-body"><div class="empty">Lädt …</div></div>`;
  let reveal = false;
  // Ohne CME (ANLAGE=asterisk) stehen die Geräte im Tab „Anlage“
  const ohneCme = typeof META !== "undefined" && META.anlage === "asterisk";

  const ago = (t) => {
    if (!t) return "–";
    const s = Math.max(0, Math.round(Date.now() / 1000 - t));
    return s < 90 ? `vor ${s} s` : s < 5400 ? `vor ${Math.round(s / 60)} min` : new Date(t * 1000).toLocaleString("de-DE");
  };
  // Klartext (App-Schlüssel, Local-Push-Secret, Passwort der Steuerung) liefert der Server nur auf Anforderung
  let klar = null;
  const klarHolen = async () => {
    const g = await api("/api/phoneapp/geheimnisse", { method: "POST", body: "{}" });
    if (!g.ok) throw new Error(g.error || "Fehler");
    return g;
  };
  const secretTxt = (v, feld) => reveal && klar ? esc(klar[feld] || "") : (v ? "•".repeat(12) : '<span class="muted">–</span>');

  async function load() {
    const [j, d, mob, sl] = await Promise.all([api("/api/phoneapp"), api("/api/phoneapp/devices"), api("/api/phoneapp/mobiles"),
      api("/api/sharedline").catch(() => ({}))]);
    // Anmeldung der Mobilgeräte am Gateway (telrise prüft das Passwort): Name (klein) -> Status
    const appReg = Object.fromEntries(((sl && (sl.apps_alle || sl.apps)) || []).map(a => [a.name.toLowerCase(), a]));
    const cmeState = (x) => x.state === "REGISTERED"
      ? badge("ok", "an CME angemeldet") + (x.ip ? ` <span class="mono muted">${esc(x.ip)}</span>` : "")
      : badge("bad", x.state ? `an CME: ${x.state.toLowerCase()}` : "an CME nicht angemeldet");
    const until = (t) => new Date(t * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    const appState = (name) => {
      const a = appReg[name.toLowerCase()];
      if (!a) return badge("warn", "noch nie angemeldet");
      const info = ` <span class="muted">${esc(ago(a.time))}${a.ip ? ` · <span class="mono">${esc(a.ip)}</span>` : ""}${
        a.ua ? ` · ${esc(a.ua)}` : ""}</span>`;
      if (a.state === "angemeldet") return (a.server ? a.server.map(s => badge(a.server.some(x => x.aktiv) ? "ok" : "warn", s.name)).join(" ")
        : badge("ok", `angemeldet bis ${until(a.until)}`)) + info;
      if (a.state === "abgemeldet") return badge("warn", "abgemeldet („Nicht stören“ oder App beendet) – klingelt nicht") + info;
      return badge("bad", `abgelaufen seit ${until(a.until)}`) + info;
    };
    const b = $("#pa-body");
    if (!j.ok) { b.innerHTML = `<div class="msg bad" style="display:block">${esc(j.error || "Fehler")}</div>`; return; }
    const r = j.relay || {}, a = j.apns || {}, devs = (r.localpush || {}).devices || [];
    const relay = r.online ? badge("ok", "läuft") : badge("bad", "keine Verbindung");
    const apns = a.configured ? badge("ok", `eingerichtet (${a.key_id})`) : badge("bad", "fehlt");
    const fc = j.fcm || {};
    const fcmBadge = fc.configured ? badge("ok", `eingerichtet (${esc(fc.project_id)})`) : badge("bad", "fehlt");
    // Mit zentralem Push-Dienst fehlt ein eigener Schlüssel nicht: verborgen, bis der Dienst entfernt wird. Ein vorhandener
    // bleibt zu sehen, er geht vor
    const ohneApns = j.zentrale && !a.configured, ohneFcm = j.zentrale && !fc.configured;
    const lp = r.last_push && r.last_push.time
      ? `${esc(r.last_push.from || "?")} – ${esc(r.last_push.via || "…")} (${ago(r.last_push.time)})` : '<span class="muted">noch keiner</span>';
    b.innerHTML = `
      <div class="hint">${ohneCme ? "Geräte anlegen und einrichten: Tab <b>Anlage</b>. Schläft" : "Die App meldet sich über das SIP-Gateway (Kamailio) an CME an. Schläft"} die App, weckt sie der push-relay:
        im Heim-WLAN direkt über Local Push, unterwegs über Apple (APNs).${ohneCme ? "" : ` Am Router wird jede App als Telefon vom Typ
        <b>Telrise Softphone</b> angelegt (Gerätename <span class="mono">${esc(j.prefix)}&lt;Nebenstelle&gt;</span>, Tab Telefone).`}</div>

      <h3>Status</h3>
      <div class="kv"><span class="muted">push-relay</span><span>${relay}</span></div>
      ${ohneApns ? `<div class="kv"><span class="muted">Push für iPhone</span><span>${badge("ok", "über den zentralen Push-Dienst")}</span></div>`
        : `<div class="kv"><span class="muted">APNs-Schlüssel</span><span>${apns}</span></div>`}
      ${ohneFcm ? `<div class="kv"><span class="muted">Push für Android</span><span>${badge("ok", "über den zentralen Push-Dienst")}</span></div>`
        : `<div class="kv"><span class="muted">FCM-Schlüssel (Android)</span><span>${fcmBadge}</span></div>`}
      <div class="kv"><span class="muted">Im WLAN verbunden (Local Push)</span><span>${devs.length
        ? devs.map(d => `<span class="mono">${esc(d.peer)}</span> <span class="muted">${ago(d.since)}</span>`).join("<br>")
        : '<span class="muted">kein Gerät</span>'}</span></div>
      <div class="kv"><span class="muted">Letzter Anruf-Push</span><span>${lp}</span></div>
      ${ohneApns ? "" : `<div class="kv"><span class="muted">Letzter APNs-Versand</span><span class="mono">${esc((r.apns || {}).last_result || "–")}</span></div>`}

      ${ohneCme ? "" : `<h3>Geräte (Pools vom Typ Softphone)</h3>
      <div class="hint">Der <b>Mac</b> meldet sich wie Cisco Jabber direkt an CME an – als Telefon vom Typ <b>Softphone</b>
        (Tab Telefone) mit frei wählbarem Gerätenamen, z. B. <span class="mono">SIPMacMini</span>; denselben Namen in der App eintragen.
        CME speichert Passwörter verschlüsselt, deshalb merkt telrise sie sich; fehlt eins, hier <b>Zugangsdaten setzen</b>.</div>
      ${(d && d.devices && d.devices.some(x => x.kind !== "mobile")) ? d.devices.filter(x => x.kind !== "mobile").map(x => `
        <div class="kv"><span><span class="mono">${esc(x.device)}</span> <span class="muted">Pool ${esc(x.tag)}</span>
          <br>${cmeState(x)}</span>
          <span>${x.creds ? badge("ok", "Zugangsdaten hinterlegt") : badge("bad", "Zugangsdaten fehlen")}
            <button class="small" data-act="creds" data-tag="${esc(x.tag)}">${x.creds ? "Neu setzen" : "Zugangsdaten setzen"}</button></span></div>`).join("")
        : '<div class="empty">Noch kein Telefon vom Typ Softphone (Tab Telefone).</div>'}

      <h3>Mobilgeräte (iPhone, iPad, Vision Pro)</h3>
      <div class="hint">Mobilgeräte melden sich nur am Push-Gateway an, jedes mit eigenem Namen (z. B.
        <span class="mono">MOBIphone</span>) – denselben Namen in der App unter <b>Gerätename</b> eintragen; das Passwort holt
        sie sich hier ab. Alle Mobilgeräte einer Nummer klingeln zusammen mit Tischtelefon und Mac (Shared Line).</div>
      ${((mob && mob.devices) || []).map(m => `
        <div class="kv"><span><span class="mono">${esc(m.name)}</span> <span class="muted">${esc(m.number)}${m.push ? " · Mitteilungen an" : ""}</span>
          <br>${appState(m.name)}</span>
          <span>${(d && d.numbers && d.numbers.length > 1) ? `<select class="pa-mob-num" data-name="${esc(m.name)}">${d.numbers.map(n =>
              `<option value="${esc(n.tag)}"${n.number === m.number ? " selected" : ""}>${esc(n.number)}</option>`).join("")}</select>
            <button class="small" data-act="mob-num" data-name="${esc(m.name)}">Nummer ändern</button>` : ""}
            <button class="small" data-act="mob-qr" data-name="${esc(m.name)}">QR-Code</button>
            <button class="small" data-act="mob-pw" data-name="${esc(m.name)}">Neues Passwort</button>
            <button class="small" data-act="mob-del" data-name="${esc(m.name)}">Entfernen</button></span></div>`).join("")
        || '<div class="empty">Noch kein Mobilgerät.</div>'}
      ${((d && d.devices) || []).filter(x => x.kind === "mobile").map(x => `
        <div class="kv"><span><span class="muted">Für CME: Pool ${esc(x.tag)}</span> <span class="mono">${esc(x.device)}</span>
          <span class="muted">(steht für alle Mobilgeräte der Nummer, legt telrise selbst an)</span>
          <br>${cmeState(x)}</span>
          <span>${x.creds ? badge("ok", "Zugangsdaten hinterlegt") : badge("bad", "Zugangsdaten fehlen")}
            <button class="small" data-act="creds" data-tag="${esc(x.tag)}">${x.creds ? "Neu setzen" : "Zugangsdaten setzen"}</button></span></div>`).join("")}
      ${(d && d.numbers && d.numbers.length) ? `
        <div class="kv"><span class="muted">Mobilgerät hinzufügen</span><span>
          <input id="pa-mob-name" placeholder="MOBIphone" size="14">
          <select id="pa-mob-dn">${d.numbers.map(n =>
            `<option value="${esc(n.tag)}">${esc(n.number)}${n.shared ? "" : " (wird Shared Line)"}</option>`).join("")}</select>
          <button class="small" data-act="mob-add">Hinzufügen</button></span></div>` : ""}`}

      <h3>Einrichtung in der App</h3>
      <div class="hint">Am einfachsten: ${ohneCme ? "im Tab Anlage" : "unter Mobilgeräte"} beim Gerät <b>QR-Code</b> wählen (geht auch per Mail an den Benutzer).
        Von Hand: iPhone/iPad <b>Einstellungen → Apps → Telrise Softphone</b>. Mac: Menüleiste → <b>Einstellungen</b>.
        Mehr braucht die App nicht – den Rest (Gateway, ${ohneCme ? "" : "CME, "}Local Push, Voicemail-Nummer) holt sie sich hier ab.</div>
      <div class="kv"><span class="muted">telrise-Adresse</span><span class="mono">${esc(j.url)}</span></div>
      <div class="kv"><span class="muted">App-Schlüssel</span><span><span class="mono">${secretTxt(j.token, "token")}</span>
        <button class="small" data-act="reveal">${reveal ? "Verbergen" : "Anzeigen"}</button>
        <button class="small" data-act="copy" data-geheim="token">Kopieren</button>
        <button class="small" data-act="renew" data-what="token">Neu erzeugen</button></span></div>
      <div class="kv"><span class="muted">Nebenstelle</span><span>${ohneCme ? "Nummer des Anschlusses" : "Rufnummer der ersten Leitung des Telefons"}</span></div>

      ${ohneCme ? "" : `<h3>Tischtelefon-Steuerung (Mac)</h3>
      <div class="hint">Der Mac steuert ein Cisco-Tischtelefon über dessen Webserver (CGI/Execute). Das Telefon prüft die
        Zugangsdaten über die <b>Authentication URL</b> – CMEs eigenes <span class="mono">authenticate.asp</span> kennt nur
        SCCP-Telefone, deshalb beantwortet telrise die Abfrage. Die Mac-App übernimmt Benutzer und Passwort automatisch.
        Einmal am CME eintragen und die Tischtelefone neu starten:</div>
      <pre class="mono">voice register global
 url authentication ${esc(j.auth_url)}
 create profile
 apply-config
telephony-service
 service phone webAccess 0</pre>
      <div class="kv"><span class="muted">Benutzer</span><span class="mono">${esc(j.exec_user)}</span></div>
      <div class="kv"><span class="muted">Passwort</span><span><span class="mono">${secretTxt(j.exec_password, "exec_password")}</span>
        <button class="small" data-act="copy" data-geheim="exec_password">Kopieren</button>
        <button class="small" data-act="renew" data-what="exec">Neu erzeugen</button></span></div>`}

      <h3>Push-Gateway und Local Push</h3>
      <form id="f-pa-set">
        <div class="row">
          <div><label>Gateway (DNS-Name oder IP des Docker-Hosts)</label><input name="gateway_host" value="${esc(j.gateway_host)}" placeholder="sip-gw.example.de"></div>
          <div><label>SIP-Port (Gateway, TCP)</label><input name="gateway_port" type="number" value="${esc(j.gateway_port)}"></div>
        </div>
        <div class="row">
          <div><label>Local-Push-Port (TCP)</label><input name="localpush_port" type="number" value="${esc(j.localpush_port)}"></div>
          <div><label>WLAN-Namen (SSIDs) für Local Push, kommagetrennt</label><input name="ssids" value="${esc(j.ssids)}" placeholder="Zuhause, Zuhause-5G"></div>
        </div>
        <div><label>Weitere SIP-Domains (Aliasse von ${j.public_domain ? `<span class="mono">${esc(j.public_domain)}</span>` : "SIP_PUBLIC_DOMAIN"}), kommagetrennt</label>
          <input name="sip_domains" value="${esc((j.sip_domains || []).join(", "))}" placeholder="example.net, example.org" class="mono"
            ${j.public_domain ? "" : "disabled"}></div>
        <div class="hint">Kamailio nimmt Anrufe an <span class="mono">name@&lt;weitere Domain&gt;</span> wie an
          <span class="mono">name@${esc(j.public_domain || "SIP_PUBLIC_DOMAIN")}</span> an (Aliasse aus dem Tab Benutzer, Jitsi-Räume).
          Im DNS der Domain müssen <span class="mono">_sips._tcp</span>/<span class="mono">_sip._tcp</span>/<span class="mono">_sip._udp</span>
          auf das Gateway zeigen. Kamailio übernimmt die Liste in spätestens 20 s.
          <button class="small" type="button" data-act="dnscheck" ${j.public_domain ? "" : "disabled"}>DNS prüfen</button>
          <button class="small" type="button" data-act="dnsplan" ${j.public_domain ? "" : "disabled"}>DNS-Einträge anlegen und korrigieren</button></div>
        <div id="pa-dns"></div>
        <label><input type="checkbox" name="aufnahme" ${j.aufnahme ? "checked" : ""}> Benutzer dürfen in den Softphones aufnehmen</label>
        <div class="hint">Aus: Die Apps zeigen keinen Aufnahme-Knopf, eine laufende Aufnahme in der App endet. Die Aufzeichnung
          durch die Anlage (Tab Aufzeichnung) läuft unabhängig davon weiter. Änderungen gehen sofort an alle Apps.</div>
        <label><input type="checkbox" name="geraetepruefung" ${j.geraetepruefung === "protokoll" ? "" : "checked"}> Apps streng an ihr Gerät binden</label>
        <div class="hint">An: Jede App weist sich mit dem Geheimnis ihres Geräts aus und kommt nur an Voicemail, Aufnahmen und
          Nachrichten der eigenen Nummer. Ältere Apps brauchen dafür ein Update und einen neuen QR-Code. Aus: wie früher, der
          gemeinsame App-Schlüssel reicht, Verstöße stehen nur im Protokoll – nur für die Zeit, bis alle Apps aktualisiert sind.</div>
        <div class="kv"><span class="muted">Local-Push-Secret</span><span><span class="mono">${secretTxt(j.secret, "secret")}</span>
          <button class="small" type="button" data-act="renew" data-what="secret">Neu erzeugen</button></span></div>
        <div class="hint">Die Ports müssen zum Stack passen (<span class="mono">SIP_GW_PORT</span>, <span class="mono">RELAY_LOCALPUSH_PORT</span>).
          Nach einem neuen Secret melden sich die Apps beim nächsten Abruf der Einstellungen neu an.</div>
        <div class="actions"><button class="primary" type="submit">Speichern</button></div>
        <div class="msg" id="m-pa-set"></div>
      </form>
      ${ohneCme ? "" : '<div id="pa-domains"></div><div id="pa-chat"></div><div id="pa-sprache"></div>'}

      <h3 ${ohneApns ? "hidden" : ""}>APNs (Push über Apple, unterwegs)</h3>
      <form id="f-pa-apns" ${ohneApns ? "hidden" : ""}>
        <div class="hint">Apple Developer → <b>Certificates, Identifiers &amp; Profiles → Keys → +</b> → „Apple Push Notifications service (APNs)“,
          Environment <b>Sandbox &amp; Production</b>, Key Restriction <b>Team Scoped</b>. Die <span class="mono">.p8</span>-Datei lässt sich nur einmal herunterladen.
          Topic: <span class="mono">${esc(j.bundle_id)}.voip</span>.</div>
        <div class="row">
          <div><label>Schlüsseldatei (.p8)${a.configured ? " – leer lassen, um nur die Werte zu ändern" : ""}</label><input name="keyfile" type="file" accept=".p8"></div>
          <div><label>Key-ID (aus dem Dateinamen AuthKey_&lt;Key-ID&gt;.p8)</label><input name="key_id" value="${esc(a.key_id)}" maxlength="10" class="mono"></div>
        </div>
        <div class="row">
          <div><label>Team-ID</label><input name="team_id" value="${esc(a.team_id)}" maxlength="10" class="mono"></div>
          <div><label>Umgebung</label><select name="env">
            ${["auto", "sandbox", "production"].map(e => `<option value="${e}" ${a.env === e ? "selected" : ""}>${
              {auto: "automatisch (aus dem Token der App)", sandbox: "Sandbox (aus Xcode installiert)", production: "Production (TestFlight / App Store)"}[e]}</option>`).join("")}
          </select></div>
        </div>
        ${a.uploaded ? `<div class="hint">Gespeichert am ${esc(a.uploaded)}. Der push-relay übernimmt Änderungen sofort.</div>` : ""}
        <div class="actions"><button class="primary" type="submit">Speichern</button>
          ${a.configured ? '<button type="button" class="danger" data-act="del-apns">Schlüssel löschen</button>' : ""}</div>
        <div class="msg" id="m-pa-apns"></div>
      </form>

      <h3 ${ohneFcm ? "hidden" : ""}>FCM (Push für Android)</h3>
      <form id="f-pa-fcm" ${ohneFcm ? "hidden" : ""}>
        <div class="hint">Firebase-Konsole → Projekteinstellungen → <b>Dienstkonten</b> → <b>Neuen privaten Schlüssel generieren</b>.
          Die JSON-Datei enthält den Schlüssel; sie wird nur im Volume gespeichert und nicht angezeigt.
          Paket der App: <span class="mono">org.telrise.softphone</span>.</div>
        <div class="row">
          <div><label>Dienstkonto-Datei (.json)${fc.configured ? " – leer lassen, um nichts zu ändern" : ""}</label>
            <input name="keyfile" type="file" accept=".json,application/json"></div>
        </div>
        ${fc.configured ? `<div class="hint">Projekt <span class="mono">${esc(fc.project_id)}</span>, Konto <span class="mono">${esc(fc.client_email)}</span>,
          gespeichert am ${esc(fc.uploaded || "?")}. Der push-relay übernimmt die Datei sofort.</div>` : ""}
        <div class="actions"><button class="primary" type="submit">Hochladen</button>
          ${fc.configured ? '<button type="button" class="danger" data-act="del-fcm">Schlüssel löschen</button>' : ""}</div>
        <div class="msg" id="m-pa-fcm"></div>
      </form>`;
    const dk = $("#pa-domains");
    if (dk) {
      if (window.domainKarte) window.domainKarte(dk);
      else { const sc = document.createElement("script"); sc.src = "/static/domains.js"; sc.onload = () => window.domainKarte(dk); document.body.appendChild(sc); }
    }
    const ck = $("#pa-chat");
    if (ck) {
      if (window.chatKarte) window.chatKarte(ck, false);
      else { const sc = document.createElement("script"); sc.src = "/static/chat.js"; sc.onload = () => window.chatKarte(ck, false); document.body.appendChild(sc); }
    }
    const sk = $("#pa-sprache");
    if (sk) {
      if (window.spracheKarte) window.spracheKarte(sk);
      else { const sc = document.createElement("script"); sc.src = "/static/sprache.js"; sc.onload = () => window.spracheKarte(sk); document.body.appendChild(sc); }
    }
    const f = $("#f-pa-apns");
    f.keyfile.addEventListener("change", () => {
      const m = (f.keyfile.files[0]?.name || "").toUpperCase().match(/([A-Z0-9]{10})\.P8$/);
      if (m) f.key_id.value = m[1];
    });
  }

  card.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-act]");
    if (!b) return;
    e.preventDefault();
    if (b.dataset.act === "dnscheck") {
      const box = $("#pa-dns");
      box.innerHTML = '<div class="hint">Frage den öffentlichen DNS …</div>';
      const r = await api("/api/phoneapp/dnscheck");
      if (!r.ok) { box.innerHTML = `<div class="msg bad" style="display:block">${esc(r.error || "Fehler")}</div>`; return; }
      const row = (ok, name, want, found, msg) => `<tr><td>${badge(ok ? "ok" : "bad", ok ? "ok" : "fehlt")}</td>
        <td class="mono">${esc(name)}</td><td class="mono">${esc(want)}</td><td class="mono">${found.map(esc).join("<br>") || "–"}</td><td>${esc(msg || "")}</td></tr>`;
      box.innerHTML = `<table style="margin-top:6px"><thead><tr><th></th><th>Eintrag</th><th>Soll</th><th>Ist (${esc(r.server)})</th><th></th></tr></thead><tbody>
        ${row(r.gateway_ok, r.gateway, "A <öffentliche IP>", r.gateway_ips || [], r.gateway_msg || "passt")}
        ${r.domains.map(d => d.entries.map(e => row(e.ok, e.name, e.want, e.found, e.msg)).join("")).join("")}
        </tbody></table>
        <div class="hint">${r.all_ok ? "Alle Einträge passen." : "Fehlende Einträge beim DNS-Anbieter der Domain anlegen (Priorität 10, Gewicht 0); Änderungen brauchen je nach TTL einige Minuten."}</div>
        ${!r.all_ok && r.anbieter && r.anbieter.grund ? `<div class="hint">${esc(r.anbieter.grund)}</div>` : ""}`;
      return;
    }
    if (b.dataset.act === "dnsplan") {
      const box = $("#pa-dns"), fehler = (r) => { box.innerHTML = `<div class="msg bad" style="display:block">${esc(r.error || "Fehler")}</div>`; };
      const feld = $("#f-pa-set").sip_domains;
      if (feld.value !== feld.defaultValue) return fehler({ error: "Bitte erst die geänderten SIP-Domains speichern." });
      box.innerHTML = '<div class="hint">Lese die Einträge beim DNS-Anbieter …</div>';
      b.disabled = true;
      const p = await api("/api/phoneapp/dns-abgleich", { method: "POST", body: "{}" }).finally(() => { b.disabled = false; });
      if (!p.ok) return fehler(p);
      const liste = (l) => l.map(x => `<div class="mono">${esc(x)}</div>`).join("");
      box.innerHTML = `${p.schritte.length ? `<table style="margin-top:6px"><thead><tr><th></th><th>Bisher</th><th>Neu</th></tr></thead><tbody>
        ${p.schritte.map(s => `<tr><td>${s.art === "aendern" ? badge("warn", "ändern") : badge("ok", "anlegen")}</td>
          <td class="mono">${esc(s.alt || "–")}</td><td class="mono">${esc(s.neu)}</td></tr>`).join("")}</tbody></table>
        <div class="actions"><button class="primary" type="button" data-act="dnsapply">Beim DNS-Anbieter eintragen</button></div>`
        : p.fremd.length ? "" : '<div class="hint">Beim DNS-Anbieter stimmen alle Einträge.</div>'}
        ${p.ueberzaehlig.length ? `<div class="hint">Zusätzliche Einträge, die Telrise nicht anfasst (Anrufer landen evtl. dort):${liste(p.ueberzaehlig)}</div>` : ""}
        ${p.fremd.length ? `<div class="hint">Nicht in diesem Konto beim DNS-Anbieter, dort bitte selbst eintragen:${liste(p.fremd)}</div>` : ""}`;
      const los = box.querySelector('[data-act="dnsapply"]');
      if (los) los.onclick = async (ev) => {
        ev.preventDefault(); ev.stopPropagation();
        los.disabled = true; los.textContent = "Trage ein …";
        const r = await api("/api/phoneapp/dns-abgleich", { method: "POST", body: JSON.stringify({ kennung: p.kennung }) });
        if (!r.ok) return fehler(r);
        box.innerHTML = r.rest
          ? `<div class="msg bad" style="display:block">${r.fertig} Einträge geschrieben, ${r.rest} stimmen noch nicht. Bitte noch einmal prüfen.</div>`
          : `<div class="msg ok" style="display:block">${r.fertig} Einträge geschrieben. Der öffentliche DNS zeigt sie oft erst nach einigen Minuten.</div>`;
      };
      return;
    }
    const act = b.dataset.act;
    if (act === "reveal") {
      reveal = !reveal;
      klar = null;
      if (reveal) { try { klar = await klarHolen(); } catch (e) { reveal = false; alert(e.message); } }
      return load();
    }
    if (act === "copy") {
      let v = b.dataset.v;
      if (b.dataset.geheim) { try { v = (await klarHolen())[b.dataset.geheim]; } catch { v = ""; } }
      b.textContent = v && await kopieren(v) ? "Kopiert" : "Geht nicht";
      return;
    }
    if (act === "renew") {
      const what = { token: "einen neuen App-Schlüssel (alle Apps müssen ihn neu eintragen)",
                     secret: "ein neues Local-Push-Secret",
                     exec: "ein neues Passwort für die Tischtelefon-Steuerung" }[b.dataset.what];
      if (!confirm(`Wirklich ${what} erzeugen?`)) return;
      await api("/api/phoneapp/renew", { method: "POST", body: JSON.stringify({ what: b.dataset.what }) });
      reveal = true;
      try { klar = await klarHolen(); } catch { reveal = false; }
      return load();
    }
    if (act === "creds") {
      if (!confirm(`Neues SIP-Passwort für Pool ${b.dataset.tag} setzen? Die Apps holen es sich beim nächsten Abruf.`)) return;
      b.disabled = true;
      const r = await api(`/api/phoneapp/devices/${b.dataset.tag}/credentials`, { method: "POST", body: "{}" });
      if (!r.ok) { alert(r.error || "Fehler"); b.disabled = false; return; }
      return load();
    }
    if (act === "mob-add") {
      b.disabled = true;
      const r = await api("/api/phoneapp/mobiles", { method: "POST",
        body: JSON.stringify({ name: $("#pa-mob-name").value.trim(), dn: $("#pa-mob-dn").value }) });
      if (!r.ok) { alert(r.error || "Fehler"); b.disabled = false; return; }
      return load();
    }
    if (act === "mob-del") {
      if (!confirm(`${b.dataset.name} entfernen? Das Gerät kann sich danach nicht mehr anmelden.`)) return;
      await api(`/api/phoneapp/mobiles/${encodeURIComponent(b.dataset.name)}`, { method: "DELETE" });
      return load();
    }
    if (act === "mob-qr") {
      b.disabled = true;
      const r = await api(`/api/phoneapp/mobiles/${encodeURIComponent(b.dataset.name)}/onboarding`,
        { method: "POST", body: "{}" });
      b.disabled = false;
      if (!r.ok) { alert(r.error || "Fehler"); return; }
      showOnboarding(r);
      return;
    }
    if (act === "mob-num") {
      const sel = [...document.querySelectorAll(".pa-mob-num")].find(x => x.dataset.name === b.dataset.name);
      const nr = sel.options[sel.selectedIndex].text;
      if (!confirm(`${b.dataset.name} auf ${nr} umstellen? Die App meldet sich danach mit der neuen Nummer an ` +
                   `(Android übernimmt sie selbst, iPhone/Mac: Nummer in der App ändern).`)) return;
      b.disabled = true;
      const r = await api(`/api/phoneapp/mobiles/${encodeURIComponent(b.dataset.name)}/number`, { method: "POST",
        body: JSON.stringify({ dn: sel.value }) });
      if (!r.ok) { alert(r.error || "Fehler"); b.disabled = false; return; }
      return load();
    }
    if (act === "mob-pw") {
      if (!confirm(`Neues Passwort für ${b.dataset.name}? Die App holt es sich beim nächsten Abruf.`)) return;
      await api(`/api/phoneapp/mobiles/${encodeURIComponent(b.dataset.name)}/password`, { method: "POST", body: "{}" });
      return load();
    }
    if (act === "del-fcm") {
      if (!confirm("FCM-Schlüssel löschen? Android-Apps klingeln dann nicht mehr, wenn sie geschlossen sind.")) return;
      await api("/api/phoneapp/fcm", { method: "DELETE" });
      return load();
    }
    if (act === "del-apns") {
      if (!confirm("APNs-Schlüssel löschen? Unterwegs klingeln die Apps dann nicht mehr.")) return;
      await api("/api/phoneapp/apns", { method: "DELETE" });
      return load();
    }
  });

  card.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const btn = f.querySelector("button[type=submit]");
    btn.disabled = true;
    let j;
    if (f.id === "f-pa-set") {
      j = await api("/api/phoneapp/settings", { method: "POST", body: JSON.stringify({
        gateway_host: f.gateway_host.value, gateway_port: f.gateway_port.value,
        localpush_port: f.localpush_port.value, ssids: f.ssids.value, aufnahme: f.aufnahme.checked, geraetepruefung: f.geraetepruefung.checked ? "streng" : "protokoll",
        ...(f.sip_domains.disabled ? {} : { sip_domains: f.sip_domains.value }) }) });
    } else if (f.id === "f-pa-fcm") {
      const fd = new FormData(f);
      if (!f.keyfile.files.length) fd.delete("keyfile");
      const r = await fetch("/api/phoneapp/fcm", { method: "POST", body: fd, headers: { "X-Telrise-Request": "1" } });
      try { j = await r.json(); } catch { j = { ok: false, error: `HTTP ${r.status}` }; }
    } else if (f.id === "f-pa-apns") {
      const fd = new FormData(f);
      if (!f.keyfile.files.length) fd.delete("keyfile");
      const r = await fetch("/api/phoneapp/apns", { method: "POST", body: fd, headers: { "X-Telrise-Request": "1" } });
      try { j = await r.json(); } catch { j = { ok: false, error: `HTTP ${r.status}` }; }
    }
    btn.disabled = false;
    const m = f.querySelector(".msg");
    if (!j || !j.ok) { showMsg(m, false, (j && j.error) || "Fehler"); return; }
    await load();
    showMsg(document.querySelector(`#${f.id} .msg`), true, "Gespeichert.");
  });

  // ---------- Karte „Zentraler Push-Dienst“ (nur ohne CME; push_zentrale.py) ----------
  // Sie erscheint nur, wenn GET /api/push-zentrale 200 liefert. Mit CME gibt es die Route nicht.
  let zKarte = null;
  async function ladeZentrale() {
    if (!ohneCme) return;
    let r, z;
    try { r = await fetch("/api/push-zentrale"); } catch { return; }
    if (r.status !== 200) { if (zKarte) zKarte.hidden = true; return; }
    try { z = await r.json(); } catch { return; }
    if (!z.ok) return;
    if (!zKarte) {
      zKarte = document.createElement("section");
      zKarte.className = "card";
      zKarte.id = "push-zentrale-card";
      card.after(zKarte);
      zKarte.addEventListener("submit", zentraleSpeichern);
      zKarte.addEventListener("click", zentraleEntfernen);
    }
    zKarte.hidden = false;
    const zz = z.zustand || {}, er = zz.erreichbar;
    const zustand = !z.gesetzt ? badge("neutral", "kein Schlüssel eingetragen")
      : zz.ok === true ? badge("ok", "erreichbar")
      : zz.ok === false ? badge("bad", `${zz.fehler === "Schlüssel ungültig oder gesperrt" ? "Fehler" : "nicht erreichbar"} seit ${zz.seit ? new Date(zz.seit * 1000).toLocaleString("de-DE") : "?"}: ${zz.fehler || "unbekannt"}`)
      : badge("neutral", "noch nicht geprüft");
    let ports = '<span class="muted">–</span>';
    if (er && er.ports) {
      const zu = Object.keys(er.ports).filter(p => er.ports[p] !== true);
      ports = (zu.length ? badge("warn", `nicht erreichbar: TCP ${zu.join(", ")}`) : badge("ok", `erreichbar: TCP ${Object.keys(er.ports).join(", ")}`))
        + ` <span class="muted">von <span class="mono">${esc(er.ip)}</span>, ${esc(ago(er.zeit))}</span>`;
    }
    // .kv hat sonst kein Layout: Bezeichnung und Wert nebeneinander mit Abstand (nur diese Karte)
    zKarte.innerHTML = `<style>#push-zentrale-card .kv{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline;margin:4px 0}
      #push-zentrale-card .kv>span:first-child{min-width:140px}</style>
      <h2>Zentraler Push-Dienst</h2><div class="body">
      <div class="hint">Ohne eigene Schlüssel weckt der zentrale Push-Dienst die iPhones (APNs) und Android-Geräte (FCM) für Anrufe.
        Bei neuen iPhone-Apps gehen Name und Nummer des Anrufers nur verschlüsselt hinaus. ${z.gesetzt && z.url ? "Eigene Schlüssel sind so lange ausgeblendet, ein schon hochgeladener geht vor." : "Ein eigener Schlüssel (oben) geht jeweils vor."}</div>
      <div class="kv"><span class="muted">Adresse</span><span class="mono">${z.url ? esc(z.url) : '<span class="muted">keine eingetragen</span>'}</span></div>
      <div class="kv"><span class="muted">Name der Anlage</span><span>${z.gesetzt && z.name ? esc(z.name) : '<span class="muted">–</span>'}</span></div>
      <div class="kv"><span class="muted">Zustand</span><span>${zustand}</span></div>
      <div class="kv"><span class="muted">Ports von außen</span><span>${ports}</span></div>
      <form id="f-pz" autocomplete="off">
        <div class="row">
          <div><label>Schlüssel${z.gesetzt ? " – leer lassen, um ihn zu behalten" : ""}</label>
            <input name="schluessel" type="password" autocomplete="off" spellcheck="false" autocapitalize="none" maxlength="100" class="mono"
              placeholder="${z.gesetzt ? "eingetragen" : "cpz1.…"}"></div>
          <div><label>Meldung an (E-Mail bei Ausfall; leer: Adresse aus dem Zertifikat)</label>
            <input name="meldung_an" type="email" value="${esc(z.meldung_an)}" maxlength="200"></div>
        </div>
        <div class="actions"><button class="primary" type="submit">Speichern</button>
          ${z.gesetzt ? '<button type="button" class="danger" data-act="pz-del">Entfernen</button>' : ""}</div>
        <div class="msg"></div>
      </form>
      ${window.UMGEBUNG ? '<div data-umgebung="PUSH_ZENTRALE_URL,APNS_BUNDLE_ID" style="margin-top:16px;border-top:1px solid #e5e7eb;padding-top:12px"></div>' : ""}</div>`;
    if (window.UMGEBUNG) window.UMGEBUNG.einbauen(zKarte);
  }
  async function zentraleSpeichern(e) {
    if (e.target.id !== "f-pz") return;       // Feld der Adresse: umgebung.js
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]"), m = f.querySelector(".msg");
    const body = { meldung_an: f.meldung_an.value.trim() };
    const sl = f.schluessel.value.trim();
    if (sl) body.schluessel = sl;
    btn.disabled = true;
    if (sl) showMsg(m, true, "Prüfe den Schlüssel …");
    const j = await api("/api/push-zentrale", { method: "PUT", body: JSON.stringify(body) });
    btn.disabled = false;
    if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
    await Promise.all([load(), ladeZentrale()]);
    showMsg(zKarte.querySelector(".msg"), true, "Gespeichert.");
  }
  async function zentraleEntfernen(e) {
    const b = e.target.closest("button[data-act=pz-del]");
    if (!b) return;
    if (!confirm("Schlüssel für den zentralen Push-Dienst entfernen? iPhones ohne eigenen APNs-Schlüssel klingeln dann nur noch bei laufender App.")) return;
    b.disabled = true;
    const j = await api("/api/push-zentrale", { method: "DELETE" });
    if (!j.ok) { b.disabled = false; showMsg(zKarte.querySelector(".msg"), false, j.error || "Fehler"); return; }
    await Promise.all([load(), ladeZentrale()]);
  }

  load();
  ladeZentrale();
  // Status auffrischen, solange niemand im Formular arbeitet
  setInterval(() => {
    const inKarte = (k) => k && k.contains(document.activeElement) && document.activeElement.matches("input, select");
    const busy = inKarte(card) || inKarte(zKarte)
      || [...card.querySelectorAll("input[type=file]")].some(i => i.files.length);
    if (!document.getElementById("phoneapp-card")?.closest(".tab-panel")?.hidden && !busy) { load(); ladeZentrale(); }
  }, 15000);
})();


// In die Zwischenablage. navigator.clipboard gibt es nur mit https, deshalb sonst über ein markiertes Textfeld.
async function kopieren(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* ohne https */ }
  const t = document.createElement("textarea");
  t.value = text;
  t.style.cssText = "position:fixed;opacity:0";
  document.body.appendChild(t);
  t.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { /* nicht erlaubt */ }
  t.remove();
  return ok;
}

// Onboarding: QR-Code mit telrise-Adresse, App-Schlüssel, Rufnummer und Gerätename. Die App scannt ihn
// (Android: Einstellungen → „QR-Code scannen“) und übernimmt alles. Der Code enthält den App-Schlüssel.
function showOnboarding(r) {
  const old = document.getElementById("pa-onboarding");
  if (old) old.remove();
  const box = document.createElement("div");
  box.id = "pa-onboarding";
  box.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;" +
    "justify-content:center;z-index:1000";
  const esc2 = v => String(v).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  box.innerHTML = `<div style="background:var(--bg,#fff);color:inherit;padding:20px;border-radius:10px;max-width:420px;text-align:center">
      <h3 style="margin-top:0">${esc2(r.name)} einrichten</h3>
      <div class="hint">iPhone/iPad: mit der Kamera-App scannen. Android: in der App <b>Einstellungen → QR-Code scannen</b>.
        Mac/Windows: diese Seite auf dem Gerät selbst aufrufen und <b>Auf diesem Gerät öffnen</b> anklicken, oder den Link dorthin kopieren. Die App übernimmt telrise-Adresse, App-Schlüssel, Rufnummer ${esc2(r.number)} und Gerätename.</div>
      <div style="background:#fff;display:inline-block;padding:8px;margin:12px 0">${r.svg ||
        '<div class="muted">QR-Code nicht verfügbar (Paket segno fehlt) – Link unten verwenden.</div>'}</div>
      <div class="hint">Der Code enthält den App-Schlüssel. Nicht weitergeben oder abfotografieren lassen.</div>
      <div class="hint">${r.mail && r.mail.sent ? `Per E-Mail verschickt an ${esc2(r.mail.to.join(", "))}.`
        : `Keine E-Mail: ${esc2((r.mail && r.mail.error) || "unbekannt")}`}</div>
      <div><a style="display:inline-block;color:var(--accent);font-weight:600;margin:0 8px 8px" id="pa-onb-open" href="${esc2(r.link)}">Auf diesem Gerät öffnen</a>
        <button class="small" id="pa-onb-copy">Link kopieren</button>
        <button class="small" id="pa-onb-close">Schließen</button></div></div>`;
  document.body.appendChild(box);
  box.addEventListener("click", e => { if (e.target === box) box.remove(); });
  box.querySelector("#pa-onb-close").onclick = () => box.remove();
  box.querySelector("#pa-onb-copy").onclick = async (e) => {
    e.target.textContent = await kopieren(r.link) ? "Kopiert" : "Geht nicht, bitte den Link daneben öffnen";
  };
}
