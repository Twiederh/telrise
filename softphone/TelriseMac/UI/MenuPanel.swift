import SwiftUI
import AppKit
import Combine

/// Symbol in der Menüleiste (AppKit-NSStatusItem, immer sichtbar) mit Popover:
/// Status · Softphone/Telefonsteuerung · Wähltastatur · Anrufliste · Einstellungen.
@MainActor
final class StatusBarController: NSObject, NSPopoverDelegate {
    static let shared = StatusBarController()

    private var item: NSStatusItem?
    private let popover = NSPopover()
    private var cancellables = Set<AnyCancellable>()

    func setup() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.target = self
        item.button?.action = #selector(toggle(_:))
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        item.isVisible = true
        self.item = item

        popover.behavior = .transient
        popover.animates = true
        popover.delegate = self
        popover.contentViewController = NSHostingController(rootView: MenuPanel()
            .environmentObject(SIPManager.shared)
            .environmentObject(PhoneSettings.shared)
            .environmentObject(DeskPhoneController.shared)
            .environmentObject(CallHistory.shared))

        // Symbol je nach Zustand
        Publishers.CombineLatest4(SIPManager.shared.$registration, SIPManager.shared.$calls,
                                  PhoneSettings.shared.$macMode, DeskPhoneController.shared.$status)
            .receive(on: RunLoop.main)
            .sink { [weak self] reg, calls, mode, desk in
                MainActor.assumeIsolated { self?.updateIcon(reg: reg, calls: calls, mode: mode, desk: desk) }
            }
            .store(in: &cancellables)

        // Zahl der ungelesenen Nachrichten neben dem Symbol
        ChatModell.shared.$nachrichtenListe
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in
                MainActor.assumeIsolated {
                    let n = ChatModell.shared.ungelesenGesamt
                    self?.item?.button?.imagePosition = n > 0 ? .imageLeading : .imageOnly
                    self?.item?.button?.title = n > 0 ? " \(n)" : ""
                }
            }
            .store(in: &cancellables)
    }

    /// Unterhaltung im Menüfenster öffnen (Mitteilung, Banner)
    func chatZeigen(_ nr: String) {
        UserDefaults.standard.set("chat", forKey: "menuPanelList")
        ChatModell.shared.oeffnen(nr)
        show()
    }

    private func updateIcon(reg: SIPManager.RegistrationStatus, calls: [SIPManager.CallInfo], mode: MacMode, desk: LineStatus) {
        var name = "phone"
        var tip = "Telrise Softphone"
        if !calls.isEmpty || (mode == .deskPhone && [.busy, .dialing].contains(desk.state)) {
            name = "phone.connection.fill"; tip = L("Telrise Softphone – im Gespräch")
        } else if mode == .deskPhone && desk.state == .ringing {
            name = "phone.badge.waveform.fill"
        } else if reg.kannTelefonieren {
            name = mode == .deskPhone ? "phone.arrow.up.right.fill" : "phone.fill"
            tip = L("Telrise Softphone – angemeldet")
        } else {
            tip = L("Telrise Softphone – \(reg.label)")
        }
        let img = NSImage(systemSymbolName: name, accessibilityDescription: tip)
            ?? NSImage(systemSymbolName: "phone", accessibilityDescription: tip)
        img?.isTemplate = true
        item?.button?.image = img
        item?.button?.toolTip = tip
        // nicht angemeldet: leicht ausgegraut
        if reg.kannTelefonieren { item?.button?.appearsDisabled = false } else { item?.button?.appearsDisabled = calls.isEmpty }
    }

    @objc private func toggle(_ sender: Any?) {
        popover.isShown ? close() : show()
    }

    func show(number: String? = nil) {
        guard let button = item?.button else { return }
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
        if let number { NotificationCenter.default.post(name: .telrisePrefillNumber, object: number) }
    }

    func close() { popover.performClose(nil) }

    func popoverDidShow(_ notification: Notification) {
        KollegenModell.shared.aktiv = true
        ChatModell.shared.aktiv = true
        let liste = UserDefaults.standard.string(forKey: "menuPanelList")
        UmleitungModell.shared.offen = true
        if liste == nil || liste == "history" { UmleitungModell.shared.laden() }
        KollegenModell.shared.laden()                // auch für den Namen des Reiters
        if liste == "chat", let nr = ChatModell.shared.offen { ChatModell.shared.gelesen(mit: nr) }
        if liste == "chat" { Task { await ChatModell.shared.aktualisieren(); await ChatModell.shared.zieleLaden() } }
    }
    func popoverDidClose(_ notification: Notification) {
        UmleitungModell.shared.offen = false
        KollegenModell.shared.aktiv = false
        ChatModell.shared.aktiv = false
    }
}

