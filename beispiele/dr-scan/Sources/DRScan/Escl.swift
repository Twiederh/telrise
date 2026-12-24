import Foundation

/// Was die App von einem Scanner braucht: Canon DR-C225W (Scanner.swift) oder Epson über eSCL (hier).
protocol Scanquelle: Sendable {
    func modell(frist: Double, versuche: Int) async throws -> String
    func papierLiegt(versuche: Int) async throws -> Bool
    func scannen(_ s: ScanAuftrag, seite: @escaping (Rohseite) async -> Void) async throws
    func freigeben(versuche: Int) async
}
extension Scanner: Scanquelle {}

enum Geraet: String, CaseIterable, Identifiable {
    case canon, epson
    var id: Self { self }
    var titel: String { self == .canon ? "DR-C225W" : "EPSON" }
    var glas: Bool { self == .epson }                       // Vorlagenglas: eine Seite, keine Rückseite
    var speicher: String { self == .canon ? "adresse" : "adresseEpson" }
    var dienste: [String] { self == .canon ? ["_scanner._tcp"] : ["_uscans._tcp", "_uscan._tcp"] }
    func passt(_ txt: [String: String]) -> Bool {
        self == .canon ? (txt["mdl"] ?? "").replacingOccurrences(of: "\\", with: "").contains("DR-C225") : (txt["ty"] ?? "").uppercased().contains("EPSON")
    }
    func quelle(_ adresse: String) -> Scanquelle { self == .canon ? Scanner(adresse: adresse) : EsclScanner(adresse: adresse) }
}

/// Scannen über eSCL (AirScan/Mopria), geprüft am EPSON ET-2870: Auftrag als XML, das Bild kommt als JPEG.
final class EsclScanner: NSObject, Scanquelle, URLSessionDelegate, @unchecked Sendable {
    private let adresse: String
    private lazy var sitzung: URLSession = {
        let k = URLSessionConfiguration.ephemeral
        k.waitsForConnectivity = false; k.connectionProxyDictionary = [:]
        return URLSession(configuration: k, delegate: self, delegateQueue: nil)
    }()
    init(adresse: String) { self.adresse = adresse }

    /// Der Scanner hat nur ein selbst ausgestelltes Zertifikat; verschlüsselt wird trotzdem. Umleitungen zu anderen Rechnern gelten nicht.
    func urlSession(_ s: URLSession, didReceive c: URLAuthenticationChallenge, completionHandler f: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        if c.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust, c.protectionSpace.host.lowercased() == adresse.lowercased(), let t = c.protectionSpace.serverTrust { f(.useCredential, URLCredential(trust: t)) }
        else { f(.performDefaultHandling, nil) }
    }

    private func anfrage(_ art: String, _ pfad: String, inhalt: Data? = nil, frist: Double) async throws -> (Data, HTTPURLResponse) {
        guard let u = URL(string: "https://\(adresse)\(pfad)") else { throw ScanFehler.nichtErreichbar }
        var a = URLRequest(url: u, timeoutInterval: frist)
        a.httpMethod = art; a.httpBody = inhalt
        if inhalt != nil { a.setValue("text/xml", forHTTPHeaderField: "Content-Type") }
        do {
            let (d, r) = try await sitzung.data(for: a)
            guard let h = r as? HTTPURLResponse else { throw ScanFehler.nichtErreichbar }
            return (d, h)
        } catch {
            if Task.isCancelled { throw ScanFehler.abgebrochen }
            NSLog("eSCL %@ %@: %@", art, pfad, error.localizedDescription)
            throw ScanFehler.nichtErreichbar
        }
    }

