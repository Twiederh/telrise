import SwiftUI

/// Druckertreiber für den EPSON ET-2870: Druckerbeschreibung und Filter aus dem Ordner epson/, eingerichtet nur auf Knopfdruck.
/// Den Filter führt das Drucksystem aus; er muss root gehören, deshalb fragt macOS nach einem Administrator.
@MainActor final class Epsondrucker: ObservableObject {
    static let name = "EPSON_ET_2870_DRScan", filter = "/Library/Printers/DR-Scan/rastertoescpr"
    @Published private(set) var eingerichtet = false
    @Published private(set) var veraltet = false
    @Published var stand = ""

    func pruefen() async {
        let (code, _) = await Faxdrucker.lauf("/usr/bin/lpstat", ["-v", Self.name])
        eingerichtet = code == 0
        let neu = Bundle.main.path(forResource: "rastertoescpr", ofType: nil)
        veraltet = eingerichtet && neu != nil && !FileManager.default.contentsEqual(atPath: neu!, andPath: Self.filter)
    }

    func einrichten() async {
        guard let ppd = Bundle.main.path(forResource: "ET-2870", ofType: "ppd"), let f = Bundle.main.path(forResource: "rastertoescpr", ofType: nil) else { stand = T("Die Treiberdateien fehlen in der App.", "The driver files are missing from the app."); return }
        stand = T("Drucker wird gesucht …", "Looking for the printer …")
        var ip = UserDefaults.standard.string(forKey: Geraet.epson.speicher) ?? ""
        var gefunden = ip.isEmpty ? nil : try? await EsclScanner(adresse: ip).eigenschaften()
        if gefunden == nil, let n = await Suche.finden(.epson) { ip = n; gefunden = try? await EsclScanner(adresse: n).eigenschaften() }
        guard let e = gefunden, e.modell.contains("ET-28") else {
            stand = T("Kein EPSON ET-2870 gefunden. Ist er eingeschaltet und im selben Netz?", "No EPSON ET-2870 found. Is it switched on and on the same network?"); return
        }
        // Der Name bleibt, wenn der Router eine neue Adresse vergibt
        let rechner = await Self.rechnername(e.uuid, ip)
        guard rechner.range(of: "^[A-Za-z0-9.-]+$", options: .regularExpression) != nil else { return }
        let ordner = (Self.filter as NSString).deletingLastPathComponent
        // cat statt install: übernimmt die Download-Markierung nicht, mit der macOS den Filter sonst aufhalten könnte
        await alsVerwalter("/bin/mkdir -p \(q(ordner)) && /bin/rm -f \(q(Self.filter)) && /bin/cat \(q(f)) > \(q(Self.filter)) && /usr/sbin/chown root:wheel \(q(Self.filter)) && /bin/chmod 755 \(q(Self.filter)) && /usr/sbin/lpadmin -p \(Self.name) -E -v \(q("ipps://\(rechner)/ipp/print")) -P \(q(ppd)) -D 'EPSON ET-2870 (DR-Scan)' -o printer-is-shared=false -o printer-error-policy=retry-current-job")
        if eingerichtet && !veraltet { stand = T("Eingerichtet. Wähle beim Drucken „EPSON ET-2870 (DR-Scan)“.", "Set up. Choose “EPSON ET-2870 (DR-Scan)” when printing.") }
    }

    func entfernen() async {
        await alsVerwalter("/usr/sbin/lpadmin -x \(Self.name); /bin/rm -f \(q(Self.filter)); /bin/rmdir \(q((Self.filter as NSString).deletingLastPathComponent)) 2>/dev/null; true")
        if !eingerichtet { stand = T("Entfernt.", "Removed.") }
    }

    private func q(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }

    private func alsVerwalter(_ b: String) async {
        stand = ""
        let (code, text) = await Faxdrucker.lauf("/usr/bin/osascript", ["-e", "on run a", "-e", "do shell script (item 1 of a) with prompt (item 2 of a) with administrator privileges", "-e", "end run", b,
                                                                        T("DR-Scan möchte den Druckertreiber für den EPSON ET-2870 einrichten oder entfernen.", "DR-Scan wants to set up or remove the printer driver for the EPSON ET-2870.")])
        await pruefen()
        if code != 0 { stand = text.contains("-128") ? T("Abgebrochen.", "Cancelled.") : T("Das hat nicht geklappt: ", "Something went wrong: ") + text }
    }

    /// Epson-Drucker heißen im Netz EPSON + die letzten sechs Stellen ihrer Hardware-Adresse, die auch in der UUID steht.
    private nonisolated static func rechnername(_ uuid: String, _ ip: String) async -> String {
        guard uuid.count == 36 else { return ip }
        let n = "EPSON" + uuid.suffix(6).uppercased() + ".local"
        return await Task.detached {
            var h = addrinfo(); h.ai_family = AF_INET; h.ai_socktype = SOCK_STREAM
            var e: UnsafeMutablePointer<addrinfo>?
            guard getaddrinfo(n, nil, &h, &e) == 0, let a = e else { return ip }
            defer { freeaddrinfo(e) }
            var t = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            getnameinfo(a.pointee.ai_addr, a.pointee.ai_addrlen, &t, socklen_t(t.count), nil, 0, NI_NUMERICHOST)
            return String(cString: t) == ip ? n : ip
        }.value
    }
}

struct EpsondruckerEinstellung: View {
    @StateObject private var d = Epsondrucker()
    @State private var laeuft = false
    var body: some View {
        Section(T("Drucker", "Printer")) {
            LabeledContent {
                if d.veraltet { Button(T("Aktualisieren", "Update")) { tun { await d.einrichten() } } }
                if d.eingerichtet { Button(T("Entfernen", "Remove")) { tun { await d.entfernen() } } }
                else { Button(T("Einrichten", "Set up")) { tun { await d.einrichten() } } }
            } label: {
                Text("EPSON ET-2870")
                Text(d.stand.isEmpty ? T("Eigener Druckertreiber mit Epson-Papiersorten, Helligkeit, Kontrast und Fotos ohne Rand. macOS fragt nach einem Administrator.", "Own printer driver with Epson media types, brightness, contrast and borderless photos. macOS asks for an administrator.") : d.stand)
            }.disabled(laeuft).task { await d.pruefen() }
        }
    }
    private func tun(_ f: @escaping () async -> Void) { laeuft = true; Task { await f(); laeuft = false } }
}
