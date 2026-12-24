import Foundation
import Network

/// Findet den Scanner per Bonjour und merkt sich die letzte Adresse.
/// Ein einmal gefundener Scanner verschwindet nie aus der App, er ist höchstens „nicht erreichbar“.
@MainActor final class Suche: ObservableObject {
    enum Zustand: Equatable { case sucht, bereit(papier: Bool), andererMac, weg }
    @Published private(set) var zustand = Zustand.sucht
    @Published private(set) var modell = ""
    @Published private(set) var adresse = UserDefaults.standard.string(forKey: "adresse") ?? ""
    /// Während eines Scans nicht dazwischenfragen.
    var pause = false
    /// Nur bei offenem Fenster ständig fragen: Die App läuft den ganzen Tag, der Scanner soll trotzdem Ruhe haben.
    var dauerhaft = false { didSet { if dauerhaft != oldValue { anstossen() } } }
    private var wachBis = Date.distantPast
    private var fragt = false

    private var browser: NWBrowser?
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
        let b = NWBrowser(for: .bonjourWithTXTRecord(type: "_scanner._tcp", domain: nil), using: .tcp)
        b.browseResultsChangedHandler = { treffer, _ in
            for t in treffer {
                guard case .bonjour(let txt) = t.metadata else { continue }
                let mdl = (txt["mdl"] ?? "").replacingOccurrences(of: "\\", with: "")
                guard mdl.contains("DR-C225") else { continue }
                Self.aufloesen(t.endpoint) { ip in Task { @MainActor in self.neu(ip) } }
            }
        }
        b.start(queue: .main)
        browser = b
    }

    nonisolated private static func aufloesen(_ e: NWEndpoint, fertig: @escaping (String) -> Void) {
        let p = NWParameters.tcp
        (p.defaultProtocolStack.internetProtocol as? NWProtocolIP.Options)?.version = .v4
        let v = NWConnection(to: e, using: p)
        v.stateUpdateHandler = { z in
            switch z {
            case .ready:
                if case .hostPort(let h, _)? = v.currentPath?.remoteEndpoint {
                    fertig(String("\(h)".split(separator: "%")[0]))
                }
                v.cancel()
            case .failed: v.cancel()
            default: break
            }
        }
        v.start(queue: .main)
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { v.cancel() }
    }

    private func neu(_ ip: String) {
        if !gefunden.contains(ip) { gefunden.append(ip) }
        if adresse.isEmpty || zustand == .weg { setzen(ip) }
    }

    func setzen(_ a: String) {
        let sauber = a.trimmingCharacters(in: .whitespaces)
        guard sauber != adresse else { return }
        adresse = sauber; modell = ""; fehlschlaege = 0; zustand = .sucht
        UserDefaults.standard.set(sauber, forKey: "adresse")
    }

    private func pruefen() async {
        guard !pause, !fragt, !adresse.isEmpty else { return }
        fragt = true; defer { fragt = false }
        let ziel = adresse, s = Scanner(adresse: ziel)
        do {
            // Eigene Reservierung eines abgebrochenen Laufs aufheben, sonst bliebe der Scanner für alle anderen gesperrt
            if !aufgeraeumt { _ = try await s.modell(versuche: 1); await s.freigeben(versuche: 2); aufgeraeumt = true }
            guard !pause else { return }
            let m = modell.isEmpty ? try await s.modell(versuche: 1) : modell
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
                else if fehlschlaege % 4 == 0 { browser?.cancel(); browserStarten() }
            }
        }
    }
}
