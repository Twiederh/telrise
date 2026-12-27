import SwiftUI
import UIKit
@preconcurrency import UserNotifications

/// Einsprung aus Kollegen, Anrufliste und Mitteilung: Unterhaltung öffnen und auf den Tab „Nachrichten“ wechseln.
@MainActor
final class ChatNavigation: ObservableObject {
    static let shared = ChatNavigation()
    /// zählt jede Anforderung, damit ContentView auch beim erneuten Öffnen derselben Nummer wechselt
    @Published private(set) var anforderungen = 0
    /// Unterhaltung, die geöffnet werden soll, aber deren Tab noch fehlt (Kaltstart: `chat.an` wird erst nach
    /// /client/v1/info wahr). ContentView löscht sie, sobald auf den Tab gewechselt wurde.
    @Published private(set) var ausstehend: String?

    func oeffnen(_ roh: String) {
        let nummer = ChatModell.normal(roh)   // +49…/0049… aus Kollegen, Anrufliste, Mitteilung
        guard !nummer.isEmpty else { return }
        ChatModell.shared.offen = nummer
        ausstehend = nummer
        anforderungen += 1
    }

    func erledigt() { ausstehend = nil }

    /// Mitteilung ohne Absender (Nachricht von einer Adresse über die zentrale Push-Zentrale): erst laden, dann öffnen.
    /// Beim Kaltstart ist der Chat erst nach /client/v1/info an, deshalb bis 10 s warten.
    func oeffnen(id: Int) async {
        let chat = ChatModell.shared
        for _ in 0..<20 {
            if chat.an { await chat.aktualisieren() }
            if let von = chat.absender(id: id) { return oeffnen(von) }
            try? await Task.sleep(for: .milliseconds(500))
        }
    }
}

/// Tab „Nachrichten“: Unterhaltungen der Anschlussnummer (telrise /client/v1/chat).
/// Der Long-Poll läuft nur, solange der Tab sichtbar und die App im Vordergrund ist (`aktiv`).
/// Der Text steht nie im Protokoll.
struct NachrichtenView: View {
    let aktiv: Bool
    @ObservedObject private var chat = ChatModell.shared
    @EnvironmentObject private var settings: PhoneSettings
    @State private var pfad: [String] = []
    @State private var neu = false
    @State private var papierkorb = false
    /// Mitteilungen für die App in iOS ausgeschaltet
    @State private var gesperrt = false

    var body: some View {
        NavigationStack(path: $pfad) {
            Group {
                if !settings.hasTelrise {
                    platzhalter(L("Keine Verbindung zu telrise eingerichtet."))
                } else if chat.unterhaltungen.isEmpty {
                    platzhalter(chat.fehler ?? L("Keine Nachrichten"))
                } else {
                    List {
                        if let f = chat.fehler { Text(f).font(.caption).foregroundStyle(.red) }
                        ForEach(chat.unterhaltungen) { u in
                            NavigationLink(value: u.nummer) { UnterhaltungZeile(u: u) }
                                .contextMenu {
                                    if chat.kannLoeschen, u.letzte != nil {
                                        Button("In den Papierkorb", systemImage: "trash", role: .destructive) {
                                            chat.loeschen(u.nummer, .papierkorb)
                                        }
                                    }
                                }
                                .swipeActions(edge: .trailing) {
                                    if chat.kannLoeschen, u.letzte != nil {
                                        Button("In den Papierkorb", systemImage: "trash", role: .destructive) {
                                            chat.loeschen(u.nummer, .papierkorb)
                                        }
                                    }
                                }
                        }
                    }
                    .listStyle(.plain)
                }
            }
            .safeAreaInset(edge: .top) { if gesperrt { mitteilungenAus } }
            .navigationTitle("Nachrichten")
            .navigationDestination(for: String.self) { UnterhaltungAnsicht(nummer: $0, aktiv: aktiv).id($0) }
            .toolbar {
                if !chat.papierkorb.isEmpty {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { papierkorb = true } label: { Image(systemName: "trash") }
                            .accessibilityLabel("Papierkorb")
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { neu = true } label: { Image(systemName: "square.and.pencil") }
                        .accessibilityLabel("Neue Nachricht")
                        .disabled(!settings.hasTelrise)
                }
            }
            .refreshable { await chat.aktualisieren() }
            .sheet(isPresented: $papierkorb) { PapierkorbAnsicht() }
            .sheet(isPresented: $neu) { ZielAuswahl { nr in neu = false; pfad = [nr] } }
        }
        // offene Unterhaltung <-> Navigationspfad
        .onChange(of: chat.offen, initial: true) { _, nr in
            if let nr { if pfad != [nr] { pfad = [nr] } } else if !pfad.isEmpty { pfad = [] }
        }
        .onChange(of: pfad) { _, p in if chat.offen != p.last { chat.offen = p.last } }
        .onChange(of: aktiv, initial: true) { _, a in
            chat.aktiv = a
            if a {
                Task { await chat.aktualisieren(); await chat.zieleLaden() }
                Task {
                    let e = await UNUserNotificationCenter.current().notificationSettings()
                    gesperrt = e.authorizationStatus == .denied || e.alertSetting == .disabled
                }
            }
        }
        .task(id: aktiv) { if aktiv { await schleife() } }
    }

