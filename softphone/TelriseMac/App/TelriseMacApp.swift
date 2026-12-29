import SwiftUI
import AppKit
import Combine

/// Menüleisten-App (kein Dock-Symbol, kein Hauptfenster):
///   Softphone / Telefonsteuerung · Anrufliste · Wähltastatur · Einstellungen
/// Anrufe erscheinen als Call-Toast unten rechts.
@main
struct TelriseMacApp: App {
    @NSApplicationDelegateAdaptor(MacAppDelegate.self) private var appDelegate

    var body: some Scene {
        // Menüleiste: eigenes NSStatusItem (StatusBarController) – zuverlässiger als MenuBarExtra und mit Popover.
        // Einstellungen: eigenes Fenster (SettingsWindow).
        Settings { EmptyView() }
    }
}

/// tel:/sip:/callto:-Links (z.B. aus Kontakte, Safari, Mail), xmpp:name@domain und telrise://dial/<nummer>.
enum URLRouter {
    @MainActor
    static func handle(_ url: URL) {
        guard let scheme = url.scheme?.lowercased() else { return }
        switch scheme {
        case "tel", "sip", "callto", "sips":
            var s = url.absoluteString
            if let r = s.range(of: ":") { s = String(s[r.upperBound...]) }
            s = s.replacingOccurrences(of: "//", with: "")
            s = s.removingPercentEncoding ?? s
            if let semi = s.firstIndex(of: ";") { s = String(s[..<semi]) }
            // tel:+4930…,,4711 (Einwahl aus einem Kalendereintrag): PIN erst nach dem Verbinden als Töne
            let nachwahl = scheme.hasPrefix("sip") ? "" : DialInput.nachwahl(&s)
            let number = scheme.hasPrefix("sip") ? s : s.filter { "0123456789*#+".contains($0) }
            guard !number.isEmpty else { return }
            guard DialInput.linkAllowed(number) else {
                SIPManager.shared.log(L("Link mit Steuercode nicht gewählt"))
                return
            }
            // Erst nachfragen: Ein Link (Webseite, Mail, andere App) soll nicht von selbst wählen
            NSApp.activate(ignoringOtherApps: true)
            let frage = NSAlert()
            frage.messageText = L("Nummer aus einem Link anrufen?")
            frage.informativeText = number
            frage.addButton(withTitle: L("Anrufen"))
            frage.addButton(withTitle: L("Abbrechen"))
            guard frage.runModal() == .alertFirstButtonReturn else { return }
            SIPManager.shared.nachwahl = nachwahl.isEmpty ? nil : (number, nachwahl)
            dial(number)
        case "xmpp":
            guard let adresse = xmppAdresse(url) else { return }
            StatusBarController.shared.chatZeigen(adresse)
        case "telrise":
            if let link = SetupLink(url) {
                // Einrichtung per Link aus telrise (Mail mit QR-Code): erst nachfragen
                NSApp.activate(ignoringOtherApps: true)
                let alert = NSAlert()
                alert.messageText = L("Telrise Softphone einrichten?")
                alert.informativeText = link.summary
                alert.addButton(withTitle: L("Einrichten"))
                alert.addButton(withTitle: L("Abbrechen"))
                if alert.runModal() == .alertFirstButtonReturn {
                    link.apply()
                    SettingsWindow.shared.show()
                }
            } else if url.host == "dial" { StatusBarController.shared.show(number: url.lastPathComponent) }
        default: break
        }
    }

    /// Adresse aus `xmpp:name@domain/ressource?message;body=…` bzw. `xmpp://konto@server/name@domain`; der Text wird nicht übernommen.
    static func xmppAdresse(_ url: URL) -> String? {
        var s = String(url.absoluteString.dropFirst("xmpp:".count).prefix { $0 != "?" && $0 != "#" })
        if s.hasPrefix("//") {
            s = String(s.dropFirst(2))
            if let i = s.firstIndex(of: "/"), s[i...].contains("@") { s = String(s[s.index(after: i)...]) }
        }
        s = s.removingPercentEncoding ?? s
        return ChatModell.gueltigeAdresse(s) ? ChatModell.normal(s) : nil
    }

