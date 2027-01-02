import SwiftUI
import UIKit

/// Wurzel: Tab „Telefon“ (bisheriger Startbildschirm) und Tab „Kollegen“ (Besetztanzeige) und Tab „Nachrichten“ (Chat).
struct ContentView: View {
    private enum Reiter { case telefon, kollegen, nachrichten, admin }
    @State private var reiter = Reiter.telefon
    @Environment(\.scenePhase) private var scenePhase
    @EnvironmentObject private var sip: SIPManager
    @EnvironmentObject private var settings: PhoneSettings
    @ObservedObject private var chat = ChatModell.shared
    @ObservedObject private var chatNav = ChatNavigation.shared
    @ObservedObject private var kollegen = KollegenModell.shared

    var body: some View {
        TabView(selection: $reiter) {
            TelefonView()
                .tabItem { Label("Telefon", systemImage: "phone") }
                .tag(Reiter.telefon)
            // Abfragen nur bei sichtbarem Tab und aktiver App
            KollegenView(aktiv: reiter == .kollegen && scenePhase == .active)
                .tabItem { Label { Text(verbatim: kollegen.titel) } icon: { Image(systemName: "person.2") } }
                .tag(Reiter.kollegen)
            if chat.an {
                NachrichtenView(aktiv: reiter == .nachrichten && scenePhase == .active)
                    .tabItem { Label("Nachrichten", systemImage: "bubble.left.and.bubble.right") }
                    .badge(chat.ungelesenGesamt)
                    .tag(Reiter.nachrichten)
            }
            if settings.adminTab {
                AdminView(aktiv: reiter == .admin && scenePhase == .active)
                    .tabItem { Label("Admin", systemImage: "barcode.viewfinder") }
                    .tag(Reiter.admin)
            }
        }
        // Nachrichten: Einsprung aus Kollegen, Anrufliste und Mitteilung; Badge beim Wechsel in den Vordergrund aktuell
        .onChange(of: chatNav.anforderungen) { _, _ in wechselZuNachrichten() }
        .onChange(of: chat.an) { _, _ in wechselZuNachrichten() }
        .onChange(of: settings.adminTab) { _, an in if !an, reiter == .admin { reiter = .telefon } }
        .onChange(of: scenePhase) { _, p in if p == .active { Task { await chat.aktualisieren() } } }
        // Gesprächssteuerung (Karte, Video-Vollbild) hängt nur im Tab Telefon: bei jedem Gespräch dorthin wechseln,
        // auch wenn die App schon mit laufendem Gespräch startet (CallKit-Annehmen)
        .onChange(of: sip.calls.first?.id) { _, id in if id != nil { reiter = .telefon } }
        .onAppear {
            kollegen.laden()                  // Name des Tabs
            wechselZuNachrichten()
            if sip.calls.first != nil { reiter = .telefon }
        }
    }

    /// Offene Anforderung (Tippen auf Mitteilung, Knopf „Nachricht“) erst ausführen, wenn der Tab existiert
    private func wechselZuNachrichten() {
        guard chatNav.ausstehend != nil, chat.an else { return }
        reiter = .nachrichten
        chatNav.erledigt()
    }
}