    /// Erster Wert eines Elements, egal mit welchem Namensraum-Kürzel.
    static func wert(_ d: Data, _ name: String) -> String? {
        let t = String(decoding: d, as: UTF8.self)
        guard let r = t.range(of: "<([A-Za-z0-9]+:)?\(name)( [^>]*)?>[^<]*", options: .regularExpression), let e = t[r].firstIndex(of: ">") else { return nil }
        return String(t[r][t[r].index(after: e)...]).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func modell(frist: Double, versuche: Int) async throws -> String {
        let (d, h) = try await anfrage("GET", "/eSCL/ScannerCapabilities", frist: frist)
        guard h.statusCode == 200, let m = Self.wert(d, "MakeAndModel") else { throw ScanFehler.nichtErreichbar }
        return m.replacingOccurrences(of: " Series", with: "")
    }

    func eigenschaften() async throws -> (modell: String, uuid: String) {
        let (d, h) = try await anfrage("GET", "/eSCL/ScannerCapabilities", frist: 5)
        guard h.statusCode == 200, let m = Self.wert(d, "MakeAndModel") else { throw ScanFehler.nichtErreichbar }
        return (m, Self.wert(d, "UUID") ?? "")
    }

    private func zustand() async throws -> String {
        let (d, h) = try await anfrage("GET", "/eSCL/ScannerStatus", frist: 5)
        if h.statusCode == 503 { return "Processing" }
        guard h.statusCode == 200, let z = Self.wert(d, "State") else { throw ScanFehler.nichtErreichbar }
        return z
    }

    /// Auf dem Glas lässt sich Papier nicht erkennen: bereit heißt bereit.
    func papierLiegt(versuche: Int) async throws -> Bool {
        if try await zustand() == "Processing" { throw ScanFehler.andererMac }
        return true
    }
    func freigeben(versuche: Int) async {}

    func scannen(_ s: ScanAuftrag, seite: @escaping (Rohseite) async -> Void) async throws {
        // Maße in 1/300 Zoll, höchstens die Größe des Glases
        let breite = min(2550, Int((s.breite * 300).rounded())), hoehe = min(3510, s.laenge / 4)
        let xml = """
        <?xml version="1.0" encoding="UTF-8"?>
        <scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"><pwg:Version>2.9</pwg:Version><scan:Intent>Document</scan:Intent><pwg:ScanRegions><pwg:ScanRegion><pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits><pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset><pwg:Width>\(breite)</pwg:Width><pwg:Height>\(hoehe)</pwg:Height></pwg:ScanRegion></pwg:ScanRegions><pwg:InputSource>Platen</pwg:InputSource><scan:ColorMode>\(s.farbe == .farbe ? "RGB24" : "Grayscale8")</scan:ColorMode><scan:XResolution>\(s.dpi)</scan:XResolution><scan:YResolution>\(s.dpi)</scan:YResolution><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat><scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt></scan:ScanSettings>
        """
        let (d, h) = try await anfrage("POST", "/eSCL/ScanJobs", inhalt: Data(xml.utf8), frist: 30)
        if h.statusCode == 503 || h.statusCode == 409 { throw ScanFehler.belegt }
        guard h.statusCode == 201, let ort = h.value(forHTTPHeaderField: "Location"), let auftrag = URL(string: ort)?.path, auftrag.contains("/ScanJobs/") else {
            NSLog("eSCL: Auftrag abgelehnt, %d %@", h.statusCode, String(decoding: d.prefix(300), as: UTF8.self)); throw ScanFehler.geraet(h.statusCode, 0)
        }
        do {
            for versuch in 0..<30 {
                try Task.checkCancellation()
                let (b, a) = try await anfrage("GET", auftrag + "/NextDocument", frist: 180)
                if a.statusCode == 503 { if versuch == 29 { throw ScanFehler.belegt }; try await Task.sleep(for: .seconds(2)); continue }       // noch nicht so weit
                guard a.statusCode == 200, b.starts(with: [0xff, 0xd8]) else { throw ScanFehler.geraet(a.statusCode, 1) }
                await seite(Rohseite(jpeg: b, rueckseite: false))
                break
            }
        } catch {
            let abgebrochen = Task.isCancelled
            await Task.detached { _ = try? await self.anfrage("DELETE", auftrag, frist: 10) }.value
            throw abgebrochen ? ScanFehler.abgebrochen : error
        }
        // Erst die Frage nach einem weiteren Blatt (404) schließt den Auftrag ab
        _ = try? await anfrage("GET", auftrag + "/NextDocument", frist: 10)
    }
    deinit { sitzung.invalidateAndCancel() }
}
