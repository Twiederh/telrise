import AppKit
import SwiftUI

/// Welche App macOS für Telefon-, SIP- und Chat-Links öffnet. Lesen geht aus der Sandbox, ändern nur über TelriseStandard.xpc.
@MainActor
final class StandardAppModell: ObservableObject {
    enum Art: String, CaseIterable, Identifiable {
        case tel, sip, callto, xmpp
        var id: String { rawValue }
        var schemata: [String] { self == .sip ? ["sip", "sips"] : [rawValue] }
    }
    struct App: Identifiable, Hashable { var id: String; var name: String; var pfad: String }

    @Published private(set) var auswahl: [Art: [App]] = [:]
    @Published private(set) var aktuell: [Art: String] = [:]
    @Published private(set) var fehler: String?
    @Published private(set) var laeuft = false

    static let eigene = Bundle.main.bundleIdentifier ?? ""
    var alleTelrise: Bool { Art.allCases.allSatisfy { aktuell[$0] == Self.eigene } }

    func laden() {
        for art in Art.allCases {
            guard let probe = URL(string: art.rawValue + ":0") else { continue }
            var apps = [App(id: Self.eigene, name: "Telrise", pfad: Bundle.main.bundlePath)]
            // dieselbe App kann mehrfach auf der Platte liegen: je Kennung nur einmal
            for u in NSWorkspace.shared.urlsForApplications(toOpen: probe) {
                if let a = Self.app(u), !apps.contains(where: { $0.id == a.id }) { apps.append(a) }
            }
            auswahl[art] = apps
            // sip und sips können verschieden stehen; Telrise gilt erst, wenn beide stimmen
            let da = art.schemata.compactMap { URL(string: $0 + ":0") }.compactMap { NSWorkspace.shared.urlForApplication(toOpen: $0) }.compactMap(Self.app)
            aktuell[art] = (da.first { $0.id != Self.eigene } ?? da.first)?.id ?? ""
        }
    }

    func setzen(_ arten: [Art], auf app: App) {
        guard !laeuft else { return }
        laeuft = true
        fehler = nil
        let v = NSXPCConnection(serviceName: Self.eigene + ".standard")
        v.remoteObjectInterface = NSXPCInterface(with: StandardAppDienst.self)
        v.resume()
        let fertig: @Sendable (String?) -> Void = { text in
            Task { @MainActor in
                v.invalidate()
                self.laeuft = false
                self.fehler = text == standardNichtMoeglich ? L("Diese App kann solche Links nicht öffnen.") : text
                self.laden()
            }
        }
        let dienst = v.remoteObjectProxyWithErrorHandler { fertig($0.localizedDescription) } as? StandardAppDienst
        guard let dienst else { fertig(L("Der Hilfsdienst antwortet nicht.")); return }
        dienst.setzen(app: app.pfad, schemata: arten.flatMap(\.schemata), antwort: fertig)
    }

    func alleAufTelrise() {
        setzen(Art.allCases, auf: App(id: Self.eigene, name: "Telrise", pfad: Bundle.main.bundlePath))
    }

    private static func app(_ u: URL) -> App? {
        guard let id = Bundle(url: u)?.bundleIdentifier else { return nil }
        if id == eigene { return App(id: id, name: "Telrise", pfad: Bundle.main.bundlePath) }
        let name = id == "com.apple.FaceTime.FTConversationService" || u.lastPathComponent == "MacInCallService.app" ? "FaceTime"
            : FileManager.default.displayName(atPath: u.path).replacingOccurrences(of: ".app", with: "")
        return App(id: id, name: name, pfad: u.path)
    }
}

struct StandardAppTab: View {
    @StateObject private var modell = StandardAppModell()

    var body: some View {
        Form {
            Section {
                zeile(.tel, "Telefonnummern (tel:)")
                zeile(.sip, "SIP-Adressen (sip:)")
                zeile(.callto, "Anruf-Links (callto:)")
                zeile(.xmpp, "Chat-Adressen (xmpp:)")
                HStack {
                    if let f = modell.fehler {
                        Text(f).font(.caption).foregroundStyle(.red)
                    } else if modell.alleTelrise {
                        Label("Telrise öffnet alle diese Links.", systemImage: "checkmark.circle.fill").font(.caption).foregroundStyle(.green)
                    }
                    Spacer()
                    Button("Telrise für alle verwenden") { modell.alleAufTelrise() }
                        .disabled(modell.alleTelrise || modell.laeuft)
                }
            } header: { Text("Standard-App für Links") } footer: {
                Text("Diese App öffnet macOS, wenn du im Kalender, in Mail, Kontakten oder im Browser auf eine Nummer oder Adresse klickst. Die Einstellung gilt für deinen Benutzer auf diesem Mac.")
            }
        }
        .formStyle(.grouped)
        .onAppear { modell.laden() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in modell.laden() }
    }

    private func zeile(_ art: StandardAppModell.Art, _ titel: LocalizedStringKey) -> some View {
        let apps = modell.auswahl[art] ?? []
        return Picker(titel, selection: Binding(
            get: { modell.aktuell[art] ?? "" },
            set: { id in if let a = apps.first(where: { $0.id == id }) { modell.setzen([art], auf: a) } })) {
            if (modell.aktuell[art] ?? "").isEmpty { Text("Keine").tag("") }
            ForEach(apps) { Text(verbatim: $0.name).tag($0.id) }
        }
        .disabled(modell.laeuft)
    }
}
