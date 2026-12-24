import SwiftUI
import Network
import PDFKit

/// Drucker „Telrise Fax“: Das Drucksystem von macOS schickt das fertige PDF an 127.0.0.1, DR-Scan fragt nach Ziel und Absender und
/// gibt es an die Fax-API. Kein eigener Treiber: nur eine Druckerbeschreibung (drucker/TelriseFax.ppd) und der eingebaute Weg „socket“.
@MainActor final class Faxdrucker: ObservableObject {
    static let aktuell = Faxdrucker()
    static let name = "Telrise_Fax"
    nonisolated static let port: UInt16 = ProcessInfo.processInfo.environment["DRSCAN_DRUCKPORT"].flatMap(UInt16.init) ?? 19104
    nonisolated static let hoechstens = 50 * 1024 * 1024
    @Published private(set) var eingerichtet = false
    @Published var stand = ""
    private var lauscher: NWListener?
    private var fenster: [NSWindow] = []

    func start() {
        Task { await pruefen(); if eingerichtet || ProcessInfo.processInfo.environment["DRSCAN_DRUCKPORT"] != nil { lauschen() } }
    }

    private func lauschen() {
        guard lauscher == nil else { return }
        let p = NWParameters.tcp
        // Nur dieser Mac: Aus dem Netz ist der Anschluss nicht erreichbar
        p.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .init(rawValue: Self.port)!)
        guard let l = try? NWListener(using: p) else { return }
        l.newConnectionHandler = { v in
            v.start(queue: .global())
            Self.empfangen(v, Data())
        }
        l.stateUpdateHandler = { [weak self] z in
            if case .failed(let f) = z { NSLog("Faxdrucker: %@", "\(f)"); Task { @MainActor in self?.lauscher = nil; try? await Task.sleep(for: .seconds(10)); if self?.eingerichtet == true { self?.lauschen() } } }
        }
        l.start(queue: .global()); lauscher = l
    }

    nonisolated private static func empfangen(_ v: NWConnection, _ bisher: Data) {
        v.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) { d, _, fertig, f in
            let da = bisher + (d ?? Data())
            if da.count > hoechstens { v.cancel(); Task { @MainActor in aktuell.melden(T("Das Dokument ist zu groß für ein Fax (höchstens 50 MB).", "The document is too large for a fax (50 MB at most).")) }; return }
            if f != nil { v.cancel(); return }                 // abgebrochener Druck
            if !fertig { empfangen(v, da); return }
            v.send(content: nil, contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { _ in v.cancel() })
            guard !da.isEmpty else { return }                  // Statusabfrage des Drucksystems
            Task { @MainActor in aktuell.angekommen(da) }
        }
    }

    func angekommen(_ d: Data) {
        guard d.starts(with: Data("%PDF".utf8)), let pdf = PDFDocument(data: d), pdf.pageCount > 0 else {
            melden(T("Der Druckauftrag enthält kein lesbares PDF.", "The print job does not contain a readable PDF.")); return
        }
        let titel = (pdf.documentAttributes?[PDFDocumentAttribute.titleAttribute] as? String).flatMap { $0.trimmingCharacters(in: .whitespaces).isEmpty ? nil : $0 } ?? T("Dokument", "Document")
        let w = NSWindow(contentRect: .zero, styleMask: [.titled, .closable], backing: .buffered, defer: false)
        w.isReleasedWhenClosed = false
        w.title = "Telrise Fax – " + titel
        w.contentViewController = NSHostingController(rootView: DruckBlatt(pdf: pdf, daten: d, titel: titel, offen: { [weak w] in w?.isVisible == true || w?.isMiniaturized == true }) { [weak self, weak w] in
            w?.close(); self?.fenster.removeAll { $0 === w }
        })
        w.center(); fenster.removeAll { !$0.isVisible }; fenster.append(w)
        NSApp.setActivationPolicy(.regular)
        w.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
    }

    func melden(_ t: String) {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert(); a.messageText = "Telrise Fax"; a.informativeText = t; a.runModal()
    }

    // ---- Drucker anlegen und entfernen, nur auf Knopfdruck
    func pruefen() async {
        let (code, text) = await Self.lauf("/usr/bin/lpstat", ["-v", Self.name])
        eingerichtet = code == 0 && text.contains("127.0.0.1:\(Self.port)")
    }
    func einrichten() async {
        guard let ppd = Bundle.main.path(forResource: "TelriseFax", ofType: "ppd") else { stand = T("Die Druckerbeschreibung fehlt.", "The printer description is missing."); return }
        // retry-job: Ist die App gerade beendet, wartet der Auftrag, bis es wieder läuft
        let (code, text) = await Self.lauf("/usr/sbin/lpadmin", ["-p", Self.name, "-E", "-v", "socket://127.0.0.1:\(Self.port)", "-P", ppd, "-D", "Telrise Fax",
                                                                  "-o", "printer-is-shared=false", "-o", "printer-error-policy=retry-job"])
        await pruefen()
        if eingerichtet { lauschen(); stand = T("Eingerichtet. Wähle beim Drucken „Telrise Fax“.", "Set up. Choose “Telrise Fax” when printing.") }
        else { stand = T("Nicht eingerichtet. Dazu brauchst Du ein Administratorkonto. ", "Not set up. This needs an administrator account. ") + (code == 0 ? "" : text) }
    }
    func entfernen() async {
        let (code, text) = await Self.lauf("/usr/sbin/lpadmin", ["-x", Self.name])
        await pruefen()
        if !eingerichtet { lauscher?.cancel(); lauscher = nil }
        stand = eingerichtet ? T("Nicht entfernt: ", "Not removed: ") + (code == 0 ? "" : text) : T("Entfernt.", "Removed.")
    }
    nonisolated private static func lauf(_ programm: String, _ a: [String]) async -> (Int32, String) {
        await Task.detached {
            let p = Process(), r = Pipe()
            p.executableURL = URL(fileURLWithPath: programm); p.arguments = a; p.standardOutput = r; p.standardError = r; p.standardInput = FileHandle.nullDevice
            do { try p.run() } catch { return (-1, error.localizedDescription) }
            let d = r.fileHandleForReading.readDataToEndOfFile(); p.waitUntilExit()
            return (p.terminationStatus, String(decoding: d, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines))
        }.value
    }
}

