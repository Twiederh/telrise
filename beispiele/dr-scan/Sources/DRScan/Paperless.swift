import SwiftUI
import Security

/// Token und Schlüssel liegen nur im Schlüsselbund dieses Macs, je Dienst („paperless“, „telrise“) ein Eintrag.
enum Schluesselbund {
    private static func basis(_ dienst: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: (Bundle.main.bundleIdentifier ?? "DR-Scan") + "." + dienst, kSecAttrAccount as String: "token"]
    }
    static func lesen(_ dienst: String = "paperless") -> String {
        var q = basis(dienst); q[kSecReturnData as String] = true
        var r: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &r) == errSecSuccess, let d = r as? Data else { return "" }
        return String(decoding: d, as: UTF8.self)
    }
    static func vorhanden(_ dienst: String = "paperless") -> Bool { SecItemCopyMatching(basis(dienst) as CFDictionary, nil) == errSecSuccess }
    @discardableResult static func schreiben(_ t: String, _ dienst: String = "paperless") -> Bool {
        let b = basis(dienst)
        if t.isEmpty { let s = SecItemDelete(b as CFDictionary); return s == errSecSuccess || s == errSecItemNotFound }
        let wert = [kSecValueData as String: Data(t.utf8)]
        let s = SecItemUpdate(b as CFDictionary, wert as CFDictionary)
        if s == errSecSuccess { return true }
        guard s == errSecItemNotFound else { return false }
        return SecItemAdd(b.merging(wert) { $1 } as CFDictionary, nil) == errSecSuccess
    }
}

struct Paperless {
    struct Eintrag: Identifiable, Hashable, Decodable { let id: Int; let name: String }
    private struct Liste: Decodable { let next: String?; let results: [Eintrag] }
    struct Fehler: LocalizedError { let errorDescription: String? }

    let adresse: URL
    let token: String

    init(adresse: String, token: String) throws {
        var a = adresse.trimmingCharacters(in: .whitespacesAndNewlines)
        while a.hasSuffix("/") { a.removeLast() }
        // Nur https: Der Token ginge sonst im Klartext durchs Netz
        guard let u = URL(string: a), u.host != nil, u.scheme == "https" || (u.scheme == "http" && u.host == "127.0.0.1") else { throw Fehler(errorDescription: T("Die Adresse muss mit https:// beginnen.", "The address must start with https://.")) }
        guard !token.isEmpty else { throw Fehler(errorDescription: T("Es ist noch kein API-Token eingetragen.", "No API token has been entered yet.")) }
        self.adresse = u; self.token = token
    }