    private var mitteilungenAus: some View {
        HStack {
            Text("Mitteilungen sind ausgeschaltet. Neue Nachrichten siehst du nur hier.").font(.footnote)
            Spacer()
            Button("Einstellungen") {
                if let u = URL(string: UIApplication.openNotificationSettingsURLString) { UIApplication.shared.open(u) }
            }.font(.footnote)
        }
        .padding(.horizontal).padding(.vertical, 8)
        .background(.yellow.opacity(0.25))
    }

    private func platzhalter(_ text: String) -> some View {
        Text(text).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity, maxHeight: .infinity).padding()
    }

    /// Long-Poll: fragt nur `events` ab (lesend). Ein Ereignis `chat` (ohne Text) löst das Holen der Nachrichten
    /// aus, ein neuer Stand der Besetztanzeige das der Kollegen (Punkt vor dem Namen). Sofortige leere Antworten
    /// warten 2 s, damit nie eine Dauerabfrage entsteht.
    private func schleife() async {
        var since = 0
        var ext = ""
        var fehler = 0
        /// zuletzt gemeldeter Stand, unabhängig davon, ob das Laden klappte (sonst Dauerabfrage)
        var pStand: Int?
        let kollegen = KollegenModell.shared
        kollegen.laden()
        while !Task.isCancelled {
            let s = PhoneSettings.shared
            let jetzt = s.extensionNumber.trimmingCharacters(in: .whitespaces)
            if jetzt != ext { ext = jetzt; since = 0; pStand = nil }
            guard s.hasTelrise, !ext.isEmpty, chat.an else {
                try? await Task.sleep(for: .seconds(30)); continue
            }
            do {
                let beginn = Date()
                let r = try await ClientAPI.events(ext: ext, since: since, wait: since == 0 ? 0 : 25,
                                                   praesenz: pStand ?? -1)
                if let p = r.praesenz {
                    if p != kollegen.stand { kollegen.laden() }
                    pStand = p
                }
                since = max(r.last, 1)
                fehler = 0
                if r.events.contains(where: { $0.type == "chat" }) || chat.fehler != nil {
                    await chat.aktualisieren()
                }
                if r.events.isEmpty, Date().timeIntervalSince(beginn) < 1 {
                    try? await Task.sleep(for: .seconds(2))
                }
            } catch {
                if Task.isCancelled { break }
                fehler += 1
                try? await Task.sleep(for: .seconds(min(60, 5 * fehler)))
            }
        }
    }
}

private func kurzeZeit(_ d: Date) -> String {
    if Calendar.current.isDateInToday(d) { return d.formatted(date: .omitted, time: .shortened) }
    if Calendar.current.isDateInYesterday(d) { return L("gestern") }
    return d.formatted(.dateTime.day().month(.twoDigits))
}

private struct UnterhaltungZeile: View {
    let u: Unterhaltung

    var body: some View {
        HStack(spacing: 8) {
            ChatSymbol(nummer: u.nummer)
            VStack(alignment: .leading, spacing: 2) {
                Text(u.anzeigename).lineLimit(1).fontWeight(u.ungelesen > 0 ? .semibold : .regular)
                Text(ChatModell.shared.vorschau(u)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 4)
            if let l = u.letzte { Text(kurzeZeit(l.datum)).font(.caption).foregroundStyle(.secondary) }
            if u.ungelesen > 0 {
                Text("\(u.ungelesen)").font(.caption2.bold()).foregroundStyle(.white)
                    .padding(.horizontal, 6).padding(.vertical, 1).background(Capsule().fill(Color.blue))
            }
        }
    }
}

private struct PapierkorbAnsicht: View {
    @ObservedObject private var chat = ChatModell.shared
    @Environment(\.dismiss) private var dismiss
    @State private var endgueltig: Unterhaltung?

