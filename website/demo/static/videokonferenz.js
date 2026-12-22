// Tab „Videokonferenz“ (nur ohne CME): Räume (Nummer, Name, Adresse), laufende Konferenzen mit Teilnehmern, „nach vorn“, Auflegen,
// Abschriften. Server: videokonferenz.py (/api/videokonferenz…), der Rest kommt von der Brücke (Dienst konferenz).
// Namen der Teilnehmer und Abschriften stammen von Anrufern: nur über esc().
(() => {
  const karte = document.getElementById("videokonferenz-card");
  if (!karte) return;
  const offen = () => location.hash === "#videokonferenz";
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";
  const dauer = (t) => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  let V = null, liste = [], aenderung = false, abschriften = null, laeuft = false;

  // Ohne Auswahl die erste weitere SIP-Domain (die Hauptdomain wie bei den Benutzern), sonst SIP_PUBLIC_DOMAIN
  const standardDomain = () => (V.domains || [])[1] || (V.domains || [])[0] || "";

  function raumZeile(r, i) {
    return `<tr data-vk="${i}"><td><input name="nr" inputmode="numeric" maxlength="5" value="${esc(r.number)}" style="width:6em"></td>
      <td><input name="name" maxlength="60" value="${esc(r.name)}" placeholder="Besprechung"></td>
      <td><input name="adresse" maxlength="64" value="${esc(r.adresse || "")}" placeholder="besprechung" style="width:10em">
        ${V.domains && V.domains.length ? `@<select name="domain">${V.domains.map(d =>
          `<option value="${esc(d)}" ${d === (r.domain || standardDomain()) ? "selected" : ""}>${esc(d)}</option>`).join("")}</select>` : ""}</td>
      <td><input type="checkbox" name="warteraum" title="Anrufer von draußen erst hereinlassen" ${r.warteraum === false ? "" : "checked"}></td>
      <td><button type="button" class="small danger" data-vk-weg="${i}">Entfernen</button></td></tr>`;
  }

  function konferenz(k) {
    const name = (liste.find(r => r.number === k.nummer) || {}).name || "";
    return `<h3>${esc(k.nummer)} ${esc(name)} <span class="hint">seit ${esc(dauer(k.seit))}</span></h3>
      <table><thead><tr><th>Name</th><th>Nummer</th><th>Bild</th><th>Ton</th><th></th></tr></thead><tbody>
      ${k.teilnehmer.map(t => `<tr><td>${t.spricht ? "🔊 " : ""}${esc(t.name)} ${k.vorne === t.id ? badge("ok", "vorn") : ""} ${t.wartet ? badge("warn", "wartet auf Einlass") : t.intern === false ? badge("neutral", "extern") : ""}</td>
        <td class="mono">${esc(t.nummer)}</td>
        <td>${t.video ? (t.bild ? badge("ok", "Bild") : badge("neutral", "wartet")) : badge("neutral", "nur Ton")}</td>
        <td>${esc(t.codec)}</td>
        <td style="white-space:nowrap">${t.wartet ? `<button type="button" class="small primary" data-vk-herein="${esc(k.nummer)}" data-t="${esc(t.id)}">Hereinlassen</button>` : k.vorne === t.id
          ? `<button type="button" class="small" data-vk-vorne="${esc(k.nummer)}" data-t="">Alle gleich</button>`
          : `<button type="button" class="small" data-vk-vorne="${esc(k.nummer)}" data-t="${esc(t.id)}">Nach vorn</button>`}
          <button type="button" class="small danger" data-vk-auflegen="${esc(k.nummer)}" data-t="${esc(t.id)}">Auflegen</button></td></tr>`).join("")}
      </tbody></table>
      <p><input data-vk-nr="${esc(k.nummer)}" inputmode="tel" maxlength="24" placeholder="0171 1234567" style="width:12em">
        über <select data-vk-absender="${esc(k.nummer)}">${(V.absender || []).map(a => `<option value="${esc(a.nummer)}">${esc(a.nummer)} ${esc(a.name)}</option>`).join("")}</select>
        <button type="button" class="small" data-vk-anrufen="${esc(k.nummer)}" ${(V.absender || []).length ? "" : "disabled"}>Teilnehmer anrufen</button> <span class="hint">nur Ton</span></p>
      ${k.abschrift && k.abschrift.length ? `<details><summary>Abschrift (letzte Sätze)</summary><pre class="mono" style="white-space:pre-wrap">${
        esc(k.abschrift.map(z => typeof z === "string" ? z : `${z.name || ""}: ${z.text || ""}`).join("\n"))}</pre></details>` : ""}`;
  }

  function zeigen() {
    const b = V.bruecke;
    const zustand = b ? `${badge("ok", "läuft")} Kodierer ${esc(b.kodierer)}, ${esc(b.kerne)} Kerne, höchstens ${esc(b.max_kacheln)} Bilder,
        ${esc(b.max_teilnehmer)} Teilnehmer je Raum, Abschrift ${b.abschrift ? "an" : "aus (Modul Abschrift)"}`
      : `${badge("bad", "nicht erreichbar")} ${esc(V.fehler)}`;
    karte.innerHTML = `<h2>Videokonferenz</h2><div class="body">
        <div class="hint">Wer die Nummer eines Raums wählt, ist in der Konferenz. Alle sehen ein gemeinsames Bild; einer kann nach vorn
          (z. B. zum Bildschirm teilen, am Telefon <span class="mono">*1</span>, zurück <span class="mono">*0</span>).
          Anrufer von draußen warten, bis sie jemand hereinlässt: hier oder am Telefon mit <span class="mono">*2</span> (alle Wartenden).
          Apps und Tischtelefone kommen mit Bild, über die Adresse eines Raums auch Anrufer von draußen (z. B. Webex);
          über eine Rufnummer nur mit Ton. ${V.domains && V.domains.length ? "" : "<b>Ohne SIP-Domain (Zertifikat) gibt es keine Adressen.</b>"} ${V.mit_bild ? "" : "<b>KONFERENZ_SIP fehlt: alle nur mit Ton.</b>"}</div>
        <p>Brücke: ${zustand}</p></div>
      <h2>Räume</h2>
      <table><thead><tr><th>Nummer</th><th>Name</th><th>Adresse</th><th>Warteraum</th><th></th></tr></thead><tbody>
        ${liste.map(raumZeile).join("") || `<tr><td class="empty" colspan="5">Noch kein Raum.</td></tr>`}</tbody></table>
      <div class="body"><button type="button" class="small" data-vk-neu>+ Raum</button>
        <button type="button" data-vk-speichern ${aenderung ? "" : "disabled"}>Speichern</button>
        <div class="msg" id="vk-msg"></div></div>
      <h2>Laufende Konferenzen</h2><div class="body">
        ${b && b.raeume.length ? b.raeume.map(konferenz).join("") : `<div class="hint">Zurzeit keine.</div>`}</div>
      <h2>Abschriften</h2>
      <table><thead><tr><th>Raum</th><th>Beginn</th><th>Größe</th><th></th></tr></thead><tbody>
        ${(abschriften || []).map(a => `<tr><td>${esc(a.raum)}</td><td>${esc(zeit(a.zeit))}</td><td>${esc(Math.ceil(a.groesse / 1024))} KB</td>
          <td><a class="small" href="/api/videokonferenz/abschriften/${encodeURIComponent(a.datei)}" target="_blank">Ansehen</a>
          <button type="button" class="small danger" data-vk-loeschen="${esc(a.datei)}">Löschen</button></td></tr>`).join("")
        || `<tr><td class="empty" colspan="4">${abschriften ? "Keine Abschriften." : "–"}</td></tr>`}</tbody></table>`;
  }

  function einlesen() {
    karte.querySelectorAll("tr[data-vk]").forEach(tr => {
      const i = +tr.dataset.vk;
      liste[i] = { number: tr.querySelector("[name=nr]").value.trim(), name: tr.querySelector("[name=name]").value.trim(),
        adresse: tr.querySelector("[name=adresse]").value.trim().toLowerCase(),
        domain: (tr.querySelector("[name=domain]") || {}).value || "", warteraum: tr.querySelector("[name=warteraum]").checked };
    });
  }

  async function laden(alles) {
    if (laeuft || !offen() || document.hidden) return;
    laeuft = true;
    try {
      const j = await api("/api/videokonferenz");
      if (!j.ok) { karte.innerHTML = `<h2>Videokonferenz</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler")}</div></div>`; return; }
      V = j;
      if (alles || !aenderung) { liste = j.raeume.map(r => ({ ...r })); aenderung = false; }
      if (alles || abschriften === null) {
        const a = await api("/api/videokonferenz/abschriften");
        abschriften = a.ok ? a.dateien : [];
      }
      if (!karte.contains(document.activeElement) || !document.activeElement.matches("input, select")) zeigen();
    } finally { laeuft = false; }
  }

  karte.addEventListener("input", () => {
    if (!aenderung) { aenderung = true; const k = karte.querySelector("[data-vk-speichern]"); if (k) k.disabled = false; }
  });
  karte.addEventListener("click", async (e) => {
    const el = e.target.closest("button");
    if (!el) return;
    if (el.hasAttribute("data-vk-neu")) { einlesen(); liste.push({ number: "", name: "", adresse: "" }); aenderung = true; zeigen(); return; }
    if (el.dataset.vkWeg !== undefined) { einlesen(); liste.splice(+el.dataset.vkWeg, 1); aenderung = true; zeigen(); return; }
    if (el.hasAttribute("data-vk-speichern")) {
      einlesen();
      const j = await api("/api/videokonferenz", { method: "PUT", body: JSON.stringify({ raeume: liste }) });
      if (!j.ok) { showMsg($("#vk-msg"), false, j.error || "Fehler"); return; }
      aenderung = false;
      await laden(true);
      showMsg($("#vk-msg"), true, j.warnung || "Gespeichert. Telefone erreichen neue Räume nach bis zu 20 s mit Bild.");
      return;
    }
    if (el.dataset.vkAnrufen) {
      const nr = el.dataset.vkAnrufen;
      const j = await api(`/api/videokonferenz/raum/${encodeURIComponent(nr)}/anrufen`, { method: "POST", body: JSON.stringify({
        nummer: karte.querySelector(`[data-vk-nr="${nr}"]`).value, absender: karte.querySelector(`[data-vk-absender="${nr}"]`).value }) });
      if (!j.ok) alert(j.error || "Fehler"); else karte.querySelector(`[data-vk-nr="${nr}"]`).value = "";
      return;
    }
    const raum = el.dataset.vkVorne || el.dataset.vkAuflegen || el.dataset.vkHerein;
    if (raum) {
      const aktion = el.dataset.vkVorne ? "vorne" : el.dataset.vkHerein ? "hereinlassen" : "auflegen";
      if (aktion === "auflegen" && !confirm("Diesen Teilnehmer aus der Konferenz werfen?")) return;
      const j = await api(`/api/videokonferenz/raum/${encodeURIComponent(raum)}/${aktion}`,
        { method: "POST", body: JSON.stringify({ teilnehmer: el.dataset.t || null }) });
      if (!j.ok) alert(j.error || "Fehler");
      await laden(false);
      return;
    }
    if (el.dataset.vkLoeschen) {
      if (!confirm("Abschrift löschen?")) return;
      await api(`/api/videokonferenz/abschriften/${encodeURIComponent(el.dataset.vkLoeschen)}`, { method: "DELETE" });
      await laden(true);
    }
  });
  window.addEventListener("hashchange", () => { if (offen()) laden(true); });
  setInterval(() => laden(false), 3000);
  if (offen()) laden(true);
})();
