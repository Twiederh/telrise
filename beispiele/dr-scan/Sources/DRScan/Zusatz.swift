import SwiftUI
import UniformTypeIdentifiers

/// Frei einstellbare Ablage: weiterer Ordner, E-Mail, Webseite oder „Senden an“ (Programm oder Teilen-Menü).
struct Zusatz: Codable, Identifiable, Equatable {
    enum Art: String, Codable, CaseIterable { case ordner, mail, web, senden }
    var id = UUID()
    var art: Art
    var name = ""
    var vorgewaehlt = false
    var ordner = ""                      // Vorlage mit {Jahr} und {Monat}
    var empfaenger = "", betreff = "{Titel}", text = ""
    var adresse = "", domains = ""       // Webseite; weitere Domains, die das PDF bekommen dürfen
    var programm = ""                    // Pfad, leer = Teilen-Menü von macOS

    var anzeige: String {
        if !name.trimmingCharacters(in: .whitespaces).isEmpty { return name }
        switch art {
        case .ordner: return ordner.isEmpty ? T("Ordner", "Folder") : Ablage.ordner(ordner).lastPathComponent
        case .mail: return empfaenger.isEmpty ? T("E-Mail", "Email") : T("E-Mail an ", "Email to ") + empfaenger
        case .web: return webadresse?.host() ?? T("Webseite", "Website")
        case .senden: return programm.isEmpty ? T("Senden an …", "Send to …") : T("Senden an ", "Send to ") + programmname
        }
    }
    var programmname: String { (FileManager.default.displayName(atPath: programm) as NSString).deletingPathExtension }
    var erklaerung: String {
        switch art {
        case .ordner: return (Ablage.ordner(ordner).path as NSString).abbreviatingWithTildeInPath
        case .mail: return T("Öffnet eine neue E-Mail mit dem PDF. Absenden machst Du selbst.", "Opens a new email with the PDF. You send it yourself.")
        case .web: return T("Öffnet die Seite und übergibt das PDF bei „Datei auswählen“. Anmelden und Absenden machst Du selbst.", "Opens the site and provides the PDF on “Choose file”. You sign in and submit yourself.")
        case .senden: return programm.isEmpty ? T("AirDrop, Nachrichten und alles andere aus dem Teilen-Menü.", "AirDrop, Messages and everything else in the share menu.") : T("Öffnet das PDF in ", "Opens the PDF in ") + programmname + "."
        }
    }
    var symbol: String { switch art { case .ordner: return "folder"; case .mail: return "envelope"; case .web: return "globe"; case .senden: return "square.and.arrow.up" } }
    var vollstaendig: Bool {
        switch art { case .ordner: return !ordner.trimmingCharacters(in: .whitespaces).isEmpty; case .web: return webadresse != nil; default: return true }
    }

    var webadresse: URL? {
        let a = adresse.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !a.isEmpty, let u = URL(string: a.contains("://") ? a : "https://" + a), u.scheme?.lowercased() == "https", let h = u.host(), h.contains(".") else { return nil }
        return u
    }
    var webdomains: [String] {
        guard let h = webadresse?.host()?.lowercased() else { return [] }
        let weitere = domains.lowercased().components(separatedBy: CharacterSet(charactersIn: ",; \n")).map { $0.replacingOccurrences(of: "*.", with: "").replacingOccurrences(of: "https://", with: "") }
        return [Self.hauptdomain(h)] + weitere.filter { $0.contains(".") && !$0.hasPrefix(".") }
    }
    /// kunde.beispiel.de → beispiel.de, shop.beispiel.co.uk → beispiel.co.uk; IP-Adressen bleiben ganz.
    static func hauptdomain(_ h: String) -> String {
        let t = h.split(separator: ".").map(String.init)
        guard t.count > 2, !t.allSatisfy({ Int($0) != nil }), !h.contains(":") else { return h }
        let doppelt = t.last!.count == 2 && ["co", "com", "org", "net", "gov", "ac", "edu", "or", "ne", "gv"].contains(t[t.count - 2])
        return t.suffix(doppelt ? 3 : 2).joined(separator: ".")
    }

    var adressen: [String] { empfaenger.components(separatedBy: CharacterSet(charactersIn: ",; \n")).filter { !$0.isEmpty } }
    static func fuellen(_ s: String, titel: String) -> String {
        s.replacingOccurrences(of: "{Datum}", with: Date().formatted(date: .numeric, time: .omitted)).replacingOccurrences(of: "{Date}", with: Date().formatted(date: .numeric, time: .omitted))
            .replacingOccurrences(of: "{Titel}", with: titel).replacingOccurrences(of: "{Title}", with: titel)
    }

