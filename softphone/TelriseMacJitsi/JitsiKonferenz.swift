import EventKit
import Foundation

/// Kalender-Erweiterung: Im Kalender (Mac) stehen unter „Ort“ → Videoanruf die freigegebenen Räume der Audio- und Videobrücke und
/// „Jitsi-Meeting“. Räume und Jitsi-Adresse kommen von telrise (/client/v1/reservierung), der Zugang von der App (KalenderZugang).
/// Der Kalender nennt der Erweiterung die Zeit des Termins nicht: Die Reservierung ist offen, telrise liest die Zeit aus dem dort
/// verbundenen Kalender und ruft zum Beginn an (reservierung.py).
/// Webinar: Was hier zurückgeht, lesen alle Eingeladenen, deshalb nur der Link für Teilnehmer. Wer einlädt, bekommt seinen Moderator-Link
/// von telrise per Mail; Co-Moderatoren wählt er in Telrise, weil der Kalender der Erweiterung die Eingeladenen nicht nennt.
final class JitsiKonferenz: EKVirtualConferenceProvider {
    private struct Raum: Decodable { var art: String; var nummer: String; var name: String; var webinar: Bool? }
    private struct Raeume: Decodable { var jitsi: String; var raeume: [Raum] }
    private struct Weg: Decodable { var titel: String; var url: String }
    private struct Reservierung: Decodable { var titel: String; var wege: [Weg]; var text: String }
    private struct Fehler: Decodable { var error: String? }
    private static let jitsiKey = "jitsi"

    override func fetchAvailableRoomTypes() async throws -> [EKVirtualConferenceRoomTypeDescriptor] {
        let r = try await Self.abrufen(Raeume.self)
        UserDefaults.standard.set(r.jitsi, forKey: Self.jitsiKey)
        var typen = r.raeume.map {
            EKVirtualConferenceRoomTypeDescriptor(title: "\($0.name) (\($0.webinar == true ? L("Webinar") : $0.art == "video" ? L("Videokonferenz") : L("Telefonkonferenz")))",
                                                  identifier: "raum:" + $0.nummer)
        }
        if !r.jitsi.isEmpty { typen.append(EKVirtualConferenceRoomTypeDescriptor(title: "Jitsi-Meeting", identifier: Self.jitsiKey)) }
        return typen
    }

    override func fetchVirtualConference(identifier: EKVirtualConferenceRoomTypeIdentifier) async throws
        -> EKVirtualConferenceDescriptor {
        if identifier == Self.jitsiKey { return try await jitsi() }
        let r = try await Self.abrufen(Reservierung.self, raum: String(identifier.dropFirst("raum:".count)))
        let wege = r.wege.compactMap { w in URL(string: w.url).map { EKVirtualConferenceURLDescriptor(title: w.titel, url: $0) } }
        guard !wege.isEmpty else { throw Self.fehler(L("Der Raum hat keine Einwahl.")) }
        return EKVirtualConferenceDescriptor(title: r.titel, urlDescriptors: wege, conferenceDetails: r.text)
    }

    private func jitsi() async throws -> EKVirtualConferenceDescriptor {
        var basis = UserDefaults.standard.string(forKey: Self.jitsiKey) ?? ""
        if basis.isEmpty { basis = try await Self.abrufen(Raeume.self).jitsi }
        guard !basis.isEmpty, let url = URL(string: basis.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/" + Self.raumName()) else {
            throw Self.fehler(L("In Telrise ist kein Jitsi-Server eingerichtet."))
        }
        return EKVirtualConferenceDescriptor(
            title: "Jitsi-Meeting",
            urlDescriptors: [EKVirtualConferenceURLDescriptor(title: "Jitsi", url: url)],
            conferenceDetails: L("Teilnehmen: \(url.absoluteString)\nGäste warten, bis der Gastgeber den Raum betritt."))
    }

    private static func fehler(_ text: String) -> NSError {
        NSError(domain: "Telrise", code: 1, userInfo: [NSLocalizedDescriptionKey: text])
    }

    /// Hauptserver, sonst der Zweitserver (Redundanz). Welcher beim Abrufen der Räume geantwortet hat, kommt beim Reservieren zuerst dran.
    private static let zweitKey = "zweitZuerst"
    private static func abrufen<T: Decodable>(_ typ: T.Type, raum: String? = nil) async throws -> T {
        guard let z = KalenderZugang.lesen() else { throw fehler(L("Bitte zuerst Telrise Softphone auf diesem Mac einrichten.")) }
        guard let zweit = z.zweit, !zweit.isEmpty else { return try await abrufen(typ, basis: z.url, raum: raum, frist: 10) }
        let zuerst = raum != nil && UserDefaults.standard.bool(forKey: zweitKey)
        do {
            let r = try await abrufen(typ, basis: zuerst ? zweit : z.url, raum: raum, frist: raum == nil ? 4 : 10)
            if raum == nil { UserDefaults.standard.set(false, forKey: zweitKey) }
            return r
        } catch is URLError {
            let r = try await abrufen(typ, basis: zuerst ? z.url : zweit, raum: raum, frist: 10)
            if raum == nil { UserDefaults.standard.set(true, forKey: zweitKey) }
            return r
        }
    }

    /// GET Räume, mit raum: POST Reservierung
    private static func abrufen<T: Decodable>(_ typ: T.Type, basis adresse: String, raum: String?, frist: TimeInterval) async throws -> T {
        guard let z = KalenderZugang.lesen(), !z.url.isEmpty, !z.schluessel.isEmpty else {
            throw fehler(L("Bitte zuerst Telrise Softphone auf diesem Mac einrichten."))
        }
        var basis = adresse
        if !basis.lowercased().hasPrefix("http") { basis = "https://" + basis }
        while basis.hasSuffix("/") { basis.removeLast() }
        guard var c = URLComponents(string: basis + "/client/v1/reservierung") else { throw fehler(L("Die Adresse von Telrise ist ungültig.")) }
        c.queryItems = [URLQueryItem(name: "device", value: z.geraet)]
        guard let url = c.url else { throw fehler(L("Die Adresse von Telrise ist ungültig.")) }
        var q = URLRequest(url: url, timeoutInterval: frist)
        q.setValue("Bearer \(z.schluessel)", forHTTPHeaderField: "Authorization")
        q.setValue(z.geheim, forHTTPHeaderField: "X-Telrise-Geheim")
        if let raum {
            q.httpMethod = "POST"
            q.setValue("application/json", forHTTPHeaderField: "Content-Type")
            q.httpBody = try JSONEncoder().encode(["raum": raum])
        }
        let (daten, antwort) = try await URLSession.shared.data(for: q)
        guard (antwort as? HTTPURLResponse)?.statusCode == 200 else {
            throw fehler((try? JSONDecoder().decode(Fehler.self, from: daten))?.error ?? L("Telrise antwortet nicht wie erwartet."))
        }
        return try JSONDecoder().decode(T.self, from: daten)
    }

    /// Gut lesbar und nicht zu erraten: besprechung-<4 Wörter-Silben>-<8 Zeichen>.
    static func raumName() -> String {
        let zeichen = Array("abcdefghjkmnpqrstuvwxyz23456789")
        var rng = SystemRandomNumberGenerator()
        let teil = { (n: Int) in String((0..<n).map { _ in zeichen.randomElement(using: &rng)! }) }
        return "besprechung-\(teil(4))-\(teil(4))-\(teil(4))"
    }
}
