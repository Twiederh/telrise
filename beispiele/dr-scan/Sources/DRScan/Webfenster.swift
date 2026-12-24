import AppKit
import WebKit

/// Eine Webseite im eigenen Fenster: Anmelden und Absenden macht der Benutzer.
/// Fragt die Seite nach einer Datei, bekommt sie das gescannte PDF ohne Dateidialog.
@MainActor final class WebFenster: NSObject, WKUIDelegate, WKNavigationDelegate, NSWindowDelegate {
    private static var offen: [WebFenster] = []
    private let pdf: URL, name: String, start: URL, domains: [String]
    private let fenster: NSWindow
    private let hinweis = NSTextField(labelWithString: "")
    private var weitere: [NSWindow] = []

    static func zeigen(_ pdf: URL, _ z: Zusatz) throws {
        guard let u = z.webadresse else { throw Uebergabe.Problem(T("Die Adresse muss mit https:// beginnen.", "The address must start with https://.")) }
        let e = WebFenster(pdf, z.anzeige, u, z.webdomains); offen.append(e)
        (e.fenster.contentView?.subviews.compactMap { $0 as? WKWebView }.first)?.load(URLRequest(url: u))
        e.fenster.makeKeyAndOrderFront(nil)
    }

    private init(_ p: URL, _ n: String, _ s: URL, _ d: [String]) {
        pdf = p; name = n; start = s; domains = d
        fenster = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 820), styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
        super.init()
        fenster.isReleasedWhenClosed = false; fenster.delegate = self; fenster.center()
        fenster.title = n + " – " + p.lastPathComponent
        let k = WKWebViewConfiguration()
        let w = WKWebView(frame: .zero, configuration: k)
        einrichten(w)
        hinweis.stringValue = T("Bitte selbst anmelden und absenden. Bei „Datei auswählen“ übergibt DR-Scan automatisch: ", "Please sign in and submit yourself. On “Choose file”, DR-Scan automatically provides: ") + p.lastPathComponent
        hinweis.lineBreakMode = .byTruncatingMiddle
        let finder = NSButton(title: T("Im Finder zeigen", "Show in Finder"), target: self, action: #selector(imFinder))
        let browser = NSButton(title: T("Im Browser öffnen", "Open in browser"), target: self, action: #selector(imBrowser))
        let leiste = NSStackView(views: [hinweis, finder, browser]); leiste.edgeInsets = NSEdgeInsets(top: 8, left: 12, bottom: 8, right: 12)
        hinweis.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let v = NSView(); fenster.contentView = v
        for x in [leiste, w] as [NSView] { x.translatesAutoresizingMaskIntoConstraints = false; v.addSubview(x) }
        NSLayoutConstraint.activate([
            leiste.topAnchor.constraint(equalTo: v.topAnchor), leiste.leadingAnchor.constraint(equalTo: v.leadingAnchor), leiste.trailingAnchor.constraint(equalTo: v.trailingAnchor),
            w.topAnchor.constraint(equalTo: leiste.bottomAnchor), w.leadingAnchor.constraint(equalTo: v.leadingAnchor), w.trailingAnchor.constraint(equalTo: v.trailingAnchor), w.bottomAnchor.constraint(equalTo: v.bottomAnchor)])
    }

    private func einrichten(_ w: WKWebView) {
        w.uiDelegate = self; w.navigationDelegate = self
        w.allowsBackForwardNavigationGestures = true
        w.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
    }
    @objc private func imFinder() { NSWorkspace.shared.activateFileViewerSelecting([pdf]) }
    @objc private func imBrowser() {
        let w = fenster.contentView?.subviews.compactMap { $0 as? WKWebView }.first
        NSWorkspace.shared.open(w?.url ?? start); imFinder()
    }
    func windowWillClose(_ n: Notification) {
        guard (n.object as? NSWindow) === fenster else { return }
        weitere.forEach { $0.close() }
        Self.offen.removeAll { $0 === self }
    }

    /// Das PDF geht nur an die eingestellte Webseite (samt Unterdomains) über https, sonst erscheint der übliche Dateidialog.
    nonisolated static func erlaubt(_ schema: String, _ host: String, _ domains: [String]) -> Bool {
        let h = host.lowercased()
        return schema == "https" && domains.contains { h == $0 || h.hasSuffix("." + $0) }
    }

    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage t: String, initiatedByFrame f: WKFrameInfo, completionHandler fertig: @escaping @MainActor () -> Void) {
        let a = NSAlert(); a.messageText = f.securityOrigin.host; a.informativeText = t; a.runModal(); fertig()
    }
    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage t: String, initiatedByFrame f: WKFrameInfo, completionHandler fertig: @escaping @MainActor (Bool) -> Void) {
        let a = NSAlert(); a.messageText = f.securityOrigin.host; a.informativeText = t
        a.addButton(withTitle: "OK"); a.addButton(withTitle: T("Abbrechen", "Cancel")); fertig(a.runModal() == .alertFirstButtonReturn)
    }
    func webView(_ w: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame f: WKFrameInfo, completionHandler fertig: @escaping @MainActor ([URL]?) -> Void) {
        if Self.erlaubt(f.securityOrigin.protocol, f.securityOrigin.host, domains) {
            hinweis.stringValue = T("Übergeben: ", "Provided: ") + pdf.lastPathComponent + T(". Bitte prüfen und selbst absenden.", ". Please check and submit it yourself.")
            fertig([pdf]); return
        }
        let d = NSOpenPanel(); d.allowsMultipleSelection = p.allowsMultipleSelection
        fertig(d.runModal() == .OK ? d.urls : nil)
    }
    func webView(_ w: WKWebView, createWebViewWith k: WKWebViewConfiguration, for a: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        let n = WKWebView(frame: NSRect(x: 0, y: 0, width: 1000, height: 760), configuration: k); einrichten(n)
        let f = NSWindow(contentRect: n.frame, styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        f.isReleasedWhenClosed = false; f.contentView = n; f.title = name; f.center(); f.makeKeyAndOrderFront(nil)
        weitere.append(f)
        return n
    }
    func webViewDidClose(_ w: WKWebView) { w.window?.close() }
}
