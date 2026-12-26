import SwiftUI
import AppKit
import Combine
import TELRISESIP

/// Markieren beim Bildschirmteilen: Stift, Textmarker, Pfeil und Rahmen, dauerhaft oder für einige Sekunden, dazu
/// der hervorgehobene Mauszeiger. Gezeichnet wird auf einer durchsichtigen Fläche über dem geteilten Bereich. Sie
/// selbst ist in der Aufnahme nicht zu sehen (eigene Fenster sind ausgenommen, ein geteiltes Fenster kommt ohne
/// alles darüber): Die Markierungen setzt telrisesip in das gesendete Bild ein (telrisesip_screen_marks).
@MainActor
final class ScreenMarker: ObservableObject {
    static let shared = ScreenMarker()

    enum Tool: String, CaseIterable, Identifiable {
        case pen, highlighter, arrow, frame
        var id: String { rawValue }
        var symbol: String {
            switch self {
            case .pen: return "pencil.tip"
            case .highlighter: return "highlighter"
            case .arrow: return "arrow.up.right"
            case .frame: return "rectangle"
            }
        }
        var title: String {
            switch self {
            case .pen: return L("Stift")
            case .highlighter: return L("Textmarker")
            case .arrow: return L("Pfeil")
            case .frame: return L("Rahmen")
            }
        }
        /// Strichbreite in Punkten
        var width: CGFloat {
            switch self {
            case .pen: return 5
            case .highlighter: return 20
            case .arrow, .frame: return 6
            }
        }
    }

    /// Geteilter Bereich: ein Bildschirm oder ein Fenster
    enum Target: Equatable { case display(CGDirectDisplayID), window(CGWindowID) }

    struct Mark {
        /// 0…1 bezogen auf den geteilten Bereich, oben links = 0,0
        var points: [CGPoint]
        let tool: Tool
        let color: Int
        /// Strichbreite in Teilen der Breite des Bereichs
        let width: CGFloat
        /// Verschwindet nach so vielen Sekunden, 0 = bleibt
        let seconds: Int
        var done: Date?
        func opacity(_ now: Date) -> CGFloat {
            guard seconds > 0, let done else { return 1 }
            let rest = done.addingTimeInterval(TimeInterval(seconds)).timeIntervalSince(now)
            return max(0, min(1, rest / 0.6))
        }
    }

    static let colors: [NSColor] = [.init(srgbRed: 0.95, green: 0.15, blue: 0.15, alpha: 1),
                                    .init(srgbRed: 1, green: 0.8, blue: 0, alpha: 1),
                                    .init(srgbRed: 0.1, green: 0.75, blue: 0.25, alpha: 1),
                                    .init(srgbRed: 0.1, green: 0.45, blue: 1, alpha: 1)]
    static let durations = [0, 2, 3, 5, 10, 15, 30, 60]

    @Published private(set) var drawing = false
    @Published private(set) var hasMarks = false
    @Published var tool: Tool { didSet { UserDefaults.standard.set(tool.rawValue, forKey: "markTool") } }
    @Published var color: Int { didSet { UserDefaults.standard.set(color, forKey: "markColor") } }
    @Published var seconds: Int { didSet { UserDefaults.standard.set(seconds, forKey: "markSeconds") } }
    @Published var pointer: Bool { didSet { UserDefaults.standard.set(pointer, forKey: "markPointer") } }

    fileprivate private(set) var marks: [Mark] = []
    private var target: Target?
    private var area: NSRect?
    private var panel: MarkPanel?
    private var tools: NSPanel?
    private var timer: Timer?
    private var sub: AnyCancellable?

    private init() {
        let d = UserDefaults.standard
        tool = Tool(rawValue: d.string(forKey: "markTool") ?? "") ?? .pen
        color = min(max(d.integer(forKey: "markColor"), 0), Self.colors.count - 1)
        seconds = d.object(forKey: "markSeconds") as? Int ?? 5
        pointer = d.object(forKey: "markPointer") as? Bool ?? true
        sub = ScreenShare.shared.$callId.removeDuplicates().sink { [weak self] _ in
            DispatchQueue.main.async { self?.shareChanged() }
        }
    }

    // MARK: Teilen

    /// Vom ScreenShare: Was geteilt wird (vor dem Start und bei jedem Wechsel)
    func setTarget(_ t: Target?) {
        guard t != target else { return }
        target = t
        clear()
        area = nil
        if timer != nil { tick() }
    }

