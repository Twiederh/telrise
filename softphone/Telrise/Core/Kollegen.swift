import SwiftUI

/// Besetztanzeige „Kollegen“ (telrise /client/v1/praesenz): Zustand jedes internen Anschlusses.
/// Gemeinsam für iOS und Mac. Präsenz kommt nie per Push, nur bei geöffneter App (Mac: Long-Poll `praesenz`).
enum KollegenZustand: String {
    case frei, klingelt, spricht, gehalten, termin, unbekannt

    init(api: String) { self = KollegenZustand(rawValue: api) ?? .unbekannt }

    var farbe: Color {
        switch self {
        case .frei: return .green
        case .klingelt: return .yellow
        case .spricht: return .red
        case .gehalten: return .orange
        case .termin: return .purple
        case .unbekannt: return .gray
        }
    }

    func text(bis: String?) -> String {
        switch self {
        case .frei: return L("frei")
        case .klingelt: return L("klingelt")
        case .spricht: return L("spricht")
        case .gehalten: return L("gehalten")
        case .termin: return (bis ?? "").isEmpty ? L("im Termin") : L("im Termin bis \(bis ?? "")")
        case .unbekannt: return L("Status unbekannt")
        }
    }
}

struct Kollege: Decodable, Identifiable, Equatable {
    var nummer: String
    var name: String
    var zustandText: String
    var ausgeblendet: Bool
    var bis: String?

    var id: String { nummer }
    var zustand: KollegenZustand { KollegenZustand(api: zustandText) }
    var anzeigename: String { name.isEmpty ? nummer : name }

    enum CodingKeys: String, CodingKey { case nummer, name, zustand, ausgeblendet, bis }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        if let s = try? c.decode(String.self, forKey: .nummer) { nummer = s }
        else { nummer = String((try? c.decode(Int.self, forKey: .nummer)) ?? 0) }
        name = (try? c.decode(String.self, forKey: .name)) ?? ""
        zustandText = (try? c.decode(String.self, forKey: .zustand)) ?? "unbekannt"
        ausgeblendet = (try? c.decode(Bool.self, forKey: .ausgeblendet)) ?? false
        bis = try? c.decode(String.self, forKey: .bis)
    }
}

struct PraesenzAntwort: Decodable {
    var stand: Int
    var heranholen: Bool
    var unsichtbar: Bool
    var unsichtbarFest: Bool
    var kollegen: [Kollege]

    enum CodingKeys: String, CodingKey {
        case stand, heranholen, unsichtbar, kollegen
        case unsichtbarFest = "unsichtbar_fest"
    }
}

@MainActor
final class KollegenModell: ObservableObject {
    static let shared = KollegenModell()

    @Published private(set) var kollegen: [Kollege] = []
    @Published private(set) var unsichtbar = false
    @Published private(set) var unsichtbarFest = false
    @Published private(set) var heranholen = false
    @Published private(set) var fehler: String?
    /// Stand der Besetztanzeige bei telrise (für den Long-Poll)
    private(set) var stand: Int?
    /// Menüfenster offen: nur dann fragt der Long-Poll nach der Präsenz und lädt die Liste neu
    var aktiv = false

    private var laedt = false

    func laden() {
        let ext = PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces)
        guard PhoneSettings.shared.hasTelrise, !ext.isEmpty, !laedt else { return }
        laedt = true
        Task { @MainActor in
            defer { laedt = false }
            do {
                übernehmen(try await ClientAPI.praesenz(ext: ext))
                fehler = nil
            } catch {
                fehler = error.localizedDescription
            }
        }
    }

    private func übernehmen(_ a: PraesenzAntwort) {
        stand = a.stand
        kollegen = a.kollegen
        unsichtbar = a.unsichtbar
        unsichtbarFest = a.unsichtbarFest
        heranholen = a.heranholen
    }

    func setUnsichtbar(_ an: Bool) {
        guard !unsichtbarFest else { return }
        let ext = PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces)
        let vorher = unsichtbar
        unsichtbar = an
        Task { @MainActor in
            do { try await ClientAPI.setUnsichtbar(ext: ext, an: an) } catch {
                unsichtbar = vorher
                fehler = error.localizedDescription
            }
            laden()
        }
    }

    func setAusgeblendet(_ k: Kollege, _ aus: Bool) {
        var neu = kollegen
        guard let i = neu.firstIndex(of: k) else { return }
        neu[i].ausgeblendet = aus
        speichern(neu)
    }

    /// `delta` -1 nach oben, +1 nach unten (in der vollen Liste, auch zwischen ausgeblendeten)
    func verschiebe(_ k: Kollege, _ delta: Int) {
        var neu = kollegen
        guard let i = neu.firstIndex(of: k), neu.indices.contains(i + delta) else { return }
        neu.swapAt(i, i + delta)
        speichern(neu)
    }

    /// Verschieben per Ziehen (iOS-Liste, `onMove`), in der vollen Liste
    func verschiebe(von: IndexSet, nach: Int) {
        var neu = kollegen
        neu.move(fromOffsets: von, toOffset: nach)
        speichern(neu)
    }

    private func speichern(_ neu: [Kollege]) {
        let ext = PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces)
        let vorher = kollegen
        kollegen = neu
        Task { @MainActor in
            do {
                try await ClientAPI.setAuswahl(ext: ext, aus: neu.filter(\.ausgeblendet).map(\.nummer),
                                               reihenfolge: neu.map(\.nummer))
            } catch {
                kollegen = vorher
                fehler = error.localizedDescription
            }
            laden()
        }
    }
}
