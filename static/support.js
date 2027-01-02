// Karte „Support“ ganz unten im Tab Dienste und Updates (Server: support.py): Knopf öffnet den Zugang und zeigt die Support-ID.
(() => {
  const karte = $("#support-card");
  let S = null, meldung = "", arbeitet = false;
  const uhr = (s) => new Date(s * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });

  // „Fernzugang aktiv“ oben auf jedem Tab, solange der Zugang offen ist (auch für den Support selbst)
  const banner = document.createElement("div");
  banner.className = "msg bad";
  banner.setAttribute("role", "status");
  banner.style.cssText = "display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:0 0 12px";
  banner.hidden = true;
  $("main").prepend(banner);
  banner.addEventListener("click", klick);

  function bannerZeigen() {
    banner.hidden = !S || !S.offen;
    banner.style.display = banner.hidden ? "none" : "flex";
    if (banner.hidden) return;
    banner.innerHTML = `<b>Fernzugang aktiv</b><span>${S.wer ? `<span translate="no">${esc(S.wer)}</span>` : "Warten auf den Support"}</span>
      ${S.ki ? "<span>KI-Assistent liest mit</span>" : ""}<span>bis ${esc(uhr(S.bis))}</span><button type="button" class="small" data-s="zu" ${arbeitet ? "disabled" : ""}>Zugang beenden</button>`;
  }

  function render() {
    bannerZeigen();
    karte.hidden = !S || !S.moeglich && !S.offen;
    if (karte.hidden) return;
    const dis = arbeitet ? "disabled" : "";
    karte.innerHTML = `<h2>Support</h2><div class="body">
      ${meldung ? `<div class="msg bad">${esc(meldung)}</div>` : ""}
      ${!S.offen ? `<div class="hint">Öffnet dem Telrise-Support einen Zugang zu dieser Weboberfläche. Er kann dann alles sehen und ändern wie ein Administrator, auch Zugangsdaten, Voicemails und Aufnahmen. Lässt er einen KI-Assistenten mitlesen, steht das oben im Hinweis „Fernzugang aktiv“. Ohne den Knopf kommt niemand herein.</div>
        <button type="button" class="primary nur-admin" data-s="auf" ${dis}>${arbeitet ? "Verbindet …" : "Support"}</button>
        <div class="hint nur-verwalter">Den Zugang öffnen nur Administratoren.</div>`
      : `<div class="hint">Diese Support-ID dem Support nennen:</div>
        <p class="mono" style="font-size:2.4rem;font-weight:600;letter-spacing:.12em;margin:8px 0">${esc(S.code.slice(0, 3))} ${esc(S.code.slice(3))}</p>
        <p>${S.verbunden ? badge("warn", "Support ist verbunden") : S.tunnel ? badge("ok", "Tunnel steht") : S.fehler ? badge("bad", "Tunnel nicht aufgebaut") : badge("", "Tunnel wird aufgebaut")}
          ${S.wer ? `<span>${esc(S.wer)}</span>` : ""}</p>
        ${S.fehler ? `<div class="msg bad"><span class="mono">${esc(S.fehler)}</span></div>` : ""}
        ${!S.tunnel && !S.fehler && Date.now() / 1000 - S.seit > 30 ? `<div class="msg bad">Der Tunnel kommt nicht zustande. Die Firewall muss UDP nach außen zu <span class="mono">${esc(S.endpunkt)}</span> erlauben.</div>` : ""}
        <div class="hint">${S.wer ? "Der Zugang endet spätestens um" : "Meldet sich der Support nicht, endet der Zugang um"} ${esc(uhr(S.bis))}. Was der Support ändert, steht im Protokoll des Dienstes web.</div>
        <button type="button" data-s="zu" ${dis}>Zugang beenden</button>`}</div>`;
  }

  async function laden() {
    const j = await api("/api/dienste/support");
    if (j.ok) { S = j.support; render(); }
  }

  karte.addEventListener("click", klick);
  async function klick(e) {
    const b = e.target.closest("[data-s]");
    if (!b || arbeitet) return;
    arbeitet = true; meldung = ""; render();
    const j = await api("/api/dienste/support", { method: b.dataset.s === "auf" ? "POST" : "DELETE", body: "{}" });
    arbeitet = false;
    if (j.ok) S = j.support; else meldung = j.error || "Fehler";
    render();
  }

  laden();
  let takt = 0;
  setInterval(() => { if (S && !arbeitet && !document.hidden && (S.offen && !$("#tab-dienste").hidden || ++takt % 10 === 0)) laden(); }, 3000);
})();
