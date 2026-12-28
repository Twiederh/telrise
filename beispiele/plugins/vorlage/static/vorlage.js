// Tab des Plugins „Vorlage“. Die Karte heißt immer plugin-<id>-card, der Tab #plugin-<id>.
// Vorhandene Helfer: esc(text), api(pfad, {method, body}), badge(klasse, text), showMsg(element, ok, text).
(() => {
  const karte = document.getElementById("plugin-vorlage-card"), url = "/api/plugin/vorlage/";
  if (!karte) return;

  async function laden() {
    if (location.hash !== "#plugin-vorlage") return;
    const r = await api(url);
    if (!r.ok) { karte.innerHTML = `<h2>Vorlage</h2><div class="body"><div class="msg bad">${esc(r.error || "Fehler beim Laden")}</div></div>`; return; }
    karte.innerHTML = `<h2>Vorlage</h2><form class="body"><div class="hint">Anrufe dieser Anschlüsse seit dem Einschalten.</div>
      ${r.anschluesse.map(a => `<label class="check"><input type="checkbox" value="${esc(a.nummer)}" ${r.gewaehlt.includes(a.nummer) ? "checked" : ""}>
        ${esc(a.nummer)} ${esc(a.name)} ${badge("neutral", String(r.zaehler[a.nummer] || 0))}</label>`).join("")}
      <div class="actions"><button class="primary" type="submit">Speichern</button></div><div class="msg"></div></form>`;
  }
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const anschluesse = [...karte.querySelectorAll("input:checked")].map(x => x.value);
    const r = await api(url, { method: "PUT", body: JSON.stringify({ anschluesse }) });
    showMsg(karte.querySelector(".msg"), r.ok, r.ok ? "Gespeichert." : r.error || "Fehler");
  });
  addEventListener("hashchange", laden);
  laden();
})();
