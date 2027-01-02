"""HTML des Support-Servers (support.py): Seite zum Anmelden und Eingeben der Support-ID, dazu LEISTE, die der Server in jede
Seite der Anlage einsetzt. Deutsch und Englisch: Text deutsch schreiben, Englisch in EN."""
import json

EN = {
    "Telrise-Support": "Telrise support", "Abmelden": "Sign out",
    "Mit Pocket ID anmelden": "Sign in with Pocket ID",
    "Der Kunde öffnet den Zugang in Telrise unter „Dienste und Updates“ mit dem Knopf „Support“ und nennt die angezeigte Support-ID.":
        "The customer opens access in Telrise under “Services and updates” with the “Support” button and tells you the support ID shown there.",
    "Support-ID (6 Ziffern)": "Support ID (6 digits)", "Verbinden": "Connect", "Verbindet …": "Connecting …",
    "Offener Zugang": "Open access", "Zur Anlage": "Go to the phone system", "Zugang beenden": "End access",
    "Zugang endet um": "Access ends at", "Tunnel steht": "tunnel is up", "Tunnel steht nicht": "tunnel is down",
    "Eine andere Support-ID eingeben:": "Enter a different support ID:",
    "Bitte anmelden.": "Please sign in.", "Anfrage abgelehnt.": "Request rejected.", "Anfrage nicht lesbar.": "Request not readable.",
    "Zu viele falsche Support-IDs. Bitte in 15 Minuten noch einmal versuchen.": "Too many wrong support IDs. Please try again in 15 minutes.",
    "Diese Support-ID gibt es nicht, oder sie ist abgelaufen.": "This support ID does not exist or has expired.",
    "Die Anlage lehnt den Zugang ab. Bitte dort einen neuen Support-Zugang öffnen.": "The phone system refuses access. Please open a new support access there.",
    "Die Support-ID stimmt, aber der Tunnel der Anlage steht noch nicht. Bitte gleich noch einmal versuchen. Bleibt es dabei, sperrt dort vermutlich eine Firewall UDP nach außen.":
        "The support ID is correct, but the tunnel of the phone system is not up yet. Please try again in a moment. If it stays that way, a firewall there is probably blocking outgoing UDP.",
    "Pocket ID ist nicht erreichbar.": "Pocket ID cannot be reached.",
    "Die Anmeldung ist abgelaufen. Bitte noch einmal versuchen.": "The sign-in has expired. Please try again.",
    "Die Anmeldung ist gescheitert. Bitte noch einmal versuchen.": "The sign-in failed. Please try again.",
    "Dieses Konto gehört nicht zur erlaubten Gruppe.": "This account is not in the permitted group.",
    "Die Anlage antwortet nicht durch den Tunnel.": "The phone system does not answer through the tunnel.",
    "Der Server antwortet nicht.": "The server does not answer.",
    "Support-Zugang": "Support access", "Tickets": "Tickets", "Kunden": "Customers", "Offene": "Open", "Alle": "All",
    "Keine Tickets.": "No tickets.", "Noch keine Kunden.": "No customers yet.", "neu": "new", "Zurück": "Back",
    "offen": "open", "wartet auf Kunden": "waiting for customer", "erledigt": "done",
    "Frage": "Question", "Fehler": "Problem", "Wunsch": "Request", "Antwort": "Reply", "Senden": "Send", "Wird gesendet …": "Sending …",
    "Danach:": "Then:", "Anhänge": "Attachments", "Ticket löschen": "Delete ticket", "Ticket samt Anhängen endgültig löschen?": "Permanently delete the ticket and its attachments?",
    "wartet auf Freigabe": "waiting for approval", "freigegeben": "approved", "gesperrt": "blocked", "Freigeben": "Approve", "Sperren": "Block",
    "Löschen": "Delete", "Kunden samt allen Tickets endgültig löschen?": "Permanently delete the customer and all of their tickets?",
    "zuletzt gemeldet": "last seen", "Version": "Version", "Support": "Support",
    "Ohne SMTP_HOST und MAIL_AN im Stack kommen keine Mails bei neuen Tickets.": "Without SMTP_HOST and MAIL_AN in the stack, no mails are sent for new tickets.",
    "Anhänge erledigter Tickets löscht der Server nach 90 Tagen.": "The server deletes attachments of completed tickets after 90 days.",
    "Bitte die Seite neu laden.": "Please reload the page.", "Dieses Ticket gibt es nicht.": "This ticket does not exist.",
    "Diesen Kunden gibt es nicht.": "This customer does not exist.", "Diesen Anhang gibt es nicht mehr.": "This attachment no longer exists.",
    "Bitte einen Text schreiben.": "Please write a text.", "Der Text ist zu lang.": "The text is too long.",
    "KI-Assistent darf mitlesen": "AI assistant may read along", "Der Support-Zugang ist beendet.": "Support access has ended.",
    "Nur lesen, ohne Aufnahmen, Voicemails, Faxe und Chats. Der Kunde sieht es im Banner. Was der Assistent liest, geht an seinen Anbieter.":
        "Read only, without recordings, voicemails, faxes and chats. The customer sees it in the banner. What the assistant reads goes to its provider.",
    "KI-Zugriff": "AI access", "nur lesen": "read only", "lesen und antworten": "read and reply", "Schlüssel anlegen": "Create key",
    "Ein KI-Assistent wie Claude liest damit alle Tickets samt Protokollen und Bildschirmfotos. Alles, was er liest, geht an seinen Anbieter, auch Namen und Rufnummern der Kunden.":
        "This lets an AI assistant such as Claude read all tickets including logs and screenshots. Everything it reads goes to its provider, including customers' names and phone numbers.",
    "Antworten gehen sofort an den Kunden, mit deinem Namen und dem Zusatz „(KI-Assistent)“.": "Replies go to the customer immediately, with your name and the addition “(KI-Assistent)” (AI assistant).",
    "Schlüssel angelegt, er ist nur jetzt sichtbar. Einrichten in Claude Code (Terminal):": "Key created, it is only visible now. Set up in Claude Code (terminal):",
    "Kopieren": "Copy", "Kopiert": "Copied", "Name": "Name", "zuletzt benutzt": "last used", "nie": "never",
    "Schlüssel löschen? Der Assistent kommt dann nicht mehr herein.": "Delete the key? The assistant will then no longer have access.",
    "Zu viele Schlüssel, bitte erst einen löschen.": "Too many keys, please delete one first.",
    "Höchstens 10 Anhänge je Nachricht.": "At most 10 attachments per message.",
    "Anhänge: höchstens 15 MB je Datei und 40 MB zusammen.": "Attachments: at most 15 MB per file and 40 MB in total.",
}

