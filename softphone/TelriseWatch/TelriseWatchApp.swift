import SwiftUI

/// Telrise Softphone auf der Apple Watch: Fernbedienung der iPhone-App. Gesprochen wird am iPhone bzw. dessen Headset.
@main
struct TelriseWatchApp: App {
    @Environment(\.scenePhase) private var phase

    init() { Verbindung.shared.start() }

    var body: some Scene {
        WindowGroup { StartView().environmentObject(Verbindung.shared) }
            .onChange(of: phase) { _, neu in if neu == .active { Verbindung.shared.standHolen() } }
    }
}

struct StartView: View {
    @EnvironmentObject private var v: Verbindung
    /// Gespräche, deren Ansicht der Benutzer zugemacht hat
    @State private var zu = Set<String>()

    private var gespraechOffen: Binding<Bool> {
        Binding(get: { v.stand.gespraeche.contains { !zu.contains($0.id) } },
                set: { if !$0 { zu = Set(v.stand.gespraeche.map(\.id)) } })
    }

    var body: some View {
        NavigationStack {
            List {
                if v.stand.eingerichtet {
                    ForEach(v.stand.gespraeche) { g in
                        Button { zu.remove(g.id) } label: {
                            Label { Text(verbatim: g.titel).lineLimit(1) } icon: { Image(systemName: "phone.connection.fill") }
                        }
                        .listItemTint(.green)
                    }
                    NavigationLink { KollegenView() } label: { Label("Kollegen", systemImage: "person.2.fill") }
                    NavigationLink { AnrufeView() } label: { Label("Anrufe", systemImage: "clock.fill") }
                    NavigationLink { VoicemailView() } label: { Label("Voicemail", systemImage: "recordingtape") }
                    NavigationLink { WaehlenView() } label: { Label("Wählen", systemImage: "circle.grid.3x3.fill") }
                    Toggle("Nicht stören", isOn: Binding(get: { v.stand.nichtStoeren },
                                                         set: { v.befehl(.nichtStoeren, ["an": $0]) }))
                    HStack(spacing: 6) {
                        Circle().fill(v.erreichbar && v.stand.bereit ? .green : .gray).frame(width: 8, height: 8).accessibilityHidden(true)
                        Text(verbatim: v.erreichbar ? v.stand.status : L("iPhone nicht erreichbar")).font(.footnote).foregroundStyle(.secondary)
                    }
                    .listRowBackground(Color.clear)
                } else if !v.erreichbar {
                    Text("iPhone nicht erreichbar").foregroundStyle(.secondary)
                } else if !v.bekannt {
                    ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear)
                } else {
                    Text("Telrise Softphone zuerst auf dem iPhone einrichten.").foregroundStyle(.secondary)
                }
            }
            .navigationTitle(Text(verbatim: "Telrise"))
        }
        .sheet(isPresented: gespraechOffen) { GespraechView() }
        .alert(Text(verbatim: v.fehler ?? ""), isPresented: Binding(get: { v.fehler != nil }, set: { if !$0 { v.fehler = nil } })) {
            Button("OK", role: .cancel) {}
        }
    }
}

// MARK: Gespräch

struct GespraechView: View {
    @EnvironmentObject private var v: Verbindung

    var body: some View {
        ScrollView {
            ForEach(v.stand.gespraeche) { g in
                VStack(spacing: 8) {
                    Text(verbatim: g.titel).font(.headline).lineLimit(2).multilineTextAlignment(.center)
                    Group {
                        if g.gehalten { Text("Gehalten") }
                        else if let b = g.beginn { Text(b, style: .timer).monospacedDigit() }
                        else { Text(g.eingehend ? "Eingehender Anruf" : "Wird angerufen …") }
                    }
                    .font(.footnote).foregroundStyle(.secondary)
                    HStack {
                        if g.beginn != nil {
                            knopf(v.stand.stumm ? "mic.slash.fill" : "mic.fill", "Stumm", v.stand.stumm ? .orange : .gray) {
                                v.befehl(.stumm, ["an": !v.stand.stumm])
                            }
                            knopf(g.gehalten ? "play.fill" : "pause.fill", g.gehalten ? "Fortsetzen" : "Halten", .gray) {
                                v.befehl(.halten, ["id": g.id, "an": !g.gehalten])
                            }
                        } else if g.eingehend {
                            knopf("phone.fill", "Annehmen", .green) { v.befehl(.annehmen, ["id": g.id]) }
                        }
                        knopf("phone.down.fill", "Auflegen", .red) { v.befehl(.auflegen, ["id": g.id]) }
                    }
                }
                .padding(.bottom, 8)
            }
            Text("Gesprochen wird am iPhone.").font(.caption2).foregroundStyle(.secondary)
        }
    }

