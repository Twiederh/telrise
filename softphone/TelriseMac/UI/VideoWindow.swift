import SwiftUI
import AppKit

/// Videobild eines Softphone-Gesprächs in einem eigenen Fenster: frei verschiebbar (am Bild ziehen), Größe an den
/// Rändern änderbar (Seitenverhältnis 16:9), schwebt über anderen Fenstern. Position und Größe merkt sich macOS
/// (Autosave-Name). Schließen schaltet das Video des Gesprächs ab.
@MainActor
final class VideoWindowController: NSObject, NSWindowDelegate {
    static let shared = VideoWindowController()

    private var panel: NSPanel?
    private var callId: String?
    /// Lage vor dem Bildschirmteilen (danach dorthin zurück)
    private var frameBeforeShare: NSRect?

    /// Bildschirmteilen mit Leiste oben: Bild nur in der Leiste, Fenster weg
    private var suppressed = false

    /// Vom ShareBarController: Teilen an/aus und in welcher Anordnung
    func shareChanged(sharing on: Bool, corner: Bool) {
        if on && !corner {
            suppressed = true
            panel?.orderOut(nil)
            panel?.contentView = nil
            return
        }
        if suppressed {
            suppressed = false
            if let callId { show(callId: callId) }
        }
        sharing(on && corner)
    }

    private func sharing(_ on: Bool) {
        guard let panel, panel.isVisible, let screen = panel.screen ?? NSScreen.main else {
            if !on { frameBeforeShare = nil }
            return
        }
        if on {
            if frameBeforeShare == nil { frameBeforeShare = panel.frame }
            let f = screen.visibleFrame
            let w: CGFloat = 320, h = w * 9 / 16
            let toast = ToastController.shared.panelFrame
            let x = (toast?.maxX ?? f.maxX - 16) - w
            let y = (toast.map { $0.maxY + 8 } ?? f.minY + 16)
            panel.setFrame(NSRect(x: x, y: min(y, f.maxY - h), width: w, height: h), display: true, animate: true)
        } else if let old = frameBeforeShare {
            frameBeforeShare = nil
            panel.setFrame(old, display: true, animate: true)
        }
    }

    /// Zeigt das Fenster für dieses Gespräch (bzw. lässt es offen)
    func show(callId: String) {
        self.callId = callId
        if suppressed { return }
        if panel == nil {
            let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 640, height: 360),
                            styleMask: [.titled, .closable, .resizable, .fullSizeContentView, .nonactivatingPanel],
                            backing: .buffered, defer: false)
            p.title = "Video"
            p.titlebarAppearsTransparent = true
            p.titleVisibility = .hidden
            p.isMovableByWindowBackground = true
            p.isFloatingPanel = true
            p.level = .floating
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            p.hidesOnDeactivate = false
            p.backgroundColor = .black
            p.contentAspectRatio = NSSize(width: 16, height: 9)
            p.contentMinSize = NSSize(width: 256, height: 144)
            p.delegate = self
            p.center()
            // stellt Position und Größe des letzten Gesprächs wieder her (und speichert Änderungen)
            p.setFrameAutosaveName("TelriseVideo")
            panel = p
        }
        // Inhalt bei jedem Einblenden neu: beim Ausblenden wird er verworfen, damit die Kamera-Vorschau stoppt
        if panel?.contentView == nil || panel?.isVisible == false {
            panel?.contentView = NSHostingView(rootView: VideoWindowView())
            panel?.orderFrontRegardless()
        }
    }

    /// Gespräch ohne Video bzw. beendet
    func hide() {
        callId = nil
        suppressed = false
        // Lage von vor dem Teilen fürs nächste Gespräch merken (Autosave)
        if let old = frameBeforeShare { panel?.setFrame(old, display: false); frameBeforeShare = nil }
        panel?.orderOut(nil)
        panel?.contentView = nil
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // Schließen = Video aus (das Gespräch läuft weiter)
        if let callId { SIPManager.shared.setVideo(callId: callId, enabled: false) }
        hide()
        return false
    }
}

/// Gegenstelle füllt das Fenster, eigene Kamera klein unten rechts (proportional zur Fenstergröße).
private struct VideoWindowView: View {
    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .bottomTrailing) {
                NativeVideoView(role: .remote)
                let w = max(96, geo.size.width / 4)
                // Eigenansicht: Bilder der Kamera aus baresip (telrisevideo.m)
                NativeVideoView(role: .preview)
                    .frame(width: w, height: w * 9 / 16)
                    .clipShape(RoundedRectangle(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.white.opacity(0.3)))
                    .padding(10)
            }
        }
        .background(Color.black)
        .ignoresSafeArea()
    }
}