/// Startbildschirm: Wähltastatur (langes Drücken der 0 = "+") und während eines Gesprächs die Knöpfe wie im
/// Toast der Mac-App (Annehmen/Ablehnen/Voicemail, Stumm, Tastatur, Lautsprecher, Aufnahme, Halten, Auflegen).
/// Gehaltene Gespräche anderer Geräte (Mitteilung von telrise) lassen sich hier übernehmen.
/// Telefonieren geht weiterhin auch über die Telefon-App (CallKit, „Zuletzt“, Kontakte, Siri, tel:-Links).
struct TelefonView: View {
    @EnvironmentObject private var sip: SIPManager
    @EnvironmentObject private var settings: PhoneSettings
    @ObservedObject private var rec = RecordingController.shared
    @ObservedObject private var media = MediaLibrary.shared
    @ObservedObject private var heldCalls = HeldCallNotifications.shared
    @State private var showLog = false
    @State private var number = ""
    @State private var addressMode = false          // URI-Wahl: Textfeld mit E-Mail-Tastatur statt Ziffernfeld
    @FocusState private var addressFocused: Bool
    @State private var showDTMF = false
    @State private var showInfo = false
    /// Gespräch, dessen Video im Vollbild läuft (iPad/Vision Pro automatisch, iPhone per Tipp aufs Bild)
    @State private var videoFullCall: String?
    @Environment(\.horizontalSizeClass) private var hSize
    @State private var dtmf = ""
    @AppStorage("lastDialed") private var lastDialed = ""
    /// Sichtbare Höhe ohne Status- und Titelleiste: danach richtet sich die Größe der Ziffernfelder
    @State private var visibleHeight: CGFloat = 0

    /// Tonwahl auf dem iPhone: Kopf und Fußzeile weg, kleinere Knöpfe. Sonst läge „Auflegen“ unter dem Bildschirmrand.
    private var compactDTMF: Bool {
        showDTMF && sip.calls.first?.isEstablished == true && visibleHeight < 850
    }

