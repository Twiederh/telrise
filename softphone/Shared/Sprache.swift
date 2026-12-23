import Foundation

/// Sprache der Apps: Die Texte im Quelltext sind deutsch, das Englische steht in Localizable.xcstrings (Schlüssel = deutscher Text).
/// SwiftUI übersetzt feste Texte (Text("…"), Button("…"), .help("…")) von selbst. Alles, was als String unterwegs ist, braucht L("…").
/// Nie um Schlüssel, Werte der Schnittstelle, oder Dateinamen. Protokollzeilen ebenso: log(L("…")); Zahlen als String(port), sonst steht 5.061 da.
func L(_ text: String.LocalizationValue) -> String { String(localized: text) }

enum Sprache: String, CaseIterable, Identifiable {
    /// wie das Gerät
    case system = ""
    case deutsch = "de", englisch = "en"

    static let schluessel = "sprache"
    var id: String { rawValue }
    var title: String {
        switch self {
        case .system: return L("Wie das System")
        case .deutsch: return "Deutsch"
        case .englisch: return "English"
        }
    }

    static var gewaehlt: Sprache { Sprache(rawValue: UserDefaults.standard.string(forKey: schluessel) ?? "") ?? .system }

    /// Wirkt beim nächsten Start der App: iOS und macOS lesen AppleLanguages nur dann. Ohne Wahl gilt wieder die Sprache des Geräts;
    /// eine in den Systemeinstellungen für diese App gewählte Sprache bleibt unberührt, solange hier nie etwas gewählt war.
    static func anwenden() {
        let d = UserDefaults.standard, wahl = gewaehlt.rawValue, gemerkt = d.string(forKey: "spracheAngewendet") ?? ""
        guard wahl != gemerkt else { return }
        if wahl.isEmpty { d.removeObject(forKey: "AppleLanguages") } else { d.set([wahl], forKey: "AppleLanguages") }
        d.set(wahl, forKey: "spracheAngewendet")
    }

    /// Sprache, in der diese App gerade läuft (für Mitteilungen des Servers)
    static var aktiv: String { String((Bundle.main.preferredLocalizations.first ?? "de").prefix(2)) }

    /// Meldung des Servers (deutsch) in der Sprache der App, unbekannte bleiben, wie sie sind
    static func meldung(_ text: String) -> String { Bundle.main.localizedString(forKey: text, value: text, table: nil) }
}
