import Foundation
import Combine
import ScreenCaptureKit
import AppKit
import TELRISESIP

/// Bildschirm teilen im Gespräch: Statt der Kamera geht der ausgewählte Bildschirm, eine App oder ein Fenster
/// über den vorhandenen Videostrom an die Gegenstelle (kein BFCP, also mit jeder Gegenstelle, die Video kann).
/// Die Auswahl macht der Systemdialog von macOS (SCContentSharingPicker); dafür braucht die App keine
/// Freigabe „Bildschirmaufnahme“ in den Systemeinstellungen.
@MainActor
final class ScreenShare: NSObject, ObservableObject, SCContentSharingPickerObserver {
    static let shared = ScreenShare()

    /// Gespräch, in dem gerade geteilt wird
    @Published private(set) var callId: String?
    private var pendingCall: String?
    private var callsSub: AnyCancellable?

    /// SCContentFilter über Threads reichen (der Rückruf des Dialogs kommt nicht unbedingt auf dem Main-Thread)
    private struct FilterBox: @unchecked Sendable { let filter: SCContentFilter }

    private override init() {
        super.init()
        let p = SCContentSharingPicker.shared
        var cfg = SCContentSharingPickerConfiguration()
        cfg.allowedPickerModes = [.singleDisplay]
        cfg.excludedBundleIDs = [Bundle.main.bundleIdentifier ?? ""]
        p.defaultConfiguration = cfg
        p.maximumStreamCount = 1
        p.add(self)
        // Aufnahme von außen beendet (Freigabe-Symbol in der Menüleiste, Fenster geschlossen …): zurück zur Kamera
        NotificationCenter.default.addObserver(forName: Notification.Name("TelriseScreenStopped"), object: nil,
                                               queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.callId != nil else { return }
                SIPManager.shared.log(L("Bildschirmfreigabe vom System beendet"))
                self.stop()
            }
        }
        // Gespräch weg: Freigabe aufräumen
        callsSub = SIPManager.shared.$calls.sink { [weak self] calls in
            guard let self, let id = self.callId, !calls.contains(where: { $0.id == id }) else { return }
            self.callEnded(id)
        }
    }

    func isSharing(_ id: String) -> Bool { callId == id }

    /// Auswahldialog zeigen; die Freigabe startet, sobald etwas ausgewählt ist
    /// Menü an der Maus: Bildschirm, App oder Fenster – dann der Systemdialog genau für diese Art
    func start(callId id: String) {
        pendingCall = id
        let menu = NSMenu()
        for (title, mode) in [(L("Fenster …"), SCShareableContentStyle.window), (L("Bildschirm …"), .display)] {
            let item = NSMenuItem(title: title, action: #selector(pick(_:)), keyEquivalent: "")
            item.target = self
            item.tag = mode.rawValue
            menu.addItem(item)
        }
        menuCall = id
        NSApp.activate(ignoringOtherApps: true)
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    /// Bildschirm ohne Auswahldialog teilen: den, auf dem die Maus steht. Die eigenen Fenster (Leiste, Toast,
    /// Video) bleiben draußen, die Gegenseite sieht sie nicht.
    private func shareDisplay(callId id: String) {
        Task { @MainActor in
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
                let mouse = NSEvent.mouseLocation
                let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main
                let did = (screen?.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value
                guard let display = content.displays.first(where: { $0.displayID == did }) ?? content.displays.first else {
                    SIPManager.shared.log(L("Bildschirmfreigabe: kein Bildschirm gefunden"))
                    return
                }
                let own = content.applications.filter { $0.bundleIdentifier == Bundle.main.bundleIdentifier }
                self.pendingCall = id
                self.apply(SCContentFilter(display: display, excludingApplications: own, exceptingWindows: []),
                           target: .display(display.displayID))
            } catch {
                SIPManager.shared.log(L("Bildschirmfreigabe: \(error.localizedDescription)"))
                WindowPicker.shared.permissionAlert()
            }
        }
    }

    /// Gespräch, für das das Menü offen war (pendingCall kann bis zur Auswahl schon zurückgesetzt sein)
    private var menuCall: String?

    @objc private func pick(_ item: NSMenuItem) {
        guard let style = SCShareableContentStyle(rawValue: item.tag), let id = menuCall else { return }
        pendingCall = id
        if style == .window {
            // eigene Übersicht: Klick teilt sofort
            WindowPicker.shared.present(onPick: { [weak self] w in
                guard let self else { return }
                self.pendingCall = id
                self.apply(SCContentFilter(desktopIndependentWindow: w), target: .window(w.windowID))
                // geteiltes Fenster nach vorn: seine App aktivieren (ein bestimmtes Fenster einer fremden App
                // heben ginge nur mit der Freigabe „Bedienungshilfen“)
                if let pid = w.owningApplication?.processID {
                    NSRunningApplication(processIdentifier: pid)?.activate()
                }
            }, onCancel: { [weak self] in
                SIPManager.shared.log(L("Fensterauswahl geschlossen"))
                if self?.callId == nil { self?.pendingCall = nil }
            })
            return
        }
        if style == .display {
            shareDisplay(callId: id)
            return
        }
        let p = SCContentSharingPicker.shared
        p.isActive = true
        // Menüleisten-App: ohne Aktivierung wertet macOS den Klick auf ein Fenster als Abbruch
        NSApp.activate(ignoringOtherApps: true)
        p.present(using: style)
    }

    func stop() {
        guard let id = callId else { return }
        callId = nil
        SCContentSharingPicker.shared.isActive = false
        let err = telrisesip_set_screen(id, false)
        telrisesip_screen_filter(nil)
        SIPManager.shared.log(err == 0 ? L("Bildschirmfreigabe beendet, wieder Kamera") : L("Bildschirmfreigabe beenden: Fehler \(err)"))
    }

    /// Gespräch beendet: Freigabe aufräumen (ohne Umschalten, das Gespräch ist weg)
    func callEnded(_ id: String) {
        guard callId == id else { return }
        callId = nil
        SCContentSharingPicker.shared.isActive = false
        telrisesip_screen_filter(nil)
    }

    private func apply(_ filter: SCContentFilter, target: ScreenMarker.Target?) {
        guard let id = pendingCall ?? callId else {
            SIPManager.shared.log(L("Bildschirmfreigabe: Auswahl ohne Gespräch verworfen"))
            return
        }
        // Läuft schon: nur die Auswahl der laufenden Aufnahme ändern (z. B. Fenster statt Bildschirm)
        if callId == id, telrisesip_screen_update(Unmanaged.passUnretained(filter).toOpaque()) == 0 {
            SIPManager.shared.log(L("Bildschirmfreigabe geändert: \(Self.describe(filter))"))
            ScreenMarker.shared.setTarget(target)
            pendingCall = nil
            return
        }
        telrisesip_screen_filter(Unmanaged.passUnretained(filter).toOpaque())
        let err = telrisesip_set_screen(id, true)
        if err == 0 {
            ScreenMarker.shared.setTarget(target)
            callId = id
            SIPManager.shared.log(L("Bildschirmfreigabe: \(Self.describe(filter))") + " \(Int(filter.contentRect.width))x\(Int(filter.contentRect.height))")
        } else {
            telrisesip_screen_filter(nil)
            SIPManager.shared.log(err == ENOTSUP ? L("Bildschirm teilen geht nur in einem Gespräch mit Video")
                                                 : L("Bildschirmfreigabe: Fehler \(err)"))
        }
        pendingCall = nil
    }

    private static func describe(_ f: SCContentFilter) -> String {
        switch f.style {
        case .window: return "Fenster"
        case .application: return "App"
        case .display: return "Bildschirm"
        default: return "Auswahl"
        }
    }

    // MARK: SCContentSharingPickerObserver

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter,
                                          for stream: SCStream?) {
        let box = FilterBox(filter: filter)
        let hasStream = stream != nil
        Task { @MainActor in
            SIPManager.shared.log(L("Bildschirmfreigabe: Auswahl \(Self.describe(box.filter))\(hasStream ? L(" (laufende Aufnahme)") : "")"))
            self.apply(box.filter, target: nil)
        }
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        Task { @MainActor in
            SIPManager.shared.log(L("Bildschirmfreigabe: Auswahl abgebrochen"))
            self.pendingCall = nil
            if self.callId == nil { SCContentSharingPicker.shared.isActive = false }
        }
    }

    nonisolated func contentSharingPickerStartDidFailWithError(_ error: Error) {
        let text = error.localizedDescription
        Task { @MainActor in
            self.pendingCall = nil
            SIPManager.shared.log(L("Bildschirmfreigabe: \(text)"))
        }
    }
}
