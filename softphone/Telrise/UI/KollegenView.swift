import SwiftUI
import UIKit

/// Tab „Kollegen“: Besetztanzeige der internen Anschlüsse (telrise /client/v1/praesenz).
/// Abfragen laufen nur, solange der Tab sichtbar und die App im Vordergrund ist (`aktiv`); sonst gar keine.
struct KollegenView: View {
    let aktiv: Bool
    @ObservedObject private var modell = KollegenModell.shared
    @ObservedObject private var chat = ChatModell.shared
    @EnvironmentObject private var settings: PhoneSettings
    @State private var bearbeiten = false
    @State private var einstellungen = false
    @State private var eingabe: GruppenEingabe?
    @State private var name = ""

    private var sichtbar: [Kollege] { bearbeiten ? modell.kollegen : modell.kollegen.filter { !$0.ausgeblendet } }

    var body: some View {
        NavigationStack {
            Group {
                if !settings.hasTelrise {
                    placeholder(L("Keine Verbindung zu telrise eingerichtet."))
                } else if sichtbar.isEmpty {
                    placeholder(modell.fehler ?? L("Keine Einträge"))
                } else {
                    List {
                        if let f = modell.fehler { Text(f).font(.caption).foregroundStyle(.red) }
                        ForEach(modell.abschnitte(sichtbar)) { g in
                            Section {
                                if modell.offen(g) {
                                    ForEach(g.leute) { k in zeile(k) }
                                        .onMove { modell.verschiebe(in: g, von: $0, nach: $1) }
                                }
                            } header: {
                                if g.name != nil {
                                    GruppenKopf(gruppe: g, bearbeiten: bearbeiten, eingabe: $eingabe).font(.subheadline).textCase(nil)
                                }
                            }
                        }
                    }
                    .listStyle(.plain)
                    .environment(\.editMode, .constant(bearbeiten ? .active : .inactive))
                }
            }
            .navigationTitle(Text(verbatim: modell.titel))
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { einstellungen = true } label: { Image(systemName: "gearshape") }
                        .accessibilityLabel("Einstellungen")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button(bearbeiten ? "Fertig" : "Bearbeiten") { bearbeiten.toggle() }
                }
            }
            .refreshable { modell.laden() }
            .sheet(isPresented: $einstellungen) { KollegenEinstellungen() }
            .onChange(of: eingabe) { _, e in if case .umbenennen(let n)? = e { name = n } else { name = "" } }
            .alert(eingabeTitel, isPresented: Binding(get: { eingabe != nil }, set: { if !$0 { eingabe = nil } }), presenting: eingabe) { e in
                TextField("Name der Gruppe", text: $name)
                Button("Speichern") { modell.uebernehmen(e, name) }
                Button("Abbrechen", role: .cancel) {}
            }
        }
        .task(id: aktiv) { if aktiv { await modell.beobachten() } }
    }

    private var eingabeTitel: String {
        if case .umbenennen? = eingabe { return L("Gruppe umbenennen") }
        return L("Neue Gruppe")
    }

    private func placeholder(_ text: String) -> some View {
        Text(text).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity, maxHeight: .infinity).padding()
    }

    private func zeile(_ k: Kollege) -> some View {
        HStack(spacing: 10) {
            Circle().fill(k.zustand.farbe).frame(width: 12, height: 12)
            VStack(alignment: .leading, spacing: 2) {
                Text(k.anzeigename).lineLimit(1).foregroundStyle(k.ausgeblendet ? .secondary : .primary)
                Text("\(k.nummer) · \(k.zustand.text(bis: k.bis))").font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 4)
            if bearbeiten {
                if modell.kannGruppen {
                    Menu { GruppenWahl(kollege: k, eingabe: $eingabe) } label: { Image(systemName: k.gruppe.isEmpty ? "folder" : "folder.fill") }
                        .accessibilityLabel("Gruppe")
                }
                Button { modell.setAusgeblendet(k, !k.ausgeblendet) } label: {
                    Image(systemName: k.ausgeblendet ? "eye.slash" : "eye")
                }
                .buttonStyle(.borderless)
                .accessibilityLabel(k.ausgeblendet ? "Einblenden" : "Ausblenden")
            } else {
                if modell.heranholen && k.zustand == .klingelt {
                    Button("Heranholen") { wählen("**" + k.nummer) }.buttonStyle(.bordered)
                }
                if chat.hatZiel(k.nummer) {
                    Button { ChatNavigation.shared.oeffnen(k.nummer) } label: { Image(systemName: "bubble.left") }
                        .buttonStyle(.bordered).accessibilityLabel("Nachricht")
                }
                Button { wählen(k.nummer) } label: { Image(systemName: "phone.fill") }
                    .buttonStyle(.bordered).tint(.green).accessibilityLabel("Anrufen")
            }
        }
        .font(.body)
        .contextMenu { if modell.kannGruppen { Menu("Gruppe") { GruppenWahl(kollege: k, eingabe: $eingabe) } } }
    }

    /// Wie das Wahlfeld: über CallKit und SIPManager
    private func wählen(_ nummer: String) {
        let n = DialInput.digits(nummer)
        guard DialInput.isDialable(n) else { return }
        CallKitProvider.shared.startOutgoing(number: n, video: false)
    }
}

