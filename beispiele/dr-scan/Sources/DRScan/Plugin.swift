import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Ein Scanner, eingebaut oder aus einem Plugin.
struct Geraet: Identifiable, Hashable, Sendable {
    enum Art: Hashable, Sendable { case canon, escl(EsclScanner.Weg), programm(URL) }
    let id: String
    let name: String                         // in der Auswahl
    var titel: String { self == .canon ? "DR-C225W" : name }
    let art: Art
    var glas = false                         // nur Vorlagenglas: eine Seite je Scan
    var beidseitig = true
    var doppeleinzug = false
    var aufloesungen = [200, 300, 600]
    var dienste: [String] = []
    var merkmal = "ty", enthaelt = ""        // TXT-Eintrag und Text darin, an dem das Gerät erkannt wird
    var suchtSelbst = false                  // Programm mit eigenem Befehl „find“
    var speicher: String { self == .canon ? "adresse" : self == .epson ? "adresseEpson" : "adresse." + id }

    static let canon = Geraet(id: "canon", name: "Canon DR-C225W", art: .canon, doppeleinzug: true, dienste: ["_scanner._tcp"], merkmal: "mdl", enthaelt: "DR-C225")
    static let epson = Geraet(id: "epson", name: T("Epson (Vorlagenglas)", "Epson (flatbed)"), art: .escl(.init()), glas: true, beidseitig: false, dienste: ["_uscans._tcp"], enthaelt: "EPSON")

    static func == (a: Geraet, b: Geraet) -> Bool { a.id == b.id }
    func hash(into h: inout Hasher) { h.combine(id) }

    func passt(_ txt: [String: String]) -> Bool {
        (txt[merkmal] ?? "").replacingOccurrences(of: "\\", with: "").localizedCaseInsensitiveContains(enthaelt) || (enthaelt.isEmpty && !dienste.isEmpty)
    }
    func quelle(_ adresse: String) -> Scanquelle {
        switch art {
        case .canon: return Scanner(adresse: adresse)
        case .escl(let w): return EsclScanner(adresse: adresse, weg: w)
        case .programm(let u): return PluginScanner(programm: u, adresse: adresse)
        }
    }
}

/// Scanner-Plugin: Ordner „Name.drscanner“ mit plugin.json, siehe plugins/README.md.
struct Plugin: Identifiable, Sendable {
    let id: String, name: String, version: String, ordner: URL, geraet: Geraet
    var programm: URL? { if case .programm(let u) = geraet.art { return u }; return nil }

    struct Problem: LocalizedError { let errorDescription: String?; init(_ t: String) { errorDescription = t } }

    private struct Beschreibung: Decodable {
        struct Suche: Decodable { var service: String?; var txt: String?; var contains: String?; var command: Bool? }
        var format: Int, id: String, name: String, nameEn: String?, version: String?, type: String
        var program: String?, https: Bool?, port: Int?, path: String?
        var discovery: Suche?, feeder: Bool?, duplex: Bool?, doubleFeed: Bool?, resolutions: [Int]?
    }
    static let dienste = ["_scanner._tcp", "_uscan._tcp", "_uscans._tcp"]      // nur diese gibt macOS der App frei (Info.plist)

