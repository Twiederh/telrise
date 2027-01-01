import Intents
import UIKit

/// „Ruf … mit Telrise an“: Siri fragt hier nach, wen sie anrufen soll (Kontakte und Kollegen), das Wählen übernimmt CallRouter.
/// „Zeig meine verpassten Anrufe in Telrise“: sucht in der Anrufliste der App.
/// Gehört zu CarPlay (Apple verlangt dort Siri) und wirkt nur mit CARPLAY=1 (INIntentsSupported und Entitlement in project.yml).
final class SiriAnruf: NSObject, INStartCallIntentHandling {
    static let shared = SiriAnruf()

    /// Ohne das Entitlement beendet iOS die App bei INPreferences und INVocabulary
    static let an = Bundle.main.object(forInfoDictionaryKey: "INIntentsSupported") != nil

    static var carPlayGenutzt: Bool {
        get { UserDefaults.standard.bool(forKey: "carPlayGenutzt") }
        set { UserDefaults.standard.set(newValue, forKey: "carPlayGenutzt") }
    }

    /// Erlaubnis für Siri erst nach der ersten Fahrt mit CarPlay und nur bei offener App auf dem iPhone, nicht beim Fahren
    @MainActor static func erlaubnis() {
        guard an, carPlayGenutzt, INPreferences.siriAuthorizationStatus() == .notDetermined,
              UIApplication.shared.connectedScenes.contains(where: { $0 is UIWindowScene && $0.activationState == .foregroundActive }),
              !UIApplication.shared.connectedScenes.contains(where: { $0.session.role == .carTemplateApplication })
        else { return }
        INPreferences.requestSiriAuthorization { _ in Task { @MainActor in namen() } }
    }

    /// Namen der Kollegen und Chat-Gruppen, damit Siri sie versteht, auch wenn sie nicht in den Kontakten stehen
    @MainActor static func namen() {
        guard an, INPreferences.siriAuthorizationStatus() == .authorized else { return }
        let chat = ChatModell.shared
        let leute = (KollegenModell.shared.kollegen.map(\.name) + chat.ziele.map(\.name)).filter { !$0.isEmpty }
        if !leute.isEmpty { INVocabulary.shared().setVocabularyStrings(NSOrderedSet(array: leute), of: .contactName) }
        if let g = chat.gruppen { INVocabulary.shared().setVocabularyStrings(NSOrderedSet(array: g.map(\.name)), of: .contactGroupName) }
    }

    func resolveContacts(for intent: INStartCallIntent) async -> [INStartCallContactResolutionResult] {
        guard let personen = intent.contacts, !personen.isEmpty else { return [.needsValue()] }
        var ergebnis: [INStartCallContactResolutionResult] = []
        for p in personen {
            if let wert = p.personHandle?.value, !wert.isEmpty { ergebnis.append(.success(with: p)); continue }
            let treffer = await Self.suchen(p.displayName)
            switch treffer.count {
            case 0: ergebnis.append(.unsupported(forReason: .noContactFound))
            case 1: ergebnis.append(.success(with: treffer[0]))
            default: ergebnis.append(.disambiguation(with: treffer))
            }
        }
        return ergebnis
    }

    func handle(intent: INStartCallIntent) async -> INStartCallIntentResponse {
        // Die App wählt selbst: iOS öffnet sie (oder die CarPlay-Szene) mit der Aktivität INStartCallIntent
        INStartCallIntentResponse(code: .continueInApp, userActivity: nil)
    }

