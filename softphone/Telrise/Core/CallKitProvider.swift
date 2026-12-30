import Foundation
import CallKit
import AVFoundation
import UIKit

/// Plattformneutraler Name, den der gemeinsame Kern (SIPManager) verwendet.
/// Auf macOS gibt es stattdessen eine eigene `CallCenter`-Klasse ohne CallKit.
typealias CallCenter = CallKitProvider

/// CallKit-Integration: jeder SIP-Anruf (Call-ID) bekommt eine CallKit-UUID.
/// Alle Aktionen (Annehmen, Auflegen, Halten, Stumm, DTMF) laufen über CXProvider,
/// damit Sperrbildschirm, Freisprechen, CarPlay, Bluetooth und "Zuletzt" in der Telefon-App funktionieren.
@MainActor
final class CallKitProvider: NSObject {
    static let shared = CallKitProvider()

    private let provider: CXProvider
    private let controller = CXCallController()
    private var uuidByCallId: [String: UUID] = [:]
    private var callIdByUUID: [UUID: String] = [:]
    /// Anrufe, die per Push gemeldet wurden, bevor das INVITE angekommen ist und der Nutzer schon angenommen hat.
    private var pendingAnswer: Set<String> = []
    /// "Übernehmen" aus der Mitteilung: CallKit-UUID -> gehaltenes Gespräch (INVITE mit Replaces statt Wählen)
    private var pendingTakeover: [UUID: SIPManager.HeldLineCall] = [:]
    /// Von der Apple Watch gewählt, während die App im Hintergrund ist: CallKit-UUID -> Nummer (siehe anrufen(ausHintergrund:))
    private var pendingWahl: [UUID: String] = [:]

    private override init() {
        let config = CXProviderConfiguration()
        config.supportsVideo = true
        config.maximumCallGroups = 4          // Konferenz: zwei gehaltene Gespräche und der Anruf an *3
        config.maximumCallsPerCallGroup = 1
        config.supportedHandleTypes = [.phoneNumber, .emailAddress, .generic]
        config.includesCallsInRecents = true
        // Symbol für den App-Knopf im Anruffenster von iOS: öffnet Telrise Softphone (auf dem Sperrbildschirm nach Face ID)
        config.iconTemplateImageData = UIImage(systemName: "phone.bubble.fill",
                                               withConfiguration: UIImage.SymbolConfiguration(pointSize: 40))?.pngData()
        config.ringtoneSound = Klingelton.datei?.lastPathComponent
        provider = CXProvider(configuration: config)
        super.init()
        provider.setDelegate(self, queue: .main)
    }

    /// Klingelton aus Telrise (Library/Sounds), nil: Ton von iOS
    func klingeltonSetzen() {
        let c = provider.configuration
        c.ringtoneSound = Klingelton.datei?.lastPathComponent
        provider.configuration = c
    }

    private var sip: SIPManager { SIPManager.shared }

    // MARK: - Eingehend