struct MenuPanel: View {
    @EnvironmentObject private var sip: SIPManager
    @EnvironmentObject private var settings: PhoneSettings
    @EnvironmentObject private var desk: DeskPhoneController
    @EnvironmentObject private var history: CallHistory
    @ObservedObject private var media = MediaLibrary.shared
    @ObservedObject private var chat = ChatModell.shared
    @ObservedObject private var kollegen = KollegenModell.shared
    @State private var showLog = false
    /// unterer Bereich: Anrufliste, Voicemail oder Aufnahmen (telrise)
    @AppStorage("menuPanelList") private var list = "history"

    /// „chat“ nur, solange das Modul bei telrise an ist
    private var liste: String { list == "chat" && !chat.an ? "history" : list }

    var body: some View {
        VStack(spacing: 10) {
            // Kopf: Status + Einstellungen/Beenden
            HStack(spacing: 8) {
                Circle().fill(statusColor).frame(width: 8, height: 8)
                Text(statusLine).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Spacer()
                Button { sip.setDoNotDisturb(!sip.doNotDisturb) } label: {
                    Image(systemName: sip.doNotDisturb ? "moon.fill" : "moon")
                }
                .buttonStyle(.borderless)
                .help(sip.doNotDisturb ? "Nicht stören ausschalten" : "Nicht stören: abmelden, dieser Mac klingelt nicht")
                Button { StatusBarController.shared.close(); SettingsWindow.shared.show() } label: {
                    Image(systemName: "gearshape")
                }
                .buttonStyle(.borderless).help("Einstellungen (⌘,)")
                .keyboardShortcut(",")
                Button { NSApp.terminate(nil) } label: { Image(systemName: "power") }
                    .buttonStyle(.borderless).help("Telrise Softphone beenden – \(BuildInfo.text)")
            }
            .padding(.horizontal, 14)
            .padding(.top, 12)

            Picker("", selection: $settings.macMode) {
                Text("Softphone").tag(MacMode.softphone)
                Text("Telefonsteuerung").tag(MacMode.deskPhone)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .padding(.horizontal, 14)

            DialpadView()

            Divider()

            Picker("", selection: Binding(get: { liste }, set: { list = $0 })) {
                Text("Anrufe").tag("history")
                Text(media.newVoicemails > 0 ? "Voicemail (\(media.newVoicemails))" : "Voicemail").tag("voicemail")
                Text("Aufnahmen").tag("recordings")
                Text(verbatim: kollegen.titel).tag("kollegen")
                if chat.an {
                    Text(chat.ungelesenGesamt > 0 ? "Nachr. (\(chat.ungelesenGesamt))" : "Nachrichten").tag("chat")
                }
            }
            .pickerStyle(.segmented)
            .controlSize(.small)
            .labelsHidden()
            .padding(.horizontal, 14)
            .onAppear { media.refresh() }

            if liste == "history" {
                UmleitungFeld()
                    .controlSize(.small).font(.callout)
                    .padding(.horizontal, 14)
            }

            if liste == "kollegen" {
                KollegenListe()
            } else if liste == "chat" {
                ChatBereich()
            } else if liste != "history" {
                MediaListView(source: liste == "voicemail" ? .voicemail : .recordings) { number in
                    StatusBarController.shared.close()
                    URLRouter.dial(number)
                }
                .frame(height: 220)
                .padding(.bottom, 8)
            } else if history.entries.isEmpty {
                Text("Keine Anrufe").font(.callout).foregroundStyle(.secondary).padding(.bottom, 12)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(history.entries.prefix(30)) { e in
                            HistoryRow(entry: e) { callBack(e) }
                        }
                    }
                }
                .frame(height: min(CGFloat(history.entries.count), 5) * 40)
                HStack {
                    Spacer()
                    Button("Liste leeren") { history.clear() }.buttonStyle(.borderless).font(.caption)
                }
                .padding(.horizontal, 14)
                .padding(.bottom, 10)
            }
        }
        .frame(width: 340)
    }

    private func callBack(_ e: CallHistory.Entry) {
        StatusBarController.shared.close()
        URLRouter.dial(e.number)
    }

    private var statusColor: Color {
        switch sip.registration {
        case .ok: return .green
        case .progress, .zweitserver: return .orange
        case .failed: return .red
        default: return .gray
        }
    }

    private var statusLine: String {
        switch settings.macMode {
        case .softphone:
            return "\(settings.extensionNumber.isEmpty ? L("Softphone") : settings.extensionNumber) · \(sip.registration.label)"
        case .deskPhone:
            let ext = !settings.deskPhoneName.isEmpty ? settings.deskPhoneName
                : (settings.deskPhoneExtension.isEmpty ? "?" : settings.deskPhoneExtension)
            if sip.registration.kannTelefonieren { return L("Tischtelefon \(ext) · \(desk.status.state.label)") }
            return L("Tischtelefon \(ext) · \(sip.registration.label)")
        }
    }
}