    static func lesen(_ o: URL) throws -> Plugin {
        guard let d = try? Data(contentsOf: o.appendingPathComponent("plugin.json")) else { throw Problem(T("Die Datei plugin.json fehlt.", "The file plugin.json is missing.")) }
        let b: Beschreibung
        do { b = try JSONDecoder().decode(Beschreibung.self, from: d) } catch { throw Problem(T("plugin.json ist nicht lesbar oder unvollständig.", "plugin.json cannot be read or is incomplete.")) }
        guard b.format == 1 else { throw Problem(T("Das Plugin braucht eine neuere Version von DR-Scan.", "The plugin needs a newer version of DR-Scan.")) }
        guard b.id.range(of: "^[a-z0-9][a-z0-9.-]{2,63}$", options: .regularExpression) != nil, !["canon", "epson"].contains(b.id), !b.name.trimmingCharacters(in: .whitespaces).isEmpty, b.name.count <= 60 else { throw Problem(T("„id“ oder „name“ in plugin.json ist ungültig.", "“id” or “name” in plugin.json is invalid.")) }
        if let s = b.discovery?.service, !dienste.contains(s) { throw Problem(T("Diese Art der Suche geht nicht: ", "This kind of discovery is not possible: ") + s) }
        let art: Geraet.Art
        switch b.type {
        case "escl":
            let p = b.path ?? "/eSCL"
            guard p.range(of: "^/[A-Za-z0-9_/.-]*$", options: .regularExpression) != nil, (1...65535).contains(b.port ?? 443) else { throw Problem(T("„path“ oder „port“ in plugin.json ist ungültig.", "“path” or “port” in plugin.json is invalid.")) }
            art = .escl(.init(https: b.https ?? (b.discovery?.service != "_uscan._tcp"), port: b.port, pfad: p, einzug: b.feeder ?? false))
        case "program":
            // Nur ein Dateiname im Plugin selbst, kein Pfad nach draußen und kein Verweis
            guard let n = b.program, !n.isEmpty, !n.contains("/"), n != "..", n != "." else { throw Problem(T("„program“ in plugin.json ist ungültig.", "“program” in plugin.json is invalid.")) }
            let u = o.appendingPathComponent(n)
            guard (try? u.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true, FileManager.default.isExecutableFile(atPath: u.path) else { throw Problem(T("Das Programm des Plugins fehlt oder ist nicht ausführbar: ", "The plugin's program is missing or not executable: ") + n) }
            art = .programm(u)
        default: throw Problem(T("Unbekannte Art von Plugin: ", "Unknown plugin type: ") + b.type)
        }
        let a = (b.resolutions ?? []).filter { (50...2400).contains($0) }.sorted(), name = T(b.name, b.nameEn ?? b.name)
        let g = Geraet(id: b.id, name: name, art: art, glas: !(b.feeder ?? false), beidseitig: (b.feeder ?? false) && (b.duplex ?? false), doppeleinzug: b.doubleFeed ?? false,
                       aufloesungen: a.isEmpty ? [200, 300, 600] : a, dienste: b.discovery?.service.map { [$0] } ?? [], merkmal: b.discovery?.txt ?? "ty", enthaelt: b.discovery?.contains ?? "",
                       suchtSelbst: b.type == "program" && b.discovery?.command == true)
        return Plugin(id: b.id, name: name, version: b.version ?? "", ordner: o, geraet: g)
    }

    /// Wer das Programm unterschrieben hat; nil = keine gültige Signatur von einem bei Apple angemeldeten Entwickler.
    static func unterschrift(_ u: URL) -> String? {
        var c: SecStaticCode?, r: SecRequirement?, i: CFDictionary?
        guard SecStaticCodeCreateWithPath(u as CFURL, [], &c) == errSecSuccess, let c, SecRequirementCreateWithString("anchor apple generic" as CFString, [], &r) == errSecSuccess,
              SecStaticCodeCheckValidity(c, SecCSFlags(rawValue: kSecCSCheckAllArchitectures), r) == errSecSuccess,
              SecCodeCopySigningInformation(c, SecCSFlags(rawValue: kSecCSSigningInformation), &i) == errSecSuccess,
              let z = (i as? [String: Any])?[kSecCodeInfoCertificates as String] as? [SecCertificate], let e = z.first else { return nil }
        return SecCertificateCopySubjectSummary(e) as String?
    }
}

@MainActor final class Plugins: ObservableObject {
    static let aktuell = Plugins()
    @Published private(set) var liste: [Plugin] = []
    @Published private(set) var kaputt: [String] = []
    var geraete: [Geraet] { [.canon, .epson] + liste.map(\.geraet) }
    nonisolated static let ordner = ProcessInfo.processInfo.environment["DRSCAN_PLUGINS"].map { URL(fileURLWithPath: $0) }
        ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("DR-Scan/Scanner")

