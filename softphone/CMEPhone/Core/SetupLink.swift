import Foundation

/// Einrichtung per QR-Code bzw. Link aus cme-web (Tab Softphone → Mobilgeräte → QR-Code, auch per Mail):
/// cmephone://setup?url=<cme-web>&key=<App-Schlüssel>&ext=<Rufnummer>&device=<Gerätename>.
/// Die App fragt vorher nach: ein fremder Link soll sie nicht unbemerkt auf einen anderen Server umstellen.
struct SetupLink {
    let url: String
    let key: String
    let ext: String
    let device: String

    init?(_ u: URL) {
        guard u.scheme?.lowercased() == "cmephone", u.host?.lowercased() == "setup",
              let items = URLComponents(url: u, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func v(_ name: String) -> String {
            (items.first { $0.name == name }?.value ?? "").trimmingCharacters(in: .whitespaces)
        }
        url = v("url"); key = v("key"); ext = v("ext"); device = v("device")
        guard url.lowercased().hasPrefix("http"), !key.isEmpty, !ext.isEmpty, !device.isEmpty else { return nil }
    }

    /// Text für die Rückfrage
    var summary: String {
        "Gerät \(device), Rufnummer \(ext)\ncme-web: \(url)\n\nDie bisherigen Einstellungen werden ersetzt."
    }

    /// Übernehmen: Zugang zu cme-web, Nummer und Gerätename; den Rest holt die App von cme-web.
    /// Mobilgeräte melden sich immer über das Gateway (Kamailio) an.
    @MainActor
    func apply() {
        let s = PhoneSettings.shared
        s.cmeWebURL = url
        s.appToken = key
        s.extensionNumber = ext
        s.deviceLabel = device
        s.useGateway = true
        s.gatewayHost = ""              // kommt mit dem Abruf vom neuen Server; der alte darf nicht zuerst gefragt werden
        ClientAPI.wegVergessen()
        Provisioning.anmelden()
    }
}
