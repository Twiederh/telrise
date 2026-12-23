// Seite des Outlook-Add-ins im Termin (Server: outlook_web.py). Trägt die Einladung zwischen zwei Strichzeilen in die Beschreibung ein,
// genau wie das Add-in für das klassische Outlook (softphone/windows/outlook/Termin.cs): Beide erkennen die Einladung des anderen.
// Texte der Anlage nur über textContent bzw. sicher().
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const ANFANG = "—".repeat(8) + " Konferenz " + "—".repeat(8), ENDE = "—".repeat(20);
  // Outlook bricht den HTML-Text um: Aus dem Leerzeichen kann ein Zeilenumbruch geworden sein
  const BLOCK = /—{8}\s+Konferenz\s+—{8}[\s\S]*?—{20}/;

  const TEXTE = {
    de: { titel: "Konferenz hinzufügen", verbinden: "Einmal verbinden: In Telrise unter „Konferenzen im Kalender“ einen Schlüssel erzeugen und hier einfügen.",
      schluessel: "Schlüssel", los: "Verbinden", entfernen: "Konferenz entfernen", neu: "Neu laden", trennen: "Abmelden",
      einwahl: "Die Anlage ruft dich zum Beginn an, wenn dieser Kalender in Telrise verbunden und „Automatisch einwählen“ eingeschaltet ist.",
      laedt: "Räume werden geladen …", traegtEin: "Wird eingetragen …", drin: "Eingetragen.", raus: "Entfernt.", video: "Videokonferenz", audio: "Telefonkonferenz",
      jitsi: "Neues Meeting mit eigenem Link", nichts: "Es ist kein Raum für Benutzer freigegeben.", falsch: "Der Schlüssel gilt nicht. Bitte in Telrise einen neuen erzeugen.",
      weg: "Keine Verbindung zu Telrise.", raum: "Dieser Raum lässt sich nicht buchen. Bitte neu laden.", server: "Telrise meldet einen Fehler", termin: "Outlook konnte den Termin nicht ändern",
      nurOutlook: "Diese Seite gehört in einen Termin in Outlook.", ortBleibt: "Eingetragen. Der Ort war schon ausgefüllt und bleibt." },
    en: { titel: "Add conference", verbinden: "Connect once: in Telrise, open “Conferences in the calendar”, create a key and paste it here.",
      schluessel: "Key", los: "Connect", entfernen: "Remove conference", neu: "Reload", trennen: "Sign out",
      einwahl: "You are called automatically at the start if this calendar is connected in Telrise and “Dial in automatically” is switched on.",
      laedt: "Loading rooms …", traegtEin: "Adding …", drin: "Added.", raus: "Removed.", video: "Video conference", audio: "Phone conference",
      jitsi: "New meeting with its own link", nichts: "No room has been made available to users.", falsch: "This key is not valid. Please create a new one in Telrise.",
      weg: "No connection to Telrise.", raum: "This room cannot be booked. Please reload.", server: "Telrise reports an error", termin: "Outlook could not change the appointment",
      nurOutlook: "This page belongs in an appointment in Outlook.", ortBleibt: "Added. The location was already filled in and stays as it is." },
  };
  let T = TEXTE.de, termin = null, jitsi = "";

  class Hinweis extends Error {}
  function melden(text, schlecht = false) { $("meldung").textContent = text; $("meldung").className = schlecht ? "schlecht" : ""; }
  function sperren(ja) { for (const b of document.querySelectorAll("button")) b.disabled = ja; }

  // ---- Schlüssel: nur in diesem Browser bzw. diesem Outlook, getrennt je einbettender Seite
  const ort = () => (window.Office?.context?.partitionKey || "") + "telrise-schluessel";
  const lesen = () => { try { return localStorage.getItem(ort()) || ""; } catch { return ""; } };
  function merken(s) { try { if (s) localStorage.setItem(ort(), s); else localStorage.removeItem(ort()); } catch { /* gilt dann nur bis zum Schließen */ } }
  let schluessel = "";

  async function ruf(pfad, daten) {
    let a;
    try {
      a = await fetch(pfad, { method: daten ? "POST" : "GET", cache: "no-store", credentials: "omit", signal: AbortSignal.timeout(15000),
        headers: { Authorization: `Bearer ${schluessel}`, ...(daten ? { "Content-Type": "application/json" } : {}) }, body: daten && JSON.stringify(daten) });
    } catch { throw new Hinweis(T.weg); }
    if (a.status === 401) { schluessel = ""; merken(""); zeigen(false); throw new Hinweis(T.falsch); }
    const j = await a.json().catch(() => null);
    if (a.ok && j) return j;
    throw new Hinweis(a.status === 400 ? T.raum : `${T.server} (HTTP ${a.status}).`);
  }

  // ---- Outlook
  const outlook = (ziel, was, ...mehr) => new Promise((gut, schlecht) => ziel[was](...mehr, (e) =>
    e.status === Office.AsyncResultStatus.Failed ? schlecht(new Hinweis(`${T.termin}: ${e.error?.message || ""}`)) : gut(e.value)));

  const sicher = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function alsHtml(text) {
    const zeile = (z) => {
      let aus = "", bis = 0;
      for (const m of z.matchAll(/\b(?:https?:\/\/|sip:|tel:)\S+/g)) {
        aus += sicher(z.slice(bis, m.index)) + `<a href="${sicher(m[0].replace(/#$/, "%23"))}">${sicher(m[0])}</a>`;
        bis = m.index + m[0].length;
      }
      return aus + sicher(z.slice(bis));
    };
    return "<div>" + [ANFANG, ...text.split("\n"), ENDE].map((z) => `<div>${zeile(z) || "<br>"}</div>`).join("") + "</div>";
  }

  /** Vorhandene Einladung suchen: {alt: ihr Text, tausch(neu): Beschreibung mit neu an ihrer Stelle}; null ohne Einladung */
  function suchen(inhalt, html) {
    if (!html) {
      const m = BLOCK.exec(inhalt);
      return m && { alt: m[0], tausch: (neu) => inhalt.slice(0, m.index) + neu + inhalt.slice(m.index + m[0].length) };
    }
    const doc = new DOMParser().parseFromString(inhalt, "text/html"), knoten = [];
    const lauf = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
    let alles = "";
    while (lauf.nextNode()) { knoten.push([alles.length, lauf.currentNode]); alles += lauf.currentNode.data; }
    const m = BLOCK.exec(alles);
    if (!m) return null;
    const bei = (stelle) => { const [von, n] = knoten.findLast(([v]) => v <= stelle); return [n, stelle - von]; };
    const r = doc.createRange();
    r.setStart(...bei(m.index));
    const [letzter, davor] = bei(m.index + m[0].length - 1);
    r.setEnd(letzter, davor + 1);
    const alt = r.toString();
    // Leere Hüllen am Rand mitnehmen (div, p, span), aber nie etwas, in dem noch anderer Inhalt steht
    const leer = (von, bis) => { const x = doc.createRange(); x.setStart(...von); x.setEnd(...bis); return !x.toString().trim() && !x.cloneContents().querySelector("img,table,hr"); };
    for (let p = r.startContainer; p !== doc.body && leer([p, 0], [r.startContainer, r.startOffset]); p = p.parentNode) r.setStartBefore(p);
    for (let p = r.endContainer; p !== doc.body && leer([r.endContainer, r.endOffset], [p, p.nodeType === 3 ? p.length : p.childNodes.length]); p = p.parentNode) r.setEndAfter(p);
    return { alt, tausch: (neu) => {
      r.deleteContents();
      if (neu) r.insertNode(r.createContextualFragment(neu));
      return /<html/i.test(inhalt) ? doc.documentElement.outerHTML : doc.head.innerHTML + doc.body.innerHTML;
    } };
  }

  async function beschreibung() {
    const art = await outlook(termin.body, "getTypeAsync"), html = art === Office.CoercionType.Html;
    const inhalt = await outlook(termin.body, "getAsync", html ? Office.CoercionType.Html : Office.CoercionType.Text);
    return { html, art: { coercionType: art }, fund: suchen(inhalt || "", html) };
  }
  const unserer = (o, alt) => !!o.trim() && !!alt && alt.includes(o.trim());

  /** e = {text, ort}; ohne e wird die Einladung entfernt. Gibt false zurück, wenn ein eigener Ort stehen blieb */
  async function eintragen(e) {
    const b = await beschreibung();
    const neu = !e ? "" : b.html ? alsHtml(e.text) : [ANFANG, e.text, ENDE].join("\n");
    if (b.fund) await outlook(termin.body, "setAsync", b.fund.tausch(neu), b.art);
    // Ohne alte Einladung oben einfügen: Der übrige Text samt Bildern bleibt dabei unberührt
    else if (e) await outlook(termin.body, "prependAsync", neu + (b.html ? "<div><br></div>" : "\n\n"), b.art);
    const o = await outlook(termin.location, "getAsync") || "", eigen = o.trim() && !unserer(o, b.fund?.alt);
    if (!eigen && (e || o)) await outlook(termin.location, "setAsync", e ? e.ort : "");
    $("entfernen").hidden = !e;
    return !eigen;
  }

  /** Gut lesbar und nicht zu erraten, wie in der Mac-App: besprechung-xxxx-xxxx-xxxx */
  function jitsiEinladung() {
    const zeichen = "abcdefghjkmnpqrstuvwxyz23456789", grenze = 256 - 256 % zeichen.length;
    let s = "";
    while (s.length < 12) for (const b of crypto.getRandomValues(new Uint8Array(16))) if (b < grenze && s.length < 12) s += zeichen[b % zeichen.length];
    const url = `${jitsi}/besprechung-${s.match(/.{4}/g).join("-")}`;
    return { ort: url, text: `Jitsi-Meeting\n\nTeilnehmen: ${url}\nGäste warten, bis der Gastgeber den Raum betritt.` };
  }

  // ---- Bedienung
  async function tun(start, f) {
    sperren(true); melden(start);
    try { melden(await f() || ""); }
    catch (e) { melden(e instanceof Hinweis ? e.message : `${T.termin}: ${e.message}`, true); }
    finally { sperren(false); }
  }
  function zeigen(verbunden) { $("verbinden").hidden = verbunden; $("wahl").hidden = $("fuss").hidden = !verbunden; }

  function knopf(name, art, einladung) {
    const b = document.createElement("button"), s = document.createElement("small");
    b.type = "button"; b.className = "raum"; b.textContent = name; s.textContent = art; b.append(s);
    b.addEventListener("click", () => tun(T.traegtEin, async () => await eintragen(await einladung()) ? T.drin : T.ortBleibt));
    return b;
  }
  const laden = () => tun(T.laedt, async () => {
    const j = await ruf("raeume");
    merken(schluessel);
    jitsi = j.jitsi;
    $("raeume").replaceChildren(...j.raeume.map((r) => knopf(`${r.name} (${r.nummer})`, r.art === "video" ? T.video : T.audio, () => ruf("reservierung", { raum: r.nummer }))),
      ...(jitsi ? [knopf("Jitsi-Meeting", T.jitsi, jitsiEinladung)] : []));
    zeigen(true);
    $("entfernen").hidden = !(await beschreibung()).fund;
    return $("raeume").childElementCount ? "" : T.nichts;
  });

  function start() {
    const sprache = window.Office?.context?.displayLanguage || navigator.language || "de";
    T = TEXTE[/^de/i.test(sprache) ? "de" : "en"];
    document.documentElement.lang = T === TEXTE.de ? "de" : "en";
    for (const e of document.querySelectorAll("[data-t]")) e.textContent = T[e.dataset.t];
    termin = window.Office?.context?.mailbox?.item;
    if (!termin?.body?.setAsync || !termin.location?.setAsync) { melden(T.nurOutlook, true); return; }
    $("verbinden").addEventListener("submit", (e) => { e.preventDefault(); schluessel = $("schluessel").value.trim(); $("schluessel").value = ""; laden(); });
    $("neu").addEventListener("click", laden);
    $("trennen").addEventListener("click", () => { schluessel = ""; merken(""); melden(""); zeigen(false); });
    $("entfernen").addEventListener("click", () => tun(T.traegtEin, async () => { await eintragen(null); return T.raus; }));
    schluessel = lesen();
    if (schluessel) laden(); else zeigen(false);
  }
  if (window.Office) Office.onReady(start); else start();
})();
