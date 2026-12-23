/* Sprache der Oberfläche. Der Quelltext bleibt deutsch; dieses Skript tauscht die Texte beim Anzeigen gegen die
   Übersetzung aus static/sprachen/<kürzel>.json (deutscher Text → Übersetzung). Neue Sprache: neue Datei dort, mehr nicht
   (tools/sprachen/README.md). Fehlt eine Übersetzung, bleibt der deutsche Text stehen.
   Schlüssel: {0} {1} … stehen für eingesetzte Werte, <b>…</b>, <a>…</a>, <code>…</code> usw. für Auszeichnungen.
   In der Übersetzung wählt {1:e=s} die Endung (war der Wert „e“, dann „s“).
   Nicht angefasst: Eingaben, <pre>, <textarea>, <svg>, .mono (bis auf feste Wendungen) und alles mit translate="no".
   window.T(text) übersetzt einen einzelnen Text; nötig nur, wo ein Skript mit dem angezeigten Text weiterarbeitet (suche.js). */
(() => {
  "use strict";
  const VERFUEGBAR = window.TELRISE_SPRACHEN || { de: "Deutsch" };       // setzt der Server (sprachen.py)
  const gemerkt = (document.cookie.match(/(?:^|; )telrise_sprache=([a-z-]+)/i) || [])[1];
  const vomBrowser = (navigator.languages || [navigator.language || "de"]).map(s => s.slice(0, 2).toLowerCase());
  const sprache = VERFUEGBAR[gemerkt] ? gemerkt : vomBrowser.find(s => VERFUEGBAR[s]) || (VERFUEGBAR.en ? "en" : "de");
  const waehlen = (s) => {
    document.cookie = `telrise_sprache=${s}; path=/; max-age=31536000; samesite=lax`;
    location.reload();
  };
  window.SPRACHE = { kuerzel: sprache, verfuegbar: VERFUEGBAR, waehlen };
  window.T = (s) => s;
  document.documentElement.lang = sprache;

  // ---------------- Auswahl in der Kopfzeile ----------------
  function auswahl() {
    if (Object.keys(VERFUEGBAR).length < 2 || document.getElementById("sprachwahl")) return;
    const s = document.createElement("select");
    s.id = "sprachwahl";
    s.setAttribute("translate", "no");
    s.setAttribute("aria-label", "Sprache / Language");
    s.title = "Sprache / Language";
    s.style.cssText = "width:auto;padding:4px 6px;font-size:12px";
    for (const [k, n] of Object.entries(VERFUEGBAR)) s.add(new Option(n, k, false, k === sprache));
    s.addEventListener("change", () => waehlen(s.value));
    const kopf = document.querySelector("body > header"), user = kopf && kopf.querySelector(".user");
    if (user) kopf.insertBefore(s, user);
    else if (kopf) kopf.appendChild(s);
    else { s.style.cssText += ";position:fixed;top:14px;right:14px;margin:0"; document.body.appendChild(s); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", auswahl); else auswahl();
  if (sprache === "de") return;

  // ---------------- Wörterbuch ----------------
  // Im Text stehen während der Suche Zeichen aus dem privaten Bereich für Elemente: AUF/ZU + Nummer = Auszeichnung,
  // ATOM + Nummer = etwas, das als Ganzes stehen bleibt (Knopf, Eingabefeld, Badge)
  const AUF = "\uE000", ZU = "\uE001", ATOM = "\uE002", NR0 = 0xE100;
  const FORMAT = "b|strong|i|em|code|a|small|kbd|u";
  const TAGS = new RegExp(`<(/?)(${FORMAT})>`, "g");
  const BUCHSTABE = /\p{L}/u;
  const flach = (s) => s.replace(/\s+/g, " ").trim();
  const re = (s) => s.replace(/[.*+?^${}()|[\]\\\/]/g, "\\$&");
  let genau = new Map(), muster = [], bereit = false;
  const speicher = new Map();

  // Bruchstücke wie „, {0} ohne Namen“ oder „(eingebaut)“ gelten auch ohne ihre Satzzeichen am Rand
  const ohneRand = (s) => s.replace(/^[^\p{L}\p{N}{<„]+/u, "").replace(/[^\p{L}\p{N}}>“.!?…]+$/u, "");
  function laden(woerter) {
    const buch = { ...woerter };
    for (const [de, neu] of Object.entries(woerter)) {
      const kurz = typeof neu === "string" ? ohneRand(de) : "";
      if (kurz && kurz !== de && !(kurz in buch) && !/[()]/.test(kurz)) buch[kurz] = ohneRand(neu);
    }
    for (const [de, neu] of Object.entries(buch)) {
      if (typeof neu !== "string" || de.startsWith("@")) continue;
      genau.set(de, neu);
      if (!/\{\d+\}/.test(de)) continue;
      const teile = de.split(/(\{\d+\}|<\/?(?:b|strong|i|em|code|a|small|kbd|u)>)/);
      const plaetze = [], zeichen = [];
      let quelle = "", laengstes = "", summe = 0;
      teile.forEach((t, i) => {
        if (!t) return;
        if (i % 2 === 0) {
          const vor = i > 0 && /^\{/.test(teile[i - 1]), nach = i < teile.length - 1 && /^\{/.test(teile[i + 1]);
          let kern = t, a = "", z = "";
          if (vor && kern.startsWith(" ")) { a = "(?: |(?<![\\p{L}\\p{N}]))"; kern = kern.slice(1); }
          if (nach && kern.endsWith(" ")) { z = "(?: |(?![\\p{L}\\p{N}]))"; kern = kern.slice(0, -1); }
          quelle += a + re(kern) + z;
          if (kern.length > laengstes.length) laengstes = kern;
          summe += (kern.match(/\p{L}/gu) || []).length;
        } else if (t[0] === "{") {
          plaetze.push(+t.slice(1, -1));
          quelle += "((?:(?:Die|Der|Das|Den) \\S+)?[^]*?)";      // „Die Gruppe 40“: der Artikel gehört zum Wort danach
        } else if (t[1] === "/") quelle += `${ZU}[\uE100-\uF8FF]`;
        else { plaetze.push(null); zeichen.push(t.slice(1, -1)); quelle += `${AUF}([\uE100-\uF8FF])`; }
      });
      if (summe < 2) continue;
      muster.push({ de, neu, quelle, laengstes, summe, plaetze, zeichen, punkt: de.includes(" · "), paar: +de.startsWith("{0} {1}") });
    }
    muster.sort((a, b) => b.summe - a.summe || b.paar - a.paar || a.plaetze.length - b.plaetze.length);
  }

  const ausgeglichen = (s) => {
    const offen = [];
    for (let i = 0; i < s.length; i++) {
      if (s[i] === AUF) offen.push(s[++i]);
      else if (s[i] === ZU && offen.pop() !== s[++i]) return false;
    }
    return !offen.length;
  };

  // Übersetzung mit den Elementen des Originals füllen; nummern: Tag → Nummern in der Reihenfolge des Originals
  function fuellen(neu, werte, nummern) {
    const n = {}, offen = [];
    return neu.replace(TAGS, (g, zu, tag) => {
      if (zu) { const z = offen.pop(); return z ? ZU + z : ""; }
      const liste = nummern[tag] || [], z = liste[n[tag] = (n[tag] ?? -1) + 1];
      offen.push(z);
      return z ? AUF + z : "";
    }).replace(/\{(\d+)(?::([^}]*))?\}/g, (g, nr, wahl) => {
      const w = werte[nr] ?? "";
      if (wahl === undefined) return w.fertig ?? "";
      for (const p of wahl.split(",")) { const [a, b] = p.split("="); if (a === w.roh) return b; }
      return w.roh || "";
    });
  }

  function nachMuster(s, namen) {
    const lang = s.length > 60 ? (s.match(/\p{L}/gu) || []).length / 5 : 0;      // „{0} ist {1}“ trifft sonst jeden langen Satz
    for (const m of muster) {
      if (m.summe < lang) break;            // nach Länge sortiert
      if (!s.includes(m.laengstes)) continue;
      m.re ??= new RegExp(`^${m.quelle}$`, "u");
      const f = m.re.exec(s);
      if (!f) continue;
      const werte = {}, nummern = {};
      let passt = true, z = 0;
      m.plaetze.forEach((p, i) => {
        const w = f[i + 1];
        if (p === null) {
          const tag = m.zeichen[z++];
          if (namen[w.charCodeAt(0) - NR0] !== tag) passt = false;
          (nummern[tag] ??= []).push(w);
        } else {
          if (!ausgeglichen(w) || (!m.punkt && w.includes(" · "))) passt = false;
          werte[p] = { roh: w };
        }
      });
      if (!passt) continue;
      if (m.paar && !genau.has(werte[0].roh) && muster.some(x => x !== m && x.de === m.de.slice(4))) continue;    // „{0} {1} gibt es nicht.“ nur, wenn {0} bekannt ist („Die Gruppe“)
      for (const w of Object.values(werte)) w.fertig = w.roh.length < s.length ? tr(w.roh, namen) : w.roh;
      return fuellen(m.neu, werte, nummern);
    }
    return null;
  }

  const ohneNummern = (s, namen) => s.replace(/\uE000(.)|\uE001(.)/g, (g, a, z) => a ? `<${namen[a.charCodeAt(0) - NR0]}>` : `</${namen[z.charCodeAt(0) - NR0]}>`);
  function einzeln(s, namen) {
    const nummern = {};
    const schluessel = s.replace(/\uE000(.)|\uE001(.)/g, (g, a, z) => {
      const tag = namen[(a || z).charCodeAt(0) - NR0];
      if (a) (nummern[tag] ??= []).push(a);
      return a ? `<${tag}>` : `</${tag}>`;
    });
    const t = genau.get(schluessel);
    return t === undefined ? nachMuster(s, namen) : fuellen(t, {}, nummern);
  }

  const TRENNER = [/(\uE002.)/, /( · )/, /((?<=[.!?…]) (?=[\p{Lu}„]))/u, /( [–→›] )/, /(; )/, /(: )/, /(, )/, /(\uE000.|\uE001.)/];
  function tr(roh, namen = []) {
    if (!BUCHSTABE.test(roh.replace(/[\uE000-\uE002]./g, ""))) return roh;
    const s = flach(roh), vorn = /^\s/.test(roh) ? " " : "", hinten = /\s$/.test(roh) ? " " : "";
    const merkbar = !namen.length;
    if (merkbar && speicher.has(s)) return vorn + speicher.get(s) + hinten;
    let t = null, rand, stueckweise = false;
    let huelle;
    if ((huelle = /^\uE000(.)([^]*)\uE001\1$/.exec(s)) && ausgeglichen(huelle[2]) && !/^(code|kbd)$/.test(namen[huelle[1].charCodeAt(0) - NR0]))
      t = AUF + huelle[1] + tr(huelle[2], namen) + ZU + huelle[1];
    if ((rand = /^((?:\uE002. ?)*)([^]*?)((?: ?\uE002.)*)$/.exec(s)) && rand[2] !== s && rand[2]) {      // Knöpfe und Felder am Rand
      if (genau.has(ohneNummern(rand[2], namen))) t = rand[1] + einzeln(rand[2], namen) + rand[3];
    }
    if (t === null && s.includes(ATOM)) {       // Stücke um einen Knopf, ein Feld oder .mono, wie sie im Quelltext stehen
      const teile = s.split(TRENNER[0]);
      if (teile.some((x, i) => i % 2 === 0 && x.includes(" ", 1) && genau.has(ohneNummern(flach(x), namen)))) stueckweise = true;
    }
    if (!stueckweise) t ??= einzeln(s, namen);
    if (t === null && /\uE000/.test(s) && namen.some(n => n === "code" || n === "kbd")) {     // Code bleibt, der Text darum nicht
      const teile = s.split(/(\uE000.[^\uE000\uE001]*\uE001.)/);
      if (teile.length > 1 && teile.some((x, i) => i % 2 && /^(code|kbd)$/.test(namen[x.charCodeAt(1) - NR0]) && s !== x))
        t = teile.map((x, i) => i % 2 && /^(code|kbd)$/.test(namen[x.charCodeAt(1) - NR0]) ? x : tr(x, namen)).join("");
      else if (teile.length === 3 && !teile[0] && !teile[2] && /^(code|kbd)$/.test(namen[teile[1].charCodeAt(1) - NR0])) t = s;
    }
    if (t === null && s.includes(ATOM)) {        // möglichst lange Stücke zwischen den Elementen
      const teile = s.split(TRENNER[0]);
      t = "";
      for (let i = 0; i < teile.length; i++) {
        let j = teile.length > 25 ? i : teile.length - 1, k = null;
        if (i % 2 === 0 && BUCHSTABE.test(teile[i])) for (; j > i; j--) {
          const stueck = teile.slice(i, j + 1).join("");
          if (j % 2 || !ausgeglichen(stueck) || stueck.length === s.length) continue;
          if ((k = einzeln(flach(stueck), namen)) !== null) { k = (/^ /.test(stueck) ? " " : "") + k + (/ $/.test(stueck) ? " " : ""); break; }
        } else j = i;
        if (k !== null) { t += k; i = j; } else t += i % 2 ? teile[i] : tr(teile[i], namen);
      }
    }
    if (t === null) {
      // Satzzeichen am Rand, Klammern
      let m = /^([^\p{L}\p{N}\uE000-\uE002]*)([^]*?)([^\p{L}\p{N}\uE000-\uE002]*)$/u.exec(s);
      if (m && m[2] && m[2] !== s) { const k = einzeln(m[2], namen); if (k !== null) t = m[1] + k + m[3]; }
      if (t === null && (m = /^([^()]+) \(([^()]+)\)$/.exec(s)) && ausgeglichen(m[1]) && ausgeglichen(m[2])) t = `${tr(m[1], namen)} (${tr(m[2], namen)})`;
    }
    if (t === null) for (const r of TRENNER) {
      const teile = s.split(r);
      if (teile.length < 3) continue;
      if (r !== TRENNER[TRENNER.length - 1] && !teile.every(ausgeglichen)) continue;      // nie mitten in <b>…</b> trennen
      t = teile.map((x, i) => i % 2 ? x : tr(x, namen)).join("");
      break;
    }
    if (t === null) t = s;
    if (merkbar) { if (speicher.size > 20000) speicher.clear(); speicher.set(s, t); }
    return vorn + t + hinten;
  }
  const zeilen = (s) => String(s).split("\n").map(z => tr(z)).join("\n");

  // ---------------- Seite ----------------
  const AUS = "script,style,pre,textarea,svg,.mono,[translate=no]";
  const BLOCK = /^(ADDRESS|ARTICLE|ASIDE|BLOCKQUOTE|BR|DD|DETAILS|DIV|DL|DT|FIELDSET|FIGURE|FOOTER|FORM|H[1-6]|HEADER|HR|LEGEND|LI|MAIN|NAV|OL|P|PRE|SECTION|SUMMARY|TABLE|TBODY|TD|TFOOT|TH|THEAD|TR|UL|OPTION|OPTGROUP|SCRIPT|STYLE)$/;
  const FORMAT_RE = new RegExp(`^(${FORMAT})$`);
  const fertig = new WeakMap();       // Textknoten → Text, den wir gesetzt haben
  const istFormat = (e) => FORMAT_RE.test(e.localName) && !e.matches("[translate=no]") && [...e.childNodes].every(k => k.nodeType === 3 || (k.nodeType === 1 && istFormat(k)));

  function lauf(knoten) {
    const elemente = [], namen = [], texte = [];
    const text = (k) => {
      if (k.nodeType === 3) { texte.push(k); return k.data.replace(/[\uE000-\uE002]/g, ""); }
      if (k.nodeType !== 1) return "";
      const z = String.fromCharCode(NR0 + elemente.length);
      elemente.push(k); namen.push(k.localName);
      return istFormat(k) ? AUF + z + [...k.childNodes].map(text).join("") + ZU + z : ATOM + z;
    };
    const roh = knoten.map(text).join("");
    if (!texte.some(k => BUCHSTABE.test(k.data))) return;
    const alt = texte.filter(k => fertig.get(k) === k.data);
    if (alt.length) {               // schon übersetzt; nur neu Gesetztes nachziehen
      for (const k of texte) if (!alt.includes(k) && BUCHSTABE.test(k.data)) setzen(k, tr(k.data));
      return;
    }
    const mehrzeilig = roh.includes("\n") && knoten[0].parentElement?.closest(".msg,.errors,.err");
    const neu = mehrzeilig ? roh.split("\n").map(z => tr(z, namen)).join("\n") : tr(roh, namen);
    if (texte.length === 1 && knoten.length === 1 && knoten[0].nodeType === 3) return setzen(texte[0], neu);
    if (neu === roh || flach(neu) === flach(roh)) { texte.forEach(k => fertig.set(k, k.data)); return; }
    // neu zusammensetzen: dieselben Elemente, neue Textknoten dazwischen
    const eltern = knoten[0].parentNode, danach = knoten[knoten.length - 1].nextSibling;
    const wurzel = document.createDocumentFragment(), stapel = [wurzel], benutzt = new Set();
    let puffer = "";
    const leeren = () => {
      if (!puffer) return;
      const k = document.createTextNode(puffer);
      fertig.set(k, puffer); stapel[stapel.length - 1].appendChild(k); puffer = "";
    };
    knoten.forEach(k => { if (k.nodeType === 3) k.remove(); });
    for (let i = 0; i < neu.length; i++) {
      const c = neu[i];
      if (c !== AUF && c !== ZU && c !== ATOM) { puffer += c; continue; }
      leeren();
      const e = elemente[neu.charCodeAt(++i) - NR0];
      if (c === ZU) { if (stapel.length > 1) stapel.pop(); continue; }
      if (!e || benutzt.has(e)) continue;
      benutzt.add(e);
      if (c === AUF) e.replaceChildren();
      stapel[stapel.length - 1].appendChild(e);
      if (c === AUF) stapel.push(e);
    }
    leeren();
    eltern.insertBefore(wurzel, danach);
  }
  function setzen(k, t) { fertig.set(k, t); if (k.data !== t) k.data = t; }

  const ATTR = ["title", "placeholder", "aria-label", "alt", "label", "data-label"];
  function attribute(e) {
    for (const a of ATTR) {
      const w = e.getAttribute(a);
      if (!w || e["_i18n_" + a] === w) continue;
      const t = zeilen(w);
      e["_i18n_" + a] = t;
      if (t !== w) e.setAttribute(a, t);
    }
    if (e.localName === "input" && /^(button|submit|reset)$/.test(e.type) && e.value) e.value = zeilen(e.value);
  }

  function block(e) {           // die Kinder eines Elements in Läufe teilen und übersetzen
    if (e.localName === "option" && !e.hasAttribute("value")) e.setAttribute("value", e.value);     // sonst änderte sich der Wert mit
    let sammlung = [];
    const raus = () => { if (sammlung.length) lauf(sammlung); sammlung = []; };
    for (const k of [...e.childNodes]) {
      if (k.nodeType === 1 && BLOCK.test(k.nodeName)) raus();
      else if (k.nodeType === 1 || k.nodeType === 3) sammlung.push(k);
    }
    raus();
  }
  // .mono sind Nummern, Adressen und Kennungen: nur feste Wendungen wie „noch keine“
  function mono(e) {
    const w = document.createTreeWalker(e, 4);
    for (let k; (k = w.nextNode());) if (fertig.get(k) !== k.data && (/ /.test(k.data.trim()) || k.parentElement.matches(".muted"))) {
      const s = flach(k.data), t = s.length > 40 ? einzeln(s, []) : genau.get(s);
      if (t && !/[{<]/.test(t)) setzen(k, t);
    }
  }
  function baum(e) {
    if (e.closest(AUS)) {
      if (!e.closest("script,style")) attributeIn(e);
      if (e.matches(".mono:not(pre)")) mono(e);
      return;
    }
    attributeIn(e);
    const geh = (x) => {
      if (x.matches(AUS)) { if (x.matches(".mono:not(pre)")) mono(x); return; }
      for (const k of [...x.children]) if (!istFormat(k)) geh(k);
      block(x);
    };
    geh(e);
  }
  const attributeIn = (e) => {
    attribute(e);
    e.querySelectorAll("[title],[placeholder],[aria-label],[alt],[label],[data-label],input").forEach(attribute);
  };
  // nächstes Element, das kein reines Format ist: dort beginnt der Lauf
  const traeger = (e) => { while (e && e.parentElement && istFormat(e)) e = e.parentElement; return e; };

  const waechter = new MutationObserver((liste) => arbeiten(liste));
  function arbeiten(liste) {
    if (!bereit) return;
    const baeume = new Set(), bloecke = new Set();
    for (const m of liste) {
      if (m.type === "attributes") { if (m.target.nodeType === 1) attribute(m.target); continue; }
      const ziel = m.type === "characterData" ? m.target.parentElement : m.target;
      if (!ziel || !ziel.isConnected) continue;
      const t = traeger(ziel);
      if (t && t.matches(".mono:not(pre)")) mono(t);
      else if (t && !t.closest(AUS)) bloecke.add(t);
      m.addedNodes && m.addedNodes.forEach(k => { if (k.nodeType === 1) baeume.add(k); });
    }
    for (const b of baeume) if (b.isConnected && ![...baeume].some(x => x !== b && x.contains(b))) baum(b);
    for (const b of bloecke) if (b.isConnected) block(b);
    titel();
    waechter.takeRecords();
  }
  let letzterTitel = "";
  const titel = () => { if (document.title !== letzterTitel) document.title = letzterTitel = tr(document.title); };

  // ---------------- Rückfragen, Datum ----------------
  for (const f of ["confirm", "alert", "prompt"]) {
    const orig = window[f].bind(window);
    window[f] = (s = "", ...rest) => orig(zeilen(s), ...rest);
  }
  for (const f of ["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]) {
    const orig = Date.prototype[f];
    Date.prototype[f] = function (l, o) { return orig.call(this, l === "de-DE" ? window.SPRACHE.locale || sprache : l, o); };
  }

  // Bis das Wörterbuch da ist, bleibt die Seite unsichtbar (sonst blitzt der deutsche Text auf), höchstens 3 s
  const versteck = document.createElement("style");
  versteck.textContent = "body{visibility:hidden}";
  document.head.appendChild(versteck);
  const los = () => versteck.remove();
  setTimeout(los, 3000);
  waechter.observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTR });
  window.SPRACHE.geladen = fetch(`/login/sprachen/${sprache}.json?v=${window.TELRISE_SPRACHEN_STAND || ""}`).then(r => r.json()).then(buch => {
    window.SPRACHE.locale = buch["@locale"] || sprache;
    laden(buch);
    bereit = true;
    window.T = zeilen;
    if (document.body) baum(document.body);
    titel();
    waechter.takeRecords();
    dispatchEvent(new Event("sprache"));
  }).catch(e => console.error("Wörterbuch nicht geladen:", e)).finally(los);
})();
