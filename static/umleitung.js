// Tab „Rufumleitung und Rechte“ (nur ohne CME): Rufumleitungen und Wahlberechtigung je Anschluss. Server: umleitung.py.
// Helfer aus anlage.js ($, esc, api, badge, showMsg). Lädt erst beim Öffnen.
(() => {
  const karte = document.getElementById("umleitung-card");
  if (!karte) return;
  const offen = () => location.hash === "#umleitung";
  let D = null, edit = "";
  const name = (z) => z === "voicemail" ? "Voicemail" : z === "ki" ? "KI-Assistent" : z === "assistenz" ? "Assistenz" : (D.ziele.find(x => x.nummer === z) || {}).name ? `${z} (${D.ziele.find(x => x.nummer === z).name})` : z;
  const zelle = (z, mehr = "") => z ? `→ ${esc(name(z))}${mehr}` : '<span class="muted">–</span>';
  const feld = (a, art, text) => {
    const w = !a[art] ? "" : ["voicemail", "ki", "assistenz"].includes(a[art]) ? a[art] : "nummer";
    return `<div class="field"><label>${text}</label><select data-um-wahl aria-label="${text}: Ziel">
      ${[["", "aus"], ["voicemail", "Voicemail"], ...(D.ki || w === "ki" ? [["ki", "KI-Assistent"]] : []), ...(D.assistenz.includes(a.nummer) || w === "assistenz" ? [["assistenz", "Assistenz"]] : []), ["nummer", "Nummer …"]].map(([k, v]) => `<option value="${k}" ${k === w ? "selected" : ""}>${v}</option>`).join("")}</select>
      <input name="${art}" list="um-ziele" value="${esc(a[art])}" placeholder="Name suchen oder Nummer" aria-label="${text}: Nummer" style="margin-top:4px" ${w === "nummer" ? "required" : "hidden"}></div>`;
  };

  function form(a) {
    return `<tr><td colspan="6"><form data-um="${esc(a.nummer)}" autocomplete="off"><div class="row">
      ${feld(a, "immer", "Immer")}${feld(a, "besetzt", "Wenn besetzt")}${feld(a, "keine", "Wenn niemand abnimmt")}
      <div class="field"><label>… nach Sekunden</label><input name="sekunden" type="number" min="5" max="120" value="${a.sekunden}"></div>
      <div class="field"><label>Darf wählen</label><select name="recht">${["", "intl", "mobil", "national", "intern"].map(k =>
        `<option value="${k}" ${k === a.recht ? "selected" : ""}>${esc(D.stufen[k])}</option>`).join("")}</select></div></div>
      <div class="hint">„Voicemail“ ist das eigene Postfach. Der KI-Assistent stellt an der Umleitung vorbei
        durch, gleich ans Handy (Telrise-App). „Assistenz“ steht zur Wahl, sobald im Tab Assistenz jemand ausgewählt ist. Nummer: interne Nummer oder Rufnummer.
        ${a.abgehend ? `Nach draußen geht die Umleitung über die Leitung des Anschlusses mit ${esc(a.abgehend)} als Absender.`
          : "Der Anschluss hat keine Rufnummer nach draußen, er kann nur intern umleiten."}</div>
      <div class="actions"><button class="primary small" type="submit">Speichern</button>
        <button class="small" type="button" data-umzu>Abbrechen</button></div><div class="msg"></div></form></td></tr>`;
  }

  function zeigen() {
    karte.innerHTML = `<h2>Rufumleitung und Wahlberechtigung</h2><div class="body">
      <div class="hint">Am Telefon: <b>*21*Ziel</b> immer, <b>*67*Ziel</b> wenn besetzt, <b>*61*Ziel</b> wenn niemand abnimmt; ohne Ziel
        (z. B. <b>*21</b>) schaltet es aus. Benutzer ändern ihre Umleitungen auch auf ihrer Seite. Ruft eine Gruppe oder Warteschlange an,
        klingelt der Anschluss ohne Umleitung. Notrufe (110, 112) gehen immer, auch mit „Nur intern“. Anrufe an Adressen
        (name@domain) erfasst die Wahlberechtigung nicht.</div>
      <datalist id="um-ziele">        ${D.ziele.map(z => `<option value="${esc(z.nummer)}">${esc(z.name)}</option>`).join("")}</datalist></div>
      <table><thead><tr><th>Anschluss</th><th>Immer</th><th>Besetzt</th><th>Niemand nimmt ab</th><th>Darf wählen</th><th></th></tr></thead><tbody>
      ${D.anschluesse.map(a => `<tr><td><span class="mono">${esc(a.nummer)}</span> ${esc(a.name)}</td><td>${zelle(a.immer)}</td><td>${zelle(a.besetzt)}</td>
        <td>${zelle(a.keine, ` <span class="muted">nach ${a.sekunden} s</span>`)}</td><td>${a.recht ? badge("neutral", D.stufen[a.recht]) : "Alles"}</td>
        <td><div class="actions"><button class="small" data-umauf="${esc(a.nummer)}">Bearbeiten</button></div></td></tr>${edit === a.nummer ? form(a) : ""}`).join("")
        || '<tr><td colspan="6"><div class="empty">Noch keine Anschlüsse.</div></td></tr>'}</tbody></table>`;
  }

  async function laden() {
    if (!offen()) return;
    const j = await api("/api/umleitung");
    if (!j.ok) { karte.innerHTML = `<h2>Rufumleitung</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler")}</div></div>`; return; }
    D = j; zeigen();
  }

  karte.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b || !D) return;
    if (b.dataset.umauf) edit = edit === b.dataset.umauf ? "" : b.dataset.umauf;
    else if (b.dataset.umzu !== undefined) edit = "";
    else return;
    zeigen();
  });
  karte.addEventListener("change", (e) => {          // „aus“, „Voicemail“ und „KI-Assistent“ brauchen kein Nummernfeld
    const w = e.target;
    if (w.dataset.umWahl === undefined) return;
    const z = w.parentElement.querySelector("input");
    z.hidden = !(z.required = w.value === "nummer");
    z.value = ["voicemail", "ki", "assistenz"].includes(w.value) ? w.value : "";
    if (z.required) z.focus();
  });
  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, b = f.querySelector("[type=submit]");
    b.disabled = true;
    const j = await api(`/api/umleitung/${f.dataset.um}`, { method: "PUT", body: JSON.stringify(Object.fromEntries(new FormData(f))) });
    b.disabled = false;
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    edit = "";
    await laden();
  });
  addEventListener("hashchange", laden);
  laden();
})();