    private func knopf(_ symbol: String, _ name: LocalizedStringKey, _ farbe: Color, _ aktion: @escaping () -> Void) -> some View {
        Button(action: aktion) { Image(systemName: symbol).font(.title3) }
            .buttonStyle(.borderedProminent).tint(farbe).accessibilityLabel(Text(name))
    }
}

// MARK: Kollegen

struct KollegenView: View {
    @EnvironmentObject private var v: Verbindung
    @State private var wahl: UhrKollegen.Eintrag?

    private var gruppen: [String] {
        (v.kollegen?.liste ?? []).reduce(into: []) { if !$0.contains($1.gruppe) { $0.append($1.gruppe) } }
    }

    var body: some View {
        List {
            ForEach(gruppen, id: \.self) { g in
                Section {
                    ForEach((v.kollegen?.liste ?? []).filter { $0.gruppe == g }) { k in
                        Button { wahl = k } label: { zeile(k) }
                    }
                } header: {
                    if !g.isEmpty { Text(verbatim: g) } else if gruppen.count > 1 { Text("Ohne Gruppe") }
                }
            }
        }
        .overlay { Leer(leer: v.kollegen?.liste.isEmpty, text: "Keine Kollegen") }
        .navigationTitle(Text(verbatim: v.kollegen?.titel ?? L("Kollegen")))
        // Besetztanzeige nur, solange die Liste offen ist; alle 10 s neu
        .task {
            while !Task.isCancelled {
                await v.kollegenLaden()
                if v.fehler != nil { return }
                try? await Task.sleep(for: .seconds(10))
            }
        }
        .anrufFrage($wahl, name: \.name, nummer: \.nummer)
    }

    private func zeile(_ k: UhrKollegen.Eintrag) -> some View {
        HStack(spacing: 8) {
            Circle().fill(farbe(k.zustand)).frame(width: 10, height: 10).accessibilityHidden(true)
            VStack(alignment: .leading) {
                Text(verbatim: k.name).lineLimit(1)
                Text(verbatim: k.text).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            }
        }
    }

    /// Farben wie KollegenZustand in den anderen Apps
    private func farbe(_ zustand: String) -> Color {
        switch zustand {
        case "frei": return .green
        case "klingelt": return .yellow
        case "spricht": return .red
        case "gehalten": return .orange
        case "termin": return .purple
        default: return .gray
        }
    }
}

// MARK: Anrufliste

struct AnrufeView: View {
    @EnvironmentObject private var v: Verbindung
    @State private var wahl: UhrStand.Anruf?