    /// Meldet einen eingehenden Anruf. Mehrfachaufrufe mit derselben Call-ID werden ignoriert
    /// (VoIP-Push, Local Push und das eigentliche INVITE können alle eintreffen).
    func reportIncoming(callId: String, handle: String, displayName: String?, hasVideo: Bool,
                        fromPush: Bool = false, completion: (() -> Void)? = nil) {
        if let existing = uuidByCallId[callId] {
            // Ggf. Anzeige aktualisieren (Push kannte evtl. nur die Nummer)
            let update = CXCallUpdate()
            update.remoteHandle = CXHandle(type: handle.contains("@") ? .emailAddress : .phoneNumber, value: handle)
            if let displayName, !displayName.isEmpty { update.localizedCallerName = displayName }
            update.hasVideo = hasVideo
            if fromPush {
                // Jeder VoIP-Push braucht reportNewIncomingCall, sonst beendet iOS die App (0xBAADCA11) – auch der
                // Abbruch-Push zu einem schon gemeldeten Anruf. Mit derselben UUID antwortet CallKit nur
                // „callUUIDAlreadyExists“, das zählt für PushKit trotzdem als gemeldet.
                provider.reportNewIncomingCall(with: existing, update: update) { _ in }
            }
            provider.reportCall(with: existing, updated: update)
            if pendingAnswer.remove(callId) != nil { sip.accept(callId: callId) }
            completion?()
            return
        }
        let uuid = UUID()
        uuidByCallId[callId] = uuid
        callIdByUUID[uuid] = callId

        let update = CXCallUpdate()
        update.remoteHandle = CXHandle(type: handle.contains("@") ? .emailAddress : .phoneNumber, value: handle)
        update.localizedCallerName = (displayName?.isEmpty == false) ? displayName : handle
        update.hasVideo = hasVideo
        update.supportsDTMF = true
        update.supportsHolding = true
        update.supportsGrouping = false
        update.supportsUngrouping = false

        // Bis CallKit den Anruf annimmt, zeigt die App ihn nicht: Ein Fokus („Nicht stören“) lehnt ihn sonst ab
        // (Fehler 3), und die Gesprächskarte blitzte kurz auf.
        sip.callKitOffen.insert(callId)
        let name = update.localizedCallerName ?? handle
        provider.reportNewIncomingCall(with: uuid, update: update) { [weak self] error in
            Task { @MainActor in
                self?.sip.callKitOffen.remove(callId)
                if let error {
                    self?.sip.log(L("CallKit lehnt Anruf ab: \(error.localizedDescription)"))
                    self?.sip.terminate(callId: callId)
                    self?.forget(callId: callId)
                } else {
                    self?.sip.refreshCalls()
                    UhrBruecke.shared.klingelt(callId: callId, name: name)
                }
            }
            completion?()
        }
    }

    // MARK: - Ausgehend

    /// Gehaltenes Gespräch eines anderen Geräts übernehmen – als ausgehender CallKit-Anruf (Audio-Session,
    /// Sperrbildschirm, "Zuletzt"), technisch ein INVITE mit "Replaces".
    func startTakeover(_ h: SIPManager.HeldLineCall) {
        let uuid = UUID()
        pendingTakeover[uuid] = h
        let number = h.remoteURI.replacingOccurrences(of: "sip:", with: "").components(separatedBy: "@").first ?? h.remoteURI
        // Adresse (name@domain): als E-Mail-Handle und mit Video wie beim Wählen (SIPManager.takeOver bietet es an)
        let isAddress = number.range(of: "^\\+?[0-9*#]+$", options: .regularExpression) == nil
        let action = CXStartCallAction(call: uuid, handle: CXHandle(type: isAddress ? .emailAddress : .phoneNumber,
                                                                   value: isAddress ? h.remoteURI.replacingOccurrences(of: "sip:", with: "") : number))
        action.isVideo = isAddress && PhoneSettings.shared.videoEnabled
        controller.request(CXTransaction(action: action)) { [weak self] error in
            if let error {
                Task { @MainActor in
                    self?.pendingTakeover.removeValue(forKey: uuid)
                    self?.sip.log(L("Übernehmen (CallKit): \(error.localizedDescription)"))
                }
            }
        }
    }

    func startOutgoing(number: String, video: Bool) {
        let uuid = UUID()
        // URI-Wahl (name@domain) als E-Mail-Handle, sonst zeigt CallKit sie wie eine Rufnummer
        let handle = CXHandle(type: number.contains("@") ? .emailAddress : .phoneNumber, value: number)
        let action = CXStartCallAction(call: uuid, handle: handle)
        action.isVideo = video
        controller.request(CXTransaction(action: action)) { [weak self] error in
            if let error { Task { @MainActor in self?.sip.log(L("CallKit Start: \(error.localizedDescription)")) } }
        }
    }