    /// Einzeln gelesen: Ein unbekannter Eintrag (neuere Version) nimmt die anderen nicht mit.
    static func lesen(_ d: Data) -> [Zusatz] {
        guard let l = try? JSONSerialization.jsonObject(with: d) as? [[String: Any]] else { return [] }
        return l.compactMap { e in
            // Felder, die eine ältere Version noch nicht kannte, mit den Vorgaben füllen
            guard let a = (e["art"] as? String).flatMap(Art.init), let v = try? JSONSerialization.jsonObject(with: JSONEncoder().encode(Zusatz(art: a))) as? [String: Any],
                  let g = try? JSONSerialization.data(withJSONObject: v.merging(e) { $1 }) else { return nil }
            return try? JSONDecoder().decode(Zusatz.self, from: g)
        }
    }
    static func daten(_ l: [Zusatz]) -> Data { (try? JSONEncoder().encode(l)) ?? Data() }
}

/// Übergibt das fertige PDF an E-Mail, Programme oder das Teilen-Menü. Abgeschickt wird nie von selbst.
@MainActor enum Uebergabe {
    static func mail(_ pdf: URL, _ z: Zusatz, titel: String) throws {
        var inhalt: [Any] = []
        let text = Zusatz.fuellen(z.text, titel: titel)
        if !text.isEmpty { inhalt.append(text) }
        inhalt.append(pdf)
        guard let s = NSSharingService(named: .composeEmail), s.canPerform(withItems: inhalt) else {
            throw Problem(T("Das Standard-Mailprogramm nimmt keine Anhänge von anderen Apps an, oder es ist kein E-Mail-Konto eingerichtet.", "The default mail app does not accept attachments from other apps, or no email account is set up."))
        }
        s.recipients = z.adressen
        s.subject = Zusatz.fuellen(z.betreff, titel: titel)
        s.perform(withItems: inhalt)
    }

    static func programm(_ pdf: URL, _ pfad: String) async throws {
        guard FileManager.default.fileExists(atPath: pfad) else { throw Problem(T("Das Programm wurde nicht gefunden: ", "The app was not found: ") + pfad) }
        _ = try await NSWorkspace.shared.open([pdf], withApplicationAt: URL(fileURLWithPath: pfad), configuration: NSWorkspace.OpenConfiguration())
    }

    static func teilen(_ pdf: URL) throws {
        Menueleiste.aktuell?.fensterOeffnen()
        guard let v = Menueleiste.aktuell?.hauptansicht else { throw Problem(T("Kein Fenster zum Teilen.", "No window to share from.")) }
        if let a = TeilenAnker.ansicht, a.window === v.window, !a.bounds.isEmpty {
            NSSharingServicePicker(items: [pdf]).show(relativeTo: a.bounds, of: a, preferredEdge: .minY); return
        }
        // Knopf „Teilen“ nicht in der Symbolleiste: unten rechts bei „Ablegen …“
        let y = v.isFlipped ? v.bounds.maxY - 90 : v.bounds.minY + 90
        NSSharingServicePicker(items: [pdf]).show(relativeTo: NSRect(x: v.bounds.maxX - 150, y: y, width: 1, height: 1), of: v, preferredEdge: .minX)
    }

    struct Problem: LocalizedError { let errorDescription: String?; init(_ t: String) { errorDescription = t } }
}

/// Merkt sich, wo der Knopf „Teilen“ sitzt, damit das Menü dort aufgeht.
struct TeilenAnker: NSViewRepresentable {
    @MainActor static weak var ansicht: NSView?
    func makeNSView(context: Context) -> NSView { let v = NSView(); Self.ansicht = v; return v }
    func updateNSView(_ v: NSView, context: Context) { Self.ansicht = v }
}

/// Abschnitt „Weitere Ablagen“ in den Einstellungen.
struct ZusatzEinstellungen: View {
    @AppStorage("zusatz") private var daten = Data()
    private var liste: [Zusatz] { Zusatz.lesen(daten) }

    var body: some View {
        Section {
            ForEach(liste) { z in ZusatzZeile(z: bindung(z), loeschen: { daten = Zusatz.daten(liste.filter { $0.id != z.id }) }) }
            Menu {
                Button { neu(.ordner) } label: { Label(T("Ordner …", "Folder …"), systemImage: "folder") }
                Button { neu(.mail) } label: { Label(T("E-Mail", "Email"), systemImage: "envelope") }
                Button { neu(.web) } label: { Label(T("Webseite", "Website"), systemImage: "globe") }
                Button { neu(.senden) } label: { Label(T("Senden an", "Send to"), systemImage: "square.and.arrow.up") }
            } label: { Label(T("Ablage hinzufügen", "Add destination"), systemImage: "plus") }.fixedSize()
        } header: { Text(T("Weitere Ablagen", "More destinations")) }
    }

