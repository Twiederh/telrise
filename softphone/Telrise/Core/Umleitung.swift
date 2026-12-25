import SwiftUI

/// Rufumleitung der eigenen Nummer (telrise /client/v1/umleitung), Felder oben bei „Anrufe“: immer und nach Zeit (niemand nimmt ab).
/// Gespeichert ist sie nur in telrise, derselbe Stand wie auf der Benutzerseite; solange die Liste offen ist, fragt die App alle 5 s nach.
/// Gemeinsam für iOS und Mac. Gibt es sie nicht (Anlage mit CME, ältere telrise), bleiben die Felder weg.
struct UmleitungStand: Decodable, Equatable {
    /// "" = aus, "voicemail", "ki", "assistenz" oder eine Rufnummer
    var immer: String
    var keine: String
    /// Namen interner Ziele
    var immerName: String
    var keineName: String
    /// so lange klingelt es vor „keine“
    var sekunden: Int
    var ki: Bool
    var voicemail: Bool
    var assistenz: Bool
    /// Assistenz: wer annehmen kann, je mit Schalter (fehlt bei telrise vor dem 25.12.2026)
    var assistenten: [Assistent]?

    struct Assistent: Decodable, Equatable, Identifiable {
        /// "ki" = KI-Assistent, sonst Nummer der Person
        var nummer: String
        var name: String
        var an: Bool
        var id: String { nummer }
    }

    enum CodingKeys: String, CodingKey {
        case immer, keine, sekunden, ki, voicemail, assistenz, assistenten
        case immerName = "immer_name", keineName = "keine_name"
    }
}

@MainActor
final class UmleitungModell: ObservableObject {
    static let shared = UmleitungModell()

    enum Art: String, CaseIterable { case immer, keine }

    static let feste = ["", "voicemail", "ki", "assistenz"]

    @Published private(set) var stand: UmleitungStand?
    @Published private(set) var fehler: String?
    @Published private(set) var laeuft = false
    /// „Rufnummer“ gewählt, aber noch keine gespeichert
    @Published private(set) var eingabe: Set<Art> = []
    @Published var nummern: [Art: String] = [:]
    /// Mac: Menüfenster offen
    var offen = false

    private var ext: String { PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces) }
    private var geladenFuer = ""
    private var lauf = 0          // Antworten auf Abfragen von vor einer Änderung gelten nicht mehr

    func ziel(_ a: Art) -> String { (a == .immer ? stand?.immer : stand?.keine) ?? "" }
    func name(_ a: Art) -> String { (a == .immer ? stand?.immerName : stand?.keineName) ?? "" }

    /// Auswahl wie `ziel`, eine Rufnummer als "nummer"
    func wahl(_ a: Art) -> String {
        eingabe.contains(a) || !Self.feste.contains(ziel(a)) ? "nummer" : ziel(a)
    }

    func verfolgen() async {
        while !Task.isCancelled {
            #if os(iOS)
            let sichtbar = UIApplication.shared.applicationState == .active
            #else
            let sichtbar = offen
            #endif
            if sichtbar { laden() }
            try? await Task.sleep(for: .seconds(5))
        }
    }

    func laden() {
        if ext != geladenFuer { stand = nil; eingabe = []; nummern = [:]; fehler = nil }
        guard PhoneSettings.shared.hasTelrise, !ext.isEmpty, !laeuft else { return }
        let fuer = ext, meiner = lauf
        Task { @MainActor in
            guard let s = try? await ClientAPI.umleitung(ext: fuer), fuer == ext, meiner == lauf else { return }
            geladenFuer = fuer
            übernehmen(s)
        }
    }

    private func übernehmen(_ s: UmleitungStand) {
        guard s != stand else { return }        // sonst wäre eine angefangene Eingabe weg
        let vorher = stand
        stand = s
        for a in Art.allCases where !eingabe.contains(a) {
            let neu = ziel(a), alt = a == .immer ? vorher?.immer : vorher?.keine
            if neu != alt { nummern[a] = Self.feste.contains(neu) ? "" : neu }
        }
    }

    func waehlen(_ a: Art, _ w: String) {
        fehler = nil
        if w == "nummer" { eingabe.insert(a) } else { setzen([a.rawValue: w], a) }
    }

    func nummerSetzen(_ a: Art) {
        let n = (nummern[a] ?? "").trimmingCharacters(in: .whitespaces)
        if !n.isEmpty { setzen([a.rawValue: n], a) }
    }

    func schalten(_ a: UmleitungStand.Assistent, _ an: Bool) { setzen([an ? "assistent_an" : "assistent_aus": a.nummer], nil) }

    func sekundenSetzen(_ s: Int) { setzen(["sekunden": s], nil) }

    private func setzen(_ werte: [String: Any], _ a: Art?) {
        guard !laeuft else { return }
        laeuft = true
        lauf += 1
        let fuer = ext
        Task { @MainActor in
            defer { laeuft = false }
            do {
                let s = try await ClientAPI.setUmleitung(ext: fuer, werte: werte)
                if let a { eingabe.remove(a); nummern[a] = "" }
                fehler = nil
                stand = s
                if let a, !Self.feste.contains(ziel(a)) { nummern[a] = ziel(a) }
            } catch {
                fehler = error.localizedDescription
            }
        }
    }
}

