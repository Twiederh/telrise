// Tab „Rand-Proxy“ (Betrieb ohne CME, static/anlage.html): der eine Rand-Proxy der Installation (Standort der Art rand).
// Er steht draußen mit fester Adresse, die Zentrale verbindet sich zu ihm (Tunnel), Apps und Leitungen erreichen die
// Anlage über ihn. Anlegen, Adresse, Koppeln/Verwerfen/Entkoppeln wie die Karte „Standorte“ (gleiche Endpunkte,
// standort_proxy.py), Zustand aus /api/anlage/standorte/status. Leitungen am Rand legt man im Tab Anlage an (Ort „Rand“).
// Benutzt die Helfer aus anlage.js (api, esc, badge, showMsg) und kopieren aus phoneapp.js.
(() => {
  const karte = document.getElementById("rand-card");
  if (!karte) return;
  let D = null, ZUSTAND = null, KOPPLUNG = null, PORTAINER = null, MELDUNG = null, AGENT = false, laeuft = false;
  const uhrzeit = (t) => new Date(t * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const rand = () => (D && D.standorte || []).find(s => s.art === "rand");

  async function laden() {
    if (laeuft) return;
    laeuft = true;
    try {
      const j = await api("/api/anlage");
      if (!j.ok) { karte.innerHTML = `<h2>Proxy</h2><div class="body"><div class="msg bad">${esc(j.error || "Fehler beim Laden")}</div></div>`; return; }
      D = j;
      const r = rand();
      if (window.UMGEBUNG && !AGENT) AGENT = !!(await window.UMGEBUNG.laden());
      ZUSTAND = null;
      if (r && r.proxy) {
        const z = await api("/api/anlage/standorte/status");
        ZUSTAND = z.ok ? (z.standorte || []).find(x => x.id === r.id) || null : null;
      }
      // gemerkter Befehl nur, solange der Server den Code als offen meldet
      if (KOPPLUNG && (!r || r.proxy || !(r.kopplung_bis && r.kopplung_bis * 1000 > Date.now()))) KOPPLUNG = null;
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
      <label class="check"><input type="checkbox" data-rand-auto ${u.auto ? "checked" : ""}> Proxy automatisch aktualisieren</label>
      <div class="hint">Der Proxy übernimmt die Version der Zentrale, etwa 10 Minuten nach ihrem Update und erst, wenn niemand über ihn
        telefoniert. Dabei ist er ungefähr eine halbe Minute nicht erreichbar. Läuft die neue Version nicht, geht er auf die vorige zurück.</div>
      ${alt ? '<div class="actions"><button class="small" type="button" data-rand="update-jetzt">Jetzt aktualisieren</button></div>' : ""}`;
  }

  function zeigen() {
    const r = rand();
    const meld = MELDUNG ? `<div class="msg ${MELDUNG.ok ? "ok" : "bad"}">${esc(MELDUNG.text)}</div>` : "";
    const hinweis = `<div class="hint">Ein Rechner draußen mit fester Adresse (z. B. ein kleiner Server im Rechenzentrum). Apps und Leitungen
      erreichen die Anlage über ihn; die Zentrale verbindet sich zu ihm, sie braucht dafür keine Portweiterleitung. Ist die Zentrale weg,
      nehmen die Apps über den Proxy weiter Anrufe an (Notbetrieb). Höchstens ein Proxy je Anlage.</div>`;
    if (!r) {
      karte.innerHTML = `<h2>Proxy</h2><div class="body">${hinweis}
        <form data-rand="anlegen" autocomplete="off"><div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="Internet"></div>
          <div><label>Adresse des Proxys</label><input name="proxy_adresse" class="mono" required maxlength="259" placeholder="proxy.example.de"></div>
          <div><label>Öffentliche IP-Adresse</label><input name="oeffentlich" class="mono" maxlength="15" placeholder="leer = Proxy hat selbst eine"></div></div>
          <div class="hint">IPv4-Adresse oder DNS-Name, optional mit :Port (Standard 51820, UDP am Proxy).</div>${OEFF_HINWEIS}
          <div class="actions"><button class="primary" type="submit">Proxy anlegen</button></div><div class="msg"></div></form></div>`;
      return;
    }
    const leitungen = D.leitungen.filter(l => l.standort === r.id);
    const lz = Object.fromEntries(((ZUSTAND && ZUSTAND.rand && ZUSTAND.rand.leitungen) || []).map(x => [x.id, x]));
    const knopf = (art, text, cls = "small") => `<button class="${cls}" type="button" data-rand="${art}">${text}</button>`;
    let kopplung;
    if (r.proxy) {
      const z = ZUSTAND;
      const rz = z && z.rand || {};
      const nb = rz.notbetrieb === true ? badge("bad", "Proxy im Notbetrieb") : rz.notbetrieb === false ? badge("ok", "kein Notbetrieb")
        : badge("", "Notbetrieb unbekannt");
      kopplung = `<div>${tunnel(z)} ${nb} <span class="mono">${esc(r.wg_ip || "")}</span></div>
        ${z && rz.adressen === false ? '<div class="hint">Die Zentrale hat noch kein Zertifikat mit öffentlichem Namen: Apps und Leitungen gehen über den Proxy, Anrufe an Adressen (name@domain) nicht.</div>' : ""}
        <div class="muted">${z ? `Abruf ${z.abruf === "nie" ? "noch nie" : esc(z.zuletzt || "")}${z.abruf === "alt" ? " (zu alt)" : ""}` : r.zuletzt ? `Abruf ${esc(r.zuletzt)}` : "noch kein Abruf"}</div>
        <div class="actions">${knopf("entkoppeln", "Entkoppeln", "small danger")}</div>`;
    } else if (r.kopplung_bis && r.kopplung_bis * 1000 > Date.now()) {
      kopplung = `<div class="muted">Code gültig bis ${uhrzeit(r.kopplung_bis)}</div>
        ${KOPPLUNG ? `<div class="geraet"><input class="mono" readonly value="${esc(KOPPLUNG)}" style="flex:1;min-width:260px" onclick="this.select()">${knopf("kopieren", "Kopieren")}</div>
          <div class="hint">Auf dem Proxy als root ausführen. Der Code gilt einmal. Dort muss UDP
            ${esc(r.proxy_adresse.includes(":") ? r.proxy_adresse.split(":")[1] : "51820")} von der Zentrale aus erreichbar sein.</div>
          ${PORTAINER ? `<details data-portainer ${PORTAINER.offen ? "open" : ""}><summary>Oder mit Portainer (Server mit vorhandenem Traefik)</summary>
            <div class="hint">In Portainer „Add stack“ → „Web editor“, den Inhalt der <a href="${esc(PORTAINER.stack)}" target="_blank" rel="noopener">Stack-Datei</a>
              einfügen. Unter „Environment variables“ → „Advanced mode“ diese Variablen einfügen und „Deploy the stack“. Der Proxy koppelt sich dann selbst.</div>
            <textarea class="mono" readonly rows="4" style="width:100%" onclick="this.select()">${esc(PORTAINER.variablen)}</textarea>
            ${/^RAND_HOST=$/m.test(PORTAINER.variablen) ? '<div class="hint">RAND_HOST ist leer, weil die Zentrale noch kein Zertifikat hat: den öffentlichen Namen des SIP-Gateways eintragen.</div>' : ""}
            <div class="actions">${knopf("kopieren-portainer", "Variablen kopieren")}</div></details>` : ""}` : ""}
        <div class="actions">${knopf("verwerfen", "Verwerfen")}</div>`;
    } else {
      kopplung = AGENT ? `<div class="actions">${knopf("koppeln", "Proxy koppeln", "primary")}</div>`
        : '<div class="muted">Koppeln geht nur in der Installation (mit Dienste-Agent).</div>';
    }
    karte.innerHTML = `<h2>Proxy</h2><div class="body">${hinweis}
      <form data-rand="speichern" autocomplete="off"><div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${esc(r.name)}"></div>
        <div><label>Adresse des Proxys</label><input name="proxy_adresse" class="mono" required maxlength="259" value="${esc(r.proxy_adresse || "")}"></div>
          <div><label>Öffentliche IP-Adresse</label><input name="oeffentlich" class="mono" maxlength="15" placeholder="leer = Proxy hat selbst eine" value="${esc(r.oeffentlich || "")}"></div></div>
        ${OEFF_HINWEIS}
        <div class="actions"><button class="primary" type="submit">Speichern</button>${r.proxy || (r.kopplung_bis && r.kopplung_bis * 1000 > Date.now()) ? "" : knopf("loeschen", "Löschen", "small danger")}</div>
        <div class="msg"></div></form>
      <h3>Kopplung</h3>${kopplung}${meld}
      ${r.proxy ? updates(ZUSTAND) : ""}
      <h3>Leitungen am Proxy</h3>
      ${leitungen.length ? `<ul>${leitungen.map(l => `<li>${esc(l.name)} <span class="muted mono">${esc(l.host)}</span>
          ${r.proxy && lz[l.id] ? anbieter(lz[l.id]) : ""}
          ${l.mehrfach ? badge("neutral", "Mehrfachanmeldung") : ""}${l.ersatz ? badge("neutral", "Ersatz Zentrale") : ""}${l.reserve ? badge("neutral", "Reserve") : ""}</li>`).join("")}</ul>`
        : '<div class="muted">Noch keine. Im Tab Anlage bei einer Leitung als Ort den Proxy wählen.</div>'}
      <div class="hint">Leitungen am Proxy meldet der Proxy beim Anbieter an. Mit „Ersatz Zentrale“ meldet der Proxy
        die Leitung 5 Minuten nach dem Ausfall des Tunnels ab, die Zentrale meldet sie erst danach selbst an (etwa 6½ bis 8½ Minuten nach
        dem Ausfall; sie bemerkt ihn erst, wenn der letzte Handshake 3 Minuten zurückliegt). Dazwischen ist die Leitung etwa 1½ bis
        3½ Minuten bei niemandem angemeldet – mit Absicht, damit sie nie doppelt angemeldet ist. Nach 5 Minuten stabilem Tunnel gibt die
        Zentrale sie zurück. Mit Mehrfachanmeldung ist die Zentrale dauernd mit angemeldet, ohne Lücke. Eine Reserveleitung lässt bei Anrufen alle Geräte aller Anschlüsse klingeln.</div></div>`;
  }

  karte.addEventListener("submit", async (e) => {
    const f = e.target.closest("form[data-rand]");
    if (!f) return;
    e.preventDefault();
    const r = rand(), btn = f.querySelector("button[type=submit]");
    const b = { name: f.elements.name.value, proxy_adresse: f.elements.proxy_adresse.value.trim(),
      oeffentlich: f.elements.oeffentlich.value.trim(), ...(r ? {} : { art: "rand", neu: true }) };
    if (r && r.proxy && b.oeffentlich !== (r.oeffentlich || "")
        && !confirm("Der Proxy startet mit der neuen öffentlichen Adresse neu: laufende Gespräche über ihn brechen ab. Fortfahren?")) return;
    btn.disabled = true;
    const j = await api(`/api/anlage/standort/${r ? r.id : "neu"}`, { method: "PUT", body: JSON.stringify(b) });
    btn.disabled = false;
    if (!j.ok) { showMsg(f.querySelector(".msg"), false, j.error || "Fehler"); return; }
    MELDUNG = null;
    await laden();
    if (window.anlageLaden) window.anlageLaden();
  });

  karte.addEventListener("click", async (e) => {
    const k = e.target.closest("button[data-rand]");
    if (!k || k.type === "submit") return;
    const r = rand(), art = k.dataset.rand, basis = `/api/anlage/standort/${r.id}`;
    MELDUNG = null;
    if (art === "kopieren") { k.textContent = await kopieren(KOPPLUNG) ? "Kopiert" : "Bitte markieren"; return; }
    if (art === "kopieren-portainer") { k.textContent = await kopieren(PORTAINER.variablen) ? "Kopiert" : "Bitte markieren"; return; }
    if (art === "update-jetzt") {
      if (!confirm("Proxy jetzt aktualisieren? Laufende Gespräche über ihn brechen ab.")) return;
      const j = await api(basis + "/update", { method: "PUT", body: JSON.stringify({ jetzt: true }) });
      MELDUNG = j.ok ? { ok: true, text: "Der Proxy beginnt binnen etwa 2 Minuten mit dem Update." } : { ok: false, text: j.error || "Fehler" };
      return laden();
    }
    if (art === "verwerfen") { await api(basis + "/kopplung", { method: "DELETE" }); KOPPLUNG = null; return laden(); }
    if (art === "entkoppeln") {
      if (!confirm("Apps und Leitungen über den Proxy sind dann nicht erreichbar, bis er neu gekoppelt ist.\n\n" + NEUSTART)) return;
      const j = await api(basis + "/proxy", { method: "DELETE" });
      if (!j.ok) MELDUNG = { ok: false, text: j.error || "Fehler" };
      return laden();
    }
    if (art === "loeschen") {
      if (!confirm("Proxy löschen?")) return;
      const j = await api(basis, { method: "DELETE" });
      if (!j.ok) MELDUNG = { ok: false, text: j.error || "Fehler" };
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
      MELDUNG = { ok: false, text: (j.error || "Fehler") + (j.auftrag ? " Der Tunnel wird eingeschaltet, danach noch einmal koppeln." : "") };
      return laden();
    }
    KOPPLUNG = j.befehl;
    PORTAINER = j.portainer || null;
    if (j.auftrag) MELDUNG = { ok: true, text: "Der Tunnel wird eingeschaltet, Kamailio und rtpengine starten neu." };
    await laden();
  });

  karte.addEventListener("change", async (e) => {
    if (!e.target.matches("[data-rand-auto]")) return;
    const j = await api(`/api/anlage/standort/${rand().id}/update`, { method: "PUT", body: JSON.stringify({ auto: e.target.checked }) });
    MELDUNG = j.ok ? null : { ok: false, text: j.error || "Fehler" };
    await laden();
  });

  // Aufgeklapptes bleibt beim Auffrischen offen
  karte.addEventListener("toggle", (e) => { if (PORTAINER && e.target.matches("details[data-portainer]")) PORTAINER.offen = e.target.open; }, true);

  addEventListener("hashchange", () => { if (location.hash === "#rand") laden(); });
  addEventListener("load", laden);     // umgebung.js ist erst danach da (Agent erkennen)
  setInterval(() => { if (location.hash === "#rand" && !karte.querySelector("input:focus")) laden(); }, 30000);
})();
