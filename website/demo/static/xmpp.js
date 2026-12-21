// Tab „XMPP“ (Betrieb ohne CME, static/anlage.html): Chat der Apps mit fremden XMPP-Adressen über den Proxy.
// Schalter, Domains, DNS-Einträge und Port. Server: xmpp.py. Lädt erst beim Öffnen des Tabs. Helfer aus anlage.js
// (api, esc, badge, showMsg).
(() => {
  const karte = document.getElementById("xmpp-card");
  if (!karte) return;
  const offen = () => location.hash === "#xmpp";
  let D = null, DNS = null, laeuft = false;

  async function laden() {
    if (!offen() || laeuft) return;
    laeuft = true;
    try {
      const j = await api("/api/xmpp");
      if (!j.ok) { karte.innerHTML = `<h2>XMPP</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler beim Laden")}</div></div>`; return; }
      D = j;
      zeigen();
    } finally { laeuft = false; }
  }

  const zustand = () => !D.an ? badge("neutral", "aus")
    : !D.rand ? badge("bad", "kein Proxy")
    : !D.chat ? badge("warn", "Modul Chat ist aus")
    : !D.aktiv ? badge("warn", "nicht aktiv")
    : D.verbunden ? badge("ok", "Proxy verbunden") : badge("warn", "Proxy holt noch nichts ab");

  function dnsStand(d) {
    const x = (DNS || []).find(y => y.name === d.name);
    if (!x) return "";
    return x.ok ? badge("ok", "Eintrag stimmt")
      : badge("bad", x.fehler ? "nicht prüfbar" : x.gefunden.length ? `zeigt auf ${x.gefunden.join(", ")}` : "Eintrag fehlt");
  }

  function zeigen() {
    const kopf = `<h2>XMPP</h2><div class="body">
      <div class="hint">Benutzer schreiben im Chat der Apps auch mit fremden XMPP-Adressen (<span class="mono">name@domain</span>). Nachrichten
        laufen über den Proxy. Die Adresse eines Benutzers ist dieselbe wie für Anrufe (Tab Benutzer). Welche fremden Domains
        erlaubt sind, steht im Tab Einstellungen unter „Adressen nach draußen“.</div>`;
    if (!D.rand && !D.an) {
      karte.innerHTML = `${kopf}<div class="msg">Dafür braucht die Anlage einen gekoppelten Proxy (Tab „Proxy“).</div></div>`;
      return;
    }
    karte.innerHTML = `${kopf}
      <form autocomplete="off">
        <div>${zustand()}</div>
        <label class="check"><input type="checkbox" name="an" ${D.an ? "checked" : ""}> Nachrichten mit fremden XMPP-Adressen</label>
        <h3>Domains</h3>
        ${D.domains.length ? D.domains.map(d => `<label class="check"><input type="checkbox" name="domain" value="${esc(d.name)}" ${d.aktiv || (!D.an && D.domains.length === 1) ? "checked" : ""}>
          <span class="mono">${esc(d.name)}</span></label>`).join("") : '<div class="muted">Noch keine SIP-Domain eingerichtet (Tab Einstellungen).</div>'}
        <div class="hint">Nur Domains auswählen, für die es noch keinen anderen XMPP-Server gibt. ${D.adressen
          ? `${D.adressen} ${D.adressen === 1 ? "Adresse ist" : "Adressen sind"} Anschlüssen zugeordnet.` : "Noch keine Adresse ist einem Anschluss zugeordnet (Tab Benutzer)."}</div>
        <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div>
      </form>
      <div class="xmpp-dns"></div>
      <h3>Grenzen</h3><div class="hint">Nur Textnachrichten, keine Dateien und Gruppen. Ende-zu-Ende verschlüsselte Nachrichten (OMEMO) lehnt die
        Anlage mit einem Hinweis an den Absender ab. Höchstens 20 Nachrichten je Minute und fremder Adresse.</div></div>`;
    dnsZeigen();
  }

  // nur die oben ausgewählten Domains (auch vor dem Speichern)
  function gewaehlt() {
    const f = karte.querySelector("form");
    if (!f) return [];
    const n = new Set([...f.querySelectorAll("input[name=domain]:checked")].map(x => x.value));
    return D.domains.filter(d => n.has(d.name));
  }

  function dnsZeigen() {
    const z = karte.querySelector(".xmpp-dns");
    if (!z) return;
    const doms = gewaehlt();
    if (!doms.length) { z.innerHTML = '<h3>DNS und Port</h3><div class="muted">Oben eine Domain auswählen.</div>'; return; }
    z.innerHTML = `<h3>DNS und Port</h3>
      <table><thead><tr><th>Name</th><th>Typ</th><th>Wert</th><th></th></tr></thead><tbody>
        ${doms.map(d => `<tr><td class="mono">${esc(d.dns)}</td><td>SRV</td><td class="mono">${esc(d.srv || "erst mit Namen des SIP-Gateways")}</td><td>${dnsStand(d)}</td></tr>`).join("")}
      </tbody></table>
      <div class="hint">Wert = Priorität, Gewicht, Port, Ziel. Das Ziel muss auf den Proxy zeigen. Dort muss
        <b>TCP ${D.port}</b> aus dem Internet erreichbar sein (Firewall des Anbieters).</div>
      <div class="actions"><button type="button" data-xmpp="dns">DNS prüfen</button></div>
      ${doms.some(d => !d.zertifikat) ? `<h3>Zertifikat</h3><div class="hint">Im Zertifikat fehlt: ${doms.filter(d => !d.zertifikat)
        .map(d => `<span class="mono">${esc(d.name)}</span>`).join(", ")}. Viele Server nehmen die Verbindung trotzdem an (Rückfrage über DNS),
        streng prüfende lehnen sie ab. Abhilfe: im Tab Einstellungen beim Zertifikat die Domain als weiteren Namen eintragen (Methode DNS).</div>` : ""}`;
  }

  karte.addEventListener("change", (e) => { if (e.target.name === "domain") dnsZeigen(); });

  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]");
    const b = { an: f.elements.an.checked, domains: [...f.querySelectorAll("input[name=domain]:checked")].map(x => x.value) };
    btn.disabled = true;
    const j = await api("/api/xmpp", { method: "PUT", body: JSON.stringify(b) });
    btn.disabled = false;
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    D = j;
    zeigen();
    showMsg(karte.querySelector("form .msg"), true, "Gespeichert. Der Proxy übernimmt es innerhalb von etwa einer Minute.");
  });

  karte.addEventListener("click", async (e) => {
    const k = e.target.closest("button[data-xmpp=dns]");
    if (!k) return;
    k.disabled = true; k.textContent = "Prüfe …";
    const j = await api("/api/xmpp/dns", { method: "POST", body: JSON.stringify({ domains: gewaehlt().map(d => d.name) }) });
    DNS = j.ok ? j.domains : null;
    dnsZeigen();
  });

  addEventListener("hashchange", laden);
  addEventListener("load", laden);
  setInterval(() => { if (!document.hidden && !karte.querySelector("input:focus") && !geaendert()) laden(); }, 30000);
  // nicht auffrischen, solange im Formular etwas anders steht als gespeichert
  function geaendert() {
    const f = karte.querySelector("form");
    return !!f && [...f.querySelectorAll("input")].some(i => i.checked !== i.defaultChecked);
  }
})();
