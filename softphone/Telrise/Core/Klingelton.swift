import Foundation

/// Klingelton der eigenen Nummer, den der Benutzer in Telrise gewählt hat (Seite „Mein Telefon“). Die App lädt ihn, wenn
/// sich die Kennung ändert, nach Library/Sounds: Dort findet ihn auf dem iPhone auch CallKit, auf dem Mac spielt ihn
/// SIPManager. Ohne eigenen Ton (oder wenn das Laden scheitert) bleibt der bisherige.
@MainActor
enum Klingelton {
    private static let schluessel = "klingeltonKennung"
    private static var laedt = ""

    private static var ordner: URL {
        FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0].appendingPathComponent("Sounds", isDirectory: true)
    }

    private static func name(_ id: String) -> String { "telrise-\(id).wav" }

    /// Datei des gewählten Tons, nil: Ton der App
    static var datei: URL? {
        let id = UserDefaults.standard.string(forKey: schluessel) ?? ""
        guard !id.isEmpty else { return nil }
        let url = ordner.appendingPathComponent(name(id))
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    /// Nach jeder Übernahme der Einstellungen (/client/v1/info)
    static func abgleichen(_ info: ClientAPI.Info, ext: String) {
        let id = info.klingelton?.id ?? ""
        guard id.allSatisfy({ $0.isHexDigit }), id != laedt else { return }
        if id.isEmpty {
            guard UserDefaults.standard.string(forKey: schluessel)?.isEmpty == false else { return }
            setzen("")
            SIPManager.shared.log(L("Klingelton: wieder der Ton der App"))
        } else if UserDefaults.standard.string(forKey: schluessel) != id || datei == nil {
            laedt = id
            Task { @MainActor in
                defer { laedt = "" }
                do {
                    let daten = try await ClientAPI.klingelton(ext: ext)
                    try FileManager.default.createDirectory(at: ordner, withIntermediateDirectories: true)
                    let ziel = ordner.appendingPathComponent(name(id))
                    try daten.write(to: ziel, options: .atomic)
                    #if os(iOS)
                    // CallKit liest den Ton auch, solange das iPhone gesperrt ist
                    try? FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication], ofItemAtPath: ziel.path)
                    #endif
                    setzen(id)
                    SIPManager.shared.log(L("Klingelton: \(info.klingelton?.name ?? "") übernommen"))
                } catch {
                    SIPManager.shared.log(L("Klingelton nicht geladen: \(error.localizedDescription)"))
                }
            }
        }
    }

    private static func setzen(_ id: String) {
        UserDefaults.standard.set(id, forKey: schluessel)
        for f in (try? FileManager.default.contentsOfDirectory(atPath: ordner.path)) ?? [] where f.hasPrefix("telrise-") && f != name(id) {
            try? FileManager.default.removeItem(at: ordner.appendingPathComponent(f))
        }
        SIPManager.shared.klingeltonGeaendert()
    }
}
