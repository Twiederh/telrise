import SwiftUI
import Combine
import ServiceManagement

/// DR-Scan wohnt in der Menüleiste: Symbol mit Menü, das Fenster kommt nur bei Bedarf.
/// Im Dock steht die App nur, solange ein Fenster offen ist (dann gibt es auch Menüs und Tastenkürzel).
@MainActor final class Menueleiste: NSObject, NSMenuDelegate, NSWindowDelegate {
    static weak var aktuell: Menueleiste?
    var hauptansicht: NSView? { haupt?.contentView }
    let suche = Suche(), modell = Modell()
    private let symbol = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let menue = NSMenu()
    private var haupt: NSWindow?, einstellungen: NSWindow?
    private var abos: Set<AnyCancellable> = []

    private lazy var lage = eintrag("", nil)
    private lazy var seiten = eintrag("", nil)
    private lazy var scannen = eintrag(T("Scannen", "Scan"), #selector(jetztScannen))
    private lazy var abbrechen = eintrag(T("Scan abbrechen", "Cancel scan"), #selector(scanAbbrechen))
    private lazy var ablegen = eintrag(T("Ablegen …", "File …"), #selector(jetztAblegen))
    private lazy var anmeldung = eintrag(T("Bei der Anmeldung starten", "Start at login"), #selector(anmeldungUmschalten))

    func start(fensterZeigen: Bool) {
        Self.aktuell = self
        menue.delegate = self; menue.autoenablesItems = false
        for e in [lage, seiten, .separator(), scannen, abbrechen, ablegen, eintrag(T("Fenster öffnen", "Open window"), #selector(fensterOeffnen)), .separator(),
                  anmeldung, eintrag(T("Einstellungen …", "Settings …"), #selector(einstellungenZeigen)), .separator(),
                  eintrag(T("DR-Scan beenden", "Quit DR-Scan"), #selector(beenden))] { menue.addItem(e) }
        symbol.menu = menue
        symbol.autosaveName = "DR-Scan"
        // objectWillChange kommt vor der Änderung, deshalb einen Durchlauf später
        suche.objectWillChange.merge(with: modell.objectWillChange).receive(on: DispatchQueue.main).sink { [weak self] _ in self?.auffrischen() }.store(in: &abos)
        modell.$fehler.receive(on: DispatchQueue.main).sink { [weak self] f in if f != nil { self?.fensterOeffnen() } }.store(in: &abos)
        for n in [NSWindow.willCloseNotification, NSWindow.didBecomeKeyNotification] {
            NotificationCenter.default.publisher(for: n).receive(on: DispatchQueue.main).sink { [weak self] _ in self?.dockAnpassen() }.store(in: &abos)
        }
        adresseUebernehmen()
        auffrischen()
        ersterStart()
        suche.start()
        Faxdrucker.aktuell.start()
        Task.detached(priority: .utility) { Bild.vorwaermen() }
        if fensterZeigen { fensterOeffnen() }
    }

    private func eintrag(_ t: String, _ a: Selector?) -> NSMenuItem {
        let e = NSMenuItem(title: t, action: a, keyEquivalent: ""); e.target = self; e.isEnabled = a != nil
        return e
    }

    private func auffrischen() {
        let n = modell.seiten.count, offen = n > 0 && !modell.gesichert
        lage.title = (suche.modell.isEmpty ? suche.geraet.titel : suche.modell) + ": " + lagetext(suche, modell)
        seiten.title = (n == 1 ? T("1 Seite", "1 page") : T("\(n) Seiten", "\(n) pages")) + (offen ? T(", noch nicht gesichert", ", not saved yet") : T(", gesichert", ", saved"))
        seiten.isHidden = n == 0
        scannen.title = n == 0 ? T("Scannen", "Scan") : T("Weitere Seiten scannen", "Scan more pages")
        scannen.isHidden = modell.laeuft; scannen.isEnabled = suche.zustand == .bereit(papier: true)
        abbrechen.isHidden = !modell.laeuft
        ablegen.isEnabled = n > 0 && !modell.laeuft && !modell.sendet
        guard let k = symbol.button else { return }
        let b = NSImage(systemSymbolName: modell.laeuft || modell.sendet ? "scanner.fill" : "scanner", accessibilityDescription: "DR-Scan"); b?.isTemplate = true
        k.image = b; k.imagePosition = .imageLeading
        k.title = offen ? " \(n)" : ""
        k.toolTip = lage.title
    }

    func menuWillOpen(_ m: NSMenu) {
        suche.anstossen()
        anmeldung.state = SMAppService.mainApp.status == .enabled ? .on : .off
    }

    // MARK: Fenster

    @objc func fensterOeffnen() {
        if haupt == nil {
            let h = NSHostingController(rootView: Hauptansicht().environmentObject(suche).environmentObject(modell).frame(minWidth: 900, minHeight: 600))
            h.sceneBridgingOptions = [.toolbars]
            let f = NSWindow(contentViewController: h)
            f.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
            f.title = "DR-Scan"; f.isReleasedWhenClosed = false; f.delegate = self
            f.setContentSize(NSSize(width: 1100, height: 760)); f.center()
            f.setFrameAutosaveName("DR-Scan Hauptfenster")
            haupt = f
        }
        suche.dauerhaft = true
        nachVorn(haupt!)
    }

    @objc func einstellungenZeigen() {
        if einstellungen == nil {
            let f = NSWindow(contentViewController: NSHostingController(rootView: Einstellungen()))
            f.styleMask = [.titled, .closable]; f.title = T("Einstellungen", "Settings"); f.isReleasedWhenClosed = false; f.center()
            einstellungen = f
        }
        nachVorn(einstellungen!)
    }

    private func nachVorn(_ f: NSWindow) {
        NSApp.setActivationPolicy(.regular)
        if f.isMiniaturized { f.deminiaturize(nil) }
        f.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ n: Notification) { if (n.object as? NSWindow) === haupt { suche.dauerhaft = false } }

    private func dockAnpassen() {
        let offen = NSApp.windows.contains { ($0.isVisible || $0.isMiniaturized) && $0.styleMask.contains(.titled) && $0.level == .normal }
        let soll: NSApplication.ActivationPolicy = offen ? .regular : .accessory
        if NSApp.activationPolicy() != soll { NSApp.setActivationPolicy(soll) }
    }

    // MARK: Befehle

    @objc private func jetztScannen() { fensterOeffnen(); modell.scannen(suche) }
    @objc private func scanAbbrechen() { modell.abbrechen() }
    @objc private func jetztAblegen() { fensterOeffnen(); modell.ablegenZeigen = true }
    @objc private func beenden() { NSApp.terminate(nil) }

    // MARK: Anmeldeobjekt

    @objc private func anmeldungUmschalten() {
        do {
            if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() } else { try SMAppService.mainApp.register() }
            if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
        } catch { fensterOeffnen(); modell.fehler = error.localizedDescription }
    }

    /// Bis 1.3.0 war eine Paperless-Adresse voreingestellt und wurde deshalb nie gespeichert.
    /// Wer dort schon einen Token eingetragen hat, behält sie; neue Installationen beginnen leer.
    private func adresseUebernehmen() {
        let d = UserDefaults.standard
        guard !d.bool(forKey: "paperlessUebernommen") else { return }
        d.set(true, forKey: "paperlessUebernommen")
        if d.object(forKey: "paperless") == nil, Schluesselbund.vorhanden(), let a = Bundle.main.object(forInfoDictionaryKey: "PaperlessBisher") as? String { d.set(a, forKey: "paperless") }
    }

    /// Einmalig einschalten, danach entscheidet nur noch der Benutzer. Nicht aus dem Bauordner heraus.
    private func ersterStart() {
        guard Bundle.main.bundlePath.hasPrefix("/Applications/"), !UserDefaults.standard.bool(forKey: "anmeldungGesetzt") else { return }
        UserDefaults.standard.set(true, forKey: "anmeldungGesetzt")
        try? SMAppService.mainApp.register()
    }
}

@MainActor func lagetext(_ suche: Suche, _ modell: Modell) -> String {
    if modell.laeuft { return T("Scannt …", "Scanning …") }
    switch suche.zustand {
    case .bereit(true) where suche.geraet.glas: return T("Bereit, Vorlage auf das Glas legen", "Ready, place the original on the glass")
    case .bereit(true): return T("Bereit, Papier liegt ein", "Ready, paper loaded")
    case .bereit(false): return T("Bereit, kein Papier", "Ready, no paper")
    case .sucht: return T("Wird gesucht …", "Searching …")
    case .andererMac: return suche.geraet.glas ? T("Gerade beschäftigt", "Busy at the moment") : T("Wird von einem anderen Mac benutzt", "In use by another Mac")
    case .weg: return T("Nicht erreichbar, versuche es weiter", "Not reachable, still trying")
    }
}
