// Tab „Sperren“ (nur ohne CME): was fail2ban an SIP- und Web-Ports gesperrt hat und die letzten Fehlversuche.
// Server: dienste.py /api/sperren → Dienste-Agent → kamailio/f2b_stand.py. Helfer aus anlage.js ($, esc, api, badge).
// Grund und Adresse kommen aus Anfragen von draußen: nur über esc().
(() => {
  const karte = document.getElementById("sperren-card");
  if (!karte) return;
  const BEREICH = { "telrise-sip": "Telefonie (SIP)", "telrise-sip-langsam": "Telefonie (SIP)", "telrise": "Web", sip: "Telefonie (SIP)", web: "Web" };
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";
  const offen = () => location.hash === "#sperren";
  let laeuft = false, da = false;

  function zeigen(j) {
    const kopf = `<h2>Gesperrte IP-Adressen</h2>`;
    if (!j.ok) { karte.innerHTML = `${kopf}<div class="body"><div class="msg bad">${esc(j.error || "Fehler beim Laden")}</div></div>`; return; }
    if (!j.an) {
      karte.innerHTML = `${kopf}<div class="body"><p>${badge("bad", "fail2ban läuft nicht")}</p>
        <div class="hint">Es läuft nur mit Zertifikat, also wenn die Anlage aus dem Internet erreichbar ist.</div></div>`;
      return;
    }
    karte.innerHTML = `${kopf}<div class="body">
        <div class="hint">Wer aus dem Internet zu oft falsche Zugangsdaten schickt, wird eine Zeit lang gesperrt, bei Wiederholung länger.
          Adressen aus dem eigenen Netz werden nie gesperrt.</div></div>
      <table><thead><tr><th>Adresse</th><th>Bereich</th><th>Gesperrt seit</th><th>Bis</th></tr></thead><tbody>
        ${j.sperren.map(s => `<tr><td class="mono">${esc(s.ip)}</td><td>${esc(BEREICH[s.jail] || s.jail)}</td>
          <td>${esc(zeit(s.seit))}</td><td>${s.bis ? esc(zeit(s.bis)) : "dauerhaft"}</td></tr>`).join("")
        || `<tr><td class="empty" colspan="4">Zurzeit ist keine Adresse gesperrt.</td></tr>`}</tbody></table>
      ${j.sperren.length ? `<div class="body"><div class="hint">Vorzeitig entsperren, auf dem Server:
        <span class="mono">sudo docker exec telrise-kamailio fail2ban-client unban &lt;Adresse&gt;</span></div></div>` : ""}
      <h2>Letzte Fehlversuche</h2>
      <table><thead><tr><th>Zeit</th><th>Adresse</th><th>Bereich</th><th>Grund</th></tr></thead><tbody>
        ${j.versuche.map(v => `<tr><td>${esc(zeit(v.zeit))}</td><td class="mono">${esc(v.ip)}</td><td>${esc(BEREICH[v.bereich] || v.bereich)}</td>
          <td>${esc(v.grund)}</td></tr>`).join("")
        || `<tr><td class="empty" colspan="4">Keine Fehlversuche seit dem letzten Start.</td></tr>`}</tbody></table>`;
  }

  async function laden() {
    if (laeuft || (da && (!offen() || document.hidden))) return;
    laeuft = true;
    try {
      if (!da) {                 // ohne Dienste-Agent (Testanlage) gibt es die Route nicht: Karte bleibt verborgen
        const r = await fetch("/api/sperren").catch(() => null);
        if (!r || r.status === 404) return;
        da = true; karte.hidden = false;
        if (!offen()) return;
      }
      const j = await api("/api/sperren");
      zeigen(j);
    } finally { laeuft = false; }
  }
  addEventListener("hashchange", laden);
  setInterval(laden, 30000);
  laden();
})();
