import SwiftUI

@main enum Start {
    // Bewusst nicht async: Sonst liefe die Oberfläche in einem Auftrag der Haupt-Warteschlange und alle weiteren kämen nie dran.
    static func main() {
        let a = Array(CommandLine.arguments.dropFirst())
        if let b = a.first, ["--scan", "--epson", "--plugin", "--info", "--datei", "--suche", "--paperless", "--fax"].contains(b) {
            Task { await Befehlszeile.lauf(a); exit(0) }
            dispatchMain()
        }
        if nurFax { FaxApp.main() } else { DRScanApp.main() }
    }
}

@MainActor final class Delegat: NSObject, NSApplicationDelegate {
    let leiste = Menueleiste()

    func applicationDidFinishLaunching(_ n: Notification) {
        // Nach der Anmeldung am Mac nur das Symbol zeigen, von Hand gestartet auch das Fenster
        let e = NSAppleEventManager.shared().currentAppleEvent
        let anmeldung = e?.eventID == kAEOpenApplication && e?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
        leiste.start(fensterZeigen: !anmeldung)
    }
    /// Doppelklick auf ein Plugin im Finder
    func application(_ a: NSApplication, open urls: [URL]) { DispatchQueue.main.async { for u in urls where u.pathExtension == "drscanner" { Plugins.aktuell.importieren(u) } } }
    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool { leiste.fensterOeffnen(); return false }
    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { false }
    func applicationShouldTerminate(_ s: NSApplication) -> NSApplication.TerminateReply {
        let m = leiste.modell
        let arbeitet = m.laeuft || m.sendet
        guard arbeitet || (!m.gesichert && !m.seiten.isEmpty) else { return .terminateNow }
        NSApp.activate(ignoringOtherApps: true)
        let h = NSAlert()
        h.messageText = arbeitet ? T("DR-Scan arbeitet gerade noch.", "DR-Scan is still busy.") : T("Die gescannten Seiten sind noch nicht gesichert.", "The scanned pages have not been saved.")
        h.addButton(withTitle: T("Zurück", "Go back")); h.addButton(withTitle: T("Trotzdem beenden", "Quit anyway"))
        guard h.runModal() == .alertFirstButtonReturn else { return .terminateNow }
        leiste.fensterOeffnen()
        return .terminateCancel
    }
}

struct DRScanApp: App {
    @NSApplicationDelegateAdaptor(Delegat.self) var delegat
    var body: some Scene {
        // Die Fenster verwaltet Menueleiste, diese Szene trägt nur die Menüs
        MenuBarExtra("DR-Scan", isInserted: .constant(false)) { EmptyView() }.commands { Befehle(leiste: delegat.leiste, suche: delegat.leiste.suche, modell: delegat.leiste.modell) }
    }
}

struct Befehle: Commands {
    let leiste: Menueleiste
    let suche: Suche
    @ObservedObject var modell: Modell
    var body: some Commands {
        CommandGroup(replacing: .appSettings) { Button(T("Einstellungen …", "Settings …")) { leiste.einstellungenZeigen() }.keyboardShortcut(",") }
        CommandGroup(replacing: .newItem) {
            Button(T("Scannen", "Scan")) { modell.scannen(suche) }.keyboardShortcut("r").disabled(modell.laeuft)
            Button(T("Als PDF sichern …", "Save as PDF …")) { modell.sichernPDF() }.keyboardShortcut("s").disabled(modell.seiten.isEmpty)
            Button(T("Als Einzelbilder (JPEG) exportieren …", "Export as single images (JPEG) …")) { modell.sichernBilder() }.disabled(modell.seiten.isEmpty || modell.laeuft)
            Button(T("Teilen …", "Share …")) { leiste.fensterOeffnen(); modell.teilen() }.disabled(modell.seiten.isEmpty || modell.laeuft || modell.sendet)
            Button(T("Ablegen …", "File …")) { leiste.fensterOeffnen(); modell.ablegenZeigen = true }.keyboardShortcut("u").disabled(modell.seiten.isEmpty || modell.laeuft || modell.sendet)
        }
    }
}

struct Hauptansicht: View {
    @EnvironmentObject var suche: Suche
    @EnvironmentObject var modell: Modell
    @ObservedObject private var plugins = Plugins.aktuell
    @State private var adresseZeigen = false
    @State private var neueAdresse = ""
    @State private var leerenFragen = false

