import Foundation

/// Chat intern (telrise /client/v1/chat…): kurze Textnachrichten zwischen internen Anschlüssen.
/// Gemeinsam für iOS und Mac. Alles gehört zur Anschlussnummer; Änderungen meldet telrise im Long-Poll
/// (`type: "chat"`, ohne Text), die App holt dann `seit=<stand>`. Der Text steht nie im Protokoll.
struct ChatNachricht: Decodable, Identifiable, Equatable {
    var id: Int
    var von: String
    var an: String
    var text: String
    var zeit: Double
    var zugestellt: Double?
    var gelesen: Double?
    /// Grund, warum die Nachricht nicht ankam (nur bei Adressen draußen)
    var fehler: String?
    /// Wer in einer Gruppe geschrieben hat (`von` ist dann die Gruppe)
    var autor: String?

    enum CodingKeys: String, CodingKey { case id, von, an, text, zeit, zugestellt, gelesen, fehler, autor }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        von = ChatModell.normal(Self.nummer(c, .von))
        an = ChatModell.normal(Self.nummer(c, .an))
        text = (try? c.decode(String.self, forKey: .text)) ?? ""
        zeit = (try? c.decode(Double.self, forKey: .zeit)) ?? 0
        zugestellt = try? c.decode(Double.self, forKey: .zugestellt)
        gelesen = try? c.decode(Double.self, forKey: .gelesen)
        fehler = (try? c.decode(String.self, forKey: .fehler)).flatMap { $0.isEmpty ? nil : $0 }
        autor = (try? c.decode(String.self, forKey: .autor)).map(ChatModell.normal)
    }

    private static func nummer(_ c: KeyedDecodingContainer<CodingKeys>, _ k: CodingKeys) -> String {
        if let s = try? c.decode(String.self, forKey: k) { return s }
        return String((try? c.decode(Int.self, forKey: k)) ?? 0)
    }

    var datum: Date { Date(timeIntervalSince1970: zeit) }
}

/// Unterhaltung im Papierkorb: alle Nachrichten bis zu dieser id
struct ChatKorb: Decodable, Equatable {
    var bis: Int
    var zeit: Double?
}

/// Gruppe aus internen Anschlüssen; `id` steht in den Nachrichten an der Stelle der Nummer
struct ChatGruppe: Decodable, Identifiable, Equatable {
    var id: String
    var name: String
    /// Nummern wie in den Nachrichten (letzte 8 Ziffern), auch die eigene
    var mitglieder: [String]
}

struct ChatAntwort: Decodable {
    /// Gruppen, in denen diese Nummer Mitglied ist, immer vollständig; fehlt bei älterem telrise
    var gruppen: [ChatGruppe]?
    /// Papierkorb und endgültig Gelöschtes je Gegenüber, immer vollständig; fehlt bei älterem telrise
    var papierkorb: [String: ChatKorb]?
    var weg: [String: Int]
    /// eigene Nummer, wie der Server sie vergleicht (letzte 8 Ziffern); fehlt bei älterem telrise
    var ich: String?
    var stand: Int
    var nachrichten: [ChatNachricht]
    var mehr: Bool
    var namen: [String: String]

    enum CodingKeys: String, CodingKey { case ich, stand, nachrichten, mehr, namen, papierkorb, weg, gruppen }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        ich = try? c.decode(String.self, forKey: .ich)
        stand = try c.decode(Int.self, forKey: .stand)
        nachrichten = (try? c.decode([ChatNachricht].self, forKey: .nachrichten)) ?? []
        mehr = (try? c.decode(Bool.self, forKey: .mehr)) ?? false
        namen = (try? c.decode([String: String].self, forKey: .namen)) ?? [:]
        papierkorb = try? c.decode([String: ChatKorb].self, forKey: .papierkorb)
        gruppen = try? c.decode([ChatGruppe].self, forKey: .gruppen)
        weg = (try? c.decode([String: Int].self, forKey: .weg)) ?? [:]
    }
}

struct ChatZiel: Decodable, Identifiable, Equatable {
    /// Kennung wie in den Nachrichten (letzte 8 Ziffern)
    var nummer: String
    /// Rufnummer der Anlage zum Anzeigen (älteres telrise: wie `nummer`)
    var anzeige: String
    var name: String
    var id: String { nummer }
    var anzeigename: String { name.isEmpty ? anzeige : name }

