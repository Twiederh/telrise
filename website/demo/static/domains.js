// Karte „Adressen nach draußen“ (Verkehr mit fremden Domains), Server: domains.py.
// window.domainKarte(container) zeichnet sie in den Container (Tab Einstellungen ohne CME, Tab Softphone mit CME).
(() => {
  const h = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function aufruf(pfad, opt = {}) {
    if (typeof window.api === "function") return window.api(pfad, opt);
    try {
      const r = await fetch(pfad, { headers: { "Content-Type": "application/json" }, ...opt });
      const j = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
      if (!r.ok && j.ok === undefined) j.ok = false;
      return j;
    } catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  }
  const MODI = [["alle", "alle Domains erlauben"], ["nur", "nur diese Domains erlauben"], ["ausser", "alle außer diesen Domains"]];

  window.domainKarte = async function (el) {
    if (!el) return;
    const j = await aufruf("/api/domains");
    if (!j.ok) { el.innerHTML = `<h3>Adressen nach draußen</h3><div class="msg bad">${h(j.error || "Fehler")}</div>`; return; }
    const zeichnen = (j) => {
      const leer = j.modus === "nur" && !j.liste.length;
      el.innerHTML = `<h3>Adressen nach draußen</h3>
        <div class="hint">Verkehr mit fremden Domains, Anrufe von und an Adressen. Eigene Domains (${j.eigene.map(d => `<span class="mono">${h(d)}</span>`).join(", ") || "keine"}) sind immer erlaubt.
          Eine Richtlinie, keine Sicherheitsgrenze: Der Absender von Anrufen aus dem Internet lässt sich fälschen.</div>
        ${j.aktiv ? "" : `<div class="hint">Wirkt erst mit Zugang von außen (Zertifikat).</div>`}
        <div class="dom-modi">${MODI.map(([k, t]) => `<label class="check"><input type="radio" name="dom-modus" value="${k}" ${j.modus === k ? "checked" : ""}> ${t}${k === "alle" ? " (Standard)" : ""}</label>`).join("")}</div>
        <div><label>Domains (<span class="mono">example.com</span> oder <span class="mono">*.example.com</span> für alle Unterdomains, getrennt durch Komma oder Zeilenumbruch)</label>
          <textarea class="dom-liste mono" rows="3" style="width:100%" placeholder="webex.com, *.example.org">${h(j.liste.join(", "))}</textarea></div>
        ${leer ? `<div class="msg bad">Damit ist jeder Verkehr mit fremden Domains gesperrt.</div>` : ""}
        <div class="actions"><button type="button" class="primary dom-speichern">Speichern</button></div>
        <div class="msg dom-msg"></div>
        <div class="row"><div><label>Prüfen (gegen die gespeicherte Regel)</label>
          <input class="dom-adresse mono" placeholder="name@domain"></div>
          <div><label>&nbsp;</label><button type="button" class="dom-pruefen">Prüfen</button></div></div>
        <div class="msg dom-ergebnis"></div>`;
      const meld = (sel, ok, t) => { const m = el.querySelector(sel); m.className = "msg " + sel.slice(1) + " " + (ok ? "ok" : "bad"); m.textContent = t; };
      const warnen = () => {
        const nur = el.querySelector("input[name=dom-modus][value=nur]").checked;
        const leerNeu = nur && !el.querySelector(".dom-liste").value.trim();
        el.querySelector(".dom-msg").className = "msg dom-msg " + (leerNeu ? "bad" : "");
        el.querySelector(".dom-msg").textContent = leerNeu ? "Damit ist jeder Verkehr mit fremden Domains gesperrt." : "";
      };
      el.querySelectorAll("input[name=dom-modus]").forEach(r => r.addEventListener("change", warnen));
      el.querySelector(".dom-liste").addEventListener("input", warnen);
      el.querySelector(".dom-speichern").onclick = async (e) => {
        const b = e.currentTarget; b.disabled = true;
        const modus = el.querySelector("input[name=dom-modus]:checked").value;
        const r = await aufruf("/api/domains", { method: "PUT", body: JSON.stringify({ modus, liste: el.querySelector(".dom-liste").value }) });
        b.disabled = false;
        if (!r.ok) { meld(".dom-msg", false, r.error || "Fehler"); return; }
        zeichnen(r);
        meld(".dom-msg", true, "Gespeichert. Kamailio übernimmt die Regel in spätestens 20 s.");
      };
      el.querySelector(".dom-pruefen").onclick = async () => {
        const r = await aufruf("/api/domains/pruefen", { method: "POST", body: JSON.stringify({ adresse: el.querySelector(".dom-adresse").value }) });
        if (!r.ok) { meld(".dom-ergebnis", false, r.error || "Fehler"); return; }
        meld(".dom-ergebnis", r.erlaubt, r.erlaubt ? "erlaubt" + (r.grund ? ` (${r.grund})` : "") : `gesperrt: ${r.grund}`);
      };
    };
    zeichnen(j);
  };
})();