    /// Ein beendetes Gespräch bleibt noch eine halbe Sekunde in der Liste und sähe sonst wieder wie ein klingelndes aus
    private var gespraech: SIPManager.CallInfo? {
        sip.calls.first { ![.End, .Error, .Released].contains($0.state) }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 18) {
                    if !compactDTMF { header }

                    if let call = gespraech {
                        callCard(call)
                    } else {
                        ForEach(heldCalls.held) { h in heldCard(h) }
                        dialpad
                    }

                    if !compactDTMF { footer }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
                .frame(maxWidth: .infinity)
                .fitHeight(visibleHeight)
            }
            .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { visibleHeight = $0 }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button {
                        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                    } label: { Image(systemName: "gearshape") }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    // Neu anmelden: Einstellungen von telrise holen und Konto neu anmelden
                    Button {
                        Provisioning.refresh()
                        sip.reRegister()
                    } label: { Image(systemName: "arrow.triangle.2.circlepath") }
                    .accessibilityLabel("Neu anmelden")
                    Button { showLog = true } label: { Image(systemName: "text.alignleft") }
                }
            }
            .sheet(isPresented: $showLog) { LogView() }
        }
        .onChange(of: sip.calls.first?.id) { _, id in
            if let id { rec.track(ext: settings.extensionNumber, localCallId: id) } else { rec.stop() }
            showDTMF = false
            dtmf = ""
            // nach dem Gespräch: neue Voicemail oder Aufnahme
            if id == nil { media.refresh(force: true) }
        }
        .onAppear {
            media.refresh()
            heldCalls.reloadDelivered()
        }
    }

    private var header: some View {
        VStack(spacing: 4) {
            Text(settings.extensionNumber.isEmpty ? "Telrise Softphone" : "Nebenstelle \(settings.extensionNumber)")
                .font(.headline)
            RegistrationBadge(status: sip.registration)
            Toggle(isOn: Binding(get: { sip.doNotDisturb }, set: { sip.setDoNotDisturb($0) })) {
                Label("Nicht stören", systemImage: sip.doNotDisturb ? "moon.fill" : "moon")
            }
            .toggleStyle(.button)
            .font(.callout)
            .tint(.indigo)
            .padding(.vertical, 4)
            if !settings.provisioningStatus.isEmpty {
                Text(settings.provisioningStatus).font(.caption2).foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var footer: some View {
        // Voicemail und Gesprächsaufnahmen der Nebenstelle (telrise) und dieses Geräts
        HStack(spacing: 10) {
            NavigationLink {
                CallHistoryView(onCall: { dial($0) }).navigationTitle("Anrufe")
            } label: {
                Label("Anrufe", systemImage: "clock")
            }
            NavigationLink {
                MediaListView(source: .voicemail, onCall: { dial($0) }).navigationTitle("Voicemail")
            } label: {
                Label(media.newVoicemails > 0 ? "Voicemail (\(media.newVoicemails))" : "Voicemail",
                      systemImage: media.newVoicemails > 0 ? "recordingtape.circle.fill" : "recordingtape")
            }
            NavigationLink {
                MediaListView(source: .recordings, onCall: { dial($0) }).navigationTitle("Aufnahmen")
            } label: {
                Label("Aufnahmen", systemImage: "waveform")
            }
        }
        .buttonStyle(.bordered)
        .font(.callout)
        .lineLimit(1).minimumScaleFactor(0.6)

        // Build-Nummer, Git-Hash ("+" = mit uncommitteten Änderungen) und Bauzeit, z.B. für Tests
        VStack(spacing: 2) {
            Text(BuildInfo.text).font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
            NavigationLink { LizenzenView().navigationBarTitleDisplayMode(.inline) } label: {
                Text("Open-Source-Lizenzen").font(.caption2).padding(.vertical, 6).padding(.horizontal, 20).contentShape(Rectangle())
            }
        }
    }

    // MARK: Wähltastatur

    private var dialpad: some View {
        VStack(spacing: 14) {
            HStack(spacing: 6) {
                Button {
                    addressMode.toggle()
                    if addressMode { addressFocused = true } else { addressFocused = false; number = DialInput.digits(number) }
                } label: { Image(systemName: addressMode ? "circle.grid.3x3" : "keyboard").font(.title3) }
                    .buttonStyle(.plain).foregroundStyle(.secondary)
                    .accessibilityLabel(addressMode ? "Ziffernfeld" : "Adresse eingeben")
                Group {
                    if addressMode {
                        TextField("name@domain", text: $number)
                            .keyboardType(.emailAddress)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .textContentType(.emailAddress)
                            .submitLabel(.go)
                            .focused($addressFocused)
                            .onSubmit { dial(number) }
                            .onChange(of: number) { _, v in
                                let f = DialInput.uriChars(v)
                                if f != v { number = f }
                            }
                            .multilineTextAlignment(.center)
                            .font(.system(size: 26, weight: .regular, design: .rounded))
                    } else {
                        Text(number.isEmpty ? " " : number)
                            .font(.system(size: 34, weight: .regular, design: .rounded))
                            .lineLimit(1).minimumScaleFactor(0.5)
                    }
                }
                    .frame(maxWidth: .infinity)
                    .contextMenu {
                        Button { paste() } label: { Label("Einfügen", systemImage: "doc.on.clipboard") }
                        if !number.isEmpty {
                            Button { UIPasteboard.general.string = number } label: { Label("Kopieren", systemImage: "doc.on.doc") }
                        }
                    }
                if !number.isEmpty {
                    Button { number.removeLast() } label: { Image(systemName: "delete.left").font(.title2) }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                        .simultaneousGesture(LongPressGesture(minimumDuration: 0.6).onEnded { _ in number = "" })
                }
            }
            .frame(height: 44)

            if addressMode {
                callButton(scale: 1)
            } else {
                // Ziffernfeld und Anrufknopf passen sich der Bildschirmhöhe an (Tasten 78 pt, mindestens 44)
                ScalingBlock(height: DialKeypad.height(key: 78, spacing: 18) + 14 + 78, minScale: 44 / 78) { f in
                    VStack(spacing: 14 * f) {
                        DialKeypad(shape: .circle, keySize: CGSize(width: 78 * f, height: 78 * f), spacing: 18 * f) {
                            number.append($0)
                        }
                        callButton(scale: f)
                    }
                }
            }
        }
    }

    private func callButton(scale f: CGFloat) -> some View {
        Button {
            // Leer + Anrufen = Wahlwiederholung (wie am Telefon: Nummer erst anzeigen)
            if number.isEmpty { number = lastDialed; if DialInput.isAddress(lastDialed) { addressMode = true }; return }
            dial(number)
        } label: {
            Image(systemName: "phone.fill").font(f < 0.85 ? .title2 : .title).foregroundStyle(.white)
                .frame(width: 78 * f, height: 78 * f).background(Color.green, in: Circle())
        }
        .buttonStyle(.plain)
        .disabled(number.isEmpty && lastDialed.isEmpty)
        .accessibilityLabel(number.isEmpty ? "Wahlwiederholung" : "Anrufen")
    }

    private func paste() {
        let raw = UIPasteboard.general.string ?? ""
        let s = DialInput.clean(raw)
        guard !s.isEmpty else { return }
        number = s
        if DialInput.isAddress(s) { addressMode = true }
    }

    private func dial(_ n: String, video: Bool = false) {
        let address = DialInput.isAddress(n)
        let n = address ? DialInput.uriChars(n) : DialInput.digits(n)
        guard DialInput.isDialable(n) else { return }
        lastDialed = n
        number = ""
        addressFocused = false
        addressMode = false
        CallKitProvider.shared.startOutgoing(number: n, video: video)
    }

    // MARK: Gespräch (Knöpfe wie im Toast der Mac-App)

    private enum Phase { case incoming, outgoing, active }

    private func phase(_ c: SIPManager.CallInfo) -> Phase {
        if c.isEstablished { return .active }
        return c.isIncoming ? .incoming : .outgoing
    }

    private func callCard(_ call: SIPManager.CallInfo) -> some View {
        let ph = phase(call)
        return VStack(spacing: ph == .active && (call.hasVideo || compactDTMF) ? 10 : 16) {
            VStack(spacing: ph == .active && call.hasVideo ? 2 : 4) {
                Text(call.displayName.isEmpty ? call.remote : call.displayName)
                    .font(.title2.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.6)
                if !call.displayName.isEmpty { Text(call.remote).font(.callout).foregroundStyle(.secondary) }
                Text(statusText(call, ph)).font(.callout).foregroundStyle(call.isPaused ? .orange : .secondary)
                    .monospacedDigit()
            }

            // Video: Gegenstelle groß, eigene Kamera klein unten rechts
            if ph == .active && call.hasVideo {
                // Die Video-Layer können nur in EINER Ansicht hängen: solange das Vollbild offen ist, hier nur ein
                // Platzhalter – sonst holten sich Karte und Vollbild die Layer bei jedem Neuzeichnen gegenseitig weg
                // (Bild fror ein, Hauptthread hing).
                // Höhe nach dem sichtbaren Bereich (nicht fest 3:4): sonst passten Karte und Knöpfe auf dem iPhone
                // nicht auf den Bildschirm. Das Bild der Gegenseite wird im Feld eingepasst (Querformat von Webex).
                ZStack(alignment: .bottomTrailing) {
                    if videoFullCall == call.id {
                        RoundedRectangle(cornerRadius: 14).fill(.black)
                    } else {
                        VideoLayerView(remote: true)
                            .background(.black)
                            .clipShape(RoundedRectangle(cornerRadius: 14))
                        VideoLayerView(remote: false)
                            .frame(width: 66, height: 88)
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.4)))
                            .padding(8)
                    }
                }
                .frame(maxWidth: .infinity)
                .containerRelativeFrame(.vertical) { h, _ in min(h * 0.36, 420) }
                .contentShape(Rectangle())
                .onTapGesture { videoFullCall = call.id }
                .overlay(alignment: .topLeading) {
                    Button { videoFullCall = call.id } label: {
                        Image(systemName: "arrow.up.left.and.arrow.down.right").font(.headline).padding(10)
                            .background(.ultraThinMaterial, in: Circle())
                    }
                    .padding(8)
                    .accessibilityLabel("Video im Vollbild")
                }
                .onAppear { if hSize == .regular { videoFullCall = call.id } }
                .fullScreenCover(isPresented: Binding(get: { videoFullCall == call.id },
                                                      set: { if !$0 { videoFullCall = nil } })) {
                    VideoFullScreen(callId: call.id).environmentObject(sip)
                }
            }

            switch ph {
            case .incoming:
                HStack(spacing: 28) {
                    RoundButton(symbol: "recordingtape", color: .gray, label: L("Voicemail"), enabled: true) {
                        sip.decline(callId: call.id, toVoicemail: true)
                    }
                    RoundButton(symbol: "phone.down.fill", color: .red, label: L("Ablehnen"), enabled: true) {
                        sip.decline(callId: call.id, toVoicemail: false)
                    }
                    RoundButton(symbol: "phone.fill", color: .green, label: L("Annehmen"), enabled: true) {
                        CallKitProvider.shared.requestAnswer(callId: call.id)
                    }
                }
            case .outgoing:
                RoundButton(symbol: "phone.down.fill", color: .red, label: L("Auflegen"), enabled: true) {
                    CallKitProvider.shared.requestEnd(callId: call.id)
                }
            case .active:
                // mit Video oder Tonwahl kleinere Knöpfe, damit alles auf das iPhone passt
                let small = call.hasVideo || compactDTMF
                if showDTMF {
                    Text(dtmf.isEmpty ? " " : dtmf).font(.title2.monospacedDigit()).lineLimit(1).truncationMode(.head)
                    ScalingBlock(height: DialKeypad.height(key: 70, spacing: 14), minScale: 44 / 70) { f in
                        DialKeypad(shape: .circle, keySize: CGSize(width: 70 * f, height: 70 * f), spacing: 14 * f) { key in
                            // "+" gibt es als Tonwahl nicht
                            guard key != "+" else { return }
                            dtmf.append(key)
                            CallKitProvider.shared.requestDTMF(callId: call.id, digits: key)
                        }
                    }
                }
                HStack(spacing: small ? 14 : 22) {
                    RoundButton(symbol: sip.micMuted ? "mic.slash.fill" : "mic.slash", color: sip.micMuted ? .orange : .gray,
                                label: L("Stumm"), enabled: true, size: small ? 50 : 64) {
                        CallKitProvider.shared.requestMute(callId: call.id, muted: !sip.micMuted)
                    }
                    RoundButton(symbol: "circle.grid.3x3.fill", color: showDTMF ? .blue : .gray,
                                label: showDTMF ? L("Ausblenden") : L("Tastatur"), enabled: true, size: small ? 50 : 64) { showDTMF.toggle() }
                    RoundButton(symbol: sip.speakerOn ? "speaker.wave.3.fill" : "speaker.wave.2",
                                color: sip.speakerOn ? .blue : .gray, label: L("Lautsprecher"), enabled: true,
                                size: small ? 50 : 64) {
                        sip.toggleSpeaker()
                    }
                    if call.hasVideo {
                        RoundButton(symbol: call.sendsVideo ? "video.slash.fill" : "video.fill", color: .gray,
                                    label: call.sendsVideo ? L("Video aus") : L("Kamera an"), enabled: true, size: 50) {
                            sip.setVideo(callId: call.id, enabled: !call.sendsVideo)
                        }
                    }
                }
                HStack(spacing: small ? 14 : 22) {
                    if settings.aufnahmeErlaubt {
                        RoundButton(symbol: rec.isOn ? "stop.fill" : "record.circle",
                                    color: rec.isOn ? .red : .gray, label: rec.isOn ? L("Aufnahme läuft") : L("Aufnehmen"),
                                    enabled: rec.available && !rec.busy, size: small ? 50 : 64) { rec.toggle() }
                    }
                    RoundButton(symbol: call.isPaused ? "play.fill" : "pause.fill",
                                color: call.isPaused ? .orange : .gray,
                                label: call.isPaused ? L("Fortsetzen") : L("Halten"), enabled: true, size: small ? 50 : 64) {
                        CallKitProvider.shared.requestHold(callId: call.id, held: !call.isPaused)
                    }
                    RoundButton(symbol: "phone.down.fill", color: .red, label: L("Auflegen"), enabled: true,
                                size: small ? 50 : 64) {
                        CallKitProvider.shared.requestEnd(callId: call.id)
                    }
                }
                if sip.konferenzMoeglich {
                    Button { sip.konferenz() } label: {
                        Label("Konferenz (\(sip.calls.filter { $0.isEstablished }.count) Gespräche)", systemImage: "person.3.fill")
                    }
                    .buttonStyle(.bordered)
                }
                if settings.videoEnabled && !small {
                    Button { sip.setVideo(callId: call.id, enabled: !call.hasVideo) } label: {
                        Label(call.hasVideo ? "Video aus" : "Video einschalten",
                              systemImage: call.hasVideo ? "video.slash.fill" : "video.fill")
                    }
                    .buttonStyle(.bordered)
                }
                if settings.aufnahmeErlaubt, !rec.available, !rec.help.isEmpty {
                    Text(rec.help).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(ph == .active && call.hasVideo ? 12 : 18)
        .frame(maxWidth: .infinity)
        .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 22))
        .overlay(alignment: .topTrailing) {
            // Info: genutzte Codecs, Auflösung, Verschlüsselung
            if ph == .active {
                Button { showInfo = true } label: {
                    Image(systemName: "info.circle").font(.title3).padding(12)
                }
                .accessibilityLabel("Codecs und Verbindung")
                .popover(isPresented: $showInfo) {
                    VStack(alignment: .leading, spacing: 6) {
                        let lines = sip.calls.first { $0.id == call.id }?.mediaDetails ?? []
                        if lines.isEmpty { Text("Keine Angaben").foregroundStyle(.secondary) }
                        ForEach(lines, id: \.self) { Text($0).font(.callout).textSelection(.enabled) }
                    }
                    .padding()
                    .presentationCompactAdaptation(.popover)
                }
            }
        }
    }

    private func statusText(_ c: SIPManager.CallInfo, _ ph: Phase) -> String {
        switch ph {
        case .incoming: return L("Eingehender Anruf")
        case .outgoing: return L("Wählt …")
        case .active:
            let d = String(format: "%d:%02d", c.duration / 60, c.duration % 60)
            return c.isPaused ? L("Gehalten · \(d) – an einem anderen Gerät übernehmbar") : d
        }
    }

    /// Gehaltenes Gespräch eines anderen Geräts (wie der Übernehmen-Toast auf dem Mac)
    private func heldCard(_ h: SIPManager.HeldLineCall) -> some View {
        let number = h.remoteURI.replacingOccurrences(of: "sip:", with: "").components(separatedBy: "@").first ?? h.remoteURI
        return HStack(spacing: 14) {
            VStack(alignment: .leading, spacing: 2) {
                Text(h.remoteName.isEmpty ? number : h.remoteName).font(.headline).lineLimit(1)
                Text("Gehalten – hier übernehmen").font(.caption).foregroundStyle(.orange)
            }
            Spacer()
            Button { heldCalls.dismiss(h) } label: {
                Image(systemName: "xmark").font(.body.weight(.semibold)).foregroundStyle(.white)
                    .frame(width: 44, height: 44).background(Color.gray, in: Circle())
            }
            .buttonStyle(.plain).accessibilityLabel("Ausblenden")
            Button { heldCalls.takeOver(h) } label: {
                Image(systemName: "phone.arrow.down.left.fill").font(.body.weight(.semibold)).foregroundStyle(.white)
                    .frame(width: 44, height: 44).background(Color.green, in: Circle())
            }
            .buttonStyle(.plain).accessibilityLabel("Übernehmen")
        }
        .padding(14)
        .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 16))
    }
}

