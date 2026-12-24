import SwiftUI

/// Lokale Ablage. {Jahr} und {Monat} im Pfad werden ersetzt.
enum Ablage {
    static let vorgabe = "~/Documents/Rechnungen/{Jahr}"
    static func ordner(_ vorlage: String, _ tag: Date = Date()) -> URL {
        let j = String(Calendar(identifier: .gregorian).component(.year, from: tag))
        let m = String(format: "%02d", Calendar(identifier: .gregorian).component(.month, from: tag))
        let p = vorlage.replacingOccurrences(of: "{Monat}", with: m).replacingOccurrences(of: "{Month}", with: m).replacingOccurrences(of: "{Jahr}", with: j).replacingOccurrences(of: "{Year}", with: j).replacingOccurrences(of: "<Jahr>", with: j)
        return URL(fileURLWithPath: (p as NSString).expandingTildeInPath, isDirectory: true)
    }
    static func dateiname(_ titel: String) -> String {
        let t = titel.components(separatedBy: CharacterSet(charactersIn: "/:\\").union(.controlCharacters)).joined(separator: "-").trimmingCharacters(in: .whitespaces)
        return t.isEmpty || t.hasPrefix(".") ? "Scan" + t : t
    }
    /// Überschreibt nie: Gibt es den Namen schon, wird gezählt.
    static func schreiben(_ d: Data, titel: String, ordner: URL) throws -> URL {
        try FileManager.default.createDirectory(at: ordner, withIntermediateDirectories: true)
        let n = dateiname(titel)
        for i in 1...999 {
            let u = ordner.appendingPathComponent(i == 1 ? "\(n).pdf" : "\(n) \(i).pdf")
            do { try d.write(to: u, options: .withoutOverwriting); return u }
            catch let e as CocoaError where e.code == .fileWriteFileExists { continue }
        }
        throw CocoaError(.fileWriteFileExists)
    }
}