private struct HistoryRow: View {
    let entry: CallHistory.Entry
    let action: () -> Void
    @State private var hover = false
    @ObservedObject private var chat = ChatModell.shared

    var body: some View {
        HStack(spacing: 0) {
            Button(action: action) {
                HStack(spacing: 10) {
                    Image(systemName: entry.symbol)
                        .foregroundStyle(entry.direction == .missed ? .red : .secondary)
                        .frame(width: 18)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(entry.title).lineLimit(1)
                            .foregroundStyle(entry.direction == .missed ? .red : .primary)
                        Text(entry.viaDeskPhone ? L("Tischtelefon") : (entry.name.isEmpty ? "" : entry.number))
                            .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer()
                    Text(Self.when(entry.date)).font(.caption).foregroundStyle(.secondary)
                    Image(systemName: "phone.fill").font(.caption).foregroundStyle(.green).opacity(hover ? 1 : 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Rückruf")
            if chat.hatZiel(entry.number) {
                Button { ChatBereich.oeffnen(entry.number) } label: { Image(systemName: "bubble.left") }
                    .buttonStyle(.borderless).help("Nachricht schreiben")
                    .padding(.leading, 8)
            }
        }
        .padding(.horizontal, 14)
        .frame(height: 40)
        .background(hover ? Color.primary.opacity(0.06) : .clear)
        .onHover { hover = $0 }
    }

    static func when(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return d.formatted(date: .omitted, time: .shortened) }
        if Calendar.current.isDateInYesterday(d) { return L("gestern") }
        return d.formatted(.dateTime.day().month(.twoDigits))
    }
}

/// Reiter „Kollegen“: Besetztanzeige der internen Anschlüsse
private struct KollegenListe: View {
    @ObservedObject private var modell = KollegenModell.shared
    @State private var bearbeiten = false
    @State private var eingabe: GruppenEingabe?
    @State private var name = ""
    @FocusState private var tippt: Bool

    private var sichtbar: [Kollege] { bearbeiten ? modell.kollegen : modell.kollegen.filter { !$0.ausgeblendet } }

    var body: some View {
        VStack(spacing: 6) {
            HStack {
                Toggle("Unsichtbar", isOn: Binding(get: { modell.unsichtbar }, set: { modell.setUnsichtbar($0) }))
                    .toggleStyle(.switch).controlSize(.small)
                    .disabled(modell.unsichtbarFest)
                    .help(modell.unsichtbarFest ? "Vom Administrator festgelegt" : "Andere sehen „Status unbekannt“")
                Spacer()
                Button(bearbeiten ? "Fertig" : "Bearbeiten") { bearbeiten.toggle() }
                    .buttonStyle(.borderless).font(.caption)
            }
            .padding(.horizontal, 14)
            if let f = modell.fehler {
                Text(f).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 14)
            }
            if let e = eingabe {                     // im Menüfenster kein eigener Dialog, er schlösse es
                HStack {
                    TextField("Name der Gruppe", text: $name).textFieldStyle(.roundedBorder).focused($tippt)
                        .onSubmit { fertig(e) }
                    Button("Speichern") { fertig(e) }.disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
                    Button("Abbrechen") { eingabe = nil }
                }
                .controlSize(.small).padding(.horizontal, 14)
            }
            if sichtbar.isEmpty {
                Text(modell.fehler == nil ? L("Keine Einträge") : "").font(.callout).foregroundStyle(.secondary)
                    .frame(height: 60)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(modell.abschnitte(sichtbar)) { g in
                            if g.name != nil {
                                GruppenKopf(gruppe: g, bearbeiten: bearbeiten, eingabe: $eingabe)
                                    .font(.caption).menuStyle(.borderlessButton).padding(.horizontal, 14).frame(height: 24)
                            }
                            if modell.offen(g) {
                                ForEach(g.leute) { k in
                                    KollegeZeile(kollege: k, bearbeiten: bearbeiten, heranholen: modell.heranholen, eingabe: $eingabe)
                                }
                            }
                        }
                    }
                }
                .frame(height: 220)
            }
        }
        .padding(.bottom, 8)
        .onAppear { modell.laden() }
        .onChange(of: eingabe) { _, e in
            if case .umbenennen(let n)? = e { name = n } else { name = "" }
            tippt = e != nil
        }
    }

    private func fertig(_ e: GruppenEingabe) {
        modell.uebernehmen(e, name)
        eingabe = nil
    }
}

