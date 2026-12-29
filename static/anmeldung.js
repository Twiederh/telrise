// Tab „Anmeldung“ (Betrieb ohne CME, static/anlage.html; Server: anmeldung.py, adsync.py): Anmeldung über Pocket ID und
// Abgleich der Benutzer mit dem Active Directory. Gibt es nur mit eigenem Passwort (Installation), sonst fehlen
// Datei und Tab (tabZeigen in anlage.js). Benutzt api, esc, badge, showMsg aus anlage.js und kopieren aus phoneapp.js. Lädt erst beim Öffnen.
(() => {
  const kOidc = document.getElementById("oidc-card"), kAd = document.getElementById("ad-card"),
    kJabber = document.getElementById("jabber-card"), kWin = document.getElementById("windows-card");
  if (!kOidc || !kAd) return;
  window.tabZeigen("tab-anmeldung");
  let O = null, A = null, J = null, W = null, V = null, geladen = false;       // V: angezeigte Vorschau
  let G = null;                                           // Gruppen im AD für die Auswahl
  const ART = { neu: ["ok", "neu"], zurueck: ["ok", "wieder da"], umgezogen: ["warn", "neue E-Mail-Adresse"],
                geaendert: ["neutral", "geändert"], gesperrt: ["bad", "wird gesperrt"] };
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
  const feld = (name, text, wert, rest = "") => `<div><label>${text}</label><input name="${name}" value="${esc(wert)}" autocomplete="off" ${rest}></div>`;
  const geheim = (name, text, gesetzt, leer) => `<div><label>${text}</label><input name="${name}" type="password" autocomplete="new-password"
    placeholder="${gesetzt ? "gespeichert – leer lassen = unverändert" : leer}"></div>`;

  function oidcZeigen() {
    kOidc.innerHTML = `<h2>Anmeldung über Pocket ID <span class="right">${O.an ? badge("ok", "an") : badge("neutral", "aus")}</span></h2>
      <div class="body"><div class="hint">Benutzer melden sich mit ihrem Pocket-ID-Konto an und sehen <b>Mein Telefon</b> (Voicemail, Faxe,
        Besetztanzeige). Das geht nur aus dem eigenen Netz. Der Benutzer <span class="mono">admin</span> bleibt davon unabhängig. In Pocket ID
        sollten Benutzer ihre E-Mail-Adresse nicht selbst ändern dürfen: Die Adresse entscheidet, wessen Voicemail jemand hört.</div>
      <form autocomplete="off">
        <label class="check"><input type="checkbox" name="an" ${O.an ? "checked" : ""}> Anmeldung über Pocket ID einschalten</label>
        <div class="row">${feld("issuer", "Adresse von Pocket ID", O.issuer, 'class="mono" placeholder="https://id.example.com"')}
          ${feld("label", "Beschriftung des Knopfs", O.label, 'maxlength="40"')}</div>
        <div class="row">${feld("client_id", "Client-ID", O.client_id, 'class="mono"')}
          ${geheim("secret", "Client-Secret", O.secret_gesetzt, "leer bei einem öffentlichen Client")}</div>
        ${O.secret_gesetzt ? `<label class="check"><input type="checkbox" name="secret_loeschen"> Gespeichertes Client-Secret löschen</label>` : ""}
        <div class="row nur-admin">${feld("admin_gruppe", "Administratoren sind in der Gruppe", O.admin_gruppe, 'placeholder="niemand"')}
          ${feld("verwalter_gruppe", "Verwalter sind in der Gruppe", O.verwalter_gruppe, 'placeholder="niemand"')}</div>
        <div class="row">${feld("gruppe", "Anmelden darf sich nur die Gruppe", O.gruppe, 'placeholder="alle"')}<div></div></div>
        <div class="hint">Alles sind Gruppen in Pocket ID. Verwalter dürfen alles außer Updates. Ist der Abgleich mit dem Active Directory aktiv, entscheidet er, wer sich anmelden
          darf; die Gruppe für die Anmeldung zählt dann nicht.</div>
        <label style="display:block;font-size:12px;color:var(--muted)">Callback-Adressen (in Pocket ID beim Client eintragen)</label>
        ${O.callbacks.map(c => `<div style="display:flex;gap:6px;margin:3px 0"><input class="mono" readonly value="${esc(c)}" style="flex:1">
          <button type="button" class="small" data-kopie="${esc(c)}">Kopieren</button></div>`).join("")}
        ${O.callbacks.some(c => c.startsWith("https://")) ? "" : `<div class="hint">Pocket ID braucht eine Adresse mit https und einem Namen. Bitte zuerst im Tab Einstellungen ein Zertifikat ausstellen, danach steht hier die richtige Adresse.</div>`}
        ${(O.ohne_zertifikat || []).map(n => `<div class="hint">Das Zertifikat für ${esc(n)} fehlt noch. Die Adresse kann schon in Pocket ID stehen, die Anmeldung geht dort erst mit Zertifikat.</div>`).join("")}
        <div class="actions" style="margin-top:12px"><button class="primary" type="submit">Speichern</button>
          <button type="button" data-a="oidc-testen">Testen</button></div>
        <div class="msg"></div></form></div>`;
  }

  function stand() {
    const s = A.stand || {};
    if (!s.ts) return '<span class="muted">noch kein Abgleich</span>';
    const z = s.zahlen || {};
    return `${s.ok ? badge("ok", "in Ordnung") : badge("bad", "fehlgeschlagen")} ${zeit(s.ts)}
      ${s.ok ? `<div class="muted">${z.gelesen || 0} Benutzer gelesen, ${z.neu || 0} neu, ${z.gesperrt || 0} gesperrt, ${z.ohne_anschluss || 0} ohne passenden Anschluss</div>
          ${z.eingerichtet || z.mails ? `<div class="muted">${z.eingerichtet} automatisch eingerichtet, ${z.mails} Mails mit QR-Code verschickt</div>` : ""}`
             : `<div class="msg bad">${esc(s.fehler)}</div>`}
      ${(s.hinweise || []).length ? `<details><summary>${s.hinweise.length} Hinweise</summary>${s.hinweise.map(h => `<div>${esc(h)}</div>`).join("")}</details>` : ""}`;
  }

  function adZeigen() {
    const wahl = (name, text, werte, ist) => `<div><label>${text}</label><select name="${name}">${werte.map(([w, t]) =>
      `<option value="${w}" ${w === ist ? "selected" : ""}>${t}</option>`).join("")}</select></div>`;
    kAd.innerHTML = `<h2>Benutzer aus dem Active Directory <span class="right">${!A.an ? badge("neutral", "aus")
        : A.frei ? badge("ok", "an") : badge("warn", "wartet auf die erste Übernahme")}</span></h2>
      <div class="body"><div class="hint">Übernimmt Name, E-Mail-Adresse und Telefonnummer und ordnet jedem Benutzer den Anschluss mit dieser Nummer zu,
        nach der ersten Übernahme jede Stunde von selbst. Wer im AD fehlt oder deaktiviert ist, wird gesperrt. Das AD wird nur gelesen.
        Im AD darf jeder seine Telefonnummer ab Werk selbst ändern: Ein Anschluss, den schon ein anderer Benutzer hat, wird deshalb
        nie von selbst zugeordnet. Einen freien Anschluss bekommt, wer dessen Nummer einträgt; wer das nicht will, nimmt das Recht im AD weg.
        Anmelden dürfen sich dann nur Benutzer aus dem AD, auch Administratoren.</div>
      <form autocomplete="off">
        <label class="check"><input type="checkbox" name="an" ${A.an ? "checked" : ""}> Abgleich einschalten</label>
        <div class="row">${feld("server", "Server (mehrere mit Komma)", A.server.join(", "), 'class="mono" placeholder="dc1.example.com"')}
          ${wahl("tls", "Verschlüsselung", [["ldaps", "LDAPS (Port 636)"], ["starttls", "StartTLS (Port 389)"]], A.tls)}</div>
        <div class="row">${feld("konto", "Lesekonto", A.konto, 'class="mono" placeholder="leser@example.com"')}
          ${geheim("kennwort", "Kennwort des Lesekontos", A.kennwort_gesetzt, "")}</div>
        <div class="row">${feld("basis", "Suchbasis", A.basis, 'class="mono" placeholder="OU=Benutzer,DC=example,DC=com"')}
          ${feld("gruppe", "Nur Mitglieder der Gruppe", A.gruppe, 'placeholder="alle Benutzer unter der Suchbasis"')}</div>
        <div class="row">${wahl("feld", "Telefonnummer steht im Feld", [["telephoneNumber", "telephoneNumber (Rufnummer)"], ["ipPhone", "ipPhone (IP-Telefon)"]], A.feld)}<div></div></div>
        <label class="check"><input type="checkbox" name="prov_an" ${A.prov_an ? "checked" : ""}> Benutzer automatisch einrichten</label>
        <div class="hint">Mitglieder der ausgewählten Gruppe bekommen einen Anschluss, ein Telrise Softphone und eine Mail mit dem QR-Code, jeder
          nur einmal. Zum Ausprobieren mit einer kleinen Testgruppe anfangen und später weitere Mitglieder aufnehmen oder eine größere Gruppe
          wählen. Nach jeder Änderung der Gruppe wartet Telrise, bis Sie die Vorschau übernommen haben.</div>
        <div class="row"><div><label>Gruppe für die Einrichtung</label><select name="prov_gruppe"></select>
            <div class="hint" id="ad-gruppen-info" hidden></div></div>
          <div><label>Gruppen im AD</label><button type="button" data-a="ad-gruppen">Liste neu laden</button></div></div>
        <div class="row">${feld("prov_von", "Interne Nummern von", A.prov_von, 'class="mono" inputmode="numeric" maxlength="5" placeholder="200"')}
          ${feld("prov_bis", "Interne Nummern bis", A.prov_bis, 'class="mono" inputmode="numeric" maxlength="5" placeholder="299"')}
          ${wahl("prov_standort", "Standort", A.standorte.map(s => [String(s.id), esc(s.name)]), String(A.prov_standort || (A.standorte[0] || {}).id))}</div>
        <div class="hint">Steht im AD eine freie Rufnummer, die zu einer Leitung passt (dort steht sie oder eine andere aus demselben Block), bekommt der Anschluss sie, und die interne Nummer
          ergibt sich aus ihr. Passt keine Leitung, entsteht der Anschluss trotzdem, vorerst ohne Rufnummer. Eine freie interne Nummer im AD gilt ebenfalls. Alle anderen bekommen die nächste freie Nummer aus dem Bereich,
          ohne eigene Rufnummer. Ohne Bereich werden sie ausgelassen und in den Hinweisen genannt.</div>
        <label class="check"><input type="checkbox" name="anmelden" ${A.anmelden ? "checked" : ""}> Anmeldung mit dem AD-Kennwort einschalten</label>
        <div class="hint">Benutzer melden sich mit ihrem Windows-Benutzernamen und Kennwort an. Das geht nur aus dem eigenen Netz und nur über
          HTTPS. Nach drei falschen Kennwörtern fragt Telrise das AD 30 Minuten lang nicht mehr, damit es das Konto nicht sperrt.</div>
        <div class="nur-admin"><label>Administratoren sind in diesen AD-Gruppen (eine je Zeile, auch verschachtelt)</label>
        <textarea name="admin_gruppen" rows="3" style="width:100%;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:7px"
          placeholder="Telrise-Admins">${esc(A.admin_gruppen.join("\n"))}</textarea>
        <div class="hint">Name der Gruppe oder vollständiger DN. Mitglieder verwalten Telrise, auch ohne E-Mail-Adresse und Telefonnummer; alle
          anderen sehen nur „Mein Telefon“. Sind Gruppen eingetragen, gelten sie auch bei Pocket ID, die Gruppe dort zählt dann nicht.
          Änderungen im AD wirken spätestens nach einer Stunde.</div>
        ${A.admin_gruppen.length ? `<div>Administratoren im AD: <b>${A.admins.anzahl}</b></div>` : ""}
        <label>Verwalter sind in diesen AD-Gruppen (eine je Zeile, auch verschachtelt)</label>
        <textarea name="verwalter_gruppen" rows="2" style="width:100%;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:7px"
          placeholder="Telrise-Verwalter">${esc((A.verwalter_gruppen || []).join("\n"))}</textarea>
        <div class="hint">Verwalter dürfen alles außer Updates (Update, Zurück, Sicherung einspielen, automatische Updates) und vergeben
          keine Rollen. Wer in beiden Gruppen ist, ist Administrator. Einzelne Benutzer lassen sich auch im Tab Benutzer zum Verwalter machen.</div>
        ${(A.verwalter_gruppen || []).length ? `<div>Verwalter im AD: <b>${A.admins.verwalter || 0}</b></div>` : ""}</div>
        ${A.admins.fehler ? `<div class="msg bad">${esc(A.admins.fehler)}</div>` : ""}
        <details ${A.ca ? "open" : ""}><summary>Eigene Zertifizierungsstelle</summary>
          <label>Zertifikat der Stelle, wenn das AD kein öffentlich gültiges Zertifikat hat (Datei .crt, .cer oder .pem)</label>
          <div class="actions" style="margin:4px 0 8px"><input type="file" data-zertifikat="ca" accept=".crt,.cer,.pem,.der,application/x-x509-ca-cert"></div>
          <textarea name="ca" data-zertifikat-ziel rows="5" class="mono" style="width:100%;font-size:12px;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:7px"
            placeholder="-----BEGIN CERTIFICATE-----">${esc(A.ca)}</textarea></details>
        <div class="actions" style="margin-top:12px"><button class="primary" type="submit">Speichern</button>
          <button type="button" data-a="ad-testen">Testen</button>
          <button type="button" data-a="ad-vorschau">Speichern und Vorschau</button>
          ${A.an && A.frei ? '<button type="button" data-a="ad-abgleich">Jetzt abgleichen</button>' : ""}</div>
        <div class="msg"></div></form>
      <p><b>Letzter Abgleich:</b> ${stand()}</p></div><div id="ad-vorschau"></div>`;
    gruppenZeigen();
    vorschauZeigen();
  }

  // Auswahl der Gruppe; bis die Liste da ist, steht nur die gespeicherte darin
  function gruppenZeigen() {
    const s = kAd.querySelector("[name=prov_gruppe]"), ist = s.options.length ? s.value : A.prov_gruppe, liste = G || [];
    const kurz = (dn) => dn.split(/(?<!\\),/)[0].replace(/^CN=/i, "");
    s.innerHTML = `<option value="">– bitte auswählen –</option>`
      + (ist && !liste.some(g => g.dn === ist) ? `<option value="${esc(ist)}" translate="no">${esc(kurz(ist))}</option>` : "")
      + liste.map(g => `<option value="${esc(g.dn)}" translate="no">${esc(g.name)}${g.ort ? ` (${esc(g.ort)})` : ""}</option>`).join("");
    s.value = ist;
  }

  async function gruppenLaden() {
    const info = (t) => { const el = document.getElementById("ad-gruppen-info"); if (el) { el.textContent = t; el.hidden = !t; } };
    info("Die Gruppen werden gelesen …");
    const j = await senden("ad/gruppen", "POST", werte(kAd.querySelector("form")));
    if (j.ok) { G = j.gruppen; gruppenZeigen(); }
    info(!j.ok ? j.error || "Fehler" : A.prov_gruppe && !G.some(g => g.dn === A.prov_gruppe) ? "Die gespeicherte Gruppe gibt es im AD nicht mehr." : "");
  }

  // Kerberos (Server: windows_anmeldung.py)
  function windowsZeigen() {
    kWin.hidden = !W.ok;
    if (kWin.hidden) return;
    const n = W.name || "telrise.example.com", r = W.realm || "EXAMPLE.COM";
    const befehl = (t) => `<pre class="mono" style="font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0">${esc(t)}</pre>`;
    kWin.innerHTML = `<h2>Windows-Anmeldung (Kerberos) <span class="right">${W.an && W.ad_an ? badge("ok", "an") : badge("neutral", "aus")}</span></h2>
      <div class="body"><div class="hint">Wer an einem PC der Domäne angemeldet ist, kommt ohne Kennwort in Telrise. Es gelten dieselben Benutzer
        und Administratoren wie bei der Anmeldung mit dem AD-Kennwort, die dafür eingeschaltet sein muss. Das geht nur aus dem eigenen Netz und nur
        über HTTPS mit dem Namen, nicht mit der IP-Adresse.</div>
      <form autocomplete="off">
        <label class="check"><input type="checkbox" name="an" ${W.an ? "checked" : ""}> Windows-Anmeldung einschalten</label>
        <label class="check"><input type="checkbox" name="automatisch" ${W.automatisch ? "checked" : ""}> An Windows-PCs auch beim ersten Mal ohne Klick anmelden</label>
        <div class="hint">Nur einschalten, wenn alle PCs die Browser-Richtlinie haben: Ohne sie fragt der Browser in einem Fenster nach einem Kennwort.
          Ausgeschaltet klickt jeder einmal auf „Mit Windows-Konto anmelden“, danach geht es an diesem PC von selbst.</div>
        <label>Keytab des Dienstkontos</label><input type="file" name="keytab">
        ${W.keytab_gesetzt ? `<div class="hint">Gespeichert:</div>${W.eintraege.map(x => `<div class="mono">${esc(x.name)} · ${esc(x.art)} · kvno ${x.kvno}</div>`).join("")}
          <label class="check"><input type="checkbox" name="keytab_loeschen"> Gespeicherte Keytab löschen</label>` : ""}
        ${W.name_fehlt ? `<div class="msg bad">In der Keytab fehlt der Name dieser Weboberfläche: <span class="mono">HTTP/${esc(n)}</span></div>` : ""}
        ${W.letzter ? `<div class="msg bad">Zuletzt gescheitert (${zeit(W.letzter.ts)}): <span>${esc(W.letzter.text)}</span></div>` : ""}
        <details ${W.keytab_gesetzt ? "" : "open"}><summary>So richten Sie es ein</summary>
          <div class="hint">Die Befehle erzeugen die Datei „telrise.keytab“ auf dem Domänencontroller, im Ordner, in dem Sie gerade
            sind. Laden Sie sie danach oben hoch. Es gilt nur einer der beiden Wege.
            <a href="https://github.com/Twiederh/telrise/blob/main/docs/windows-anmeldung${(window.SPRACHE || {}).kuerzel === "de" ? "" : ".en"}.md" target="_blank" rel="noopener">Ausführliche Anleitung</a></div>
          <details><summary>Domäne mit Windows Server</summary>
            <p>Auf dem Domänencontroller in einer PowerShell als Administrator. Das vorläufige Kennwort ersetzt ktpass durch ein zufälliges.</p>
            ${befehl(`New-ADUser -Name svc-telrise -SamAccountName svc-telrise -AccountPassword (Read-Host -AsSecureString) -PasswordNeverExpires $true -KerberosEncryptionType AES256 -Enabled $true
ktpass -out telrise.keytab -princ HTTP/${n}@${r} -mapuser svc-telrise -crypto AES256-SHA1 -ptype KRB5_NT_PRINCIPAL +rndPass`)}
            <div class="hint">Zwei Telrise-Server: Der zweite Name braucht ein eigenes Dienstkonto und kommt mit ktpass -in in dieselbe Keytab.</div></details>
          <details><summary>Domäne mit Samba (Linux)</summary>
            <p>Auf dem Domänencontroller als root.</p>
            ${befehl(`samba-tool user create svc-telrise --random-password
samba-tool user setexpiry svc-telrise --noexpiry
samba-tool spn add HTTP/${n} svc-telrise
net ads enctypes set svc-telrise 24 -U administrator
samba-tool domain exportkeytab telrise.keytab --principal=HTTP/${n}`)}
            <div class="hint">Zwei Telrise-Server: Der zweite Name kommt an dasselbe Dienstkonto und in dieselbe Keytab.</div></details>
          <p><b>Gruppenrichtlinie für die Browser</b></p>
          <div class="hint">Edge und Chrome: Richtlinie AuthServerAllowlist mit diesem Namen. Firefox: Richtlinie Authentication, SPNEGO, mit demselben Namen.
            Bei zwei Servern beide Namen.</div>
          ${befehl(n)}
          <div class="hint">Ändert sich das Kennwort des Dienstkontos, braucht Telrise eine neue Keytab. Nach dem Hochladen die Datei überall sonst löschen,
            sie gilt wie ein Kennwort.</div></details>
        <div class="actions" style="margin-top:12px"><button class="primary" type="submit">Speichern</button></div>
        <div class="msg"></div></form></div>`;
  }

  // Nur mit mindestens einem Jabber-Gerät (Server: jabber_sso.py)
  function jabberZeigen() {
    kJabber.hidden = !J.ok || !J.geraete;
    if (kJabber.hidden) return;
    kJabber.innerHTML = `<h2>Cisco Jabber: Anmeldeseite, Chat und Kalender <span class="right">${J.sso ? badge("ok", "an") : badge("neutral", "aus")}</span></h2>
      <div class="body"><div class="hint">Jabber öffnet zum Anmelden eine Seite von Telrise statt eigener Kennwortfelder. Dort gelten das Kennwort
        aus dem Active Directory und das des Jabber-Geräts, danach geht auch das Telefon. Ohne die Seite kann nur telefonieren, wer in Jabber das
        Kennwort des Geräts eingibt. Der Schalter gilt für alle Jabber und wirkt bei der nächsten Anmeldung.</div>
      <div class="hint">${J.pocket_id ? "Die Seite bietet auch Pocket ID an. Mit Passkeys geht das nur, wenn Jabber sie im Browser öffnet, nicht in seinem eigenen Fenster."
        : "Pocket ID bietet die Seite an, wenn die Anmeldung darüber eingeschaltet ist und Telrise eine öffentliche HTTPS-Adresse hat."}</div>
      <form><label class="check"><input type="checkbox" name="sso" ${J.sso ? "checked" : ""}> Anmeldeseite einschalten</label>
        <label class="check"><input type="checkbox" name="chat" ${J.chat ? "checked" : ""}> Chat und Anwesenheit in Jabber einschalten</label>
        <div class="hint">Nachrichten gehen in denselben Chat wie bei den Telrise-Apps, die Anwesenheit kommt aus der Besetztanzeige. Gruppen und
          Dateien gibt es nicht.${J.chat_modul ? "" : " Dafür muss im Tab Module der Chat eingeschaltet sein."}</div>
        <label class="check"><input type="checkbox" name="kalender" ${J.kalender ? "checked" : ""}> Kalender in Jabber für Windows anzeigen</label>
        <div class="hint">Jabber liest die Termine selbst aus dem klassischen Outlook auf dem Rechner. Ausgeschaltet fehlt der Bereich in Jabber.</div>
        <div class="msg"></div></form></div>`;
  }

  function vorschauZeigen() {
    const el = document.getElementById("ad-vorschau");
    if (!V) { el.innerHTML = ""; return; }
    const z = V.zahlen;
    el.innerHTML = `<div class="body" style="border-top:1px solid var(--line)"><b>Vorschau</b>: ${z.gelesen} Benutzer gelesen, ${z.neu} neu,
        ${z.geaendert + z.umgezogen} geändert, ${z.zurueck} wieder da, ${z.gesperrt} gesperrt, ${z.ohne_anschluss} ohne passenden Anschluss.
        ${V.massensperre ? `<div class="msg bad">Mehr als die Hälfte der Benutzer würde gesperrt. Stimmen Suchbasis und Gruppe?</div>` : ""}
        ${z.von_aussen ? `<div class="hint">${z.von_aussen} Benutzer werden dadurch neu unter ihrer E-Mail-Adresse als SIP-Adresse von außen erreichbar.</div>` : ""}
        ${V.hinweise.length ? `<details open><summary>${V.hinweise.length} Hinweise</summary>${V.hinweise.map(h => `<div>${esc(h)}</div>`).join("")}</details>` : ""}</div>
      ${V.zeilen.length ? `<table><thead><tr><th>Benutzer</th><th>Änderung</th><th>Nummer im AD</th><th>Anschluss</th></tr></thead><tbody>
        ${V.zeilen.map(r => `<tr><td>${esc(r.name || r.key)}<br><span class="muted mono" style="font-size:12px">${esc(r.key)}</span></td>
          <td>${badge(...(ART[r.art] || ["neutral", r.art]))}${r.vorher ? `<br><span class="muted">bisher ${esc(r.vorher)}</span>` : ""}</td>
          <td class="mono">${esc(r.nummer) || '<span class="muted">keine</span>'}</td>
          <td class="mono">${esc(r.anschluss) || '<span class="muted">keiner</span>'}${r.hand ? ' <span class="muted">von Hand</span>' : ""}</td></tr>`).join("")}</tbody></table>`
        : '<div class="empty">Keine Änderungen.</div>'}
      ${V.einrichten.length ? `<div class="body"><b>Automatisch einrichten</b>: ${V.einrichten.length} Benutzer bekommen beim Übernehmen eine Mail mit dem QR-Code.</div>
        <table><thead><tr><th>Benutzer</th><th>Einrichten</th><th>Interne Nummer</th><th>Rufnummer</th></tr></thead><tbody>
        ${V.einrichten.map(r => `<tr><td>${esc(r.name)}<br><span class="muted mono" style="font-size:12px">${esc(r.key)}</span></td>
          <td>${{ neu: "Anschluss, Softphone und Mail", app: "Softphone und Mail", mail: "Mail noch einmal" }[r.art]}</td>
          <td class="mono">${esc(r.nummer)}</td><td class="mono">${esc(r.rufnummer) || '<span class="muted">keine</span>'}</td></tr>`).join("")}</tbody></table>` : ""}
      <div class="body"><div class="actions">${A.an ? `<button class="primary" data-a="ad-uebernehmen">Übernehmen</button>`
          : '<span class="muted">Zum Übernehmen den Abgleich einschalten.</span>'}
        <button data-a="ad-verwerfen">Schließen</button></div><div class="msg"></div></div>`;
  }

  async function laden() {
    const [o, a, jb, w] = await Promise.all(["oidc", "ad", "jabber", "windows"].map(x => api(`/api/anmeldung/${x}`)));
    if (!o.ok || !a.ok) {
      kOidc.innerHTML = `<h2>Anmeldung</h2><div class="empty">${esc(o.error || a.error || "Fehler beim Laden")}</div>`;
      kAd.hidden = true;
      geladen = false;                                     // beim nächsten Öffnen noch einmal versuchen
      return;
    }
    O = o; A = a; J = jb; W = w;
    kAd.hidden = false;
    oidcZeigen(); adZeigen(); jabberZeigen(); windowsZeigen();
    if (A.kennwort_gesetzt && A.server.length && A.basis) gruppenLaden();
  }

  function werte(f) {
    const w = {};
    for (const el of f.elements) if (el.name) w[el.name] = el.type === "checkbox" ? el.checked : el.value;
    return w;
  }
  const senden = (pfad, methode, w) => api(`/api/anmeldung/${pfad}`, { method: methode, body: JSON.stringify(w || {}) });

  // Knopf gesperrt, solange die Anfrage läuft
  async function mit(knopf, tun) {
    knopf.disabled = true;
    try { return await tun(); } finally { knopf.disabled = false; }
  }
  const meldung = (karte, ok, text) => showMsg(karte.querySelector("form .actions ~ .msg, form > .msg:last-child"), ok, text);

  async function adSpeichern() {
    const j = await senden("ad", "PUT", werte(kAd.querySelector("form")));
    if (!j.ok) { meldung(kAd, false, j.error || "Fehler"); return false; }
    A = j; V = null; adZeigen();
    if (!G && A.kennwort_gesetzt && A.server.length && A.basis) gruppenLaden();
    const w = await api("/api/anmeldung/windows");       // hängt an der Anmeldung mit dem AD-Kennwort und der Suchbasis
    if (w.ok && !kWin.contains(document.activeElement)) { W = w; windowsZeigen(); }
    return true;
  }

  async function uebernehmen(kennung) {
    const j = await senden("ad/abgleich", "POST", { kennung });
    if (j.ok) { V = null; document.dispatchEvent(new Event("benutzer-geaendert")); }
    const neu = await api("/api/anmeldung/ad");
    // Eingaben im Formular bleiben stehen, wenn es nicht geklappt hat
    if (j.ok && neu.ok) { A = neu; adZeigen(); }
    return j;
  }

  kOidc.addEventListener("submit", async (e) => {
    e.preventDefault();
    await mit(e.submitter || kOidc.querySelector("[type=submit]"), async () => {
      const j = await senden("oidc", "PUT", werte(e.target));
      if (!j.ok) { meldung(kOidc, false, j.error || "Fehler"); return; }
      O = j; oidcZeigen();
      meldung(kOidc, true, "Gespeichert.");
    });
  });
  kAd.addEventListener("submit", async (e) => {
    e.preventDefault();
    await mit(e.submitter || kAd.querySelector("[type=submit]"), async () => {
      if (await adSpeichern()) meldung(kAd, true, A.an && !A.frei ? "Gespeichert. Der Abgleich beginnt, wenn die Vorschau übernommen ist."
        : A.prov_an && A.prov_frei !== A.prov_gruppe ? "Gespeichert. Das Einrichten beginnt, wenn die Vorschau übernommen ist." : "Gespeichert.");
    });
  });
  kWin.addEventListener("submit", async (e) => {
    e.preventDefault();
    await mit(e.submitter || kWin.querySelector("[type=submit]"), async () => {
      const w = werte(e.target), datei = e.target.elements.keytab.files[0];
      delete w.keytab;
      if (datei) {
        if (datei.size > 20000) { meldung(kWin, false, "Keytab: Das ist keine gültige Keytab-Datei."); return; }
        w.keytab = btoa(String.fromCharCode(...new Uint8Array(await datei.arrayBuffer())));
      }
      const j = await senden("windows", "PUT", w);
      if (!j.ok) { meldung(kWin, false, j.error || "Fehler"); return; }
      W = j; windowsZeigen();
      meldung(kWin, true, "Gespeichert.");
    });
  });
  kJabber.addEventListener("change", async (e) => {
    const j = await senden("jabber", "PUT", { [e.target.name]: e.target.checked });
    if (!j.ok) { e.target.checked = J[e.target.name]; meldung(kJabber, false, j.error || "Fehler"); return; }
    J = j; jabberZeigen();
    meldung(kJabber, true, "Gespeichert. In Jabber abmelden und neu anmelden.");
  });
  kOidc.addEventListener("click", async (e) => {
    const b = e.target.closest("button[type=button]");
    if (!b) return;
    if (b.dataset.kopie) { b.textContent = await kopieren(b.dataset.kopie) ? "Kopiert" : "Bitte von Hand kopieren"; return; }
    await mit(b, async () => {
      const j = await senden("oidc/pruefen", "POST", { issuer: kOidc.querySelector("[name=issuer]").value });
      meldung(kOidc, !!j.ok, j.ok ? j.text : j.error || "Fehler");
    });
  });
  kAd.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-a]");
    if (!b) return;
    const a = b.dataset.a;
    if (a === "ad-verwerfen") { V = null; vorschauZeigen(); return; }
    await mit(b, async () => {
      if (a === "ad-testen") {
        const j = await senden("ad/pruefen", "POST", werte(kAd.querySelector("form")));
        meldung(kAd, !!j.ok, j.ok ? j.text + (j.admins == null ? "" : ` Administratoren: ${j.admins}.`) : j.error || "Fehler");
      } else if (a === "ad-gruppen") {
        await gruppenLaden();
      } else if (a === "ad-vorschau") {
        if (!await adSpeichern()) return;
        meldung(kAd, true, "Gespeichert. Die Vorschau wird gelesen …");
        const j = await senden("ad/vorschau", "POST");
        if (!j.ok) { meldung(kAd, false, j.error || "Fehler"); return; }
        V = j; vorschauZeigen();
        meldung(kAd, true, "Die Vorschau steht unten. Erst „Übernehmen“ ändert die Benutzer.");
      } else if (a === "ad-abgleich") {
        const j = await uebernehmen("");
        meldung(kAd, !!j.ok, j.ok ? "Abgeglichen." : j.error || "Fehler");
      } else if (a === "ad-uebernehmen") {
        if (V.zahlen.gesperrt && !confirm(`${V.zahlen.gesperrt} Benutzer werden gesperrt. Übernehmen?`)) return;
        if (V.einrichten.length && !confirm(`${V.einrichten.length} Benutzer bekommen jetzt eine Mail mit dem QR-Code. Übernehmen?`)) return;
        const j = await uebernehmen(V.kennung);
        if (j.ok) meldung(kAd, true, "Übernommen.");
        else showMsg(document.querySelector("#ad-vorschau .actions + .msg"), false, j.error || "Fehler");
      }
    });
  });

  const oeffnen = () => { if (!geladen && location.hash === "#anmeldung") { geladen = true; laden(); } };
  addEventListener("hashchange", oeffnen);
  oeffnen();
})();
