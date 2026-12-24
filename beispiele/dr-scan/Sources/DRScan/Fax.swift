import SwiftUI

/// Faxen über die Fax-API von Telrise (docs/fax-api.md). Der Schlüssel liegt im Schlüsselbund dieses Macs.
struct Fax {
    struct Absender: Decodable, Identifiable, Hashable {
        let number: String, name: String, kind: String, caller_id: String
        var id: String { number }
        var anzeige: String { (name.isEmpty ? number : name) + " (\(caller_id))" }
    }
    struct Auftrag: Decodable { let id: String, status: String, to: String, error: String; let pages: Int, pages_sent: Int }
    struct Fehler: LocalizedError { let errorDescription: String? }
    private struct Antwort: Decodable { let ok: Bool; let error: String?; let senders: [Absender]?; let job: Auftrag? }

    let adresse: URL
    let schluessel: String

    init(adresse: String, schluessel: String) throws {
        var a = adresse.trimmingCharacters(in: .whitespacesAndNewlines)
        while a.hasSuffix("/") { a.removeLast() }
        guard let u = URL(string: a), u.host != nil, u.scheme == "https" || (u.scheme == "http" && u.host == "127.0.0.1") else { throw Fehler(errorDescription: T("Die Adresse der Telefonanlage fehlt oder beginnt nicht mit https://.", "The address of the phone system is missing or does not start with https://.")) }
        guard !schluessel.isEmpty else { throw Fehler(errorDescription: T("Es ist noch kein Schlüssel eingetragen.", "No key has been entered yet.")) }
        self.adresse = u; self.schluessel = schluessel
    }

    /// Telrise zeigt Adresse und Schlüssel zusammen an: https://<Anlage>#tfax_…
    static func teilen(_ t: String) -> (adresse: String, schluessel: String)? {
        let s = t.trimmingCharacters(in: .whitespacesAndNewlines).components(separatedBy: "#")
        return s.count == 2 && s[0].hasPrefix("http") && !s[1].isEmpty ? (s[0], s[1]) : nil
    }
    static func ziel(_ t: String) -> String? {
        let z = t.filter { !" /()-\u{a0}".contains($0) }
        return z.range(of: #"^\+?[0-9]{3,24}$"#, options: .regularExpression) == nil || z == "110" || z == "112" ? nil : z
    }

    private final class KeineUmleitung: NSObject, URLSessionTaskDelegate {
        func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest) async -> URLRequest? { nil }
    }

    private func rufen(_ pfad: String, koerper: Data? = nil, typ: String? = nil) async throws -> Antwort {
        var a = URLRequest(url: adresse.appendingPathComponent("client/v1/fax/" + pfad), timeoutInterval: koerper == nil ? 15 : 180)
        a.setValue("Bearer \(schluessel)", forHTTPHeaderField: "Authorization")
        if let k = koerper { a.httpMethod = "POST"; a.httpBody = k; a.setValue(typ, forHTTPHeaderField: "Content-Type") }
        let (d, r) = try await URLSession.shared.data(for: a, delegate: KeineUmleitung())
        let code = (r as? HTTPURLResponse)?.statusCode ?? 0, j = try? JSONDecoder().decode(Antwort.self, from: d)
        if code == 401 { throw Fehler(errorDescription: T("Telrise lehnt den Schlüssel ab.", "Telrise rejects the key.")) }
        guard code == 200, let j, j.ok else { throw Fehler(errorDescription: j?.error ?? T("Telrise meldet Fehler \(code). Ist dort die Fax-API vorhanden?", "Telrise reports error \(code). Does it have the fax API?")) }
        return j
    }

    func absender() async throws -> [Absender] { try await rufen("senders").senders ?? [] }

    func senden(_ pdf: Data, an: String, von: String, kopf: String, datei: String) async throws -> Auftrag {
        let g = "DRScan-" + UUID().uuidString
        let k = Paperless.formular([("to", an), ("from", von), ("header", kopf)], pdf: pdf, feld: "file", datei: datei, grenze: g)
        do {
            guard let j = try await rufen("send", koerper: k, typ: "multipart/form-data; boundary=\(g)").job else { throw URLError(.badServerResponse) }
            return j
        } catch let e as URLError where [.timedOut, .networkConnectionLost, .badServerResponse].contains(e.code) {
            // Nicht von selbst wiederholen: Das Fax ist vielleicht schon unterwegs
            throw Fehler(errorDescription: T("Keine Antwort von Telrise. Das Fax ist vielleicht trotzdem unterwegs, bitte dort unter „Fax“ nachsehen.", "No answer from Telrise. The fax may still be on its way, please check there under “Fax”."))
        }
    }

