// Telefontyp "CME Softphone" (Telrise Softphone, Ordner softphone/) im Formular
// "Telefon anlegen". CME nimmt im CME-Modus nur MAC-Adressen oder - fuer Softclients - einen Geraetenamen an;
// das Softphone meldet sich deshalb wie Jabber mit Geraetenamen (CSF...) an.
// Haengt sich in index.html ein (TYPE_LABEL, updateTypeHint, META).
(() => {
  const f = document.getElementById("f-phone");
  if (!f || document.getElementById("softphone-hint")) return;
  const SOFT = "Telrise-Softphone";
  TYPE_LABEL[SOFT] = "Telrise Softphone (eigenes Softphone)";
  const opt = [...document.querySelectorAll("#sel-type option")].find(o => o.value === SOFT);
  if (opt) opt.textContent = TYPE_LABEL[SOFT];

  const hint = document.createElement("div");
  hint.className = "hint";
  hint.id = "softphone-hint";
  hint.hidden = true;
  hint.innerHTML = `<b>Telrise Softphone</b> (eigenes Softphone für iPhone, iPad und Mac) meldet sich wie Jabber mit einem
    <b>Gerätenamen</b> an – CME nimmt im CME-Modus nur MAC-Adressen oder Gerätenamen an. Der Name ist <span class="mono">CSF</span> + Nebenstelle
    (z. B. <span class="mono">CSF21</span>) – genau so schickt ihn die App bei der Anmeldung mit. Am Router wird der Pool als <span class="mono">type Jabber-CSF-Client</span> mit
    <span class="mono">id device-id-name</span> angelegt. In der App nur <b>Nebenstelle</b> (Rufnummer der ersten
    Leitung), <b>telrise-Adresse</b> und <b>App-Schlüssel</b> eintragen – alles Weitere holt sie sich aus dem Tab <b>Softphone</b>.<br><b>Mehrere Geräte mit derselben Nummer</b> (iPhone, iPad, Mac): ein einziger Telrise-Softphone-Pool je Rufnummer genügt –
    alle Apps melden sich mit demselben Gerätenamen an, das Gateway lässt sie gemeinsam klingeln. Zusammen mit einem
    Tischtelefon die Rufnummer als <b>Shared Line</b> anlegen.`;
  document.getElementById("jabber-hint").after(hint);
  const devInput = f.device_id;
  const devLabel = document.querySelector("#wrap-device label");
  const jabberLabel = devLabel ? devLabel.textContent : "";

  function softHint() {
    const soft = f.type.value === SOFT;
    hint.hidden = !soft;
    if (!soft) {
      if (devLabel) devLabel.textContent = jabberLabel;
      devInput.placeholder = "CSFMAX";
      return;
    }
    document.getElementById("wrap-mac").hidden = true;
    document.getElementById("wrap-device").hidden = false;
    f.mac.required = false;
    devInput.required = true;
    devInput.placeholder = "CSF21";
    if (devLabel) devLabel.textContent = "Gerätename (wie in der App) *";
    if (!devInput.value) {
      // Vorschlag aus der ersten gewaehlten Rufnummer
      const first = f.querySelector("select[name=dn], [name^=dn]");
      const num = first && first.selectedOptions && first.selectedOptions[0] ? first.selectedOptions[0].textContent.match(/\+?\d+/) : null;
      devInput.value = (META.softphone_prefix || "CSF") + (num ? num[0].replace("+", "") : "");
    }
    document.getElementById("mobility-row").hidden = true;
    f.mobility_key.checked = false;
  }
  const origHint = updateTypeHint;
  updateTypeHint = function () { origHint(); softHint(); };
  f.type.addEventListener("change", softHint);
})();
