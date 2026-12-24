import SwiftUI
import ServiceManagement

/// Eigenständige App „Telrise Fax“ für Macs ohne Scanner: dasselbe Programm, nur mit Drucker und Fax-Zugang.
/// Welche der beiden es ist, steht in der Info.plist (NurFax, setzt bauen.command mit FAX=1).
let nurFax = Bundle.main.object(forInfoDictionaryKey: "NurFax") as? Bool == true

@MainActor final class FaxDelegat: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let symbol = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let anmeldung = NSMenuItem(title: T("Bei der Anmeldung starten", "Start at login"), action: #selector(anmeldungUmschalten), keyEquivalent: "")
    private var fenster: NSWindow?

    func applicationDidFinishLaunching(_ n: Notification) {
        let b = NSImage(systemSymbolName: "faxmachine", accessibilityDescription: "Telrise Fax"); b?.isTemplate = true
        symbol.button?.image = b; symbol.button?.toolTip = "Telrise Fax"
        let m = NSMenu(); m.delegate = self
        for e in [NSMenuItem(title: T("Einstellungen …", "Settings …"), action: #selector(einstellungenZeigen), keyEquivalent: ""), anmeldung, .separator(),
                  NSMenuItem(title: T("Telrise Fax beenden", "Quit Telrise Fax"), action: #selector(beenden), keyEquivalent: "")] { e.target = self; m.addItem(e) }
        symbol.menu = m
        einstellungenOeffnen = { [weak self] in self?.einstellungenZeigen() }
        NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: nil, queue: .main) { _ in
            DispatchQueue.main.async { if !NSApp.windows.contains(where: { $0.isVisible && $0.styleMask.contains(.titled) }) { NSApp.setActivationPolicy(.accessory) } }
        }
        let d = UserDefaults.standard
        if Bundle.main.bundlePath.hasPrefix("/Applications/"), !d.bool(forKey: "anmeldungGesetzt") { d.set(true, forKey: "anmeldungGesetzt"); try? SMAppService.mainApp.register() }
        Faxdrucker.aktuell.start()
        let e = NSAppleEventManager.shared().currentAppleEvent
        if !(e?.eventID == kAEOpenApplication && e?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem) { einstellungenZeigen() }
    }
    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool { if !hasVisibleWindows { einstellungenZeigen() }; return false }
    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { false }
    func menuWillOpen(_ m: NSMenu) { anmeldung.state = SMAppService.mainApp.status == .enabled ? .on : .off }

    @objc func einstellungenZeigen() {
        if fenster == nil {
            let f = NSWindow(contentViewController: NSHostingController(rootView: Form { FaxEinstellungen() }.formStyle(.grouped).frame(width: 520, height: 330)))
            f.styleMask = [.titled, .closable]; f.title = "Telrise Fax"; f.isReleasedWhenClosed = false; f.center(); fenster = f
        }
        NSApp.setActivationPolicy(.regular); fenster?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
    }
    @objc private func anmeldungUmschalten() {
        do {
            if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() } else { try SMAppService.mainApp.register() }
            if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
        } catch { NSAlert(error: error).runModal() }
    }
    @objc private func beenden() { NSApp.terminate(nil) }
}

struct FaxApp: App {
    @NSApplicationDelegateAdaptor(FaxDelegat.self) var delegat
    var body: some Scene {
        MenuBarExtra("Telrise Fax", isInserted: .constant(false)) { EmptyView() }.commands {
            CommandGroup(replacing: .appSettings) { Button(T("Einstellungen …", "Settings …")) { delegat.einstellungenZeigen() }.keyboardShortcut(",") }
            CommandGroup(replacing: .newItem) {}
        }
    }
}

/// Öffnet die Einstellungen der App, die gerade läuft.
@MainActor var einstellungenOeffnen: () -> Void = { Menueleiste.aktuell?.einstellungenZeigen() }