    enum CodingKeys: String, CodingKey { case nummer, anzeige, name }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        let roh = try c.decode(String.self, forKey: .nummer)
        nummer = ChatModell.normal(roh)
        anzeige = (try? c.decode(String.self, forKey: .anzeige)).flatMap { $0.isEmpty ? nil : $0 } ?? roh
        name = (try? c.decode(String.self, forKey: .name)) ?? ""
    }
}

struct Unterhaltung: Identifiable, Equatable {
    var nummer: String
    var name: String
    /// Rufnummer zum Anzeigen (aus `ziele`, sonst die Kennung)
    var anzeige: String
    /// nil: Gruppe, in der noch nichts geschrieben wurde
    var letzte: ChatNachricht?
    var ungelesen: Int
    var id: String { nummer }
    var anzeigename: String { name.isEmpty ? anzeige : name }
}

enum ChatStatus { case gesendet, zugestellt, gelesen, fehler }

extension ChatNachricht {
    var status: ChatStatus { fehler != nil ? .fehler : gelesen != nil ? .gelesen : (zugestellt != nil ? .zugestellt : .gesendet) }
}

extension ClientAPI {
    private struct ChatSendeAntwort: Decodable { var nachricht: ChatNachricht }
    struct ChatZieleAntwort: Decodable {
        var ziele: [ChatZiel]
        /// Eigene Adresse für Nachrichten nach draußen: fehlt = XMPP aus, leer = keine Adresse für diese Nummer
        var adressen: String?
    }
    private struct ChatOk: Decodable { var ok: Bool? }

    static func chat(ext: String, seit: Int) async throws -> ChatAntwort {
        try await load(try request("/client/v1/chat", query: ["ext": ext, "seit": String(seit), "adressen": "1", "gruppen": "1"]), as: ChatAntwort.self)
    }

    static func chatSenden(ext: String, an: String, text: String, device: String) async throws -> ChatNachricht {
        try await load(try request("/client/v1/chat", method: "POST",
                                   body: ["ext": ext, "an": an, "text": text, "device": device]),
                       as: ChatSendeAntwort.self).nachricht
    }

    static func chatGelesen(ext: String, mit: String, bis: Int) async throws {
        _ = try await load(try request("/client/v1/chat/gelesen", method: "POST",
                                       body: ["ext": ext, "mit": mit, "bis": bis]), as: ChatOk.self)
    }

    static func chatLoeschen(ext: String, mit: String, aktion: ChatModell.LoeschAktion, bis: Int) async throws {
        _ = try await load(try request("/client/v1/chat/loeschen", method: "POST",
                                       body: ["ext": ext, "mit": mit, "aktion": aktion.rawValue, "bis": bis]), as: ChatOk.self)
    }

    private struct ChatGruppeAntwort: Decodable { var gruppe: ChatGruppe }

    /// id nil = neue Gruppe
    static func chatGruppe(ext: String, id: String?, name: String, mitglieder: [String]) async throws -> ChatGruppe {
        var b: [String: Any] = ["ext": ext, "name": name, "mitglieder": mitglieder]
        if let id { b["id"] = id }
        return try await load(try request("/client/v1/chat/gruppe", method: "POST", body: b), as: ChatGruppeAntwort.self).gruppe
    }

    static func chatGruppeVerlassen(ext: String, id: String) async throws {
        _ = try await load(try request("/client/v1/chat/gruppe", method: "POST",
                                       body: ["ext": ext, "id": id, "verlassen": true]), as: ChatOk.self)
    }

    static func chatZiele(ext: String) async throws -> ChatZieleAntwort {
        try await load(try request("/client/v1/chat/ziele", query: ["ext": ext]), as: ChatZieleAntwort.self)
    }
}

@MainActor
final class ChatModell: ObservableObject {
    static let shared = ChatModell()
    static let maxZeichen = 2000

    /// Wie `praesenz.normal` in telrise: nur Ziffern, davon die letzten 8. Der Server speichert und liefert
    /// Nummern in dieser Form; mit CME ist die eigene Nummer aber die volle DN (+49…). Verglichen wird deshalb
    /// immer nur diese Form, auch bei Einsprüngen aus Kollegen, Anrufliste und Mitteilung.
    /// Adressen draußen (`name@domain`) bleiben ganz, klein geschrieben und ohne Schema und Ressource.
    nonisolated static func normal(_ nr: String) -> String {
        if istAdresse(nr) {
            var a = nr.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            for schema in ["xmpp:", "sips:", "sip:"] where a.hasPrefix(schema) { a.removeFirst(schema.count); break }
            return String(a.prefix { !"/;?".contains($0) })
        }
        return String(String(nr.unicodeScalars.filter { ("0"..."9").contains($0) }).suffix(8))
    }

