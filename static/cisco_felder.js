// Feldansicht der Telefondateien (SEP<MAC>.cnf.xml, ATA…) im Tab „Cisco-Telefone“: Optionen als Text- und Auswahlfelder.
// Maßgeblich bleibt der XML-Text im Textfeld: Jede Änderung eines Felds ersetzt dort genau diesen Wert, gespeichert wird
// der Text (cisco_dateien.js). Bedeutung der Werte nach usecallmanager.nz/sepmac-cnf-xml.html; was dort nicht erklärt ist,
// bleibt ein Textfeld.
window.CISCO_FELDER = (() => {
  // ---------------- XML-Text: Elemente mit ihren Stellen ----------------
  const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
  const lesen = (s) => s.replace(/&(#x[0-9a-f]+|#\d+|\w+);/gi, (m, n) => n[0] !== "#" ? ENT[n] ?? m
    : String.fromCodePoint(/^#x/i.test(n) ? parseInt(n.slice(2), 16) : +n.slice(1)));
  const schreiben = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  // Liste der Elemente, Pfade wie phonecfg.index(): device/sipProfile[1]/sipLines[1]/line[1]
  function zerlegen(text) {
    const re = /<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<!\[CDATA\[[\s\S]*?\]\]>|<![^>]*>|<\/([^\s>]+)\s*>|<([^\s\/>]+)((?:"[^"]*"|'[^']*'|[^>"'])*?)(\/?)>/g;
    const liste = [], stapel = [];
    const fehler = (i, t) => { throw new Error(`Zeile ${text.slice(0, i).split("\n").length}: ${t}`); };
    let m;
    while ((m = re.exec(text))) {
      if (m[1]) {
        const e = stapel.pop();
        if (!e || e.tag !== m[1]) fehler(m.index, `</${m[1]}> passt nicht` + (e ? ` (offen ist <${e.tag}>)` : ""));
        e.innenEnde = m.index; e.ende = re.lastIndex;
      } else if (m[2]) {
        const v = stapel[stapel.length - 1], tag = m[2];
        if (!v && liste.length) fehler(m.index, "mehr als ein Wurzelelement");
        if (v) v.zahl[tag] = (v.zahl[tag] || 0) + 1;
        const e = { tag, attr: m[3].trim(), start: m.index, innen: re.lastIndex, innenEnde: re.lastIndex, ende: re.lastIndex,
                    leer: !!m[4], kinder: 0, zahl: {}, vater: v || null, pfad: v ? `${v.pfad}/${tag}[${v.zahl[tag]}]` : tag };
        if (v) v.kinder++;
        liste.push(e);
        if (!e.leer) stapel.push(e);
      }
    }
    if (stapel.length) fehler(stapel[stapel.length - 1].start, `<${stapel[stapel.length - 1].tag}> wird nicht geschlossen`);
    if (!liste.length) fehler(0, "kein XML");
    for (const e of liste) if (!e.kinder) e.wert = lesen(text.slice(e.innen, e.innenEnde).replace(/<!--[\s\S]*?-->/g, "")).trim();
    return liste;
  }
  const finde = (text, pfad) => zerlegen(text).find(e => e.pfad === pfad);
  function setzen(text, pfad, wert) {
    const e = finde(text, pfad);
    if (!e || e.kinder) return text;
    if (e.leer) return text.slice(0, e.start) + `<${e.tag}${e.attr ? " " + e.attr : ""}>${schreiben(wert)}</${e.tag}>` + text.slice(e.ende);
    return text.slice(0, e.innen) + schreiben(wert) + text.slice(e.innenEnde);
  }
  function entfernen(text, pfad) {
    const e = finde(text, pfad);
    if (!e) return text;
    return text.slice(0, e.start) + text.slice(e.ende).replace(/^[ \t]*\r?\n/, "");
  }
  function einfuegen(text, vater, tag, wert) {
    const v = finde(text, vater);
    if (!v || v.leer) return text;
    const vor = text.slice(0, v.innenEnde);
    return vor + (vor.endsWith("\n") ? "" : "\n") + `<${tag}>${schreiben(wert)}</${tag}>\n` + text.slice(v.innenEnde);
  }

  // ---------------- Katalog ----------------
  const AUS_EIN = [["0", "aus"], ["1", "ein"]], EIN_AUS = [["0", "ein"], ["1", "aus"]], JN = [["true", "ja"], ["false", "nein"]];
  const HM = "Stunden:Minuten, z. B. 07:30", TAGE = "Tage mit Komma: 1 = Sonntag, 2 = Montag … 7 = Samstag";
  const KLINGEL = [["0", "Vorgabe des Telefons"], ["1", "aus"], ["2", "nur blinken"], ["3", "einmal klingeln"], ["4", "klingeln"]];
  const ZONEN = ["W. Europe Standard/Daylight Time", "GMT Standard/Daylight Time", "Greenwich Standard Time", "Romance Standard/Daylight Time",
    "Central Europe Standard/Daylight Time", "E. Europe Standard/Daylight Time", "GTB Standard/Daylight Time", "Russian Standard/Daylight Time",
    "Azores Standard/Daylight Time", "Eastern Standard/Daylight Time", "Central Standard/Daylight Time", "Mountain Standard/Daylight Time",
    "Pacific Standard/Daylight Time", "India Standard Time", "China Standard/Daylight Time", "Tokyo Standard Time"].map(z => [z, z]);
  const GRUPPEN = ["Leitung und Klingeln", "Anzeige und Ruhezeiten", "Ton und Codecs", "Video und Kamera", "Anruffunktionen",
    "Bedienung am Telefon", "Netzwerk und Zugriff", "Adressen und Dienste", "Datum, Sprache und Töne", "SIP-Zeiten und Protokoll",
    "Von telrise verwaltet", "Weitere Optionen"];
  const [LEITUNG, ANZEIGE, TON, VIDEO, RUF, BEDIEN, NETZ, URLS, DATUM, SIP, FEST, REST] = GRUPPEN;
  // Schlüssel „vater/tag“ oder „tag“; l = Name, g = Gruppe, w = Auswahl (w69 beim 6901), z = [von, bis], h = Hinweis, fest = nur ansehen,
  // ort = Element, in dem die Option ergänzt werden kann, v = Wert beim Ergänzen, m = Telefone (88 = nur 88xx)
  const VC = "device/vendorConfig[1]", SP = "device/sipProfile[1]", SF = SP + "/sipCallFeatures[1]", LN = SP + "/sipLines[1]/line[1]", D = "device";
  const K = {
    "line/featureLabel": { l: "Beschriftung der Leitungstaste", g: LEITUNG, h: "höchstens 30 Zeichen" },
    "line/displayName": { l: "Anzeigename der Leitung", g: LEITUNG, h: "höchstens 30 Zeichen" },
    "sipProfile/phoneLabel": { l: "Text oben im Display", g: ANZEIGE, h: "höchstens 12 Zeichen" },
    ringSettingIdle: { l: "Klingeln, wenn frei", g: LEITUNG, w: KLINGEL },
    ringSettingActive: { l: "Klingeln im Gespräch", g: LEITUNG, w: [...KLINGEL, ["5", "nur Piepton"]] },
    messageWaitingLampPolicy: { l: "Anzeige neuer Nachrichten", g: LEITUNG, w: [["0", "Lampe und Symbol (nur erste Leitung)"], ["1", "Symbol (nur erste Leitung)"],
      ["2", "Lampe (nur erste Leitung)"], ["3", "Lampe und Symbol"], ["4", "nur Symbol"], ["5", "nur Lampe"], ["6", "keine"]] },
    messageWaitingAMWI: { l: "Ton beim Abheben bei neuer Nachricht", g: LEITUNG, w: AUS_EIN, ort: LN, v: "1" },
    messagesNumber: { l: "Nummer der Nachrichtentaste", g: LEITUNG, h: "*98 = Voicemail der Anlage" },
    autoAnswerEnabled: { l: "Automatisch annehmen", g: LEITUNG, w: AUS_EIN },
    autoAnswerMode: { l: "Automatisch annehmen über", g: LEITUNG, w: [["Auto Answer with Speakerphone", "Lautsprecher"], ["Auto Answer with Headset", "Headset"]],
      ort: LN + "/autoAnswer[1]", v: "Auto Answer with Speakerphone" },
    callWaiting: { l: "Anklopfen", g: LEITUNG, w: AUS_EIN, w69: [["1", "aus"], ["3", "ein"]] },
    maxNumCalls: { l: "Gespräche gleichzeitig", g: LEITUNG, z: [1, 200] },
    busyTrigger: { l: "Besetzt ab Anrufen", g: LEITUNG, z: [1, 200] },
    callerName: { l: "Weiterleitung: Name des Anrufers zeigen", g: LEITUNG, w: JN },
    callerNumber: { l: "Weiterleitung: Nummer des Anrufers zeigen", g: LEITUNG, w: JN },
    redirectedNumber: { l: "Weiterleitung: weitergeleitete Nummer zeigen", g: LEITUNG, w: JN },
    dialedNumber: { l: "Weiterleitung: gewählte Nummer zeigen", g: LEITUNG, w: JN },
    minimumRingVolume: { l: "Kleinste Klingellautstärke", g: LEITUNG, z: [0, 15], h: "0 bis 15", ort: VC, v: "0" },
    adminConfigurableRinger: { l: "Klingelton fest vorgeben", g: LEITUNG, w: [["0", "nein"], ["1", "Sunrise"], ["2", "Chirp 1"], ["3", "Chirp 2"]], ort: VC, v: "0", m: 88 },

    daysDisplayNotActive: { l: "Display aus an diesen Tagen", g: ANZEIGE, h: TAGE, ort: VC, v: "1,7" },
    displayOnTime: { l: "Display an ab", g: ANZEIGE, h: HM, ort: VC, v: "07:30" },
    displayOnDuration: { l: "Display an für", g: ANZEIGE, h: HM, ort: VC, v: "10:30" },
    displayIdleTimeout: { l: "Display aus nach Ruhe", g: ANZEIGE, h: "Stunden:Minuten, z. B. 00:10", ort: VC, v: "00:10" },
    displayOnWhenIncomingCall: { l: "Display bei Anruf einschalten", g: ANZEIGE, w: AUS_EIN, ort: VC, v: "1" },
    displayRefreshRate: { l: "Bildwiederholung", g: ANZEIGE, w: [["0", "normal"], ["1", "gegen Flimmern"]], ort: VC, v: "0" },
    daysBacklightNotActive: { l: "Beleuchtung aus an diesen Tagen", g: ANZEIGE, h: TAGE, ort: VC, v: "1,7" },
    backlightOnTime: { l: "Beleuchtung an ab", g: ANZEIGE, h: HM, ort: VC, v: "07:30" },
    backlightOnDuration: { l: "Beleuchtung an für", g: ANZEIGE, h: HM, ort: VC, v: "10:30" },
    backlightIdleTimeout: { l: "Beleuchtung aus nach Ruhe", g: ANZEIGE, h: "Stunden:Minuten, z. B. 00:10", ort: VC, v: "00:10" },
    backlightOnWhenIncomingCall: { l: "Beleuchtung bei Anruf einschalten", g: ANZEIGE, w: AUS_EIN, ort: VC, v: "1" },
    defaultWallpaperFile: { l: "Hintergrundbild vorgeben", g: ANZEIGE, h: "Dateiname; dazu „Hintergrundbild wählbar“ auf nein", ort: VC, v: "", m: 88 },
    backgroundImageAccess: { l: "Hintergrundbild wählbar", g: ANZEIGE, w: JN, ort: "device/commonProfile[1]", v: "true" },
    callLogBlfEnabled: { l: "Besetztanzeige in der Anrufliste", g: ANZEIGE, w: AUS_EIN, w69: [["1", "aus"], ["3", "ein"]] },
    incomingCallToastTimer: { l: "Meldung bei Anruf (Sekunden)", g: ANZEIGE, z: [0, 60], h: "0 = keine Meldung", ort: VC, v: "5" },
    actionableAlert: { l: "Anrufmeldung unten im Display", g: ANZEIGE, w: AUS_EIN, ort: VC, v: "1", m: 88 },
    kemOneColumn: { l: "Tastenmodul einspaltig", g: ANZEIGE, w: AUS_EIN, ort: VC, v: "0" },

    g722CodecSupport: { l: "G.722 (HD-Sprache)", g: TON, w: [["0", "Vorgabe des Telefons"], ["1", "aus"], ["2", "ein"]], ort: VC, v: "2" },
    advertiseG722Codec: { l: "G.722 anbieten", g: TON, w: [["0", "nein"], ["1", "ja"], ["2", "Vorgabe des Telefons"]] },
    preferredCodec: { l: "Bevorzugter Codec", g: TON, h: "telrise setzt g722, beim ATA g711ulaw", w: [["g722", "G.722"], ["g711alaw", "G.711 A-law"], ["g711ulaw", "G.711 µ-law"], ["none", "keiner"]] },
    enableVad: { l: "Sprachpausen unterdrücken (VAD)", g: TON, w: JN },
    handsetWidebandEnable: { l: "Breitband am Hörer", g: TON }, headsetWidebandEnable: { l: "Breitband am Headset", g: TON },
    handsetWidebandUIControl: { l: "Breitband am Hörer am Telefon einstellbar", g: TON }, headsetWidebandUIControl: { l: "Breitband am Headset am Telefon einstellbar", g: TON },
    disableSpeaker: { l: "Lautsprecher sperren", g: TON, w: JN, ort: VC, v: "false" },
    disableSpeakerAndHeadset: { l: "Lautsprecher und Headset sperren", g: TON, w: JN, ort: VC, v: "false" },
    enableGroupListen: { l: "Lauthören (Hörer und Lautsprecher)", g: TON, w: JN, ort: VC, v: "true" },
    ehookEnable: { l: "Headset mit elektronischem Gabelumschalter", g: TON, w: AUS_EIN, ort: VC, v: "1" },
    bluetooth: { l: "Bluetooth", g: TON, w: AUS_EIN, ort: VC, v: "1", m: 88, h: "nur 8845, 8851, 8861, 8865" },
    recordingTone: { l: "Regelmäßiger Hinweiston im Gespräch", g: TON, w: AUS_EIN, ort: VC, v: "0" },
    recordingToneLocalVolume: { l: "Hinweiston: Lautstärke hier (%)", g: TON, z: [0, 100], ort: VC, v: "100" },
    recordingToneRemoteVolume: { l: "Hinweiston: Lautstärke Gegenseite (%)", g: TON, z: [0, 100], ort: VC, v: "50" },
    lowerYourVoiceAlert: { l: "Hinweis bei lautem Sprechen", g: TON, w: AUS_EIN, ort: VC, v: "0", m: 88 },

    videoCapability: { l: "Video", g: VIDEO, w: AUS_EIN },
    ciscoCamera: { l: "Kamera", g: VIDEO, w: AUS_EIN },

    callHoldRingback: { l: "Nachklingeln gehaltener Gespräche", g: RUF, w: AUS_EIN, h: "klingelt, wenn die Gegenseite beim Halten auflegt" },
    semiAttendedTransfer: { l: "Verbinden schon während des Klingelns", g: RUF, w: JN },
    transferOnhookEnabled: { l: "Verbinden durch Auflegen", g: RUF, w: JN, ort: SP, v: "true" },
    anonymousCallBlock: { l: "Anonyme Anrufe abweisen", g: RUF, w: AUS_EIN, w69: [["1", "nein"], ["3", "ja"]] },
    callerIdBlocking: { l: "Eigene Nummer unterdrücken", g: RUF, w: AUS_EIN, w69: [["1", "nein"], ["3", "ja"]] },
    localCfwdEnable: { l: "Rufumleitung am Telefon", g: RUF, w: JN }, cnfJoinEnabled: { l: "Konferenz: Gespräche zusammenführen", g: RUF, w: JN },
    remoteCcEnable: { l: "Fernsteuerung durch die Anlage", g: RUF, w: JN, h: "muss „ja“ sein" },
    dndControl: { l: "Nicht stören: Verhalten", g: RUF },
    dndCallAlert: { l: "Nicht stören: Anruf melden", g: RUF, w: [["0", "gar nicht"], ["1", "nur blinken"], ["5", "nur Piepton"]] },
    dndReminderTimer: { l: "Nicht stören: Erinnerungston alle (Minuten)", g: RUF, z: [0, 999], ort: D, v: "5" },
    uriDialingDisplayPreference: { l: "Adressen anzeigen als", g: RUF, w: [["0", "name@domain"], ["1", "nur Name"]], ort: SF, v: "0" },
    alwaysUsePrimeLine: { l: "Abheben nimmt immer die erste Leitung", g: RUF, w: JN, ort: SP, v: "false" },
    autoSelectLineEnable: { l: "Ankommenden Anruf auf jeder Leitung auswählen", g: RUF, w: AUS_EIN, ort: VC, v: "1" },
    autoCallSelect: { l: "Ankommenden Anruf auswählen", g: RUF, w: AUS_EIN, ort: VC, v: "1" },
    dialToneFromReleaseKey: { l: "Nach dem Auflegen gleich neu wählen", g: RUF, w: AUS_EIN, ort: VC, v: "0" },
    autoAnswerTimer: { l: "Automatisch annehmen nach (Sekunden)", g: RUF, z: [0, 60], ort: SP, v: "1" },

    settingsAccess: { l: "Menü „Einstellungen“", g: BEDIEN, w: [["0", "gesperrt"], ["1", "erlaubt"]], ort: VC, v: "1" },
    phonePassword: { l: "Kennwort für Einstellungen am Telefon", g: BEDIEN },
    phonePersonalization: { l: "Hintergrund und Klingelton aus der Ferne setzen", g: BEDIEN, w: AUS_EIN, ort: D, v: "1" },
    softKeyFile: { l: "Datei der Display-Tasten", g: BEDIEN }, dialTemplate: { l: "Datei des Wählplans", g: BEDIEN },
    moreKeyReversionTimer: { l: "Taste „Mehr“ springt zurück nach (Sekunden)", g: BEDIEN, z: [0, 30], h: "0 = nie", ort: VC, v: "5" },
    holdResumeKey: { l: "Taste „Halten“", g: BEDIEN, w: [["0", "halten und fortsetzen"], ["1", "nur halten"]], ort: VC, v: "0", m: 88 },
    simplifiedNewCall: { l: "Vereinfachtes Wählfenster", g: BEDIEN, w: AUS_EIN, ort: VC, v: "0", m: 88 },
    lineMode: { l: "Rechte Tasten als Leitungstasten", g: BEDIEN, w: AUS_EIN, ort: VC, v: "1", m: 88 },
    showCallHistoryForSelectedLine: { l: "Anrufliste nur für die gewählte Leitung", g: BEDIEN, w: AUS_EIN, ort: VC, v: "0" },
    disableLocalSpeedDialConfig: { l: "Kurzwahl am Telefon sperren", g: BEDIEN, w: JN },
    usb1: { l: "USB-Anschluss 1", g: BEDIEN, w: AUS_EIN, ort: VC, v: "1" }, usb2: { l: "USB-Anschluss 2", g: BEDIEN, w: AUS_EIN, ort: VC, v: "1" },

    webAccess: { l: "Webseite des Telefons", g: NETZ, w: EIN_AUS, ort: VC, v: "0" },
    webProtocol: { l: "Webseite über", g: NETZ, w: [["0", "HTTP und HTTPS"], ["1", "nur HTTPS"]], ort: VC, v: "0" },
    sshAccess: { l: "SSH-Zugang", g: NETZ, w: EIN_AUS, ort: VC, v: "1" },
    sshUserId: { l: "SSH-Benutzer", g: NETZ }, sshPassword: { l: "SSH-Kennwort", g: NETZ },
    pcPort: { l: "PC-Anschluss", g: NETZ, w: EIN_AUS, ort: VC, v: "0" },
    spanToPCPort: { l: "Netzverkehr am PC-Anschluss spiegeln", g: NETZ, w: EIN_AUS, ort: VC, v: "1" },
    voiceVlanAccess: { l: "Sprach-VLAN am PC-Anschluss", g: NETZ, w: AUS_EIN, ort: VC, v: "0" },
    enableCdpSwPort: { l: "CDP am Netzanschluss", g: NETZ, w: AUS_EIN, ort: VC, v: "1" }, enableCdpPcPort: { l: "CDP am PC-Anschluss", g: NETZ, w: AUS_EIN, ort: VC, v: "1" },
    enableLldpSwPort: { l: "LLDP am Netzanschluss", g: NETZ, w: AUS_EIN, ort: VC, v: "1" }, enableLldpPcPort: { l: "LLDP am PC-Anschluss", g: NETZ, w: AUS_EIN, ort: VC, v: "1" },
    wifi: { l: "WLAN", g: NETZ, w: AUS_EIN, ort: VC, v: "0", m: 88, h: "nur 8861 und 8865" },
    ipAddressMode: { l: "IP-Version", g: NETZ, w: [["0", "IPv4"], ["1", "IPv6"], ["2", "IPv4 und IPv6"]], ort: D, v: "0" },
    peerFirmwareSharing: { l: "Firmware von anderen Telefonen holen", g: NETZ, w: AUS_EIN, ort: VC, v: "0" },
    dscpForAudio: { l: "DSCP Sprache", g: NETZ }, dscpVideo: { l: "DSCP Video", g: NETZ },
    dscpForSCCPPhoneServices: { l: "DSCP Dienste", g: NETZ }, dscpForCm2Dvce: { l: "DSCP Signalisierung", g: NETZ },
    startMediaPort: { l: "RTP-Ports von", g: NETZ, z: [1024, 65535] }, stopMediaPort: { l: "RTP-Ports bis", g: NETZ, z: [1024, 65535] },

    directoryURL: { l: "Adressbuch (URL)", g: URLS }, servicesURL: { l: "Dienste-Taste (URL)", g: URLS }, messagesURL: { l: "Nachrichtentaste (URL)", g: URLS, h: "geht der Nummer vor" },
    idleURL: { l: "Ruhebildschirm (URL)", g: URLS }, idleTimeout: { l: "Ruhebildschirm nach (Sekunden)", g: URLS, z: [0, 99999] },
    authenticationURL: { l: "Anmeldung für Fernsteuerung (URL)", g: URLS, h: "leer = alles erlaubt" },
    problemReportUploadURL: { l: "Problemberichte hochladen nach (URL)", g: URLS, ort: VC, v: "", m: 88 },
    provisioning: { l: "Dienste und URLs", g: URLS, w: [["0", "nur Dienste"], ["1", "nur URLs"], ["2", "beides"]] },
    "phoneService/name": { l: "Name", g: URLS }, "phoneService/url": { l: "Adresse", g: URLS }, "phoneService/phoneLabel": { l: "Beschriftung", g: URLS },
    "phoneService/vendor": { l: "Hersteller", g: URLS }, "phoneService/version": { l: "Version", g: URLS },

    dateTemplate: { l: "Datum und Uhrzeit", g: BEDIEN, w: [["D/M/Y", "31/12/26, 24 Stunden"], ["D/M/YY", "31/12/2026, 24 Stunden"], ["D.M.Y", "31.12.26, 24 Stunden"],
      ["D.M.YY", "31.12.2026, 24 Stunden"], ["D-M-YY", "31-12-2026, 24 Stunden"], ["M/D/YA", "12/31/26, 12 Stunden"], ["M/D/YYA", "12/31/2026, 12 Stunden"]] },
    timeZone: { l: "Zeitzone", g: DATUM, w: ZONEN }, ntps: { l: "Zeitserver", g: DATUM, fest: "Zeitserver sind verschachtelte Angaben, siehe XML-Ansicht." },
    networkLocale: { l: "Töne (Freizeichen, Besetzt)", g: DATUM, h: "SIP_Germany = deutsche Töne" }, "networkLocaleInfo/name": { l: "Töne (Name des Pakets)", g: DATUM },
    "userLocale/name": { l: "Sprache der Menüs", g: DATUM, fest: "Karte „Sprache der Telefone“" }, langCode: { l: "Sprachkürzel", g: DATUM, fest: "Karte „Sprache der Telefone“" },

    timerRegisterExpires: { l: "Anmeldung gilt (Sekunden)", g: SIP, z: [30, 604800] }, timerRegisterDelta: { l: "Anmeldung erneuern vor Ablauf (Sekunden)", g: SIP, z: [0, 3600] },
    timerInviteExpires: { l: "Anruf klingelt höchstens (Sekunden)", g: SIP, z: [10, 3600] }, timerKeepAliveExpires: { l: "Lebenszeichen alle (Sekunden)", g: SIP, z: [0, 3600] },
    timerSubscribeExpires: { l: "Abos gelten (Sekunden)", g: SIP, z: [30, 604800] }, timerSubscribeDelta: { l: "Abos erneuern vor Ablauf (Sekunden)", g: SIP, z: [0, 3600] },
    timerT1: { l: "SIP-Timer T1 (ms)", g: SIP, z: [100, 60000] }, timerT2: { l: "SIP-Timer T2 (ms)", g: SIP, z: [100, 60000] },
    remotePartyID: { l: "Remote-Party-ID", g: SIP, w: JN, h: "muss „ja“ sein" }, kpml: { l: "KPML (Ziffern einzeln melden)", g: SIP },
    stutterMsgWaiting: { l: "Unterbrochener Wählton bei Nachricht", g: SIP }, voipControlPort: { l: "SIP-Port des Telefons", g: SIP, z: [1024, 65535] },
    callForwardURI: { l: "Dienst Rufumleitung", g: SIP }, callPickupURI: { l: "Dienst Heranholen", g: SIP }, callPickupGroupURI: { l: "Dienst Heranholen (Gruppe)", g: SIP }, meetMeServiceURI: { l: "Dienst MeetMe", g: SIP },
    callStats: { l: "Gesprächsqualität beim Auflegen melden", g: SIP, w: JN, ort: SP, v: "true" },

    "line/name": { l: "Nummer", g: FEST, fest: "Spalte „Nummer“ in der Geräteliste" }, authName: { l: "Anmeldename", g: FEST, fest: "Name des Geräts" },
    authPassword: { l: "Kennwort", g: FEST, fest: "Tab Anlage, Gerät", geheim: true }, processNodeName: { l: "Server", g: FEST, fest: "Adresse der Anlage" },
    sipPort: { l: "Port des Servers", g: FEST, fest: "Adresse der Anlage" }, "line/port": { l: "Port der Leitung", g: FEST, fest: "Adresse der Anlage" },
    "line/proxy": { l: "Server der Leitung", g: FEST, fest: "immer USECALLMANAGER" }, featureID: { l: "Art der Taste", g: FEST, fest: "9 = Leitung" },
    transportLayerProtocol: { l: "Transport", g: FEST, fest: "1 = TCP, 2 = UDP" }, loadInformation: { l: "Firmware", g: FEST, fest: "Karte „Telefon-Firmware“" },
    versionStamp: { l: "Stand der Datei", g: FEST, fest: "setzt telrise" }, registerWithProxy: { l: "Anmelden", g: FEST, fest: "muss „true“ sein" },
    fullConfig: { l: "Vollständige Datei", g: FEST, fest: "immer true" }, deviceProtocol: { l: "Telefonprotokoll", g: FEST, fest: "immer SIP" }, sharedLine: { l: "Gemeinsame Leitung", g: FEST, fest: "macht die Anlage" },
  };
  const info = (pfad) => {
    const t = pfad.split("/").map(x => x.replace(/\[\d+\]$/, "")), tag = t[t.length - 1];
    return K[`${t[t.length - 2]}/${tag}`] || K[tag] || { l: tag, g: REST, ohne: true };
  };
  function auswahl(i, typ, wert) {
    if (i.w69 && /^69/.test(typ)) return i.w69;
    if (i.w69 && typ === "ata") return null;
    if (i.w) return i.w;
    return !i.fest && /^(true|false)$/.test(wert) ? JN : null;
  }

  // Abweichung, wie phonecfg.describe() sie nennt („vendorConfig/pcPort = '1'“), als [Name, Wert] in Klartext. Nicht jede 1
  // heißt „ein“ (pcPort: 1 = aus), deshalb immer über den Katalog.
  function klartext(regel, typ) {
    const m = regel.match(/^(\S+)(?: @(\S+))? (?:(entfernen)|= (['"])([\s\S]*)\4)$/);
    if (!m) return ["", regel, ""];
    const [, pfad, attr, weg, , roh] = m, i = info(pfad), wert = (roh || "").replace(/\\(['"\\])/g, "$1");
    const nr = pfad.match(/(?:^|\/)(phoneService|line)(?:\[(\d+)\])?(?=\/|$)/), selbst = nr && pfad.endsWith(nr[0]);
    const vor = !nr ? "" : nr[1] === "phoneService" ? `Dienst ${nr[2] || 1}` : nr[2] ? `Taste ${nr[2]}` : "";
    const name = selbst && vor ? "" : (i.ohne ? pfad : i.l) + (attr ? ` @${attr}` : "");
    const w = (auswahl(i, typ, wert) || []).find(([v]) => v === wert);
    return [vor, name, weg ? "entfernt" : i.geheim ? "••••••••" : attr || !w ? wert || "(leer)" : w[1]];
  }
  // eigene <span>, damit i18n.js Name und Wert einzeln übersetzt; die Rohfassung steht im Tooltip
  const regelHtml = (typ) => (regel) => `<span title="${esc(regel)}">${klartext(regel, typ).filter(Boolean).map(x => `<span>${esc(x)}</span>`).join(": ")}</span>`;
  const regelText = (typ) => (regel) => klartext(regel, typ).filter(Boolean).map(x => window.T ? window.T(x) : x).join(": ");

  // ---------------- Ansicht ----------------
  // box: Element für die Felder; ta: Textfeld mit dem XML; original: erzeugte Fassung; typ: Telefontyp; geaendert(): nach jeder Änderung
  function anzeigen({ box, ta, original, typ, geaendert, gesperrt = [] }) {      // gesperrt: Orte ohne [n], die nicht angeboten werden (Telefonvorlage)
    const auf = new Set([LEITUNG]);
    let suche = "", nurNeu = false, orig = {};
    try { for (const e of zerlegen(original)) if (!e.kinder) orig[e.pfad] = e.wert; } catch { orig = {}; }
    const abweichend = (e) => orig[e.pfad] !== e.wert;

    function eingabe(e, i) {
      const w = e.wert, liste = auswahl(i, typ, w), p = `data-cfeld="${esc(e.pfad)}" aria-label="${esc(i.l)}"`;
      if (i.fest) return `<input value="${i.geheim ? "••••••••" : esc(w)}" aria-label="${esc(i.l)}" disabled>`;
      if (liste) return `<select ${p}>${liste.some(([v]) => v === w) ? "" : `<option value="${esc(w)}" selected>${w === "" ? "(leer)" : esc(w) + (orig[e.pfad] === w ? " (Vorgabe)" : " (eigener Wert)")}</option>`}
        ${liste.map(([v, t]) => `<option value="${esc(v)}" ${v === w ? "selected" : ""}>${esc(t)}${t === v ? "" : ` [${esc(v)}]`}</option>`).join("")}
        <option value="__anders">Anderer Wert …</option></select>`;
      if (i.z && /^\d*$/.test(w)) return `<input type="number" min="${i.z[0]}" max="${i.z[1]}" value="${esc(w)}" ${p}>`;
      return `<input type="text" value="${esc(w)}" spellcheck="false" autocomplete="off" ${p}>`;
    }
    function zeile(e) {
      const i = info(e.pfad), neu = abweichend(e) && !i.geheim && e.tag !== "versionStamp";
      const dienst = e.vater && e.vater.tag === "phoneService" ? `Dienst ${e.vater.pfad.match(/\[(\d+)\]$/)[1]}: ` : "";
      const mehr = e.vater && e.vater.tag === "line" && !/line\[1\]$/.test(e.vater.pfad) ? `Taste ${e.vater.pfad.match(/\[(\d+)\]$/)[1]}: ` : "";
      const titel = dienst + mehr + i.l, hinweis = i.fest ? `Ändern über: ${i.fest}` : i.h || "";
      return `<div class="cf-zeile${neu ? " cf-neu" : ""}" data-zeile="${esc(e.pfad)}" data-such="${esc(`${titel} ${e.tag}`.toLowerCase())}">
        <div class="cf-name">${esc(titel)}${i.ohne ? "" : `<span class="mono muted">${esc(e.tag)}</span>`}</div>
        <div class="cf-wert">${eingabe(e, i)}${hinweis ? `<div class="hint">${esc(hinweis)}</div>` : ""}</div>
        <div class="cf-tat"><button type="button" class="small" data-cf-zurueck="${esc(e.pfad)}" ${neu && !i.fest ? "" : "hidden"}
          title="${esc(e.pfad in orig ? `Erzeugter Wert: ${orig[e.pfad] || "(leer)"}` : "Ergänzte Option wieder entfernen")}">${e.pfad in orig ? "Zurücksetzen" : "Entfernen"}</button></div></div>`;
    }
    function fehlende(liste) {
      const da = new Set(liste.map(e => e.pfad)), aus = [];
      for (const [k, i] of Object.entries(K)) {
        const tag = k.split("/").pop();
        if (i.ort && da.has(i.ort) && !da.has(`${i.ort}/${tag}[1]`) && (i.m !== 88 || /^88/.test(typ))) aus.push({ ort: i.ort, tag, i, v: i.v });
      }
      // Optionen der erzeugten Fassung, die entfernt wurden
      for (const [p, w] of Object.entries(orig)) {
        const ort = p.slice(0, p.lastIndexOf("/")), tag = p.slice(p.lastIndexOf("/") + 1).replace(/\[1\]$/, "");
        if (!da.has(p) && da.has(ort) && p.endsWith("[1]") && !aus.some(a => a.ort === ort && a.tag === tag)) aus.push({ ort, tag, i: info(p), v: w });
      }
      return aus.filter(a => { const p = `${a.ort}/${a.tag}`.replace(/\[\d+\]/g, ""); return !gesperrt.some(g => p === g || p.startsWith(g + "/")); });
    }
    function filtern() {
      const q = suche.trim().toLowerCase();
      for (const d of box.querySelectorAll("details")) {
        let n = 0;
        for (const z of d.querySelectorAll(".cf-zeile")) {
          z.hidden = !!(q && !z.dataset.such.includes(q)) || (nurNeu && !z.classList.contains("cf-neu"));
          if (!z.hidden) n++;
        }
        d.hidden = !n;
        d.open = q || nurNeu ? true : auf.has(d.dataset.gruppe);
      }
      const leer = box.querySelector(".cf-leer");
      if (leer) leer.hidden = [...box.querySelectorAll("details")].some(d => !d.hidden);
    }
    function zaehlen() {
      for (const d of box.querySelectorAll("details")) {
        const n = d.querySelectorAll(".cf-neu").length;
        d.querySelector(".cf-zahl").textContent = n ? `${n} geändert` : "";
      }
    }
    function malen() {
      let liste;
      try { liste = zerlegen(ta.value); }
      catch (f) {
        box.innerHTML = `<div class="msg bad" style="display:block">Das XML ist fehlerhaft, die Felder lassen sich nicht anzeigen. ${esc(f.message)}. Bitte in der XML-Ansicht berichtigen.</div>`;
        return;
      }
      const blatt = liste.filter(e => !e.kinder && e.vater), mehr = fehlende(liste);
      const proGruppe = (g) => blatt.filter(e => info(e.pfad).g === g);
      box.innerHTML = `<div class="cf-kopf"><input type="search" data-cf-suche placeholder="Option suchen …" autocomplete="off" value="${esc(suche)}">
          <label class="check"><input type="checkbox" data-cf-nur ${nurNeu ? "checked" : ""}> nur geänderte</label></div>
        ${GRUPPEN.map(g => { const z = proGruppe(g); return z.length ? `<details data-gruppe="${esc(g)}"><summary>${esc(g)} <span class="muted">(${z.length})</span> <span class="cf-zahl"></span></summary>
          ${z.map(zeile).join("")}</details>` : ""; }).join("")}
        <div class="cf-leer muted" hidden>Keine Option passt.</div>
        <div class="cf-kopf"><select data-cf-mehr aria-label="Option ergänzen"><option value="">Weitere Option …</option>${GRUPPEN.map(g => {
          const o = mehr.map((m, n) => [m, n]).filter(([m]) => m.i.g === g);
          return o.length ? `<optgroup label="${esc(g)}">${o.map(([m, n]) => `<option value="${n}">${esc(m.i.l)}${m.i.ohne ? "" : ` (${esc(m.tag)})`}</option>`).join("")}</optgroup>` : ""; }).join("")}</select>
          <button type="button" class="small" data-cf-dazu>Ergänzen</button>
          <span class="hint" style="margin:0">Nicht jedes Telefon wertet jede Option aus.</span></div>`;
      box._mehr = mehr;
      zaehlen(); filtern();
    }
    const zeileVon = (pfad) => [...box.querySelectorAll("[data-zeile]")].find(z => z.dataset.zeile === pfad);
    function uebernehmen(pfad, wert) {
      ta.value = setzen(ta.value, pfad, wert);
      const z = zeileVon(pfad), neu = orig[pfad] !== wert.trim();
      z.classList.toggle("cf-neu", neu);
      z.querySelector("[data-cf-zurueck]").hidden = !neu;
      zaehlen(); geaendert();
    }
    box.onchange = (ev) => {
      const t = ev.target;
      if (t.matches("[data-cf-nur]")) { nurNeu = t.checked; filtern(); return; }
      const pfad = t.dataset.cfeld;
      if (!pfad) return;
      if (t.tagName === "SELECT" && t.value === "__anders") {
        const alt = finde(ta.value, pfad).wert, f = document.createElement("input");
        f.type = "text"; f.value = alt; f.dataset.cfeld = pfad; f.spellcheck = false; f.setAttribute("aria-label", t.getAttribute("aria-label"));
        t.replaceWith(f); f.focus(); f.select();
        return;
      }
      if (t.type === "number" && !t.reportValidity()) return;
      uebernehmen(pfad, t.value.trim());
    };
    box.oninput = (ev) => { if (ev.target.matches("[data-cf-suche]")) { suche = ev.target.value; filtern(); } };
    box.onkeydown = (ev) => { if (ev.key === "Enter" && ev.target.matches("input")) { ev.preventDefault(); if (ev.target.dataset.cfeld) ev.target.blur(); } };
    box.onclick = (ev) => {
      const t = ev.target, s = t.closest("summary");
      if (s) { const g = s.parentElement.dataset.gruppe; if (s.parentElement.open) auf.delete(g); else auf.add(g); return; }
      if (t.dataset.cfZurueck) {
        const p = t.dataset.cfZurueck;
        ta.value = p in orig ? setzen(ta.value, p, orig[p]) : entfernen(ta.value, p);
        malen(); geaendert();
      } else if (t.matches("[data-cf-dazu]")) {
        const m = box._mehr[box.querySelector("[data-cf-mehr]").value];
        if (!m) return;
        ta.value = einfuegen(ta.value, m.ort, m.tag, m.v);
        auf.add(m.i.g); suche = ""; nurNeu = false;
        malen(); geaendert();
        const z = zeileVon(`${m.ort}/${m.tag}[1]`);
        if (z) { z.scrollIntoView({ behavior: "smooth", block: "center" }); const f = z.querySelector("input,select"); if (f) f.focus({ preventScroll: true }); }
      }
    };
    malen();
    return { malen, original: (t) => { orig = {}; for (const e of zerlegen(t)) if (!e.kinder) orig[e.pfad] = e.wert; } };
  }

  const stil = document.createElement("style");
  stil.textContent = `.cf-box details{border:1px solid var(--line);border-radius:8px;margin:8px 0}
    .cf-box summary{cursor:pointer;padding:9px 12px;font-weight:600}
    .cf-box .cf-zahl{font-weight:400;font-size:12px;color:var(--warn,#b26a00);margin-left:6px}
    .cf-box .cf-zeile{display:grid;grid-template-columns:minmax(180px,1fr) minmax(200px,1.2fr) 110px;gap:4px 14px;align-items:center;padding:7px 12px;border-top:1px solid var(--line)}
    .cf-box [hidden]{display:none!important}
    .cf-box .cf-neu{box-shadow:inset 3px 0 0 var(--warn,#b26a00)}
    .cf-box .cf-name{font-size:13px;overflow-wrap:anywhere}.cf-box .cf-name .mono{display:block;font-size:11px}
    .cf-box .cf-wert input,.cf-box .cf-wert select{width:100%;box-sizing:border-box;margin:0}.cf-box .cf-wert .hint,.cf-box .cf-kopf .hint{margin:3px 0 0;font-size:12px;border:0;background:none;padding:0}
    .cf-box .cf-kopf{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:8px 0}
    .cf-box .cf-kopf input[type=search],.cf-box .cf-kopf select{flex:1 1 220px;max-width:420px;margin:0}.cf-box .cf-kopf .check{margin:0}
    @media(max-width:640px){.cf-box .cf-zeile{grid-template-columns:1fr}}`;
  document.head.appendChild(stil);
  // für die Suche in der Kopfzeile (suche.js)
  const katalog = () => Object.entries(K).map(([name, f]) => ({ name, titel: f.l, gruppe: GRUPPEN[f.g] ?? f.g ?? "" }));
  return { anzeigen, regelHtml, regelText, zerlegen, setzen, entfernen, einfuegen, katalog };
})();