    var body: some View {
        NavigationSplitView {
            liste.navigationSplitViewColumnWidth(min: 170, ideal: 200, max: 280)
        } detail: {
            HSplitView {
                vorschau.frame(minWidth: 400, maxWidth: .infinity, maxHeight: .infinity)
                einstellungen.frame(minWidth: 270, idealWidth: 290, maxWidth: 340)
            }
        }
        .toolbar {
            ToolbarItemGroup {
                Button { modell.drehen(modell.auswahl, -1) } label: { Label(T("Links drehen", "Rotate left"), systemImage: "rotate.left") }.disabled(modell.auswahl == nil)
                Button { modell.drehen(modell.auswahl, 1) } label: { Label(T("Rechts drehen", "Rotate right"), systemImage: "rotate.right") }.disabled(modell.auswahl == nil)
                Button { modell.loeschen(modell.auswahl) } label: { Label(T("Seite löschen", "Delete page"), systemImage: "trash") }.disabled(modell.auswahl == nil)
                Button { modell.sichernPDF() } label: { Label(T("Als PDF sichern", "Save as PDF"), systemImage: "square.and.arrow.down") }.disabled(modell.seiten.isEmpty || modell.laeuft)
                Button { modell.teilen() } label: { Label(T("Teilen", "Share"), systemImage: "square.and.arrow.up") }.background(TeilenAnker())
                    .help(T("Teilen: AirDrop, Mail, Nachrichten …", "Share: AirDrop, Mail, Messages …")).disabled(modell.seiten.isEmpty || modell.laeuft || modell.sendet)
                Button { modell.ablegenZeigen = true } label: { Label(T("Ablegen", "File document"), systemImage: "tray.and.arrow.up") }.disabled(modell.seiten.isEmpty || modell.laeuft || modell.sendet)
            }
        }
        .sheet(isPresented: $modell.ablegenZeigen) { AblageBlatt() }
        .alert(T("Das hat nicht geklappt", "Something went wrong"), isPresented: Binding(get: { modell.fehler != nil }, set: { if !$0 { modell.fehler = nil } })) { Button("OK") {} } message: { Text(modell.fehler ?? "") }
        .confirmationDialog(T("Alle Seiten entfernen? Sie sind noch nicht gesichert.", "Remove all pages? They have not been saved."), isPresented: $leerenFragen) {
            Button(T("Entfernen", "Remove"), role: .destructive) { modell.leeren() }
        }
    }

    private var liste: some View {
        List(selection: $modell.auswahl) {
            ForEach(Array(modell.seiten.enumerated()), id: \.element.id) { i, s in
                VStack(spacing: 4) {
                    Image(nsImage: s.mini).resizable().scaledToFit().rotationEffect(.degrees(Double(s.drehung) * 90))
                        .frame(height: 150).shadow(radius: 1)
                    Text("\(i + 1)").font(.caption).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity).padding(.vertical, 4).tag(s.id)
                .contextMenu { Button(T("Seite löschen", "Delete page"), role: .destructive) { modell.loeschen(s.id) } }
            }
            .onMove { modell.seiten.move(fromOffsets: $0, toOffset: $1); modell.gesichert = false }
        }
        .onDeleteCommand { modell.loeschen(modell.auswahl) }
    }

    @ViewBuilder private var vorschau: some View {
        if let s = modell.seiten.first(where: { $0.id == modell.auswahl }) {
            GeometryReader { g in
                let quer = s.drehung % 2 != 0
                Image(decorative: s.bild, scale: 1).resizable().interpolation(.high).scaledToFit()
                    .frame(width: quer ? g.size.height - 40 : g.size.width - 40, height: quer ? g.size.width - 40 : g.size.height - 40)
                    .rotationEffect(.degrees(Double(s.drehung) * 90))
                    .shadow(radius: 4)
                    .frame(width: g.size.width, height: g.size.height)
            }.background(Color(nsColor: .underPageBackgroundColor))
        } else {
            ContentUnavailableView(T("Noch keine Seiten", "No pages yet"), systemImage: "scanner",
                description: Text(suche.geraet.glas ? T("Vorlage auf das Glas legen und „Scannen“ drücken.", "Place the original on the glass and press “Scan”.") : T("Papier einlegen und „Scannen“ drücken.", "Insert paper and press “Scan”.")))
        }
    }