private struct KollegeZeile: View {
    let kollege: Kollege
    let bearbeiten: Bool
    let heranholen: Bool
    @Binding var eingabe: GruppenEingabe?
    @ObservedObject private var modell = KollegenModell.shared
    @State private var hover = false
    @ObservedObject private var chat = ChatModell.shared

    var body: some View {
        HStack(spacing: 8) {
            Circle().fill(kollege.zustand.farbe).frame(width: 9, height: 9)
            VStack(alignment: .leading, spacing: 1) {
                Text(kollege.anzeigename).lineLimit(1)
                    .foregroundStyle(kollege.ausgeblendet ? .secondary : .primary)
                Text("\(kollege.nummer) · \(kollege.zustand.text(bis: kollege.bis))")
                    .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 4)
            if bearbeiten {
                ordner
                Button { KollegenModell.shared.verschiebe(kollege, -1) } label: { Image(systemName: "chevron.up") }
                    .buttonStyle(.borderless)
                Button { KollegenModell.shared.verschiebe(kollege, 1) } label: { Image(systemName: "chevron.down") }
                    .buttonStyle(.borderless)
                Button { KollegenModell.shared.setAusgeblendet(kollege, !kollege.ausgeblendet) } label: {
                    Image(systemName: kollege.ausgeblendet ? "eye.slash" : "eye")
                }
                .buttonStyle(.borderless).help(kollege.ausgeblendet ? "Einblenden" : "Ausblenden")
            } else {
                ordner.opacity(hover ? 1 : 0)        // nur unsichtbar: verschwände es, schlösse sich sein offenes Menü
                if heranholen && kollege.zustand == .klingelt {
                    Button("Heranholen") { wählen("**" + kollege.nummer) }
                        .buttonStyle(.borderless).font(.caption)
                }
                if chat.hatZiel(kollege.nummer) {
                    Button("Nachricht") { ChatBereich.oeffnen(kollege.nummer) }
                        .buttonStyle(.borderless).font(.caption)
                }
                Button("Anrufen") { wählen(kollege.nummer) }
                    .buttonStyle(.borderless).font(.caption)
            }
        }
        .padding(.horizontal, 14)
        .frame(height: 40)
        .background(hover ? Color.primary.opacity(0.06) : .clear)
        .onHover { hover = $0 }
        .contextMenu { if modell.kannGruppen { Menu("Gruppe") { GruppenWahl(kollege: kollege, eingabe: $eingabe) } } }
    }

    @ViewBuilder private var ordner: some View {
        if modell.kannGruppen {
            Menu { GruppenWahl(kollege: kollege, eingabe: $eingabe) } label: {
                Image(systemName: kollege.gruppe.isEmpty ? "folder" : "folder.fill")
            }
            .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().help("Gruppe")
        }
    }

    private func wählen(_ nummer: String) {
        StatusBarController.shared.close()
        URLRouter.dial(nummer)
    }
}
