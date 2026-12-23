import Foundation

/// Einrichtung per QR-Code bzw. Link aus telrise (Tab Softphone → Mobilgeräte → QR-Code, auch per Mail):
/// telrise://setup?url=<telrise>&key=<App-Schlüssel>&ext=<Rufnummer>&device=<Gerätename>.
/// Die App fragt vorher nach: ein fremder Link soll sie nicht unbemerkt auf einen anderen Server umstellen.
struct SetupLink {
    let url: String
    let key: String
    let ext: String
    let device: String
    /// Geheimnis dieses Geräts (fehlt bei älteren Servern)
    let geheim: String

    init?(_ u: URL) {
        guard u.scheme?.lowercased() == "telrise", u.host?.lowercased() == "setup",
              let items = URLComponents(url: u, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func v(_ name: String) -> String {
            (items.first { $0.name == name }?.value ?? "").trimmingCharacters(in: .whitespaces)
        }
        url = v("url"); key = v("key"); ext = v("ext"); device = v("device"); geheim = v("geheim")
        guard url.lowercased().hasPrefix("http"), !key.isEmpty, !ext.isEmpty, !device.isEmpty else { return nil }
    }

    /// Text für die Rückfrage
    var summary: String {
        L("Gerät \(device), Rufnummer \(ext)\nServer: \(url)\n\nDie bisherigen Einstellungen werden ersetzt.")
    }

    /// Übernehmen: Zugang zu telrise, Nummer und Gerätename; den Rest holt die App von telrise.
    /// Mobilgeräte melden sich immer über das Gateway (Kamailio) an.
    @MainActor
    func apply() {
        let s = PhoneSettings.shared
        s.telriseURL = url
        s.appToken = key
        s.extensionNumber = ext
        s.deviceLabel = device
        if !geheim.isEmpty { Geheimnis.setzen(geheim, fuer: .geraet) }
        s.gatewayHost = ""              // kommt mit dem Abruf vom neuen Server; der alte darf nicht zuerst gefragt werden
        ClientAPI.wegVergessen()
        Provisioning.anmelden()
    }
}