    private func shareChanged() {
        if ScreenShare.shared.callId != nil {
            guard timer == nil else { return }
            let t = Timer(timeInterval: 1.0 / 15, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.tick() }
            }
            RunLoop.main.add(t, forMode: .common)
            timer = t
        } else {
            timer?.invalidate()
            timer = nil
            setDrawing(false)
            clear()
            panel?.orderOut(nil)
            target = nil
            area = nil
            telrisesip_screen_marks(nil, 0)
        }
    }

    func setDrawing(_ on: Bool) {
        guard on != drawing, !on || ScreenShare.shared.callId != nil else { return }
        drawing = on
        if !on, marks.last?.done == nil, !marks.isEmpty { finish() }
        if on { showTools() } else { tools?.orderOut(nil); tools?.contentView = nil }
        tick()
        if on { panel?.makeKey() }
    }

    func undo() {
        if !marks.isEmpty { marks.removeLast() }
        changed()
    }

    func clear() {
        marks.removeAll()
        changed()
    }

    private func changed() {
        hasMarks = !marks.isEmpty
        panel?.contentView?.needsDisplay = true
    }

    /// Lage des geteilten Bereichs auf dem Bildschirm (Cocoa-Koordinaten); nil = gerade nicht zu sehen
    private func currentArea() -> NSRect? {
        switch target {
        case .display(let id):
            let key = NSDeviceDescriptionKey("NSScreenNumber")
            return NSScreen.screens.first { ($0.deviceDescription[key] as? NSNumber)?.uint32Value == id }?.frame
        case .window(let id):
            guard let info = (CGWindowListCopyWindowInfo([.optionIncludingWindow], id) as? [[String: Any]])?.first,
                  info[kCGWindowIsOnscreen as String] as? Bool == true,
                  let b = info[kCGWindowBounds as String] as? NSDictionary,
                  let r = CGRect(dictionaryRepresentation: b), r.width > 1, r.height > 1,
                  let top = NSScreen.screens.first?.frame.maxY else { return nil }
            return NSRect(x: r.minX, y: top - r.maxY, width: r.width, height: r.height)
        case nil:
            return nil
        }
    }

    private func tick() {
        let now = Date()
        let before = marks.count
        marks.removeAll { $0.opacity(now) <= 0 }
        let fading = marks.contains { $0.opacity(now) < 1 }
        if before != marks.count || fading { changed() }

        area = currentArea()
        if let area, drawing || !marks.isEmpty {
            let p = panel ?? makePanel()
            if p.frame != area { p.setFrame(area, display: true) }
            // ohne Zeichnen gehen Klicks hindurch, Markierungen bleiben stehen
            p.ignoresMouseEvents = !drawing
            if !p.isVisible { p.orderFrontRegardless() }
        } else {
            panel?.orderOut(nil)
        }
        push(now)
    }

    /// Markierungen und Mauszeiger an telrisesip (jeden Takt, auch unverändert – siehe telrisesip.h)
    private func push(_ now: Date) {
        var d: [Float] = []
        func add(_ kind: Float, _ c: NSColor, _ alpha: CGFloat, _ width: CGFloat, _ pts: [CGPoint]) {
            d += [kind, Float(c.redComponent), Float(c.greenComponent), Float(c.blueComponent), Float(alpha), Float(width),
                  Float(pts.count)]
            for p in pts { d.append(Float(p.x)); d.append(Float(p.y)) }
        }
        let aspect = area.map { $0.width / max($0.height, 1) } ?? 16 / 9
        for m in marks {
            for line in Self.lines(m, aspect: aspect) {
                add(0, Self.colors[m.color], m.opacity(now) * Self.alpha(m.tool), m.width, line)
            }
        }
        let mouse = NSEvent.mouseLocation
        if let area, pointer || drawing, NSMouseInRect(mouse, area, false) {
            let pos = CGPoint(x: (mouse.x - area.minX) / area.width, y: (area.maxY - mouse.y) / area.height)
            if drawing {
                add(1, Self.colors[color], 0.9, 6 / area.width, [pos])
            } else {
                // beim Klicken kleiner und kräftiger
                let down = NSEvent.pressedMouseButtons != 0
                add(1, Self.colors[1], down ? 0.6 : 0.35, (down ? 18 : 24) / area.width, [pos])
            }
        }
        telrisesip_screen_marks(d, d.count)
    }

    static func alpha(_ t: Tool) -> CGFloat { t == .highlighter ? 0.4 : 1 }

    /// Linienzüge einer Markierung (0…1); aspect = Breite durch Höhe des Bereichs, für die Pfeilspitze
    static func lines(_ m: Mark, aspect: CGFloat) -> [[CGPoint]] {
        guard let a = m.points.first, let b = m.points.last else { return [] }
        switch m.tool {
        case .pen, .highlighter:
            return [m.points]
        case .frame:
            return [[a, CGPoint(x: b.x, y: a.y), b, CGPoint(x: a.x, y: b.y), a]]
        case .arrow:
            let dx = b.x - a.x, dy = (b.y - a.y) / aspect, len = hypot(dx, dy)
            guard len > 0 else { return [m.points] }
            let head = min(m.width * 5, len * 0.6), w = atan2(dy, dx)
            func tip(_ k: CGFloat) -> CGPoint {
                CGPoint(x: b.x - head * cos(w + k), y: b.y - head * sin(w + k) * aspect)
            }
            return [[a, b], [tip(0.5), b, tip(-0.5)]]
        }
    }

    // MARK: Zeichnen (von der Zeichenfläche)

    fileprivate func begin(_ p: CGPoint) {
        guard let area else { return }
        marks.append(Mark(points: [p], tool: tool, color: color, width: tool.width / area.width, seconds: seconds, done: nil))
        changed()
    }

    fileprivate func move(_ p: CGPoint) {
        guard var m = marks.last, m.done == nil else { return }
        if m.tool == .pen || m.tool == .highlighter { m.points.append(p) } else { m.points = [m.points[0], p] }
        marks[marks.count - 1] = m
        changed()
    }

    fileprivate func finish() {
        guard let m = marks.last, m.done == nil else { return }
        // Pfeil und Rahmen ohne Ausdehnung (nur geklickt) verwerfen
        if m.points.count < 2, m.tool == .arrow || m.tool == .frame { marks.removeLast() }
        else { marks[marks.count - 1].done = Date() }
        changed()
    }

    // MARK: Fenster

    private func makePanel() -> MarkPanel {
        let p = MarkPanel(contentRect: .zero, styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
        p.isFloatingPanel = true
        // unter Leiste und Toast, über allem anderen
        p.level = NSWindow.Level(rawValue: NSWindow.Level.statusBar.rawValue - 1)
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        p.backgroundColor = .clear
        p.isOpaque = false
        p.hasShadow = false
        p.hidesOnDeactivate = false
        p.contentView = MarkView()
        panel = p
        return p
    }

    private func showTools() {
        if tools == nil {
            let p = NSPanel(contentRect: .zero, styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
            p.isFloatingPanel = true
            p.becomesKeyOnlyIfNeeded = true
            p.level = .statusBar
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            p.backgroundColor = .clear
            p.isOpaque = false
            p.hasShadow = true
            p.hidesOnDeactivate = false
            tools = p
        }
        guard let tools else { return }
        let host = NSHostingView(rootView: MarkToolsView().environmentObject(self))
        tools.contentView = host
        let size = host.fittingSize
        let x: CGFloat, y: CGFloat
        if let bar = ShareBarController.shared.barFrame {
            (x, y) = (bar.midX - size.width / 2, bar.minY - 6 - size.height)
        } else {
            let f = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? .zero
            (x, y) = (f.midX - size.width / 2, f.maxY - 8 - size.height)
        }
        tools.setFrame(NSRect(origin: NSPoint(x: x, y: y), size: size), display: true)
        tools.orderFrontRegardless()
    }
}

/// Zeichenfläche: nimmt Tasten an (Esc), ohne die App zu aktivieren
private final class MarkPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    // sonst schiebt macOS das Fenster unter die Menüleiste
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}