    /// Anruf im Auftrag der Apple Watch. Im Hintergrund lehnt iOS CXStartCallAction und auch CXAnswerCallAction ab (Fehler
    /// 6, am iPhone geprüft). Die App meldet deshalb einen eingehenden Anruf: Das iPhone klingelt, und sobald man dort
    /// annimmt, wählt sie die Nummer.
    func anrufen(ausHintergrund number: String, name: String) async throws {
        let uuid = UUID()
        let update = CXCallUpdate()
        update.remoteHandle = CXHandle(type: number.contains("@") ? .emailAddress : .phoneNumber, value: number)
        update.localizedCallerName = name
        update.supportsDTMF = true
        update.supportsHolding = true
        update.supportsGrouping = false
        update.supportsUngrouping = false
        pendingWahl[uuid] = number
        do { try await provider.reportNewIncomingCall(with: uuid, update: update) } catch {
            pendingWahl[uuid] = nil
            sip.log(L("CallKit lehnt Anruf ab: \(error.localizedDescription)"))
            throw error
        }
        try? await Task.sleep(for: .seconds(45))
        if pendingWahl.removeValue(forKey: uuid) != nil { provider.reportCall(with: uuid, endedAt: Date(), reason: .unanswered) }
    }

    func reportOutgoingStarted(callId: String) {
        guard let uuid = uuidByCallId[callId] else { return }
        provider.reportOutgoingCall(with: uuid, startedConnectingAt: Date())
    }

    func reportOutgoingConnected(callId: String) {
        guard let uuid = uuidByCallId[callId] else { return }
        provider.reportOutgoingCall(with: uuid, connectedAt: Date())
    }

    // MARK: - Ende

    func reportEnded(callId: String, failed: Bool) {
        guard let uuid = uuidByCallId[callId] else { return }
        provider.reportCall(with: uuid, endedAt: Date(), reason: failed ? .failed : .remoteEnded)
    }

    func forget(callId: String) {
        if let uuid = uuidByCallId.removeValue(forKey: callId) { callIdByUUID.removeValue(forKey: uuid) }
        pendingAnswer.remove(callId)
        UhrBruecke.shared.klingeltNicht(callId: callId)
    }

    // MARK: - UI-Aktionen (über CallKit, damit System-UI synchron bleibt)

    // Im Hintergrund (Apple Watch) lehnt iOS die Aufträge ab, dann führt die App sie selbst aus. Nur Annehmen geht so
    // nicht: Ohne CallKit gibt iOS das Mikrofon nicht frei.
    func requestEnd(callId: String) {
        let uuid = uuid(callId)
        request(CXEndCallAction(call: uuid)) {
            self.beenden(callId)
            self.provider.reportCall(with: uuid, endedAt: Date(), reason: .remoteEnded)
        }
    }
    func requestAnswer(callId: String) { request(CXAnswerCallAction(call: uuid(callId))) }
    func requestHold(callId: String, held: Bool) { request(CXSetHeldCallAction(call: uuid(callId), onHold: held)) { self.sip.setHeld(callId: callId, held: held) } }
    func requestMute(callId: String, muted: Bool) { request(CXSetMutedCallAction(call: uuid(callId), muted: muted)) { self.sip.setMuted(muted) } }
    func requestDTMF(callId: String, digits: String) {
        request(CXPlayDTMFCallAction(call: uuid(callId), digits: digits, type: .singleTone))
    }

    private func uuid(_ callId: String) -> UUID { uuidByCallId[callId] ?? UUID() }

    private func request(_ action: CXAction, sonst: (@MainActor @Sendable () -> Void)? = nil) {
        controller.request(CXTransaction(action: action)) { [weak self] error in
            guard let error else { return }
            Task { @MainActor in
                self?.sip.log(L("CallKit-Aktion: \(error.localizedDescription)"))
                if (error as? CXErrorCodeRequestTransactionError)?.code == .invalidAction { sonst?() }
            }
        }
    }

    private func beenden(_ callId: String) {
        if sip.call(withId: callId) != nil {
            sip.terminate(callId: callId)
        } else {
            sip.log(L("Ende für unbekannten Call \(String(callId.prefix(8)))"))
            sip.abgelehnt[callId] = Date()
        }
        forget(callId: callId)
    }
}