    init() { laden() }
    func laden() {
        var l: [Plugin] = [], k: [String] = []
        for u in (try? FileManager.default.contentsOfDirectory(at: Self.ordner, includingPropertiesForKeys: nil)) ?? [] where u.pathExtension == "drscanner" {
            do { let p = try Plugin.lesen(u); if !l.contains(where: { $0.id == p.id }) { l.append(p) } } catch { k.append(u.lastPathComponent + ": " + error.localizedDescription) }
        }
        liste = l.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }; kaputt = k
    }

    /// Erst kopieren, dann austauschen: Scheitert etwas, bleibt die bisherige Fassung.
    func uebernehmen(_ quelle: URL) throws -> Plugin {
        let p = try Plugin.lesen(quelle), f = FileManager.default
        try f.createDirectory(at: Self.ordner, withIntermediateDirectories: true)
        let neu = Self.ordner.appendingPathComponent(".neu-" + UUID().uuidString), ziel = Self.ordner.appendingPathComponent(p.id + ".drscanner")
        defer { try? f.removeItem(at: neu) }
        try f.copyItem(at: quelle, to: neu)
        _ = try Plugin.lesen(neu)
        if f.fileExists(atPath: ziel.path) { _ = try f.replaceItemAt(ziel, withItemAt: neu) } else { try f.moveItem(at: neu, to: ziel) }
        laden()
        return try Plugin.lesen(ziel)
    }

    func waehlen() {
        let p = NSOpenPanel(); p.allowedContentTypes = [UTType(filenameExtension: "drscanner", conformingTo: .package) ?? .package, .folder]
        p.canChooseDirectories = true; p.canChooseFiles = true; p.prompt = T("Importieren", "Import"); p.message = T("Scanner-Plugin (.drscanner) auswählen", "Choose a scanner plugin (.drscanner)")
        if p.runModal() == .OK, let u = p.url { importieren(u) }
    }

    func importieren(_ u: URL) {
        NSApp.activate(ignoringOtherApps: true)
        let h = NSAlert()
        do {
            let p = try Plugin.lesen(u), alt = liste.first { $0.id == p.id }
            h.messageText = alt == nil ? T("Scanner-Plugin „\(p.name)“ importieren?", "Import scanner plugin “\(p.name)”?") : T("Scanner-Plugin „\(p.name)“ ersetzen?", "Replace scanner plugin “\(p.name)”?")
            var t = p.version.isEmpty ? "" : "Version \(p.version)" + (alt.map { T(" (bisher ", " (currently ") + $0.version + ")" } ?? "") + "\n\n"
            if let g = p.programm {
                h.alertStyle = .warning
                t += T("Das Plugin enthält ein Programm. Es läuft mit Deinen Rechten und kann auf Deine Dateien und das Netz zugreifen. Importiere es nur, wenn Du der Quelle vertraust.", "The plugin contains a program. It runs with your permissions and can access your files and the network. Only import it if you trust the source.") + "\n\n"
                t += Plugin.unterschrift(g).map { T("Unterschrieben von: ", "Signed by: ") + $0 } ?? T("Das Programm ist nicht unterschrieben, der Urheber ist unbekannt.", "The program is not signed, its author is unknown.")
            } else { t += T("Das Plugin enthält nur Einstellungen, kein Programm.", "The plugin contains settings only, no program.") }
            h.informativeText = t
            h.addButton(withTitle: T("Abbrechen", "Cancel")); h.addButton(withTitle: alt == nil ? T("Importieren", "Import") : T("Ersetzen", "Replace"))
            guard h.runModal() == .alertSecondButtonReturn else { return }
            let neu = try uebernehmen(u)
            Menueleiste.aktuell?.suche.waehlen(neu.geraet, neu: true)
            Menueleiste.aktuell?.fensterOeffnen()
        } catch {
            let f = NSAlert(); f.messageText = T("Das Plugin ließ sich nicht importieren.", "The plugin could not be imported."); f.informativeText = error.localizedDescription; f.runModal()
        }
    }

    func entfernen(_ p: Plugin) {
        if let s = Menueleiste.aktuell?.suche, s.geraet == p.geraet { guard !s.pause else { return }; s.waehlen(.canon) }
        do { try FileManager.default.trashItem(at: p.ordner, resultingItemURL: nil) } catch { NSLog("Plugin entfernen: %@", error.localizedDescription) }
        laden()
    }
}