    @MainActor private static func suchen(_ name: String) async -> [INPerson] {
        let m = KollegenModell.shared
        if m.kollegen.isEmpty {           // von Siri gestartet: Liste erst holen, höchstens 5 s
            m.laden()
            for _ in 0..<50 where m.kollegen.isEmpty { try? await Task.sleep(for: .milliseconds(100)) }
        }
        let gesucht = name.trimmingCharacters(in: .whitespaces)
        guard !gesucht.isEmpty else { return [] }
        let gleich = m.kollegen.filter { $0.name.compare(gesucht, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame }
        let liste = gleich.isEmpty ? m.kollegen.filter { $0.name.localizedStandardContains(gesucht) } : gleich
        return liste.map { k in
            INPerson(personHandle: INPersonHandle(value: k.nummer, type: .phoneNumber), nameComponents: nil, displayName: k.anzeigename,
                     image: nil, contactIdentifier: nil, customIdentifier: k.nummer)
        }
    }
}

/// Suche in der Anrufliste. Apple hat diese Anfrage mit iOS 15 ohne Nachfolger als veraltet markiert, verlangt sie im CarPlay-Vertrag
/// (Addendum 3.2) für Telefonie aber weiter; ob Siri sie noch stellt, entscheidet iOS.
extension SiriAnruf: INSearchCallHistoryIntentHandling {
    private static let hoechstens = 30
    private static let arten: INCallRecordTypeOptions = [.missed, .received, .outgoing, .latest]

    func resolveCallTypes(for intent: INSearchCallHistoryIntent) async -> INCallRecordTypeOptionsResolutionResult {
        // Voicemail und laufende Gespräche stehen nicht in der Anrufliste
        if intent.callTypes.isEmpty { return .notRequired() }
        return Self.arten.isSuperset(of: intent.callTypes) ? .success(with: intent.callTypes) : .unsupported()
    }

    func handle(intent: INSearchCallHistoryIntent) async -> INSearchCallHistoryIntentResponse {
        let antwort = INSearchCallHistoryIntentResponse(code: .success, userActivity: nil)
        antwort.callRecords = await Self.finden(intent)
        return antwort
    }

    /// Neueste zuerst. „Ungesehen“ und Video merkt sich die Anrufliste nicht, danach wird nicht gefiltert
    @MainActor static func finden(_ i: INSearchCallHistoryIntent) -> [INCallRecord] {
        let art = i.callTypes
        guard arten.isSuperset(of: art) else { return [] }
        var liste = CallHistory.shared.entries.sorted { $0.date > $1.date }
        if !art.subtracting(.latest).isEmpty {
            liste = liste.filter { e in
                switch e.direction {
                case .missed: art.contains(.missed)
                case .incoming: art.contains(.received)
                case .outgoing: art.contains(.outgoing)
                }
            }
        }
        if let p = i.recipient { liste = liste.filter { passt($0, p) } }
        if let z = i.dateCreated {
            let von = z.startDateComponents.flatMap(Calendar.current.date) ?? .distantPast
            let bis = z.endDateComponents.flatMap(Calendar.current.date) ?? .distantFuture
            liste = liste.filter { $0.date >= von && $0.date <= bis }
        }
        return liste.prefix(art.contains(.latest) ? 1 : hoechstens).map(eintrag)
    }

    /// Nummer oder Name; der Name in der Liste kann vom Kontakt abweichen
    @MainActor private static func passt(_ e: CallHistory.Entry, _ p: INPerson) -> Bool {
        let nr = ChatModell.normal(p.personHandle?.value ?? "")
        if !nr.isEmpty, ChatModell.normal(e.number) == nr { return true }
        let name = p.displayName.trimmingCharacters(in: .whitespaces)
        return !name.isEmpty && e.title.localizedStandardContains(name)
    }

    @MainActor private static func eintrag(_ e: CallHistory.Entry) -> INCallRecord {
        let art: INCallRecordType = switch e.direction {
        case .missed: .missed
        case .incoming: .received
        case .outgoing: .outgoing
        }
        let wer = INPerson(personHandle: INPersonHandle(value: e.number, type: ChatModell.istAdresse(e.number) ? .unknown : .phoneNumber),
                           nameComponents: nil, displayName: e.title, image: nil, contactIdentifier: nil, customIdentifier: e.number)
        return INCallRecord(identifier: e.id.uuidString, dateCreated: e.date, caller: wer, callRecordType: art, callCapability: .audioCall,
                            callDuration: Double(e.duration), numberOfCalls: 1)
    }
}