    /// Umleitungen (z. B. auf eine Anmeldeseite) nicht folgen, sonst ginge der Token mit.
    private final class KeineUmleitung: NSObject, URLSessionTaskDelegate {
        func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest) async -> URLRequest? { nil }
    }

    private func rufen(_ pfad: String, _ abfrage: [URLQueryItem] = [], koerper: Data? = nil, typ: String? = nil) async throws -> Data {
        var k = URLComponents(url: adresse.appendingPathComponent("api"), resolvingAgainstBaseURL: false)!
        k.path += "/\(pfad)/"
        if !abfrage.isEmpty { k.queryItems = abfrage }
        var a = URLRequest(url: k.url!, timeoutInterval: koerper == nil ? 20 : 180)
        a.setValue("Token \(token)", forHTTPHeaderField: "Authorization")
        a.setValue("application/json", forHTTPHeaderField: "Accept")
        if let b = koerper { a.httpMethod = "POST"; a.httpBody = b; a.setValue(typ, forHTTPHeaderField: "Content-Type") }
        let (d, r) = try await URLSession.shared.data(for: a, delegate: KeineUmleitung())
        let code = (r as? HTTPURLResponse)?.statusCode ?? 0
        switch code {
        case 200..<300: return d
        case 403 where koerper != nil: throw Fehler(errorDescription: T("Der Token darf das in Paperless nicht (fehlende Berechtigung).", "The token is not allowed to do this in Paperless (missing permission)."))
        case 401, 403: throw Fehler(errorDescription: T("Paperless lehnt den Token ab.", "Paperless rejects the token."))
        case 300..<400: throw Fehler(errorDescription: T("Paperless leitet auf eine andere Seite um. Bitte die Adresse prüfen.", "Paperless redirects to another page. Please check the address."))
        default: throw Fehler(errorDescription: T("Paperless meldet Fehler \(code)", "Paperless reports error \(code)") + ": " + String(decoding: d.prefix(200), as: UTF8.self))
        }
    }

    func liste(_ art: String) async throws -> [Eintrag] {
        var alle: [Eintrag] = [], seite = 1
        while true {
            let l = try JSONDecoder().decode(Liste.self, from: try await rufen(art, [.init(name: "page_size", value: "1000"), .init(name: "page", value: "\(seite)")]))
            alle += l.results
            if l.next == nil { break }
            seite += 1
        }
        return alle.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    /// Legt einen Korrespondenten, Dokumenttyp oder Tag an; Zuordnung „automatisch“ wie in der Oberfläche von Paperless.
    func anlegen(_ art: String, _ name: String) async throws -> Eintrag {
        let k = try JSONSerialization.data(withJSONObject: ["name": name, "matching_algorithm": 6, "match": "", "is_insensitive": true] as [String: Any])
        return try JSONDecoder().decode(Eintrag.self, from: try await rufen(art, koerper: k, typ: "application/json"))
    }

    static func formular(_ felder: [(String, String)], pdf: Data, feld: String = "document", datei: String, grenze: String) -> Data {
        var b = Data()
        for (n, w) in felder { b.append(Data("--\(grenze)\r\nContent-Disposition: form-data; name=\"\(n)\"\r\n\r\n\(w)\r\n".utf8)) }
        let sauber = datei.components(separatedBy: CharacterSet(charactersIn: "\"\\\r\n/")).joined(separator: "_")
        b.append(Data("--\(grenze)\r\nContent-Disposition: form-data; name=\"\(feld)\"; filename=\"\(sauber)\"\r\nContent-Type: application/pdf\r\n\r\n".utf8))
        b.append(pdf)
        b.append(Data("\r\n--\(grenze)--\r\n".utf8))
        return b
    }

    /// Schickt das PDF ab und liefert die Kennung des Auftrags in Paperless.
    func hochladen(_ pdf: Data, titel: String, korrespondent: Int?, typ: Int?, tags: Set<Int>) async throws -> String {
        var f = [("title", titel)]
        if let k = korrespondent { f.append(("correspondent", "\(k)")) }
        if let t = typ { f.append(("document_type", "\(t)")) }
        for t in tags.sorted() { f.append(("tags", "\(t)")) }
        let g = "DRScan-" + UUID().uuidString
        let d = try await rufen("documents/post_document", koerper: Self.formular(f, pdf: pdf, datei: titel + ".pdf", grenze: g), typ: "multipart/form-data; boundary=\(g)")
        return String(decoding: d, as: UTF8.self).trimmingCharacters(in: CharacterSet(charactersIn: "\" \n"))
    }

    enum Ergebnis { case fertig, laeuftNoch, gescheitert(String) }

    /// Wartet, bis Paperless das Dokument verarbeitet hat (z. B. „schon vorhanden“).
    func warten(_ auftrag: String, sekunden: Int = 90) async throws -> Ergebnis {
        let ende = Date().addingTimeInterval(Double(sekunden))
        while Date() < ende {
            try await Task.sleep(for: .seconds(2))
            guard let d = try? await rufen("tasks", [.init(name: "task_id", value: auftrag)]) else { continue }
            let j = try? JSONSerialization.jsonObject(with: d)
            let l = (j as? [[String: Any]]) ?? ((j as? [String: Any])?["results"] as? [[String: Any]]) ?? []
            guard let a = l.first, let s = (a["status"] as? String)?.uppercased() else { continue }
            if s == "SUCCESS" { return .fertig }
            if s == "FAILURE" || s == "REVOKED" { return .gescheitert(a["result"] as? String ?? s) }
        }
        return .laeuftNoch
    }
}

struct Einstellungen: View {
    @AppStorage("paperless") private var adresse = ""
    @AppStorage("ordner") private var ordner = Ablage.vorgabe
    @State private var token = ""
    @State private var stand = ""
    @State private var prueft = false
    var body: some View {
        Form {
            Section(T("Lokale Ablage", "Local folder")) {
                HStack {
                    TextField(T("Ordner", "Folder"), text: $ordner)
                    Button(T("Wählen …", "Choose …")) {
                        if let o = ordnerWaehlen() { ordner = o + "/{Jahr}" }
                    }
                }
                Text(T("{Jahr} wird durch das laufende Jahr ersetzt, zurzeit: ", "{Jahr} is replaced by the current year, now: ") + (Ablage.ordner(ordner).path as NSString).abbreviatingWithTildeInPath).font(.caption).foregroundStyle(.secondary)
            }
            Section("Paperless") {
                TextField(T("Adresse", "Address"), text: $adresse, prompt: Text(T("https://… (leer = ohne Paperless)", "https://… (empty = no Paperless)")))
                SecureField(T("API-Token", "API token"), text: $token)
                Text(T("Den Token zeigt Paperless unter „Mein Profil“. Er wird im Schlüsselbund dieses Macs gespeichert.", "Paperless shows the token under “My Profile”. It is stored in this Mac's keychain.")).font(.caption).foregroundStyle(.secondary)
                HStack {
                    Button(T("Speichern und prüfen", "Save and test")) { pruefen() }.disabled(prueft)
                    if prueft { ProgressView().controlSize(.small) }
                    Text(stand).font(.callout)
                }
            }
            FaxEinstellungen()
            PluginEinstellungen()
            EpsondruckerEinstellung()
            ZusatzEinstellungen()
        }
        .formStyle(.grouped).frame(width: 560, height: 640)
        .onAppear { token = Schluesselbund.lesen() }
    }
    private func pruefen() {
        prueft = true; stand = ""
        let t = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Schluesselbund.schreiben(t) else { stand = T("Der Token ließ sich nicht im Schlüsselbund speichern.", "The token could not be stored in the keychain."); prueft = false; return }
        Task {
            do { let n = try await Paperless(adresse: adresse, token: t).liste("tags").count; stand = T("Verbunden, \(n) Tags gefunden.", "Connected, \(n) tags found.") }
            catch { stand = error.localizedDescription }
            prueft = false
        }
    }
}

