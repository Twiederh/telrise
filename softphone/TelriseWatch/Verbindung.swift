import AVFoundation
import SwiftUI
import WatchConnectivity
import WatchKit

/// Verbindung der Uhr zur iPhone-App (dort UhrBruecke)
@MainActor
final class Verbindung: NSObject, ObservableObject {
    static let shared = Verbindung()

    @Published private(set) var stand = UhrStand() { didSet { bekannt = true; klingeln() } }
    /// Das iPhone hat schon einmal geantwortet
    @Published private(set) var bekannt = false
    @Published private(set) var kollegen: UhrKollegen?
    @Published private(set) var voicemail: [UhrVoicemail]?
    @Published private(set) var laedt = false
    @Published private(set) var erreichbar = false
    @Published var fehler: String?
    /// Nachricht, die gerade geladen bzw. abgespielt wird
    @Published private(set) var holt: String?
    @Published private(set) var spielt: String?

    private var player: AVAudioPlayer?
    private var klingelt: Task<Void, Never>?

    private struct Fehler: LocalizedError { var errorDescription: String? }
    private struct Antwort: Sendable { var daten: Data; var ende: Bool }

    func start() {
        WCSession.default.delegate = self
        WCSession.default.activate()
    }

    private func fragen(_ befehl: UhrBefehl, _ werte: [String: Any] = [:]) async throws -> Antwort {
        let w = WCSession.default
        // kurz nach dem Start oder Aufwachen ist das iPhone noch nicht „erreichbar“
        for _ in 0..<30 where !(w.activationState == .activated && w.isReachable) { try? await Task.sleep(for: .milliseconds(200)) }
        guard w.activationState == .activated, w.isReachable else {
            throw Fehler(errorDescription: L("iPhone nicht erreichbar"))
        }
        return try await withCheckedThrowingContinuation { c in
            w.sendMessage(werte.merging(["b": befehl.rawValue]) { $1 }, replyHandler: { a in
                if let f = a["f"] as? String { c.resume(throwing: Fehler(errorDescription: f)) }
                else { c.resume(returning: Antwort(daten: a["d"] as? Data ?? Data(), ende: a["ende"] as? Bool ?? true)) }
            }, errorHandler: { c.resume(throwing: $0) })
        }
    }

    /// Bei offener Uhr-App zeigt watchOS keine Mitteilung: bei einem eingehenden Anruf selbst klopfen
    private func klingeln() {
        guard stand.gespraeche.contains(where: { $0.eingehend && $0.beginn == nil }) else {
            klingelt?.cancel()
            klingelt = nil
            return
        }
        guard klingelt == nil else { return }
        klingelt = Task {
            for _ in 0..<30 where !Task.isCancelled {
                WKInterfaceDevice.current().play(.notification)
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }

    /// Beim Öffnen und sobald das iPhone erreichbar ist; scheitert es, steht das in der Statuszeile
    func standHolen() {
        erreichbar = WCSession.default.isReachable
        guard erreichbar else { return }
        Task { if let a = try? await fragen(.stand), let s = try? JSONDecoder().decode(UhrStand.self, from: a.daten) { stand = s } }
    }

    /// Befehl ausführen lassen; die Antwort ist der neue Stand
    func befehl(_ b: UhrBefehl, _ werte: [String: Any] = [:]) {
        Task {
            do { stand = try JSONDecoder().decode(UhrStand.self, from: try await fragen(b, werte).daten) }
            catch { fehler = error.localizedDescription }
        }
    }

    func anrufen(_ nummer: String) { befehl(.anrufen, ["nummer": nummer]) }

    func kollegenLaden() async { if let k: UhrKollegen = await laden(.kollegen) { kollegen = k } }
    func voicemailLaden() async { if let v: [UhrVoicemail] = await laden(.voicemail) { voicemail = v } }

    private func laden<T: Decodable>(_ b: UhrBefehl) async -> T? {
        laedt = true
        defer { laedt = false }
        do { return try JSONDecoder().decode(T.self, from: try await fragen(b).daten) } catch {
            if !Task.isCancelled { fehler = error.localizedDescription }
            return nil
        }
    }

    // MARK: Voicemail

    func abspielen(_ v: UhrVoicemail) {
        if spielt == v.id { stopp(); return }
        guard holt == nil else { return }
        stopp()
        holt = v.id
        Task {
            defer { holt = nil }
            do {
                var d = Data(), ende = false
                while !ende {
                    let a = try await fragen(.ton, ["id": v.id, "ab": d.count])
                    d.append(a.daten)
                    ende = a.ende || a.daten.isEmpty
                }
                try AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
                try AVAudioSession.sharedInstance().setActive(true)
                let p = try AVAudioPlayer(data: d)
                p.delegate = self
                guard p.play() else { throw Fehler(errorDescription: L("Die Nachricht lässt sich nicht abspielen.")) }
                player = p
                spielt = v.id
                if let i = voicemail?.firstIndex(where: { $0.id == v.id }) { voicemail?[i].neu = false }
            } catch { fehler = error.localizedDescription }
        }
    }

    func stopp() {
        player?.stop()
        player = nil
        spielt = nil
    }

    func loeschen(_ v: UhrVoicemail) {
        if spielt == v.id { stopp() }
        voicemail?.removeAll { $0.id == v.id }
        befehl(.loeschen, ["id": v.id])
    }

    private func uebernehmen(_ d: Data?) {
        // Kontext und Nachricht kommen auf zwei Wegen: ein älterer Stand darf keinen neueren ersetzen
        guard let d, let s = try? JSONDecoder().decode(UhrStand.self, from: d), s.zeit >= stand.zeit || !bekannt else { return }
        stand = s
    }
}

extension Verbindung: WCSessionDelegate, AVAudioPlayerDelegate {
    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        neu(session.receivedApplicationContext)
        Task { @MainActor in Verbindung.shared.standHolen() }
    }
    nonisolated func sessionReachabilityDidChange(_ session: WCSession) {
        Task { @MainActor in Verbindung.shared.standHolen() }
    }
    nonisolated func session(_ session: WCSession, didReceiveApplicationContext context: [String: Any]) { neu(context) }
    nonisolated func session(_ session: WCSession, didReceiveMessage message: [String: Any]) { neu(message) }

    private nonisolated func neu(_ m: [String: Any]) {
        let d = m["stand"] as? Data
        Task { @MainActor in Verbindung.shared.uebernehmen(d) }
    }

    nonisolated func audioPlayerDidFinishPlaying(_ p: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in Verbindung.shared.stopp() }
    }
}