private final class MarkView: NSView {
    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.cursorUpdate, .mouseMoved, .activeAlways, .inVisibleRect],
                                       owner: self))
    }

    override func cursorUpdate(with event: NSEvent) { NSCursor.crosshair.set() }
    override func mouseMoved(with event: NSEvent) { if ScreenMarker.shared.drawing { NSCursor.crosshair.set() } }

    private func point(_ e: NSEvent) -> CGPoint {
        let p = convert(e.locationInWindow, from: nil)
        return CGPoint(x: min(max(p.x / max(bounds.width, 1), 0), 1), y: min(max(p.y / max(bounds.height, 1), 0), 1))
    }

    override func mouseDown(with event: NSEvent) { ScreenMarker.shared.begin(point(event)) }
    override func mouseDragged(with event: NSEvent) { ScreenMarker.shared.move(point(event)) }
    override func mouseUp(with event: NSEvent) { ScreenMarker.shared.finish() }

    override func keyDown(with event: NSEvent) {
        if event.keyCode == 53 { ScreenMarker.shared.setDrawing(false) } else { super.keyDown(with: event) }
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        guard event.modifierFlags.contains(.command), event.charactersIgnoringModifiers == "z" else { return false }
        ScreenMarker.shared.undo()
        return true
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let c = NSGraphicsContext.current?.cgContext else { return }
        let marker = ScreenMarker.shared, now = Date()
        if marker.drawing {
            // fast unsichtbar: Ganz durchsichtige Stellen ließen die Klicks hindurch
            c.setFillColor(NSColor.black.withAlphaComponent(0.01).cgColor)
            c.fill(bounds)
        }
        c.setLineCap(.round)
        c.setLineJoin(.round)
        for m in marker.marks {
            c.setStrokeColor(ScreenMarker.colors[m.color].withAlphaComponent(m.opacity(now) * ScreenMarker.alpha(m.tool)).cgColor)
            c.setLineWidth(m.width * bounds.width)
            for line in ScreenMarker.lines(m, aspect: bounds.width / max(bounds.height, 1)) {
                let pts = line.map { CGPoint(x: $0.x * bounds.width, y: $0.y * bounds.height) }
                c.move(to: pts[0])
                for p in pts.count > 1 ? Array(pts.dropFirst()) : pts { c.addLine(to: p) }
                c.strokePath()
            }
        }
    }
}