/// Fenster zu einem Druckauftrag: Vorschau, dieselbe Auswahl wie beim Ablegen, Stand bis zum Ergebnis.
struct DruckBlatt: View {
    let pdf: PDFDocument, daten: Data, titel: String
    let offen: () -> Bool, schliessen: () -> Void
    @AppStorage("telrise") private var adresse = ""
    @State private var ziel = FaxZiel()
    @State private var laeuft = false
    @State private var fertig = false
    @State private var stand = ""
    @State private var fehler = ""
    private var eingerichtet: Bool { !adresse.trimmingCharacters(in: .whitespaces).isEmpty }

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 0) {
                VStack(spacing: 8) {
                    if let s = pdf.page(at: 0) { Image(nsImage: s.thumbnail(of: NSSize(width: 300, height: 420), for: .cropBox)).resizable().scaledToFit().frame(width: 150, height: 210).shadow(radius: 2) }
                    Text(pdf.pageCount == 1 ? T("1 Seite", "1 page") : T("\(pdf.pageCount) Seiten", "\(pdf.pageCount) pages")).font(.caption).foregroundStyle(.secondary)
                }.padding([.top, .leading], 20)
                if eingerichtet { Form { FaxAbschnitt(adresse: adresse, ziel: $ziel) }.formStyle(.grouped).disabled(laeuft || fertig) }
                else {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(T("Der Zugang zu Telrise fehlt noch.", "Access to Telrise is not set up yet.")).font(.headline)
                        Text(T("Trage ihn in den Einstellungen unter „Fax über Telrise“ ein. Dieses Fenster bleibt solange offen.", "Enter it in the settings under “Fax via Telrise”. This window stays open meanwhile."))
                        Button(T("Einstellungen …", "Settings …")) { einstellungenOeffnen() }
                    }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            HStack {
                if laeuft { ProgressView().controlSize(.small) }
                Text(fehler.isEmpty ? stand : fehler).foregroundStyle(fehler.isEmpty ? Color.secondary : .red).fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button(laeuft || fertig ? T("Schließen", "Close") : T("Abbrechen", "Cancel")) { schliessen() }.keyboardShortcut(.cancelAction)
                if !fertig { Button(T("Fax senden", "Send fax")) { senden() }.keyboardShortcut(.defaultAction).disabled(laeuft || Fax.ziel(ziel.an) == nil || ziel.von.isEmpty) }
            }.padding()
        }.frame(width: 640, height: 330)
    }

    private func senden() {
        guard !laeuft, let an = Fax.ziel(ziel.an) else { return }
        laeuft = true; fehler = ""; stand = T("Fax wird übergeben …", "Handing over the fax …")
        Task {
            do {
                let f = try Fax(adresse: adresse, schluessel: Schluesselbund.lesen("telrise"))
                let a = try await f.senden(daten, an: an, von: ziel.von, kopf: ziel.kopf, datei: titel + ".pdf")
                stand = T("Fax an \(an) wird gesendet …", "Sending fax to \(an) …")
                let e = await f.warten(a.id)
                if e?.status == "sent" { fertig = true; stand = T("Fax an \(an) gesendet.", "Fax to \(an) sent.") }
                else if let e { fehler = T("Nicht gesendet: ", "Not sent: ") + e.error }
                else { fertig = true; fehler = T("Noch kein Ergebnis, bitte in Telrise nachsehen.", "No result yet, please check in Telrise.") }
            } catch { fehler = error.localizedDescription }
            laeuft = false
            if !offen(), !fehler.isEmpty { Faxdrucker.aktuell.melden(titel + "\n" + fehler) }     // Fenster schon geschlossen
        }
    }
}

/// Zeile in den Einstellungen.
struct FaxdruckerEinstellung: View {
    @ObservedObject private var d = Faxdrucker.aktuell
    @State private var laeuft = false
    private let programm = nurFax ? "Telrise Fax" : "DR-Scan"
    var body: some View {
        LabeledContent {
            if d.eingerichtet { Button(T("Entfernen", "Remove")) { tun { await d.entfernen() } }.disabled(laeuft) }
            else { Button(T("Einrichten", "Set up")) { tun { await d.einrichten() } }.disabled(laeuft) }
        } label: {
            Text(T("Drucker „Telrise Fax“", "Printer “Telrise Fax”"))
            Text(d.stand.isEmpty ? T("Aus jedem Programm faxen: beim Drucken „Telrise Fax“ wählen. \(programm) muss dafür laufen.", "Fax from any program: choose “Telrise Fax” when printing. \(programm) must be running.") : d.stand)
        }.task { await d.pruefen() }
    }
    private func tun(_ f: @escaping () async -> Void) { laeuft = true; Task { await f(); laeuft = false } }
}