    /// Adresse draußen oder Gruppe (beides keine Nummer)
    nonisolated static func istAdresse(_ nr: String) -> Bool { nr.contains("@") }
    nonisolated static func istGruppe(_ nr: String) -> Bool { nr.hasSuffix("@gruppe.telrise") }

    /// `name@domain` mit Punkt in der Domain, ohne Leerzeichen; genauer prüft der Server
    nonisolated static func gueltigeAdresse(_ nr: String) -> Bool {
        let t = normal(nr).split(separator: "@", omittingEmptySubsequences: false)
        return t.count == 2 && !t[0].isEmpty && t[1].contains(".") && !t[1].hasPrefix(".") && !t[1].hasSuffix(".")
            && !t.contains { $0.contains(where: \.isWhitespace) }
    }

    /// Eigene Adresse für Nachrichten nach draußen: nil = gibt es nicht, leer = für diese Nummer keine eingetragen
    @Published private(set) var eigeneAdresse: String?

    /// Modul bei telrise eingeschaltet (`info.chat`); fehlt das Feld (älteres telrise): aus
    @Published private(set) var an = false
    @Published private(set) var nachrichtenListe: [ChatNachricht] = []
    @Published private(set) var ziele: [ChatZiel] = []
    /// Fehler beim Laden der Nachrichten (der Beobachter versucht es danach erneut)
    @Published private(set) var fehler: String?
    /// Fehler beim Senden (400/429-Texte des Servers); nur das nächste Senden oder neuer Text löscht ihn
    @Published private(set) var sendeFehler: String?
    @Published private(set) var zieleFehler: String?
    @Published private(set) var sendet = false
    /// Menü offen: nur dann zählt eine offene Unterhaltung als „gerade gelesen“
    var aktiv = false
    /// Nummer der gerade geöffneten Unterhaltung (normalisiert, siehe `normal`)
    @Published var offen: String?

    /// Unterhaltung öffnen; jede Nummer (auch +49…, 0049…) wird erst normalisiert
    func oeffnen(_ nr: String) {
        let n = Self.normal(nr)
        offen = n.isEmpty ? nil : n
    }

    /// Neue fremde Nachrichten, egal wer das Laden angestoßen hat (Mac: Mitteilung). Beim ersten Laden die noch
    /// ungelesenen, je Absender nur die letzte.
    var beiNeuen: (([ChatNachricht]) -> Void)?

    /// Gruppen dieser Nummer; nil = telrise kennt keine Gruppen
    @Published private(set) var gruppen: [ChatGruppe]?
    /// Fehler beim Speichern oder Verlassen einer Gruppe
    @Published var gruppenFehler: String?

    enum LoeschAktion: String { case papierkorb, zurueck, endgueltig }
    /// telrise kann Unterhaltungen löschen (ab 20.12.2026)
    @Published private(set) var kannLoeschen = false
    /// Nachrichten im Papierkorb; nicht in `nachrichtenListe`
    @Published private var korbListe: [ChatNachricht] = []
    private var korb: [String: ChatKorb] = [:]
    private var weg: [String: Int] = [:]

    private var nachrichtenNachId: [Int: ChatNachricht] = [:]
    private var namen: [String: String] = [:]
    private var stand: Int?
    /// eigene Nummer normalisiert (vom Server `ich`, sonst aus der Einstellung)
    private var meineNummer = ""
    /// Rohwert der Einstellung, zu dem die gespeicherten Nachrichten gehören (Wechsel = alles neu)
    private var meinExt = ""
    private var laeuft = false
    private var nochmal = false

    private var ext: String { PhoneSettings.shared.extensionNumber.trimmingCharacters(in: .whitespaces) }

    func setAn(_ neu: Bool) {
        guard neu != an else { return }
        an = neu
        if neu { Task { await aktualisieren(); await zieleLaden() } } else { zuruecksetzen() }
    }

    private func zuruecksetzen() {
        korb = [:]; weg = [:]; korbListe = []; kannLoeschen = false; gruppen = nil; gruppenFehler = nil
        nachrichtenNachId = [:]; nachrichtenListe = []; namen = [:]; stand = nil; ziele = []; eigeneAdresse = nil; fehler = nil; sendeFehler = nil; zieleFehler = nil
    }