/// Werkzeuge unter der Leiste, solange markiert wird
private struct MarkToolsView: View {
    @EnvironmentObject private var marker: ScreenMarker

    static func title(_ s: Int) -> String { s == 0 ? L("Dauerhaft") : L("\(s) Sekunden") }

    var body: some View {
        HStack(spacing: 8) {
            ForEach(ScreenMarker.Tool.allCases) { t in
                RoundKey(symbol: t.symbol, color: marker.tool == t ? .blue : Color(white: 0.5), help: t.title, size: 28) {
                    marker.tool = t
                }
            }
            Divider().frame(height: 22)
            ForEach(ScreenMarker.colors.indices, id: \.self) { i in
                Button { marker.color = i } label: {
                    Circle().fill(Color(nsColor: ScreenMarker.colors[i])).frame(width: 18, height: 18)
                        .overlay(Circle().strokeBorder(.white, lineWidth: marker.color == i ? 2.5 : 0))
                        .contentShape(Circle())
                }
                .buttonStyle(.plain)
            }
            Divider().frame(height: 22)
            Menu {
                ForEach(ScreenMarker.durations, id: \.self) { s in
                    Button { marker.seconds = s } label: {
                        if marker.seconds == s { Label(Self.title(s), systemImage: "checkmark") } else { Text(Self.title(s)) }
                    }
                }
            } label: {
                Label(Self.title(marker.seconds), systemImage: marker.seconds == 0 ? "pin.fill" : "timer")
            }
            .menuStyle(.borderlessButton)
            .frame(width: 130)
            .help(L("Wie lange neue Markierungen stehen bleiben"))
            Divider().frame(height: 22)
            RoundKey(symbol: "arrow.uturn.backward", color: Color(white: 0.5), help: L("Letzte Markierung entfernen"),
                     enabled: marker.hasMarks, size: 28) { marker.undo() }
            RoundKey(symbol: "trash", color: Color(white: 0.5), help: L("Alle Markierungen entfernen"),
                     enabled: marker.hasMarks, size: 28) { marker.clear() }
            RoundKey(symbol: "xmark", color: Color(white: 0.5), help: L("Markieren beenden (Esc)"), size: 28) {
                marker.setDrawing(false)
            }
        }
        .fixedSize()
        .padding(.horizontal, 12)
        .frame(height: 42)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(.ultraThinMaterial)
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color(white: 0.28).opacity(0.72)))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(.white.opacity(0.12)))
                .overlay(WindowDragArea())
        )
        .environment(\.colorScheme, .dark)
        .foregroundStyle(.white)
    }
}

/// Knöpfe für Leiste und Toast: Mauszeiger hervorheben, Markieren
struct MarkKeys: View {
    var size: CGFloat = 32
    @ObservedObject private var marker = ScreenMarker.shared

    var body: some View {
        RoundKey(symbol: "cursorarrow.rays", color: marker.pointer ? .blue : Color(white: 0.5),
                 help: marker.pointer ? L("Mauszeiger nicht mehr hervorheben") : L("Mauszeiger für die Gegenseite hervorheben"),
                 size: size) { marker.pointer.toggle() }
        RoundKey(symbol: "pencil.tip.crop.circle", color: marker.drawing ? .blue : Color(white: 0.5),
                 help: marker.drawing ? L("Markieren beenden (Esc)") : L("Auf dem geteilten Bild markieren"),
                 size: size) { marker.setDrawing(!marker.drawing) }
    }
}