/// Video der Gegenstelle bildschirmfüllend, eigene Kamera klein, Knöpfe unten. Schließt sich, wenn das Video
/// oder das Gespräch endet.
private struct VideoFullScreen: View {
    let callId: String
    @EnvironmentObject private var sip: SIPManager
    @Environment(\.dismiss) private var dismiss
    /// Knöpfe erst nach Tipp aufs Bild, nach 5 s ohne Bedienung wieder weg
    @State private var showControls = false
    @State private var hideTask: Task<Void, Never>?

    private func revealControls() {
        withAnimation(.easeInOut(duration: 0.2)) { showControls = true }
        hideTask?.cancel()
        hideTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(5))
            guard !Task.isCancelled else { return }
            withAnimation(.easeInOut(duration: 0.3)) { showControls = false }
        }
    }

    var body: some View {
        let call = sip.calls.first { $0.id == callId }
        let showing = call?.hasVideo == true && call?.isEstablished == true
        ZStack(alignment: .bottom) {
            Color.black.ignoresSafeArea()
            VideoLayerView(remote: true).ignoresSafeArea()
            Color.clear.contentShape(Rectangle()).ignoresSafeArea()
                .onTapGesture { if showControls { hideTask?.cancel(); withAnimation { showControls = false } } else { revealControls() } }
                .accessibilityAddTraits(.isButton)
                .accessibilityLabel(showControls ? "Bedienelemente ausblenden" : "Bedienelemente einblenden")
            VStack(spacing: 16) {
                HStack {
                    Spacer()
                    VideoLayerView(remote: false)
                        .frame(width: 150, height: 200)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.5)))
                }
                HStack(spacing: 26) {
                    RoundButton(symbol: sip.micMuted ? "mic.slash.fill" : "mic.slash",
                                color: sip.micMuted ? .orange : .gray, label: L("Stumm"), enabled: true) {
                        CallKitProvider.shared.requestMute(callId: callId, muted: !sip.micMuted)
                    }
                    RoundButton(symbol: call?.sendsVideo == false ? "video.fill" : "video.slash.fill", color: .gray,
                                label: call?.sendsVideo == false ? L("Kamera an") : L("Video aus"), enabled: true) {
                        sip.setVideo(callId: callId, enabled: call?.sendsVideo == false)
                    }
                    RoundButton(symbol: "arrow.down.right.and.arrow.up.left", color: .gray, label: L("Verkleinern"),
                                enabled: true) { dismiss() }
                    RoundButton(symbol: "phone.down.fill", color: .red, label: L("Auflegen"), enabled: true) {
                        CallKitProvider.shared.requestEnd(callId: callId)
                    }
                }
                .padding(.vertical, 14).padding(.horizontal, 22)
                .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 26))
                .opacity(showControls ? 1 : 0)
                .allowsHitTesting(showControls)
                .simultaneousGesture(TapGesture().onEnded { revealControls() })   // Bedienung verlängert die 5 s
            }
            .padding(20)
        }
        .onChange(of: showing) { _, on in if !on { dismiss() } }
        .onDisappear { hideTask?.cancel() }
    }
}

private struct RoundButton: View {
    let symbol: String, color: Color, label: String, enabled: Bool
    var size: CGFloat = 64
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            VStack(spacing: size < 60 ? 4 : 6) {
                Image(systemName: symbol).font(size < 60 ? .title3 : .title2).foregroundStyle(.white)
                    .frame(width: size, height: size).background(color, in: Circle())
                Text(label).font(.caption).foregroundStyle(.secondary)
            }
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.4)
    }
}

struct RegistrationBadge: View {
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
        case .doNotDisturb: return .indigo
        default: return .gray
        }
    }
}

struct LogView: View {
    @EnvironmentObject private var sip: SIPManager
    var body: some View {
        NavigationStack {
            List(Array(sip.lastLog.enumerated().reversed()), id: \.offset) { _, line in
                Text(line).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
            }
            .navigationTitle("Protokoll")
            .toolbar {
                ShareLink(item: sip.lastLog.joined(separator: "\n")) { Image(systemName: "square.and.arrow.up") }
            }
        }
    }
}