    // MARK: Ableitungen

    private func gegenueber(_ m: ChatNachricht) -> String { m.von == meineNummer ? m.an : m.von }
    /// Nummer, Adresse oder Gruppe, mit der die Nachricht ausgetauscht wurde
    func partner(_ m: ChatNachricht) -> String { gegenueber(m) }
    func eingegangen(_ m: ChatNachricht) -> Bool { m.von != meineNummer }

    /// Gelöschte Nachrichten aus allen Ansichten und Zählern heraushalten
    private func listenNeu() {
        let alle = nachrichtenNachId.values.sorted { $0.id < $1.id }.filter { $0.id > weg[gegenueber($0)] ?? 0 }
        nachrichtenListe = alle.filter { $0.id > korb[gegenueber($0)]?.bis ?? 0 }
        korbListe = alle.filter { $0.id <= korb[gegenueber($0)]?.bis ?? 0 }
    }

    var unterhaltungen: [Unterhaltung] { leereGruppen + gruppiert(nachrichtenListe) }

    /// Neue Gruppen ohne Nachrichten stehen oben; was im Papierkorb liegt oder gelöscht ist, zählt nicht als neu
    private var leereGruppen: [Unterhaltung] {
        guard let gruppen, !gruppen.isEmpty else { return [] }
        let benutzt = Set(nachrichtenNachId.values.map(gegenueber)).union(korb.keys).union(weg.keys)
        return gruppen.filter { !benutzt.contains($0.id) }
            .map { Unterhaltung(nummer: $0.id, name: $0.name, anzeige: anzeige(von: $0.id), letzte: nil, ungelesen: 0) }
    }
    var papierkorb: [Unterhaltung] { gruppiert(korbListe) }

    private func gruppiert(_ quelle: [ChatNachricht]) -> [Unterhaltung] {
        var je: [String: [ChatNachricht]] = [:]
        for m in quelle { je[gegenueber(m), default: []].append(m) }
        return je.compactMap { nr, liste in
            guard let letzte = liste.max(by: { $0.id < $1.id }) else { return nil }
            let ungelesen = liste.filter { $0.an == meineNummer && $0.gelesen == nil }.count
            return Unterhaltung(nummer: nr, name: name(von: nr), anzeige: anzeige(von: nr), letzte: letzte, ungelesen: ungelesen)
        }.sorted { ($0.letzte?.id ?? 0) > ($1.letzte?.id ?? 0) }
    }

    var ungelesenGesamt: Int { nachrichtenListe.filter { $0.an == meineNummer && $0.gelesen == nil }.count }

    func nachrichten(mit nr: String) -> [ChatNachricht] {
        let n = Self.normal(nr)
        return nachrichtenListe.filter { gegenueber($0) == n }
    }

    func name(von nr: String) -> String {
        let k = Self.normal(nr)
        if let n = namen[k], !n.isEmpty { return n }
        if let z = ziele.first(where: { $0.nummer == k }), !z.name.isEmpty { return z.name }
        return ""
    }

    /// Name eines Teilnehmers, sonst seine Nummer
    func titel(von nr: String) -> String {
        let n = name(von: nr)
        return n.isEmpty ? anzeige(von: nr) : n
    }

    func gruppe(_ nr: String) -> ChatGruppe? { gruppen?.first { $0.id == nr } }

    /// Chat mit einem Kollegen, aus dem sich eine Gruppe machen lässt (keine Adresse draußen, telrise kennt Gruppen)
    func kannErweitern(_ nr: String) -> Bool { gruppen != nil && !Self.istAdresse(nr) && hatZiel(nr) }

    /// Text einer Zeile in Listen und Mitteilungen: in Gruppen mit dem Namen davor
    func vorschau(_ m: ChatNachricht) -> String { m.autor.map { "\(titel(von: $0)): \(m.text)" } ?? m.text }

    func vorschau(_ u: Unterhaltung) -> String { u.letzte.map(vorschau) ?? u.anzeige }

    /// Mitglieder zur Auswahl: Anschlüsse mit App, dazu wer schon in der Gruppe ist
    func auswahl(fuer g: ChatGruppe?) -> [(nummer: String, name: String)] {
        let da = ziele.map { (nummer: $0.nummer, name: $0.anzeigename) }
        let mehr = (g?.mitglieder ?? []).filter { n in n != meineNummer && !da.contains { $0.nummer == n } }
        return da + mehr.map { (nummer: $0, name: titel(von: $0)) }
    }