    private var einstellungen: some View {
        VStack(alignment: .leading, spacing: 0) {
            geraet.padding()
            Divider()
            Form {
                Picker(T("Farbe", "Colour"), selection: $modell.farbe) {
                    Text(T("Farbe", "Colour")).tag(ScanAuftrag.Farbe.farbe)
                    Text(T("Graustufen", "Greyscale")).tag(ScanAuftrag.Farbe.grau)
                    Text(T("Schwarzweiß", "Black and white")).tag(ScanAuftrag.Farbe.sw)
                }
                Picker(T("Auflösung", "Resolution"), selection: $modell.dpi) { ForEach(suche.geraet.aufloesungen.contains(modell.dpi) ? suche.geraet.aufloesungen : (suche.geraet.aufloesungen + [modell.dpi]).sorted(), id: \.self) { Text("\($0) dpi").tag($0) } }
                Picker(T("Papier", "Paper"), selection: $modell.format) { ForEach(Format.allCases) { Text($0.titel).tag($0) } }
                Section {
                    if suche.geraet.beidseitig { Toggle(T("Beidseitig", "Both sides"), isOn: $modell.beidseitig) }
                    if !suche.geraet.glas { Toggle(T("Leere Seiten entfernen", "Remove blank pages"), isOn: $modell.leereWeg) }
                    Toggle(T("Automatisch ausrichten", "Straighten automatically"), isOn: $modell.gerade)
                    Toggle(T("Text erkennen (durchsuchbares PDF)", "Recognise text (searchable PDF)"), isOn: $modell.text)
                    if suche.geraet.doppeleinzug { Toggle(T("Doppeleinzug erkennen", "Detect double feeds"), isOn: $modell.doppel) }
                }
            }
            .formStyle(.grouped).disabled(modell.laeuft)
            VStack(spacing: 8) {
                if !modell.meldung.isEmpty { Text(modell.meldung).font(.callout).foregroundStyle(.secondary).lineLimit(2) }
                if modell.laeuft {
                    ProgressView().controlSize(.small)
                    Button(T("Abbrechen", "Cancel")) { modell.abbrechen() }.controlSize(.large)
                } else {
                    Button { modell.scannen(suche) } label: { Text(modell.seiten.isEmpty ? T("Scannen", "Scan") : T("Weitere Seiten scannen", "Scan more pages")).frame(maxWidth: .infinity) }
                        .controlSize(.large).buttonStyle(.borderedProminent)
                        .disabled(suche.zustand != .bereit(papier: true))
                }
                Button { modell.ablegenZeigen = true } label: { Text(T("Ablegen …", "File …")).frame(maxWidth: .infinity) }.controlSize(.large).disabled(modell.seiten.isEmpty || modell.laeuft || modell.sendet)
                HStack {
                    Spacer()
                    Button(T("Leeren", "Clear")) { if modell.gesichert { modell.leeren() } else { leerenFragen = true } }
                }.disabled(modell.seiten.isEmpty || modell.laeuft)
            }.padding()
        }
    }

    private var geraet: some View {
        HStack(spacing: 10) {
            Circle().fill(farbe).frame(width: 10, height: 10)
            VStack(alignment: .leading) {
                Menu {
                    Picker(T("Scanner", "Scanner"), selection: Binding(get: { suche.geraet }, set: { suche.waehlen($0) })) { ForEach(plugins.geraete) { Text($0.name).tag($0) } }.pickerStyle(.inline)
                    Divider()
                    Button(T("Plugin importieren …", "Import plugin …")) { plugins.waehlen() }
                } label: { Text(suche.modell.isEmpty ? suche.geraet.titel : suche.modell).font(.headline).lineLimit(1) }
                    .menuStyle(.borderlessButton).fixedSize().disabled(modell.laeuft)
                Text(lage).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button { neueAdresse = suche.adresse; adresseZeigen = true } label: { Image(systemName: "network") }
                .help(T("Adresse des Scanners", "Scanner address"))
                .popover(isPresented: $adresseZeigen) {
                    VStack(alignment: .leading) {
                        Text(T("Adresse des Scanners", "Scanner address")).font(.headline)
                        Text(T("Wird sonst selbst gefunden.", "Normally found automatically.")).font(.caption).foregroundStyle(.secondary)
                        TextField("192.168.…", text: $neueAdresse).frame(width: 200)
                            .onSubmit { suche.setzen(neueAdresse); adresseZeigen = false }
                        Button(T("Übernehmen", "Apply")) { suche.setzen(neueAdresse); adresseZeigen = false }
                    }.padding()
                }
        }
    }

    private var farbe: Color {
        if modell.laeuft { return .blue }
        switch suche.zustand { case .bereit(let p): return p ? .green : .yellow; case .sucht: return .gray; case .andererMac: return .orange; case .weg: return .red }
    }
    private var lage: String { lagetext(suche, modell) }
}
