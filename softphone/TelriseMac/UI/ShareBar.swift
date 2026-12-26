import SwiftUI
import AppKit
import Combine

/// Anordnung beim Bildschirmteilen: Leiste oben (Knöpfe, Video ausklappbar) oder Videofenster klein rechts unten
/// über dem Toast. Einstellbar in den Einstellungen und direkt in der Leiste bzw. im Toast.
enum ShareLayout: String, CaseIterable, Identifiable {
    case bar, corner
    var id: String { rawValue }
    var title: String { self == .bar ? L("Leiste oben") : L("Fenster rechts unten") }
}

@MainActor
final class ShareBarController: ObservableObject {
    static let shared = ShareBarController()

    @Published var layout: ShareLayout {
        didSet { UserDefaults.standard.set(layout.rawValue, forKey: "shareLayout"); apply() }
    }
    /// Videobild unter der Leiste ausgeklappt
    @Published var expanded: Bool {
        didSet { UserDefaults.standard.set(expanded, forKey: "shareBarExpanded"); resize(animate: true) }
    }

    private var panel: NSPanel?
    private var sub: AnyCancellable?
    private var callsSub: AnyCancellable?
    private var diverted = Set<String>()

    static let width: CGFloat = 560
    static let barHeight: CGFloat = 52
    static var videoHeight: CGFloat { width * 9 / 16 }

    private init() {
        layout = ShareLayout(rawValue: UserDefaults.standard.string(forKey: "shareLayout") ?? "") ?? .bar
        expanded = UserDefaults.standard.bool(forKey: "shareBarExpanded")
        callsSub = SIPManager.shared.$calls.receive(on: RunLoop.main).sink { [weak self] _ in
            MainActor.assumeIsolated { self?.checkCalls() }
        }
        sub = ScreenShare.shared.$callId.removeDuplicates().sink { [weak self] _ in
            // nach dem Setzen auswerten (sink kommt vor der Zuweisung)
            DispatchQueue.main.async { self?.apply() }
        }
    }

    static let ringing: Set<SIPManager.CallState> = [.IncomingReceived, .PushIncomingReceived, .IncomingEarlyMedia]

    /// Zweiter Anruf während des Teilens: gar nicht erst zeigen, gleich an die Voicemail (ohne Voicemail-Nummer
    /// bzw. wenn das Umleiten scheitert: abgewiesen mit 486 besetzt). Wer präsentiert, ist beschäftigt.
    private func checkCalls() {
        let sip = SIPManager.shared
        guard let shared = ScreenShare.shared.callId else {
            sip.ringerQuiet = false
            diverted.removeAll()
            return
        }
        sip.ringerQuiet = true
        for c in sip.calls where c.id != shared && c.isIncoming && Self.ringing.contains(c.state) && !diverted.contains(c.id) {
            diverted.insert(c.id)
            sip.log(L("Zweiter Anruf beim Bildschirmteilen (\(c.remote)): an die Voicemail"))
            sip.decline(callId: c.id, toVoicemail: true)
            let who = c.displayName.isEmpty ? c.remote : "\(c.displayName) (\(c.remote))"
            showNotice(L("Anruf von \(who) an die Voicemail"))
        }
    }

    // MARK: kurzer Hinweis (ohne Ton), etwa 5 s unter der Leiste bzw. oben in der Mitte

    private var noticePanel: NSPanel?
    private var noticeTimer: Timer?