struct AblageBlatt: View {
    @EnvironmentObject var modell: Modell
    @Environment(\.dismiss) private var zu
    @AppStorage("paperless") private var adresse = ""
    @AppStorage("ordner") private var ordner = Ablage.vorgabe
    @AppStorage("zusatz") private var zusatzDaten = Data()
    @State private var zusatzAn: Set<UUID> = []
    @AppStorage("lokalAn") private var lokal = true
    @AppStorage("paperlessAn") private var hochAn = true
    @AppStorage("telrise") private var telrise = ""
    @State private var faxen = false                 // bewusst nie gemerkt: Ein Fax soll nie aus Versehen hinausgehen
    @State private var fax = FaxZiel()
    private var faxDa: Bool { !telrise.trimmingCharacters(in: .whitespaces).isEmpty }
    private var faxBereit: Bool { Fax.ziel(fax.an) != nil && !fax.von.isEmpty }
    private var ablage: Bool { lokal || hoch || !gewaehlteZusaetze.isEmpty }
    private var eingerichtet: Bool { !adresse.trimmingCharacters(in: .whitespaces).isEmpty }
    private var hoch: Bool { hochAn && eingerichtet }
    @State private var titel = ""
    @State private var korrespondenten: [Paperless.Eintrag] = []
    @State private var typen: [Paperless.Eintrag] = []
    @State private var tags: [Paperless.Eintrag] = []
    @State private var korrespondent: Int?
    @State private var typ: Int?
    @State private var gewaehlt: Set<Int> = []
    @State private var fehler = ""
    @State private var bereit = false