    var body: some View {
        NavigationStack {
            Group {
                if chat.papierkorb.isEmpty {
                    Text("Papierkorb ist leer").font(.callout).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    List {
                        if let f = chat.fehler { Text(f).font(.caption).foregroundStyle(.red) }
                        Section {
                            ForEach(chat.papierkorb) { u in
                                HStack {
                                    UnterhaltungZeile(u: u)
                                    Button { chat.loeschen(u.nummer, .zurueck) } label: { Image(systemName: "arrow.uturn.backward") }
                                        .buttonStyle(.borderless).accessibilityLabel("Wiederherstellen")
                                    Button(role: .destructive) { endgueltig = u } label: { Image(systemName: "trash") }
                                        .buttonStyle(.borderless).foregroundStyle(.red).accessibilityLabel("Endgültig löschen")
                                }
                            }
                        } footer: {
                            Text("Unterhaltungen werden nach 30 Tagen im Papierkorb endgültig gelöscht.")
                        }
                    }
                }
            }
            .navigationTitle("Papierkorb")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Fertig") { dismiss() } } }
            .alert("Endgültig löschen?", isPresented: Binding(get: { endgueltig != nil }, set: { if !$0 { endgueltig = nil } }),
                   presenting: endgueltig) { u in
                Button("Löschen", role: .destructive) { chat.loeschen(u.nummer, .endgueltig) }
                Button("Abbrechen", role: .cancel) {}
            } message: { u in Text("Die Unterhaltung mit \(u.anzeigename) lässt sich danach nicht wiederherstellen.") }
        }
    }
}

private struct ZielAuswahl: View {
    @ObservedObject private var chat = ChatModell.shared
    @Environment(\.dismiss) private var dismiss
    let gewaehlt: (String) -> Void

