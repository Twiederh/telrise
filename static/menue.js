// Editor eines Ansagemenüs (Sprachmenü/IVR), gemeinsam für den Tab mit CME (static/vmapps.js) und ohne CME (static/anlage.js).
// window.MenueEditor.oeffnen(el, opt) zeichnet den Editor in el, MenueEditor.lesen(form) liefert den Rumpf für PUT/POST.
// opt: { menue, menues:[{id,name}], ziele:{dial,voicemail,queue?,conf?}, freieNummer, tasten, sprache:{available,voices,erkennung},
//        hochladen, nummerPflicht, aktionen, urls:{speichern(id), ansageText(id), ansageDatei(id), anhoeren(id), probe, ansageLoeschen(id)},
//        textImMenue (Ansagetext steht im Formular des Menüs und wird mit ihm gespeichert, Feld tts im Rumpf; urls.ansageNeu(id) = POST „erneut erzeugen“),
//        neuMethode (HTTP-Verb für ein neues Menü, Vorgabe "POST"; ein bestehendes immer PUT), titelNeu (Überschrift eines neuen Menüs,
//        Vorgabe „Neues Sprachmenü“), nummerPlatzhalter (Vorgabe eine E.164-Nummer), nachSpeichern(id), nachSchliessen() }
//        (urls.* mit (id) sind Funktionen; speichern(null) = Adresse für ein neues Menü)
(() => {
  const ACTION_LABEL = { "": "–", dial: "Durchstellen zu", ivr: "Untermenü", queue: "Warteschlange", conf: "Konferenzraum", jitsi: "Jitsi-Raum", voicemail: "Voicemail", repeat: "Ansage wiederholen", hangup: "Auflegen" };
  const keyLabel = (k) => k === "*" ? "✱" : k;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const showMsg = (el, ok, text) => { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; };
  async function api(path, opts = {}) {   // wie die api() der Seiten; die der Seite hat Vorrang (Anmeldung abgelaufen usw.)
    if (typeof window.api === "function") return window.api(path, opts);
    let r;
    try { r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts }); }
    catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
    let j; try { j = await r.json(); } catch { j = { ok: false, error: `HTTP ${r.status}` }; }
    if (!r.ok && j.ok === undefined) j.ok = false;
    return j;
  }

  let player = null;
  function abspielen(url) {
    if (player) player.pause();
    player = new Audio(url);
    return player.play();
  }

  function dialList(opt) {   // Vorschläge einmal im body, damit sie beim Neuzeichnen einer Zeile nicht verschwinden
    let dl = document.getElementById("menue-dial");
    if (!dl) { dl = document.createElement("datalist"); dl.id = "menue-dial"; document.body.appendChild(dl); }
    dl.innerHTML = (opt.ziele.dial || []).map(n =>
      `<option value="${esc(n.number)}">${esc(n.number)}${n.name ? " – " + esc(n.name) : ""}</option>`).join("");
    return "";
  }

  function targetField(opt, action, value, ownId) {
    const z = opt.ziele || {};
    if (action === "dial") {
      if (opt.freieNummer) return `<input name="target" list="menue-dial" value="${esc(value)}" placeholder="Rufnummer"
        title="Jede Nummer, die die CME wählen kann (Telefone, Jitsi-Räume, Dial-Peers)" style="width:100%">${dialList(opt)}`;
      return `<select name="target">${(z.dial || []).map(n =>
        `<option value="${esc(n.number)}" ${n.number === value ? "selected" : ""}>${esc(n.number)}${n.name ? " – " + esc(n.name) : ""}</option>`).join("")
        || '<option value="">(kein Anschluss)</option>'}</select>`;
    }
    if (action === "ivr") return `<select name="target">${(opt.menues || []).filter(i => i.id !== ownId).map(i =>
      `<option value="${i.id}" ${String(i.id) === value ? "selected" : ""}>${esc(i.name)}</option>`).join("")
      || '<option value="">(kein anderes Menü)</option>'}</select>`;
    if (action === "queue") return `<select name="target">${(z.queue || []).map(q =>
      `<option value="${esc(q.id)}" ${q.id === value ? "selected" : ""}>${esc(q.name)}</option>`).join("")
      || '<option value="">(keine Warteschlange)</option>'}</select>`;
    if (action === "conf") return `<select name="target">${(z.conf || []).map(c =>
      `<option value="${esc(c.id)}" ${c.id === value ? "selected" : ""}>${esc(c.name)} (${esc(c.number)})</option>`).join("")
      || '<option value="">(kein Konferenzraum)</option>'}</select>`;
    if (action === "jitsi") return `<select name="target">${(z.jitsi || []).map(j =>
      `<option value="${esc(j.number)}" ${j.number === value ? "selected" : ""}>${esc(j.number)}${j.name ? " – " + esc(j.name) : ""}</option>`).join("")
      || '<option value="">(kein Jitsi-Raum)</option>'}</select>`;
    if (action === "voicemail") return `<select name="target">${(z.voicemail || []).map(b =>
      `<option value="${esc(b.number)}" ${b.number === value ? "selected" : ""}>${esc(b.number)}</option>`).join("")
      || '<option value="">(kein Postfach)</option>'}</select>`;
    return `<span class="muted">–</span>`;
  }

  function actionRow(opt, label, name, a, ownId, allowRepeat = true, sprache = false) {
    const acts = Object.keys(ACTION_LABEL).filter(k => (k === "" || (opt.aktionen || []).includes(k)) && (allowRepeat || k !== "repeat"));
    const cur = a?.action || "";
    return `<div class="ln" data-act="${esc(name)}"><span style="width:130px">${label}</span>
      <select name="action" style="width:auto">${acts.map(k => `<option value="${k}" ${k === cur ? "selected" : ""}>${esc(ACTION_LABEL[k])}</option>`).join("")}</select>
      <span class="tgt" style="width:auto;flex:1">${targetField(opt, cur, a?.target || "", ownId)}</span>
      ${name.startsWith("key:") ? `<input name="stichworte" class="stw" value="${esc((a?.stichworte || []).join(", "))}" maxlength="170" placeholder="Stichworte, z. B. Vertrieb, Verkauf"
        title="Wörter, bei denen der Anrufer zu dieser Taste kommt (höchstens 5, durch Komma getrennt)" style="width:200px"${sprache && cur ? "" : " hidden"}>` : ""}</div>`;
  }

  const ttsBody = (f) => ({ text: f.text.value, voice: f.voice.value, speed: f.speed.value });

  function lesen(f) {
    const act = (ln) => ({ action: ln.querySelector("[name=action]").value, target: ln.querySelector("[name=target]")?.value || "" });
    const body = { name: f.name.value, number: f.number.value, timeout: f.timeout.value, repeats: f.repeats.value,
                   direct: f.direct.checked, sprache: !!f.sprache?.checked, namen: !!f.namen?.checked, keys: {} };
    if (f.elements.text) body.tts = ttsBody(f);   // nur mit opt.textImMenue
    f.querySelectorAll(".ln[data-act]").forEach(ln => {
      const n = ln.dataset.act;
      if (n.startsWith("key:")) {
        body.keys[n.slice(4)] = act(ln);
        body.keys[n.slice(4)].stichworte = ln.querySelector("[name=stichworte]")?.value || "";
      }
      else body[n] = act(ln);
    });
    return body;
  }

  function ttsFelder(A, t) {
    t = t || {};
    return `
        <label>Text vorlesen lassen</label>
        <textarea name="text" rows="4" maxlength="1500" style="width:100%;font:inherit;padding:8px;border:1px solid var(--line);border-radius:7px;background:var(--bg2, transparent);color:inherit"
          placeholder="Willkommen bei … Für … drücken Sie die 1. Für … drücken Sie die 2.">${esc(t.text || "")}</textarea>
        <div class="row" style="margin-top:8px">
          <div><label>Stimme</label><select name="voice">${A.tts.voices.map(v =>
            `<option value="${esc(v.id)}" ${v.id === (t.voice || "de_DE-thorsten-medium") ? "selected" : ""}>${esc(v.label)}${v.installed ? "" : " – wird beim ersten Mal geladen"}</option>`).join("")}</select></div>
          <div><label>Tempo: <span id="tts-speed-v">${Math.round((t.speed || 1) * 100)} %</span></label>
            <input name="speed" type="range" min="0.7" max="1.4" step="0.05" value="${t.speed || 1}" style="width:100%"></div>
        </div>
        <div class="hint">Satzzeichen steuern die Pausen. Zahlen und Abkürzungen am besten ausschreiben („eins“, „zum Beispiel“).
          Beim ersten Gebrauch einer Stimme lädt der Server sie einmalig herunter (60–110 MB), das dauert etwas.</div>
`;
  }

  // Ansagetext im Formular des Menüs (opt.textImMenue): Text, Stimme, Tempo, Anhören, erneut erzeugen
  function textBlock(opt, A, v, ivr) {
    if (!A.tts?.available) return '<div class="hint" style="margin-top:12px">Die Sprachausgabe ist auf dem Server nicht installiert (piper-tts). Ohne sie lässt sich keine Ansage erzeugen.</div>';
    return `<div style="margin-top:14px;border-top:1px solid var(--line);padding-top:12px">
      <label style="font-weight:600;color:var(--text);font-size:13px;margin-bottom:8px">Ansage</label>
      ${ttsFelder(A, v.tts)}
      <div class="actions"><button type="button" id="tts-preview">▶ Probehören</button>
        ${ivr && (ivr.ansage || ivr.greeting) ? '<button type="button" id="ivr-greet-play">▶ Gespeicherte Ansage anhören</button>' : ""}
        ${ivr && opt.urls.ansageNeu ? `<button type="button" id="ivr-ansage-neu">${ivr.ansage_veraltet ? "Ansage veraltet – erneut erzeugen" : "Ansage erneut erzeugen"}</button>` : ""}</div>
      <div class="msg" id="m-ivr-tts"></div>
      ${ivr && ivr.ansage_veraltet ? '<div class="hint">Ansage veraltet: Die gespeicherte Ansage gehört noch zum vorigen Text, der Anrufer hört sie trotzdem.</div>' : ""}
      ${ivr && !ivr.ansage ? '<div class="hint">Noch keine Ansage erzeugt – der Anrufer hört nur einen Piepton.</div>' : ""}
    </div>`;
  }

  // Wörter ohne Wortschatz: Stichworte lassen sich ändern, Namen von Anschlüssen und Gruppen nur dort umbenennen
  function unbekanntText(unb, namen) {
    unb = unb || []; namen = namen || [];
    const stich = unb.filter(w => !namen.includes(w)), nam = unb.filter(w => namen.includes(w));
    return [stich.length ? `Diese Wörter kennt die Erkennung nicht: ${stich.join(", ")} – bitte ein anderes Wort wählen.` : "",
            nam.length ? `Diese Namen kennt die Erkennung nicht: ${nam.join(", ")} – Anschluss bzw. Gruppe umbenennen.` : ""].filter(Boolean);
  }

  // Hinweise zur Spracherkennung: Dienst nicht erreichbar, Stichworte ohne Wortschatz
  function erkennungHinweise(A, v) {
    const aus = v.sprache && A.tts && A.tts.erkennung === false;
    const unb = v.sprache && Array.isArray(v.unbekannt) ? unbekanntText(v.unbekannt, v.unbekannt_namen) : [];
    return `<div id="erkennung-hinweis">
      ${aus ? '<div class="hint">Spracherkennung nicht erreichbar – Tasten gehen weiter.</div>' : ""}
      ${unb.map(t => `<div class="hint">${esc(t)}</div>`).join("")}
    </div>`;
  }

  function oeffnen(ed, opt) {
    ed._menueOpt = opt;
    const ivr = opt.menue;
    const id = ivr ? ivr.id : null;
    const A = { tts: opt.sprache };
    const v = ivr || { name: "", number: "", timeout: 5, repeats: 2, direct: false, keys: {},
                       on_timeout: { action: "hangup" }, on_invalid: { action: "repeat" } };
    ed.innerHTML = `
      <form id="f-ivr" data-id="${id ?? ""}">
        <label style="font-weight:600;color:var(--text);font-size:13px;margin-bottom:8px">${ivr ? `Menü „${esc(ivr.name)}“ bearbeiten` : esc(opt.titelNeu || "Neues Sprachmenü")}</label>
        <div class="row">
          <div><label>Name *</label><input name="name" required maxlength="40" value="${esc(v.name)}" placeholder="Hauptmenü"></div>
          <div><label>${opt.nummerPflicht ? "Nummer *" : "Nummer (leer = Untermenü)"}</label><input name="number" class="mono" ${opt.nummerPflicht ? "required" : ""} value="${esc(v.number || "")}" placeholder="${esc(opt.nummerPlatzhalter || "4930274191280")}"></div>
        </div>
        <div class="row">
          <div class="row" style="margin:0">
            <div><label>Warten auf Eingabe (s)</label><input name="timeout" type="number" min="1" max="30" value="${esc(v.timeout)}"></div>
            <div><label>Ansage höchstens (mal)</label><input name="repeats" type="number" min="1" max="5" value="${esc(v.repeats)}"></div>
          </div>
          <div><label class="check" style="margin-top:18px"><input type="checkbox" name="direct" ${v.direct ? "checked" : ""}>
            Durchwahl: Anrufer darf interne Rufnummern direkt wählen</label></div>
        </div>
        <div class="row">
          <div><label class="check"><input type="checkbox" name="sprache" ${v.sprache ? "checked" : ""}>
            Spracherkennung: Anrufer darf schon während der Ansage ein Stichwort sagen</label></div>
          <div><label class="check"><input type="checkbox" name="namen" ${v.namen ? "checked" : ""} ${v.sprache ? "" : "disabled"}>
            Namen erkennen: Anrufer darf den Namen eines Anschlusses oder einer Gruppe sagen</label></div>
        </div>
        ${erkennungHinweise(A, v)}
        <label>Tasten</label>
        <div class="lines">${(opt.tasten || []).map(k => actionRow(opt, `Taste ${keyLabel(k)}`, `key:${k}`, v.keys[k], id, true, !!v.sprache)).join("")}</div>
        <label>Wenn nach den Wiederholungen …</label>
        <div class="lines">${actionRow(opt, "keine Eingabe", "on_timeout", v.on_timeout, id, false)}
          ${actionRow(opt, "falsche Eingabe", "on_invalid", v.on_invalid?.action === "repeat" ? { action: "hangup" } : v.on_invalid, id, false)}</div>
        <div class="hint">Bei falscher Eingabe sagt Asterisk „ungültig“ und spielt die Ansage noch einmal, bis die Höchstzahl erreicht ist.</div>
        ${opt.textImMenue ? textBlock(opt, A, v, ivr) : ""}
        <div class="actions"><button class="primary" type="submit" id="ivr-save">${ivr ? (opt.textImMenue ? "Speichern" : "Änderungen speichern") : "Anlegen"}</button>
          <button type="button" class="small" id="ivr-close">Schließen</button></div>
        <div class="msg" id="m-ivr"></div>
      </form>
      ${opt.textImMenue ? "" : ivr ? `<div style="margin-top:14px;border-top:1px solid var(--line);padding-top:12px">
        <label style="font-weight:600;color:var(--text);font-size:13px;margin-bottom:8px">Ansage</label>
        <div class="actions" style="margin-bottom:10px">${ivr.greeting || ivr.ansage ? `<button type="button" class="small" id="ivr-greet-play">▶ Aktuelle Ansage anhören</button>
          ${opt.hochladen ? '<button type="button" class="small danger" id="ivr-greet-del">Ansage löschen</button>' : ""}` : '<span class="muted">Noch keine Ansage – es ertönt nur ein Piepton.</span>'}</div>
      </div>
      ${A.tts?.available ? `<form id="f-ivr-tts">
        ${ttsFelder(A, v.tts)}
        <div class="actions"><button type="button" id="tts-preview">▶ Probehören</button>
          <button type="submit" class="primary" id="tts-save">Als Ansage speichern</button></div>
        <div class="msg" id="m-ivr-tts"></div>
      </form>` : '<div class="hint">Die Sprachausgabe ist auf dem Server nicht installiert (piper-tts). Nach dem nächsten Neubau von telrise ist sie da.</div>'}
      ${opt.hochladen ? `<form id="f-ivr-greet" style="margin-top:14px;border-top:1px solid var(--line);padding-top:12px">
        <div class="row">
          <div><label>… oder eigene Aufnahme hochladen (MP3, WAV, M4A …)</label><input type="file" name="file" accept="audio/*" required></div>
          <div></div>
        </div>
        <div class="actions"><button type="submit" id="ivr-greet-submit">Hochladen</button></div>
        <div class="msg" id="m-ivr-greet"></div>
      </form>` : ""}` : `<div class="hint" style="margin-top:12px">Die Ansage kannst du nach dem Anlegen ${opt.hochladen ? "hochladen" : "erzeugen"}.</div>`}`;
    ed.hidden = false;
    const sp = ed.querySelector("[name=speed]");
    if (sp) sp.addEventListener("input", () => { ed.querySelector("#tts-speed-v").textContent = `${Math.round(sp.value * 100)} %`; });
    const spr = ed.querySelector("[name=sprache]"), nam = ed.querySelector("[name=namen]");
    // Stichwort-Felder nur mit Spracherkennung und nur bei Tasten mit Aktion (sonst ginge der Text still verloren)
    const stwZeigen = () => ed.querySelectorAll(".ln[data-act] .stw").forEach(i => {
      i.hidden = !(spr && spr.checked) || !i.closest(".ln").querySelector("[name=action]").value;
    });
    if (spr) spr.addEventListener("change", () => {   // „Namen erkennen“ nur mit Spracherkennung
      stwZeigen();
      nam.disabled = !spr.checked;
      if (!spr.checked) nam.checked = false;
    });
    ed.querySelectorAll(".ln[data-act] select[name=action]").forEach(sel => sel.addEventListener("change", () => {
      sel.closest(".ln").querySelector(".tgt").innerHTML = targetField(opt, sel.value, "", id);
      stwZeigen();
    }));
    if (!ed._menueBound) { ed._menueBound = true; binden(ed); }
    ed.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // Ereignisse einmal je Container; sie lesen die aktuellen Angaben aus ed._menueOpt
  function binden(ed) {
    // nachSpeichern zeichnet den Editor meist neu (neues Element mit gleicher id): Meldungen dann dort anzeigen
    const aktuell = () => ed.isConnected ? ed : ((ed.id && document.getElementById(ed.id)) || ed);
    ed.addEventListener("submit", async (e) => {
      e.preventDefault();
      const opt = ed._menueOpt, f = e.target, q = (s) => ed.querySelector(s);
      if (f.id === "f-ivr") {
        const m = q("#m-ivr"), id = f.dataset.id, btn = q("#ivr-save"), label = btn.textContent;
        if (opt.textImMenue) { btn.disabled = true; btn.textContent = "Ansage wird erzeugt …"; showMsg(m, true, "Wird gespeichert und vorgelesen …"); }
        const j = await api(opt.urls.speichern(id ? +id : null), { method: id ? "PUT" : (opt.neuMethode || "POST"), body: JSON.stringify(lesen(f)) });
        btn.disabled = false; btn.textContent = label;
        if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
        await opt.nachSpeichern(j.id);
        const neu = aktuell();
        if (j.ansage_fehler) {
          showMsg(neu.querySelector("#m-ivr"), false, `Menü gespeichert, aber die Ansage ließ sich nicht erzeugen: ${j.ansage_fehler}${unbekanntText(j.unbekannt, j.unbekannt_namen).map(t => `\n${t}`).join("")}\nMit „Ansage erneut erzeugen“ noch einmal versuchen.`);
          return;
        }
        const unb = unbekanntText(j.unbekannt, j.unbekannt_namen).map(t => `\n\n${t}`).join("");
        showMsg(neu.querySelector("#m-ivr"), true, "Gespeichert." + unb + (j.config?.length ? `\n\n${j.config.join("\n")}` : "") +
          (j.warnung ? `\n\n${j.warnung}` : "") + (id || !opt.hochladen ? "" : "\n\nJetzt kannst du unten die Ansage hochladen."));
      } else if (f.id === "f-ivr-tts") {
        const m = q("#m-ivr-tts"), id = +q("#f-ivr").dataset.id, btn = q("#tts-save");
        btn.disabled = true;
        showMsg(m, true, "Wird gesprochen …");
        const j = await api(opt.urls.ansageText(id), { method: "POST", body: JSON.stringify(ttsBody(f)) });
        btn.disabled = false;
        if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
        await opt.nachSpeichern(id);
        showMsg(aktuell().querySelector("#m-ivr-tts"), true, "Ansage gespeichert.");
      } else if (f.id === "f-ivr-greet") {
        const m = q("#m-ivr-greet"), id = +q("#f-ivr").dataset.id, btn = q("#ivr-greet-submit");
        btn.disabled = true;
        showMsg(m, true, "Wird umgerechnet …");
        let j;
        try {
          const r = await fetch(opt.urls.ansageDatei(id), { method: "POST", body: new FormData(f), headers: { "X-Telrise-Request": "1" } });
          j = r.status === 413 ? { ok: false, error: "Datei zu groß (höchstens 30 MB)." } : await r.json();
        } catch (err) { j = { ok: false, error: err.message }; }
        btn.disabled = false;
        if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
        await opt.nachSpeichern(id);
        showMsg(aktuell().querySelector("#m-ivr-greet"), true, "Ansage gespeichert.");
      }
    });

    ed.addEventListener("click", async (e) => {
      const opt = ed._menueOpt, q = (s) => ed.querySelector(s);
      if (e.target.id === "tts-preview") {
        const f = q("#f-ivr-tts") || q("#f-ivr"), m = q("#m-ivr-tts");
        e.target.disabled = true;
        showMsg(m, true, "Wird gesprochen …");
        try {
          const r = await fetch(opt.urls.probe, { method: "POST", headers: { "Content-Type": "application/json" },
                                                  body: JSON.stringify(ttsBody(f)) });
          if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || `HTTP ${r.status}`); }
          const url = URL.createObjectURL(await r.blob());
          if (player) player.pause();
          player = new Audio(url);
          m.className = "msg";
          await player.play();
        } catch (err) { showMsg(m, false, err.message); }
        e.target.disabled = false;
      } else if (e.target.id === "ivr-ansage-neu") {
        const id = +q("#f-ivr").dataset.id, btn = e.target, m = q("#m-ivr-tts");
        btn.disabled = true;
        showMsg(m, true, "Ansage wird erzeugt …");
        const j = await api(opt.urls.ansageNeu(id), { method: "POST", body: "{}" });
        btn.disabled = false;
        if (!j.ok) { showMsg(m, false, j.error || "Fehler"); return; }
        await opt.nachSpeichern(id);
        showMsg(aktuell().querySelector("#m-ivr-tts"), true, "Ansage erzeugt." + (j.warnung ? `\n\n${j.warnung}` : ""));
      } else if (e.target.id === "ivr-close") {
        ed.hidden = true;
        if (opt.nachSchliessen) opt.nachSchliessen();
      } else if (e.target.id === "ivr-greet-play") {
        const id = +q("#f-ivr").dataset.id;
        abspielen(`${opt.urls.anhoeren(id)}${opt.urls.anhoeren(id).includes("?") ? "&" : "?"}t=${Date.now()}`).catch(() => alert("Abspielen nicht möglich."));
      } else if (e.target.id === "ivr-greet-del") {
        const id = +q("#f-ivr").dataset.id;
        if (!confirm("Ansage löschen?")) return;
        const j = await api(opt.urls.ansageLoeschen(id), { method: "DELETE" });
        if (!j.ok) { alert(j.error || "Fehler"); return; }
        opt.nachSpeichern(id);
      }
    });
  }

  window.MenueEditor = { oeffnen, lesen, abspielen };
})();