    /// Wartet auf das Ergebnis; nil = nach 20 Minuten noch keins.
    func warten(_ id: String, takt: Double = 4) async -> Auftrag? {
        let ende = Date().addingTimeInterval(1200)
        while Date() < ende {
            try? await Task.sleep(for: .seconds(takt))
            if let j = try? await rufen("jobs/" + id).job, j.status != "sending" { return j }
        }
        return nil
    }
}

struct FaxZiel { var adresse = "", an = "", von = "", kopf = "" }

/// Abschnitt „Fax über Telrise“ in den Einstellungen.
struct FaxEinstellungen: View {
    @AppStorage("telrise") private var adresse = ""
    @State private var schluessel = ""
    @State private var stand = ""
    @State private var prueft = false
    var body: some View {
        Section(T("Fax über Telrise", "Fax via Telrise")) {
            TextField(T("Adresse", "Address"), text: $adresse, prompt: Text(T("https://… (leer = ohne Fax)", "https://… (empty = no fax)")))
            SecureField(T("Schlüssel", "Key"), text: $schluessel).onChange(of: schluessel) {
                if let t = Fax.teilen(schluessel) { adresse = t.adresse; schluessel = t.schluessel }
            }
            Text(T("Den Schlüssel erzeugst Du in Telrise auf Deiner Benutzerseite, Karte „Fax-API“. Füge ihn hier ganz ein, die Adresse trägt sich dann selbst ein.", "Create the key in Telrise on your user page, card “Fax API”. Paste all of it here, the address is then filled in automatically.")).font(.caption).foregroundStyle(.secondary)
            HStack {
                Button(T("Speichern und prüfen", "Save and test")) { pruefen() }.disabled(prueft)
                if prueft { ProgressView().controlSize(.small) }
                Text(stand).font(.callout)
            }
            FaxdruckerEinstellung()
        }.onAppear { schluessel = Schluesselbund.lesen("telrise") }
    }
    private func pruefen() {
        prueft = true; stand = ""
        let s = schluessel.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Schluesselbund.schreiben(s, "telrise") else { stand = T("Der Schlüssel ließ sich nicht im Schlüsselbund speichern.", "The key could not be stored in the keychain."); prueft = false; return }
        if s.isEmpty && adresse.isEmpty { stand = T("Fax ist aus.", "Fax is off."); prueft = false; return }
        Task {
            do {
                let l = try await Fax(adresse: adresse, schluessel: s).absender()
                stand = l.isEmpty ? T("Verbunden, aber Dir ist keine Nummer zum Faxen zugeordnet.", "Connected, but no number for faxing is assigned to you.") : T("Verbunden: ", "Connected: ") + l.map { $0.name.isEmpty ? $0.number : $0.name }.joined(separator: ", ")
            } catch { stand = error.localizedDescription }
            prueft = false
        }
    }
}

/// Abschnitt „Fax“ im Ablegen-Blatt: Ziel eingeben, eigenes Fax wählen.
struct FaxAbschnitt: View {
    let adresse: String
    @Binding var ziel: FaxZiel
    @AppStorage("faxAbsender") private var zuletzt = ""
    @State private var liste: [Fax.Absender] = []
    @State private var fehler = ""
    var body: some View {
        Section("Fax") {
            TextField(T("Faxnummer des Empfängers", "Recipient's fax number"), text: $ziel.an, prompt: Text("069 1234567"))
            if !ziel.an.isEmpty && Fax.ziel(ziel.an) == nil { Text(T("Das ist keine gültige Rufnummer.", "This is not a valid number.")).font(.caption).foregroundStyle(.red) }
            if !liste.isEmpty {
                Picker(T("Senden von", "Send from"), selection: Binding(get: { ziel.von }, set: { waehlen($0); zuletzt = $0 })) {
                    ForEach(liste) { Text($0.anzeige).tag($0.number) }
                }
            }
            if !fehler.isEmpty { Text(fehler).foregroundStyle(.red) }
            Text(T("Farbige Seiten werden für das Fax in Schwarzweiß umgewandelt.", "Colour pages are converted to black and white for the fax.")).font(.caption).foregroundStyle(.secondary)
        }
        .task { await laden() }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { _ in if liste.isEmpty { Task { await laden() } } }
    }
    private func waehlen(_ n: String) { ziel.von = n; ziel.kopf = liste.first { $0.number == n }?.name ?? "" }
    private func laden() async {
        ziel.adresse = adresse
        do {
            liste = try await Fax(adresse: adresse, schluessel: Schluesselbund.lesen("telrise")).absender()
            fehler = liste.isEmpty ? T("Dir ist in Telrise keine Nummer zum Faxen zugeordnet.", "No number for faxing is assigned to you in Telrise.") : ""
            if !liste.contains(where: { $0.number == ziel.von }) { waehlen((liste.first { $0.number == zuletzt } ?? liste.first)?.number ?? "") }
        } catch { fehler = error.localizedDescription }
    }
}
