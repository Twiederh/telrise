import Combine
import UIKit
@preconcurrency import UserNotifications
import WatchConnectivity

/// Gegenstelle der App auf der Apple Watch: schickt ihr den Stand und führt ihre Befehle aus.
/// Eine Nachricht der Uhr weckt die App im Hintergrund, auch wenn sie nicht läuft.
@MainActor
final class UhrBruecke: NSObject {
    static let shared = UhrBruecke()

    private struct Fehler: LocalizedError { var errorDescription: String? }

    private var cancellables = Set<AnyCancellable>()
    private var gesendet: UhrStand?
    /// Beginn je Gespräch: aus der Dauer jedes Mal neu gerechnet, sprünge er um eine Sekunde
    private var beginn: [String: Date] = [:]
    /// zuletzt abgehörte Nachricht, die Uhr holt sie in Stücken
    private var ton: (id: String, daten: Data)?
    /// Anruf, der gerade an die Uhr gemeldet wird
    private var klingelnd: String?
    /// WatchConnectivity nimmt höchstens 64 KB je Nachricht
    private static let stueck = 48_000

    private var sip: SIPManager { SIPManager.shared }
    private var ext: String { PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces) }

    func start() {
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
        Publishers.MergeMany(
            sip.$calls.map { _ in }.eraseToAnyPublisher(),
            sip.$registration.map { _ in }.eraseToAnyPublisher(),
            sip.$doNotDisturb.map { _ in }.eraseToAnyPublisher(),
            sip.$micMuted.map { _ in }.eraseToAnyPublisher(),
            CallHistory.shared.$entries.map { _ in }.eraseToAnyPublisher())
            // throttle, nicht debounce: Im Gespräch kommt jede Sekunde eine Änderung
            .throttle(for: .milliseconds(300), scheduler: RunLoop.main, latest: true)
            .sink { _ in MainActor.assumeIsolated { UhrBruecke.shared.senden() } }
            .store(in: &cancellables)
    }

    // MARK: Stand

    private func stand() -> UhrStand {
        let calls = sip.calls
        beginn = beginn.filter { b in calls.contains { $0.id == b.key } }
        for c in calls where c.isEstablished && beginn[c.id] == nil {
            beginn[c.id] = Date().addingTimeInterval(-TimeInterval(c.duration))
        }
        var s = UhrStand()
        s.eingerichtet = PhoneSettings.shared.hasTelrise && !ext.isEmpty
        s.bereit = sip.registration.kannTelefonieren
        s.status = sip.registration.label
        s.nichtStoeren = sip.doNotDisturb
        s.stumm = sip.micMuted
        s.gespraeche = calls.map {
            .init(id: $0.id, titel: $0.displayName.isEmpty ? $0.remote : $0.displayName, eingehend: $0.isIncoming,
                  gehalten: $0.isPaused, beginn: beginn[$0.id])
        }
        s.anrufe = CallHistory.shared.entries.prefix(30).map {
            .init(id: $0.id, titel: $0.title, nummer: $0.number, datum: $0.date, symbol: $0.symbol,
                  verpasst: $0.direction == .missed)
        }
        return s
    }

    private func senden() {
        let w = WCSession.default
        guard w.activationState == .activated, w.isPaired, w.isWatchAppInstalled else { return }
        var neu = stand()
        if let alt = gesendet {
            neu.zeit = alt.zeit
            guard neu != alt else { return }
            neu.zeit = Date()
        }
        guard let d = try? JSONEncoder().encode(neu) else { return }
        gesendet = neu
        // Der Kontext bleibt liegen, bis die Uhr-App das nächste Mal läuft; die Nachricht kommt sofort an
        try? w.updateApplicationContext(["stand": d])
        if w.isReachable { w.sendMessage(["stand": d], replyHandler: nil) }
    }

    // MARK: Befehle

    private func ausfuehren(_ befehl: UhrBefehl, _ m: [String: Any]) async throws -> [String: Any] {
        let id = m["id"] as? String ?? "", an = m["an"] as? Bool ?? false
        let e = JSONEncoder()
        guard PhoneSettings.shared.hasTelrise, !ext.isEmpty || befehl == .stand else {
            if befehl == .stand { return ["d": try e.encode(stand())] }
            throw Fehler(errorDescription: L("Telrise Softphone ist auf dem iPhone noch nicht eingerichtet."))
        }
        switch befehl {
        case .stand:
            break
        case .kollegen:
            let a = try await ClientAPI.praesenz(ext: ext)
            let da = a.kollegen.filter { !$0.ausgeblendet }, gruppen = a.gruppen ?? []
            let sortiert = gruppen.flatMap { g in da.filter { $0.gruppe == g } } + da.filter { !gruppen.contains($0.gruppe) }
            let liste = sortiert.map {
                UhrKollegen.Eintrag(nummer: $0.nummer, name: $0.anzeigename, zustand: $0.zustand.rawValue,
                                    text: $0.zustand.text(bis: $0.bis), gruppe: gruppen.isEmpty ? "" : $0.gruppe)
            }
            return ["d": try e.encode(UhrKollegen(titel: (a.titel ?? "").isEmpty ? L("Kollegen") : a.titel!, liste: liste))]
        case .voicemail:
            let l = try await nachrichten()
            return ["d": try e.encode(l.map {
                UhrVoicemail(id: $0.id, titel: $0.title, nummer: $0.dialable, datum: $0.date, dauer: $0.duration, neu: $0.isNew)
            })]
        case .ton:
            return try await tonStueck(id, ab: m["ab"] as? Int ?? 0)
        case .loeschen:
            MediaLibrary.shared.delete(try await nachricht(id))
        case .anrufen:
            try await anrufen(m["nummer"] as? String ?? "")
        case .annehmen:
            let id = try gespraech(id)
            // Im Hintergrund lässt iOS die App nicht annehmen (CallKit-Fehler 6)
            guard UIApplication.shared.applicationState == .active else {
                throw Fehler(errorDescription: L("Bitte am iPhone annehmen."))
            }
            CallKitProvider.shared.requestAnswer(callId: id)
        case .auflegen:
            CallKitProvider.shared.requestEnd(callId: try gespraech(id))
        case .halten:
            CallKitProvider.shared.requestHold(callId: try gespraech(id), held: an)
        case .stumm:
            guard let c = sip.calls.first else { throw Fehler(errorDescription: L("Das Gespräch ist schon beendet.")) }
            CallKitProvider.shared.requestMute(callId: c.id, muted: an)
        case .nichtStoeren:
            sip.setDoNotDisturb(an)
        }
        return ["d": try e.encode(stand())]
    }

    private func gespraech(_ id: String) throws -> String {
        guard sip.call(withId: id) != nil else { throw Fehler(errorDescription: L("Das Gespräch ist schon beendet.")) }
        return id
    }

    private func anrufen(_ eingabe: String) async throws {
        let nummer = DialInput.clean(eingabe)
        guard DialInput.isDialable(nummer) else { throw Fehler(errorDescription: L("Diese Nummer lässt sich nicht wählen.")) }
        guard sip.calls.isEmpty else { throw Fehler(errorDescription: L("Es läuft schon ein Gespräch.")) }
        // Im Hintergrund schläft die SIP-Verbindung: erst neu aufbauen, sonst ginge der Anruf ins Leere
        if UIApplication.shared.applicationState != .active {
            sip.ensureRegistered()
            for _ in 0..<30 {
                try? await Task.sleep(for: .milliseconds(200))
                if sip.doNotDisturb || sip.registration.kannTelefonieren { break }
            }
        }
        guard sip.doNotDisturb || sip.registration.kannTelefonieren else { throw Fehler(errorDescription: sip.registration.label) }
        if UIApplication.shared.applicationState == .active {
            CallKitProvider.shared.startOutgoing(number: nummer, video: false)
        } else {
            let name = CallHistory.shared.entries.first { $0.number == nummer }?.title ?? nummer
            Task { try? await CallKitProvider.shared.anrufen(ausHintergrund: nummer, name: name) }
            throw Fehler(errorDescription: L("Das iPhone klingelt. Sobald du dort annimmst, wird gewählt."))
        }
    }

    // MARK: Eingehender Anruf

    nonisolated static let anrufKategorie = "UHR_ANRUF"
    nonisolated static let ablehnen = "ABLEHNEN"

    /// iOS meldet Anrufe fremder Apps nicht an die Uhr, und eine geschlossene Uhr-App erreicht das iPhone nicht. Eine
    /// Mitteilung leitet iOS dagegen weiter, solange das iPhone gesperrt ist. Entsperrt zeigt es den Anruf selbst.
    func klingelt(callId: String, name: String) {
        guard WCSession.isSupported(), UIApplication.shared.applicationState != .active,
              !UIApplication.shared.isProtectedDataAvailable else { return }
        klingelnd = callId
        Task {
            let w = WCSession.default
            // Hat erst der Push die App gestartet, ist die Verbindung zur Uhr noch nicht aufgebaut
            for _ in 0..<20 where w.activationState != .activated { try? await Task.sleep(for: .milliseconds(100)) }
            // Auch bei offener Uhr-App (isReachable): Bei gesenktem Arm fiele der Anruf dort nicht auf
            guard klingelnd == callId, w.activationState == .activated, w.isPaired, w.isWatchAppInstalled else { return }
            let c = UNMutableNotificationContent()
            c.title = name
            c.body = L("Eingehender Anruf – am iPhone annehmen")
            c.sound = .default
            c.categoryIdentifier = Self.anrufKategorie
            c.userInfo = ["anruf": callId]
            try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "anruf-\(callId)", content: c, trigger: nil))
            sip.log(L("Anruf an die Apple Watch gemeldet"))
            if klingelnd != callId { klingeltNicht(callId: callId) }
        }
    }

    func klingeltNicht(callId: String) {
        if klingelnd == callId { klingelnd = nil }
        let c = UNUserNotificationCenter.current(), id = ["anruf-\(callId)"]
        c.removePendingNotificationRequests(withIdentifiers: id)
        c.removeDeliveredNotifications(withIdentifiers: id)
    }

    /// Knopf der Mitteilung auf der Uhr
    func mitteilung(_ aktion: String, callId: String) {
        if aktion == Self.ablehnen { CallKitProvider.shared.requestEnd(callId: callId) }
    }

    // MARK: Voicemail

    private func nachrichten() async throws -> [MediaLibrary.Item] {
        let lib = MediaLibrary.shared
        while lib.loading { try? await Task.sleep(for: .milliseconds(100)) }
        lib.refresh(force: true)
        while lib.loading { try? await Task.sleep(for: .milliseconds(100)) }
        if lib.voicemails.isEmpty, !lib.error.isEmpty { throw Fehler(errorDescription: lib.error) }
        return lib.voicemails
    }

    private func nachricht(_ id: String) async throws -> MediaLibrary.Item {
        if let da = MediaLibrary.shared.voicemails.first(where: { $0.id == id }) { return da }
        guard let neu = try await nachrichten().first(where: { $0.id == id }) else {
            throw Fehler(errorDescription: L("Die Nachricht gibt es nicht mehr."))
        }
        return neu
    }

    private func tonStueck(_ id: String, ab: Int) async throws -> [String: Any] {
        if ton?.id != id {
            let item = try await nachricht(id)
            guard case .voicemail(let box, let folder, let file) = item.kind else { return [:] }
            // auch bei Videonachrichten nur der Ton
            let m = ClientAPI.VoicemailMessage(box: box, folder: folder, file: file, time: 0, duration: 0,
                                               caller: "", callerName: "", isNew: false)
            ton = (id, try await ClientAPI.voicemailAudio(ext: ext, m))
            if item.isNew { MediaLibrary.shared.setHeard(item, heard: true) }
        }
        guard let d = ton?.daten, ab >= 0, ab <= d.count else { return ["d": Data(), "ende": true] }
        let bis = min(ab + Self.stueck, d.count)
        return ["d": d.subdata(in: ab..<bis), "ende": bis == d.count]
    }
}

