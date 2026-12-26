import SwiftUI
import AppKit
import ScreenCaptureKit

/// Eigene Fensterauswahl fürs Teilen: Übersicht mit Vorschaubildern, ein Klick teilt das Fenster sofort.
/// (Der Systemdialog SCContentSharingPicker schloss sich bei der Menüleisten-App beim Klick auf ein Fenster
/// sofort und meldete „abgebrochen“.) Braucht die Freigabe „Bildschirmaufnahme“ in den Systemeinstellungen.
@MainActor
final class WindowPicker: NSObject, NSWindowDelegate {
    static let shared = WindowPicker()

    struct Item: Identifiable {
        let id: CGWindowID
        let window: SCWindow
        let app: String
        let title: String
        var image: CGImage?
    }

    private var panel: NSPanel?
    private var onPick: ((SCWindow) -> Void)?
    private var onCancel: (() -> Void)?

    func present(onPick: @escaping (SCWindow) -> Void, onCancel: @escaping () -> Void) {
        self.onPick = onPick
        self.onCancel = onCancel
        Task { @MainActor in
            let content: SCShareableContent
            do {
                content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
            } catch {
                SIPManager.shared.log(L("Fensterliste: \(error.localizedDescription)"))
                self.noPermission()
                return
            }
            let own = Bundle.main.bundleIdentifier
            var items = content.windows
                .filter { w in
                    w.windowLayer == 0 && w.frame.width >= 120 && w.frame.height >= 80 && w.isOnScreen
                        && w.owningApplication?.bundleIdentifier != own
                        && w.owningApplication?.bundleIdentifier != "com.apple.dock"
                }
                .map { w in
                    Item(id: w.windowID, window: w, app: w.owningApplication?.applicationName ?? "?",
                         title: w.title ?? "")
                }
            self.show(items)
            // Vorschaubilder nachladen
            for i in items.indices {
                let w = items[i].window
                let cfg = SCStreamConfiguration()
                let k = min(1, 360 / max(w.frame.width, 1))
                cfg.width = Int(w.frame.width * k * 2)
                cfg.height = Int(w.frame.height * k * 2)
                cfg.showsCursor = false
                if let img = try? await SCScreenshotManager.captureImage(
                    contentFilter: SCContentFilter(desktopIndependentWindow: w), configuration: cfg) {
                    items[i].image = img
                    self.show(items)
                }
            }
        }
    }

    private func show(_ items: [Item]) {
        if panel == nil {
            let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 820, height: 560),
                            styleMask: [.titled, .closable, .resizable, .fullSizeContentView],
                            backing: .buffered, defer: false)
            p.title = L("Fenster teilen")
            p.level = .modalPanel
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            p.isReleasedWhenClosed = false
            p.delegate = self
            p.center()
            panel = p
        }
        panel?.contentView = NSHostingView(rootView: WindowPickerView(items: items) { [weak self] w in
            self?.pick(w)
        })
        if panel?.isVisible == false {
            NSApp.activate(ignoringOtherApps: true)
            panel?.makeKeyAndOrderFront(nil)
        }
    }

    private func pick(_ w: SCWindow) {
        let cb = onPick
        onPick = nil; onCancel = nil
        panel?.orderOut(nil)
        panel?.contentView = nil
        cb?(w)
    }

    func windowWillClose(_ notification: Notification) {
        let cb = onCancel
        onPick = nil; onCancel = nil
        panel?.contentView = nil
        cb?()
    }

    private func noPermission() {
        permissionAlert()
        let cb = onCancel
        onPick = nil; onCancel = nil
        cb?()
    }

    func permissionAlert() {
        let a = NSAlert()
        a.messageText = L("Bildschirmaufnahme nicht freigegeben")
        a.informativeText = L("Zum Teilen braucht Telrise Softphone die Freigabe „Bildschirm- und Systemaudioaufnahme“ in den Systemeinstellungen (Datenschutz & Sicherheit). Danach Telrise Softphone neu starten. Ist sie dort schon eingeschaltet, gilt sie für eine frühere Fassung der App: Telrise Softphone mit „–“ aus der Liste entfernen, noch einmal teilen und neu freigeben.")
        a.addButton(withTitle: L("Systemeinstellungen öffnen"))
        a.addButton(withTitle: L("Abbrechen"))
        NSApp.activate(ignoringOtherApps: true)
        if a.runModal() == .alertFirstButtonReturn,
           let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") {
            NSWorkspace.shared.open(url)
        }
    }
}

private struct WindowPickerView: View {
    let items: [WindowPicker.Item]
    let pick: (SCWindow) -> Void

    var body: some View {
        ScrollView {
            if items.isEmpty {
                Text("Keine Fenster gefunden").foregroundStyle(.secondary).padding(40)
            }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 220, maximum: 300), spacing: 16)], spacing: 16) {
                ForEach(items) { it in
                    Button { pick(it.window) } label: { Tile(item: it) }
                        .buttonStyle(.plain)
                        .help("\(it.app) – \(it.title) teilen")
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 40)
            .padding(.bottom, 20)
        }
        .frame(minWidth: 500, minHeight: 300)
    }

    private struct Tile: View {
        let item: WindowPicker.Item
        @State private var hover = false
        var body: some View {
            VStack(spacing: 6) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8).fill(Color.gray.opacity(0.15))
                    if let img = item.image {
                        Image(decorative: img, scale: 2).resizable().aspectRatio(contentMode: .fit).padding(6)
                    } else {
                        Image(systemName: "macwindow").font(.system(size: 32)).foregroundStyle(.secondary)
                    }
                }
                .frame(height: 150)
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(hover ? Color.accentColor : .clear, lineWidth: 3))
                Text(item.app).font(.system(size: 12, weight: .semibold)).lineLimit(1)
                Text(item.title.isEmpty ? " " : item.title).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
            }
            .contentShape(Rectangle())
            .onHover { hover = $0 }
        }
    }
}