extension CallKitProvider: CXProviderDelegate {
    // Delegate-Queue ist .main (siehe init) – daher synchron auf dem MainActor.
    nonisolated func providerDidReset(_ provider: CXProvider) {
        MainActor.assumeIsolated {
            self.sip.terminateAll()
            self.uuidByCallId.removeAll(); self.callIdByUUID.removeAll(); self.pendingWahl.removeAll()
        }
    }

    nonisolated func provider(_ provider: CXProvider, perform action: CXStartCallAction) {
        MainActor.assumeIsolated {
            let takeover = self.pendingTakeover.removeValue(forKey: action.callUUID)
            let placed = takeover.map { self.sip.takeOver($0) } ?? self.sip.placeCall(to: action.handle.value, video: action.isVideo)
            guard let callId = placed else { action.fail(); return }
            self.uuidByCallId[callId] = action.callUUID
            self.callIdByUUID[action.callUUID] = callId
            let update = CXCallUpdate()
            update.remoteHandle = action.handle
            if let name = takeover?.remoteName, !name.isEmpty { update.localizedCallerName = name }
            update.hasVideo = action.isVideo
            update.supportsDTMF = true
            update.supportsHolding = true
            provider.reportCall(with: action.callUUID, updated: update)
            action.fulfill()
        }
    }

    nonisolated func provider(_ provider: CXProvider, perform action: CXAnswerCallAction) {
        MainActor.assumeIsolated {
            if let nummer = self.pendingWahl.removeValue(forKey: action.callUUID) {
                guard let callId = self.sip.placeCall(to: nummer, video: false) else {
                    action.fail()
                    provider.reportCall(with: action.callUUID, endedAt: Date(), reason: .failed)
                    return
                }
                self.uuidByCallId[callId] = action.callUUID
                self.callIdByUUID[action.callUUID] = callId
                action.fulfill()
                return
            }
            guard let callId = self.callIdByUUID[action.callUUID] else { action.fail(); return }
            UhrBruecke.shared.klingeltNicht(callId: callId)
            if self.sip.call(withId: callId) == nil {
                // Push war schneller als das INVITE: annehmen, sobald es eintrifft.
                self.pendingAnswer.insert(callId)
            } else {
                self.sip.accept(callId: callId)
            }
            action.fulfill()
        }
    }

    nonisolated func provider(_ provider: CXProvider, perform action: CXEndCallAction) {
        MainActor.assumeIsolated {
            self.pendingWahl[action.callUUID] = nil
            if let callId = self.callIdByUUID[action.callUUID] { self.beenden(callId) }
            action.fulfill()
        }
    }

    nonisolated func provider(_ provider: CXProvider, perform action: CXSetHeldCallAction) {
        MainActor.assumeIsolated {
            if let callId = self.callIdByUUID[action.callUUID] { self.sip.setHeld(callId: callId, held: action.isOnHold) }
            action.fulfill()
        }
    }

    nonisolated func provider(_ provider: CXProvider, perform action: CXSetMutedCallAction) {
        MainActor.assumeIsolated {
            self.sip.setMuted(action.isMuted)
            action.fulfill()
        }
    }

    nonisolated func provider(_ provider: CXProvider, perform action: CXPlayDTMFCallAction) {
        MainActor.assumeIsolated {
            self.sip.sendDTMF(action.digits, callId: self.callIdByUUID[action.callUUID])
            action.fulfill()
        }
    }

    nonisolated func provider(_ provider: CXProvider, timedOutPerforming action: CXAction) {
        action.fulfill()
    }

    nonisolated func provider(_ provider: CXProvider, didActivate audioSession: AVAudioSession) {
        MainActor.assumeIsolated { self.sip.audioSession(active: true) }
    }

    nonisolated func provider(_ provider: CXProvider, didDeactivate audioSession: AVAudioSession) {
        MainActor.assumeIsolated { self.sip.audioSession(active: false) }
    }
}