extension UhrBruecke: WCSessionDelegate {
    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        neuSenden()
    }
    nonisolated func sessionDidBecomeInactive(_ session: WCSession) {}
    /// andere Uhr gekoppelt
    nonisolated func sessionDidDeactivate(_ session: WCSession) { session.activate() }
    nonisolated func sessionWatchStateDidChange(_ session: WCSession) { neuSenden() }

    private nonisolated func neuSenden() {
        Task { @MainActor in
            UhrBruecke.shared.gesendet = nil
            UhrBruecke.shared.senden()
        }
    }

    nonisolated func session(_ session: WCSession, didReceiveMessage message: [String: Any],
                             replyHandler: @escaping ([String: Any]) -> Void) {
        let paket = Paket(inhalt: message, antwort: replyHandler)
        Task { @MainActor in
            // Aus dem Hintergrund geweckt: Anruf aufbauen, abmelden oder laden braucht länger als die Antwort
            let app = UIApplication.shared
            var hg = UIBackgroundTaskIdentifier.invalid
            hg = app.beginBackgroundTask { app.endBackgroundTask(hg); hg = .invalid }
            do {
                guard let b = (paket.inhalt["b"] as? String).flatMap(UhrBefehl.init) else {
                    throw Fehler(errorDescription: L("Die Apps auf iPhone und Apple Watch haben verschiedene Versionen."))
                }
                paket.antwort(try await UhrBruecke.shared.ausfuehren(b, paket.inhalt))
            } catch {
                paket.antwort(["f": error.localizedDescription])
            }
            try? await Task.sleep(for: .seconds(8))
            if hg != .invalid { app.endBackgroundTask(hg) }
        }
    }
}

/// Wörterbuch und Abschluss von WatchConnectivity sind nicht Sendable, dürfen aber auf jedem Thread benutzt werden.
private struct Paket: @unchecked Sendable {
    let inhalt: [String: Any]
    let antwort: ([String: Any]) -> Void
}
