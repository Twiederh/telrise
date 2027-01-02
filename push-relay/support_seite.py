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
}

SEITE = r"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Telrise-Support</title>
<style nonce="{{NONCE}}">
:root{color-scheme:light dark;--bg:#f4f5f7;--karte:#fff;--text:#1c2330;--leise:#5d6676;--rand:#d9dde4;--akzent:#1f5fbf;--auf:#fff;--schlecht:#b3261e;--feld:#fff}
@media(prefers-color-scheme:dark){:root{--bg:#14171c;--karte:#1d2128;--text:#e6e9ee;--leise:#9aa4b2;--rand:#343a44;--akzent:#7fb0ff;--auf:#10203a;--schlecht:#ff8a80;--feld:#15181d}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main,header{max-width:520px;margin:0 auto;padding:0 16px}
header{display:flex;gap:12px;align-items:center;padding-top:32px}h1{font-size:1.4rem;margin:0;flex:1}h2{font-size:1.1rem;margin:0 0 4px}
section{background:var(--karte);border:1px solid var(--rand);border-radius:10px;padding:18px;margin:16px 0}
.leise{color:var(--leise);font-size:.9rem}.schlecht{color:var(--schlecht)}
label{display:block;font-size:.9rem;margin-bottom:4px}
input{font:600 2rem/1.3 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.25em;text-align:center;width:100%;padding:8px;color:inherit;background:var(--feld);border:1px solid var(--rand);border-radius:6px}
button,a.knopf{font:inherit;border:1px solid var(--rand);background:transparent;color:var(--text);border-radius:6px;padding:8px 14px;cursor:pointer;text-decoration:none;display:inline-block}
.haupt{background:var(--akzent)!important;color:var(--auf)!important;border-color:var(--akzent)!important}
button:disabled{opacity:.5;cursor:default}:focus-visible{outline:2px solid var(--akzent);outline-offset:2px}
.knoepfe{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
</style></head><body>
<header><h1 data-t>Telrise-Support</h1><span id="wer" class="leise"></span><button id="ab" hidden data-t>Abmelden</button></header>
<main>
<p id="meldung" class="schlecht" role="alert" hidden></p>
<section id="anmeldung" hidden><a class="knopf haupt" href="/_support/auth/start" data-t>Mit Pocket ID anmelden</a></section>
<section id="offen" hidden><h2 data-t>Offener Zugang</h2><p><b id="o-name"></b><br><span id="o-stand" class="leise"></span></p>
<div class="knoepfe"><a class="knopf haupt" href="/" data-t>Zur Anlage</a><button id="ende" data-t>Zugang beenden</button></div></section>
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
async function api(pfad, daten) {
  let r, j;
  try { r = await fetch("/_support/" + pfad, daten ? {method: "POST", headers: {"Content-Type": "application/json", "X-Telrise-Request": "1"}, body: JSON.stringify(daten)} : {}); j = await r.json(); }
  catch { throw new Error("Der Server antwortet nicht."); }
  if (r.status === 401) { zeige(null); throw new Error(""); }
  if (!r.ok) throw new Error(j.fehler || "Der Server antwortet nicht.");
  return j;
}
function zeige(s) {
  $("#anmeldung").hidden = !!s; $("#eingabe").hidden = $("#ab").hidden = !s; $("#wer").textContent = s ? s.name : "";
  const z = s && s.zugang; $("#offen").hidden = !z;
  if (z) { $("#o-name").textContent = z.name;
    $("#o-stand").textContent = `${T(z.tunnel ? "Tunnel steht" : "Tunnel steht nicht")} · ${T("Zugang endet um")} ${new Date(z.bis * 1000).toLocaleTimeString(en ? "en" : "de", {hour: "2-digit", minute: "2-digit"})}`;
    $("#hinweis").textContent = T("Eine andere Support-ID eingeben:"); }
  else if (s) $("#code").focus();
}
const laden = async () => { try { zeige(await api("stand")); } catch (e) { if (e.message) melde(e.message); } };
$("#f").onsubmit = async ev => {
  ev.preventDefault(); const b = $("#los"); b.disabled = true; b.textContent = T("Verbindet …"); melde();
  try { await api("oeffnen", {code: $("#code").value}); location.href = "/"; }
  catch (e) { melde(e.message); b.disabled = false; b.textContent = T("Verbinden"); }
};
$("#ende").onclick = async ev => { ev.target.disabled = true; try { await api("ende", {}); } catch (e) { melde(e.message); } ev.target.disabled = false; laden(); };
$("#ab").onclick = async () => { try { await api("auth/abmelden", {}); } catch {} zeige(null); };
const f = new URLSearchParams(location.search).get("fehler"); if (location.search) history.replaceState(null, "", location.pathname);
if (f) melde(FEHLER[f] || FEHLER.gescheitert);
laden();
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
