// Tab „Redundanz“ (nur ohne CME): zwei Server, der in Bereitschaft spiegelt den aktiven.
// Server: redundanz.py (/api/redundanz…). Helfer aus anlage.js ($, esc, api, badge).
(() => {
  const karte = document.getElementById("redundanz-card");
  if (!karte) return;
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "medium" }) : "–";
  const holen = async (pfad, opt) => { const r = await api(pfad, opt); if (r.ok === false) throw new Error(r.error || "Fehler"); return r; };
  const post = (pfad, d = {}) => holen(`/api/redundanz/${pfad}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(d) });
  let D = null, code = null, meldung = null, beschaeftigt = false;

  // Auf jeder Seite der Anlage sichtbar: Änderungen nimmt nur der aktive Server an
  function banner() {
    let b = document.getElementById("redundanz-banner");
    const an = D && D.gekoppelt && (!D.aktiv || D.unbestaetigt);
    if (!an) { if (b) { b.remove(); abgelehntes(); } return; }
    if (!b) {
      b = document.createElement("div");
      b.id = "redundanz-banner"; b.setAttribute("role", "alert");
      document.querySelector("header").append(b);
    }
    b.innerHTML = D.unbestaetigt ? `Weder der andere Server noch der Proxy ist erreichbar. Änderungen sind gesperrt, bis einer der beiden
      wieder antwortet. Telefonieren geht weiter.` : `⚠ Dieser Server ist in Bereitschaft (nicht aktiv): Einstellungen lassen sich hier nicht ändern.
      Bitte am <a href="${esc(D.partner_web || "http://" + D.partner)}/">aktiven Server ${esc(D.partner_name || D.partner)}</a> ändern.`;
  }

  // Wieder aktiv: Meldungen über hier abgelehnte Änderungen (redundanz.sperrtext, sie nennen die Adresse des anderen) sind überholt
  function abgelehntes() {
    const adresse = (D.partner_web || "http://" + D.partner) + "/";
    document.querySelectorAll(".msg.bad").forEach(m => { if (!karte.contains(m) && m.textContent.trim().endsWith(adresse)) { m.textContent = ""; m.className = "msg"; } });
    if (meldung && !meldung.ok && meldung.text.endsWith(adresse)) meldung = null;
  }

  function ohne() {
    const offen = D.rolle === "haupt" && D.code_bis * 1000 > Date.now();
    return `<h2>Zweiter Server</h2><div class="body">
      <p>Ein zweiter Server bekommt laufend alle Einstellungen und Cisco-Dateien. Fällt der Hauptserver aus oder wird er aktualisiert,
        meldet der zweite die Leitungen bei den Anbietern an. Telefone und Apps melden sich an beiden an.</p>
      ${D.rolle === "getrennt" ? `<div class="msg warn">Dieser Server war Zweitserver und ist entkoppelt. Er meldet die gespiegelten Leitungen nicht an,
        damit sie nicht doppelt angemeldet sind. <button type="button" class="small" data-r="allein">Leitungen hier anmelden</button></div>` : ""}</div>
      <h3>Dieser Server ist der Hauptserver</h3><div class="body">
        ${code ? `<p>Am zweiten Server als Befehl ausführen, gilt 30 Minuten. Er installiert Telrise, falls es dort noch fehlt, und koppelt ohne Anmeldung:</p>
          <pre class="mono" style="font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;user-select:all">${esc(code.befehl)}</pre>
          <div class="hint">Alle Einstellungen des zweiten Servers werden dabei ersetzt, auch Benutzer und Passwort.</div>
          <p>Oder diesen Schlüssel dort im Einrichtungsassistenten oder im Tab Redundanz eintragen:</p>
          <pre class="mono" style="font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;user-select:all">${esc(code.schluessel)}</pre>` : ""}
        ${offen && !code ? `<div class="hint">Ein Schlüssel gilt noch bis ${esc(zeit(D.code_bis))}. Ein neuer ersetzt ihn.</div>` : ""}
        <button type="button" data-r="code" ${beschaeftigt ? "disabled" : ""}>${code || offen ? "Neuen Schlüssel erzeugen" : "Schlüssel erzeugen"}</button></div>
      <h3>Dieser Server ist der Zweitserver</h3><div class="body">
        <div class="geraet"><input id="red-code" type="password" autocomplete="off" placeholder="Schlüssel vom Hauptserver" style="min-width:360px">
          <button type="button" class="primary" data-r="koppeln" ${beschaeftigt ? "disabled" : ""}>Koppeln</button></div>
        <div class="hint">Dabei werden alle Einstellungen dieses Servers durch die des Hauptservers ersetzt, auch Benutzer und Passwort.
          Vorher wird gesichert (Tab Einstellungen, Dienste und Updates).</div></div>`;
  }

  // Chats sowie Faxe und Aufnahmen: je eine Zeile wie bei den Voicemails
  const ABLAGE = {
    chat: { gleich: "Die Chats sind auf beiden Servern gleich.", offen: "Chats werden abgeglichen.", start: "Der Abgleich der Chats beginnt gleich.",
      alt: "Chats: Der andere Server kennt den Abgleich noch nicht. Bitte ihn aktualisieren.",
      fehler: "Die Chats lassen sich gerade nicht abgleichen, Grund im Protokoll von telrise." },
    ablage: { gleich: "Faxe und Aufnahmen sind auf beiden Servern gleich.", offen: "Faxe und Aufnahmen werden abgeglichen.",
      start: "Der Abgleich der Faxe und Aufnahmen beginnt gleich.",
      alt: "Faxe und Aufnahmen: Der andere Server kennt den Abgleich noch nicht. Bitte ihn aktualisieren.",
      fehler: "Faxe und Aufnahmen lassen sich gerade nicht abgleichen, Grund im Protokoll von telrise." } };
  function ablage(art, v) {
    if (!v || v.zustand === "weg") return "";
    return `<p>${esc(ABLAGE[art][v.zustand])}${v.zustand === "offen" && v.offen ? ` <span class="muted">Noch offen: ${v.offen}.</span>` : ""}</p>
      ${v.voll ? `<div class="msg warn">Auf diesem Server ist zu wenig Platz auf der Platte: Faxe und Aufnahmen des anderen fehlen hier noch.</div>` : ""}`;
  }

  function voicemail(v) {
    if (!v || v.zustand === "weg") return "";
    const text = { gleich: "Die Voicemails sind auf beiden Servern gleich.", offen: "Voicemails werden abgeglichen.", start: "Der Abgleich der Voicemails beginnt gleich.",
      alt: "Voicemails: Der andere Server kennt den Abgleich noch nicht. Bitte ihn aktualisieren.",
      fehler: "Die Voicemails lassen sich gerade nicht abgleichen, Grund im Protokoll von telrise." }[v.zustand];
    return `<p>${esc(text)}${v.zustand === "offen" && v.offen ? ` <span class="muted">Noch offen: ${v.offen}.</span>` : ""}</p>
      ${v.voll ? `<div class="msg warn">Ein Postfach ist voll (100 Nachrichten je Ordner). Bis dort etwas gelöscht ist, fehlen Nachrichten auf einem der Server.</div>` : ""}`;
  }

  // Welcher Server die neuere Version hat, soweit telrise es weiß (Versionsliste des Dienste-Agenten)
  function versionen() {
    const v = D.versionen, haupt = D.rolle === "haupt";
    if (!v) return "Die Server laufen mit verschiedenen Versionen. Bitte beide auf denselben Stand bringen.";
    const [h, z] = haupt ? [v.hier, v.dort] : [v.dort, v.hier];
    if (!v.neuer) return `Die Server laufen mit verschiedenen Versionen: Hauptserver ${h}, Zweitserver ${z}. Bitte beide auf denselben Stand bringen.`;
    const hauptNeuer = (v.neuer === "hier") === haupt;
    if (v.aktuell) return hauptNeuer
      ? `Verschiedene Versionen: Der Hauptserver hat die aktuelle Version (${h}), der Zweitserver noch eine ältere (${z}). Bitte den Zweitserver aktualisieren.`
      : `Verschiedene Versionen: Der Zweitserver hat die aktuelle Version (${z}), der Hauptserver noch eine ältere (${h}). Bitte den Hauptserver aktualisieren.`;
    return hauptNeuer
      ? `Verschiedene Versionen: Der Hauptserver hat die neuere (${h}), der Zweitserver die ältere (${z}). Die aktuelle Version hat keiner von beiden, bitte beide aktualisieren.`
      : `Verschiedene Versionen: Der Zweitserver hat die neuere (${z}), der Hauptserver die ältere (${h}). Die aktuelle Version hat keiner von beiden, bitte beide aktualisieren.`;
  }

  function zertifikat(g) {
    if (!g) return "";
    if (g.zertifikat_laeuft) return `<p>Das Zertifikat des Zweitservers wird ausgestellt.</p>`;
    const offen = (g.zertifikat_offen || []).join(", ");
    return offen && !g.fehler.length ? `<p>Das Zertifikat des Zweitservers für ${esc(offen)} steht noch aus, es wird gleich ausgestellt.</p>` : "";
  }

  // Module, die der Zweitserver noch übernimmt. Solange er selbst aktiv ist, wartet er damit
  function module(g) {
    const offen = ((g || {}).module_offen || []).join(", ");
    if (!offen || g.fehler.length) return "";
    const zweitAktiv = D.rolle === "haupt" ? D.partner_aktiv : D.aktiv;
    return zweitAktiv ? `<p>Module, die der Zweitserver noch übernimmt: ${esc(offen)}. Das geschieht, sobald der Hauptserver wieder aktiv ist.</p>`
      : `<p>Module, die der Zweitserver gerade übernimmt: ${esc(offen)}.</p>`;
  }

  function mit() {
    const haupt = D.rolle === "haupt", andere = haupt ? "Zweitserver" : "Hauptserver";
    const zeile = (name, adresse, da, gesund, aktiv) => `<tr><td>${esc(name)}</td><td class="mono">${esc(adresse)}</td>
      <td>${!da ? badge("bad", "nicht erreichbar") : gesund ? badge("ok", "in Ordnung") : badge("bad", "Asterisk antwortet nicht")}</td>
      <td>${aktiv ? badge("ok", "aktiv") : da ? "in Bereitschaft" : "–"}</td></tr>`;
    const dritte = !D.zeuge ? "" : `<tr><td>Proxy (dritte Stelle)</td><td class="mono">${esc(D.zeuge)}</td>
      <td>${D.zeuge_da ? badge("ok", "in Ordnung") : badge("bad", "nicht erreichbar")}</td>
      <td>${!D.zeuge_da ? "–" : D.zeuge_halter ? `sieht ${D.zeuge_halter === "haupt" ? "Hauptserver" : "Zweitserver"} aktiv` : "–"}</td></tr>`;
    const ich = zeile(`${haupt ? "Hauptserver" : "Zweitserver"} (dieser)`, D.name, true, D.gesund, D.aktiv);
    const er = zeile(andere, D.partner_name, D.partner_da, D.partner_gesund, D.partner_da && D.partner_aktiv);
    const hinweise = [];
    if (D.partner_fehler) hinweise.push(D.partner_fehler);
    if (D.fehler) hinweise.push(D.fehler);
    if (!D.gleiche_version) hinweise.push(versionen());
    if (D.partner_da && D.https === false) hinweise.push(`Die Verbindung zu ${D.partner_name} läuft gerade ohne HTTPS. Der Inhalt ist trotzdem verschlüsselt, Telrise versucht es laufend wieder. Bitte dort das Zertifikat prüfen.`);
    if (D.partner_da && D.mail && !D.partner_mail && !D.gemeinsam) hinweise.push("Der E-Mail-Versand ist nur auf einem der beiden Server eingerichtet (Tab Einstellungen).");
    if (D.partner_da && D.partner_zert_fehlt) hinweise.push(`Das Zertifikat des anderen Servers ist nicht vollständig, es fehlt: ${D.partner_zert_fehlt}. Bitte dort im Tab Einstellungen neu ausstellen.`);
    if (D.zert_name_fehlt) hinweise.push("Der Zweitserver hat noch kein Zertifikat. Bitte hier oder dort im Tab Einstellungen, Karte Zertifikat, seinen Namen eintragen.");
    if (D.partner_da && D.gemeinsam) hinweise.push(...D.gemeinsam.fehler);
    return `<h2>Zwei Server</h2>
      <table><thead><tr><th>Server</th><th>Adresse</th><th>Zustand</th><th>Leitungen</th></tr></thead><tbody>${haupt ? ich + er : er + ich}${dritte}</tbody></table>
      <div class="body">
        ${hinweise.map(h => `<div class="msg bad">${esc(h)}</div>`).join("")}
        <p>${D.laeuft ? esc(D.laeuft) + " …" : D.partner_da ? (D.abgeglichen ? "Die Einstellungen sind auf beiden Servern gleich." : "Änderungen werden gleich übertragen.") : ""}
          ${D.abgleich ? `<span class="muted">Zuletzt übernommen ${esc(zeit(D.abgleich))}.</span>` : ""}</p>
        ${D.partner_da ? voicemail(D.voicemail) + ablage("chat", D.chat) + ablage("ablage", D.ablage) : ""}
        ${D.partner_da ? zertifikat(D.gemeinsam) + module(D.gemeinsam) + proxys(D.gemeinsam) : ""}
        ${D.seit ? `<p class="muted">Letzter Wechsel ${esc(zeit(D.seit))}: dieser Server ${D.aktiv ? "aktiv" : "in Bereitschaft"}${D.grund ? ` (${esc(D.grund)})` : ""}</p>` : ""}
        ${D.gehalten ? `<div class="hint">Von Hand umgeschaltet: Der Hauptserver übernimmt erst wieder, wenn Sie zurückschalten.</div>` : ""}
        <button type="button" data-r="umschalten" ${beschaeftigt || !D.partner_da ? "disabled" : ""}>${D.aktiv === haupt ? "Auf den Zweitserver umschalten" : "Auf den Hauptserver zurückschalten"}</button>
        ${D.aktiv ? "" : `<button type="button" data-r="abgleichen" ${beschaeftigt || !D.partner_da ? "disabled" : ""}>Jetzt abgleichen</button>`}
        <button type="button" data-r="entkoppeln" ${beschaeftigt ? "disabled" : ""}>Entkoppeln</button>
        <div class="hint">Laufende Gespräche bleiben beim Umschalten bestehen. Fällt ein Server aus, brechen sie ab; der andere übernimmt nach etwa 30 Sekunden.
          Voicemails, Begrüßungen, PINs, Chats, Faxe und Aufnahmen gleichen beide Server laufend ab, auch was während eines Ausfalls dazukam.
          Änderungen nimmt immer nur der aktive Server an. Was am Zweitserver geändert wurde, holt der Hauptserver, bevor er wieder übernimmt.
          ${D.zeuge ? `Sehen sich beide Server nicht, entscheidet der Proxy, welcher aktiv ist. Erreicht ein Server weder den anderen noch den Proxy,
          telefoniert er weiter, nimmt aber keine Änderungen an.` : `Sehen sich beide Server nicht, sind beide aktiv: Wurde dann an beiden geändert,
          gelten die Änderungen des Hauptservers, der Stand des Zweitservers liegt als Sicherung unter Dienste und Updates.
          ${D.proxy ? "Der Proxy kann das verhindern, sobald er die aktuelle Version hat." : "Ein Proxy (Tab Proxy) verhindert das als dritte Stelle."}`}</div></div>
      ${adresse()}
      <h3>Telefone</h3><div class="body">
        <p>DHCP-Option 150: <span class="mono">${esc(D.server.join(", "))}</span>. Die Cisco-Telefone danach einmal neu starten, dann kennen sie beide Server.</p>
        <div class="hint">Andere Tischtelefone (Gigaset u. a.) brauchen den zweiten Server als Ersatz-Server in ihren eigenen Einstellungen.</div></div>
      <h3>Gemeinsame Einstellungen</h3><div class="body">
        <p>SIP-Domain, Mailserver, Push-Dienst, Verwaltungsnetze, Module und die Angaben für das Zertifikat stellen Sie nur am Hauptserver ein. Der Zweitserver übernimmt sie binnen weniger Minuten.</p>
        <div class="hint">Eigene Werte behält jeder Server bei Adresse, Port, öffentlicher Adresse und dem Namen im Zertifikat. Ein Modul, das Sie am Zweitserver selbst schalten, bleibt dort so.</div></div>`;
  }

  // Gemeinsame Adresse: trägt immer der aktive Server (gemeinsame_adresse.py)
  function adresse() {
    const a = D.adresse;
    if (!a) return "";
    const aktiv = D.aktiv ? D.name : D.partner_name;
    const stand = !a.ip ? "" : !a.hier ? `<p>${badge("ok", "beim anderen Server")} ${esc(aktiv)}</p>`
      : a.stand === "da" ? `<p>${badge("ok", "aktiv")} ${esc(aktiv)}</p>`
      : a.stand === "belegt" ? `<div class="msg bad">Diese Adresse benutzt schon ein anderes Gerät. Bitte eine freie eintragen.</div>`
      : a.stand === "netz" ? `<div class="msg bad">Diese Adresse gehört nicht zum Netz dieses Servers.</div>`
      : a.stand === "fehler" ? `<div class="msg bad">Die Adresse ließ sich nicht einrichten, Grund im Protokoll von Kamailio.</div>`
      : `<p>Die Adresse wird eingerichtet.</p>`;
    const name = !a.ip || !a.name ? "" : (a.dns ? "" : `<div class="msg warn">Der Name zeigt im DNS noch nicht auf diese Adresse.</div>`)
      + (a.zertifikat ? "" : `<div class="msg warn">Das Zertifikat gilt noch nicht für diesen Namen. Bei der Prüfung über einen DNS-Anbieter stellt Telrise es von selbst neu aus.</div>`);
    return `<h3>Gemeinsame Adresse</h3><div class="body">
      <p>Eine dritte, freie IP-Adresse im Netz der beiden Server. Sie gehört immer zum aktiven Server. Gedacht für alles, was nur einen Server kennt: Browser, Türklingel, Windows-App, VPN der Cisco-Telefone und Portweiterleitungen im Router.</p>
      ${stand}${name}
      <div class="geraet"><input id="red-ip" aria-label="Gemeinsame IP-Adresse" placeholder="z. B. 192.168.1.50" value="${esc(a.ip)}" ${a.aenderbar ? "" : "disabled"}>
        <input id="red-name" aria-label="Name dafür" placeholder="z. B. telrise.example.de" value="${esc(a.name)}" ${a.aenderbar ? "" : "disabled"}>
        <button type="button" data-r="adresse" ${a.aenderbar && !beschaeftigt ? "" : "disabled"}>Speichern</button></div>
      <div class="hint">${a.aenderbar ? "Leere Adresse: aus. Der Name darf fehlen." : "Ändern am Hauptserver, solange er aktiv ist."}
        Die Adresse darf der Router nicht per DHCP vergeben. Der Name ist ein eigener, nicht der eines Servers. Er gehört im DNS auf diese Adresse.</div>
      <div class="hint">Apps (außer Windows), Cisco-Telefone und Jabber kennen beide Server, sie brauchen die gemeinsame Adresse nicht.</div></div>`;
  }

  // Standorte und Proxys hängen am aktiven Server; der andere braucht dafür Tunnelschlüssel und laufenden Dienst
  function proxys(g) {
    const mit = (D.proxys || []).filter(p => !p.fest), fest = (D.proxys || []).filter(p => p.fest);
    if (!g || !(mit.length + fest.length)) return "";
    return (mit.length ? `<p>${g.proxys ? "Die Proxys wechseln beim Umschalten mit zum aktiven Server:" : "Der Zweitserver bereitet die Übernahme der Proxys noch vor:"} ${mit.map(p => esc(p.name)).join(", ")}</p>` : "")
      + (fest.length ? `<div class="hint">Diese Standorte verbinden sich selbst mit dem Hauptserver und wechseln nicht mit, sie gehen bei einem Ausfall in den Notbetrieb: ${fest.map(p => esc(p.name)).join(", ")}</div>
        <div class="hint">Abhilfe: in der Karte Standorte die „Adresse des Proxys“ eintragen und neu koppeln, dann baut immer der aktive Server die Verbindung auf. Oder die Portweiterleitungen UDP 51820 und TCP 443 im Router auf die gemeinsame Adresse legen.</div>` : "");
  }

  let gespeichert = false;
  function zeigen() {
    if (karte.contains(document.activeElement) && document.activeElement.matches("input")) return;
    const alt = (document.getElementById("red-code") || {}).value || "";
    // Ungespeichertes in den Feldern der gemeinsamen Adresse überlebt das Auffrischen
    const felder = gespeichert ? [] : [...karte.querySelectorAll("#red-ip, #red-name")].filter(f => f.value !== f.defaultValue).map(f => [f.id, f.value]);
    gespeichert = false;
    karte.innerHTML = (D.gekoppelt ? mit() : ohne()) + (meldung ? `<div class="body"><div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div></div>` : "");
    const e = document.getElementById("red-code"); if (e) e.value = alt;
    for (const [id, wert] of felder) { const f = document.getElementById(id); if (f) f.value = wert; }
  }

  // Es zählt nur die Antwort auf die letzte Frage, und solange ein Knopf arbeitet, bleibt die Karte stehen
  let frage = 0;
  async function laden() {
    const n = ++frage;
    try {
      const neu = await holen("/api/redundanz");
      if (n !== frage) return;
      D = neu; if (D.gekoppelt) code = null; banner(); if (!beschaeftigt) zeigen();
    }
    catch (e) { if (!D) karte.innerHTML = `<h2>Redundanz</h2><div class="body"><div class="msg bad">${esc(e.message)}</div></div>`; }
  }

  const FRAGEN = {
    koppeln: "Alle Einstellungen dieses Servers werden durch die des Hauptservers ersetzt. Koppeln?",
    entkoppeln: "Entkoppeln? Beide Server behalten ihre Einstellungen. Der Zweitserver übernimmt dann nicht mehr.",
    umschalten: "Die Leitungen jetzt am anderen Server anmelden?",
    allein: "Die Leitungen an diesem Server anmelden? Am früheren Hauptserver sollten sie dann aus sein.",
  };
  const FERTIG = { koppeln: "Gekoppelt. Die Einstellungen werden jetzt geholt, danach startet die Oberfläche neu. Dann gilt das Passwort des Hauptservers.",
    umschalten: "Umgeschaltet.", abgleichen: "Der Abgleich beginnt gleich.", entkoppeln: "Entkoppelt.", allein: "Die Leitungen melden sich hier an." };
  karte.addEventListener("click", async (ev) => {
    const b = ev.target.closest("button[data-r]");
    if (!b || beschaeftigt) return;
    const was = b.dataset.r;
    if (was === "adresse") {
      const d = { ip: $("#red-ip").value.trim(), name: $("#red-name").value.trim() };
      beschaeftigt = true; meldung = null;
      try { await holen("/api/redundanz/adresse", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(d) }); meldung = { ok: true, text: d.ip ? "Gespeichert. Die Adresse ist gleich da." : "Gespeichert." }; gespeichert = true; }
      catch (e) { meldung = { ok: false, text: e.message }; }
      beschaeftigt = false;
      await laden();
      return;
    }
    const d = was === "koppeln" ? { schluessel: $("#red-code").value.trim() } : {};
    if (FRAGEN[was] && !confirm(FRAGEN[was])) return;
    beschaeftigt = true; meldung = null; zeigen();
    try {
      const r = await post(was, d);
      if (was === "code") code = r; else meldung = { ok: !r.warnung, text: r.warnung || FERTIG[was] };
      if (was === "koppeln") $("#red-code").value = "";
    } catch (e) { meldung = { ok: false, text: e.message }; }
    beschaeftigt = false;
    await laden();
  });
  laden();
  // Mit dem Hinweis „in Bereitschaft“ öfter fragen, damit er bald nach dem Wechsel verschwindet; sofort, wenn die Seite wieder zu sehen ist
  let takt = 0;
  setInterval(() => {
    takt++;
    if (!document.hidden && (document.getElementById("redundanz-banner") || takt % (location.hash === "#redundanz" ? 2 : 4) === 0)) laden();
  }, 2500);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) laden(); });
})();
