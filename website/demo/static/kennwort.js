/* Knopf „Anzeigen“ an jedem Kennwortfeld, auch an später gezeichneten. Zeigt nur, was im Feld steht;
   gespeicherte Kennwörter schickt der Server nie. Beim Absenden wird wieder verdeckt. */
(() => {
  "use strict";
  const AUGE = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" style="display:block;pointer-events:none"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/><path class="strich" d="M4 4l16 16"/></svg>';

  function einbauen(feld) {
    if (feld.dataset.auge !== undefined) return;
    feld.dataset.auge = "";
    const aktiv = document.activeElement === feld;
    const huelle = document.createElement("span"), knopf = document.createElement("button");
    huelle.style.cssText = "position:relative;display:block;flex:1 1 auto;min-width:0";
    huelle.style.marginBottom = getComputedStyle(feld).marginBottom;
    feld.style.marginBottom = "0";
    feld.style.paddingRight = "36px";
    knopf.type = "button";
    knopf.style.cssText = "position:absolute;right:4px;top:50%;transform:translateY(-50%);width:auto;margin:0;padding:5px;border:0;background:none;color:inherit;opacity:.65;cursor:pointer";
    knopf.innerHTML = AUGE;
    const zeigen = (an) => {
      feld.type = an ? "text" : "password";
      knopf.title = an ? "Verbergen" : "Anzeigen";
      knopf.setAttribute("aria-label", an ? "Kennwort verbergen" : "Kennwort anzeigen");
      knopf.querySelector(".strich").style.display = an ? "" : "none";
    };
    zeigen(false);
    knopf.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      zeigen(feld.type === "password");
      feld.focus();
    });
    if (feld.form) feld.form.addEventListener("submit", () => zeigen(false), true);
    feld.replaceWith(huelle);
    huelle.append(feld, knopf);
    if (aktiv) feld.focus();
  }

  const suchen = () => document.querySelectorAll('input[type="password"]:not([data-auge])').forEach(einbauen);
  suchen();
  new MutationObserver(suchen).observe(document.documentElement, { childList: true, subtree: true });
})();

// Zertifikat als Datei: <input type="file" data-zertifikat="<Feld>"> füllt das Textfeld, oder die Datei auf das Textfeld
// (data-zertifikat-ziel) ziehen. Text (PEM) bleibt, wie er ist, binär (DER, von Windows) wird umgerechnet.
(() => {
  async function lesen(datei, ziel) {
    const b = new Uint8Array(await datei.arrayBuffer());
    const text = new TextDecoder().decode(b);
    if (text.includes("-----BEGIN")) ziel.value = (text.match(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g) || [text.trim()]).join("\n") + "\n";
    else if (b[0] === 0x30 && b.length < 20000) {
      let roh = ""; b.forEach(x => { roh += String.fromCharCode(x); });
      ziel.value = "-----BEGIN CERTIFICATE-----\n" + btoa(roh).match(/.{1,64}/g).join("\n") + "\n-----END CERTIFICATE-----\n";
    } else { alert(T("Diese Datei ist kein Zertifikat.")); return; }
    ziel.dispatchEvent(new Event("input", { bubbles: true }));
  }
  const T = (t) => window.T ? window.T(t) : t;
  document.addEventListener("change", (e) => {
    const f = e.target;
    if (f.matches && f.matches("input[type=file][data-zertifikat]") && f.files[0]) lesen(f.files[0], f.form.elements[f.dataset.zertifikat]);
  });
  const feld = (e) => e.target.closest && e.target.closest("textarea[data-zertifikat-ziel]");
  document.addEventListener("dragover", (e) => { if (feld(e) && [...e.dataTransfer.types].includes("Files")) e.preventDefault(); });
  document.addEventListener("drop", (e) => {
    const z = feld(e), d = e.dataTransfer && e.dataTransfer.files[0];
    if (z && d) { e.preventDefault(); lesen(d, z); }
  });
})();

// Zertifikat des Mailservers (mail_tls.py): MailZertifikat(<Element>, <Antwort der Testmail oder null>, <danach>) zeigt, welchem
// Zertifikat Telrise vertraut, oder bietet nach einer gescheiterten Testmail an, dem vorgelegten zu vertrauen
window.MailZertifikat = async (el, antwort, danach) => {
  const T = (t) => window.T ? window.T(t) : t;
  const ruf = async (methode, ca) => {
    try {
      const r = await fetch("/api/umgebung/mail-zertifikat", { method: methode, headers: { "Content-Type": "application/json" }, ...(methode === "PUT" ? { body: JSON.stringify({ ca }) } : {}) });
      return await r.json();
    } catch { return { ok: false, error: "telrise ist nicht erreichbar." }; }
  };
  const zeile = (titel, wert, eng) => {
    const d = document.createElement("div"), s = document.createElement("span");
    d.append(titel + ": "); s.textContent = wert; if (eng) { s.className = "mono"; s.style.cssText = "font-size:12px;word-break:break-all"; }
    d.append(s); return d;
  };
  const daten = (z) => [zeile("Name", z.name), zeile("Aussteller", z.aussteller), zeile("Gültig bis", z.bis), zeile("SHA-256", z.fingerabdruck, true)];
  const knopf = (text, tun, haupt) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = text; if (haupt) b.className = "primary";
    b.addEventListener("click", tun); return b;
  };
  const setzen = async (ca) => {
    const r = await ruf("PUT", ca);
    if (!r.ok) { alert(T(r.error || "Fehler")); return; }
    danach(!!ca);
  };
  const hinweis = (t) => { const d = document.createElement("div"); d.className = "hint"; d.textContent = t; return d; };
  const aktionen = (...k) => { const d = document.createElement("div"); d.className = "actions"; d.append(...k); return d; };
  if (antwort && antwort.mail_zertifikat !== undefined) {
    const z = antwort.mail_zertifikat, ca = document.createElement("textarea"), form = document.createElement("form"), datei = document.createElement("input"), titel = document.createElement("label");
    ca.name = "ca"; ca.hidden = true; datei.type = "file"; datei.dataset.zertifikat = "ca"; datei.accept = ".crt,.cer,.pem,.der,application/x-x509-ca-cert";
    titel.textContent = "Oder das Zertifikat der eigenen Zertifizierungsstelle (Datei .crt, .cer oder .pem)";
    ca.addEventListener("input", () => setzen(ca.value));
    form.append(titel, datei, ca);
    el.replaceChildren(...(z ? [...daten(z), hinweis("Nur vertrauen, wenn das Ihr Mailserver ist. Im Zweifel den Fingerabdruck dort vergleichen. Bekommt der Mailserver ein neues Zertifikat, müssen Sie es hier erneut bestätigen."),
      aktionen(knopf("Diesem Zertifikat vertrauen", () => setzen(z.pem), true))] : []), form);
    return;
  }
  const r = await ruf("GET");
  el.replaceChildren(...(r.ok && r.zertifikat ? [hinweis("Telrise vertraut beim Mailversand zusätzlich diesem Zertifikat:"), ...daten(r.zertifikat), aktionen(knopf("Nicht mehr vertrauen", () => setzen("")))] : []));
};