/// Je Art eine Auswahl: aus, Sprachbox, Assistenz (nur wenn vorhanden), Rufnummer; bei „Nach Zeit“ dazu die Sekunden. Bei
/// Assistenz darunter Schalter für den KI-Assistenten und jede Person
struct UmleitungFeld: View {
    @ObservedObject private var modell = UmleitungModell.shared
    @FocusState private var fokus: UmleitungModell.Art?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let s = modell.stand {
                zeile(.immer, s)
                zeile(.keine, s)
                if let alle = s.assistenten, s.immer == "assistenz" || s.keine == "assistenz" {
                    ForEach(alle) { a in
                        Toggle(isOn: Binding(get: { a.an }, set: { modell.schalten(a, $0) })) {
                            if a.nummer == "ki" { Text("KI-Assistent") } else { Text(verbatim: a.name) }
                        }
                        #if os(macOS)
                        .toggleStyle(.checkbox)
                        #endif
                        .padding(.leading, 24)
                    }
                    .disabled(modell.laeuft)
                }
                if let f = modell.fehler {
                    Text(f).font(.caption).foregroundStyle(.red).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .task { await modell.verfolgen() }
    }

    @ViewBuilder private func zeile(_ a: UmleitungModell.Art, _ s: UmleitungStand) -> some View {
        let ziel = modell.ziel(a), farbe = ziel.isEmpty ? Color.secondary : Color.orange
        HStack(spacing: 6) {
            if a == .immer {
                Label("Rufumleitung", systemImage: "arrow.turn.up.right").foregroundStyle(farbe)
            } else {
                Label("Nach Zeit", systemImage: "timer").foregroundStyle(farbe)
            }
            Spacer(minLength: 4)
            if a == .keine {
                Picker("Sekunden", selection: Binding(get: { s.sekunden }, set: { modell.sekundenSetzen($0) })) {
                    ForEach(Set([5, 10, 15, 20, 25, 30, 45, 60, 90, 120, s.sekunden]).sorted(), id: \.self) { n in
                        Text("\(n) s").tag(n)
                    }
                }
                .pickerStyle(.menu).labelsHidden().fixedSize()
            }
            Picker("Rufumleitung", selection: Binding(get: { modell.wahl(a) }, set: { w in
                modell.waehlen(a, w)
                if w == "nummer" { fokus = a }
            })) {
                Text("Aus").tag("")
                if s.voicemail || ziel == "voicemail" { Text("Sprachbox").tag("voicemail") }
                if s.ki && s.assistenten == nil || ziel == "ki" { Text("KI-Assistent").tag("ki") }
                if s.assistenz || ziel == "assistenz" { Text("Assistenz").tag("assistenz") }
                Text("Rufnummer").tag("nummer")
            }
            .pickerStyle(.menu).labelsHidden().fixedSize()
        }
        .disabled(modell.laeuft)
        if modell.wahl(a) == "nummer" {
            let nummer = modell.nummern[a] ?? ""
            HStack(spacing: 8) {
                TextField("Rufnummer", text: Binding(get: { nummer }, set: { modell.nummern[a] = $0 }))
                    .textFieldStyle(.roundedBorder)
                    .focused($fokus, equals: a)
                    .onSubmit { modell.nummerSetzen(a) }
                    #if os(iOS)
                    .keyboardType(.phonePad)
                    #endif
                Button("Umleiten") { fokus = nil; modell.nummerSetzen(a) }
                    .disabled(modell.laeuft || nummer.trimmingCharacters(in: .whitespaces).isEmpty || nummer == ziel)
            }
            if !modell.name(a).isEmpty, nummer == ziel {
                Text(modell.name(a)).font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}
