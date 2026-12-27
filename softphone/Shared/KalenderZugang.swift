#if os(macOS)
import Foundation

/// Zugang zu telrise für die Kalender-Erweiterung (TelriseMacJitsi). Sie läuft in einer eigenen Sandbox und liest ihn aus dem
/// gemeinsamen Ordner <Team-ID>.telrise; die App legt ihn bei jedem Speichern der Einstellungen dort ab (nur für diesen Benutzer lesbar).
struct KalenderZugang: Codable, Equatable {
    var url: String
    var schluessel: String
    var geraet: String
    var geheim: String
    /// Telrise auf dem Zweitserver, nur solange die App dort angemeldet ist (private Adresse, in einem fremden Netz nicht fragen)
    var zweit: String?

    private static var datei: URL? {
        let team = Bundle.main.object(forInfoDictionaryKey: "TelriseTeamId") as? String ?? ""
        return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: team + ".telrise")?
            .appendingPathComponent("kalender.json")
    }

    static func lesen() -> KalenderZugang? {
        guard let datei, let d = try? Data(contentsOf: datei) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: d)
    }

    func ablegen() {
        guard let datei = Self.datei, Self.lesen() != self, let d = try? JSONEncoder().encode(self) else { return }
        try? d.write(to: datei, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: datei.path)
    }
}
#endif
