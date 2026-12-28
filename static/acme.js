// Tab "Softphone": Let's-Encrypt-Zertifikat für das SIP-Gateway (Kamailio, TLS) per DNS-Challenge. Server: acme.py
// Wie im Nginx Proxy Manager: DNS-Anbieter wählen, Zugangsdaten als NAME=Wert-Zeilen. Helfer aus index.html.
(() => {
  let card = document.getElementById("acme-card");
  if (!card) {
    card = document.createElement("section");
    card.className = "card";
    card.id = "acme-card";
    document.querySelector("main").appendChild(card);
  }
  card.innerHTML = `<h2>Zertifikat für das SIP-Gateway (Let's Encrypt)</h2><div class="body" id="ac-body"><div class="empty">Lädt …</div></div>`;
  let A = null, timer = null;
  const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });
  const day = (t) => new Date(t * 1000).toLocaleDateString("de-DE");

  async function load() {
    A = await api("/api/acme");
    render();
    clearTimeout(timer);
    if (A.ok && A.state && A.state.running) timer = setTimeout(load, 3000);
  }

  function template(p) {
    const v = (A.providers[p] || {}).vars || [];
    return v.map(k => `${k}=`).join("\n");
  }

  function render() {
    const b = $("#ac-body");
    if (!A.ok) { b.innerHTML = `<div class="msg bad" style="display:block">${esc(A.error || "Fehler")}</div>`; return; }
    const s = A.settings, c = A.cert, st = A.state || {};
    const known = Object.keys(A.providers).includes(s.provider);
    const certTxt = c
      ? `${badge(c.days > 30 ? "ok" : c.days > 7 ? "warn" : "bad", `gültig bis ${day(c.until)} (${c.days} Tage)`)}
         <span class="mono">${esc(c.names.join(", "))}</span> <span class="muted">${esc(c.issuer)}</span>`
      : badge("neutral", A.http_moeglich ? "noch keins" : "noch keins von telrise – Kamailio nutzt das Zertifikat von Traefik");
    // HTTP-Prüfung nur in der Installation (eigener Traefik auf Port 80, TRAEFIK_IP gesetzt)
    const http = A.http_moeglich && s.methode === "http";
    const haken = st.haken ? `<div class="msg bad" style="display:block">Warnung: Das Zertifikat ist da, aber die Nachbearbeitung
      (Traefik, SIP-Gateway) meldete: ${esc(st.haken)}. Sie wird beim nächsten Start von telrise und alle 6 Stunden wiederholt.</div>` : "";
    const fehlt = c && (A.fehlt || []).length ? `<div class="msg warn" style="display:block">Das Zertifikat ist nicht vollständig, es fehlt: ${esc(A.fehlt.join(", "))}. Bitte unten „Speichern und Zertifikat ausstellen“ wählen.</div>` : "";
    const run = st.running ? badge("warn", `${esc(st.action)} läuft …`)
      : st.ok === true ? badge("ok", "zuletzt erfolgreich") : st.ok === false ? badge("bad", "zuletzt fehlgeschlagen") + (st.time ? ` <span class="muted">${esc(new Date(st.time * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }))}</span>` : "") : "";
    b.innerHTML = `
      <div>Zertifikat: ${certTxt}</div>
      ${fehlt}
      ${haken}
      <div class="hint">Kamailio nimmt es für TLS (Port 5061) unter dem Gateway-Namen und den SIP-Domains${A.http_moeglich ? ", Traefik für die Verwaltung über HTTPS (Port 443)" : ""}.
        <span id="ac-weg"></span> Kamailio übernimmt ein neues Zertifikat binnen 20 s, verlängert wird
        automatisch 30 Tage vor Ablauf.</div>
      <form id="f-ac">
        <div><label>Namen im Zertifikat (kommagetrennt, Platzhalter wie *.example.de erlaubt). Name des SIP-Gateways wird der, der auf diesen Server zeigt, SIP-Domain der Adressen immer dessen Domain (telefon.example.de: example.de).</label>
          <input name="domains" class="mono" value="${esc(s.domains.join(", "))}" placeholder="${esc(A.suggest.join(", "))}"></div>
        ${A.zweiter_da ? `<div><label>Name des Zweitservers</label>
          <input name="zweit" class="mono" value="${esc((s.zweit || []).join(", ") || A.zweiter_name)}">
          <div class="hint">Der Zweitserver stellt sich damit sein eigenes Zertifikat aus, mit denselben Zugangsdaten und derselben E-Mail-Adresse. Der Name muss auf ihn zeigen.</div></div>` : ""}
        ${A.http_moeglich ? `<div><label>Prüfung</label><select name="methode">
          <option value="http" ${http ? "selected" : ""}>HTTP (Port 80)</option>
          <option value="dns" ${http ? "" : "selected"}>DNS-Anbieter</option></select>
          <div class="hint">HTTP: Let's Encrypt ruft die Anlage über Port 80 ab; der Name muss auf diese Anlage zeigen und Port 80
            muss von außen ankommen. Keine Platzhalter-Namen, keine Zugangsdaten. DNS-Anbieter: kein offener Port nötig.</div></div>`
          : `<input type="hidden" name="methode" value="dns">`}
        <div id="ac-dns">
        <div class="row">
          <div><label>DNS-Anbieter</label><select name="provider">
            ${Object.entries(A.providers).map(([k, p]) => `<option value="${esc(k)}" ${k === s.provider ? "selected" : ""}>${esc(p.name)}</option>`).join("")}
            <option value="" ${known ? "" : "selected"}>anderer (Name aus der lego-Doku) …</option></select></div>
          <div id="ac-other" style="${known ? "display:none" : ""}"><label>lego-Name des Anbieters</label>
            <input name="other" class="mono" value="${known ? "" : esc(s.provider)}" placeholder="z. B. hostingde"></div>
        </div>
        <div><label>Zugangsdaten (NAME=Wert, eine Zeile je Variable; gespeicherte Werte erscheinen als ********)</label>
          <textarea name="env" class="mono" rows="4" spellcheck="false">${esc(s.env || template(s.provider))}</textarea>
          <div class="hint">Namen der Variablen: <a href="https://go-acme.github.io/lego/dns/" target="_blank" rel="noopener">lego – DNS-Anbieter</a>.
            Bei All-Inkl die KAS-Anmeldung (nicht das FTP-Konto); die KAS-API muss im Kundenmenü erlaubt sein.</div></div>
        <div class="row">
          <div><label>E-Mail-Adresse für das Konto bei Let's Encrypt</label><input name="email" type="email" value="${esc(s.email)}"></div>
          <div><label>DNS-Server für die Prüfung</label><input name="resolver" class="mono" value="${esc(s.resolver)}" placeholder="1.1.1.1:53">
            <div class="hint">Öffentlicher Server – der interne DNS kennt die Zone selbst und sähe den TXT-Eintrag nicht.</div></div>
          <div><label>Wartezeit nach dem DNS-Eintrag (Sekunden)</label>
            <input name="wait" type="number" min="0" max="900" value="${esc(s.wait)}">
            <div class="hint">Je Name. So lange hat der Eintrag Zeit, bei allen DNS-Servern anzukommen. Meldet Let's Encrypt
              „No TXT record found“ oder „Incorrect TXT record“, den Wert erhöhen. 0: lego prüft selbst.</div></div>
        </div>
        </div>
        <label class="check"><input type="checkbox" name="staging" ${s.staging ? "checked" : ""}> Testumgebung von Let's Encrypt (Zertifikat ist nicht vertrauenswürdig, zum Ausprobieren)</label>
        <label class="check"><input type="checkbox" name="auto" ${s.auto ? "checked" : ""}> automatisch verlängern</label>
        <div class="actions"><button class="primary" type="submit">Speichern</button>
          <button type="button" id="ac-issue" ${A.lego && !st.running ? "" : "disabled"}>Speichern und Zertifikat ausstellen</button> ${run}</div>
        <div class="msg" id="m-ac"></div>
        ${st.log ? `<details ${st.ok === false ? "open" : ""}><summary>Protokoll von lego</summary>
          <pre class="mono" style="white-space:pre-wrap;font-size:11.5px;max-height:260px;overflow:auto">${esc(st.log)}</pre></details>` : ""}
        ${A.lego ? "" : `<div class="msg bad" style="display:block">lego fehlt im Image von telrise.</div>`}
      </form>`;
    const f = $("#f-ac");
    if (A.vom_haupt === "zugang") {      // Zweitserver der Redundanz: nur den Namen eintragen
      f.querySelectorAll("input,select,textarea").forEach(x => { x.disabled = x !== f.domains; });
      f.insertAdjacentHTML("afterbegin", `<div class="hint">Zugangsdaten und E-Mail-Adresse kommen vom Hauptserver. Tragen Sie hier nur den Namen dieses Servers ein.</div>`);
    } else if (A.vom_haupt) {       // auch der Name steht am Hauptserver: nur ansehen und neu ausstellen
      f.querySelectorAll("input,select,textarea,button[type=submit]").forEach(x => { x.disabled = true; });
      f.insertAdjacentHTML("afterbegin", `<div class="hint">Das wird am Hauptserver eingestellt und gilt für beide Server.</div>`);
      $("#ac-issue").textContent = "Zertifikat ausstellen";
    }
    f.provider.onchange = () => {
      $("#ac-other").style.display = f.provider.value ? "none" : "";
      if (f.provider.value && !/=\S/.test(f.env.value)) f.env.value = template(f.provider.value);
    };
    const dnsFelder = () => {
      const h = f.methode.value === "http";
      $("#ac-dns").style.display = h || A.vom_haupt ? "none" : "";
      $("#ac-weg").textContent = h
        ? "Ausgestellt wird per HTTP-Challenge: Let's Encrypt ruft über Port 80 eine Datei unter /.well-known/acme-challenge/ ab, Traefik reicht sie an telrise weiter. Jeder Name muss auf diese Anlage zeigen."
        : "Ausgestellt wird per DNS-Challenge: telrise legt beim DNS-Anbieter kurz einen TXT-Eintrag _acme-challenge an – dafür sind keine Ports nötig. Alle Namen müssen beim selben Anbieter liegen.";
    };
    f.methode.onchange = dnsFelder;
    dnsFelder();
    const body = () => ({ methode: f.methode.value, domains: f.domains.value, provider: f.provider.value || f.other.value.trim().toLowerCase(),
      env: f.env.value, email: f.email.value.trim(), ...(f.zweit ? { zweit: f.zweit.value } : {}), resolver: f.resolver.value.trim(), wait: f.wait.value, staging: f.staging.checked, auto: f.auto.checked });
    f.onsubmit = async (e) => {
      e.preventDefault();
      const r = await post("/api/acme", body());
      showMsg($("#m-ac"), r.ok, r.ok ? "Gespeichert." + ((r.warnung ? " Achtung: " + r.warnung : "") + (r.hinweis ? " Hinweis: " + r.hinweis : "")) : r.error);
      if (r.ok) setTimeout(load, 800);
    };
    $("#ac-issue").onclick = async () => {
      let r = A.vom_haupt === "alles" ? { ok: true } : await post("/api/acme", body());
      const warn = (r.ok && r.warnung ? ` Achtung: ${r.warnung}` : "") + (r.ok && r.hinweis ? ` Hinweis: ${r.hinweis}` : "");
      if (r.ok) r = await post("/api/acme/issue", {});
      const dauer = f.methode.value === "http" ? "etwa eine Minute"
        : `etwa ${Math.ceil((+f.wait.value * f.domains.value.split(/[,;\s]+/).filter(Boolean).length + 60) / 60)} Minuten (der DNS-Eintrag muss sich verbreiten)`;
      showMsg($("#m-ac"), r.ok, r.ok ? `Läuft – dauert ${dauer}.${warn}` : r.error);
      if (r.ok) setTimeout(load, 1500);
    };
  }

  load();
})();
