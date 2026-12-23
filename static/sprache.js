// Karte „Sprache der Mails und Telefone“ (Server: sprachen.py). window.spracheKarte(container) zeichnet sie
// (Tab Einstellungen ohne CME, Tab Softphone mit CME). Die Sprache der Oberfläche wählt jeder selbst in der Kopfzeile.
(() => {
  const h = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function aufruf(opt = {}) {
    if (typeof window.api === "function") return window.api("/api/sprache", opt);
    try {
      const r = await fetch("/api/sprache", { headers: { "Content-Type": "application/json", "X-Telrise-Request": "1" }, ...opt });
      return await r.json();
    } catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  }
  window.spracheKarte = async function (el) {
    if (!el) return;
    const j = await aufruf();
    if (!j.ok) { el.innerHTML = `<h2>Sprache der Mails und Telefone</h2><div class="body"><div class="msg bad">${h(j.error || "Fehler")}</div></div>`; return; }
    el.innerHTML = `<h2>Sprache der Mails und Telefone</h2><div class="body">
      <div class="hint">Gilt für die E-Mails der Anlage und die Protokolle von Besprechungen. Cisco-Telefone zeigen ihre Seiten in der eigenen
        Menüsprache. Die Sprache dieser Oberfläche steht oben in der Kopfzeile.</div>
      <div class="row"><div><label>Sprache</label><select translate="no">${Object.entries(j.auswahl).map(([k, n]) =>
        `<option value="${h(k)}" ${k === j.anlage ? "selected" : ""}>${h(n)}</option>`).join("")}</select></div></div>
      <div class="actions"><button type="button" class="primary">Speichern</button></div><div class="msg"></div></div>`;
    el.querySelector("button").onclick = async (e) => {
      const b = e.currentTarget, m = el.querySelector(".msg"); b.disabled = true;
      const r = await aufruf({ method: "PUT", body: JSON.stringify({ anlage: el.querySelector("select").value }) });
      b.disabled = false; m.className = "msg " + (r.ok ? "ok" : "bad"); m.textContent = r.ok ? "Gespeichert." : r.error || "Fehler";
    };
  };
})();