SEITE = r"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Telrise-Support</title>
<style nonce="{{NONCE}}">
:root{color-scheme:light dark;--bg:#f4f5f7;--karte:#fff;--text:#1c2330;--leise:#5d6676;--rand:#d9dde4;--akzent:#1f5fbf;--auf:#fff;--schlecht:#b3261e;--feld:#fff}
@media(prefers-color-scheme:dark){:root{--bg:#14171c;--karte:#1d2128;--text:#e6e9ee;--leise:#9aa4b2;--rand:#343a44;--akzent:#7fb0ff;--auf:#10203a;--schlecht:#ff8a80;--feld:#15181d}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main,header{max-width:860px;margin:0 auto;padding:0 16px}
header{display:flex;gap:12px;align-items:center;padding-top:32px}h1{font-size:1.4rem;margin:0;flex:1}h2{font-size:1.1rem;margin:0 0 4px}
section{background:var(--karte);border:1px solid var(--rand);border-radius:10px;padding:18px;margin:16px 0}
.leise{color:var(--leise);font-size:.9rem}.schlecht{color:var(--schlecht)}
label{display:block;font-size:.9rem;margin-bottom:4px}
#code{font:600 2rem/1.3 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.25em;text-align:center;width:100%;padding:8px;color:inherit;background:var(--feld);border:1px solid var(--rand);border-radius:6px}
button,a.knopf{font:inherit;border:1px solid var(--rand);background:transparent;color:var(--text);border-radius:6px;padding:8px 14px;cursor:pointer;text-decoration:none;display:inline-block}
.haupt{background:var(--akzent)!important;color:var(--auf)!important;border-color:var(--akzent)!important}
button:disabled{opacity:.5;cursor:default}:focus-visible{outline:2px solid var(--akzent);outline-offset:2px}
.knoepfe{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
#eingabe form,#offen{max-width:520px}
textarea,select,input[type=file]{font:inherit;color:inherit;background:var(--feld);border:1px solid var(--rand);border-radius:6px;padding:8px;max-width:100%}textarea{width:100%;min-height:120px}
nav{display:flex;gap:4px;border-bottom:1px solid var(--rand);margin-top:16px}nav button{border:0;border-bottom:2px solid transparent;border-radius:0}nav button.an{border-color:var(--akzent);color:var(--akzent);font-weight:600}
table{width:100%;border-collapse:collapse}td{padding:8px 6px;border-top:1px solid var(--rand);vertical-align:top;overflow-wrap:anywhere}tr.klick{cursor:pointer}tr.klick:hover{background:var(--bg)}
.zahl{background:var(--schlecht);color:var(--karte);border-radius:10px;padding:0 7px;font-size:.8rem;font-weight:600;margin-left:6px}
.marke{border:1px solid var(--rand);border-radius:10px;padding:1px 8px;font-size:.85rem;white-space:nowrap}.marke.offen{border-color:var(--akzent);color:var(--akzent)}
.beitrag{border:1px solid var(--rand);border-radius:8px;padding:10px 12px;margin:10px 0}.beitrag.support{margin-left:32px;background:var(--bg)}.beitrag p{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0}
.bilder{display:flex;flex-wrap:wrap;gap:8px}.bilder img{max-width:220px;max-height:160px;border:1px solid var(--rand);border-radius:6px;cursor:zoom-in}.bilder img.gross{max-width:100%;max-height:none;cursor:zoom-out}
</style></head><body>
<header><h1 data-t>Telrise-Support</h1><span id="wer" class="leise"></span><button id="ab" hidden data-t>Abmelden</button></header>
<main>
<p id="meldung" class="schlecht" role="alert" hidden></p>
<section id="anmeldung" hidden><a class="knopf haupt" href="/_support/auth/start" data-t>Mit Pocket ID anmelden</a></section>
<nav id="reiter" hidden><button data-r="zugang" data-t>Support-Zugang</button><button data-r="tickets"><span data-t>Tickets</span><span class="zahl" id="z-t" hidden></span></button><button data-r="kunden"><span data-t>Kunden</span><span class="zahl" id="z-k" hidden></span></button><button data-r="ki" data-t>KI-Zugriff</button></nav>
<section id="t-liste" hidden></section><section id="t-eins" hidden></section><section id="k-liste" hidden></section><section id="ki" hidden></section>
<section id="offen" hidden><h2 data-t>Offener Zugang</h2><p><b id="o-name"></b><br><span id="o-stand" class="leise"></span></p>
<div class="knoepfe"><a class="knopf haupt" href="/" data-t>Zur Anlage</a><button id="ende" data-t>Zugang beenden</button></div>
<p><label><input type="checkbox" id="o-ki"> <span data-t>KI-Assistent darf mitlesen</span></label><span class="leise" data-t>Nur lesen, ohne Aufnahmen, Voicemails, Faxe und Chats. Der Kunde sieht es im Banner. Was der Assistent liest, geht an seinen Anbieter.</span></p></section>
<section id="eingabe" hidden><p class="leise" id="hinweis" data-t>Der Kunde öffnet den Zugang in Telrise unter „Dienste und Updates“ mit dem Knopf „Support“ und nennt die angezeigte Support-ID.</p>
<form id="f"><label for="code" data-t>Support-ID (6 Ziffern)</label>
<input id="code" inputmode="numeric" autocomplete="off" maxlength="7" pattern="[0-9]{3} ?[0-9]{3}" required>
<div class="knoepfe"><button class="haupt" id="los" data-t>Verbinden</button></div></form></section>
</main>
<script nonce="{{NONCE}}">
const EN = {{EN}}, en = !(navigator.language || "de").toLowerCase().startsWith("de"), T = s => en && EN[s] || s, $ = s => document.querySelector(s);
document.documentElement.lang = en ? "en" : "de"; document.title = T(document.title);
for (const x of document.querySelectorAll("[data-t]")) x.textContent = T(x.textContent);
const FEHLER = {anbieter: "Pocket ID ist nicht erreichbar.", abgelaufen: "Die Anmeldung ist abgelaufen. Bitte noch einmal versuchen.",
  gescheitert: "Die Anmeldung ist gescheitert. Bitte noch einmal versuchen.", gruppe: "Dieses Konto gehört nicht zur erlaubten Gruppe.",
  weg: "Die Anlage antwortet nicht durch den Tunnel."};
const melde = t => { $("#meldung").textContent = T(t || ""); $("#meldung").hidden = !t; };
const SEITE = "{{SEITE}}";
async function api(pfad, daten, methode, roh) {
  let r, j;
  const form = daten instanceof FormData, kopf = {"X-Telrise-Request": "1", "X-Telrise-Seite": SEITE};
  if (daten && !form) kopf["Content-Type"] = "application/json";
  try { r = await fetch("/_support/" + pfad, {method: methode || (daten ? "POST" : "GET"), headers: kopf, body: daten && (form ? daten : JSON.stringify(daten))});
    if (roh && r.ok) return await r.blob(); j = await r.json(); }
  catch { throw new Error("Der Server antwortet nicht."); }
  if (r.status === 401) { zeige(null); throw new Error(""); }
  if (j.neu_laden) { location.reload(); throw new Error(""); }
  if (!r.ok) throw new Error(j.fehler || "Der Server antwortet nicht.");
  return j;
}
let angemeldet = false, reiter = "zugang", L = null, offenNur = true;
function zeige(s) {
  angemeldet = !!s; $("#anmeldung").hidden = !!s; $("#ab").hidden = $("#reiter").hidden = !s; $("#eingabe").hidden = !s || reiter !== "zugang";
  if (!s) for (const x of ["#t-liste", "#t-eins", "#k-liste", "#ki"]) $(x).hidden = true; $("#wer").textContent = s ? s.name : "";
  const z = s && s.zugang; $("#offen").hidden = !z || reiter !== "zugang";
  if (z) { $("#o-name").textContent = z.name; $("#o-ki").checked = z.ki;
    $("#o-stand").textContent = `${T(z.tunnel ? "Tunnel steht" : "Tunnel steht nicht")} · ${T("Zugang endet um")} ${new Date(z.bis * 1000).toLocaleTimeString(en ? "en" : "de", {hour: "2-digit", minute: "2-digit"})}`;
    $("#hinweis").textContent = T("Eine andere Support-ID eingeben:"); }
  else if (s && reiter === "zugang") $("#code").focus();
}
const laden = async () => { try { zeige(await api("stand")); } catch (e) { if (e.message) melde(e.message); } };
$("#f").onsubmit = async ev => {
  ev.preventDefault(); const b = $("#los"); b.disabled = true; b.textContent = T("Verbindet …"); melde();
  try { await api("oeffnen", {code: $("#code").value}); location.href = "/"; }
  catch (e) { melde(e.message); b.disabled = false; b.textContent = T("Verbinden"); }
};
$("#ende").onclick = async ev => { ev.target.disabled = true; try { await api("ende", {}); } catch (e) { melde(e.message); } ev.target.disabled = false; laden(); };
$("#o-ki").onchange = async ev => { try { await api("ki", {an: ev.target.checked}); } catch (e) { melde(e.message); } laden(); };
$("#ab").onclick = async () => { try { await api("auth/abmelden", {}); } catch {} zeige(null); };
const f = new URLSearchParams(location.search).get("fehler"); if (location.search) history.replaceState(null, "", location.pathname);
if (f) melde(FEHLER[f] || FEHLER.gescheitert);

// --- Tickets und Kunden. Alles vom Kunden kommt nur als Text in die Seite (el), nie als HTML ---
const ZU = {offen: "offen", wartet: "wartet auf Kunden", erledigt: "erledigt"}, ART = {frage: "Frage", fehler: "Fehler", wunsch: "Wunsch"},
  KZ = {neu: "wartet auf Freigabe", frei: "freigegeben", gesperrt: "gesperrt"};
const zeit = t => new Date(t * 1000).toLocaleString(en ? "en" : "de", {dateStyle: "short", timeStyle: "short"});
const el = (n, a, ...k) => { const e = document.createElement(n); for (const [x, w] of Object.entries(a || {})) x in e && x !== "list" ? e[x] = w : e.setAttribute(x, w); e.append(...k.filter(x => x != null)); return e; };
const groesse = n => n > 1e6 ? (n / 1048576).toFixed(1) + " MB" : Math.ceil(n / 1024) + " KB";
const tun = async (b, fn) => { b.disabled = true; melde(); try { await fn(); } catch (e) { melde(e.message); } b.disabled = false; };
function zahlen() {
  const t = L.tickets.filter(x => x.neu).length, k = L.kunden.filter(x => x.zustand === "neu").length;
  $("#z-t").textContent = t; $("#z-t").hidden = !t; $("#z-k").textContent = k; $("#z-k").hidden = !k;
}
function malen() {
  for (const b of document.querySelectorAll("#reiter button")) b.className = b.dataset.r === reiter ? "an" : "";
  $("#t-liste").hidden = reiter !== "tickets"; $("#k-liste").hidden = reiter !== "kunden"; $("#t-eins").hidden = true; $("#ki").hidden = reiter !== "ki";
  if (!L) return;
  const liste = L.tickets.filter(t => !offenNur || t.zustand === "offen" || t.neu);
  $("#t-liste").replaceChildren(el("div", {className: "knoepfe"}, ...[[true, "Offene"], [false, "Alle"]].map(([w, t]) =>
      el("button", {textContent: T(t), className: offenNur === w ? "haupt" : "", onclick: () => { offenNur = w; malen(); }}))),
    el("table", {}, ...liste.map(t => el("tr", {className: "klick", tabIndex: 0, onclick: () => eins(t.nr), onkeydown: e => e.key === "Enter" && eins(t.nr)},
      el("td", {textContent: "#" + t.nr}), el("td", {}, el(t.neu ? "b" : "span", {textContent: t.betreff}), t.neu ? el("span", {className: "zahl", textContent: T("neu")}) : null,
        el("div", {className: "leise", textContent: `${t.kunde || "–"} · ${T(ART[t.art])}`})),
      el("td", {}, el("span", {className: "marke " + t.zustand, textContent: T(ZU[t.zustand])})), el("td", {className: "leise", textContent: zeit(t.geaendert)})))),
    liste.length ? "" : el("p", {className: "leise", textContent: T("Keine Tickets.")}),
    L.mail ? "" : el("p", {className: "leise", textContent: T("Ohne SMTP_HOST und MAIL_AN im Stack kommen keine Mails bei neuen Tickets.")}));
  const knopf = (k, text, fn) => el("button", {textContent: T(text), onclick: ev => tun(ev.target, async () => { await fn(); await holen(); })});
  $("#k-liste").replaceChildren(el("table", {}, ...L.kunden.map(k => el("tr", {},
      el("td", {}, el("b", {textContent: k.name}), el("div", {className: "leise", textContent: k.mail}),
        el("div", {className: "leise", textContent: `${T("zuletzt gemeldet")} ${zeit(k.gesehen)}${k.version ? ` · ${T("Version")} ${k.version}` : ""}`})),
      el("td", {}, el("span", {className: "marke" + (k.zustand === "neu" ? " offen" : ""), textContent: T(KZ[k.zustand])})),
      el("td", {}, el("div", {className: "knoepfe"}, k.zustand !== "frei" ? knopf(k, "Freigeben", () => api("kunden/" + k.id, {zustand: "frei"})) : null,
        k.zustand !== "gesperrt" ? knopf(k, "Sperren", () => api("kunden/" + k.id, {zustand: "gesperrt"})) : null,
        knopf(k, "Löschen", async () => { if (confirm(T("Kunden samt allen Tickets endgültig löschen?"))) await api("kunden/" + k.id, null, "DELETE"); })))))),
    L.kunden.length ? "" : el("p", {className: "leise", textContent: T("Noch keine Kunden.")}));
}
function anhang(a) {
  const pfad = "anhang/" + a.id;
  if (a.typ.startsWith("image/")) {
    const b = el("img", {alt: a.name, title: a.name, onclick: () => b.classList.toggle("gross")});
    api(pfad, null, null, true).then(x => { b.src = URL.createObjectURL(new Blob([x], {type: a.typ})); }, () => {});
    return b;
  }
  return el("button", {textContent: `${a.name} (${groesse(a.groesse)})`, onclick: ev => tun(ev.target, async () => {
    const u = URL.createObjectURL(new Blob([await api(pfad, null, null, true)], {type: "application/octet-stream"}));
    el("a", {href: u, download: a.name}).click(); setTimeout(() => URL.revokeObjectURL(u), 60000); })});
}
async function eins(nr) {
  melde();
  let t; try { t = await api("tickets/" + nr); } catch (e) { melde(e.message); return; }
  const text = el("textarea", {maxLength: 20000, ariaLabel: T("Antwort")}), datei = el("input", {type: "file", multiple: true, ariaLabel: T("Anhänge")}),
    nach = el("select", {ariaLabel: T("Danach:")}, ...[["wartet", 1], ["offen", 0], ["erledigt", 0]].map(([w, s]) => el("option", {value: w, selected: !!s, textContent: T(ZU[w])}))),
    los = el("button", {className: "haupt", textContent: T("Senden")});
  los.onclick = () => tun(los, async () => {
    const f = new FormData(); f.append("daten", JSON.stringify({text: text.value, zustand: nach.value}));
    for (const d of datei.files) f.append("datei", d);
    los.textContent = T("Wird gesendet …");
    try { await api("tickets/" + nr, f); } finally { los.textContent = T("Senden"); }
    await eins(nr); });
  $("#t-eins").replaceChildren(el("div", {className: "knoepfe"}, el("button", {textContent: "← " + T("Zurück"), onclick: holen}),
      el("button", {textContent: T("Ticket löschen"), onclick: ev => tun(ev.target, async () => { if (confirm(T("Ticket samt Anhängen endgültig löschen?"))) { await api("tickets/" + nr, null, "DELETE"); await holen(); } })})),
    el("h2", {textContent: `#${t.nr} ${t.betreff}`}), el("p", {}, el("span", {className: "marke " + t.zustand, textContent: T(ZU[t.zustand])}),
      el("span", {className: "leise", textContent: ` ${T(ART[t.art])} · ${t.kunde.name} · ${t.kunde.mail}`})),
    ...t.beitraege.map(b => el("div", {className: "beitrag " + b.von}, el("div", {className: "leise", textContent:
        `${b.name} · ${zeit(b.zeit)}${b.version ? ` · ${T("Version")} ${b.version}` : ""}`}), b.text ? el("p", {textContent: b.text}) : null,
      b.anhaenge.length ? el("div", {className: "bilder"}, ...b.anhaenge.map(anhang)) : null)),
    el("h2", {textContent: T("Antwort")}), text, el("div", {className: "knoepfe"}, datei), el("div", {className: "knoepfe"}, el("span", {textContent: T("Danach:")}), nach, los),
    el("p", {className: "leise", textContent: T("Anhänge erledigter Tickets löscht der Server nach 90 Tagen.")}));
  $("#t-liste").hidden = true; $("#t-eins").hidden = false; scrollTo(0, 0);
}
async function holen() { try { L = await api("tickets"); zahlen(); malen(); } catch (e) { if (e.message) melde(e.message); } }
$("#reiter").onclick = async e => { const b = e.target.closest("[data-r]"); if (!b) return; reiter = b.dataset.r; melde(); malen(); await laden(); if (angemeldet) await holen(); if (angemeldet && reiter === "ki") await tun(b, async () => ki(await api("schluessel"))); };
function ki(d) {
  const name = el("input", {maxLength: 40, placeholder: "Claude Code", ariaLabel: T("Name"), type: "text"}),
    darf = el("select", {ariaLabel: T("KI-Zugriff")}, el("option", {value: "", textContent: T("nur lesen")}), el("option", {value: "1", textContent: T("lesen und antworten")}));
  name.style.cssText = "font:inherit;padding:8px;color:inherit;background:var(--feld);border:1px solid var(--rand);border-radius:6px";
  const befehl = d.neu && el("textarea", {readOnly: true, value: `claude mcp add --scope user --transport http telrise-support ${location.origin}/_support/mcp --header "Authorization: Bearer ${d.neu}"`});
  $("#ki").replaceChildren(el("p", {className: "leise", textContent: T("Ein KI-Assistent wie Claude liest damit alle Tickets samt Protokollen und Bildschirmfotos. Alles, was er liest, geht an seinen Anbieter, auch Namen und Rufnummern der Kunden.")}),
    el("p", {className: "leise", textContent: T("Antworten gehen sofort an den Kunden, mit deinem Namen und dem Zusatz „(KI-Assistent)“.")}),
    ...(befehl ? [el("p", {textContent: T("Schlüssel angelegt, er ist nur jetzt sichtbar. Einrichten in Claude Code (Terminal):")}), befehl,
      el("div", {className: "knoepfe"}, el("button", {textContent: T("Kopieren"), onclick: async ev => { await navigator.clipboard.writeText(befehl.value); ev.target.textContent = T("Kopiert"); }}))] : []),
    el("table", {}, ...d.schluessel.map(s => el("tr", {}, el("td", {}, el("b", {textContent: s.name}), el("div", {className: "leise",
        textContent: `${s.wer} · ${zeit(s.seit)} · ${T("zuletzt benutzt")}: ${s.zuletzt ? zeit(s.zuletzt) : T("nie")}`})),
      el("td", {}, el("span", {className: "marke", textContent: T(s.antworten ? "lesen und antworten" : "nur lesen")})),
      el("td", {}, el("button", {textContent: T("Löschen"), onclick: ev => tun(ev.target, async () => { if (confirm(T("Schlüssel löschen? Der Assistent kommt dann nicht mehr herein."))) ki(await api("schluessel/" + s.id, null, "DELETE")); })}))))),
    el("div", {className: "knoepfe"}, name, darf, el("button", {className: "haupt", textContent: T("Schlüssel anlegen"), onclick: ev => tun(ev.target, async () =>
      ki(await api("schluessel", {name: name.value, antworten: !!darf.value})))})));
}
setInterval(() => { if (angemeldet && !document.hidden && $("#t-eins").hidden) holen(); }, 60000);
laden().then(() => { malen(); if (angemeldet) holen(); });
</script></body></html>
""".replace("{{EN}}", json.dumps(EN, ensure_ascii=False).replace("<", "\\u003c"))

# In jede Seite der Anlage: Kennung des Zugangs an eigene Anfragen (siehe support.py) und ein Hinweis, wo man gerade ist
LEISTE = r"""<script>(() => {
const D = {{DATEN}}, K = "X-Telrise-Zugang", eigen = u => new URL(u, location.href).origin === location.origin, f = window.fetch;
window.fetch = (u, o) => { const r = new Request(u, o); if (eigen(r.url)) r.headers.set(K, D.id); return f(r); };
const X = XMLHttpRequest.prototype, auf = X.open, los = X.send;
X.open = function (m, u, ...w) { this._eigen = eigen(u); return auf.call(this, m, u, ...w); };
X.send = function (b) { if (this._eigen) this.setRequestHeader(K, D.id); return los.call(this, b); };
addEventListener("DOMContentLoaded", () => {
  const en = document.documentElement.lang === "en" || /telrise_sprache=en/.test(document.cookie), a = document.createElement("a");
  a.href = "/_support/"; a.textContent = `Support: ${D.name}`; a.title = en ? "Switch or end support access" : "Support-Zugang wechseln oder beenden";
  a.translate = false; a.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:99999;background:#b3261e;color:#fff;padding:8px 14px;border-radius:20px;font:600 14px system-ui,sans-serif;text-decoration:none;box-shadow:0 2px 8px #0006";
  document.body.append(a);
});
})();</script>"""
