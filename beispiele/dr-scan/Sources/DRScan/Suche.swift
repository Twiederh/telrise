import Foundation
import Network

/// Findet den gewählten Scanner per Bonjour und merkt sich die letzte Adresse.
/// Ein einmal gefundener Scanner verschwindet nie aus der App, er ist höchstens „nicht erreichbar“.
@MainActor final class Suche: ObservableObject {
    enum Zustand: Equatable { case sucht, bereit(papier: Bool), andererMac, weg }
    @Published private(set) var zustand = Zustand.sucht
    @Published private(set) var modell = ""
    @Published private(set) var geraet: Geraet
    @Published private(set) var adresse: String
    init() {
        let w = UserDefaults.standard.string(forKey: "geraet"), g = Plugins.aktuell.geraete.first { $0.id == w } ?? .canon
        geraet = g; adresse = UserDefaults.standard.string(forKey: g.speicher) ?? ""
    }
    /// Während eines Scans nicht dazwischenfragen.
    var pause = false
    /// Nur bei offenem Fenster ständig fragen: Die App läuft den ganzen Tag, der Scanner soll trotzdem Ruhe haben.
    var dauerhaft = false { didSet { if dauerhaft != oldValue { anstossen() } } }
    private var wachBis = Date.distantPast
    private var fragt = false

    private var browser: [NWBrowser] = []
    private var gefunden: [String] = []
    private var fehlschlaege = 0
    private var aufgeraeumt = false
    private var takt: Task<Void, Never>?

    func start() {
        guard takt == nil else { return }
        browserStarten()
        anstossen(60)
        takt = Task { [weak self] in
            while !Task.isCancelled {
                if let s = self, s.dauerhaft || s.wachBis > Date() { await s.pruefen() }
                let warten: Double = self?.zustand == .weg ? 4 : 2.5
                try? await Task.sleep(for: .seconds(warten))
            }
        }
    }

    /// Den Zustand jetzt und eine Weile danach abfragen (Menü geöffnet, Fenster auf oder zu).
    func anstossen(_ sekunden: Double = 30) {
        // Nach einer Pause ist der alte Zustand nichts mehr wert
        if wachBis < Date(), !dauerhaft, !pause { zustand = .sucht; fehlschlaege = 0 }
        wachBis = max(wachBis, Date().addingTimeInterval(sekunden))
        if takt != nil { Task { await pruefen() } }
    }

    private func browserStarten() {
        browser.forEach { $0.cancel() }
        let g = geraet
        browser = g.dienste.map { dienst in
            let b = NWBrowser(for: .bonjourWithTXTRecord(type: dienst, domain: nil), using: .tcp)
            b.browseResultsChangedHandler = { treffer, _ in
                for t in treffer {
                    guard case .bonjour(let txt) = t.metadata, g.passt(txt.dictionary) else { continue }
                    Self.aufloesen(t.endpoint, g) { ip in Task { @MainActor in self.neu(ip, g) } }
                }
            }
            b.start(queue: .main)
            return b
        }
        if g.suchtSelbst, case .programm(let u) = g.art { Task { if let a = await PluginScanner(programm: u, adresse: "").finden() { neu(a, g) } } }
    }

    /// Anderen Scanner wählen; jeder behält seine Adresse.
    func waehlen(_ g: Geraet, neu: Bool = false) {
        guard g != geraet || neu, !pause else { return }
        UserDefaults.standard.set(g.id, forKey: "geraet")
        geraet = g; adresse = UserDefaults.standard.string(forKey: g.speicher) ?? ""
        modell = ""; fehlschlaege = 0; gefunden = []; aufgeraeumt = false; zustand = .sucht
        if takt != nil { browserStarten(); anstossen(60) }
    }

    /// Einmal suchen, höchstens 8 s, ohne die Auswahl zu ändern.
    static func finden(_ g: Geraet) async -> String? {
        let (strom, zu) = AsyncStream<String>.makeStream()
        let b = g.dienste.map { NWBrowser(for: .bonjourWithTXTRecord(type: $0, domain: nil), using: .tcp) }
        for x in b {
            x.browseResultsChangedHandler = { treffer, _ in
                for t in treffer { if case .bonjour(let txt) = t.metadata, g.passt(txt.dictionary) { aufloesen(t.endpoint, g) { zu.yield($0) } } }
            }
            x.start(queue: .main)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) { zu.finish() }
        defer { b.forEach { $0.cancel() } }
        for await ip in strom { return ip }
        return nil
    }

    nonisolated private static func aufloesen(_ e: NWEndpoint, _ g: Geraet, fertig: @escaping (String) -> Void) {
        let p = NWParameters.tcp
        (p.defaultProtocolStack.internetProtocol as? NWProtocolIP.Options)?.version = .v4
        let v = NWConnection(to: e, using: p)
        v.stateUpdateHandler = { z in
            switch z {
            case .ready:
                if case .hostPort(let h, let p)? = v.currentPath?.remoteEndpoint {
                    // Nur bei eSCL-Plugins ohne festen Port zählt der gemeldete
                    var port = ""
                    if case .escl(let w) = g.art, w.port == nil, p.rawValue != (w.https ? 443 : 80) { port = ":\(p.rawValue)" }
                    fertig(String("\(h)".split(separator: "%")[0]) + port)
                }
                v.cancel()
            case .failed: v.cancel()
            default: break
            }
        }
        v.start(queue: .main)
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { v.cancel() }
    }

    private func neu(_ ip: String, _ g: Geraet) {
        guard g == geraet else { return }
        if !gefunden.contains(ip) { gefunden.append(ip) }
        if adresse.isEmpty || zustand == .weg { setzen(ip) }
    }

    func setzen(_ a: String) {
        let sauber = a.trimmingCharacters(in: .whitespaces)
        guard sauber != adresse else { return }
        adresse = sauber; modell = ""; fehlschlaege = 0; zustand = .sucht
        UserDefaults.standard.set(sauber, forKey: geraet.speicher)
    }

    private func pruefen() async {
        guard !pause, !fragt, !adresse.isEmpty else { return }
        fragt = true; defer { fragt = false }
        let ziel = adresse, s = geraet.quelle(ziel)
        do {
            // Eigene Reservierung eines abgebrochenen Laufs aufheben, sonst bliebe der Scanner für alle anderen gesperrt
            if !aufgeraeumt { _ = try await s.modell(frist: 5, versuche: 1); await s.freigeben(versuche: 2); aufgeraeumt = true }
            guard !pause else { return }
            let m = modell.isEmpty ? try await s.modell(frist: 5, versuche: 1) : modell
            let p = try await s.papierLiegt(versuche: 1)
            guard ziel == adresse, !pause else { return }
            modell = m; fehlschlaege = 0
            zustand = .bereit(papier: p)
        } catch ScanFehler.andererMac {
            guard ziel == adresse, !pause else { return }
            fehlschlaege = 0; aufgeraeumt = true; zustand = .andererMac
        } catch {
            guard ziel == adresse, !pause else { return }
            fehlschlaege += 1
            // Schlechtes WLAN: erst nach mehreren Fehlschlägen melden
            if fehlschlaege >= (dauerhaft ? 4 : 2) {
                zustand = .weg
                if let i = gefunden.firstIndex(where: { $0 != ziel }) { setzen(gefunden[i]) }
                else if fehlschlaege % 4 == 0 { browserStarten() }
            }
        }
    }
}