    /// Gruppe anlegen (id nil) oder ändern; liefert ihre Kennung, nil bei einem Fehler
    func gruppeSpeichern(id: String?, name: String, mitglieder: Set<String>) async -> String? {
        gruppenFehler = nil
        do {
            let g = try await ClientAPI.chatGruppe(ext: ext, id: id, name: name, mitglieder: [meineNummer] + mitglieder.sorted())
            namen[g.id] = g.name
            gruppen = (gruppen ?? []).filter { $0.id != g.id } + [g]
            await aktualisieren()
            return g.id
        } catch { gruppenFehler = error.localizedDescription; return nil }
    }

    func gruppeVerlassen(_ id: String) async -> Bool {
        gruppenFehler = nil
        do {
            try await ClientAPI.chatGruppeVerlassen(ext: ext, id: id)
            await aktualisieren()
            return true
        } catch { gruppenFehler = error.localizedDescription; return false }
    }

    /// Rufnummer zum Anzeigen (aus `ziele`, sonst die Kennung)
    func anzeige(von nr: String) -> String {
        if Self.istGruppe(nr) { return gruppe(nr).map { L("\($0.mitglieder.count) Mitglieder") } ?? L("Gruppe") }
        let k = Self.normal(nr)
        return ziele.first(where: { $0.nummer == k })?.anzeige ?? nr
    }

    func hatZiel(_ nr: String) -> Bool {
        let n = Self.normal(nr)
        return an && !n.isEmpty && ziele.contains { $0.nummer == n }
    }

    /// Einstellung gewechselt: alles Gespeicherte gilt nicht mehr
    private func nummerPruefen(_ e: String, ich: String? = nil) {
        if meinExt != e { zuruecksetzen(); meinExt = e; meineNummer = Self.normal(e) }
        if let ich, !ich.isEmpty { meineNummer = Self.normal(ich) }
    }

    /// Absender einer Nachricht (Mitteilung ohne Absender: über die zentrale Push-Zentrale trägt sie nur die Nummer der Nachricht)
    func absender(id: Int) -> String? {
        guard let m = nachrichtenNachId[id], m.von != meineNummer else { return nil }
        return m.von
    }

    // MARK: Laden

    /// Holt alles seit dem letzten Stand (seitenweise). Liefert die neu eingegangenen fremden Nachrichten
    /// (nicht beim ersten Laden). Läuft schon eine Abfrage, wird danach noch einmal gefragt.
    @discardableResult
    func aktualisieren() async -> [ChatNachricht] {
        let e = ext
        guard an, PhoneSettings.shared.hasTelrise, !e.isEmpty else { return [] }
        if laeuft { nochmal = true; return [] }
        laeuft = true
        defer { laeuft = false }
        nummerPruefen(e)
        var neu: [ChatNachricht] = []
        repeat {
            nochmal = false
            do {
                let erstes = stand == nil
                var seit = stand ?? 0
                var melden: [ChatNachricht] = []
                // auch bei einem Fehler auf einer späteren Seite: Der Stand ist dann schon weiter
                defer {
                    if erstes {
                        melden = Dictionary(grouping: melden, by: \.von).values
                            .compactMap { $0.max { $0.id < $1.id } }.sorted { $0.id < $1.id }
                    }
                    if !melden.isEmpty { beiNeuen?(melden) }
                }
                while true {
                    let a = try await ClientAPI.chat(ext: e, seit: seit)
                    guard e == ext else { return [] }   // Nummer wurde unterwegs gewechselt
                    nummerPruefen(e, ich: a.ich)
                    kannLoeschen = a.papierkorb != nil
                    korb = a.papierkorb ?? [:]
                    weg = a.weg
                    if gruppen != a.gruppen { gruppen = a.gruppen }
                    for m in a.nachrichten {
                        if nachrichtenNachId[m.id] == nil, m.von != meineNummer {
                            if !erstes { neu.append(m) }
                            if m.gelesen == nil, m.id > korb[m.von]?.bis ?? 0 { melden.append(m) }
                        }
                        nachrichtenNachId[m.id] = m
                    }
                    for (k, v) in a.namen { namen[k] = v }
                    listenNeu()
                    seit = a.stand
                    stand = a.stand   // erst nach erfolgreichem Laden der Seite
                    if !a.mehr { break }
                }
                fehler = nil
            } catch {
                fehler = error.localizedDescription
                return neu
            }
        } while nochmal
        return neu
    }