    private func showNotice(_ text: String) {
        noticePanel?.orderOut(nil)
        let host = NSHostingView(rootView:
            HStack(spacing: 8) {
                Image(systemName: "recordingtape").foregroundStyle(.orange)
                Text(text).font(.system(size: 12, weight: .medium)).lineLimit(1)
            }
            .padding(.horizontal, 14)
            .frame(height: 34)
            .background(Capsule().fill(.ultraThinMaterial)
                .overlay(Capsule().fill(Color(white: 0.28).opacity(0.72))))
            .environment(\.colorScheme, .dark)
            .foregroundStyle(.white))
        let size = host.fittingSize
        let p = NSPanel(contentRect: NSRect(origin: .zero, size: size),
                        styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
        p.isFloatingPanel = true
        p.level = .statusBar
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        p.backgroundColor = .clear
        p.isOpaque = false
        p.hasShadow = true
        p.ignoresMouseEvents = true
        p.contentView = host
        let top: NSRect
        if let panel, panel.isVisible { top = panel.frame }
        else if let f = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame {
            top = NSRect(x: f.midX, y: f.maxY - 8, width: 0, height: 0)
        } else { return }
        p.setFrameOrigin(NSPoint(x: top.midX - size.width / 2, y: top.minY - 8 - size.height))
        p.orderFrontRegardless()
        noticePanel = p
        noticeTimer?.invalidate()
        noticeTimer = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.noticePanel?.orderOut(nil); self?.noticePanel = nil }
        }
    }

    private func apply() {
        checkCalls()
        let sharing = ScreenShare.shared.callId != nil
        let bar = sharing && layout == .bar
        ToastController.shared.suppressActive = bar
        VideoWindowController.shared.shareChanged(sharing: sharing, corner: layout == .corner)
        if bar != (panel?.isVisible == true) { SIPManager.shared.log(bar ? L("Teilen: Leiste oben") : L("Teilen: Leiste aus")) }
        if bar { present() } else { panel?.orderOut(nil); panel?.contentView = nil }
    }

    /// Lage der Leiste, wenn sie zu sehen ist (die Werkzeuge zum Markieren stehen darunter)
    var barFrame: NSRect? { panel?.isVisible == true ? panel?.frame : nil }

    private var height: CGFloat { Self.barHeight + (expanded ? Self.videoHeight + 6 : 0) }

    private func present() {
        if panel == nil {
            let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: Self.barHeight),
                            styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
            p.isFloatingPanel = true
            p.level = .statusBar
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            p.backgroundColor = .clear
            p.isOpaque = false
            p.hasShadow = true
            p.hidesOnDeactivate = false
            panel = p
        }
        guard let panel else { return }
        // Ein neues Fenster hat schon eine leere Ansicht: Nur auf nil geprüft blieb die Leiste beim ersten Teilen nach
        // dem Start unsichtbar (26.12.)
        if !panel.isVisible || panel.contentView == nil {
            let host = NSHostingView(rootView: ShareBarView().environmentObject(self)
                .environmentObject(ToastController.shared))
            panel.contentView = host
        }
        if !panel.isVisible, let f = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame {
            panel.setFrame(NSRect(x: f.midX - Self.width / 2, y: f.maxY - 8 - height, width: Self.width, height: height),
                           display: true)
        } else {
            resize(animate: false)
        }
        panel.orderFrontRegardless()
    }

    /// oben verankert wachsen/schrumpfen
    private func resize(animate: Bool) {
        guard let panel, panel.isVisible else { return }
        var fr = panel.frame
        fr.origin.y = fr.maxY - height
        fr.size.height = height
        panel.setFrame(fr, display: true, animate: animate)
    }
}

private struct ShareBarView: View {
    @EnvironmentObject private var bar: ShareBarController
    @EnvironmentObject private var toast: ToastController
    @ObservedObject private var sip = SIPManager.shared
    @ObservedObject private var screen = ScreenShare.shared

    var body: some View {
        VStack(spacing: 6) {
            TimelineView(.periodic(from: .now, by: 1)) { ctx in
                HStack(spacing: 8) {
                    Circle().fill(.red).frame(width: 8, height: 8)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(title).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                        Text(subtitle(ctx.date)).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 6)
                    RoundKey(symbol: sip.micMuted ? "mic.slash.fill" : "mic.fill",
                             color: sip.micMuted ? .orange : Color(white: 0.5),
                             help: sip.micMuted ? L("Mikrofon wieder einschalten") : L("Stummschalten (Mikrofon aus)"),
                             size: 32) { sip.setMuted(!sip.micMuted) }
                    RoundKey(symbol: bar.expanded ? "chevron.up" : "video.fill", color: Color(white: 0.5),
                             help: bar.expanded ? L("Videobild einklappen") : L("Videobild ausklappen"), size: 32) {
                        bar.expanded.toggle()
                    }
                    MarkKeys()
                    RoundKey(symbol: "macwindow.on.rectangle", color: Color(white: 0.5),
                             help: L("Anderes Fenster, App oder Bildschirm teilen"), size: 32) {
                        if let id = screen.callId { screen.start(callId: id) }
                    }
                    RoundKey(symbol: "rectangle.inset.bottomright.filled", color: Color(white: 0.5),
                             help: L("Stattdessen Videofenster rechts unten mit Toast"), size: 32) { bar.layout = .corner }
                    RoundKey(symbol: "rectangle.on.rectangle.slash", color: .blue,
                             help: L("Bildschirmfreigabe beenden (wieder Kamera)"), size: 32) { screen.stop() }
                    RoundKey(symbol: "phone.down.fill", color: .red, help: L("Auflegen"), size: 32) { toast.hangup() }
                }
                .padding(.horizontal, 12)
                .frame(height: ShareBarController.barHeight)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(.ultraThinMaterial)
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(white: 0.28).opacity(0.72)))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.white.opacity(0.12)))
                        .overlay(WindowDragArea())
                )
            }
            if bar.expanded {
                ZStack(alignment: .bottomTrailing) {
                    NativeVideoView(role: .remote)
                    NativeVideoView(role: .preview)
                        .frame(width: 120, height: 68)
                        .clipShape(RoundedRectangle(cornerRadius: 5))
                        .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(.white.opacity(0.3)))
                        .padding(8)
                }
                .frame(width: ShareBarController.width, height: ShareBarController.videoHeight)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
        }
        .frame(width: ShareBarController.width, alignment: .top)
        .frame(maxHeight: .infinity, alignment: .top)
        .environment(\.colorScheme, .dark)
        .foregroundStyle(.white)
    }

    private var title: String {
        guard let t = toast.toast else { return L("Bildschirm wird geteilt") }
        return t.name.isEmpty ? t.number : t.name
    }

    private func subtitle(_ now: Date) -> String {
        var s = L("Bildschirm wird geteilt")
        if let since = toast.toast?.since {
            let d = Int(now.timeIntervalSince(since))
            s += String(format: " · %d:%02d", d / 60, d % 60)
        }
        return s
    }
}