    var body: some View {
        NavigationStack {
            Group {
                if chat.ziele.isEmpty, chat.eigeneAdresse == nil {
                    Text(chat.zieleFehler ?? L("Keine Anschlüsse mit App")).font(.callout).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    List {
                        if chat.gruppen != nil, !chat.ziele.isEmpty {
                            NavigationLink { GruppeAnsicht(gruppe: nil) { if let id = $0 { gewaehlt(id) } } } label: {
                                Label("Neue Gruppe", systemImage: "person.2")
                            }
                        }
                        ForEach(chat.gruppen ?? []) { g in
                            Button { gewaehlt(g.id) } label: {
                                HStack(spacing: 8) {
                                    ChatSymbol(nummer: g.id)
                                    Text(verbatim: g.name).lineLimit(1)
                                    Spacer()
                                    Text(chat.anzeige(von: g.id)).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            .foregroundStyle(.primary)
                        }
                        AdressEingabe(gewaehlt: gewaehlt)
                        ForEach(chat.ziele) { z in
                            Button { gewaehlt(z.nummer) } label: {
                                HStack(spacing: 8) {
                                    ChatSymbol(nummer: z.nummer)
                                    Text(z.anzeigename).lineLimit(1)
                                    Spacer()
                                    Text(z.anzeige).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            .foregroundStyle(.primary)
                        }
                    }
                }
            }
            .navigationTitle("Neue Nachricht an …")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Abbrechen") { dismiss() } } }
        }
        .onAppear { Task { await chat.zieleLaden() } }
    }
}

/// Nachricht an eine Adresse draußen (`name@domain`); nur sichtbar, wenn telrise das anbietet
private struct AdressEingabe: View {
    @ObservedObject private var chat = ChatModell.shared
    @State private var adresse = ""
    let gewaehlt: (String) -> Void

    var body: some View {
        if let eigene = chat.eigeneAdresse {
            Section {
                HStack {
                    TextField("name@domain", text: $adresse)
                        .keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .submitLabel(.continue).onSubmit(weiter)
                    Button("Weiter", action: weiter).disabled(!ChatModell.gueltigeAdresse(adresse))
                }
                .disabled(eigene.isEmpty)
            } header: {
                Text("Adresse draußen")
            } footer: {
                Text(eigene.isEmpty ? "Für diese Nummer ist keine Adresse eingetragen." : "Absender: \(eigene)")
            }
        }
    }

    private func weiter() {
        guard ChatModell.gueltigeAdresse(adresse) else { return }
        gewaehlt(ChatModell.normal(adresse))
    }
}

private struct UnterhaltungAnsicht: View {
    let nummer: String
    let aktiv: Bool
    @ObservedObject private var chat = ChatModell.shared
    @State private var text = ""
    @State private var bearbeiten = false

    private var verlauf: [ChatNachricht] { chat.nachrichten(mit: nummer) }
    private var ungelesen: Int { verlauf.filter { $0.von == nummer && $0.gelesen == nil }.count }
    private var laenge: Int { ChatModell.laenge(text) }
    private var kannSenden: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && laenge <= ChatModell.maxZeichen && !chat.sendet
    }
    private var titel: String {
        let n = chat.name(von: nummer)
        return n.isEmpty ? chat.anzeige(von: nummer) : n
    }

    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 6) {
                        ForEach(verlauf) { m in Blase(m: m, eigene: m.von != nummer).id(m.id) }
                    }
                    .padding(.horizontal, 12).padding(.vertical, 8)
                }
                .onAppear { if let l = verlauf.last { proxy.scrollTo(l.id, anchor: .bottom) } }
                .onChange(of: verlauf.last?.id) { _, id in if let id { withAnimation { proxy.scrollTo(id, anchor: .bottom) } } }
            }
            Divider()
            if let f = chat.fehler { meldung(f) }
            if let f = chat.sendeFehler { meldung(f) }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Nachricht", text: $text, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.roundedBorder)
                    .onChange(of: text) { chat.sendeFehlerLoeschen() }
                Button(action: senden) { Image(systemName: "arrow.up.circle.fill").font(.title2) }
                    .disabled(!kannSenden)
                    .accessibilityLabel("Senden")
            }
            .padding(.horizontal, 12).padding(.top, 8)
            if laenge >= 1800 {
                Text("\(laenge)/\(ChatModell.maxZeichen)").font(.caption2)
                    .foregroundStyle(laenge > ChatModell.maxZeichen ? .red : .secondary)
            }
            Color.clear.frame(height: 6)
        }
        .navigationTitle(titel)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                if ChatModell.istGruppe(nummer) {
                    if chat.gruppe(nummer) != nil {
                        Button { bearbeiten = true } label: { Image(systemName: "person.2") }.accessibilityLabel("Gruppe bearbeiten")
                    }
                } else {
                    if chat.kannErweitern(nummer) {
                        Button { bearbeiten = true } label: { Image(systemName: "person.badge.plus") }.accessibilityLabel("Neue Gruppe")
                    }
                    Button { anrufen() } label: { Image(systemName: "phone.fill") }.accessibilityLabel("Anrufen")
                }
            }
        }
        .sheet(isPresented: $bearbeiten) {
            NavigationStack {
                GruppeAnsicht(gruppe: chat.gruppe(nummer), mit: ChatModell.istGruppe(nummer) ? nil : nummer) { id in
                    bearbeiten = false
                    chat.offen = id          // nil nach dem Verlassen, sonst die gespeicherte bzw. neue Gruppe
                }
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Abbrechen") { bearbeiten = false } } }
            }
        }
        .onAppear { if aktiv { chat.gelesen(mit: nummer) } }
        .onChange(of: aktiv) { _, a in if a { chat.gelesen(mit: nummer) } }
        // Neue Nachrichten der offenen Unterhaltung sofort als gelesen melden
        .onChange(of: ungelesen) { _, n in if n > 0, aktiv { chat.gelesen(mit: nummer) } }
    }

    private func meldung(_ t: String) -> some View {
        Text(t).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 12).padding(.top, 4)
    }

    private func senden() {
        guard kannSenden else { return }
        let t = text
        Task { @MainActor in
            if await chat.senden(an: nummer, text: t) { text = "" }
        }
    }

    /// Wie das Wahlfeld: über CallKit; ContentView wechselt dabei auf den Tab Telefon
    private func anrufen() {
        let n = ChatModell.istAdresse(nummer) ? nummer : DialInput.digits(nummer)
        guard DialInput.isDialable(n) else { return }
        CallKitProvider.shared.startOutgoing(number: n, video: false)
    }
}