    /// Für Siri: aktueller Stand mit Empfängern. Startet iOS die App erst dafür, ist der Chat bis /client/v1/info noch aus;
    /// Siri wartet nur wenige Sekunden.
    func bereit() async -> Bool {
        let ende = Date().addingTimeInterval(7)
        while !an || laeuft {
            guard Date() < ende else { return false }
            try? await Task.sleep(for: .milliseconds(100))
        }
        await aktualisieren()
        if ziele.isEmpty { await zieleLaden() }
        return an && stand != nil && fehler == nil
    }

    func sendeFehlerLoeschen() { if sendeFehler != nil { sendeFehler = nil } }

    func zieleLaden() async {
        let e = ext
        guard an, PhoneSettings.shared.hasTelrise, !e.isEmpty else { return }
        do {
            let a = try await ClientAPI.chatZiele(ext: e)
            ziele = a.ziele; eigeneAdresse = a.adressen; zieleFehler = nil
        } catch { zieleFehler = error.localizedDescription }
    }

    // MARK: Löschen

    /// Unterhaltung in den Papierkorb, zurück oder endgültig löschen; gilt für alle Geräte der eigenen Nummer,
    /// die Gegenseite behält ihren Verlauf
    func loeschen(_ nr: String, _ aktion: LoeschAktion) {
        let e = ext, nr = Self.normal(nr)
        let bis = nachrichtenListe.filter { gegenueber($0) == nr }.map(\.id).max() ?? 0
        guard an, !e.isEmpty, aktion != .papierkorb || bis > 0 else { return }
        Task { @MainActor in
            do { try await ClientAPI.chatLoeschen(ext: e, mit: nr, aktion: aktion, bis: bis) } catch {
                fehler = error.localizedDescription
                return
            }
            if aktion == .papierkorb, offen == nr { offen = nil }
            await aktualisieren()
        }
    }

    // MARK: Senden und Lesen

    /// Textlänge wie der Server: Unicode-Scalars, nicht Zeichenfolgen (Graphem-Cluster)
    static func laenge(_ text: String) -> Int { text.unicodeScalars.count }

    @discardableResult
    func senden(an nr: String, text: String) async -> Bool {
        let e = ext
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard an, !e.isEmpty, !t.isEmpty, Self.laenge(t) <= Self.maxZeichen, !sendet else { return false }
        sendet = true
        sendeFehler = nil
        defer { sendet = false }
        do {
            let m = try await ClientAPI.chatSenden(ext: e, an: nr, text: t, device: PhoneSettings.shared.deviceLabel)
            nummerPruefen(e)
            nachrichtenNachId[m.id] = m
            listenNeu()
            return true
        } catch {
            sendeFehler = error.localizedDescription
            return false
        }
    }

    /// Alle eingegangenen Nachrichten von `nr` als gelesen melden (gilt für alle Geräte der Nummer)
    func gelesen(mit nr: String) {
        Task { @MainActor in await gelesenMelden(mit: nr) }
    }

    /// `bis`: nur bis zu dieser Nachricht, sonst alle. false, wenn der Server es nicht angenommen hat
    @discardableResult
    func gelesenMelden(mit nr: String, bis grenze: Int = .max) async -> Bool {
        let e = ext
        let nr = Self.normal(nr)
        let offene = nachrichtenListe.filter { $0.von == nr && $0.an == meineNummer && $0.gelesen == nil && $0.id <= grenze }
        guard an, !e.isEmpty else { return false }
        guard let bis = offene.map(\.id).max() else { return true }
        // Lokal erst nach Bestätigung des Servers ändern; bei Fehler bleibt die Nachricht ungelesen
        do { try await ClientAPI.chatGelesen(ext: e, mit: nr, bis: bis) } catch { return false }
        guard e == ext, meinExt == e else { return false }
        let jetzt = Date().timeIntervalSince1970
        for m in offene {
            guard var k = nachrichtenNachId[m.id], k.gelesen == nil else { continue }
            k.gelesen = jetzt
            if k.zugestellt == nil { k.zugestellt = jetzt }
            nachrichtenNachId[m.id] = k
        }
        listenNeu()
        return true
    }
}