    private func neu(_ a: Zusatz.Art) {
        var z = Zusatz(art: a)
        if a == .ordner { guard let o = ordnerWaehlen() else { return }; z.ordner = o }
        if a == .mail && T("de", "en") == "en" { z.betreff = "{Title}" }
        daten = Zusatz.daten(liste + [z])
    }
    private func bindung(_ z: Zusatz) -> Binding<Zusatz> {
        Binding(get: { liste.first { $0.id == z.id } ?? z }, set: { n in daten = Zusatz.daten(liste.map { $0.id == n.id ? n : $0 }) })
    }
}

@MainActor func ordnerWaehlen() -> String? {
    let p = NSOpenPanel(); p.canChooseDirectories = true; p.canChooseFiles = false; p.canCreateDirectories = true
    p.prompt = T("Auswählen", "Choose")
    return p.runModal() == .OK ? p.url.map { ($0.path as NSString).abbreviatingWithTildeInPath } : nil
}

private struct ZusatzZeile: View {
    @Binding var z: Zusatz
    let loeschen: () -> Void
    @State private var fragen = false

    var body: some View {
        DisclosureGroup {
            TextField(T("Name", "Name"), text: $z.name, prompt: Text(z.anzeige))
            switch z.art {
            case .ordner:
                HStack {
                    TextField(T("Ordner", "Folder"), text: $z.ordner)
                    Button(T("Wählen …", "Choose …")) { if let o = ordnerWaehlen() { z.ordner = o } }
                }
                Text(T("{Jahr} und {Monat} werden ersetzt, zurzeit: ", "{Year} and {Month} are replaced, now: ") + z.erklaerung).font(.caption).foregroundStyle(.secondary)
            case .mail:
                TextField(T("An", "To"), text: $z.empfaenger, prompt: Text(T("leer = beim Schreiben eintragen", "empty = enter when writing")))
                TextField(T("Betreff", "Subject"), text: $z.betreff)
                TextField(T("Text", "Text"), text: $z.text, axis: .vertical).lineLimit(1...5)
                Text(T("Mehrere Adressen mit Komma trennen. {Titel} und {Datum} werden ersetzt.", "Separate several addresses with commas. {Title} and {Date} are replaced.")).font(.caption).foregroundStyle(.secondary)
            case .web:
                TextField(T("Adresse", "Address"), text: $z.adresse, prompt: Text("https://…"))
                if !z.adresse.isEmpty && z.webadresse == nil { Text(T("Die Adresse muss mit https:// beginnen.", "The address must start with https://.")).font(.caption).foregroundStyle(.red) }
                TextField(T("Weitere Domains", "More domains"), text: $z.domains, prompt: Text(T("meist leer", "usually empty")))
                Text(T("Das PDF bekommt nur diese Webseite", "Only this website gets the PDF") + (z.webdomains.isEmpty ? "" : " (" + z.webdomains.joined(separator: ", ") + ")") + T(". Läuft das Hochladen über eine andere Domain, trage sie hier ein.", ". If the upload runs on another domain, enter it here.")).font(.caption).foregroundStyle(.secondary)
            case .senden:
                LabeledContent(T("Ziel", "Target")) {
                    HStack {
                        Text(z.programm.isEmpty ? T("Teilen-Menü", "Share menu") : z.programmname)
                        Button(T("Programm wählen …", "Choose app …")) {
                            let p = NSOpenPanel(); p.allowedContentTypes = [.application]; p.directoryURL = URL(fileURLWithPath: "/Applications")
                            if p.runModal() == .OK, let u = p.url { z.programm = u.path }
                        }
                        if !z.programm.isEmpty { Button(T("Teilen-Menü", "Share menu")) { z.programm = "" } }
                    }
                }
                Text(z.erklaerung).font(.caption).foregroundStyle(.secondary)
            }
            Toggle(T("Beim Ablegen vorausgewählt", "Preselected when filing"), isOn: $z.vorgewaehlt)
            Button(T("Ablage entfernen", "Remove destination"), role: .destructive) { fragen = true }
                .confirmationDialog(T("„\(z.anzeige)“ entfernen? Abgelegte Dateien bleiben erhalten.", "Remove “\(z.anzeige)”? Files already stored are kept."), isPresented: $fragen) {
                    Button(T("Entfernen", "Remove"), role: .destructive, action: loeschen)
                }
        } label: { Label(z.anzeige, systemImage: z.symbol) }
    }
}