/// Spricht mit dem Programm eines Plugins: ein Aufruf je Befehl, Antworten als JSON-Zeilen.
final class PluginScanner: Scanquelle, @unchecked Sendable {
    private let programm: URL, adresse: String
    init(programm: URL, adresse: String) { self.programm = programm; self.adresse = adresse }

    static func fehler(_ z: [String: Any]) -> ScanFehler? {
        guard let f = z["error"] as? String else { return nil }
        switch f {
        case "offline": return .nichtErreichbar
        case "no-paper": return .keinPapier
        case "jam": return .stau
        case "cover-open": return .deckel
        case "double-feed": return .doppeleinzug
        case "busy": return .belegt
        case "in-use": return .andererMac
        default: return .plugin(String((z["text"] as? String ?? f).prefix(300)))
        }
    }

    /// Führt das Programm aus und reicht jede Zeile weiter. `frist` = längste Pause zwischen zwei Zeilen.
    /// Beim Abbrechen bekommt es SIGTERM und 10 s zum Aufräumen.
    private func lauf(_ a: [String], eingabe: Data = Data(), frist: Double, zeile: ([String: Any]) async throws -> Void) async throws {
        let p = Process(), aus = Pipe(), ein = Pipe()
        p.executableURL = programm; p.arguments = a; p.standardOutput = aus; p.standardInput = ein; p.standardError = FileHandle.nullDevice
        p.currentDirectoryURL = programm.deletingLastPathComponent()
        var u = ProcessInfo.processInfo.environment.filter { ["PATH", "HOME", "TMPDIR", "USER", "LANG"].contains($0.key) }
        u["DRSCAN_LANGUAGE"] = T("de", "en"); p.environment = u
        let (strom, zu) = AsyncStream<Data>.makeStream()
        aus.fileHandleForReading.readabilityHandler = { h in let d = h.availableData; if d.isEmpty { h.readabilityHandler = nil; zu.finish() } else { zu.yield(d) } }
        // Auch enden, wenn ein Unterprogramm die Ausgabe offen hält
        p.terminationHandler = { _ in DispatchQueue.global().asyncAfter(deadline: .now() + 1) { zu.finish() } }
        do { try p.run() } catch { aus.fileHandleForReading.readabilityHandler = nil; throw ScanFehler.plugin(T("Das Programm des Plugins startet nicht: ", "The plugin's program does not start: ") + error.localizedDescription) }
        _ = fcntl(ein.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        try? ein.fileHandleForWriting.write(contentsOf: eingabe); try? ein.fileHandleForWriting.close()
        let uhr = Wecker(frist) { p.beenden() }
        defer { uhr.aus(); aus.fileHandleForReading.readabilityHandler = nil }
        try await withTaskCancellationHandler {
            var rest = Data(), fehler: Error?
            for await d in strom where fehler == nil {
                uhr.neu(); rest.append(d)
                if rest.count > 1 << 20 { fehler = ScanFehler.plugin(T("Das Plugin antwortet unverständlich.", "The plugin's response is not understood.")); p.beenden(); break }
                while fehler == nil, let i = rest.firstIndex(of: 10) {
                    let z = rest[rest.startIndex..<i]; rest = Data(rest[(i + 1)...])
                    guard let o = try? JSONSerialization.jsonObject(with: z) as? [String: Any] else { continue }
                    do { if let f = Self.fehler(o) { throw f }; try await zeile(o) } catch { fehler = error; p.beenden() }
                }
            }
            while p.isRunning { try? await Task.detached { try await Task.sleep(for: .milliseconds(50)) }.value }
            if Task.isCancelled { throw ScanFehler.abgebrochen }
            if let f = fehler { throw f }
            if uhr.abgelaufen { throw ScanFehler.nichtErreichbar }
            if p.terminationStatus != 0 { throw ScanFehler.plugin(T("Das Programm des Plugins endete mit Fehler \(p.terminationStatus).", "The plugin's program ended with error \(p.terminationStatus).")) }
        } onCancel: { p.beenden() }
    }

    func modell(frist: Double, versuche: Int) async throws -> String {
        var m: String?
        try await lauf(["info", adresse], frist: max(10, frist)) { if let x = $0["model"] as? String { m = String(x.prefix(60)) } }
        guard let m else { throw ScanFehler.nichtErreichbar }
        return m
    }
    func papierLiegt(versuche: Int) async throws -> Bool {
        var da = true
        try await lauf(["status", adresse], frist: 10) { da = $0["paper"] as? Bool ?? true }
        return da
    }
    func freigeben(versuche: Int) async {}

    func finden() async -> String? {
        var a: String?
        try? await lauf(["find"], frist: 15) { if a == nil { a = $0["address"] as? String } }
        return a
    }

    func scannen(_ s: ScanAuftrag, seite: @escaping (Rohseite) async -> Void) async throws {
        let ordner = FileManager.default.temporaryDirectory.appendingPathComponent("DR-Scan-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: ordner, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: ordner) }
        let j: [String: Any] = ["color": s.farbe == .farbe ? "color" : "gray", "dpi": s.dpi, "duplex": s.beidseitig, "doubleFeed": s.doppeleinzug, "width": s.breite, "height": Double(s.laenge) / 1200, "folder": ordner.path]
        var n = 0
        try await lauf(["scan", adresse], eingabe: JSONSerialization.data(withJSONObject: j) + Data("\n".utf8), frist: 180) { z in
            guard let name = z["page"] as? String else { return }
            let u = ordner.appendingPathComponent((name as NSString).lastPathComponent)     // nur Dateien aus dem Auftragsordner
            guard let d = try? Data(contentsOf: u), !d.isEmpty else { throw ScanFehler.plugin(T("Das Plugin nennt eine Seite, die es nicht gibt.", "The plugin names a page that does not exist.")) }
            n += 1; await seite(Rohseite(jpeg: d, rueckseite: z["back"] as? Bool ?? false)); try? FileManager.default.removeItem(at: u)
        }
        if n == 0 { throw ScanFehler.keinPapier }
    }
}

private extension Process {
    func beenden() {
        guard isRunning else { return }
        terminate(); let p = processIdentifier
        DispatchQueue.global().asyncAfter(deadline: .now() + 10) { [self] in if isRunning { kill(p, SIGKILL) } }
    }
}

private final class Wecker: @unchecked Sendable {
    private let t = DispatchSource.makeTimerSource(), frist: Double, s = NSLock()
    private var um = false
    var abgelaufen: Bool { s.withLock { um } }
    init(_ f: Double, _ tun: @escaping () -> Void) {
        frist = f; t.setEventHandler { [weak self] in self?.s.withLock { self?.um = true }; tun() }
        t.schedule(deadline: .now() + f); t.resume()
    }
    func neu() { t.schedule(deadline: .now() + frist) }
    func aus() { t.cancel() }
}

struct PluginEinstellungen: View {
    @ObservedObject private var p = Plugins.aktuell
    @State private var weg: Plugin?
    var body: some View {
        Section {
            ForEach(p.liste) { x in
                LabeledContent { Button(T("Entfernen", "Remove")) { weg = x } } label: {
                    Text(x.name); Text([x.version.isEmpty ? "" : "Version " + x.version, x.programm == nil ? T("nur Einstellungen", "settings only") : T("mit eigenem Programm", "with its own program")].filter { !$0.isEmpty }.joined(separator: ", "))
                }
            }
            ForEach(p.kaputt, id: \.self) { Text($0).font(.caption).foregroundStyle(.red) }
            Button { p.waehlen() } label: { Label(T("Plugin importieren …", "Import plugin …"), systemImage: "plus") }
        } header: { Text(T("Weitere Scanner", "More scanners")) }
        .confirmationDialog(T("„\(weg?.name ?? "")“ entfernen? Das Plugin kommt in den Papierkorb.", "Remove “\(weg?.name ?? "")”? The plugin is moved to the Trash."), isPresented: Binding(get: { weg != nil }, set: { if !$0 { weg = nil } })) {
            Button(T("Entfernen", "Remove"), role: .destructive) { if let x = weg { p.entfernen(x) }; weg = nil }
        }
    }
}