/// Gruppe anlegen (`gruppe` nil) oder ändern: Name, Mitglieder, verlassen. `fertig` bekommt die Kennung der gespeicherten
/// Gruppe, nil nach dem Verlassen.
private struct GruppeAnsicht: View {
    @ObservedObject private var chat = ChatModell.shared
    let gruppe: ChatGruppe?
    let fertig: (String?) -> Void
    @State private var name: String
    @State private var dabei: Set<String>
    @State private var verlassen = false
    @State private var laeuft = false

    /// `mit`: in einer neuen Gruppe schon angehakt (aus dem Chat mit einem Kollegen)
    init(gruppe: ChatGruppe?, mit: String? = nil, fertig: @escaping (String?) -> Void) {
        self.gruppe = gruppe
        self.fertig = fertig
        _name = State(initialValue: gruppe?.name ?? "")
        _dabei = State(initialValue: Set(gruppe?.mitglieder ?? [mit].compactMap { $0 }))
    }

    private var wahl: [(nummer: String, name: String)] { chat.auswahl(fuer: gruppe) }
    private var mitglieder: Set<String> { dabei.intersection(wahl.map(\.nummer)) }

    var body: some View {
        Form {
            Section {
                TextField("Name der Gruppe", text: $name)
            } footer: {
                if let f = chat.gruppenFehler { Text(f).foregroundStyle(.red) }
            }
            Section("Mitglieder") {
                ForEach(wahl, id: \.nummer) { z in
                    Button {
                        if dabei.contains(z.nummer) { dabei.remove(z.nummer) } else { dabei.insert(z.nummer) }
                    } label: {
                        HStack {
                            Text(z.name).lineLimit(1)
                            Spacer()
                            if dabei.contains(z.nummer) { Image(systemName: "checkmark").foregroundStyle(.tint) }
                        }
                    }
                    .foregroundStyle(.primary)
                    .accessibilityAddTraits(dabei.contains(z.nummer) ? .isSelected : [])
                }
            }
            if gruppe != nil {
                Section { Button("Gruppe verlassen", role: .destructive) { verlassen = true } }
            }
        }
        .navigationTitle(gruppe == nil ? "Neue Gruppe" : "Gruppe")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Speichern") {
                    laeuft = true
                    Task { @MainActor in
                        if let id = await chat.gruppeSpeichern(id: gruppe?.id, name: name, mitglieder: mitglieder) { fertig(id) }
                        laeuft = false
                    }
                }
                .disabled(laeuft || mitglieder.isEmpty || name.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .alert("Gruppe verlassen?", isPresented: $verlassen) {
            Button("Verlassen", role: .destructive) {
                guard let g = gruppe else { return }
                Task { @MainActor in if await chat.gruppeVerlassen(g.id) { fertig(nil) } }
            }
            Button("Abbrechen", role: .cancel) {}
        } message: { Text("Du bekommst danach keine Nachrichten dieser Gruppe mehr.") }
        .onAppear { chat.gruppenFehler = nil }
    }
}

private struct Blase: View {
    let m: ChatNachricht
    let eigene: Bool

    var body: some View {
        HStack {
            if eigene { Spacer(minLength: 50) }
            VStack(alignment: eigene ? .trailing : .leading, spacing: 1) {
                if let a = m.autor { Text(ChatModell.shared.titel(von: a)).font(.caption2).foregroundStyle(.secondary) }
                Text(m.text).textSelection(.enabled)
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(RoundedRectangle(cornerRadius: 12).fill(eigene ? Color.blue.opacity(0.25) : Color.primary.opacity(0.1)))
                HStack(spacing: 3) {
                    Text(m.datum.formatted(date: .omitted, time: .shortened))
                    if eigene { status }
                }
                .font(.caption2).foregroundStyle(.secondary)
                if eigene, let f = m.fehler { Text(f).font(.caption2).foregroundStyle(.red).lineLimit(3) }
            }
            if !eigene { Spacer(minLength: 50) }
        }
    }

    @ViewBuilder private var status: some View {
        switch m.status {
        case .fehler: Text("Nicht zugestellt").foregroundStyle(.red)
        case .gesendet: Text("✓").accessibilityLabel("Gesendet")
        case .zugestellt: Text("✓✓").accessibilityLabel("Zugestellt")
        case .gelesen: Text("✓✓").foregroundStyle(.blue).accessibilityLabel("Gelesen")
        }
    }
}
