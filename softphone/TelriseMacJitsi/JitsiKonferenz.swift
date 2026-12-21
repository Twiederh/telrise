import EventKit
import Foundation

/// Kalender-Erweiterung „Jitsi-Meeting“: Im Kalender (Mac) unter „Ort“ → Videoanruf erscheint „Jitsi-Meeting“.
/// Die Erweiterung erzeugt einen zufälligen Raumnamen und trägt die URL in den Termin ein (Feld „URL“ und Notiz).
/// Server: Info.plist-Schlüssel TelriseJitsiURL (Standard https://jitsi.example.com).
final class JitsiKonferenz: EKVirtualConferenceProvider {
    private static let raumTyp = "jitsi"

    override func fetchAvailableRoomTypes() async throws -> [EKVirtualConferenceRoomTypeDescriptor] {
        [EKVirtualConferenceRoomTypeDescriptor(title: "Jitsi-Meeting", identifier: Self.raumTyp)]
    }

    override func fetchVirtualConference(identifier: EKVirtualConferenceRoomTypeIdentifier) async throws
        -> EKVirtualConferenceDescriptor {
        let basis = (Bundle.main.object(forInfoDictionaryKey: "TelriseJitsiURL") as? String)
            .flatMap { $0.isEmpty ? nil : $0 } ?? "https://jitsi.example.com"
        let raum = Self.raumName()
        guard let url = URL(string: basis.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/" + raum) else {
            throw CocoaError(.featureUnsupported)
        }
        return EKVirtualConferenceDescriptor(
            title: "Jitsi-Meeting",
            urlDescriptors: [EKVirtualConferenceURLDescriptor(title: "Jitsi", url: url)],
            conferenceDetails: "Teilnehmen: \(url.absoluteString)\nGäste warten, bis der Gastgeber den Raum betritt.")
    }

    /// Gut lesbar und nicht zu erraten: besprechung-<4 Wörter-Silben>-<8 Zeichen>.
    static func raumName() -> String {
        let zeichen = Array("abcdefghjkmnpqrstuvwxyz23456789")
        var rng = SystemRandomNumberGenerator()
        let teil = { (n: Int) in String((0..<n).map { _ in zeichen.randomElement(using: &rng)! }) }
        return "besprechung-\(teil(4))-\(teil(4))-\(teil(4))"
    }
}
