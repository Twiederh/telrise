// Karte „Anmeldung und Zugriff“ im Tab Einstellungen (Server: zugriff.py, nur mit Anmeldung per eigenem Passwort;
// sonst gibt es die API nicht und die Karte bleibt weg): zweiter Faktor (TOTP) und „Verwaltung von außen“.
(() => {
  const karte = $("#zugriff-card");
  let Z = null, neu = null, meldung = null, frage = null;   // frage: Aktion, die erst nach dem Passwort läuft
  const FRAGEN = {
    entfernen: { knopf: "Entfernen", hinweis: "Die Verwaltung von außen wird dabei ausgeschaltet." },
    neu: { knopf: "Neu einrichten", hinweis: "Der bisherige Faktor gilt bis zum Bestätigen des neuen; Anmeldungen von außen enden dann." },
    extern: { knopf: "Einschalten", hinweis: "Danach kann man sich aus dem Internet mit Passwort und Code anmelden." },
  };

  function render() {
    if (!Z) return;
    karte.hidden = false;
    const einrichten = neu ? `<div class="body">
        <p>Den QR-Code mit einer Authenticator-App scannen (oder das Geheimnis von Hand eingeben) und den angezeigten Code bestätigen.</p>
        ${neu.qr ? `<div style="max-width:220px">${neu.qr}</div>` : ""}
        <p>Geheimnis: <span class="mono">${esc(neu.geheimnis)}</span></p>
        <div class="geraet"><input id="zugriff-code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="Code" style="width:8em">
          <button type="button" class="primary" data-z="bestaetigen">Bestätigen</button>
          <button type="button" data-z="abbrechen">Abbrechen</button></div></div>` : "";
    karte.innerHTML = `<h2>Anmeldung und Zugriff</h2><div class="body">
      <p>Zweiter Faktor (Authenticator-App): ${Z.totp ? badge("ok", "eingerichtet") : badge("bad", "nicht eingerichtet")}</p>
      <div class="geraet">
        ${Z.totp ? `<button type="button" data-z="entfernen">Zweiten Faktor entfernen</button>` : ""}
        <button type="button" data-z="start">${Z.totp ? "Neu einrichten" : "Einrichten"}</button></div>
      ${frage ? `<div class="geraet"><input id="zugriff-pw" type="password" autocomplete="current-password" placeholder="Passwort">
        <button type="button" class="primary" data-z="frage-ok">${esc(FRAGEN[frage].knopf)}</button>
        <button type="button" data-z="abbrechen">Abbrechen</button></div>
        <div class="hint">${esc(FRAGEN[frage].hinweis)}</div>` : ""}
      </div>${einrichten}
      <div class="body">
      <label class="check"><input type="checkbox" id="zugriff-extern" ${Z.extern ? "checked" : ""} ${(Z.totp && Z.zertifikat) || Z.extern ? "" : "disabled"}>
        Verwaltung von außen (Anmeldung aus dem Internet mit Passwort und Code, nur über HTTPS)</label>
      ${Z.totp ? "" : `<div class="hint">Erst den zweiten Faktor einrichten.</div>`}
      ${Z.zertifikat ? "" : `<div class="hint">Erst ein Zertifikat ausstellen (Karte Zertifikat).</div>`}
      <p>Verwaltungsnetze (ohne Code, auch wenn „von außen“ aus ist): <span class="mono">${esc((Z.verwaltung_netze || []).join(", "))}</span></p>
      ${Z.netze_fehler ? `<div class="msg bad">${esc(Z.netze_fehler)}</div>` : ""}
      ${window.UMGEBUNG ? '<div data-umgebung="VERWALTUNG_NETZE"></div>' : ""}
      <div class="hint">Die App-Schnittstelle (/client/v1/) ist immer von überall erreichbar.</div>
      ${meldung ? `<div class="msg ${meldung.ok ? "ok" : "bad"}">${esc(meldung.text)}</div>` : ""}</div>`;
    if (window.UMGEBUNG) window.UMGEBUNG.einbauen(karte);
  }

  async function laden() {
    const j = await api("/api/zugriff");
    if (!j.ok) { if (Z) { meldung = { ok: false, text: j.error || "Fehler" }; render(); } return; }
    Z = j; render();
  }

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-z]");
    if (!b) return;
    const was = b.dataset.z;
    meldung = null;
    if (was === "start" && Z.totp) {
      frage = "neu"; neu = null; render(); $("#zugriff-pw").focus();
    } else if (was === "start") {
      await starten({});
    } else if (was === "abbrechen") {
      neu = null; frage = null; render();
    } else if (was === "bestaetigen") {
      const code = $("#zugriff-code").value.trim();
      const j = await api("/api/zugriff/totp/bestaetigen", { method: "POST", body: JSON.stringify({ code }) });
      if (j.ok) { neu = null; meldung = { ok: true, text: "Zweiter Faktor eingerichtet." }; await laden(); }
      else { meldung = { ok: false, text: j.error || "Fehler" }; render(); }
    } else if (was === "entfernen") {
      frage = "entfernen"; neu = null; render(); $("#zugriff-pw").focus();
    } else if (was === "frage-ok") {
      const passwort = $("#zugriff-pw").value;
      if (frage === "neu") { if (await starten({ passwort })) frage = null; render(); return; }
      const j = frage === "entfernen"
        ? await api("/api/zugriff/totp", { method: "DELETE", body: JSON.stringify({ passwort }) })
        : await api("/api/zugriff", { method: "PUT", body: JSON.stringify({ extern: true, passwort }) });
      const text = frage === "entfernen" ? "Zweiter Faktor entfernt, Verwaltung von außen aus." : "Verwaltung von außen ist an.";
      if (j.ok) frage = null;
      meldung = j.ok ? { ok: true, text } : { ok: false, text: j.error || "Fehler" };
      await laden(); render();
    }
  });

  async function starten(body) {
    const j = await api("/api/zugriff/totp/start", { method: "POST", body: JSON.stringify(body) });
    if (j.ok) neu = j; else meldung = { ok: false, text: j.error || "Fehler" };
    render();
    if (neu) $("#zugriff-code").focus();
    return j.ok;
  }

  karte.addEventListener("change", async (e) => {
    if (e.target.id !== "zugriff-extern") return;
    meldung = null;
    if (e.target.checked) {          // Einschalten erst nach dem Passwort (Knopf in der Frage)
      frage = "extern"; neu = null; render(); $("#zugriff-pw").focus(); return;
    }
    const j = await api("/api/zugriff", { method: "PUT", body: JSON.stringify({ extern: false }) });
    meldung = j.ok ? { ok: true, text: "Verwaltung von außen ist aus." } : { ok: false, text: j.error || "Fehler" };
    await laden(); render();
  });

  laden();
})();
