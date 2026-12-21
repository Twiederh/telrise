"""HTML der Oberfläche (oberflaeche.py). Eine Datei, weil das Image nur *.py enthält; {{NONCE}} setzt der Server."""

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
tr.aus td{color:var(--leise)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.9em}
#neu-schluessel{border:2px solid var(--akzent);border-radius:8px;padding:14px;margin-top:14px}
#neu-schluessel code{display:block;overflow-wrap:anywhere;margin:8px 0;user-select:all}
</style>
</head>
<body>
<header><h1>Push-Dienst</h1><span id="wer" class="leise"></span>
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
</div>
</main>
<script nonce="{{NONCE}}">
"use strict";
const $ = s => document.querySelector(s);
const FEHLER = {gruppe: "Dieses Konto gehört nicht zur erlaubten Gruppe.", anbieter: "Pocket ID ist nicht erreichbar.",
  abgelaufen: "Die Anmeldung ist abgelaufen. Bitte noch einmal versuchen.",
  gescheitert: "Die Anmeldung ist gescheitert. Bitte noch einmal versuchen."};
const zeit = t => t ? new Date(t * 1000).toLocaleString("de-DE", {dateStyle: "short", timeStyle: "short"}) : "–";
let stand = null;

function anmelden(text) {
  stand = null;
  $("#inhalt").hidden = $("#abmelden").hidden = true;
  $("#neu-schluessel").hidden = true; $("#neu-wert").textContent = ""; $("#wer").textContent = "";
  $("#anmeldung").hidden = false;
  $("#anmeldefehler").hidden = !text; $("#anmeldefehler").textContent = text || "";
}
async function api(methode, pfad, inhalt) {
  let r;
  try {
    r = await fetch(pfad, {method: methode, headers: {"X-Telrise-Request": "1", "Content-Type": "application/json"},
      body: inhalt === undefined ? undefined : JSON.stringify(inhalt)});
  } catch { throw new Error("Der Dienst ist nicht erreichbar."); }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { anmelden(stand ? "Die Sitzung ist abgelaufen." : ""); throw new Error("Bitte anmelden."); }
  if (!r.ok) throw new Error(j.fehler || `Fehler ${r.status}`);
  return j;
}
function melde(wo, text, gut) {
  const m = $("#m-" + wo); m.textContent = text; m.className = "meldung " + (gut ? "gut" : "schlecht");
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
  $("#s-apns").textContent = !a ? "Kein Schlüssel hinterlegt, iPhones werden nicht geweckt."
    : `Schlüssel ${a.key_id}, Team ${a.team_id}` + (a.quelle === "env" ? ", aus der Konfiguration des Stacks. Ein hochgeladener Schlüssel geht vor."
    : `, hochgeladen am ${zeit(a.hochgeladen)}.`);
  $("#s-apns").className = a ? "gut" : "schlecht";
  if (a && !f.key_id.value) { f.key_id.value = a.key_id; f.team_id.value = a.team_id; }
  $("[data-pruefen=apns]").disabled = !a; $("[data-loeschen=apns]").disabled = !a || a.quelle !== "upload";
  $("#s-fcm").textContent = s.fcm ? `Projekt ${s.fcm.projekt}, hochgeladen am ${zeit(s.fcm.hochgeladen)}.`
    : "Kein Schlüssel hinterlegt, Android-Geräte werden nicht geweckt.";
  $("#s-fcm").className = s.fcm ? "gut" : "schlecht";
  $("[data-pruefen=fcm]").disabled = $("[data-loeschen=fcm]").disabled = !s.fcm;
  const l = $("#liste"); l.replaceChildren();
  for (const i of s.installationen) {
    const tr = l.insertRow(); if (i.gesperrt) tr.className = "aus";
    zelle(tr, i.name); zelle(tr, i.id, true); zelle(tr, i.geraete); zelle(tr, zeit(i.angelegt)); zelle(tr, zeit(i.zuletzt));
    const td = zelle(tr, i.gesperrt ? "gesperrt" : "");
    if (!i.gesperrt) {
      const b = td.appendChild(document.createElement("button")); b.textContent = "Sperren";
      b.onclick = async () => {
        if (!confirm(`„${i.name}“ sperren? Die Anlage kann dann keine Geräte mehr wecken. Das lässt sich nicht zurücknehmen, sie braucht danach einen neuen Schlüssel.`)) return;
        try { zeige(await api("POST", `/verwaltung/installationen/${i.id}/sperren`)); melde("neu", `„${i.name}“ ist gesperrt.`, true); }
        catch (e) { melde("neu", e.message); }
      };
    }
  }
  $("#leer").hidden = s.installationen.length > 0; $(".tabelle").hidden = !s.installationen.length;
  zeigeSperren(s.sperren);
}
function zeigeSperren(f) {
  const z = $("#s-sperren"), n = f ? f.sperren.length : 0;
  z.textContent = !f ? "Kein aktueller Stand von fail2ban. Läuft der Dienst fail2ban im Stack?"
    : n ? (n === 1 ? "1 Adresse ist gesperrt." : `${n} Adressen sind gesperrt.`) : "Keine Adresse ist gesperrt.";
  z.className = f ? "" : "schlecht";
  $("#t-sperren").hidden = !n; $("#b-versuche").hidden = !f || !f.versuche.length;
  const a = $("#sperren"), b = $("#versuche"); a.replaceChildren(); b.replaceChildren();
  for (const x of f ? f.sperren : []) {
    const tr = a.insertRow(); zelle(tr, x.ip, true); zelle(tr, zeit(x.seit)); zelle(tr, x.bis ? zeit(x.bis) : "dauerhaft");
  }
  for (const x of f ? f.versuche : []) {
    const tr = b.insertRow(); zelle(tr, zeit(x.zeit)); zelle(tr, x.ip, true); zelle(tr, x.grund);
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
    f.reset(); $("#neu-name").textContent = `Schlüssel für „${name}“`; $("#neu-wert").textContent = r.schluessel;
    $("#kopieren").textContent = "Kopieren"; $("#neu-schluessel").hidden = false; zeige(r.stand);
  });
};
$("#kopieren").onclick = async () => {
  try { await navigator.clipboard.writeText($("#neu-wert").textContent); $("#kopieren").textContent = "Kopiert"; }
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
  if (!confirm("Den hochgeladenen Schlüssel entfernen? Geräte an allen Anlagen werden dann womöglich nicht mehr geweckt.")) return;
  mitKnopf(b, art, async () => { if (art === "apns") $("#f-apns").reset(); zeige(await api("DELETE", "/verwaltung/" + art)); melde(art, "Entfernt.", true); });
};
setInterval(async () => {       // nur die Sperren auffrischen, angefangene Eingaben bleiben
  if (!stand || document.hidden) return;
  try { const s = await api("GET", "/verwaltung/stand"); if (stand) zeigeSperren(stand.sperren = s.sperren); } catch {}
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
