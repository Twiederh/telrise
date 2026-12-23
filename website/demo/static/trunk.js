// Tab "Leitungen" (nur mit CME): Anbieter enden an Kamailio, die CME bekommt die Anrufe über einen SIP-Trunk.
// Server: trunk_web.py. Nutzt die Helfer aus index.html ($, esc, api, badge, showMsg).
(() => {
  let card = document.getElementById("trunk-card");
  if (!card) {
    card = document.createElement("section");
    card.className = "card";
    card.id = "trunk-card";
    document.querySelector("main").appendChild(card);
  }
  card.innerHTML = `<h2>Leitungen vor der CME</h2><div class="body" id="tk-body"><div class="empty">Lädt …</div></div>`;
  const body = card.querySelector("#tk-body");

  const FORMATE = [["plus", "+49… (E.164)"], ["ohneplus", "49… (ohne +)"], ["nullnull", "0049…"], ["national", "0… national"]];
  const GERUFEN = [["ruri", "Aus der Anfrage-URI"], ["to", "Aus dem To"], ["fest", "Nur der Kontoname (erste Rufnummer)"]];
  const ABSENDER = [["from", "From"], ["pai", "P-Asserted-Identity"], ["ppi", "P-Preferred-Identity"]];
  const LEER = { name: "", aktiv: true, server: "", port: 5060, transport: "udp", anmeldung: true, benutzer: "",
                 authname: "", realm: "", vorwahl: "", nummern: [], format: "plus", gerufen: "ruri",
                 absender: ["from", "pai"], adressen: [], kennwort_gesetzt: false };
  let D = null, status = {}, bearbeiten = null, timer = null;

  const zustand = (l) => {
    const s = status[String(l.id)];
    if (!l.aktiv || s === "aus") return badge("", "aus");
    if (s === "angemeldet") return badge("ok", "angemeldet");
    if (s === "ohne Anmeldung") return badge("ok", "ohne Anmeldung");
    if (s && s.startsWith("Fehler")) return badge("bad", s);
    return badge("warn", "unbekannt");
  };

  async function laden() {
    D = await api("/api/trunk");
    zeichnen();
    statusHolen();
  }

  async function statusHolen() {
    const j = await api("/api/trunk/status");
    if (j.ok) {
      status = j.status || {};
      card.querySelectorAll("[data-zustand]").forEach(el => {
        const l = (D.leitungen || []).find(x => String(x.id) === el.dataset.zustand);
        if (l) el.innerHTML = zustand(l);
      });
    }
  }

  function zeichnen(meldung) {
    if (!D || !D.ok) { body.innerHTML = `<div class="msg bad">${esc((D && D.error) || "Fehler")}</div>`; return; }
    const ls = D.leitungen || [];
    body.innerHTML = `
      <div class="hint">Die Anbieter melden sich an Kamailio an (Port ${esc(D.leitung_port)}); die CME bekommt alle Anrufe als
        +49… über einen SIP-Trunk. Abgehend wählt Kamailio die Leitung nach der Absendernummer. Kein Umrechnen von Codecs.</div>
      <div class="hint">Am Router UDP/TCP ${esc(D.leitung_port)} auf den Telrise-Server weiterleiten.
        Öffentliche Adresse: ${D.pub_ip ? `<span class="mono">${esc(D.pub_ip)}</span>` : `<b>fehlt</b> (SIP_PUBLIC_IP setzen oder Zugang von außen einrichten)`}</div>
      <table><thead><tr><th>Name</th><th>Server</th><th>Rufnummern</th><th>Zustand</th><th></th></tr></thead><tbody>
        ${ls.map((l, i) => `<tr>
          <td>${esc(l.name)}${D.standard === l.id ? ` ${badge("", "Standard")}` : ""}</td>
          <td class="mono">${esc(l.server)}:${esc(l.port)} ${esc(l.transport.toUpperCase())}</td>
          <td class="mono">${l.nummern.map(esc).join("<br>")}</td>
          <td data-zustand="${l.id}">${zustand(l)}</td>
          <td><button class="small" data-bearb="${i}">Bearbeiten</button> <button class="small danger" data-weg="${i}">Entfernen</button></td>
        </tr>`).join("") || `<tr><td colspan="5" class="empty">Noch keine Leitung.</td></tr>`}
      </tbody></table>
      <div class="row">
        <div><label>Standardleitung (Absender ohne eigene Leitung)</label>
          <select id="tk-standard"><option value="">keine (Anruf abweisen)</option>
            ${ls.map(l => `<option value="${l.id}" ${D.standard === l.id ? "selected" : ""}>${esc(l.name)}</option>`).join("")}</select></div>
        <div><label>&nbsp;</label><label class="check"><input type="checkbox" id="tk-ablehnen" ${D.ablehnen ? "checked" : ""}>
          Anrufe an unbekannte Nummern von den Anbietern abweisen</label></div>
      </div>
      <div class="actions"><button type="button" id="tk-neu">+ Leitung</button>
        <button type="button" class="primary" id="tk-speichern">Speichern</button></div>
      <div class="msg" id="tk-msg"></div>
      <div id="tk-form"></div>`;
    if (meldung) showMsg(body.querySelector("#tk-msg"), meldung[0], meldung[1]);
    body.querySelectorAll("[data-bearb]").forEach(b => b.onclick = () => formular(+b.dataset.bearb));
    body.querySelectorAll("[data-weg]").forEach(b => b.onclick = () => {
      const l = D.leitungen[+b.dataset.weg];
      if (!confirm(`Leitung ${l.name} entfernen?`)) return;
      D.leitungen.splice(+b.dataset.weg, 1);
      if (D.standard === l.id) D.standard = null;
      speichern();
    });
    body.querySelector("#tk-neu").onclick = () => formular(-1);
    body.querySelector("#tk-speichern").onclick = () => speichern();
    if (bearbeiten !== null) formular(bearbeiten);
  }

  function formular(i) {
    bearbeiten = i;
    const l = i >= 0 ? D.leitungen[i] : { ...LEER };
    const sel = (k, opts) => `<select data-k="${k}">${opts.map(([v, t]) => `<option value="${v}" ${l[k] === v ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
    const inp = (k, ph = "", typ = "text") => `<input data-k="${k}" type="${typ}" value="${esc(l[k] ?? "")}" placeholder="${esc(ph)}" class="mono">`;
    const f = body.querySelector("#tk-form");
    f.innerHTML = `<h3>${i >= 0 ? `Leitung ${esc(l.name)}` : "Neue Leitung"}</h3>
      <div class="row">
        <div><label>Name</label>${inp("name", "z. B. Giganetz")}</div>
        <div><label>&nbsp;</label><label class="check"><input type="checkbox" data-k="aktiv" ${l.aktiv ? "checked" : ""}> aktiv</label></div>
      </div>
      <div class="row">
        <div><label>Server des Anbieters</label>${inp("server", "sip.anbieter.de")}</div>
        <div><label>Port</label>${inp("port", "5060", "number")}</div>
        <div><label>Transport</label>${sel("transport", [["udp", "UDP"], ["tcp", "TCP"]])}</div>
      </div>
      <div class="row">
        <div><label>&nbsp;</label><label class="check"><input type="checkbox" data-k="anmeldung" ${l.anmeldung ? "checked" : ""}> beim Anbieter anmelden</label></div>
        <div><label>Benutzer (Kennung des Kontos)</label>${inp("benutzer")}</div>
        <div><label>Anmeldename (falls anders)</label>${inp("authname")}</div>
      </div>
      <div class="row">
        <div><label>Kennwort</label><input data-k="kennwort" type="password" autocomplete="new-password"
          placeholder="${l.kennwort_gesetzt ? "unverändert" : ""}"></div>
        <div><label>Realm (leer = vom Anbieter)</label>${inp("realm")}</div>
      </div>
      <div class="row">
        <div><label>Ortsvorwahl ohne 0</label>${inp("vorwahl", "3027")}</div>
        <div><label>Nummernformat beim Anbieter</label>${sel("format", FORMATE)}</div>
        <div><label>Gerufene Nummer bei Anrufen von draußen</label>${sel("gerufen", GERUFEN)}</div>
      </div>
      <div><label>Rufnummern (+49…, Block mit X am Ende, getrennt durch Komma oder Zeilenumbruch)</label>
        <textarea data-k="nummern" class="mono" rows="2" style="width:100%" placeholder="+4930271234, +493027999X">${esc(l.nummern.join(", "))}</textarea></div>
      <div><label>Weitere Adressen des Anbieters (IPv4, nur wenn er von anderen Adressen anruft als sein Server)</label>
        <input data-k="adressen" class="mono" style="width:100%" placeholder="217.10.79.9, 217.10.79.10" value="${esc((l.adressen || []).join(", "))}"></div>
      <div><label>Absender abgehend in (ohne „From“ trägt der From die Kennung, z. B. sipgate, Deutsche Giganetz)</label>
        ${ABSENDER.map(([v, t]) => `<label class="check"><input type="checkbox" data-abs="${v}" ${l.absender.includes(v) ? "checked" : ""}> ${t}</label>`).join(" ")}</div>
      <div class="actions"><button type="button" class="primary" id="tk-uebernehmen">Übernehmen und speichern</button>
        <button type="button" id="tk-abbruch">Abbrechen</button></div>`;
    f.querySelector("#tk-abbruch").onclick = () => { bearbeiten = null; f.innerHTML = ""; };
    f.querySelector("#tk-uebernehmen").onclick = () => {
      const n = { ...l };
      f.querySelectorAll("[data-k]").forEach(el => {
        const k = el.dataset.k;
        n[k] = el.type === "checkbox" ? el.checked : el.value;
      });
      n.port = +n.port || 5060;
      n.nummern = n.nummern.split(/[\s,;]+/).filter(Boolean);
      n.adressen = n.adressen.split(/[\s,;]+/).filter(Boolean);
      n.absender = [...f.querySelectorAll("[data-abs]")].filter(c => c.checked).map(c => c.dataset.abs);
      if (i >= 0) D.leitungen[i] = n; else D.leitungen.push(n);
      speichern(i >= 0 ? i : D.leitungen.length - 1);
    };
  }

  async function speichern(offen) {
    const st = body.querySelector("#tk-standard");
    const standard = st && st.value !== "" ? +st.value : (st ? null : D.standard);
    const ablehnen = body.querySelector("#tk-ablehnen") ? body.querySelector("#tk-ablehnen").checked : D.ablehnen;
    const r = await api("/api/trunk", { method: "PUT", body: JSON.stringify({ leitungen: D.leitungen, standard, ablehnen }) });
    if (!r.ok) {
      // Stand vom Server neu laden, das Formular bleibt mit der Meldung offen
      const fehler = r.error || "Fehler";
      const alt = D.leitungen;
      D = await api("/api/trunk");
      bearbeiten = null;
      zeichnen([false, fehler]);
      if (offen !== undefined && alt[offen]) {
        D.leitungen = alt;   // eingegebene Werte nicht verlieren
        formular(offen);
      }
      return;
    }
    D = r;
    bearbeiten = null;
    zeichnen([true, r.neustart_noetig
      ? "Gespeichert. Kamailio startet beim nächsten Abgleich neu, laufende Gespräche brechen ab."
      : "Gespeichert. Kamailio übernimmt die Änderung in spätestens 20 s."]);
    statusHolen();
  }

  laden();
  // Zustand alle 10 s, nur solange der Tab sichtbar ist
  timer = setInterval(() => { if (card.offsetParent !== null && D && D.ok) statusHolen(); }, 10000);
})();
