import Foundation

/// Hilfsdienst TelriseStandard.xpc: Aus der Sandbox darf keine App die Standard-App für Links ändern (LaunchServices permErr),
/// deshalb macht das dieser Dienst ohne Sandbox. Er liegt in der App, nur sie erreicht ihn, und er kann nichts anderes.
@objc protocol StandardAppDienst {
    /// app = Pfad einer App, die alle Schemata öffnen kann; antwort: nil oder der Fehlertext, `standardNichtMoeglich`, wenn die App keinen der Links öffnen kann
    func setzen(app: String, schemata: [String], antwort: @escaping (String?) -> Void)
}

let standardNichtMoeglich = "nicht-moeglich"

/// Nur diese Links stellt Telrise um
let standardSchemata: Set<String> = ["tel", "sip", "sips", "callto", "xmpp"]
