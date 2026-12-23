// Sammelt die Texte der Oberfläche aus JavaScript und HTML. Aufruf über auslesen.py; braucht nur Node (acorn steckt darin):
//   node --expose-internals tools/sprachen/js_texte.js datei …   → JSON { text: [datei:zeile, …] }
"use strict";
const fs = require("fs"), acorn = require("internal/deps/acorn/acorn/dist/acorn");
const FORMAT = /^(b|strong|i|em|code|a|small|kbd|u)$/, funde = {};
const LUECKE = "\uE010", ENDE = "\uE011";       // Platzhalter im Zwischentext: LUECKE nr ENDE
const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', nbsp: " ", "#39": "'", ndash: "–", rarr: "→", hellip: "…", middot: "·", times: "×" };
const ent = (s) => s.replace(/&(#?\w+);/g, (g, n) => ENT[n] ?? (/^#\d+$/.test(n) ? String.fromCodePoint(+n.slice(1)) : g));

function merken(roh, wo) {
  const nr = [];
  let s = roh.replace(/\uE010(\d+)\uE011/g, (g, n) => { let i = nr.indexOf(n); if (i < 0) i = nr.push(n) - 1; return `{${i}}`; });
  s = s.replace(/\s+/g, " ").trim();
  // Auszeichnung ganz außen, Satzzeichen ohne Text
  for (let m; (m = /^<(\w+)>((?:(?!<\/?\1>).)*)<\/\1>$/.exec(s));) { if (m[1] === "code") return; s = m[2].trim(); }
  if (/^\{\d+\}$/.test(s) || !/\p{L}{2}/u.test(s.replace(/\{\d+\}|<\/?\w+>/g, " ").replace(/<code>.*?<\/code>/g, " "))) return;
  (funde[s] ??= []).push(wo);
}
function html(s, wo) {
  if (!/<\/?[a-z]/i.test(s)) {
    for (const a of s.matchAll(/(?:^|\s)(?:title|placeholder)="([^"]*)"/g)) merken(ent(a[1]), wo);
    s = ent(s);
    for (const z of s.split("\n\uE012")) merken(z, wo);
    return;
  }
  s = s.replace(/\uE012/g, "").replace(/<!--[^]*?-->/g, "").replace(/<(script|style|svg|pre)\b([^>]*)>[^]*?(<\/\1>|$)/gi, "<div $2>");
  let lauf = "";
  const offen = [];
  const raus = () => { merken(lauf.replace(/<(\w+)>\s*<\/\1>/g, ""), wo); lauf = ""; };
  const re = /<(\/?)([a-z][a-z0-9]*)((?:"[^"]*"|'[^']*'|\uE010\d+\uE011|[^>"'])*)>|([^<]+|<)/gi;
  for (let m; (m = re.exec(s));) {
    if (m[4] !== undefined) { lauf += ent(m[4]); continue; }
    const tag = m[2].toLowerCase();
    for (const a of m[3].matchAll(/\b(title|placeholder|aria-label|alt|label|data-label)=("([^"]*)"|'([^']*)')/g)) merken(ent(a[3] ?? a[4]), wo);
    if (/^(input|button)$/.test(tag) && /type="(submit|button)"/.test(m[3])) { const v = /\bvalue="([^"]*)"/.exec(m[3]); if (v) merken(ent(v[1]), wo); }
    if (FORMAT.test(tag)) {
      if (!m[1]) { offen.push(tag); lauf += `<${tag}>`; }
      else if (offen.includes(tag)) { offen.splice(offen.lastIndexOf(tag), 1); lauf += `</${tag}>`; }
    } else { for (const t of offen.splice(0).reverse()) lauf += `</${t}>`; raus(); }
  }
  for (const t of offen.reverse()) lauf += `</${t}>`;
  raus();
}

const OHNE = /^(querySelector|querySelectorAll|getElementById|addEventListener|removeEventListener|api|fetch|createElement|closest|matches|setAttribute|getAttribute|removeAttribute|hasAttribute|includes|startsWith|endsWith|split|indexOf|test|toLocaleString|toLocaleDateString|toLocaleTimeString|getContext|insertAdjacentHTML_|dispatchEvent|append_|\$|\$\$|localeCompare|contains|toggle|add_|remove|Set|RegExp|URLSearchParams|get|has|log|error|warn)$/;
function datei(quelle, name, zeile0) {
  let baum;
  try { baum = acorn.parse(quelle, { ecmaVersion: "latest", locations: true, sourceType: "script", allowReturnOutsideFunction: true }); }
  catch (e) { console.error(`${name}: ${e.message}`); return; }
  let nr = 0;
  const wo = (n) => `${name}:${n.loc.start.line + zeile0}`;
  const kette = (n) => {      // Text samt Platzhaltern; eingesetzte Ausdrücke werden selbst durchsucht
    if (n.type === "Literal" && typeof n.value === "string") return n.value.replace(/\n/g, "\n\uE012");
    if (n.type === "TemplateLiteral") return n.quasis.map((q, i) => q.value.raw.replace(/\\(u00a0|[^])/gi, (g, z) => z === "n" ? "\n\uE012" : z.length > 1 ? " " : z) + (i < n.expressions.length ? loch(n.expressions[i]) : "")).join("");
    if (n.type === "BinaryExpression" && n.operator === "+") return kette(n.left) + kette(n.right);
    return loch(n);
  };
  const loch = (n) => { geh(n); return `${LUECKE}${nr++}${ENDE}`; };
  const istText = (n) => (n.type === "Literal" && typeof n.value === "string") || n.type === "TemplateLiteral" || (n.type === "BinaryExpression" && n.operator === "+" && (istText(n.left) || istText(n.right)));
  function geh(n, eltern) {
    if (!n || typeof n.type !== "string") return;
    if (istText(n)) { html(kette(n), wo(n)); return; }
    switch (n.type) {
      case "BinaryExpression": case "SwitchCase":
        for (const k of [n.left, n.right, ...(n.consequent || [])]) if (k && !istText(k)) geh(k, n);
        return;
      case "Property": if (n.computed) geh(n.key, n); geh(n.value, n); return;
      case "MemberExpression": geh(n.object, n); if (n.computed && !istText(n.property)) geh(n.property, n); return;
      case "AssignmentExpression":
        if (n.left.type === "MemberExpression" && /^(className|cssText|id|href|src|type|name|hash|method|accept|rel|hidden)$/.test(n.left.property.name || "")) return geh(n.left, n);
        if (/textContent/.test(n.left.property?.name || "") && n.right.type === "TemplateLiteral" && /\{[^}]*:[^}]*;/.test(n.right.quasis[0].value.raw)) return;    // <style>
        break;
      case "CallExpression": case "NewExpression": {
        const f = n.callee.name || n.callee.property?.name || "", eigen = OHNE.test(f);
        geh(n.callee, n);
        n.arguments.forEach((a, i) => {
          if (eigen && istText(a) && !(f === "setAttribute" && i === 1)) return a.type === "TemplateLiteral" ? a.expressions.forEach(x => geh(x, n)) : undefined;
          if (f === "badge" && i === 0) return a.type === "ConditionalExpression" ? geh(a.test) : undefined;
          geh(a, n);
        });
        return;
      }
    }
    for (const k of Object.keys(n)) {
      if (k === "loc" || k === "regex") continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach(x => geh(x, n)); else if (v && typeof v === "object") geh(v, n);
    }
  }
  geh(baum);
}
for (const f of process.argv.slice(2)) {
  const s = fs.readFileSync(f, "utf8"), name = f.replace(/^.*\//, "");
  if (!f.endsWith(".html")) { datei(s, name, 0); continue; }
  let rest = s;
  for (const m of s.matchAll(/<script>([^]*?)<\/script>/g)) datei(m[1], name, s.slice(0, m.index).split("\n").length - 1);
  rest = rest.replace(/<!DOCTYPE[^>]*>/i, "").replace(/<title>([^]*?)<\/title>/g, "<div>$1</div>");
  html(rest, name);
}
process.stdout.write(JSON.stringify(funde));
