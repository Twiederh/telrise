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
    /// eigene Gruppe in der Liste, leer = keine
    var gruppe = ""

    var id: String { nummer }
    var zustand: KollegenZustand { KollegenZustand(api: zustandText) }
    var anzeigename: String { name.isEmpty ? nummer : name }

    enum CodingKeys: String, CodingKey { case nummer, name, zustand, ausgeblendet, bis, gruppe }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        if let s = try? c.decode(String.self, forKey: .nummer) { nummer = s }
        else { nummer = String((try? c.decode(Int.self, forKey: .nummer)) ?? 0) }
        name = (try? c.decode(String.self, forKey: .name)) ?? ""
        zustandText = (try? c.decode(String.self, forKey: .zustand)) ?? "unbekannt"
        ausgeblendet = (try? c.decode(Bool.self, forKey: .ausgeblendet)) ?? false
        bis = try? c.decode(String.self, forKey: .bis)
        gruppe = (try? c.decode(String.self, forKey: .gruppe)) ?? ""
    }
}

struct PraesenzAntwort: Decodable {
    var stand: Int
    var heranholen: Bool
    var unsichtbar: Bool
    var unsichtbarFest: Bool
    var kollegen: [Kollege]
    /// Namen in ihrer Reihenfolge; fehlt bei älterem telrise
    var gruppen: [String]?
    /// eigener Name der Liste, leer = „Kollegen“
    var titel: String?

    enum CodingKeys: String, CodingKey {
        case stand, heranholen, unsichtbar, kollegen, gruppen, titel
        case unsichtbarFest = "unsichtbar_fest"
    }
}

/// Abschnitt der Liste; name nil = es gibt keine Gruppen, leer = ohne Gruppe
struct KollegenGruppe: Identifiable {
    var name: String?
    var leute: [Kollege]
    var id: String { name ?? "-" }
    var titel: String { (name ?? "").isEmpty ? L("Ohne Gruppe") : name! }
}

/// Eingabe eines Gruppennamens: neue Gruppe für einen Kollegen oder umbenennen
enum GruppenEingabe: Equatable {
    case neu(Kollege), umbenennen(String)
}

@MainActor
final class KollegenModell: ObservableObject {
    static let shared = KollegenModell()

    @Published private(set) var kollegen: [Kollege] = []
    @Published private(set) var unsichtbar = false
    @Published private(set) var unsichtbarFest = false
    @Published private(set) var heranholen = false
    @Published private(set) var fehler: String?
    @Published private(set) var gruppen: [String] = []
    @Published private(set) var kannGruppen = false
    @Published private var eigenerTitel = UserDefaults.standard.string(forKey: "kollegenTitel") ?? ""
    /// zugeklappte Gruppen, nur auf diesem Gerät
    @Published private var zu = Set(UserDefaults.standard.stringArray(forKey: "kollegenZu") ?? [])

