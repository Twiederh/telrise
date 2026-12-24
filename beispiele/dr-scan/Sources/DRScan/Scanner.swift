import Foundation
import CryptoKit

enum ScanFehler: LocalizedError, Equatable {
    case nichtErreichbar, keinPapier, stau, deckel, doppeleinzug, belegt, andererMac, abgebrochen
    case verbindungWeg(Int), nichtEingezogen(Int)
    case geraet(Int, Int)
    case plugin(String)

    var errorDescription: String? {
        switch self {
        case .nichtErreichbar: return T("Der Scanner ist nicht erreichbar. Ist er eingeschaltet und im selben WLAN?", "The scanner cannot be reached. Is it switched on and on the same Wi-Fi?")
        case .keinPapier: return T("Kein Papier im Einzug.", "No paper in the feeder.")
        case .stau: return T("Papierstau. Bitte den Deckel öffnen und das Blatt entfernen.", "Paper jam. Please open the cover and remove the sheet.")
        case .deckel: return T("Der Deckel ist offen.", "The cover is open.")
        case .doppeleinzug: return T("Zwei Blätter auf einmal eingezogen. Bitte das letzte Blatt noch einmal einlegen.", "Two sheets were fed at once. Please reinsert the last sheet.")
        case .belegt: return T("Der Scanner ist gerade beschäftigt.", "The scanner is busy.")
        case .andererMac: return T("Der Scanner wird gerade von einem anderen Mac benutzt.", "The scanner is being used by another Mac.")
        case .abgebrochen: return T("Abgebrochen.", "Cancelled.")
        case .verbindungWeg(let n): return T("Die Verbindung brach während des Scans ab. \(n) Seiten sind angekommen, bitte ab dem nächsten Blatt neu scannen.", "The connection dropped during the scan. \(n) pages arrived; please rescan from the next sheet.")
        case .nichtEingezogen(let n): return T("Der Scanner zieht das nächste Blatt nicht ein. \(n) Seiten sind angekommen.", "The scanner does not feed the next sheet. \(n) pages arrived.")
        case .plugin(let t): return t
        case .geraet(let k, let a): return T("Der Scanner meldet einen Fehler", "The scanner reports an error") + String(format: " (%X/%04X).", k, a)
        }
    }
}

struct ScanAuftrag: Equatable {
    enum Farbe: String, CaseIterable, Identifiable { case farbe, grau, sw; var id: Self { self } }
    var farbe = Farbe.farbe
    var dpi = 300
    var beidseitig = true
    var doppeleinzug = true
    var qualitaet = 85
    /// Länge des Scanbereichs in 1/1200 Zoll (höchstens 14,1 Zoll).
    var laenge = 14040
    /// Breite in Zoll, nur für das Vorlagenglas (der Canon liest immer die volle Breite).
    var breite = 8.27
}

struct Rohseite { let jpeg: Data; let rueckseite: Bool }

/// Treiber für den DR-C225W: SCSI-Befehle in HTTP-Anfragen an /cgi-bin/cgiscsi.
/// Über WLAN liefert der Scanner je Seite ein fertiges JPEG.
final class Scanner: @unchecked Sendable {
    /// Unterscheidet die Macs am Scanner, fest je Gerät (aus der Hardware-UUID, nicht zurückrechenbar).
    static let kennung: String = {
        if let k = ProcessInfo.processInfo.environment["DRSCAN_KENNUNG"], k.count == 12 { return k }
        var id = uuid_t(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0), w = timespec(tv_sec: 2, tv_nsec: 0)
        let da = withUnsafeMutablePointer(to: &id) { $0.withMemoryRebound(to: UInt8.self, capacity: 16) { gethostuuid($0, &w) == 0 } }
        let text = "dr-scan " + (da ? UUID(uuid: id).uuidString : ProcessInfo.processInfo.hostName)
        return "02" + SHA256.hash(data: Data(text.utf8)).prefix(5).map { String(format: "%02x", $0) }.joined()
    }()
    let adresse: String
    private let sitzung: URLSession

    init(adresse: String) {
        self.adresse = adresse
        let k = URLSessionConfiguration.ephemeral
        k.httpMaximumConnectionsPerHost = 1
        k.waitsForConnectivity = false
        k.connectionProxyDictionary = [:]
        sitzung = URLSession(configuration: k)
    }

