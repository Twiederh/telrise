import SwiftUI
import AppKit

struct MacSettingsView: View {
    /// Seiten als Seitenleiste im Fenster (TabView landete in der Titelleiste hinter »)
    private enum Page: String, CaseIterable, Identifiable {
        case account, calls, standard, chat, audio, desk, log
        var id: String { rawValue }
        var title: LocalizedStringKey {
            switch self {
            case .account: return "Konto"
            case .calls: return "Anrufe"
            case .standard: return "Standard-App"
            case .chat: return "Nachrichten"
            case .audio: return "Audio"
            case .desk: return "Tischtelefon"
            case .log: return "Protokoll"
            }
        }
        var symbol: String {
            switch self {
            case .account: return "person.crop.circle"
            case .calls: return "phone.bubble"
            case .standard: return "link"
            case .chat: return "message"
            case .audio: return "waveform"
            case .desk: return "phone"
            case .log: return "text.alignleft"
            }
        }
    }
    @State private var page: Page = .account

    var body: some View {
        HStack(spacing: 0) {
            List(Page.allCases, selection: $page) { p in
                Label(p.title, systemImage: p.symbol).tag(p)
            }
            .listStyle(.sidebar)
            .frame(width: 170)
            Divider()
            Group {
                switch page {
                case .account: AccountTab()
                case .calls: GeneralTab()
                case .standard: StandardAppTab()
                case .chat: ChatTab()
                case .audio: MediaTab()
                case .desk: DeskPhoneTab()
                case .log: LogTab()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(width: 740, height: 580)
        // Menüleisten-App: Fenster nach vorne holen
        .onAppear { NSApp.activate(ignoringOtherApps: true) }
    }
}

/// Sprache der App; wirkt nach dem Neustart, den der Knopf gleich erledigt
private struct SpracheSection: View {
    @AppStorage(Sprache.schluessel) private var wahl = ""
    @EnvironmentObject private var sip: SIPManager

    var body: some View {
        Section {
            Picker("Sprache", selection: $wahl) {
                ForEach(Sprache.allCases) { Text($0.title).tag($0.rawValue) }
            }
            .onChange(of: wahl) { Sprache.anwenden() }
            if wahl != Self.aktiv {
                HStack {
                    Text("Gilt nach dem Neustart der App.").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Jetzt neu starten", action: Self.neustart).disabled(!sip.calls.isEmpty)
                }
            }
        }
    }

    /// Wahl, mit der diese App gestartet ist
    private static let aktiv = Sprache.gewaehlt.rawValue

    private static func neustart() {
        let c = NSWorkspace.OpenConfiguration()
        c.createsNewApplicationInstance = true
        NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: c) { _, fehler in
            guard fehler == nil else { return }
            DispatchQueue.main.async { NSApp.terminate(nil) }
        }
    }
}

private struct AccountTab: View {
    @EnvironmentObject private var settings: PhoneSettings
    @EnvironmentObject private var sip: SIPManager

    @State private var lizenzen = false

    var body: some View {
        Form {
            Section {
                TextField("telrise-Adresse", text: $settings.telriseURL, prompt: Text("https://…"))
                SecureField("App-Schlüssel", text: $settings.appToken)
                TextField("Nebenstelle des Macs", text: $settings.extensionNumber)
                TextField("Gerätename", text: $settings.deviceLabel, prompt: Text("z. B. SIPMacMini"))
                TextField("Anzeigename", text: $settings.displayName)
                HStack {
                    Text(settings.provisioningStatus.isEmpty ? L("Noch nicht abgerufen") : settings.provisioningStatus)
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Von telrise holen und anmelden") {
                        settings.telriseURL = settings.telriseURL.trimmingCharacters(in: .whitespacesAndNewlines)
                        settings.appToken = settings.appToken.trimmingCharacters(in: .whitespacesAndNewlines)
                        settings.extensionNumber = settings.extensionNumber.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard settings.hasTelrise, !settings.extensionNumber.isEmpty else {
                            settings.provisioningStatus = L("Bitte telrise-Adresse, App-Schlüssel und Nebenstelle eintragen")
                            return
                        }
                        settings.deviceLabel = settings.deviceLabel.trimmingCharacters(in: .whitespacesAndNewlines)
                        Provisioning.anmelden()
                    }
                }
            } header: { Text("telrise") } footer: {
                Text("telrise → Tab Softphone: Adresse und App-Schlüssel. In telrise den Mac als Telefon vom Typ „Telrise Softphone“ anlegen (Gerätename frei, z. B. SIPMacMini) und den Namen hier eintragen. Gateway, Anlage und Voicemail-Nummer kommen dann automatisch. Auch bei Telefonsteuerung braucht der Mac eine eigene Nebenstelle – darüber läuft das Statusabo.")
            }
            SpracheSection()
            Section("Status") {
                HStack {
                    MacRegistrationBadge(status: sip.registration)
                    Spacer()
                    Text(settings.gatewayHost.isEmpty ? "noch nichts von telrise geholt"
                         : "über \(settings.gatewayHost):\(String(settings.gatewayPort))")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if !settings.voicemailNumber.isEmpty {
                    LabeledContent("Voicemail", value: settings.voicemailNumber)
                }
                LabeledContent("App-Version", value: BuildInfo.text).textSelection(.enabled)
                Button("Open-Source-Lizenzen …") { lizenzen = true }
            }
        }
        .formStyle(.grouped)
        .sheet(isPresented: $lizenzen) {
            VStack(spacing: 0) {
                NavigationStack { LizenzenView() }
                Divider()
                HStack { Spacer(); Button("Schließen") { lizenzen = false }.keyboardShortcut(.cancelAction) }.padding(12)
            }
            .frame(width: 620, height: 520)
        }
    }
}

private struct ChatTab: View {
    @EnvironmentObject private var settings: PhoneSettings

    var body: some View {
        Form {
            Section {
                Toggle("Ton auch bei geöffneter Unterhaltung", isOn: $settings.chatTon)
            } footer: {
                Text("Kurzer Ton, wenn in der gerade geöffneten Unterhaltung eine Nachricht ankommt. Nicht während eines Gesprächs und nicht bei „Nicht stören“.")
            }
        }
        .formStyle(.grouped)
    }
}

private struct GeneralTab: View {
    @EnvironmentObject private var settings: PhoneSettings

    var body: some View {
        Form {
            Section {
                Toggle("Interne Gespräche lokal aufnehmen (nur Softphone)", isOn: $settings.localRecording)
                    .disabled(!settings.aufnahmeErlaubt)
                if !settings.aufnahmeErlaubt { Text("Vom Administrator ausgeschaltet").foregroundStyle(.secondary) }
                HStack {
                    Text("Ordner: Musik/Telrise Softphone").foregroundStyle(.secondary)
                    Spacer()
                    Button("Im Finder zeigen") { NSWorkspace.shared.open(SIPManager.recordingsFolder) }
                }
            } header: { Text("Aufnahme") } footer: {
                Text("Externe Gespräche nimmt der telrise-recorder auf (telrise → Aufzeichnung) – der Aufnahme-Knopf im Call-Toast schaltet ihn ein und aus, auch bei Telefonsteuerung. Bitte vorher die Zustimmung aller Beteiligten einholen (§ 201 StGB).")
            }
            Section("Wähltastatur") {
                Picker("Tasten", selection: $settings.dialpadOutlined) {
                    Text("Gefüllt").tag(false)
                    Text("Umrandet").tag(true)
                }
                .pickerStyle(.segmented)
            }
            Section("Call-Toast") {
                Toggle("Anrufe am Tischtelefon anzeigen (Telefonsteuerung)", isOn: $settings.deskPhoneNotify)
            }
        }
        .formStyle(.grouped)
    }
}

private struct MediaTab: View {
    @EnvironmentObject private var settings: PhoneSettings
    @EnvironmentObject private var sip: SIPManager
    @ObservedObject private var shareBar = ShareBarController.shared
    @State private var devices: [(id: String, name: String, record: Bool, play: Bool)] = []
    @State private var cameras: [String] = []

    var body: some View {
        Form {
            Section {
                Picker("Mikrofon", selection: $settings.audioInputId) {
                    Text("Systemstandard").tag("")
                    ForEach(devices.filter(\.record), id: \.id) { Text($0.name).tag($0.id) }
                }
                Picker("Lautsprecher / Headset", selection: $settings.audioOutputId) {
                    Text("Systemstandard").tag("")
                    ForEach(devices.filter(\.play), id: \.id) { Text($0.name).tag($0.id) }
                }
                Button("Liste aktualisieren") { reload() }
            } header: { Text("Audiogeräte") } footer: {
                Text("Die Auswahl gilt sofort und bleibt gespeichert. Klingelton und Gespräch laufen über das gewählte Ausgabegerät.")
            }
            Section {
                Toggle("Video", isOn: $settings.videoEnabled)
                Picker("Kamera", selection: $settings.videoDeviceId) {
                    Text("Standard").tag("")
                    ForEach(cameras, id: \.self) { Text(Self.cameraName($0)).tag($0) }
                }
                .disabled(!settings.videoEnabled)
                Picker("Beim Bildschirmteilen", selection: $shareBar.layout) {
                    ForEach(ShareLayout.allCases) { Text($0.title).tag($0) }
                }
                .disabled(!settings.videoEnabled)
            } header: { Text("Video") } footer: {
                Text("Das Bild erscheint in einem eigenen Fenster: verschieben am Bild, Größe an den Rändern ändern. Position und Größe bleiben für das nächste Gespräch gespeichert. Beim Bildschirmteilen zeigt die Leiste oben die Knöpfe und auf Wunsch das Videobild; umschaltbar auch in Leiste und Toast. Weitere Anrufe gehen solange direkt an die Voicemail.")
            }
            Section("Audio-Codecs (ziehen = Priorität)") {
                List {
                    ForEach($settings.audioCodecs) { $c in Toggle(c.displayName, isOn: $c.enabled) }
                        .onMove { settings.audioCodecs.move(fromOffsets: $0, toOffset: $1) }
                }
                .frame(minHeight: CGFloat(settings.audioCodecs.count) * 28)
                Button("Anwenden") { sip.applyMediaSettings() }
            }
        }
        .formStyle(.grouped)
        .onAppear(perform: reload)
        .onChange(of: settings.audioInputId) { _, _ in sip.applySavedAudioDevices() }
        .onChange(of: settings.audioOutputId) { _, _ in sip.applySavedAudioDevices() }
        .onChange(of: settings.videoEnabled) { _, _ in sip.applyMediaSettings() }
        .onChange(of: settings.videoDeviceId) { _, _ in sip.applySavedVideoDevice() }
    }

    /// "Studio Display Microphone (AppleUSBAudioEngine:…)" -> "Studio Display Microphone",
    /// "Default Capture" -> "Standard-Mikrofon"
    static func cleanName(_ n: String) -> String {
        var s = n
        if let r = s.range(of: " (", options: .backwards), s.hasSuffix(")") { s = String(s[..<r.lowerBound]) }
        switch s {
        case "Default Capture": return L("Standard-Mikrofon (System)")
        case "Default Playback": return L("Standard-Ausgabe (System)")
        default: return s
        }
    }

    private func reload() {
        devices = sip.audioDevices.map { d in (d.id, Self.cleanName(d.id), d.canRecord, d.canPlay) }
        cameras = sip.videoDevices
    }

    /// "AVFoundation: FaceTime HD-Kamera" -> "FaceTime HD-Kamera"
    static func cameraName(_ id: String) -> String {
        guard let r = id.range(of: ": ") else { return id }
        return String(id[r.upperBound...])
    }
}

private struct DeskPhoneTab: View {
    @EnvironmentObject private var settings: PhoneSettings
    @EnvironmentObject private var desk: DeskPhoneController
    @State private var rawURI = ""
    @State private var laden = false
    @State private var fehler = ""

    private func neuLaden() async {
        laden = true; fehler = ""
        defer { laden = false }
        do {
            let d = try await ClientAPI.telefone(ext: settings.extensionNumber)
            settings.applyDesk(d)
            desk.startMonitoring()
        } catch { fehler = L("Liste nicht geladen: \(error.localizedDescription)") }
    }

    var body: some View {
        Form {
            Section {
                if settings.deskPhones.isEmpty {
                    Text(laden ? L("Lade Telefone …") : L("Telrise meldet für \(settings.extensionNumber.isEmpty ? L("diese Nummer") : settings.extensionNumber) kein steuerbares Tischtelefon."))
                        .foregroundStyle(.secondary)
                } else {
                    Picker("Telefon", selection: Binding(
                        get: { settings.deskPhoneName },
                        set: { settings.selectDeskPhone($0); desk.startMonitoring() })) {
                        ForEach(settings.deskPhones) { t in Text(t.name).tag(t.name) }
                    }
                    if let t = settings.deskPhones.first(where: { $0.name == settings.deskPhoneName }) {
                        LabeledContent("Modell", value: t.modell.isEmpty ? "–" : t.modell)
                        LabeledContent(L("Adresse"), value: t.adresse.isEmpty ? L("nicht angemeldet") : t.adresse)
                        LabeledContent("Leitung", value: "\(max(1, t.leitung))")
                    }
                }
                HStack {
                    Spacer()
                    Button("Liste neu laden") { Task { await neuLaden() } }.disabled(laden)
                }
                if !fehler.isEmpty { Text(fehler).font(.caption).foregroundStyle(.red) }
            } header: { Text("Tischtelefon") } footer: {
                Text("Zur Auswahl stehen die Telefone, denen in Telrise diese Rufnummer zugewiesen ist (Name aus der Konfiguration). Adresse, Leitung und Zugang kommen automatisch aus Telrise, ein Passwort ist nicht nötig.")
            }
            Section {
                TextField("Annehmen", text: $settings.keyAnswer)
                TextField("Auflegen", text: $settings.keyHangup)
                TextField("Ablehnen", text: $settings.keyDecline)
                TextField("An Voicemail (z.B. iDivert)", text: $settings.keyVoicemail)
                TextField("Halten", text: $settings.keyHold)
            } header: { Text("Tasten-URIs") } footer: {
                Text("Üblich: Key:Speaker, Key:Headset, Key:Hold, Key:Soft1…Soft4. Welche wirken, hängt von Modell und Firmware ab – unten ausprobieren.")
            }
            Section("Status") {
                LabeledContent("Leitung", value: desk.status.state.label)
                LabeledContent("Statusabo", value: desk.subscriptionState)
                Button("Statusabo neu starten") { desk.startMonitoring() }
            }
            Section("Ausprobieren") {
                HStack {
                    TextField("Execute-URI, z.B. Key:Soft2", text: $rawURI)
                        .onSubmit { if !rawURI.isEmpty { desk.execute(rawURI) } }
                    Button("Ausführen") { desk.execute(rawURI) }.disabled(rawURI.isEmpty)
                }
                Button("Testwahl: Tischtelefon ruft diesen Mac an") { desk.dial(settings.extensionNumber) }
                    .disabled(settings.extensionNumber.isEmpty || settings.deskPhoneHost.isEmpty)
                if !desk.lastResult.isEmpty {
                    Text(desk.lastResult).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
        }
        .formStyle(.grouped)
        .task { await neuLaden() }
    }
}

private struct LogTab: View {
    @EnvironmentObject private var sip: SIPManager
    var body: some View {
        VStack(alignment: .trailing) {
            ScrollView {
                Text(sip.lastLog.reversed().joined(separator: "\n"))
                    .font(.system(.caption, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(8)
            }
            Button("Kopieren") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(sip.lastLog.joined(separator: "\n"), forType: .string)
            }
            .padding(8)
        }
    }
}

struct MacRegistrationBadge: View {
    let status: SIPManager.RegistrationStatus
    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(color).frame(width: 8, height: 8)
            Text(status.label).font(.caption).foregroundStyle(.secondary).lineLimit(1)
        }
    }
    private var color: Color {
        switch status {
        case .ok: return .green
        case .progress, .zweitserver: return .orange
        case .failed: return .red
        default: return .gray
        }
    }
}
