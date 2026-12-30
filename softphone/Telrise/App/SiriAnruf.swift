import Intents
import UIKit

/// „Ruf … mit Telrise an“: Siri fragt hier nach, wen sie anrufen soll (Kontakte und Kollegen), das Wählen übernimmt CallRouter.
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