    var body: some View {
        VStack(alignment: .leading) {
            Form {
                TextField(T("Titel", "Title"), text: $titel)
                Section {
                    Toggle(isOn: $lokal) {
                        Text(T("Lokal ablegen", "Store locally"))
                        Text((Ablage.ordner(ordner).path as NSString).abbreviatingWithTildeInPath)
                    }
                    if eingerichtet { Toggle(T("In Paperless hochladen", "Upload to Paperless"), isOn: $hochAn) }
                    if faxDa { Toggle(T("Als Fax senden", "Send as fax"), isOn: $faxen) }
                }
                if faxDa && faxen { FaxAbschnitt(adresse: telrise, ziel: $fax) }
                if !zusaetze.isEmpty {
                    Section(T("Weitere Ablagen", "More destinations")) {
                        ForEach(zusaetze) { z in
                            Toggle(isOn: Binding(get: { zusatzAn.contains(z.id) }, set: { if $0 { zusatzAn.insert(z.id) } else { zusatzAn.remove(z.id) } })) {
                                Text(z.anzeige); Text(z.erklaerung)
                            }
                        }
                    }
                }
                if hoch {
                    Section("Paperless") {
                        if !fehler.isEmpty { Text(fehler).foregroundStyle(.red) }
                        HStack {
                            auswahl(T("Korrespondent", "Correspondent"), korrespondenten, $korrespondent)
                            Neu(titel: T("Neuer Korrespondent", "New correspondent"), aktiv: bereit) { n in korrespondent = try await neu("correspondents", n, $korrespondenten) }
                        }
                        HStack {
                            auswahl(T("Dokumenttyp", "Document type"), typen, $typ)
                            Neu(titel: T("Neuer Dokumenttyp", "New document type"), aktiv: bereit) { n in typ = try await neu("document_types", n, $typen) }
                        }
                        HStack {
                            Text("Tags"); Spacer()
                            Neu(titel: T("Neuer Tag", "New tag"), aktiv: bereit) { n in gewaehlt.insert(try await neu("tags", n, $tags)) }
                        }
                        if !tags.isEmpty {
                            ScrollView {
                                LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), alignment: .leading)], alignment: .leading) {
                                    ForEach(tags) { t in
                                        Toggle(t.name, isOn: Binding(get: { gewaehlt.contains(t.id) }, set: { if $0 { gewaehlt.insert(t.id) } else { gewaehlt.remove(t.id) } })).toggleStyle(.checkbox)
                                    }
                                }
                            }.frame(maxHeight: 130)
                        }
                    }
                }
            }.formStyle(.grouped)
            HStack {
                Button(T("Einstellungen …", "Settings …")) { Menueleiste.aktuell?.einstellungenZeigen() }
                Spacer()
                Button(T("Abbrechen", "Cancel"), role: .cancel) { zu() }.keyboardShortcut(.cancelAction)
                Button(!(faxDa && faxen) ? T("Ablegen", "File") : ablage ? T("Ablegen und faxen", "File and fax") : T("Fax senden", "Send fax")) {
                    modell.ablegen(.init(titel: titel, ordner: lokal ? ordner : nil, paperless: hoch ? adresse : nil, korrespondent: korrespondent, typ: typ, tags: gewaehlt, zusatz: gewaehlteZusaetze, fax: faxDa && faxen ? fax : nil)); zu()
                }.keyboardShortcut(.defaultAction)
                    .disabled(titel.trimmingCharacters(in: .whitespaces).isEmpty || !(ablage || (faxDa && faxen)) || (faxDa && faxen && !faxBereit) || (hoch && !bereit))
            }.padding()
        }
        .frame(width: 540, height: 680)
        .task { titel = modell.name; zusatzAn = Set(zusaetze.filter(\.vorgewaehlt).map(\.id)); await laden() }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { _ in if hoch && !bereit { Task { await laden() } } }
        .onChange(of: adresse) { bereit = false }
        .onChange(of: hoch) { if hoch && !bereit { Task { await laden() } } }
    }

    private var zusaetze: [Zusatz] { Zusatz.lesen(zusatzDaten).filter(\.vollstaendig) }
    private var gewaehlteZusaetze: [Zusatz] { zusaetze.filter { zusatzAn.contains($0.id) } }

    private func auswahl(_ t: String, _ l: [Paperless.Eintrag], _ w: Binding<Int?>) -> some View {
        Picker(t, selection: w) {
            Text(T("Automatisch", "Automatic")).tag(Int?.none)
            ForEach(l) { Text($0.name).tag(Int?.some($0.id)) }
        }
    }

    /// Gibt es den Namen schon, wird der vorhandene Eintrag gewählt statt ein zweiter angelegt.
    private func neu(_ art: String, _ name: String, _ liste: Binding<[Paperless.Eintrag]>) async throws -> Int {
        let p = try Paperless(adresse: adresse, token: Schluesselbund.lesen())
        let stand = try await p.liste(art)
        liste.wrappedValue = stand
        if let da = stand.first(where: { $0.name.compare(name, options: .caseInsensitive) == .orderedSame }) { return da.id }
        let e = try await p.anlegen(art, name)
        liste.wrappedValue = (stand + [e]).sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        return e.id
    }

    private func laden() async {
        guard hoch else { return }
        do {
            let p = try Paperless(adresse: adresse, token: Schluesselbund.lesen())
            async let k = p.liste("correspondents"), t = p.liste("document_types"), g = p.liste("tags")
            (korrespondenten, typen, tags) = try await (k, t, g)
            bereit = true; fehler = ""
        } catch { fehler = error.localizedDescription }
    }
}

/// Plus-Knopf mit kleinem Eingabefeld zum Anlegen in Paperless.
struct Neu: View {
    let titel: String
    let aktiv: Bool
    let anlegen: (String) async throws -> Void
    @State private var offen = false
    @State private var name = ""
    @State private var fehler = ""
    @State private var laeuft = false
    var body: some View {
        Button { name = ""; fehler = ""; offen = true } label: { Image(systemName: "plus") }
            .buttonStyle(.borderless).help(titel).accessibilityLabel(titel).disabled(!aktiv)
            .popover(isPresented: $offen) {
                VStack(alignment: .leading) {
                    Text(titel).font(.headline)
                    TextField(T("Name", "Name"), text: $name).frame(width: 240).onSubmit(los)
                    if !fehler.isEmpty { Text(fehler).font(.callout).foregroundStyle(.red).frame(width: 240, alignment: .leading) }
                    HStack {
                        if laeuft { ProgressView().controlSize(.small) }
                        Spacer()
                        Button(T("In Paperless anlegen", "Create in Paperless"), action: los).disabled(laeuft || sauber.isEmpty)
                    }
                }.padding()
            }
    }
    private var sauber: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private func los() {
        guard !laeuft, !sauber.isEmpty else { return }
        laeuft = true; fehler = ""
        Task {
            do { try await anlegen(sauber); offen = false } catch { fehler = error.localizedDescription }
            laeuft = false
        }
    }
}