    struct Antwort {
        let daten: Data; let sense: [UInt8]; let status: UInt8
        var gut: Bool { status == 0 }
        var schluessel: Int { gut ? 0 : Int(sense[2] & 15) }
        var asc: Int { gut ? 0 : Int(sense[12]) << 8 | Int(sense[13]) }
        /// „Kürzer als angefordert“ = letzter Block einer Seite.
        var seitenende: Bool { !gut && sense[2] & 0x20 != 0 }
        var rest: Int { gut || sense[0] & 0x80 == 0 ? 0 : sense[3...6].reduce(0) { $0 << 8 | Int($1) } }
        var fehler: ScanFehler? {
            if gut || (schluessel == 0) { return nil }
            switch asc {
            case 0x3a00: return .keinPapier
            case 0x8000 where schluessel == 2: return .andererMac
            case 0x8000 where schluessel == 3: return .stau
            case 0x8001 where schluessel == 3: return .deckel
            case 0x8101 where schluessel == 3: return .doppeleinzug
            default: return schluessel == 2 ? .belegt : .geraet(schluessel, asc)
            }
        }
    }

    /// `wiederholen` nur für Befehle, die doppelt nichts anrichten.
    private func befehl(_ cdb: [UInt8], senden: [UInt8]? = nil, lesen: Int = 0, frist: Double = 8, wiederholen: Int = 3) async throws -> Antwort {
        func hex(_ b: [UInt8]) -> String { b.map { String(format: "%02x", $0) }.joined() }
        var c = cdb; while c.count < 12 { c.append(0) }
        var text = "c=" + hex(c)
        if let s = senden { text += "&o&d=\(hex(s))&dl=\(s.count)" } else { text += "&i&dl=\(lesen)" }
        text += "&a=" + Self.kennung
        guard let url = URL(string: "http://\(adresse)/cgi-bin/cgiscsi") else { throw ScanFehler.nichtErreichbar }
        var a = URLRequest(url: url, timeoutInterval: frist)
        a.httpMethod = "POST"
        a.httpBody = Data(text.utf8)
        a.setValue("*/*", forHTTPHeaderField: "Accept")
        a.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-type")
        for versuch in 1...max(1, wiederholen) {
            do {
                let (d, r) = try await sitzung.data(for: a)
                guard (r as? HTTPURLResponse)?.statusCode == 200, d.count >= 18 else { throw ScanFehler.nichtErreichbar }
                let n = d.count - 18
                return Antwort(daten: Data(d.prefix(n)), sense: Array(d[(d.startIndex + n)..<(d.startIndex + n + 14)]), status: d.last!)
            } catch {
                if Task.isCancelled { throw ScanFehler.abgebrochen }
                NSLog("Befehl %02x, Versuch %d: %@", cdb[0], versuch, error.localizedDescription)
                if versuch >= wiederholen { throw ScanFehler.nichtErreichbar }
                try? await Task.sleep(for: .milliseconds(300 * versuch))
            }
        }
        throw ScanFehler.nichtErreichbar
    }

    /// Modell und Firmware.
    func modell(frist: Double = 5, versuche: Int = 3) async throws -> String {
        let a = try await befehl([0x12, 0, 0, 0, 0x30], lesen: 0x30, frist: frist, wiederholen: versuche)
        if a.fehler == .andererMac { throw ScanFehler.andererMac }
        guard a.daten.count >= 36 else { throw ScanFehler.nichtErreichbar }
        let t = String(decoding: a.daten.dropFirst(8).prefix(24), as: UTF8.self)
        return t.split(separator: " ").joined(separator: " ")
    }

    func papierLiegt(versuche: Int = 3) async throws -> Bool {
        let a = try await befehl([0x28, 0, 0x8b, 0, 0, 0, 0, 0, 1], lesen: 1, frist: 5, wiederholen: versuche)
        if a.fehler == .andererMac { throw ScanFehler.andererMac }
        return a.gut && a.daten.first == 1
    }

    /// Solange reserviert ist, weist der Scanner alle anderen Macs ab. Er hebt das nie von selbst auf.
    private func reservieren() async throws { try pruefe(await befehl([0x16])) }
    func freigeben(versuche: Int = 5) async { _ = try? await befehl([0x17], frist: 4, wiederholen: versuche) }

    private func bereit() async throws {
        var letzter: ScanFehler?
        for _ in 0..<5 {
            let a = try await befehl([0])
            if a.gut { return }
            let s = try await befehl([3, 0, 0, 0, 14], lesen: 14)
            let k = s.daten.count == 14 ? Antwort(daten: Data(), sense: Array(s.daten), status: 2) : a
            letzter = k.fehler
            if letzter == .stau || letzter == .deckel { throw letzter! }
            try await Task.sleep(for: .milliseconds(300))
        }
        if let l = letzter, l != .keinPapier { throw l }
    }

    private func pruefe(_ a: Antwort) throws { if let f = a.fehler { throw f } }

