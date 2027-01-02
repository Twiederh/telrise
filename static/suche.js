// Suche über alle Einstellungen (Kopfzeile, nur Anlage ohne CME). Die Tabs laden ihre Karten erst beim Öffnen, deshalb
// steht hier ein Verzeichnis mit Schlagworten; dazu kommen die Beschriftungen schon geladener Karten und der Katalog
// der Cisco-Telefonfelder (cisco_felder.js). Neue Karte oder Option: hier eine Zeile ergänzen.
(() => {
  // [Titel, Karte, Schlagworte, Text in der Karte, zu dem gesprungen wird (sonst der Titel)]
  const VERZEICHNIS = [
    ["Kennwort für die Verwaltereinstellungen der Telefone", "cisco-verwalter-card", "admin zugang telefon sperren passwort pin geschützt einstellungen am telefon schutz cisco", "Kennwort für die Verwaltereinstellungen"],
    ["Anschlüsse", "anschluss-card", "nebenstelle teilnehmer nummer anlegen gerät telefon hinzufügen klingeldauer zugangsdaten sip kennwort"],
    ["Rufnummer eines Anschlusses", "anschluss-card", "e164 durchwahl interne nummer ändern umbenennen schattennummer muster absender", "Anschlüsse"],
    ["Amtsholung (0 vorwählen)", "anschluss-card", "amt null vorwahl externe leitung holen", "Amtsholung"],
    ["E-Mail und Adresse eines Anschlusses", "anschluss-card", "email uri sip adresse domain name@domain", "Anschlüsse"],
    ["Voicemail eines Anschlusses", "anschluss-card", "anrufbeantworter mailbox postfach pin mail nachrichten", "Anschlüsse"],
    ["Hinweis-Anruf bei gehaltenen Gesprächen", "anschluss-card", "halten übernehmen gehalten klingeln tischtelefon", "Tischtelefone klingeln kurz"],
    ["Gruppen (mehrere Telefone klingeln)", "gruppe-card", "sammelruf rufgruppe hunt klingeln gemeinsam", "Gruppen"],
    ["Leitungen zum Anbieter", "leitung-card", "provider trunk sip amt easybell sipgate giganetz fritzbox anmeldung registrar outbound proxy", "Leitungen"],
    ["Grenzen einer Leitung (Minuten, Ausland, 0900)", "leitung-card", "kosten limit sperre ausland sonderrufnummern gleichzeitig missbrauch", "Leitungen"],
    ["Rufnummern und ihre Ziele", "leitung-card", "eingehend ziel zuordnung did block msn", "Leitungen"],
    ["Notruf 110 und 112", "standort-card", "notrufleitung polizei feuerwehr standort", "Notrufleitung"],
    ["Standorte und Standort-Proxys", "standort-card", "wireguard tunnel zweigstelle außenstelle vpn koppeln", "Standorte"],
    ["Proxy (Server im Internet)", "rand-card", "rand vps wireguard tunnel unterwegs koppeln portainer reserve öffentliche ip adresse", "Proxy"],
    ["Automatisches Update des Proxys", "rand-card", "rand version aktualisieren", "Proxy"],
    ["Chat mit fremden XMPP-Adressen", "xmpp-card", "jabber nachrichten extern", "XMPP"],
    ["Cisco-Telefone verwalten", "cisco-card", "8845 8865 6901 ata mac neu starten anlegen nummer ändern tischtelefon", "Cisco-Telefone"],
    ["Cisco-Telefon vorab eintragen", "cisco-card", "neu anlegen hinzufügen automatisch registrieren provisionieren mac adresse", "Cisco-Telefone"],
    ["Admin-Tab in der App (Barcode scannen)", "anschluss-card", "administrator scanner mac adresse iphone softphone freischalten", "Anschlüsse"],
    ["MAC-Adresse eines Telefons ändern", "cisco-card", "tauschen austausch ersetzen telefon wechseln", "Cisco-Telefone"],
    ["Telefon verschlüsseln (TLS und SRTP)", "cisco-card", "sicher verschlüsselung cisco", "Cisco-Telefone"],
    ["VPN für Cisco-Telefone im Homeoffice", "cisco-vpn-card", "anyconnect openconnect ocserv zuhause unterwegs extern von außen", "VPN für Telefone"],
    ["Mehrere Leitungen auf einem Telefon", "cisco-card", "zweite nummer leitungstaste cisco", "Cisco-Telefone"],
    ["Cisco Jabber anbinden", "anschluss-card", "csf windows mac softphone cucm uds gerät anlegen", "Anschlüsse"],
    ["Beistellmodul am Telefon", "cisco-card", "bekem kem erweiterungsmodul tastenmodul key expansion module zusätzliche tasten 8851 8861 8865", "Cisco-Telefone"],
    ["Telefonvorlagen (gemeinsame Einstellungen)", "cisco-tpl-card", "templates vorlage gemeinsame einstellungen cisco tasten softkeys", "Telefonvorlagen"],
    ["Leitungstasten, BLF und Kurzwahl am Telefon", "cisco-btn-card", "phone button templates tasten besetztlampe zielwahl", "Leitungsvorlagen"],
    ["Softkeys (Tasten im Display)", "cisco-sk-card", "softkey templates bedienung tastenbelegung", "Bedienungsvorlagen"],
    ["Telefon-Konfiguration eines Telefons", "cisco-konfig-card", "cnf xml abweichung einzelnes telefon felder", "Telefon-Konfiguration"],
    ["Sprache der Telefone", "cisco-sprache-card", "deutsch englisch locale sprachpaket"],
    ["Telefon-Firmware", "cisco-fw-card", "aktualisieren software version loads hochladen update"],
    ["Hintergrundbilder der Telefone", "cisco-hg-card", "wallpaper bild display", "Hintergrundbilder"],
    ["Klingeltöne", "cisco-kt-card", "klingelton musik ton hochladen ringtone"],
    ["SIP-Trace", "trace-card", "mitschnitt fehlersuche wireshark pcap diagnose debug protokoll"],
    ["Ansagemenüs", "menue-card", "ivr sprachmenü taste drücken auswahl spracherkennung begrüßung"],
    ["Konferenzräume", "konferenz-card", "audiobrücke telefonkonferenz pin moderator"],
    ["Faxnummern", "fax-card", "fax empfangen mail t38"],
    ["Fax-API", "faxapi-card", "fax api programm scanner dr-scan schlüssel schnittstelle", "Fax-API"],
    ["Empfangene und gesendete Faxe", "faxablage-card", "fax ablage pdf", "Faxe"],
    ["KI-Empfang und KI-Assistent", "ki-card", "assistent sprachassistent openai gemini empfang türklingel nacht begrüßung"],
    ["Wartemusik und Musik beim Halten", "queue-card", "moh halten musik hochladen", "Wartemusik"],
    ["Warteschlangen", "queue-card", "queue hotline agenten verteilung mitglieder"],
    ["Plugins", "plugins-card", "plugin erweiterung zusatz hochladen installieren zip türöffner haustür", "Plugins"],
    ["Sprachpakete", "plugins-card", "sprache übersetzung language französisch hochladen installieren", "Sprachpakete"],
    ["Rufumleitung", "umleitung-card", "weiterleitung umleiten besetzt nichtmelden sofort"],
    ["Assistenz (Chef und Sekretariat)", "assistenz-card", "sekretärin sekretariat vorzimmer chef vertretung durchstellen durchbrechen ki-assistent"],
    ["Wahlberechtigung", "umleitung-card", "rechte sperren ausland darf wählen anrufe verbieten"],
    ["Reservierungen für Konferenzen", "reservierung-card", "termin kalender einladung einwählen raum webinar co-moderator moderatoren", "reservieren"],
    ["Konferenzen im Kalender", "outlook-card", "outlook add-in plugin termin kalender jitsi microsoft apple mac", "Konferenzen im Kalender"],
    ["Gesprächsprotokolle mit KI", "protokoll-card", "zusammenfassung mitschrift transkript claude openai gemini api schlüssel", "KI-Protokoll"],
    ["Videokonferenz-Räume", "videokonferenz-card", "videobrücke mcu video raum warteraum h265 webinar präsentator zuhörer browser link gäste aufnahme mp4 transkript abschrift moderator", "Videokonferenz"],
    ["Jitsi-Konferenzen", "jitsi-card", "jigasi einwahl warteraum lobby", "Jitsi"],
    ["Gesprächsaufzeichnung", "recording-card", "aufnahme mitschneiden aufnehmen ansage aufbewahren abschrift"],
    ["Benutzer", "users-card", "konto rechte administrator verwalter rolle stufe berechtigung sip adresse e-mail uri zuordnen"],
    ["Benutzervorlagen: was die Benutzerseite zeigt", "vorlagen-card", "template vorlage leistungsmerkmale benutzerseite freischalten ausblenden rechte features", "Benutzervorlagen"],
    ["Liste „Kollegen“ umbenennen", "users-card", "kollegen name familie team liste umbenennen kontakte", "Benutzer"],
    ["Besetztanzeige: verborgen oder unsichtbar", "users-card", "präsenz kollegen status kalender blf", "Benutzer"],
    ["Verfügbarkeit in der Liste „Kollegen“ anzeigen", "anschluss-card", "präsenz kollegen ausblenden verborgen haustür besetztanzeige", "Anschlüsse"],
    ["Anmeldung über Pocket ID", "oidc-card", "oidc sso single sign on login passkey"],
    ["Cisco Jabber: Anmeldeseite, Chat und Kalender", "jabber-card", "jabber kalender outlook besprechungen termine sso kennwort anmeldung softphone chat xmpp anwesenheit präsenz"],
    ["Windows-Anmeldung (Kerberos)", "windows-card", "sso single sign on kerberos spnego negotiate keytab spn windows domäne login anmeldung edge chrome gruppenrichtlinie"],
    ["Benutzer aus dem Active Directory", "ad-card", "ldap ad windows domäne abgleich gruppe anmeldung kennwort login administrator admin-gruppe automatisch einrichten provisionierung softphone qr-code mail testgruppe"],
    ["Stimme und Begrüßung der Voicemail", "vmansagen-card", "ansage anrufbeantworter sprecher ki-stimme hörprobe begrüßungstext gemini sulafat iapetus", "Voicemail-Ansagen"],
    ["Anrufer sperren (Sperrliste, Ausnahmen)", "anrufsperre-card", "blacklist whitelist blockieren belästigung spam werbung rufnummer anonym unterdrückt ausland vorwahl ki-empfang", "Anrufer sperren"],
    ["Gesperrte IP-Adressen", "sperren-card", "fail2ban ban angriff ip blockiert"],
    ["Redundanz (zweiter Server)", "redundanz-card", "ausfall failover zweitserver umschalten koppeln gemeinsame adresse virtuelle ip", "Server"],
    ["Telefonbuch", "phonebook-card", "adressbuch kontakte vcard import verzeichnis carddav"],
    ["Module ein- und ausschalten", "module-card", "funktion aktivieren deaktivieren abschalten", "Module"],
    ["Einrichtung prüfen", "setup-card", "status dns ports prüfung assistent", "Einrichtung"],
    ["Adressen nach draußen (erlaubte Domains)", "domain-card", "sip uri webex sperren domain regel", "Adressen nach draußen"],
    ["Chat: Nachrichten aufbewahren", "chat-card", "löschen tage nachrichten", "Chat"],
    ["Softphone-Apps und Geräte", "phoneapp-card", "iphone ipad mac windows android app qr code mobilgerät gerät anlegen schlüssel", "Telrise Softphone"],
    ["Benutzer dürfen in den Softphones aufnehmen", "phoneapp-card", "aufnahme app verbieten abschalten mitschneiden", "aufnehmen"],
    ["Gateway für die Apps", "phoneapp-card", "dns name server adresse sip port tls", "Gateway"],
    ["Push-Benachrichtigungen (Apple und Android)", "phoneapp-card", "apns fcm push zentraler dienst schlüssel p8", "Push"],
    ["Weitere SIP-Domains", "phoneapp-card", "alias domain adresse", "Weitere SIP-Domains"],
    ["DNS-Einträge (SRV) anlegen und korrigieren", "phoneapp-card", "srv dns all-inkl kas xmpp domain nameserver", "Weitere SIP-Domains"],
    ["Zertifikat (Let's Encrypt)", "acme-card", "ssl tls https acme erneuern dns", "Zertifikat"],
    ["Server und Netz", "server-card", "ip adresse port web host realm protokollstufe"],
    ["Sprache der Mails und Telefone", "sprache-card", "englisch deutsch language übersetzung mail benachrichtigung", "Sprache der Mails und Telefone"],
    ["E-Mail-Versand (SMTP)", "mail-card", "mailserver absender testmail postausgang", "E-Mail-Versand"],
    ["Admin-Passwort und Zugriff von außen", "zugriff-card", "login kennwort ändern zweiter faktor totp verwaltung internet netze administrator weboberfläche", "Anmeldung und Zugriff"],
    ["Zugriff für KI-Assistenten (MCP)", "mcp-card", "claude ki assistent schnittstelle api schlüssel token model context protocol", "Zugriff für KI-Assistenten"],
    ["Dienste und Updates", "dienste-card", "aktualisieren version neue container neustart zurück"],
    ["Support", "support-card", "hilfe fernwartung fernzugriff support-id tunnel techniker"],
    ["Support-Tickets", "tickets-card", "hilfe fehler melden frage bildschirmfoto screenshot protokoll log ticket"],
    ["Kommandozeile sperren", "zugang-card", "ssh konsole terminal cli shell wartungszugang wartungsschlüssel temporär befristet"],
    ["Sicherung anlegen und einspielen", "dienste-card", "backup restore wiederherstellen herunterladen", "Sicherungen"],
    ["Automatische Sicherung und Updates", "wartung-card", "backup smb freigabe nas zeitplan nachts"],
    ["Kennwort für Sicherungen", "wartung-card", "backup verschlüsseln verschlüsselung passwort tse download freigabe", "Sicherung auf eine SMB-Freigabe"],
  ];
  // gleichbedeutende Wörter: Wer eines tippt, findet auch die anderen
  const GLEICH = [["kennwort", "passwort", "password", "pin"], ["admin", "verwalter", "administrator"], ["umleitung", "weiterleitung"],
    ["voicemail", "anrufbeantworter", "mailbox", "postfach"], ["telefonbuch", "adressbuch", "kontakte"], ["aufnahme", "aufzeichnung", "mitschnitt"],
    ["backup", "sicherung"], ["update", "aktualisieren"], ["display", "bildschirm", "anzeige"], ["anbieter", "provider"], ["zertifikat", "ssl"],
    ["sperren", "blockieren", "gesperrt"], ["klingelton", "klingeltoene"], ["mail", "email"], ["nebenstelle", "anschluss"], ["template", "vorlage"]];
  const FUELL = new Set("der die das den dem des ein eine einen einer und oder mit per zu zum zur im in am an auf aus fuer von vom bei ist wo wie ich man".split(" "));

  const norm = (s) => String(s).toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .replace(/e-mail/g, "email").replace(/[^a-z0-9]+/g, " ").trim();
  // Tippfehler: Abstand mit Vertauschen benachbarter Buchstaben, abgebrochen ab max
  function nah(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return false;
    let vv = [], v = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i++) {
      const z = [i];
      for (let j = 1; j <= b.length; j++) {
        z[j] = Math.min(v[j] + 1, z[j - 1] + 1, v[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) z[j] = Math.min(z[j], vv[j - 2] + 1);
      }
      vv = v; v = z;
    }
    return v[b.length] <= max;
  }
  // 0 = kein Treffer
  function wert(wort, titel, rest) {
    const punkte = (w) => ` ${titel}`.includes(` ${w}`) ? 10 : titel.includes(w) ? 8 : ` ${rest}`.includes(` ${w}`) ? 5 : w.length > 2 && rest.includes(w) ? 3 : 0;
    let p = punkte(wort);
    const max = wort.length >= 9 ? 2 : wort.length >= 5 ? 1 : 0;
    for (const g of GLEICH)
      if (g.some(x => x === wort || (wort.length > 3 && x.startsWith(wort)) || (max && nah(wort, x, max)))) for (const x of g) p = Math.max(p, punkte(x) * 0.8);
    if (!p && max) for (const w of `${titel} ${rest}`.split(" ")) if (nah(wort, w, max) || (w.length > wort.length && nah(wort, w.slice(0, wort.length), max))) return 2;
    return p;
  }

  const text = (el) => [...el.childNodes].filter(n => n.nodeType === 3 || !/^(INPUT|SELECT|TEXTAREA|BUTTON|SPAN)$/.test(n.nodeName)).map(n => n.textContent).join(" ").replace(/\s+/g, " ").trim();
  const tab = (karte) => document.getElementById(karte)?.closest("section.tab-panel");
  const modulAus = (karte) => { const k = document.getElementById(karte)?.closest("[data-modul]"); return !!k && k.dataset.modulAus === "1"; };

  const knopfWeg = (karte) => document.querySelector(`nav.tabs button[data-tab="${tab(karte).id.slice(4)}"]`)?.hidden;

  function eintraege() {
    const T = window.T || (s => s);        // andere Sprache (i18n.js): Titel übersetzt, gefunden wird auch das deutsche Wort
    const liste = VERZEICHNIS.map(([titel, karte, worte, ziel]) => ({ titel: T(titel), karte, ziel: T(ziel || titel),
      worte: `${worte} ${titel} ${T(worte)}` }));
    for (const k of document.querySelectorAll("section.card[data-suche]"))      // Tabs der Plugins (plugins.py, suche in plugin.json)
      liste.push({ titel: T(k.dataset.titel), karte: k.id, worte: `${k.dataset.suche} ${k.dataset.titel}`, ziel: T(tab(k.id).dataset.label) });
    const da = new Set(liste.flatMap(e => [e.karte + norm(e.titel), e.karte + norm(e.ziel)]));
    for (const el of document.querySelectorAll("section.tab-panel section.card :is(h2,h3,label,summary,legend)")) {
      const t = text(el), karte = el.closest("section.card").id, k = karte + norm(t);
      if (t.length < 3 || t.length > 120 || !norm(t) || da.has(k)) continue;
      da.add(k);
      liste.push({ titel: t, karte, worte: "", ziel: t });
    }
    if (window.CISCO_FELDER?.katalog) for (const f of CISCO_FELDER.katalog())
      liste.push({ titel: T(f.titel), karte: "cisco-tpl-card", worte: `cisco telefon ${f.gruppe} ${f.name} ${f.titel}`, ziel: T("Telefonvorlagen"), feld: f.gruppe });
    // was es hier nicht gibt (z. B. ohne Dienste-Agent), nicht anbieten; ausgeschaltete Module schon
    return liste.filter(e => tab(e.karte) && (modulAus(e.karte) || !(document.getElementById(e.karte).hidden || knopfWeg(e.karte))));
  }
  function suchen(frage) {
    let worte = norm(frage).split(" ").filter(w => w && !FUELL.has(w));
    if (!worte.length) return [];
    const alle = eintraege().map(e => {
      const t = norm(e.titel), r = norm(`${e.worte} ${tab(e.karte).dataset.label}`);
      const p = worte.map(w => wert(w, t, r));
      return { ...e, treffer: p.filter(Boolean).length, punkte: p.reduce((a, b) => a + b, 0) - (e.feld ? 6 : 0) };
    }).filter(e => e.treffer);
    // möglichst alle Wörter; passt kein Eintrag zu allen, die mit den meisten
    const best = Math.max(0, ...alle.map(e => e.treffer));
    return alle.filter(e => e.treffer === best && best * 2 >= worte.length).sort((a, b) => b.punkte - a.punkte).slice(0, 12);
  }

  // ---------------- Sprung ----------------
  let lauf = 0;
  function zeigen(e) {
    if (modulAus(e.karte)) { location.hash = "module"; return; }
    const dies = ++lauf, karte = document.getElementById(e.karte), ziel = norm(e.ziel), bis = Date.now() + 6000;
    location.hash = tab(e.karte).id.slice(4);
    const finden = () => [...karte.querySelectorAll("h2,h3,label,summary,legend,th")].find(x => norm(text(x)).includes(ziel));
    if (!finden()) (karte.hidden ? tab(e.karte) : karte).scrollIntoView({ block: "start" });      // schon hin, solange die Karte lädt
    (function warten() {
      if (dies !== lauf) return;
      const el = finden();
      if (!el && Date.now() < bis) return setTimeout(warten, 150);      // die Karte lädt noch
      const z = karte.hidden ? tab(e.karte) : el || karte;
      for (let d = z.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
      z.scrollIntoView({ block: "center" });
      if (z.matches("h2") || z === karte) karte.scrollIntoView({ block: "start" });
      const m = z.matches("h2") ? karte : z;
      m.classList.remove("suche-ziel"); void m.offsetWidth; m.classList.add("suche-ziel");
      setTimeout(() => m.classList.remove("suche-ziel"), 3500);
    })();
  }

  // ---------------- Oberfläche ----------------
  const stil = document.createElement("style");
  stil.textContent = `
    .suche{position:relative;flex:0 1 340px;min-width:180px}
    .suche input{margin:0}
    .suche ul{position:absolute;top:calc(100% + 6px);right:0;width:max(100%,min(440px,90vw));margin:0;padding:4px;list-style:none;max-height:70vh;overflow:auto;
      background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:0 8px 28px rgba(0,0,0,.22);z-index:20}
    .suche li{padding:7px 10px;border-radius:7px;cursor:pointer}
    .suche li[aria-selected=true]{background:var(--line)}
    .suche li.leer{cursor:default;color:var(--muted)}
    .suche li small{display:block;color:var(--muted);font-size:12px}
    section.card{scroll-margin-top:72px}
    @keyframes suche-ziel{0%,60%{box-shadow:0 0 0 3px var(--accent)}100%{box-shadow:0 0 0 3px transparent}}
    .suche-ziel{animation:suche-ziel 3.4s ease-out;border-radius:6px}
    @media(max-width:700px){header{flex-wrap:wrap}.suche{order:9;flex:1 1 100%}.suche ul{left:0;width:100%}}`;
  document.head.appendChild(stil);
  const box = document.createElement("div");
  box.className = "suche";
  box.innerHTML = `<input type="search" placeholder="Einstellung suchen …" aria-label="Einstellung suchen" autocomplete="off" role="combobox"
    aria-expanded="false" aria-controls="suche-liste" title="Taste / springt hierher"><ul id="suche-liste" role="listbox" hidden></ul>`;
  document.querySelector("header .spacer").after(box);
  const feld = box.querySelector("input"), ul = box.querySelector("ul");
  let funde = [], wahl = 0;
  const zu = () => { ul.hidden = true; feld.setAttribute("aria-expanded", "false"); };
  const markieren = () => ul.querySelectorAll("li[data-i]").forEach((li, i) => {
    li.setAttribute("aria-selected", i === wahl); if (i === wahl) li.scrollIntoView({ block: "nearest" });
  });
  function malen() {
    funde = suchen(feld.value); wahl = 0;
    if (!norm(feld.value)) return zu();
    ul.replaceChildren(...(funde.length ? funde.map((e, i) => {
      const li = document.createElement("li"), s = document.createElement("small");
      li.dataset.i = i; li.setAttribute("role", "option"); li.textContent = e.titel;
      s.textContent = "Tab " + tab(e.karte).dataset.label + (e.feld ? ` › ${"Telefonvorlage oder Telefon-Konfiguration"} › ${e.feld}` : "") + (modulAus(e.karte) ? " · Modul ausgeschaltet" : "");
      li.append(s);
      return li;
    }) : [Object.assign(document.createElement("li"), { className: "leer", textContent: "Nichts gefunden. Versuch es mit einem anderen Wort." })]));
    ul.hidden = false; feld.setAttribute("aria-expanded", "true");
    markieren();
  }
  const nehmen = (i) => { const e = funde[i]; if (!e) return; zu(); feld.blur(); zeigen(e); };
  feld.addEventListener("input", malen);
  feld.addEventListener("focus", malen);
  feld.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (funde.length) { wahl = (wahl + (e.key === "ArrowDown" ? 1 : -1) + funde.length) % funde.length; markieren(); }
    } else if (e.key === "Enter") { e.preventDefault(); nehmen(wahl); }
    else if (e.key === "Escape") { feld.value = ""; zu(); feld.blur(); }
  });
  ul.addEventListener("mousedown", (e) => { e.preventDefault(); const li = e.target.closest("li[data-i]"); if (li) nehmen(+li.dataset.i); });
  feld.addEventListener("blur", zu);
  addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.("input,textarea,select,[contenteditable]")) return;
    e.preventDefault(); feld.focus(); feld.select();
  });
})();