    var body: some View {
        List(v.stand.anrufe) { a in
            Button { wahl = a } label: {
                HStack(spacing: 8) {
                    Image(systemName: a.symbol).font(.caption).foregroundStyle(a.verpasst ? .red : .secondary)
                    VStack(alignment: .leading) {
                        Text(verbatim: a.titel).lineLimit(1).foregroundStyle(a.verpasst ? .red : .primary)
                        Text(a.datum, format: .relative(presentation: .named)).font(.caption2).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .overlay { Leer(leer: v.stand.anrufe.isEmpty, text: "Keine Anrufe") }
        .navigationTitle("Anrufe")
        .anrufFrage($wahl, name: \.titel, nummer: \.nummer)
    }
}

// MARK: Voicemail

struct VoicemailView: View {
    @EnvironmentObject private var v: Verbindung

    var body: some View {
        List(v.voicemail ?? []) { m in
            Button { v.abspielen(m) } label: {
                HStack(spacing: 8) {
                    if v.holt == m.id { ProgressView().frame(width: 24) }
                    else {
                        Image(systemName: v.spielt == m.id ? "stop.circle.fill" : "play.circle.fill")
                            .font(.title3).foregroundStyle(v.spielt == m.id ? .red : .accentColor)
                    }
                    VStack(alignment: .leading) {
                        Text(verbatim: m.titel).fontWeight(m.neu ? .semibold : .regular).lineLimit(1)
                        (Text(m.datum, format: .relative(presentation: .named)) + Text(verbatim: " · \(m.dauer) s"))
                            .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    }
                    if m.neu { Spacer(); Circle().fill(.blue).frame(width: 7, height: 7).accessibilityLabel("neu") }
                }
            }
            .swipeActions(edge: .trailing) {
                Button(role: .destructive) { v.loeschen(m) } label: { Label("Löschen", systemImage: "trash") }
            }
            .swipeActions(edge: .leading) {
                if !m.nummer.isEmpty {
                    Button { v.anrufen(m.nummer) } label: { Label("Rückruf", systemImage: "phone.fill") }.tint(.green)
                }
            }
        }
        .overlay { Leer(leer: v.voicemail?.isEmpty, text: "Keine Nachrichten") }
        .navigationTitle("Voicemail")
        .task { await v.voicemailLaden() }
        .onDisappear { v.stopp() }
    }
}

// MARK: Wählen

struct WaehlenView: View {
    @EnvironmentObject private var v: Verbindung
    @State private var nummer = ""
    private let tasten = [["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"], ["*", "0", "#"]]

    var body: some View {
        VStack(spacing: 3) {
            HStack {
                Text(verbatim: nummer.isEmpty ? " " : nummer).font(.title3).monospacedDigit().lineLimit(1).truncationMode(.head)
                    .frame(maxWidth: .infinity)
                if !nummer.isEmpty {
                    Button { nummer.removeLast() } label: { Image(systemName: "delete.left") }
                        .buttonStyle(.plain).accessibilityLabel("Löschen")
                }
            }
            ForEach(tasten, id: \.self) { reihe in
                HStack(spacing: 3) {
                    ForEach(reihe, id: \.self) { t in
                        Text(verbatim: t).font(.title3)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                            .background(.gray.opacity(0.25), in: RoundedRectangle(cornerRadius: 8))
                            .contentShape(Rectangle())
                            .onTapGesture { nummer += t }
                            // lange auf 0: +
                            .onLongPressGesture { nummer += t == "0" ? "+" : t }
                            .accessibilityAddTraits(.isButton)
                    }
                }
            }
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button { v.anrufen(nummer) } label: { Image(systemName: "phone.fill") }
                    .tint(.green).disabled(nummer.isEmpty).accessibilityLabel("Anrufen")
            }
        }
    }
}

// MARK: Gemeinsames

/// Über einer leeren Liste: lädt noch (leer = nil) oder nichts da
private struct Leer: View {
    let leer: Bool?
    let text: LocalizedStringKey
    @EnvironmentObject private var v: Verbindung

    var body: some View {
        if leer == nil, v.laedt { ProgressView() } else if leer == true { Text(text).foregroundStyle(.secondary) }
    }
}

private extension View {
    /// Rückfrage vor dem Anruf, auf der Uhr tippt man leicht daneben
    func anrufFrage<T>(_ wahl: Binding<T?>, name: KeyPath<T, String>, nummer: KeyPath<T, String>) -> some View {
        confirmationDialog(Text(verbatim: wahl.wrappedValue?[keyPath: name] ?? ""),
                           isPresented: Binding(get: { wahl.wrappedValue != nil }, set: { if !$0 { wahl.wrappedValue = nil } }),
                           titleVisibility: .visible, presenting: wahl.wrappedValue) { w in
            Button("Anrufen") { Verbindung.shared.anrufen(w[keyPath: nummer]) }
            Button("Abbrechen", role: .cancel) {}
        } message: { w in Text(verbatim: w[keyPath: nummer]) }
    }
}
