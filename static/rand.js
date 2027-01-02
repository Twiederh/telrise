// Tab „Rand-Proxy“ (Betrieb ohne CME, static/anlage.html): die Rand-Proxys der Installation (Standorte der Art rand):
// einer oder zwei. Beim zweiten ist immer einer aktiv und meldet die Leitungen an (rand_paar.py); je Proxy eine Karte.
// Er steht draußen mit fester Adresse, die Zentrale verbindet sich zu ihm (Tunnel), Apps und Leitungen erreichen die
// Anlage über ihn. Anlegen, Adresse, Koppeln/Verwerfen/Entkoppeln wie die Karte „Standorte“ (gleiche Endpunkte,
// standort_proxy.py), Zustand aus /api/anlage/standorte/status. Leitungen am Rand legt man im Tab Anlage an (Ort „Rand“).
// Benutzt die Helfer aus anlage.js (api, esc, badge, showMsg) und kopieren aus phoneapp.js.
(() => {
  const erste = document.getElementById("rand-card");
  if (!erste) return;
  let D = null, AGENT = false, laeuft = false, NEU = false;
  const ZUSTAND = {}, KOPPLUNG = {}, PORTAINER = {}, MELDUNG = {};      // je Proxy (ID)
  const WEG = {}, STACK = {};          // gewählte Installationsart je Proxy (script oder portainer), Stack-Datei je Adresse
  const uhrzeit = (t) => new Date(t * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const rands = () => (D && D.standorte || []).filter(s => s.art === "rand").sort((a, b) => a.id - b.id);
  const offen = (r) => !!(r.kopplung_bis && r.kopplung_bis * 1000 > Date.now());

  async function laden() {
    if (laeuft) return;
    laeuft = true;
    try {
      const j = await api("/api/anlage");
      if (!j.ok) { erste.innerHTML = `<h2>Proxy</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler beim Laden")}</div></div>`; return; }
      D = j;
      if (window.UMGEBUNG && !AGENT) AGENT = !!(await window.UMGEBUNG.laden());
      let zeilen = [];
      if (rands().some(r => r.proxy)) {
        const z = await api("/api/anlage/standorte/status");
        zeilen = z.ok ? z.standorte || [] : [];
      }
      for (const r of rands()) {
        ZUSTAND[r.id] = zeilen.find(x => x.id === r.id) || null;
        // gemerkter Befehl nur, solange der Server den Code als offen meldet
        if (r.proxy || !offen(r)) delete KOPPLUNG[r.id];
      }
      zeigen();
    } finally { laeuft = false; }
  }

  const NEUSTART = "Kamailio der Zentrale startet dabei neu (Weg über den Proxy an oder aus): laufende Gespräche können abbrechen.";
  const OEFF_HINWEIS = `<div class="hint">Öffentliche IP-Adresse nur eintragen, wenn der Proxy hinter einem Router mit Portweiterleitung steht:
    die Adresse des Internetanschlusses. Ohne sie fehlt bei Gesprächen von außen der Ton. Der Proxy übernimmt eine Änderung binnen etwa 90 Sekunden.</div>`;
  // Anmeldung einer Leitung beim Anbieter laut Meldung des Rands (z.anbieter: true/false/null = unbekannt)
  const anbieter = (l) => l.ersatz_aktiv ? badge("warn", "Zentrale hält die Leitung (Ersatz)")
    : l.anbieter === true ? badge("ok", "beim Anbieter angemeldet")
    : l.anbieter === false ? badge("bad", "beim Anbieter nicht angemeldet")
    : badge("", "Anmeldung unbekannt");
  const tunnel = (z) => !z || z.tunnel === "unbekannt" ? badge("", "Tunnel unbekannt")
    : z.tunnel === "ok" ? badge("ok", "Tunnel steht")
    : badge("bad", `Tunnel weg seit ${z.seit ? uhrzeit(z.seit) : "Start"}`);

  // Automatisches Update des Proxys (rand_update.py); ohne Meldung fehlt ihm der Dienst noch
  const STAND = { aktuell: ["ok", "aktuell"], aus: ["warn", "neue Version steht bereit"], laeuft: ["warn", "Update läuft"],
    wartet_ruhe: ["warn", "Update kommt in einigen Minuten"], wartet_gespraech: ["warn", "Update wartet auf das Ende der Gespräche"],
    wartet_zentrale: ["warn", "Update wartet auf die Verbindung"], unbekannt: ["", "Version unbekannt"],
    zu_alt: ["warn", "Proxy ist neuer als die Zentrale"], image: ["bad", "neue Version nicht herunterladbar"],
    netz: ["bad", "neue Version nicht herunterladbar"], docker: ["bad", "Update gescheitert (Docker auf dem Proxy)"],
    zurueck: ["bad", "Update gescheitert, vorige Version läuft wieder"] };
  function updates(z) {
    const u = z && z.rand && z.rand.update;
    if (!u) return "";
    const kurz = (v) => v ? `<span class="mono">${esc(v.slice(0, 7))}</span>` : "unbekannt";
    const [art, text] = STAND[u.stand] || STAND.unbekannt;
    const alt = u.stand && u.version && u.version !== u.zentrale && !["laeuft", "zu_alt"].includes(u.stand);
    return `<h3>Version und Updates</h3>
      ${u.stand ? `<div>${badge(art, text)} <span class="muted">Proxy ${kurz(u.version)}, Zentrale ${kurz(u.zentrale)}</span></div>`
        : z.abruf === "ok" ? `<div class="hint">Dieser Proxy kann sich noch nicht selbst aktualisieren. Einmal von Hand: mit Portainer die aktuelle Stack-Datei
            einsetzen und IMAGE_TAG auf die neue Version setzen, sonst auf dem Proxy <span class="mono">install.sh --rand</span> ausführen.</div>`
        : '<div class="muted">Version des Proxys unbekannt</div>'}
      <label class="check nur-admin"><input type="checkbox" data-rand-auto ${u.auto ? "checked" : ""}> Proxy automatisch aktualisieren</label>
      <div class="hint">Der Proxy übernimmt die Version der Zentrale, etwa 10 Minuten nach ihrem Update und erst, wenn niemand über ihn
        telefoniert. Dabei ist er ungefähr eine halbe Minute nicht erreichbar. Läuft die neue Version nicht, geht er auf die vorige zurück.</div>
      ${alt ? '<div class="actions nur-admin"><button class="small" type="button" data-rand="update-jetzt">Jetzt aktualisieren</button></div>' : ""}
      <h3>Push im Notbetrieb</h3>
      <label class="check"><input type="checkbox" data-rand-push ${u.push === false ? "" : "checked"}> Push-Schlüssel an den Proxy geben (für Anrufe an Apps im Notbetrieb)</label>
      <div class="hint">Ausgeschaltet bekommt der Proxy keine Schlüssel für Mitteilungen. Ohne Zentrale klingeln Apps dann nur, solange sie geöffnet sind.</div>`;
  }

  // Installationsart: mit dem Script (eigener Traefik) oder als Portainer-Stack (hinter vorhandenem Traefik)
  const WEGE = { script: ["Script", "Ein Befehl auf dem Server. Für einen eigenen Server, auf dem die Ports 80 und 443 frei sind; Docker und Traefik bringt er mit."],
    portainer: ["Portainer (Compose-Stack)", "Stack-Datei und Variablen für Portainer. Für einen Server, auf dem schon Docker, Portainer und Traefik laufen."] };
  const weg = (r) => WEG[r.id] || "script";
  function wahl(r) {
    return `<div><b>Installationsart</b></div>${Object.entries(WEGE).map(([w, [name, text]]) =>
      `<div><label class="check"><input type="radio" name="rand-weg-${r.id}" value="${w}" data-rand-weg ${weg(r) === w ? "checked" : ""}> <span>${name} <span class="muted">${text}</span></span></label></div>`).join("")}`;
  }

  // Stack-Datei dieser Version von GitHub; scheitert das, bleibt der Link
  async function stack_holen(r) {
    const url = PORTAINER[r.id] && PORTAINER[r.id].stack;
    if (!url || STACK[url]) return;
    STACK[url] = { laedt: true };
    try {
      const a = await fetch(url, { credentials: "omit", referrerPolicy: "no-referrer" });
      if (!a.ok) throw new Error(a.status);
      STACK[url] = { text: await a.text() };
    } catch (e) { STACK[url] = { fehler: true }; }
    zeigen();
  }

  function anleitung(r, knopf) {
    const p = PORTAINER[r.id], port = esc(r.proxy_adresse.includes(":") ? r.proxy_adresse.split(":")[1] : "51820");
    const ports = `<div class="hint">Der Code gilt einmal. Auf dem Server muss UDP ${port} von der Zentrale aus erreichbar sein,
      von überall UDP und TCP 5060, TCP 5061, UDP 40000–40199 sowie TCP 80 und 443. Für das VPN der Cisco-Telefone außerdem TCP 4433 und UDP 443.</div>`;
    if (weg(r) === "script" || !p) {
      return `<div class="geraet"><input class="mono" readonly value="${esc(KOPPLUNG[r.id])}" style="flex:1;min-width:260px" onclick="this.select()">${knopf("kopieren", "Befehl kopieren")}</div>
        <div class="hint">Auf dem Server als root ausführen.</div>${ports}`;
    }
    const st = STACK[p.stack] || { laedt: true };
    return `<div class="hint">1. In Portainer „Add stack“ → „Web editor“, Name <span class="mono">telrise-rand</span>, diese Stack-Datei einfügen:</div>
      ${st.text ? `<textarea class="mono" readonly rows="8" style="width:100%" onclick="this.select()">${esc(st.text)}</textarea>
          <div class="actions">${knopf("kopieren-stack", "Stack-Datei kopieren")}</div>`
        : st.laedt ? '<div class="muted">Stack-Datei wird geladen …</div>'
        : `<div class="hint">Die Stack-Datei ließ sich nicht laden. <a href="${esc(p.stack)}" target="_blank" rel="noopener">Auf GitHub öffnen</a> und den Inhalt kopieren.</div>`}
      <div class="hint">2. Unter „Environment variables“ → „Advanced mode“ diese Variablen einfügen:</div>
      <textarea class="mono" readonly rows="4" style="width:100%" onclick="this.select()">${esc(p.variablen)}</textarea>
      ${/^RAND_HOST=$/m.test(p.variablen) ? '<div class="hint">RAND_HOST ist leer, weil die Zentrale noch kein Zertifikat hat: den öffentlichen Namen des SIP-Gateways eintragen.</div>' : ""}
      <div class="actions">${knopf("kopieren-portainer", "Variablen kopieren")}</div>
      <div class="hint">3. „Deploy the stack“. Der Proxy koppelt sich dann selbst.</div>${ports}`;
  }

  const karten = () => [...document.querySelectorAll("[data-rand-karte]")];

  function zeigen() {
    const alle = rands();
    const soll = !alle.length ? ["neu"] : [...alle.map(r => String(r.id)), ...(alle.length === 1 ? ["neu"] : [])];
    karten().filter(k => k !== erste && !soll.includes(k.dataset.randKarte)).forEach(k => k.remove());
    erste.dataset.randKarte = soll[0];
    soll.forEach((id, i) => {
      let k = i ? karten().find(x => x !== erste && x.dataset.randKarte === id) : erste;
      if (!k) {
        k = document.createElement("section");
        k.className = "card";
        k.dataset.randKarte = id;
        erste.parentNode.append(k);
        verdrahten(k);
      }
      karte_zeigen(k, alle[i] || null, i, alle);
    });
  }

  const RESERVE_HINWEIS = `<div class="hint">Ein zweiter Proxy als Reserve, am besten bei einem anderen Anbieter oder an einem anderen Internetanschluss.
    Apps nehmen beide gleichzeitig an, die Leitungen meldet immer nur einer beim Anbieter an. Antwortet der Proxy, der sie hält, nicht mehr,
    meldet der andere sie an (nach etwa 1 bis 5 Minuten, laufende Gespräche über den ausgefallenen brechen ab). Ist der erste 5 Minuten wieder da, bekommt er sie zurück.<br>
    Dafür braucht der Name des SIP-Gateways im DNS zwei A-Einträge, je einen auf jeden Proxy. Sonst finden die Apps den zweiten nicht.
    Ruft der Anbieter nur eine fest eingetragene Adresse an, beide Adressen dort eintragen.</div>`;

  function karte_zeigen(karte, r, nr, alle) {
    const meldung = r && MELDUNG[r.id];
    const meld = meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : "";
    const titel = alle.length < 2 && !nr ? "Proxy" : nr ? "Reserve-Proxy" : "Erster Proxy";
    const hinweis = nr ? RESERVE_HINWEIS : `<div class="hint">Ein Rechner draußen mit fester Adresse (z. B. ein kleiner Server im Rechenzentrum). Apps und Leitungen
      erreichen die Anlage über ihn; die Zentrale verbindet sich zu ihm, sie braucht dafür keine Portweiterleitung. Ist die Zentrale weg,
      nehmen die Apps über den Proxy weiter Anrufe an (Notbetrieb).</div>`;
    if (!r) {
      if (nr && !NEU) {
        karte.innerHTML = `<h2>Reserve-Proxy</h2><div class="body">${hinweis}
          <div class="actions"><button class="small" type="button" data-rand="zweiter">Zweiten Proxy hinzufügen</button></div></div>`;
        return;
      }
      karte.innerHTML = `<h2>${titel}</h2><div class="body">${hinweis}
        <form data-rand="anlegen" autocomplete="off"><div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${nr ? "Reserve" : "Internet"}"></div>
          <div><label>Adresse des Proxys</label><input name="proxy_adresse" class="mono" required maxlength="259" placeholder="proxy${nr ? "2" : ""}.example.de"></div>
          <div><label>Öffentliche IP-Adresse</label><input name="oeffentlich" class="mono" maxlength="15" placeholder="leer = Proxy hat selbst eine"></div></div>
          <div class="hint">IPv4-Adresse oder DNS-Name, optional mit :Port (Standard 51820, UDP am Proxy).${nr ? " Hier den eigenen Namen dieses Proxys eintragen, nicht den gemeinsamen Namen des SIP-Gateways." : ""}</div>${OEFF_HINWEIS}
          <div class="actions"><button class="primary" type="submit">Proxy anlegen</button></div><div class="msg"></div></form></div>`;
      return;
    }
    const ZUSTAND_R = ZUSTAND[r.id], KOPPLUNG_R = KOPPLUNG[r.id];
    const rzz = ZUSTAND_R && ZUSTAND_R.rand || {};
    const rolle = !rzz.paar ? "" : rzz.krank ? badge("bad", "antwortet nicht")
      : rzz.aktiv ? badge("ok", "hält die Leitungen") : rzz.halter ? badge("warn", "übernimmt die Leitungen wieder") : badge("neutral", "Reserve");
    const leitungen = D.leitungen.filter(l => l.standort === alle[0].id);
    const lz = Object.fromEntries((rzz.leitungen || []).map(x => [x.id, x]));
    const knopf = (art, text, cls = "small") => `<button class="${cls}" type="button" data-rand="${art}">${text}</button>`;
    let kopplung;
    if (r.proxy) {
      const z = ZUSTAND_R;
      const rz = z && z.rand || {};
      const nb = rz.notbetrieb === true ? badge("bad", "Proxy im Notbetrieb") : rz.notbetrieb === false ? badge("ok", "kein Notbetrieb")
        : badge("", "Notbetrieb unbekannt");
      kopplung = `<div>${rolle} ${tunnel(z)} ${nb} <span class="mono">${esc(r.wg_ip || "")}</span></div>
        ${z && rz.adressen === false ? '<div class="hint">Die Zentrale hat noch kein Zertifikat mit öffentlichem Namen: Apps und Leitungen gehen über den Proxy, Anrufe an Adressen (name@domain) nicht.</div>' : ""}
        <div class="muted">${z ? `Abruf ${z.abruf === "nie" ? "noch nie" : esc(z.zuletzt || "")}${z.abruf === "alt" ? " (zu alt)" : ""}` : r.zuletzt ? `Abruf ${esc(r.zuletzt)}` : "noch kein Abruf"}</div>
        <div class="actions">${knopf("entkoppeln", "Entkoppeln", "small danger")}</div>`;
    } else if (r.kopplung_bis && r.kopplung_bis * 1000 > Date.now()) {
      kopplung = `<div class="muted">Code gültig bis ${uhrzeit(r.kopplung_bis)}</div>
        ${KOPPLUNG_R ? wahl(r) + anleitung(r, knopf) : ""}
        <div class="actions">${knopf("verwerfen", "Verwerfen")}</div>`;
    } else {
      kopplung = AGENT ? `${wahl(r)}<div class="actions">${knopf("koppeln", "Proxy koppeln", "primary")}</div>`
        : '<div class="muted">Koppeln geht nur in der Installation (mit Dienste-Agent).</div>';
    }
    const leitungsteil = () => `<h3>Leitungen am Proxy</h3>
      ${leitungen.length ? `<ul>${leitungen.map(l => `<li>${esc(l.name)} <span class="muted mono">${esc(l.host)}</span>
          ${r.proxy && lz[l.id] && (!rzz.paar || rzz.halter || l.mehrfach) ? anbieter(lz[l.id]) : ""}
          ${l.mehrfach ? badge("neutral", "Mehrfachanmeldung") : ""}${l.ersatz ? badge("neutral", "Ersatz Zentrale") : ""}${l.reserve ? badge("neutral", "Reserve") : ""}</li>`).join("")}</ul>`
        : '<div class="muted">Noch keine. Im Tab Anlage bei einer Leitung als Ort den Proxy wählen.</div>'}
      <div class="hint">Leitungen am Proxy meldet der Proxy beim Anbieter an. Mit „Ersatz Zentrale“ meldet der Proxy
        die Leitung 5 Minuten nach dem Ausfall des Tunnels ab, die Zentrale meldet sie erst danach selbst an (etwa 6½ bis 8½ Minuten nach
        dem Ausfall; sie bemerkt ihn erst, wenn der letzte Handshake 3 Minuten zurückliegt). Dazwischen ist die Leitung etwa 1½ bis
        3½ Minuten bei niemandem angemeldet – mit Absicht, damit sie nie doppelt angemeldet ist. Nach 5 Minuten stabilem Tunnel gibt die
        Zentrale sie zurück. Mit Mehrfachanmeldung sind alle Proxys und die Zentrale dauernd angemeldet, ohne Lücke. Eine Reserveleitung lässt bei Anrufen alle Geräte aller Anschlüsse klingeln.</div>`;
    karte.innerHTML = `<h2>${titel}</h2><div class="body">${hinweis}
      <form data-rand="speichern" autocomplete="off"><div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${esc(r.name)}"></div>
        <div><label>Adresse des Proxys</label><input name="proxy_adresse" class="mono" required maxlength="259" value="${esc(r.proxy_adresse || "")}"></div>
          <div><label>Öffentliche IP-Adresse</label><input name="oeffentlich" class="mono" maxlength="15" placeholder="leer = Proxy hat selbst eine" value="${esc(r.oeffentlich || "")}"></div></div>
        ${OEFF_HINWEIS}
        ${!nr && leitungen.length ? `<div class="row"><div><label>Notrufleitung (110 und 112 im Notbetrieb)</label><select name="notruf_leitung">
            <option value="">nicht gewählt</option>${leitungen.map(l => `<option value="${l.id}"${l.id === r.notruf_leitung ? " selected" : ""}>${esc(l.name)}</option>`).join("")}</select></div>
          <div class="hint">Im Notbetrieb wählen Apps 110 und 112 über diese Leitung am Proxy. Die Leitstelle richtet sich nach dem Anschluss der Leitung.</div></div>` : ""}
        <div class="actions"><button class="primary" type="submit">Speichern</button>${r.proxy || (r.kopplung_bis && r.kopplung_bis * 1000 > Date.now()) ? "" : knopf("loeschen", "Löschen", "small danger")}</div>
        <div class="msg"></div></form>
      <h3>Kopplung</h3>${kopplung}${meld}
      ${r.proxy ? updates(ZUSTAND_R) : ""}
      ${nr ? "" : leitungsteil()}</div>`;
  }

  function verdrahten(karte) {
  const eigener = () => rands().find(x => String(x.id) === karte.dataset.randKarte);
  karte.addEventListener("submit", async (e) => {
    const f = e.target.closest("form[data-rand]");
    if (!f) return;
    e.preventDefault();
    const r = eigener(), btn = f.querySelector("button[type=submit]");
    const b = { name: f.elements.name.value, proxy_adresse: f.elements.proxy_adresse.value.trim(),
      oeffentlich: f.elements.oeffentlich.value.trim(), ...(r ? {} : { art: "rand", neu: true }),
      ...(f.elements.notruf_leitung ? { notruf_leitung: f.elements.notruf_leitung.value ? Number(f.elements.notruf_leitung.value) : null } : {}) };
    if (r && r.proxy && b.oeffentlich !== (r.oeffentlich || "")
        && !confirm("Der Proxy startet mit der neuen öffentlichen Adresse neu: laufende Gespräche über ihn brechen ab. Fortfahren?")) return;
    btn.disabled = true;
    const j = await api(`/api/anlage/standort/${r ? r.id : "neu"}`, { method: "PUT", body: JSON.stringify(b) });
    btn.disabled = false;
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    if (r) delete MELDUNG[r.id]; else NEU = false;
    await laden();
    if (window.anlageLaden) window.anlageLaden();
  });

  karte.addEventListener("click", async (e) => {
    const k = e.target.closest("button[data-rand]");
    if (!k || k.type === "submit") return;
    const art = k.dataset.rand;
    if (art === "zweiter") { NEU = true; return zeigen(); }
    const r = eigener(), basis = `/api/anlage/standort/${r.id}`;
    delete MELDUNG[r.id];
    if (art === "kopieren") { k.textContent = await kopieren(KOPPLUNG[r.id]) ? "Kopiert" : "Bitte markieren"; return; }
    if (art === "kopieren-portainer") { k.textContent = await kopieren(PORTAINER[r.id].variablen) ? "Kopiert" : "Bitte markieren"; return; }
    if (art === "kopieren-stack") { k.textContent = await kopieren(STACK[PORTAINER[r.id].stack].text) ? "Kopiert" : "Bitte markieren"; return; }
    if (art === "update-jetzt") {
      if (!confirm("Proxy jetzt aktualisieren? Laufende Gespräche über ihn brechen ab.")) return;
      const j = await api(basis + "/update", { method: "PUT", body: JSON.stringify({ jetzt: true }) });
      MELDUNG[r.id] = j.ok ? { ok: true, text: "Der Proxy beginnt binnen etwa 2 Minuten mit dem Update." } : { ok: false, text: j.error || "Fehler" };
      return laden();
    }
    if (art === "verwerfen") { await api(basis + "/kopplung", { method: "DELETE" }); delete KOPPLUNG[r.id]; return laden(); }
    if (art === "entkoppeln") {
      if (!confirm((rands().filter(x => x.proxy).length > 1 ? "Apps und Leitungen laufen dann nur noch über den anderen Proxy." : "Apps und Leitungen über den Proxy sind dann nicht erreichbar, bis er neu gekoppelt ist.") + "\n\n" + NEUSTART)) return;
      const j = await api(basis + "/proxy", { method: "DELETE" });
      if (!j.ok) MELDUNG[r.id] = { ok: false, text: j.error || "Fehler" };
      return laden();
    }
    if (art === "loeschen") {
      if (!confirm(rands().length > 1 ? "Diesen Proxy löschen? Leitungen am Proxy bleiben und laufen über den anderen." : "Proxy löschen?")) return;
      const j = await api(basis, { method: "DELETE" });
      if (!j.ok) MELDUNG[r.id] = { ok: false, text: j.error || "Fehler" };
      await laden();
      if (window.anlageLaden) window.anlageLaden();
      return;
    }
    // koppeln: Einmalcode, bei ausgeschaltetem Tunnel erst nach Rückfrage (Agent schaltet STANDORTE ein)
    if (!confirm("Proxy koppeln? " + NEUSTART)) return;
    k.disabled = true;
    let j = await api(basis + "/kopplung", { method: "POST", body: "{}" });
    if (!j.ok && j.bestaetigen) {
      if (!confirm([].concat(j.bestaetigen).join("\n\n") + "\n\nTrotzdem fortfahren?")) { k.disabled = false; return; }
      j = await api(basis + "/kopplung", { method: "POST", body: JSON.stringify({ bestaetigt: true }) });
    }
    if (!j.ok) {
      MELDUNG[r.id] = { ok: false, text: (j.error || "Fehler") + (j.auftrag ? " Der Tunnel wird eingeschaltet, danach noch einmal koppeln." : "") };
      return laden();
    }
    KOPPLUNG[r.id] = j.befehl;
    PORTAINER[r.id] = j.portainer || null;
    if (weg(r) === "portainer") stack_holen(r);
    if (j.auftrag) MELDUNG[r.id] = { ok: true, text: "Der Tunnel wird eingeschaltet, Kamailio und rtpengine starten neu." };
    await laden();
  });

  karte.addEventListener("change", async (e) => {
    if (e.target.matches("[data-rand-weg]")) {
      const r = eigener();
      WEG[r.id] = e.target.value;
      if (WEG[r.id] === "portainer") stack_holen(r);
      return zeigen();
    }
    if (!e.target.matches("[data-rand-auto], [data-rand-push]")) return;
    const j = await api(`/api/anlage/standort/${eigener().id}/update`, { method: "PUT",
      body: JSON.stringify(e.target.matches("[data-rand-push]") ? { push: e.target.checked } : { auto: e.target.checked }) });
    MELDUNG[eigener().id] = j.ok ? null : { ok: false, text: j.error || "Fehler" };
    await laden();
  });
  }
  erste.dataset.randKarte = "neu";
  verdrahten(erste);

  addEventListener("hashchange", () => { if (location.hash === "#rand") laden(); });
  addEventListener("load", laden);     // umgebung.js ist erst danach da (Agent erkennen)
  setInterval(() => { if (location.hash === "#rand" && !NEU && !karten().some(k => k.querySelector("input:focus:not([type=radio])"))) laden(); }, 30000);
})();
