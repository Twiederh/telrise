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