    var titel: String { eigenerTitel.isEmpty ? L("Kollegen") : eigenerTitel }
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
        gruppen = a.gruppen ?? []
        kannGruppen = a.gruppen != nil
        if let t = a.titel, t != eigenerTitel {
            eigenerTitel = t
            UserDefaults.standard.set(t, forKey: "kollegenTitel")
        }
    }

    /// Eintrag zu einer Nummer, wie der Chat sie schreibt (letzte 8 Ziffern); nil auch bei verborgenen Anschlüssen
    func kollege(_ nr: String) -> Kollege? { kollegen.first { ChatModell.normal($0.nummer) == nr } }

    // MARK: Gruppen

    func abschnitte(_ liste: [Kollege]) -> [KollegenGruppe] {
        guard !gruppen.isEmpty else { return liste.isEmpty ? [] : [KollegenGruppe(name: nil, leute: liste)] }
        return (gruppen + [""]).map { g in KollegenGruppe(name: g, leute: liste.filter { $0.gruppe == g }) }
            .filter { !$0.leute.isEmpty }
    }

    func offen(_ g: KollegenGruppe) -> Bool { g.name.map { !zu.contains($0) } ?? true }

    func umklappen(_ g: KollegenGruppe) {
        guard let n = g.name else { return }
        if zu.remove(n) == nil { zu.insert(n) }
        UserDefaults.standard.set(Array(zu), forKey: "kollegenZu")
    }

    func setGruppe(_ k: Kollege, _ gruppe: String) { gruppeSenden(["nummer": k.nummer, "gruppe": gruppe]) }

    /// leerer Name löst die Gruppe auf
    func umbenennen(_ gruppe: String, _ name: String) {
        if zu.remove(gruppe) != nil, !name.isEmpty { zu.insert(name) }
        gruppeSenden(["gruppe": gruppe, "name": name])
    }

    func gruppeVerschieben(_ gruppe: String, _ delta: Int) {
        guard let i = gruppen.firstIndex(of: gruppe), gruppen.indices.contains(i + delta) else { return }
        gruppen.swapAt(i, i + delta)
        gruppeSenden(["gruppen": gruppen])
    }

    func uebernehmen(_ e: GruppenEingabe, _ text: String) {
        let name = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return }
        switch e {
        case .neu(let k): setGruppe(k, name)
        case .umbenennen(let alt): if alt != name { umbenennen(alt, name) }
        }
    }

    private func gruppeSenden(_ werte: [String: Any]) {
        let ext = PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces)
        Task { @MainActor in
            var f: String?
            do { try await ClientAPI.setGruppe(ext: ext, werte: werte) } catch { f = error.localizedDescription }
            while laedt { try? await Task.sleep(for: .milliseconds(100)) }   // ein älterer Stand ist noch unterwegs
            laden()
            while laedt { try? await Task.sleep(for: .milliseconds(100)) }
            if let f { fehler = f }
        }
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

    /// `delta` -1 nach oben, +1 nach unten (in der vollen Liste, auch zwischen ausgeblendeten), nur in der eigenen Gruppe
    func verschiebe(_ k: Kollege, _ delta: Int) {
        var neu = kollegen
        guard let i = neu.firstIndex(of: k) else { return }
        let andere = neu.indices.filter { neu[$0].gruppe == k.gruppe && (delta < 0 ? $0 < i : $0 > i) }
        guard let j = delta < 0 ? andere.last : andere.first else { return }
        neu.swapAt(i, j)
        speichern(neu)
    }

    /// Verschieben per Ziehen (iOS-Liste, `onMove`) innerhalb eines Abschnitts der vollen Liste
    func verschiebe(in g: KollegenGruppe, von: IndexSet, nach: Int) {
        var leute = g.leute
        leute.move(fromOffsets: von, toOffset: nach)
        var neu = kollegen
        let plaetze = neu.indices.filter { i in g.leute.contains { $0.nummer == neu[i].nummer } }
        guard plaetze.count == leute.count else { return }
        for (i, k) in zip(plaetze, leute) { neu[i] = k }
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

/// Symbol vor einer Unterhaltung (iOS und Mac): Zustand des Kollegen, Gruppe oder Adresse draußen
struct ChatSymbol: View {
    let nummer: String
    @ObservedObject private var modell = KollegenModell.shared

    var body: some View {
        Group {
            if ChatModell.istGruppe(nummer) {
                Image(systemName: "person.2.fill").font(.caption).foregroundStyle(.secondary).accessibilityLabel("Gruppe")
            } else if ChatModell.istAdresse(nummer) {
                Image(systemName: "at").font(.caption).foregroundStyle(.secondary).accessibilityHidden(true)
            } else {
                let k = modell.kollege(nummer)
                let text = (k?.zustand ?? .unbekannt).text(bis: k?.bis)
                Circle().fill((k?.zustand ?? .unbekannt).farbe).frame(width: 10, height: 10)
                    .help(Text(verbatim: text)).accessibilityElement().accessibilityLabel(Text(verbatim: text))
            }
        }
        .frame(width: 22)
    }
}

/// Menüpunkte „Gruppe“ zu einem Kollegen (iOS und Mac)
struct GruppenWahl: View {
    let kollege: Kollege
    @Binding var eingabe: GruppenEingabe?
    @ObservedObject private var modell = KollegenModell.shared

    var body: some View {
        ForEach(modell.gruppen, id: \.self) { g in
            Button { modell.setGruppe(kollege, g) } label: {
                if g == kollege.gruppe { Label { Text(verbatim: g) } icon: { Image(systemName: "checkmark") } } else { Text(verbatim: g) }
            }
        }
        if !kollege.gruppe.isEmpty { Button("Aus der Gruppe nehmen") { modell.setGruppe(kollege, "") } }
        Divider()
        Button("Neue Gruppe …") { eingabe = .neu(kollege) }
    }
}

/// Überschrift einer Gruppe: antippen klappt auf und zu, beim Bearbeiten mit Menü
struct GruppenKopf: View {
    let gruppe: KollegenGruppe
    let bearbeiten: Bool
    @Binding var eingabe: GruppenEingabe?
    @ObservedObject private var modell = KollegenModell.shared

    var body: some View {
        HStack(spacing: 8) {
            Button { withAnimation { modell.umklappen(gruppe) } } label: {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.right").rotationEffect(.degrees(modell.offen(gruppe) ? 90 : 0)).font(.caption2)
                    Text(verbatim: gruppe.titel).fontWeight(.semibold).lineLimit(1)
                    Text(verbatim: "\(gruppe.leute.count)").foregroundStyle(.secondary)
                    Spacer(minLength: 4)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityValue(modell.offen(gruppe) ? L("aufgeklappt") : L("zugeklappt"))
            if bearbeiten, let n = gruppe.name, !n.isEmpty {
                Menu { menue(n) } label: { Image(systemName: "ellipsis.circle") }
                    .fixedSize().accessibilityLabel("Gruppe bearbeiten")
            }
        }
        .contextMenu { if let n = gruppe.name, !n.isEmpty { menue(n) } }
    }

    @ViewBuilder private func menue(_ n: String) -> some View {
        Button("Umbenennen …") { eingabe = .umbenennen(n) }
        if modell.gruppen.first != n { Button("Nach oben") { modell.gruppeVerschieben(n, -1) } }
        if modell.gruppen.last != n { Button("Nach unten") { modell.gruppeVerschieben(n, 1) } }
        Button("Gruppe auflösen", role: .destructive) { modell.umbenennen(n, "") }
    }
}