    /// Wählt je nach Modus über den Mac oder am Tischtelefon.
    @MainActor
    static func dial(_ number: String, video: Bool = false) {
        switch PhoneSettings.shared.macMode {
        case .softphone:
            CallCenter.shared.startOutgoing(number: number, video: video)
        case .deskPhone:
            DeskPhoneController.shared.dial(number)
            // Der Tischtelefon-Status meldet den Anruf nicht immer mit Nummer: hier merken
            CallHistory.shared.noteDeskDial(number)
        }
    }
}

final class MacAppDelegate: NSObject, NSApplicationDelegate {
    private var cancellables = Set<AnyCancellable>()
    /// Verhindert App Nap: Ohne sichtbares Fenster drosselt macOS die App nach kurzer Zeit, dann laufen
    /// SIP-Timer und Keepalives nicht mehr und die Anmeldung geht verloren.
    private var activity: NSObjectProtocol?
    /// SIGTERM (pkill, Abmelden/Neustart des Macs, Build-Skript) beendet die App sonst ohne
    /// applicationWillTerminate – dann bliebe die Anmeldung am CME hängen.
    private var sigterm: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        PhoneSettings.shared.kalenderZugangAblegen()
        activity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical],
            reason: L("Telrise Softphone hält die Anmeldung an der Telefonanlage"))
        signal(SIGTERM, SIG_IGN)
        let src = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        src.setEventHandler { NSApp.terminate(nil) }
        src.resume()
        sigterm = src
        MainActor.assumeIsolated {
            let settings = PhoneSettings.shared
            LobbyWatcher.shared.start()
            SIPManager.shared.addCallStateHandler { call, state in
                MainActor.assumeIsolated {
                    switch state {
                    case .StreamsRunning: CallHistory.shared.softphoneConnected(id: call.id)
                    case .Released:
                        CallHistory.shared.softphoneEnded(
                            id: call.id, incoming: call.isIncoming, number: call.remote, name: call.displayName,
                            start: Date().addingTimeInterval(-TimeInterval(call.duration)), duration: call.duration)
                    default: break
                    }
                }
            }
            SIPManager.shared.start()
            SIPManager.shared.applySavedAudioDevices()
            StatusBarController.shared.setup()
            ToastController.shared.setup()
            Provisioning.refresh()
            // Erster Start: Einstellungen zeigen, sonst sieht man außer dem Menüleisten-Symbol nichts
            if !settings.isConfigured { SettingsWindow.shared.show() }

            // Statusabo für das Tischtelefon, sobald der Mac angemeldet ist und der Modus passt
            Publishers.CombineLatest(SIPManager.shared.$registration.removeDuplicates(), settings.$macMode.removeDuplicates())
                .receive(on: RunLoop.main)
                .sink { reg, mode in
                    MainActor.assumeIsolated {
                        SIPManager.shared.setRingerEnabled(mode == .softphone)
                        if case .ok = reg, mode == .deskPhone {
                            DeskPhoneController.shared.startMonitoring()
                        } else if mode == .softphone {
                            DeskPhoneController.shared.stopMonitoring()
                        }
                    }
                }
                .store(in: &cancellables)

            // Einstellungen aus telrise regelmäßig auffrischen (z.B. neues Local-Push-Secret, Voicemail-Nummer)
            Timer.scheduledTimer(withTimeInterval: 3600, repeats: true) { _ in
                Task { @MainActor in Provisioning.refresh() }
            }
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        MainActor.assumeIsolated { urls.forEach(URLRouter.handle) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    /// App im Finder/Launchpad erneut geöffnet: Einstellungen zeigen (es gibt kein Hauptfenster).
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        MainActor.assumeIsolated { SettingsWindow.shared.show() }
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            DeskPhoneController.shared.stopMonitoring()
            // Über Kamailio bewusst KEIN Abmelden: dort teilen sich mehrere Geräte einer Rufnummer einen Pool –
            // ein Abmelden des Macs würde auch iPhone und iPad bei CME austragen.
        }
    }
}

/// Einstellungsfenster (statt Settings-Scene, damit es sich überall öffnen lässt).
@MainActor
final class SettingsWindow {
    static let shared = SettingsWindow()
    private var window: NSWindow?

    func show() {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 740, height: 580),
                             styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
            w.title = L("Telrise Softphone – Einstellungen")
            w.isReleasedWhenClosed = false
            w.contentView = NSHostingView(rootView: MacSettingsView()
                .environmentObject(SIPManager.shared)
                .environmentObject(PhoneSettings.shared)
                .environmentObject(DeskPhoneController.shared))
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}