    private func fenster(_ nr: UInt8, _ s: ScanAuftrag) -> [UInt8] {
        var d = [UInt8](repeating: 0, count: 44)
        func be(_ o: Int, _ v: Int, _ n: Int) { for i in 0..<n { d[o + i] = UInt8(truncatingIfNeeded: v >> (8 * (n - 1 - i))) } }
        d[0] = nr
        be(2, s.dpi, 2); be(4, s.dpi, 2)
        be(14, 10208, 4); be(18, min(s.laenge, 16920), 4)
        d[25] = s.farbe == .farbe ? 5 : 2
        d[26] = 8
        d[29] = 0x10
        d[33] = UInt8(clamping: s.qualitaet)          // JPEG-Qualität; Byte 32 muss 0 bleiben
        return [0, 0, 0, 0, 0, 0, 0, 0x2c] + d
    }

    private func modus(_ felder: [Int: UInt8]) async throws {
        var p = [UInt8](repeating: 0, count: 20)
        for (k, v) in felder { p[k] = v }
        p[5] = 0x0e
        try pruefe(await befehl([0xd6, 0x10, 0, 0, 0x14], senden: p))
    }

    private func auswerfen() async { _ = try? await befehl([0x31, 0], frist: 15, wiederholen: 2) }

    /// Scannt, bis der Einzug leer ist.
    /// Manchmal meldet der Scanner beim ersten Blatt „kein Papier“, obwohl sein Sensor Papier sieht: dann neu ansetzen.
    func scannen(_ s: ScanAuftrag, seite: @escaping (Rohseite) async -> Void) async throws {
        do {
            try await reservieren()
            try await einziehen(s, seite: seite)
        } catch {
            // Auch nach Abbruch freigeben, deshalb außerhalb dieser Aufgabe
            if (error as? ScanFehler) != .andererMac { await Task.detached { await self.freigeben() }.value }
            throw error
        }
        await Task.detached { await self.freigeben() }.value
    }

    private func einziehen(_ s: ScanAuftrag, seite: @escaping (Rohseite) async -> Void) async throws {
        for versuch in 1...4 {
            do { try await stapel(s, seite: seite); return }
            catch ScanFehler.keinPapier {
                let da = try await papierLiegt()
                NSLog("Einzug, Versuch %d: kein Papier gemeldet, Sensor %@", versuch, da ? "sieht Papier" : "leer")
                guard da, versuch < 4 else { throw ScanFehler.keinPapier }
                try await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func stapel(_ s: ScanAuftrag, seite: @escaping (Rohseite) async -> Void) async throws {
        try await bereit()
        for w: UInt8 in [0, 1] { try pruefe(await befehl([0x24, 0, 0, 0, 0, 0, 0, 0, 0x34], senden: fenster(w, s))) }
        try await modus([4: 0x30, 7: s.doppeleinzug ? 4 : 0, 9: s.doppeleinzug ? 0x10 : 0])
        try await modus([4: 0x32, 6: s.beidseitig ? 2 : 0, 7: 1, 10: 0x40])
        let f: UInt8 = s.farbe == .farbe ? 0x20 : 0
        try await modus([4: 0x36, 17: f, 18: f])

        let ids: [UInt8] = s.beidseitig ? [0, 1] : [0]
        var zahl = 0, leer = 0
        do {
            while !Task.isCancelled {
                let l = try await befehl([0x31, 1], frist: 30, wiederholen: 1)
                if l.fehler == .keinPapier && zahl > 0 { break }
                try pruefe(l)
                try pruefe(await befehl([0x1b, 0, 0, 0, UInt8(ids.count)], senden: ids, frist: 30, wiederholen: 1))
                let vorher = zahl
                var puffer = Data()
                lesen: while true {
                    let n = 0x3c000
                    let a = try await befehl([0x28, 0, 0, 0, 0, 0, UInt8(n >> 16), UInt8(n >> 8 & 255), UInt8(n & 255)], lesen: n, frist: 45, wiederholen: 1)
                    if let f = a.fehler {
                        if f == .keinPapier { break lesen }
                        throw f
                    }
                    puffer.append(a.daten.prefix(max(0, a.daten.count - a.rest)))
                    if a.seitenende {
                        if puffer.starts(with: [0xff, 0xd8]) {
                            await seite(Rohseite(jpeg: puffer, rueckseite: s.beidseitig && zahl % 2 == 1))
                            zahl += 1
                        }
                        puffer = Data()
                        if Task.isCancelled && zahl % ids.count == 0 { break lesen }
                    }
                }
                if zahl == 0 { throw ScanFehler.keinPapier }
                if zahl == vorher { leer += 1; if leer >= 3 { throw ScanFehler.nichtEingezogen(zahl) } } else { leer = 0 }
                if try await !papierLiegt() { break }
            }
        } catch {
            // Aufräumen auch nach Abbruch, deshalb außerhalb dieser Aufgabe
            await Task.detached { await self.auswerfen() }.value
            if (error as? ScanFehler) == .nichtErreichbar && zahl > 0 { throw ScanFehler.verbindungWeg(zahl) }
            throw error
        }
        await Task.detached { await self.auswerfen() }.value
        if Task.isCancelled { throw ScanFehler.abgebrochen }
    }
}
