// Karte „Chat“ (Aufbewahrung der Nachrichten), Server: chat_web.py.
// window.chatKarte(container, mitModul) zeichnet sie in den Container (Tab Anlage ohne CME, Tab Softphone mit CME).
// mitModul: Hinweis „Modul ausgeschaltet“ zeigen (nur ohne CME gibt es Module).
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

  window.chatKarte = async function (el, mitModul) {
    if (!el) return;
    const j = await aufruf("/api/chat");
    if (!j.ok) { el.innerHTML = `<h3>Chat</h3><div class="msg bad">${h(j.error || "Fehler")}</div>`; return; }
    const zeichnen = (j) => {
      el.innerHTML = `<h3>Chat</h3>
        <div class="hint">Kurze Nachrichten zwischen internen Anschlüssen in den Apps.</div>
        ${mitModul && !j.modul_an ? `<div class="msg bad">Modul ausgeschaltet – Tab Module</div>` : ""}
        <div class="row"><div><label>Nachrichten aufbewahren (Tage)</label>
          <input class="chat-tage" type="number" min="1" max="3650" step="1" value="${h(j.tage)}"></div></div>
        <div class="hint">Ältere Nachrichten werden gelöscht.</div>
        <div class="actions"><button type="button" class="primary chat-speichern">Speichern</button></div>
        <div class="msg chat-msg"></div>`;
      const meld = (ok, t) => { const m = el.querySelector(".chat-msg"); m.className = "msg chat-msg " + (ok ? "ok" : "bad"); m.textContent = t; };
      el.querySelector(".chat-speichern").onclick = async (e) => {
        const b = e.currentTarget; b.disabled = true;
        const roh = el.querySelector(".chat-tage").value.trim();
        const tage = /^-?\d+$/.test(roh) ? parseInt(roh, 10) : roh;
        const r = await aufruf("/api/chat", { method: "PUT", body: JSON.stringify({ tage }) });
        b.disabled = false;
        if (!r.ok) { meld(false, r.error || "Fehler"); return; }
        zeichnen(r);
        meld(true, "Gespeichert.");
      };
    };
    zeichnen(j);
  };
})();