extension KollegenModell {
    /// Long-Poll auf die Besetztanzeige (Tab „Kollegen“ und CarPlay), läuft bis zum Abbruch der Task.
    /// Fragt nur `events` ab (lesend, verbraucht nichts): `since` kommt aus der Antwort, Ereignisse (held, lobby) werden hier ignoriert, iOS bekommt sie per Push.
    func beobachten() async {
        var since = 0
        var ext = ""
        var fehler = 0
        /// zuletzt gemeldeter Stand, unabhängig davon, ob das Laden der Liste klappte (sonst Dauerabfrage)
        var pStand: Int?
        laden()
        while !Task.isCancelled {
            let s = PhoneSettings.shared
            let jetzt = s.extensionNumber.trimmingCharacters(in: .whitespaces)
            if jetzt != ext { ext = jetzt; since = 0; pStand = nil }
            guard s.hasTelrise, !ext.isEmpty else {
                try? await Task.sleep(for: .seconds(30)); continue
            }
            do {
                let beginn = Date()
                let r = try await ClientAPI.events(ext: ext, since: since, wait: since == 0 ? 0 : 25,
                                                   praesenz: pStand ?? -1)
                if let p = r.praesenz {
                    if p != stand { laden() }
                    pStand = p
                }
                // Im Auto ist nur diese Abfrage aktiv, der Reiter „Nachrichten“ dort lebt davon
                if r.events.contains(where: { $0.type == "chat" }) { Task { await ChatModell.shared.aktualisieren() } }
                // Absicherung: sofortige Antwort ohne Ereignisse darf nie zur Dauerabfrage werden
                if since > 0, r.events.isEmpty, Date().timeIntervalSince(beginn) < 1 {
                    try? await Task.sleep(for: .seconds(2))
                }
                since = max(r.last, 1)
                fehler = 0
            } catch {
                if Task.isCancelled { break }
                fehler += 1
                try? await Task.sleep(for: .seconds(min(60, 5 * fehler)))
            }
        }
    }
}

private struct KollegenEinstellungen: View {
    @ObservedObject private var modell = KollegenModell.shared
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Unsichtbar", isOn: Binding(get: { modell.unsichtbar }, set: { modell.setUnsichtbar($0) }))
                        .disabled(modell.unsichtbarFest)
                } footer: {
                    Text(modell.unsichtbarFest ? "Vom Administrator festgelegt."
                                               : "Andere sehen „Status unbekannt“. Anrufen geht weiter.")
                }
                Section {
                    Button("Kalender auf der Benutzerseite einrichten") {
                        if let u = benutzerseite() { UIApplication.shared.open(u) }
                    }
                } footer: {
                    Text("Im Termin zeigt anderen nur „bis HH:MM“, keine Einzelheiten. Nur im Heimnetz oder über VPN erreichbar.")
                }
            }
            .navigationTitle(Text(verbatim: modell.titel))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Fertig") { dismiss() } } }
        }
        .onAppear { modell.laden() }
    }

    /// `<telrise>/me`, Basis-Adresse wie in `ClientAPI` (ohne Schema: https)
    private func benutzerseite() -> URL? {
        var base = PhoneSettings.shared.telriseURL.trimmingCharacters(in: .whitespaces)
        guard !base.isEmpty else { return nil }
        if !base.lowercased().hasPrefix("http") { base = "https://" + base }
        while base.hasSuffix("/") { base.removeLast() }
        return URL(string: base + "/me")
    }
}
