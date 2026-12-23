"""HTML der Oberfläche (oberflaeche.py). Eine Datei, weil das Image nur *.py enthält; {{NONCE}} setzt der Server.

Deutsch und Englisch: neue Texte im JavaScript als T("… {0}", wert), Englisch unten in EN (auch die Meldungen aus oberflaeche.py)."""
import json

SEITE = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Push-Dienst</title>
<style nonce="{{NONCE}}">
:root{color-scheme:light dark;--bg:#f4f5f7;--karte:#fff;--text:#1c2330;--leise:#5d6676;--rand:#d9dde4;--akzent:#1f5fbf;
--auf:#fff;--gut:#1c7a43;--schlecht:#b3261e;--feld:#fff}
@media(prefers-color-scheme:dark){:root{--bg:#14171c;--karte:#1d2128;--text:#e6e9ee;--leise:#9aa4b2;--rand:#343a44;
--akzent:#7fb0ff;--auf:#10203a;--gut:#6fcf97;--schlecht:#ff8a80;--feld:#15181d}}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main,header{max-width:860px;margin:0 auto;padding:0 16px}
header{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;padding-top:24px;padding-bottom:8px}
#sprache{width:auto;padding:6px}
h1{font-size:1.4rem;margin:0;flex:1}
h2{font-size:1.1rem;margin:0 0 4px}
section{background:var(--karte);border:1px solid var(--rand);border-radius:10px;padding:18px;margin:16px 0}
p{margin:4px 0 12px}
.leise{color:var(--leise);font-size:.9rem}
.felder{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end;margin-top:12px}
label{display:flex;flex-direction:column;gap:4px;font-size:.9rem;flex:1 1 170px;min-width:0}
input,select{font:inherit;color:inherit;background:var(--feld);border:1px solid var(--rand);border-radius:6px;padding:8px;
width:100%;min-width:0}
button,a.knopf{font:inherit;border:1px solid var(--rand);background:transparent;color:var(--text);border-radius:6px;
padding:8px 14px;cursor:pointer;text-decoration:none;display:inline-block;white-space:nowrap}
button.haupt,a.knopf{background:var(--akzent);color:var(--auf);border-color:var(--akzent)}
button:disabled{opacity:.5;cursor:default}
:focus-visible{outline:2px solid var(--akzent);outline-offset:2px}
.knoepfe{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.gut{color:var(--gut)}.schlecht{color:var(--schlecht)}
.meldung{margin-top:10px;min-height:0}
.tabelle{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.95rem;margin-top:12px}
th,td{text-align:left;padding:8px 12px 8px 0;border-top:1px solid var(--rand);vertical-align:middle}
th{font-weight:600;color:var(--leise);font-size:.85rem;border-top:0}
#liste td:last-child{text-align:right;padding-right:0}
.haken{flex-direction:row;align-items:center;gap:8px}.haken input{width:auto}
tr.aus td{color:var(--leise)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.9em}
#neu-schluessel{border:2px solid var(--akzent);border-radius:8px;padding:14px;margin-top:14px}
#neu-schluessel code{display:block;overflow-wrap:anywhere;margin:8px 0;user-select:all}
</style>
</head>
<body>
<header><h1>Push-Dienst</h1><span id="wer" class="leise"></span>
<select id="sprache" aria-label="Sprache / Language" translate="no"><option value="de">Deutsch</option><option value="en">English</option></select>
<button id="abmelden" hidden>Abmelden</button></header>
<main>
<section id="anmeldung" hidden>
<h2>Anmeldung</h2>
<p id="anmeldefehler" class="schlecht" hidden></p>
<p><a class="knopf" href="/auth/start">Mit Pocket ID anmelden</a></p>
</section>
<div id="inhalt" hidden>
<section>
<h2>Telefonanlagen</h2>
<p class="leise">Jede Anlage bekommt einen eigenen Schlüssel. In der Anlage kommt er in die Karte „Zentraler Push-Dienst“,
Adresse <code id="adresse"></code>.</p>
<form id="f-neu" class="felder"><label>Name der Anlage<input name="name" maxlength="100" required autocomplete="off"></label>
<button class="haupt">Schlüssel erzeugen</button></form>
<div id="m-neu" class="meldung" role="status"></div>
<div id="neu-schluessel" hidden>
<strong id="neu-name"></strong><code id="neu-wert"></code>
<p class="leise">Der Schlüssel wird nur jetzt angezeigt. Der Dienst speichert nur eine Prüfsumme davon.</p>
<button id="kopieren" class="haupt">Kopieren</button> <button id="fertig">Ausblenden</button></div>
<div class="tabelle"><table><thead><tr><th>Name</th><th>Kennung</th><th>Geräte</th><th>Angelegt</th><th>Zuletzt benutzt</th>
<th></th></tr></thead><tbody id="liste"></tbody></table></div>
<p id="leer" class="leise" hidden>Noch keine Anlage angelegt.</p>
</section>
<section>
<h2>Apple (iPhone, iPad, Mac)</h2>
<p id="s-apns"></p>
<form id="f-apns">
<div class="felder"><label>Schlüsseldatei (.p8)<input type="file" name="datei" accept=".p8"></label>
<label>Key-ID<input name="key_id" maxlength="10" required autocomplete="off"></label>
<label>Team-ID<input name="team_id" maxlength="10" required autocomplete="off"></label></div>
<div class="knoepfe"><button class="haupt">Speichern</button><button type="button" data-pruefen="apns">Bei Apple prüfen</button>
<button type="button" data-loeschen="apns">Entfernen</button></div></form>
<div id="m-apns" class="meldung" role="status"></div>
</section>
<section>
<h2>Google (Android)</h2>
<p id="s-fcm"></p>
<form id="f-fcm">
<div class="felder"><label>Dienstkonto-Schlüssel (.json)<input type="file" name="datei" accept=".json,application/json" required></label></div>
<p class="leise">Firebase → Projekteinstellungen → Dienstkonten → Neuen privaten Schlüssel generieren.</p>
<div class="knoepfe"><button class="haupt">Speichern</button><button type="button" data-pruefen="fcm">Bei Google prüfen</button>
<button type="button" data-loeschen="fcm">Entfernen</button></div></form>
<div id="m-fcm" class="meldung" role="status"></div>
</section>
<section>
<h2>Gesperrte Adressen</h2>
<p class="leise">Wer zu oft einen falschen Schlüssel oder eine falsche Anmeldung schickt, wird für die Ports 80 und 443 gesperrt.</p>
<p id="s-sperren"></p>
<div class="tabelle" id="t-sperren"><table><thead><tr><th>Adresse</th><th>Gesperrt seit</th><th>Bis</th></tr></thead>
<tbody id="sperren"></tbody></table>
<p class="leise">Vorzeitig entsperren, auf dem Server: <code>sudo docker exec telrise-push-fail2ban fail2ban-client unban &lt;Adresse&gt;</code></p></div>
<div id="b-versuche"><h2>Letzte Fehlversuche</h2>
<div class="tabelle"><table><thead><tr><th>Zeit</th><th>Adresse</th><th>Grund</th></tr></thead>
<tbody id="versuche"></tbody></table></div></div>
</section>
<section id="b-update" hidden>
<h2>Version und Updates</h2>
<p id="s-update"></p>
<label class="haken"><input type="checkbox" id="u-auto"> Neue Versionen nachts automatisch einspielen</label>
<div class="knoepfe"><button id="u-jetzt">Jetzt aktualisieren</button></div>
<div id="m-update" class="meldung" role="status"></div>
</section>
</div>
</main>
<script nonce="{{NONCE}}">
"use strict";
const $ = s => document.querySelector(s);
// Sprache: gewählte, sonst die des Browsers. Wörterbuch EN unten, Schlüssel = deutscher Text, {0} … = Werte.
const EN = {{EN}};
let SPR; try { SPR = localStorage.getItem("sprache"); } catch {}
if (SPR !== "de" && SPR !== "en") SPR = /^de\b/i.test(navigator.language || "de") ? "de" : "en";
const T = (s, ...w) => {
  let t = SPR === "en" ? EN[s] : s;
  if (t === undefined) for (const [de, en] of Object.entries(EN)) {        // fertige Meldung des Servers mit Wert darin
    if (!de.includes("{0}")) continue;
    const m = new RegExp("^" + de.split(/\{\d\}/).map(x => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("(.*)") + "$").exec(s);
    if (m) { t = en; w = m.slice(1); break; }
  }
  return (t ?? s).replace(/\{(\d)\}/g, (g, n) => w[n] ?? g);
};
$("#sprache").value = SPR;
$("#sprache").onchange = ev => { try { localStorage.setItem("sprache", ev.target.value); } catch {} location.reload(); };
if (SPR === "en") {
  document.documentElement.lang = "en"; document.title = T(document.title);
  const lauf = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let k; k = lauf.nextNode();) {
    const kern = k.nodeValue.replace(/\s+/g, " ").trim();
    if (EN[kern] && !["SCRIPT", "STYLE"].includes(k.parentNode.nodeName)) k.nodeValue = k.nodeValue.replace(/\S[^]*\S|\S/, () => EN[kern]);
  }
}
const FEHLER = {gruppe: "Dieses Konto gehört nicht zur erlaubten Gruppe.", anbieter: "Pocket ID ist nicht erreichbar.",
  abgelaufen: "Die Anmeldung ist abgelaufen. Bitte noch einmal versuchen.",
  gescheitert: "Die Anmeldung ist gescheitert. Bitte noch einmal versuchen."};
const zeit = t => t ? new Date(t * 1000).toLocaleString(SPR === "de" ? "de-DE" : navigator.language.startsWith("en") ? navigator.language : "en-GB", {dateStyle: "short", timeStyle: "short"}) : "–";
let stand = null;

function anmelden(text) {
  stand = null;
  $("#inhalt").hidden = $("#abmelden").hidden = true;
  $("#neu-schluessel").hidden = true; $("#neu-wert").textContent = ""; $("#wer").textContent = "";
  $("#anmeldung").hidden = false;
  $("#anmeldefehler").hidden = !text; $("#anmeldefehler").textContent = T(text || "");
}
async function api(methode, pfad, inhalt) {
  let r;
  try {
    r = await fetch(pfad, {method: methode, headers: {"X-Telrise-Request": "1", "Content-Type": "application/json"},
      body: inhalt === undefined ? undefined : JSON.stringify(inhalt)});
  } catch { throw new Error("Der Dienst ist nicht erreichbar."); }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { anmelden(stand ? "Die Sitzung ist abgelaufen." : ""); throw new Error("Bitte anmelden."); }
  if (!r.ok) throw new Error(j.fehler || T("Fehler {0}", r.status));
  return j;
}
function melde(wo, text, gut) {
  const m = $("#m-" + wo); m.textContent = T(text); m.className = "meldung " + (gut ? "gut" : "schlecht");
}
function zelle(tr, text, code) {
  const td = tr.insertCell(); const z = code ? td.appendChild(document.createElement("code")) : td;
  z.textContent = text; return td;
}
function zeige(s) {
  stand = s;
  $("#anmeldung").hidden = true; $("#inhalt").hidden = $("#abmelden").hidden = false;
  $("#wer").textContent = s.name; $("#adresse").textContent = s.adresse;
  const a = s.apns, f = $("#f-apns");
  $("#s-apns").textContent = !a ? T("Kein Schlüssel hinterlegt, iPhones werden nicht geweckt.")
    : a.quelle === "env" ? T("Schlüssel {0}, Team {1}, aus der Konfiguration des Stacks. Ein hochgeladener Schlüssel geht vor.", a.key_id, a.team_id)
    : T("Schlüssel {0}, Team {1}, hochgeladen am {2}.", a.key_id, a.team_id, zeit(a.hochgeladen));
  $("#s-apns").className = a ? "gut" : "schlecht";
  if (a && !f.key_id.value) { f.key_id.value = a.key_id; f.team_id.value = a.team_id; }
  $("[data-pruefen=apns]").disabled = !a; $("[data-loeschen=apns]").disabled = !a || a.quelle !== "upload";
  $("#s-fcm").textContent = s.fcm ? T("Projekt {0}, hochgeladen am {1}.", s.fcm.projekt, zeit(s.fcm.hochgeladen))
    : T("Kein Schlüssel hinterlegt, Android-Geräte werden nicht geweckt.");
  $("#s-fcm").className = s.fcm ? "gut" : "schlecht";
  $("[data-pruefen=fcm]").disabled = $("[data-loeschen=fcm]").disabled = !s.fcm;
  const l = $("#liste"); l.replaceChildren();
  for (const i of s.installationen) {
    const tr = l.insertRow(); if (i.gesperrt) tr.className = "aus";
    zelle(tr, i.name); zelle(tr, i.id, true); zelle(tr, i.geraete); zelle(tr, zeit(i.angelegt)); zelle(tr, zeit(i.zuletzt));
    const td = zelle(tr, i.gesperrt ? T("gesperrt") : "");
    if (!i.gesperrt) {
      const b = td.appendChild(document.createElement("button")); b.textContent = T("Sperren");
      b.onclick = async () => {
        if (!confirm(T("„{0}“ sperren? Die Anlage kann dann keine Geräte mehr wecken. Das lässt sich nicht zurücknehmen, sie braucht danach einen neuen Schlüssel.", i.name))) return;
        try { zeige(await api("POST", `/verwaltung/installationen/${i.id}/sperren`)); melde("neu", T("„{0}“ ist gesperrt.", i.name), true); }
        catch (e) { melde("neu", e.message); }
      };
    }
  }
  $("#leer").hidden = s.installationen.length > 0; $(".tabelle").hidden = !s.installationen.length;
  zeigeSperren(s.sperren); zeigeUpdate(s.update);
}
const UPDATE = {aktuell: "Die neueste Version ist installiert.", aus: "Eine neue Version steht bereit.",
  wartet_zeit: "Eine neue Version wird im nächsten Zeitfenster eingespielt.", laeuft: "Das Update läuft.",
  zurueck: "Das letzte Update ist gescheitert, der Dienst läuft wieder mit der vorigen Version.",
  image: "Die Images der neuen Version lassen sich nicht laden.", netz: "GitHub ist nicht erreichbar.",
  zu_alt: "Die neue Version kennt automatische Updates nicht.", docker: "Docker hat das Update abgelehnt, siehe Protokoll des Dienstes update."};
function zeigeUpdate(u) {
  $("#b-update").hidden = !u; if (!u) return;
  const kurz = v => v.slice(0, 7) || "–", schlecht = u.alt || ["zurueck", "image", "netz", "zu_alt", "docker"].includes(u.stand);
  $("#s-update").textContent = T("Installiert: {0}.", kurz(u.version)) + " "
    + (u.ziel && u.ziel !== u.version ? T("Neu: {0}.", kurz(u.ziel)) + " " : "")
    + T(u.alt ? "Der Dienst update meldet sich nicht." : UPDATE[u.stand] || "Zustand unbekannt.");
  $("#s-update").className = schlecht ? "schlecht" : "";
  $("#u-auto").checked = u.auto; $("#u-jetzt").disabled = u.stand === "laeuft";
}
function zeigeSperren(f) {
  const z = $("#s-sperren"), n = f ? f.sperren.length : 0;
  z.textContent = !f ? T("Kein aktueller Stand von fail2ban. Läuft der Dienst fail2ban im Stack?")
    : n ? (n === 1 ? T("1 Adresse ist gesperrt.") : T("{0} Adressen sind gesperrt.", n)) : T("Keine Adresse ist gesperrt.");
  z.className = f ? "" : "schlecht";
  $("#t-sperren").hidden = !n; $("#b-versuche").hidden = !f || !f.versuche.length;
  const a = $("#sperren"), b = $("#versuche"); a.replaceChildren(); b.replaceChildren();
  for (const x of f ? f.sperren : []) {
    const tr = a.insertRow(); zelle(tr, x.ip, true); zelle(tr, zeit(x.seit)); zelle(tr, x.bis ? zeit(x.bis) : T("dauerhaft"));
  }
  for (const x of f ? f.versuche : []) {
    const tr = b.insertRow(); zelle(tr, zeit(x.zeit)); zelle(tr, x.ip, true); zelle(tr, T(x.grund));
  }
}
async function mitKnopf(knopf, wo, fn) {
  knopf.disabled = true; melde(wo, "", true);
  try { await fn(); } catch (e) { melde(wo, e.message); }
  finally { knopf.disabled = false; if (stand) zeige(stand); }
}
async function pruefe(art) {
  const r = await api("POST", "/verwaltung/pruefen", {art}); melde(art, r.text, r.ok);
}
$("#f-neu").onsubmit = ev => {
  ev.preventDefault(); const f = ev.target, name = f.name.value.trim();
  mitKnopf(f.querySelector("button"), "neu", async () => {
    const r = await api("POST", "/verwaltung/installationen", {name});
    f.reset(); $("#neu-name").textContent = T("Schlüssel für „{0}“", name); $("#neu-wert").textContent = r.schluessel;
    $("#kopieren").textContent = T("Kopieren"); $("#neu-schluessel").hidden = false; zeige(r.stand);
  });
};
$("#kopieren").onclick = async () => {
  try { await navigator.clipboard.writeText($("#neu-wert").textContent); $("#kopieren").textContent = T("Kopiert"); }
  catch { getSelection().selectAllChildren($("#neu-wert")); melde("neu", "Kopieren ist hier gesperrt. Der Schlüssel ist markiert, bitte mit ⌘C oder Strg+C kopieren."); }
};
$("#fertig").onclick = () => { $("#neu-schluessel").hidden = true; $("#neu-wert").textContent = ""; };
$("#f-apns").datei.onchange = ev => {      // Apple nennt die Datei AuthKey_<Key-ID>.p8
  const m = /AuthKey_([A-Z0-9]{10})/.exec(ev.target.files[0]?.name || ""); if (m) $("#f-apns").key_id.value = m[1];
};
$("#f-apns").onsubmit = ev => {
  ev.preventDefault(); const f = ev.target, d = f.datei.files[0];
  mitKnopf(f.querySelector("button"), "apns", async () => {
    const s = await api("PUT", "/verwaltung/apns", {pem: d ? await d.text() : undefined, key_id: f.key_id.value, team_id: f.team_id.value});
    f.datei.value = ""; zeige(s); await pruefe("apns");
  });
};
$("#f-fcm").onsubmit = ev => {
  ev.preventDefault(); const f = ev.target;
  mitKnopf(f.querySelector("button"), "fcm", async () => {
    const s = await api("PUT", "/verwaltung/fcm", {json: await f.datei.files[0].text()});
    f.reset(); zeige(s); await pruefe("fcm");
  });
};
for (const b of document.querySelectorAll("[data-pruefen]"))
  b.onclick = () => mitKnopf(b, b.dataset.pruefen, () => pruefe(b.dataset.pruefen));
for (const b of document.querySelectorAll("[data-loeschen]")) b.onclick = () => {
  const art = b.dataset.loeschen;
  if (!confirm(T("Den hochgeladenen Schlüssel entfernen? Geräte an allen Anlagen werden dann womöglich nicht mehr geweckt."))) return;
  mitKnopf(b, art, async () => { if (art === "apns") $("#f-apns").reset(); zeige(await api("DELETE", "/verwaltung/" + art)); melde(art, "Entfernt.", true); });
};
$("#u-auto").onchange = ev => mitKnopf(ev.target, "update", async () => zeige(await api("PUT", "/verwaltung/update", {auto: ev.target.checked})));
$("#u-jetzt").onclick = ev => mitKnopf(ev.target, "update", async () => {
  zeige(await api("PUT", "/verwaltung/update", {jetzt: true}));
  melde("update", "Der Dienst sucht jetzt nach einer neuen Version. Beim Einspielen ist er kurz nicht erreichbar, danach bitte neu anmelden.", true);
});
setInterval(async () => {       // nur Sperren und Update auffrischen, angefangene Eingaben bleiben
  if (!stand || document.hidden) return;
  try { const s = await api("GET", "/verwaltung/stand"); if (stand) { zeigeSperren(stand.sperren = s.sperren); zeigeUpdate(stand.update = s.update); } } catch {}
}, 30000);
$("#abmelden").onclick = async () => { try { await api("POST", "/auth/abmelden"); } catch {} anmelden(); };
(async () => {
  const f = new URLSearchParams(location.search).get("fehler");
  if (location.search) history.replaceState(null, "", "/");
  try { zeige(await api("GET", "/verwaltung/stand")); }
  catch (e) { anmelden(FEHLER[f] || (f ? FEHLER.gescheitert : e.message === "Bitte anmelden." ? "" : e.message)); }
})();
</script>
</body>
</html>
"""

EN = {
    "Push-Dienst": "Push service", "Abmelden": "Sign out", "Anmeldung": "Sign in", "Mit Pocket ID anmelden": "Sign in with Pocket ID",
    "Telefonanlagen": "Phone systems",
    "Jede Anlage bekommt einen eigenen Schlüssel. In der Anlage kommt er in die Karte „Zentraler Push-Dienst“, Adresse":
        "Each phone system gets its own key. Enter it there in the “Central push service” card, address",
    "Name der Anlage": "Name of the phone system", "Schlüssel erzeugen": "Create key",
    "Der Schlüssel wird nur jetzt angezeigt. Der Dienst speichert nur eine Prüfsumme davon.":
        "The key is only shown now. The service stores only a checksum of it.",
    "Kopieren": "Copy", "Kopiert": "Copied", "Ausblenden": "Hide", "Name": "Name", "Kennung": "ID", "Geräte": "Devices", "Angelegt": "Created",
    "Zuletzt benutzt": "Last used", "Noch keine Anlage angelegt.": "No phone system created yet.",
    "Schlüsseldatei (.p8)": "Key file (.p8)", "Key-ID": "Key ID", "Team-ID": "Team ID", "Speichern": "Save", "Bei Apple prüfen": "Check with Apple",
    "Entfernen": "Remove", "Entfernt.": "Removed.", "Dienstkonto-Schlüssel (.json)": "Service account key (.json)",
    "Firebase → Projekteinstellungen → Dienstkonten → Neuen privaten Schlüssel generieren.":
        "Firebase → Project settings → Service accounts → Generate new private key.",
    "Bei Google prüfen": "Check with Google", "Gesperrte Adressen": "Blocked addresses",
    "Wer zu oft einen falschen Schlüssel oder eine falsche Anmeldung schickt, wird für die Ports 80 und 443 gesperrt.":
        "Anyone who sends a wrong key or a wrong sign-in too often is blocked on ports 80 and 443.",
    "Adresse": "Address", "Gesperrt seit": "Blocked since", "Bis": "Until", "Vorzeitig entsperren, auf dem Server:": "To unblock early, on the server:",
    "sudo docker exec telrise-push-fail2ban fail2ban-client unban <Adresse>": "sudo docker exec telrise-push-fail2ban fail2ban-client unban <address>",
    "Letzte Fehlversuche": "Recent failed attempts", "Zeit": "Time", "Grund": "Reason",
    "Dieses Konto gehört nicht zur erlaubten Gruppe.": "This account does not belong to the permitted group.",
    "Pocket ID ist nicht erreichbar.": "Pocket ID cannot be reached.",
    "Die Anmeldung ist abgelaufen. Bitte noch einmal versuchen.": "The sign-in has expired. Please try again.",
    "Die Anmeldung ist gescheitert. Bitte noch einmal versuchen.": "The sign-in failed. Please try again.",
    "Der Dienst ist nicht erreichbar.": "The service cannot be reached.", "Die Sitzung ist abgelaufen.": "The session has expired.",
    "Bitte anmelden.": "Please sign in.", "Fehler {0}": "Error {0}",
    "Kein Schlüssel hinterlegt, iPhones werden nicht geweckt.": "No key stored, iPhones are not woken.",
    "Schlüssel {0}, Team {1}, aus der Konfiguration des Stacks. Ein hochgeladener Schlüssel geht vor.":
        "Key {0}, team {1}, from the stack configuration. An uploaded key takes precedence.",
    "Schlüssel {0}, Team {1}, hochgeladen am {2}.": "Key {0}, team {1}, uploaded on {2}.",
    "Projekt {0}, hochgeladen am {1}.": "Project {0}, uploaded on {1}.",
    "Kein Schlüssel hinterlegt, Android-Geräte werden nicht geweckt.": "No key stored, Android devices are not woken.",
    "gesperrt": "blocked", "Sperren": "Block",
    "„{0}“ sperren? Die Anlage kann dann keine Geräte mehr wecken. Das lässt sich nicht zurücknehmen, sie braucht danach einen neuen Schlüssel.":
        "Block “{0}”? The phone system can then no longer wake any devices. This cannot be undone; it will need a new key afterwards.",
    "„{0}“ ist gesperrt.": "“{0}” is blocked.",
    "Kein aktueller Stand von fail2ban. Läuft der Dienst fail2ban im Stack?": "No current data from fail2ban. Is the fail2ban service running in the stack?",
    "1 Adresse ist gesperrt.": "1 address is blocked.", "{0} Adressen sind gesperrt.": "{0} addresses are blocked.",
    "Keine Adresse ist gesperrt.": "No address is blocked.", "dauerhaft": "permanently", "Schlüssel für „{0}“": "Key for “{0}”",
    "Kopieren ist hier gesperrt. Der Schlüssel ist markiert, bitte mit ⌘C oder Strg+C kopieren.":
        "Copying is blocked here. The key is selected, please copy it with ⌘C or Ctrl+C.",
    "Den hochgeladenen Schlüssel entfernen? Geräte an allen Anlagen werden dann womöglich nicht mehr geweckt.":
        "Remove the uploaded key? Devices on all phone systems may then no longer be woken.",
    "Version und Updates": "Version and updates", "Neue Versionen nachts automatisch einspielen": "Install new versions automatically at night",
    "Jetzt aktualisieren": "Update now", "Installiert: {0}.": "Installed: {0}.", "Neu: {0}.": "New: {0}.", "Zustand unbekannt.": "State unknown.",
    "Der Dienst update meldet sich nicht.": "The update service is not responding.",
    "Die neueste Version ist installiert.": "The latest version is installed.", "Eine neue Version steht bereit.": "A new version is available.",
    "Eine neue Version wird im nächsten Zeitfenster eingespielt.": "A new version will be installed in the next time window.",
    "Das Update läuft.": "The update is running.",
    "Das letzte Update ist gescheitert, der Dienst läuft wieder mit der vorigen Version.":
        "The last update failed; the service is running the previous version again.",
    "Die Images der neuen Version lassen sich nicht laden.": "The images of the new version cannot be downloaded.",
    "GitHub ist nicht erreichbar.": "GitHub cannot be reached.",
    "Die neue Version kennt automatische Updates nicht.": "The new version does not support automatic updates.",
    "Docker hat das Update abgelehnt, siehe Protokoll des Dienstes update.": "Docker rejected the update, see the log of the update service.",
    "Der Dienst sucht jetzt nach einer neuen Version. Beim Einspielen ist er kurz nicht erreichbar, danach bitte neu anmelden.":
        "The service is now looking for a new version. It is briefly unavailable while installing; please sign in again afterwards.",
    # Meldungen aus oberflaeche.py
    "Die Datei ist kein gültiges JSON.": "The file is not valid JSON.",
    "Der private Schlüssel (private_key) in der Datei ist nicht lesbar.": "The private key (private_key) in the file cannot be read.",
    "client_email fehlt oder ist kein Dienstkonto.": "client_email is missing or is not a service account.",
    "project_id fehlt oder ist ungültig.": "project_id is missing or invalid.", "token_uri zeigt nicht auf Google.": "token_uri does not point to Google.",
    "Anfrage abgelehnt.": "Request rejected.", "Die Datei ist zu groß.": "The file is too large.", "Anfrage nicht lesbar.": "Request cannot be read.",
    "Speichern gescheitert, der Datenordner ist nicht beschreibbar.": "Saving failed, the data folder is not writable.",
    "Bitte die .p8-Datei auswählen": "Please select the .p8 file", "Es ist kein APNs-Schlüssel hinterlegt.": "No APNs key is stored.",
    "Es ist kein FCM-Schlüssel hinterlegt.": "No FCM key is stored.", "Apple nimmt den Schlüssel an.": "Apple accepts the key.",
    "Google nimmt den Schlüssel an.": "Google accepts the key.", "Google lehnt den Schlüssel ab.": "Google rejects the key.",
    "Apple antwortet {0}": "Apple responds {0}", "Diese Anlage gibt es nicht.": "This phone system does not exist.",
    "Der Anbieter ist nicht erreichbar.": "The provider cannot be reached.",
    "Das ist kein Dienstkonto-Schlüssel. Firebase → Projekteinstellungen → Dienstkonten → Neuen privaten Schlüssel generieren.":
        "This is not a service account key. Firebase → Project settings → Service accounts → Generate new private key.",
    "Name fehlt oder ist zu lang (höchstens 100 Zeichen).": "The name is missing or too long (100 characters at most).",
    "Key-ID muss aus 10 Zeichen A–Z/0–9 bestehen": "The key ID must consist of 10 characters A–Z/0–9",
    "Team-ID muss aus 10 Zeichen A–Z/0–9 bestehen": "The team ID must consist of 10 characters A–Z/0–9",
    "falscher Schlüssel": "wrong key", "gescheiterte Anmeldung": "failed sign-in", "fremdes Konto": "account not permitted",
}
SEITE = SEITE.replace("{{EN}}", json.dumps(EN, ensure_ascii=False).replace("</", "<\\/"))
