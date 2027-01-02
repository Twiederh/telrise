// Tab „Cisco-Telefone“: Karte „VPN für Telefone“ – Cisco 88xx im Homeoffice über ihren eingebauten VPN-Client. Server: cisco_vpn.py.
(() => {
  const karte = document.getElementById("cisco-vpn-card");
  if (!karte) return;
  let V = null, Z = null;

  const zugang = () => `<div class="msg ok"><b>${esc(Z.name)}</b><div>Benutzername: <span class="mono">${esc(Z.benutzer)}</span></div><div>Kennwort: <span class="mono">${esc(Z.kennwort.replace(/(.{4})(?=.)/g, "$1 "))}</span> (ohne Leerzeichen eingeben)</div><div>TFTP-Server: <span class="mono">${esc(V.server)}</span></div></div>`;

  function malen() {
    if (!V || V.ok === false) {
      karte.innerHTML = `<h2>VPN für Telefone</h2><div class="body">${V ? `<span class="bad-text">${esc(V.error || "Fehler beim Laden")}</span>` : "Lädt …"}</div>`;
      return;
    }
    const stand = !V.modul_an ? "" : V.laeuft ? badge("ok", "Gateway läuft") : badge("bad", V.fehler || "Gateway läuft nicht");
    karte.innerHTML = `<h2>VPN für Telefone ${stand}</h2>
      <div class="body"><div class="hint">Cisco-Telefone der Reihe 8800 verbinden sich von zu Hause mit ihrem eingebauten VPN-Client. Dort brauchen sie nur Internet.
        Im Büro bleibt das VPN aus. Andere Telefone können das nicht, für sie gibt es den Standort-Proxy.</div>
      ${V.modul_an ? "" : `<div class="msg bad">Das Modul „VPN für Cisco-Telefone“ ist ausgeschaltet. Bitte im Tab Module einschalten.</div>`}
      <form id="f-vpn"><div class="row">
        <div><label>Adresse aus dem Internet</label><input name="adresse" required maxlength="200" value="${esc(V.adresse || V.vorschlag)}"></div>
        <div><label>Port (TCP)</label><input name="port" type="number" min="1024" max="39999" required value="${esc(V.port)}"></div></div>
        ${V.proxys.length ? `<div class="hint">Über den Proxy: Der Name darf auf den Proxy zeigen, er reicht das VPN durch den Tunnel an den aktiven Server weiter. In seiner Firewall müssen dieser TCP-Port und UDP 443 (Sprache) offen sein, bei mehreren Proxys an jedem. Eine Portweiterleitung zu diesem Server ist dann nicht nötig.</div>`
          : `<div class="hint">Am Router diesen TCP-Port und UDP 443 (Sprache) auf diesen Server weiterleiten.</div>`}
        <div class="hint">Ändern sich Adresse oder Port, müssen die Telefone einmal im eigenen Netz neu starten.</div>
        <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div></form></div>
      ${V.adresse ? `<table><thead><tr><th>Telefon</th><th>Typ</th><th>Nummer</th><th>VPN</th><th></th></tr></thead><tbody>
      ${V.telefone.map(t => `<tr><td class="mono">${esc(t.name)}</td><td>Cisco ${esc(t.typ)}</td><td class="mono">${esc(t.nummer)}</td>
        <td>${!t.an ? '<span class="muted">aus</span>' : t.ip ? `${badge("ok", "verbunden")} <span class="mono">${esc(t.ip)}</span>` : '<span class="muted">nicht verbunden</span>'}</td>
        <td><div class="actions">${t.an ? `<button class="small" data-vpn-zugang="${esc(t.name)}">Zugang anzeigen</button>` : ""}
          <button class="small" data-vpn="${esc(t.name)}" data-an="${t.an ? "" : "1"}">${t.an ? "Ausschalten" : "Einschalten"}</button></div></td></tr>`).join("")
        || `<tr><td colspan="5" class="empty">Noch kein Telefon der Reihe 8800.</td></tr>`}</tbody></table>
      <div class="body">${Z ? zugang() : ""}<div class="hint"><b>So kommt ein Telefon ins Homeoffice</b>
        <ol><li>Telefon im eigenen Netz anschließen und hier das VPN einschalten. Es startet neu und lädt die Einstellungen.</li>
        <li>Am Telefon in den Administratoreinstellungen unter IPv4 den alternativen TFTP-Server einschalten und die Adresse dieses Servers eintragen.</li>
        <li>Zu Hause anschließen, am Telefon das VPN öffnen und Benutzername und Kennwort eingeben. Das Telefon merkt sie sich.</li></ol></div></div>` : ""}`;
  }

  async function laden() {
    const r = await api("/api/cisco/vpn");
    if (V && V.ok !== false && (r.ok === false || karte.contains(document.activeElement) && document.activeElement.matches("input"))) return;   // nicht beim Tippen
    V = r; malen();
  }

  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button"), msg = f.querySelector(".msg");
    btn.disabled = true;
    const r = await api("/api/cisco/vpn", { method: "PUT", body: JSON.stringify({ adresse: f.adresse.value, port: +f.port.value }) });
    btn.disabled = false;
    if (!r.ok) { msg.className = "msg bad"; msg.textContent = r.error || "Fehler"; return; }
    V = r; malen();
  });

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button"), d = b && b.dataset;
    if (!b || !(d.vpn || d.vpnZugang)) return;
    const name = d.vpn || d.vpnZugang, url = `/api/cisco/vpn/${encodeURIComponent(name)}`;
    if (d.vpn && !confirm(d.an ? `VPN für ${name} einschalten? Das Telefon startet neu.`
      : `VPN für ${name} ausschalten? Das Telefon startet neu und ist von außen nicht mehr erreichbar.`)) return;
    b.disabled = true;
    if (d.vpn) {
      const r = await api(url, { method: "PUT", body: JSON.stringify({ an: !!d.an }) });
      if (!r.ok) { b.disabled = false; alert(r.error || "Fehler"); return; }
      V = r; Z = null;
    }
    if (d.vpnZugang || d.an) {
      const r = await api(`${url}/zugang`, { method: "POST", body: "{}" });
      if (!r.ok) { b.disabled = false; alert(r.error || "Fehler"); return; }
      Z = r;
    }
    malen();
  });

  const oeffnen = () => { if (location.hash === "#cisco") { if (!V) malen(); laden(); } };
  addEventListener("hashchange", oeffnen);
  setInterval(() => { if (location.hash === "#cisco" && !document.hidden && V && V.adresse) laden(); }, 15000);
  oeffnen();
})();
