// Benutzerseite (/me) ohne CME: persönliches Telefonbuch, Klingelton der Softphones, eigene Klingeltöne und
// Hintergrundbilder. user.js lädt diese Datei und ruft window.EIGENES(Daten aus /api/user, neu laden) auf.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const msg = (el, ok, text) => { if (el) { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; } };
  let U = null, neu = null, suche = "", ton = null;
  const api = async (pfad, methode, daten) => {
    const datei = daten instanceof FormData;
    try {
      const r = await fetch(pfad, { method: methode, headers: datei ? { "X-Telrise-Request": "1" } : { "Content-Type": "application/json" },
        body: daten === undefined ? undefined : datei ? daten : JSON.stringify(daten) });
      if (r.status === 401) { location.href = "/login?next=/me"; return { ok: false, error: "Nicht angemeldet" }; }
      if (r.status === 413) return { ok: false, error: "Datei zu groß." };
      return await r.json();
    } catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  };

  function buch() {
    const alle = U.eigenbuch, q = suche.trim().toLowerCase(), qd = q.replace(/\D/g, "");
    $("#u-eb").hidden = false;
    $("#c-eb").textContent = `(${alle.length})`;
    const b = $("#u-eb-body");
    if (!$("#u-eb-q")) {
      b.innerHTML = `<div class="body">
          <div class="hint">Diese Namen gelten nur an deinen Anschlüssen: beim Klingeln an Telefonen und Apps, in der Voicemail und im Verzeichnis
            der Cisco-Telefone. Steht eine Nummer auch im zentralen Telefonbuch, gilt an deinen Geräten dein Eintrag.</div>
          <form data-eb="neu"><div class="row">
            <div><label>Rufnummer</label><input name="number" class="mono" required placeholder="01701234567"></div>
            <div><label>Name</label><input name="name" required maxlength="60" placeholder="Max Muster"></div></div>
            <div class="actions"><button class="primary" type="submit">Eintragen</button></div><div class="msg"></div></form>
          <form data-eb="import" style="margin-top:10px"><label>Kontakte aus einer vCard-Datei (.vcf) übernehmen</label>
            <div class="actions"><input type="file" name="file" accept=".vcf,text/vcard" required><button type="submit">Übernehmen</button></div>
            <div class="msg"></div></form>
          <div style="margin-top:12px"><input id="u-eb-q" placeholder="Suchen (Name oder Nummer) …" aria-label="Suchen" style="max-width:320px"></div></div>
        <table><thead><tr><th>Rufnummer</th><th>Name</th><th></th></tr></thead><tbody id="u-eb-rows"></tbody></table>`;
      $("#u-eb-q").addEventListener("input", (e) => { suche = e.target.value; buch(); });
    }
    const rows = alle.filter(e => !q || e.name.toLowerCase().includes(q) || (qd && e.number.replace(/\D/g, "").includes(qd)));
    $("#u-eb-rows").innerHTML = rows.slice(0, 300).map(e => `<tr><td class="mono">${esc(e.number)}</td>
      <td><input data-ebname="${esc(e.id)}" value="${esc(e.name)}" aria-label="Name zu ${esc(e.number)}" maxlength="60" style="max-width:280px"></td>
      <td><button class="small danger" data-ebweg="${esc(e.id)}">Löschen</button></td></tr>`).join("")
      + (rows.length > 300 ? `<tr><td colspan="3" class="muted">… und ${rows.length - 300} weitere, bitte suchen.</td></tr>` : "")
      || `<tr><td colspan="3" class="empty">${alle.length ? "Keine Treffer." : "Noch keine Einträge."}</td></tr>`;
  }

  function medien() {
    const M = U.medien, telefone = (U.telefone || []).length > 0;
    $("#u-med").hidden = !M || !(M.hochladen || Object.keys(M.app).length || telefone);
    if ($("#u-med").hidden) return;
    const da = M.klingeltoene.filter(t => t.da && /\.raw$/i.test(t.datei));
    const bild = (n) => `/api/cisco/medien/bild/${encodeURIComponent(n)}`;
    $("#u-med-body").innerHTML = `<div class="body">
      ${Object.entries(M.app).map(([nr, datei]) => `<label>Klingelton der Apps von ${esc(nr)}</label>
        <div class="actions"><select data-appton="${esc(nr)}" style="max-width:320px"><option value="">Ton der App bzw. des Geräts</option>
          ${da.map(t => `<option value="${esc(t.datei)}" ${t.datei === datei ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select>
          <span class="msg" style="display:inline"></span></div>`).join("")}
      <div class="hint">Gilt für iPhone, iPad, Mac, Android und Windows mit dieser Nummer. Am Cisco-Telefon wählst du Ton und Bild unter Einstellungen.</div></div>
      <table><thead><tr><th>Klingelton</th><th></th><th></th></tr></thead><tbody>${da.map(t => `<tr><td>${esc(t.name)}</td>
        <td><button class="small" data-tonan="${esc(t.datei)}" aria-label="${esc(t.name)} anhören">▶</button></td>
        <td>${t.eigen ? `<button class="small danger" data-medweg="klingelton/${encodeURIComponent(t.datei)}">Löschen</button>` : ""}</td></tr>`).join("")
        || `<tr><td colspan="3" class="empty">Noch keine Klingeltöne.</td></tr>`}</tbody></table>
      ${M.hochladen ? `<form class="body" data-hoch="klingelton"><div class="row">
          <div><label>Neuer Klingelton</label><input type="file" name="file" required accept="audio/*"></div>
          <div><label>Name</label><input name="name" maxlength="40" placeholder="aus dem Dateinamen"></div>
          <div><label>Start ab Sekunde</label><input name="start" type="number" min="0" step="0.1" value="0" style="width:90px"></div></div>
        <div class="hint">Die Apps spielen bis zu 28 Sekunden, Cisco-Telefone die ersten 2 Sekunden. Der Ton steht allen zur Auswahl.</div>
        <div class="actions"><button class="primary" type="submit">Hochladen</button></div><div class="msg"></div></form>` : ""}
      ${telefone ? `<h3 style="font-size:13px;margin:0;padding:10px 16px;border-top:1px solid var(--line);color:var(--muted);font-weight:500">Hintergrundbilder der Cisco-Telefone</h3>
        <div class="walls">${M.hintergruende.filter(w => w.da).map(w => `<div class="wall"><div class="img"><img src="${bild(w.thumb)}" alt="" loading="lazy"></div>
          <div class="cap"><span>${esc(w.name)}</span>${w.eigen ? `<button class="small danger" data-medweg="hintergrund/${encodeURIComponent(w.datei)}" title="Löschen">✕</button>` : ""}</div></div>`).join("")
          || `<div class="muted">Noch keine Hintergrundbilder.</div>`}</div>
        ${M.hochladen ? `<form class="body" data-hoch="hintergrund"><div class="row">
            <div><label>Neues Bild</label><input type="file" name="file" required accept="image/*"></div>
            <div><label>Name</label><input name="name" maxlength="40" placeholder="aus dem Dateinamen"></div></div>
          <div class="hint">Wird mittig auf 800×480 zugeschnitten und steht allen zur Auswahl.</div>
          <div class="actions"><button class="primary" type="submit">Hochladen</button></div><div class="msg"></div></form>` : ""}` : ""}`;
  }

  window.EIGENES = (daten, laden) => {
    U = daten; neu = laden;
    if (U.eigenbuch) buch();            // sonst blendet es die Benutzervorlage aus
    // eine angefangene Eingabe nicht wegwerfen (user.js lädt bei laufendem Fax alle 5 s neu)
    if (![...document.querySelectorAll("#u-med input[type=file]")].some(i => i.files.length)) medien();
  };

  document.addEventListener("submit", async (e) => {
    const f = e.target, art = f.dataset.eb || f.dataset.hoch;
    if (!art) return;
    e.preventDefault();
    const knopf = f.querySelector("button[type=submit]");
    knopf.disabled = true;
    msg(f.querySelector(".msg"), true, f.dataset.hoch ? "Wird hochgeladen und umgerechnet …" : "Speichert …");
    const j = f.dataset.hoch ? await api(`/api/cisco/${art}`, "POST", new FormData(f))
      : art === "import" ? await api("/api/eigen/telefonbuch/import", "POST", new FormData(f))
      : await api("/api/eigen/telefonbuch", "POST", { number: f.number.value, name: f.name.value });
    knopf.disabled = false;
    if (!j.ok) { msg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    f.reset();
    await neu();
    msg(document.querySelector(f.dataset.hoch ? `[data-hoch="${art}"] .msg` : `[data-eb="${art}"] .msg`), true,
      art === "import" ? `${j.gelesen} Nummern gelesen, ${j.neu} neu.` : f.dataset.hoch ? "Abgelegt." : "Eingetragen.");
  });

  document.addEventListener("change", async (e) => {
    const d = e.target.dataset || {};
    if (d.ebname) {
      const j = await api(`/api/eigen/telefonbuch/${d.ebname}`, "PUT", { name: e.target.value });
      e.target.style.outline = `2px solid var(--${j.ok ? "ok" : "bad"})`;
      setTimeout(() => { e.target.style.outline = ""; }, 1500);
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      const x = U.eigenbuch.find(x => x.id === d.ebname);
      if (x) x.name = e.target.value.trim();
    } else if (d.appton) {
      const j = await api(`/api/eigen/klingelton/${d.appton}`, "PUT", { datei: e.target.value });
      if (j.ok) U.medien.app[d.appton] = e.target.value;
      msg(e.target.parentElement.querySelector(".msg"), j.ok, j.ok ? "Gespeichert, die Apps übernehmen es gleich." : j.error || "Fehler");
    }
  });

  document.addEventListener("click", async (e) => {
    const d = e.target.dataset || {};
    if (d.tonan) {
      const war = ton && ton.dataset === d.tonan && !ton.audio.paused;
      if (ton) ton.audio.pause();
      if (war) return;
      ton = { dataset: d.tonan, audio: new Audio(`/api/cisco/klingelton/${encodeURIComponent(d.tonan)}?app=1`) };
      ton.audio.play().catch(() => alert("Abspielen nicht möglich."));
    } else if (d.ebweg || d.medweg) {
      const x = d.ebweg ? U.eigenbuch.find(x => x.id === d.ebweg) : null;
      if (!confirm(x ? `${x.name} (${x.number}) löschen?` : "Diese Datei löschen? Wer sie benutzt, bekommt wieder den normalen Ton oder ein anderes Bild.")) return;
      const j = await api(d.ebweg ? `/api/eigen/telefonbuch/${d.ebweg}` : `/api/cisco/${d.medweg}`, "DELETE");
      if (!j.ok) { alert(j.error || "Fehler"); return; }
      neu();
    }
  });
})();
