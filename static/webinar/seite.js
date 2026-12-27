// Webinar im Browser (Seite: videokonferenz.py, Gegenstelle: konferenz/webinar.py, dort steht auch das Format).
// Eine WebSocket-Verbindung für alles: Ton als PCM, Bild als H.264 über WebCodecs. Fremde Texte nur über textContent.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const TEXTE = {
    de: { name: "Dein Name", los: "Teilnehmen", ende: "Verlassen", chat: "Fragen und Antworten", leute: "Zuhörer", senden: "Senden", nachricht: "Nachricht an alle",
      frage: "Frage an die Präsentatoren", antwort: "Antwort", antworten: "Antworten", beantwortet: "Beantwortet ✓", antwortAuf: "Antwort an", abbrechen: "Abbrechen",
      vorab: "Das Webinar kann mit Bild und Ton aufgenommen und mitgeschrieben werden. Wer spricht, ist in der Aufnahme zu hören.",
      aufnahme: "● Aufnahme läuft", beides: "● Aufnahme und Mitschrift laufen", mitschrift: "● Mitschrift läuft", keineAufnahme: "Die Aufnahme ist gescheitert.",
      praesentator: "Präsentator", langsam: "Bitte warte kurz, bevor du die nächste Frage stellst.",
      mikroAn: "Mikrofon ein", mikroAus: "Mikrofon aus", kameraAn: "Kamera ein", kameraAus: "Kamera aus", schirmAn: "Bildschirm teilen", schirmAus: "Teilen beenden", keinSchirm: "Der Bildschirm wird nicht geteilt.", hand: "Ich möchte sprechen", handWeg: "Meldung zurückziehen",
      wort: "Wort geben", stumm: "Stumm schalten", dran: "Du hast das Wort.", wartet: "Das Webinar hat noch nicht begonnen.", verbindet: "Wird verbunden …",
      praesentieren: "Es präsentieren", zuhoerer: "Zuhörer", allein: "Du bist der einzige Präsentator.", keinMikro: "Kein Zugriff auf das Mikrofon.", keineKamera: "Kein Zugriff auf die Kamera.",
      keinBild: "Dieser Browser kann das Bild nicht zeigen, der Ton geht. Bitte eine aktuelle Fassung von Chrome, Edge, Firefox oder Safari benutzen.",
      code: "Dieser Link gilt nicht oder nicht mehr.", voll: "Das Webinar ist voll.", belegt: "In diesem Raum läuft gerade ein anderes Webinar. Bitte versuche es danach erneut.", ersetzt: "Du bist mit diesem Link an anderer Stelle verbunden.",
      beendet: "Du wurdest aus dem Webinar entfernt.", zuviel: "Zu viele Nachrichten, Verbindung getrennt.", fehler: "Die Teilnahme ist gescheitert. Bitte erneut versuchen." },
    en: { name: "Your name", los: "Join", ende: "Leave", chat: "Questions and answers", leute: "Listeners", senden: "Send", nachricht: "Message to everyone",
      frage: "Question for the presenters", antwort: "Answer", antworten: "Answer", beantwortet: "Answered ✓", antwortAuf: "Answer to", abbrechen: "Cancel",
      vorab: "The webinar may be recorded with video and audio and transcribed. Anyone who speaks can be heard in the recording.",
      aufnahme: "● Recording", beides: "● Recording and transcribing", mitschrift: "● Transcribing", keineAufnahme: "Recording failed.",
      praesentator: "Presenter", langsam: "Please wait a moment before asking the next question.",
      mikroAn: "Turn on microphone", mikroAus: "Turn off microphone", kameraAn: "Turn on camera", kameraAus: "Turn off camera", schirmAn: "Share screen", schirmAus: "Stop sharing", keinSchirm: "The screen is not being shared.", hand: "I would like to speak", handWeg: "Lower hand",
      wort: "Allow to speak", stumm: "Mute", dran: "You can speak now.", wartet: "The webinar has not started yet.", verbindet: "Connecting …",
      praesentieren: "Presenting", zuhoerer: "listeners", allein: "You are the only presenter.", keinMikro: "No access to the microphone.", keineKamera: "No access to the camera.",
      keinBild: "This browser cannot show the video, audio works. Please use a current version of Chrome, Edge, Firefox or Safari.",
      code: "This link is not valid or no longer valid.", voll: "The webinar is full.", belegt: "Another webinar is currently running in this room. Please try again afterwards.", ersetzt: "You are connected with this link somewhere else.",
      beendet: "You were removed from the webinar.", zuviel: "Too many messages, disconnected.", fehler: "Joining failed. Please try again." },
  };
  const en = !navigator.language.toLowerCase().startsWith("de"), T = en ? TEXTE.en : TEXTE.de;
  document.documentElement.lang = en ? "en" : "de";
  $("t-name").textContent = T.name; $("los").textContent = T.los; $("ende").textContent = T.ende; $("t-chat").textContent = T.chat;
  $("t-leute").textContent = T.leute; $("ab").textContent = T.senden; $("antwort-weg").textContent = T.abbrechen; $("t-aufnahme").textContent = T.vorab;
  try { $("name").value = localStorage.getItem("webinar-name") || ""; } catch { /* gesperrt */ }

  const TON = 1, BILD = 2, SCHLUESSEL = 3, code = decodeURIComponent(location.hash.slice(1));
  let ws = null, ich = null, ctx = null, spieler = null, drin = false, neuTimer = 0;
  let mikro = null, mikroAn = false, wort = false, hand = false, kamera = null, schirm = null, coder = null, schluesselNoetig = true, bilder = 0;
  let decoder = null, warteSchluessel = true, stand = null, zu = null;
  const fragen = new Map();                  // id → Knopf „Antworten“ (nur Präsentatoren)
  window.addEventListener("hashchange", () => location.reload());

  const schicken = (d) => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(d)); };
  function binaer(art, daten) {
    const a = new Uint8Array(daten.byteLength + 1);
    a[0] = art; a.set(new Uint8Array(daten), 1);
    ws.send(a);
  }

  // ---- Bild empfangen
  const leinwand = $("bild"), stift = leinwand.getContext("2d");
  function codecAus(d) {                     // Profil und Level aus dem SPS (Annex B)
    for (let i = 0; i + 6 < d.length; i++)
      if (d[i] === 0 && d[i + 1] === 0 && d[i + 2] === 1 && (d[i + 3] & 31) === 7)
        return "avc1." + [d[i + 4], d[i + 5], d[i + 6]].map(x => x.toString(16).padStart(2, "0")).join("");
    return "";
  }
  function bildHerein(d, schluessel) {
    if (!("VideoDecoder" in window)) return;
    if (warteSchluessel && !schluessel) return;
    if (!decoder || decoder.state === "closed") {
      const c = codecAus(d);
      if (!c) return;
      decoder = new VideoDecoder({ output: (f) => {
        if (leinwand.width !== f.displayWidth) { leinwand.width = f.displayWidth; leinwand.height = f.displayHeight; }
        stift.drawImage(f, 0, 0); f.close();
      }, error: () => { warteSchluessel = true; } });
      decoder.configure({ codec: c, optimizeForLatency: true });
    }
    if (decoder.decodeQueueSize > 15) { warteSchluessel = true; if (!schluessel) return; }
    warteSchluessel = false;
    decoder.decode(new EncodedVideoChunk({ type: schluessel ? "key" : "delta", timestamp: performance.now() * 1000, data: d }));
  }

  // ---- Bild senden: Takt kommt aus der Wiedergabe (15/s), läuft also auch, wenn ein anderes Fenster vorn ist.
  // Es gibt nur einen Bildstrom: Kamera, oder der geteilte Bildschirm mit der Kamera klein in der Ecke.
  const flaeche = $("vorschau"), pinsel = flaeche.getContext("2d", { alpha: false });
  function schirmMalen() {
    const v = $("schirmbild"), k = $("selbst"), B = flaeche.width, H = flaeche.height;
    if (!v.videoWidth) return false;
    const m = Math.min(B / v.videoWidth, H / v.videoHeight), b = v.videoWidth * m, h = v.videoHeight * m;
    pinsel.fillStyle = "#000"; pinsel.fillRect(0, 0, B, H);
    pinsel.imageSmoothingQuality = "high";
    pinsel.drawImage(v, (B - b) / 2, (H - h) / 2, b, h);
    if (kamera && k.videoWidth) { const kb = 200, kh = kb * k.videoHeight / k.videoWidth; pinsel.drawImage(k, B - kb - 10, H - kh - 10, kb, kh); }
    return true;
  }
  function bildSenden() {
    const v = $("selbst");
    if (!coder || !ws || ws.readyState !== 1 || !(schirm ? schirmMalen() : v.videoWidth)) return;
    if (coder.state === "closed" || coder.encodeQueueSize > 2 || ws.bufferedAmount > 400000) { schluesselNoetig = true; return; }
    const b = schirm ? flaeche.width : v.videoWidth & ~1, h = schirm ? flaeche.height : v.videoHeight & ~1, art = `${b}x${h} ${!!schirm}`;
    if (coder.art !== art) {
      coder.configure({ codec: "avc1.42E01F", width: b, height: h, bitrate: schirm ? 2500000 : 1200000, framerate: 15, latencyMode: "realtime", avc: { format: "annexb" } });
      coder.art = art; schluesselNoetig = true;
    }
    const timestamp = performance.now() * 1000;
    const f = schirm ? new VideoFrame(flaeche, { timestamp }) : new VideoFrame(v, { timestamp, visibleRect: { x: 0, y: 0, width: b, height: h } });
    coder.encode(f, { keyFrame: schluesselNoetig || bilder % 150 === 0 });
    f.close(); schluesselNoetig = false; bilder++;
  }
  const bildMelden = () => schicken({ typ: "kamera", an: !!(kamera || schirm), schirm: !!schirm });
  function bildAbgleichen() {                // nach jedem Ein- und Ausschalten von Kamera oder Bildschirm
    if ((kamera || schirm) && !coder) {
      coder = new VideoEncoder({ output: (c) => {
        if (!ws || ws.readyState !== 1) return;
        const d = new Uint8Array(c.byteLength); c.copyTo(d);
        binaer(c.type === "key" ? SCHLUESSEL : BILD, d);
      }, error: () => { const s = schirm; bildAus(); melden(s ? T.keinSchirm : T.keineKamera); } });
      schluesselNoetig = true;
    } else if (!kamera && !schirm && coder) {
      if (coder.state !== "closed") coder.close();
      coder = null;
    }
    bildMelden(); knoepfe();
  }
  const anhalten = (s, id) => { if (s) s.getTracks().forEach(t => t.stop()); $(id).srcObject = null; };
  function bildAus() { anhalten(kamera, "selbst"); anhalten(schirm, "schirmbild"); kamera = schirm = null; bildAbgleichen(); }
  async function kameraSchalten(an) {
    if (an) {
      try {
        if (!("VideoEncoder" in window)) throw new Error();
        kamera = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280, max: 1280 }, height: { ideal: 720, max: 720 }, frameRate: { ideal: 15, max: 30 } } });
      } catch { melden(T.keineKamera); return; }
      kamera.getVideoTracks()[0].onended = () => kameraSchalten(false);
      $("selbst").srcObject = kamera; $("selbst").play().catch(() => {});
    } else { anhalten(kamera, "selbst"); kamera = null; }
    bildAbgleichen();
  }
  const schirmGeht = () => "VideoEncoder" in window && !!navigator.mediaDevices?.getDisplayMedia;     // Handys können es nicht
  async function schirmSchalten(an) {
    if (an) {
      let s;
      try { s = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 15, max: 30 } }, audio: false }); }
      catch { melden(T.keinSchirm); return; }
      if (!drin || ich?.rolle !== "praesentator") { s.getTracks().forEach(t => t.stop()); return; }    // inzwischen verlassen
      schirm = s;
      const spur = s.getVideoTracks()[0];
      spur.contentHint = "detail";
      spur.onended = () => { if (schirm === s) schirmSchalten(false); };        // „Freigabe beenden“ des Browsers
      $("schirmbild").srcObject = s; $("schirmbild").play().catch(() => {});
    } else { anhalten(schirm, "schirmbild"); schirm = null; }
    bildAbgleichen(); standZeigen();
  }

  // ---- Ton
  async function mikroHolen() {
    if (mikro) return true;
    try { mikro = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); }
    catch { melden(T.keinMikro); return false; }
    const k = new AudioWorkletNode(ctx, "aufnahme", { numberOfOutputs: 0, channelCount: 1, channelCountMode: "explicit" });
    k.port.onmessage = (e) => { if (mikroAn && (wort || ich?.rolle === "praesentator") && ws?.readyState === 1 && ws.bufferedAmount < 200000) binaer(TON, e.data); };
    ctx.createMediaStreamSource(mikro).connect(k);
    return true;
  }
  function mikroAb() { if (mikro) mikro.getTracks().forEach(t => t.stop()); mikro = null; mikroAn = false; }

  // ---- Anzeige
  function melden(t) { $("info").textContent = t; }
  function knoepfe() {
    const p = ich?.rolle === "praesentator";
    $("mikro").hidden = !(p || wort); $("mikro").textContent = mikroAn ? T.mikroAus : T.mikroAn; $("mikro").className = mikroAn ? "an" : "";
    $("kamera").hidden = !p; $("kamera").textContent = kamera ? T.kameraAus : T.kameraAn; $("kamera").className = kamera ? "an" : "";
    $("hand").hidden = p || wort; $("hand").textContent = hand ? T.handWeg : T.hand; $("hand").className = hand ? "an" : "";
    $("leutekarte").hidden = !p; $("selbst").hidden = !kamera; $("selbst").className = schirm ? "nur" : "";
    $("schirm").hidden = !(p && schirmGeht()); $("schirm").textContent = schirm ? T.schirmAus : T.schirmAn; $("schirm").className = schirm ? "an" : "";
    $("schirmbild").hidden = $("vorschau").hidden = !schirm;
  }
  function standZeigen() {
    if (!stand) return;
    const p = ich.rolle === "praesentator";
    melden(wort ? T.dran : stand.laeuft ? `${T.praesentieren}: ${stand.praesentatoren.join(", ")} · ${stand.anzahl} ${T.zuhoerer}` : "");
    const rec = [stand.aufnahme && stand.mitschrift ? T.beides : stand.aufnahme ? T.aufnahme : stand.mitschrift ? T.mitschrift : "", stand.aufnahme_fehler ? T.keineAufnahme : ""].filter(Boolean).join(" · ");
    if ($("aufnahme").textContent !== rec) $("aufnahme").textContent = rec;
    $("aufnahme").hidden = !rec;
    const h = p ? (stand.praesentatoren.length < 2 ? T.allein : "") : !stand.laeuft ? T.wartet : "";
    $("hinweis").textContent = h || ("VideoDecoder" in window ? "" : T.keinBild);
    if (h) stift.clearRect(0, 0, leinwand.width, leinwand.height);
    if (!p) return;
    $("leute").replaceChildren(...stand.zuhoerer.sort((a, b) => b.hand - a.hand).map(z => {
      const li = document.createElement("li"), n = document.createElement("span"), b = document.createElement("button");
      n.textContent = (z.hand ? "✋ " : z.redet ? "🎤 " : "") + z.name;
      b.className = "klein" + (z.redet ? " an" : ""); b.textContent = z.redet ? T.stumm : T.wort;
      b.onclick = () => schicken({ typ: "rede", id: z.id, an: !z.redet });
      li.append(n, b); return li;
    }));
  }
  function chatZeile(d) {
    const z = document.createElement("p"), n = document.createElement("b"), c = $("chat"), unten = c.scrollHeight - c.scrollTop - c.clientHeight < 40;
    if (d.zu) {
      const q = document.createElement("span");
      q.className = "zitat"; q.textContent = `${d.zu.name}: ${d.zu.text}`; z.append(q);
      const k = fragen.get(d.zu.id);
      if (k) k.textContent = T.beantwortet;
    }
    if (!d.frage) { const m = document.createElement("span"); m.className = "marke"; m.textContent = T.praesentator; z.append(m); }
    n.textContent = d.name + ": "; z.append(n, d.text);
    if (d.frage && ich.rolle === "praesentator") {
      const k = document.createElement("button");
      k.type = "button"; k.className = "klein"; k.textContent = T.antworten; k.onclick = () => { antwortAuf(d); $("text").focus(); };
      fragen.set(d.id, k); z.append(k);
    }
    c.append(z);
    if (unten) c.scrollTop = c.scrollHeight;
  }

  function antwortAuf(d) {
    zu = d ? d.id : null;
    $("antwort").hidden = !d; $("antwort-auf").textContent = d ? `${T.antwortAuf} ${d.name}: ${d.text.length > 80 ? d.text.slice(0, 80) + "…" : d.text}` : "";
    const t = d ? T.antwort : ich?.rolle === "praesentator" ? T.nachricht : T.frage;
    $("text").placeholder = t; $("text").setAttribute("aria-label", t);
  }

  // ---- Verbindung
  function verbinden() {
    let schluss = "";
    ich = stand = null; warteSchluessel = true; wort = false;
    const s = ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/client/v1/webinar/ws`);
    s.binaryType = "arraybuffer";
    s.onopen = () => s.send(JSON.stringify({ code, name: $("name").value }));
    s.onmessage = async (e) => {
      if (typeof e.data !== "string") {
        const d = new Uint8Array(e.data);
        if (d[0] === TON) { const t = e.data.slice(1); spieler.port.postMessage(t, [t]); }
        else bildHerein(d.subarray(1), d[0] === SCHLUESSEL);
        return;
      }
      const d = JSON.parse(e.data);
      if (d.typ === "hallo") {
        ich = d; $("titel").textContent = document.title = d.raum || "Webinar"; $("chat").replaceChildren(); fragen.clear(); antwortAuf(null); $("chatmeldung").textContent = "";
        $("start").hidden = true; $("raum").hidden = false; $("hinweis").textContent = "";
        if (kamera || schirm) { schluesselNoetig = true; bildMelden(); }
        if (hand) schicken({ typ: "hand", an: true });
        knoepfe();
      } else if (d.typ === "stand") { stand = d; standZeigen(); }
      else if (d.typ === "chat") chatZeile(d);
      else if (d.typ === "langsam") { $("chatmeldung").textContent = T.langsam; if (!$("text").value) $("text").value = d.text; }
      else if (d.typ === "schluesselbild") schluesselNoetig = true;
      else if (d.typ === "rede") {           // Mikrofon nur von selbst, wenn man sich gemeldet hat
        wort = d.an;
        if (wort) mikroAn = hand && !!mikro; else mikroAb();
        hand = false; knoepfe(); standZeigen();
      } else if (d.typ === "fehler" && d.grund !== "start") schluss = d.grund;
    };
    s.onclose = () => {
      if (s !== ws || !drin) return;
      if (schluss) { verlassen(T[schluss] || T.fehler); return; }
      melden(T.verbindet); neuTimer = setTimeout(verbinden, 3000);
    };
  }
  function verlassen(text = "") {
    drin = false; clearTimeout(neuTimer);
    if (kamera || schirm) bildAus();
    mikroAb(); hand = wort = false;
    if (ws) { const s = ws; ws = null; s.close(); }
    if (ctx) ctx.close();
    ctx = null; $("raum").hidden = true; $("start").hidden = false; $("los").disabled = false; melden(""); $("meldung").textContent = text;
  }

  $("start").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!code) { $("meldung").textContent = T.code; return; }
    $("los").disabled = true; $("meldung").textContent = T.verbindet;
    try { localStorage.setItem("webinar-name", $("name").value); } catch { /* gesperrt */ }
    try {
      ctx = new AudioContext();
      await ctx.resume();
      await ctx.audioWorklet.addModule("ton.js");
    } catch { verlassen(T.fehler); return; }
    spieler = new AudioWorkletNode(ctx, "wiedergabe", { numberOfInputs: 0, outputChannelCount: [1] });
    spieler.port.onmessage = bildSenden;
    spieler.connect(ctx.destination);
    drin = true; verbinden();
  });
  $("mikro").onclick = async () => { mikroAn = !mikroAn && await mikroHolen(); knoepfe(); };
  $("kamera").onclick = () => kameraSchalten(!kamera);
  $("schirm").onclick = () => schirmSchalten(!schirm);
  $("hand").onclick = async () => { hand = !hand && await mikroHolen(); if (!hand) mikroAb(); schicken({ typ: "hand", an: hand }); knoepfe(); };
  $("antwort-weg").onclick = () => antwortAuf(null);
  $("ende").onclick = () => verlassen();
  $("senden").addEventListener("submit", (e) => {
    e.preventDefault();
    const t = $("text").value.trim();
    if (!t || ws?.readyState !== 1) return;
    schicken(zu === null ? { typ: "chat", text: t } : { typ: "chat", text: t, zu });
    $("text").value = ""; $("chatmeldung").textContent = ""; antwortAuf(null);
  });
  if (!code) $("meldung").textContent = T.code;
})();
