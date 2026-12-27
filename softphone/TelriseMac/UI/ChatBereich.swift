import SwiftUI

/// Reiter „Nachrichten“ im Menüfenster: Unterhaltungen, Verlauf, Eingabe, „Neue Nachricht“.
struct ChatBereich: View {
    @ObservedObject private var chat = ChatModell.shared
    @State private var neu = false
    @State private var papierkorb = false
    @State private var gruppeNeu = false

    /// Aus Kollegenliste oder Anrufliste direkt in die Unterhaltung springen
    @MainActor static func oeffnen(_ nummer: String) {
        UserDefaults.standard.set("chat", forKey: "menuPanelList")
        ChatModell.shared.oeffnen(nummer)
    }

    var body: some View {
        VStack(spacing: 6) {
            if let nr = chat.offen {
                UnterhaltungAnsicht(nummer: nr).id(nr)       // angefangener Text bleibt nie für jemand anderen stehen
            } else if neu {
                ZielAuswahl(zurueck: { neu = false }, gruppe: { neu = false; gruppeNeu = true })
            } else if gruppeNeu {
                GruppeAnsicht(gruppe: nil) { id in gruppeNeu = false; if let id { chat.offen = id } }
            } else if papierkorb {
                PapierkorbAnsicht(zurueck: { papierkorb = false })
            } else {
                HStack {
                    if !chat.papierkorb.isEmpty {
                        Button { papierkorb = true } label: { Label("Papierkorb (\(chat.papierkorb.count))", systemImage: "trash") }
                            .buttonStyle(.borderless).font(.caption)
                    }
                    Spacer()
                    Button("Neue Nachricht") { neu = true }.buttonStyle(.borderless).font(.caption)
                }
                .padding(.horizontal, 14)
                if let f = chat.fehler { Text(f).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 14) }
                if chat.unterhaltungen.isEmpty {
                    Text("Keine Nachrichten").font(.callout).foregroundStyle(.secondary).frame(height: 60)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(chat.unterhaltungen) { u in
                                UnterhaltungZeile(u: u)
                                    .contextMenu {
                                        if chat.kannLoeschen, u.letzte != nil {
                                            Button("In den Papierkorb", systemImage: "trash", role: .destructive) {
                                                chat.loeschen(u.nummer, .papierkorb)
                                            }
                                        }
                                    }
                            }
                        }
                    }
                    .frame(height: 220)
                }
            }
        }
        .padding(.bottom, 8)
        .onAppear {
            Task { await chat.aktualisieren(); await chat.zieleLaden() }
        }
    }
}

private struct UnterhaltungZeile: View {
    let u: Unterhaltung
    @State private var hover = false

    var body: some View {
        Button { ChatModell.shared.offen = u.nummer } label: {
            HStack(spacing: 8) {
                ChatSymbol(nummer: u.nummer)
                VStack(alignment: .leading, spacing: 1) {
                    Text(u.anzeigename).lineLimit(1).fontWeight(u.ungelesen > 0 ? .semibold : .regular)
                    Text(ChatModell.shared.vorschau(u)).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 4)
                if let l = u.letzte { Text(zeit(l.datum)).font(.caption).foregroundStyle(.secondary) }
                if u.ungelesen > 0 {
                    Text("\(u.ungelesen)").font(.caption2.bold()).foregroundStyle(.white)
                        .padding(.horizontal, 6).padding(.vertical, 1).background(Capsule().fill(Color.blue))
                }
            }
            .padding(.horizontal, 14)
            .frame(height: 40)
            .background(hover ? Color.primary.opacity(0.06) : .clear)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
    }

    private func zeit(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return d.formatted(date: .omitted, time: .shortened) }
        if Calendar.current.isDateInYesterday(d) { return L("gestern") }
        return d.formatted(.dateTime.day().month(.twoDigits))
    }
}

private struct PapierkorbAnsicht: View {
    @ObservedObject private var chat = ChatModell.shared
    let zurueck: () -> Void
    /// Zweiter Klick bestätigt das endgültige Löschen
    @State private var sicher: String?

    var body: some View {
        VStack(spacing: 4) {
            HStack {
                Button { zurueck() } label: { Label("Zurück", systemImage: "chevron.left") }
                    .buttonStyle(.borderless).font(.caption)
                Spacer()
                Text("Papierkorb · wird nach 30 Tagen geleert").font(.caption).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 14)
            if let f = chat.fehler { Text(f).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 14) }
            if chat.papierkorb.isEmpty {
                Text("Papierkorb ist leer").font(.callout).foregroundStyle(.secondary).frame(height: 60)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(chat.papierkorb) { u in
                            HStack(spacing: 8) {
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(u.anzeigename).lineLimit(1)
                                    Text(ChatModell.shared.vorschau(u)).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                                }
                                Spacer(minLength: 4)
                                Button("Wiederherstellen") { chat.loeschen(u.nummer, .zurueck) }
                                    .buttonStyle(.borderless).font(.caption)
                                Button(sicher == u.nummer ? "Wirklich löschen?" : "Löschen") {
                                    if sicher == u.nummer { chat.loeschen(u.nummer, .endgueltig); sicher = nil } else { sicher = u.nummer }
                                }
                                .buttonStyle(.borderless).font(.caption).foregroundStyle(.red)
                                .help("Endgültig löschen")
                            }
                            .padding(.horizontal, 14).frame(height: 40)
                        }
                    }
                }
                .frame(height: 190)
            }
        }
    }
}

private struct ZielAuswahl: View {
    @ObservedObject private var chat = ChatModell.shared
    let zurueck: () -> Void
    let gruppe: () -> Void

    var body: some View {
        VStack(spacing: 4) {
            HStack {
                Button { zurueck() } label: { Label("Zurück", systemImage: "chevron.left") }
                    .buttonStyle(.borderless).font(.caption)
                if chat.gruppen != nil, !chat.ziele.isEmpty {
                    Button { gruppe() } label: { Label("Neue Gruppe", systemImage: "person.2") }
                        .buttonStyle(.borderless).font(.caption)
                }
                Spacer()
                Text("Neue Nachricht an …").font(.caption).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 14)
            AdressEingabe { zurueck(); chat.offen = $0 }
            if chat.ziele.isEmpty {
                Text(chat.zieleFehler ?? L("Keine Anschlüsse mit App")).font(.callout).foregroundStyle(.secondary).frame(height: 60)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(chat.gruppen ?? []) { g in
                            Button { zurueck(); chat.offen = g.id } label: {
                                HStack(spacing: 8) {
                                    ChatSymbol(nummer: g.id)
                                    Text(verbatim: g.name).lineLimit(1)
                                    Spacer()
                                    Text(chat.anzeige(von: g.id)).font(.caption).foregroundStyle(.secondary)
                                }
                                .padding(.horizontal, 14).frame(height: 32).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                        ForEach(chat.ziele) { z in
                            Button { zurueck(); chat.offen = z.nummer } label: {
                                HStack(spacing: 8) {
                                    ChatSymbol(nummer: z.nummer)
                                    Text(z.anzeigename).lineLimit(1)
                                    Spacer()
                                    Text(z.anzeige).font(.caption).foregroundStyle(.secondary)
                                }
                                .padding(.horizontal, 14).frame(height: 32).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                .frame(height: 190)
            }
        }
    }
}

/// Nachricht an eine Adresse draußen (`name@domain`); nur sichtbar, wenn telrise das anbietet
private struct AdressEingabe: View {
    @ObservedObject private var chat = ChatModell.shared
    @State private var adresse = ""
    let gewaehlt: (String) -> Void

    var body: some View {
        if let eigene = chat.eigeneAdresse {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    TextField("name@domain", text: $adresse).textFieldStyle(.roundedBorder).onSubmit(weiter)
                    Button("Weiter", action: weiter).disabled(!ChatModell.gueltigeAdresse(adresse))
                }
                .disabled(eigene.isEmpty)
                Text(eigene.isEmpty ? "Für diese Nummer ist keine Adresse eingetragen." : "Absender: \(eigene)")
                    .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            }
            .padding(.horizontal, 14)
        }
    }

    private func weiter() {
        guard ChatModell.gueltigeAdresse(adresse) else { return }
        gewaehlt(ChatModell.normal(adresse))
    }
}

private struct UnterhaltungAnsicht: View {
    let nummer: String
    @ObservedObject private var chat = ChatModell.shared
    @State private var text = ""
    @State private var bearbeiten = false
    @FocusState private var fokus: Bool

    private var verlauf: [ChatNachricht] { chat.nachrichten(mit: nummer) }
    private var laenge: Int { ChatModell.laenge(text) }
    private var kannSenden: Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && laenge <= ChatModell.maxZeichen && !chat.sendet
    }

    @ViewBuilder var body: some View {
        if bearbeiten, let g = chat.gruppe(nummer) {
            GruppeAnsicht(gruppe: g) { id in
                bearbeiten = false
                if id == nil, chat.gruppe(nummer) == nil { chat.offen = nil }
            }
        } else if bearbeiten, chat.kannErweitern(nummer) {
            GruppeAnsicht(gruppe: nil, mit: nummer) { id in
                bearbeiten = false
                if let id { chat.offen = id }
            }
        } else { verlaufAnsicht }
    }

    private var verlaufAnsicht: some View {
        VStack(spacing: 6) {
            HStack {
                Button { chat.offen = nil } label: { Label("Zurück", systemImage: "chevron.left") }
                    .buttonStyle(.borderless).font(.caption)
                Spacer()
                let n = chat.name(von: nummer)
                let r = chat.anzeige(von: nummer)
                Text(n.isEmpty ? r : "\(n) · \(r)").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if chat.gruppe(nummer) != nil {
                    Button { bearbeiten = true } label: { Image(systemName: "person.2") }
                        .buttonStyle(.borderless).font(.caption).help("Gruppe bearbeiten").accessibilityLabel("Gruppe bearbeiten")
                } else if chat.kannErweitern(nummer) {
                    Button { bearbeiten = true } label: { Image(systemName: "person.badge.plus") }
                        .buttonStyle(.borderless).font(.caption).help("Neue Gruppe").accessibilityLabel("Neue Gruppe")
                }
            }
            .padding(.horizontal, 14)
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 4) {
                        ForEach(verlauf) { m in Blase(m: m, eigene: m.von != nummer).id(m.id) }
                    }
                    .padding(.horizontal, 10)
                }
                .frame(height: 150)
                .onAppear { if let l = verlauf.last { proxy.scrollTo(l.id, anchor: .bottom) } }
                .onChange(of: verlauf.last?.id) { _, id in if let id { proxy.scrollTo(id, anchor: .bottom) } }
            }
            if let f = chat.fehler { Text(f).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 14) }
            if let f = chat.sendeFehler { Text(f).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 14) }
            HStack(spacing: 6) {
                TextField("Nachricht", text: $text)
                    .textFieldStyle(.roundedBorder)
                    .focused($fokus)
                    .onSubmit(senden)
                    .onChange(of: text) { chat.sendeFehlerLoeschen() }
                Button("Senden", action: senden).disabled(!kannSenden)
            }
            .padding(.horizontal, 14)
            if laenge >= 1800 {
                Text("\(laenge)/\(ChatModell.maxZeichen)").font(.caption2)
                    .foregroundStyle(laenge > ChatModell.maxZeichen ? .red : .secondary)
            }
        }
        .onAppear {
            chat.offen = nummer
            if chat.aktiv { chat.gelesen(mit: nummer) }
            fokus = true
        }
        .onDisappear { if !bearbeiten, chat.offen == nummer { chat.offen = nil } }
        // Neue Nachrichten der offenen Unterhaltung sofort als gelesen melden
        .onChange(of: verlauf.filter { $0.von == nummer && $0.gelesen == nil }.count) { _, n in
            if n > 0, chat.aktiv { chat.gelesen(mit: nummer) }
        }
    }

    private func senden() {
        guard kannSenden else { return }
        let t = text
        Task { @MainActor in
            if await chat.senden(an: nummer, text: t) { text = "" }
        }
    }
}

/// Gruppe anlegen (`gruppe` nil) oder ändern: Name, Mitglieder, verlassen. `fertig` bekommt die Kennung der gespeicherten
/// Gruppe, nil bei Zurück und nach dem Verlassen.
private struct GruppeAnsicht: View {
    @ObservedObject private var chat = ChatModell.shared
    let gruppe: ChatGruppe?
    let fertig: (String?) -> Void
    @State private var name: String
    @State private var dabei: Set<String>
    /// Zweiter Klick bestätigt das Verlassen
    @State private var sicher = false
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
        VStack(spacing: 6) {
            HStack {
                Button { fertig(nil) } label: { Label("Zurück", systemImage: "chevron.left") }
                    .buttonStyle(.borderless).font(.caption)
                Spacer()
                if let g = gruppe {
                    Button(sicher ? "Wirklich verlassen?" : "Gruppe verlassen") {
                        guard sicher else { sicher = true; return }
                        Task { @MainActor in if await chat.gruppeVerlassen(g.id) { fertig(nil) } }
                    }
                    .buttonStyle(.borderless).font(.caption).foregroundStyle(.red)
                }
            }
            .padding(.horizontal, 14)
            HStack(spacing: 6) {
                TextField("Name der Gruppe", text: $name).textFieldStyle(.roundedBorder)
                Button("Speichern") {
                    laeuft = true
                    Task { @MainActor in
                        if let id = await chat.gruppeSpeichern(id: gruppe?.id, name: name, mitglieder: mitglieder) { fertig(id) }
                        laeuft = false
                    }
                }
                .disabled(laeuft || mitglieder.isEmpty || name.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            .padding(.horizontal, 14)
            if let f = chat.gruppenFehler { Text(f).font(.caption).foregroundStyle(.red).lineLimit(2).padding(.horizontal, 14) }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 4) {
                    ForEach(wahl, id: \.nummer) { z in
                        Toggle(z.name, isOn: Binding(get: { dabei.contains(z.nummer) },
                                                     set: { if $0 { dabei.insert(z.nummer) } else { dabei.remove(z.nummer) } }))
                            .toggleStyle(.checkbox).lineLimit(1)
                    }
                }
                .padding(.horizontal, 14)
            }
            .frame(height: 180)
        }
        .onAppear { chat.gruppenFehler = nil }
    }
}

private struct Blase: View {
    let m: ChatNachricht
    let eigene: Bool

    var body: some View {
        HStack {
            if eigene { Spacer(minLength: 40) }
            VStack(alignment: eigene ? .trailing : .leading, spacing: 1) {
                if let a = m.autor { Text(ChatModell.shared.titel(von: a)).font(.caption2).foregroundStyle(.secondary) }
                Text(m.text).textSelection(.enabled)
                    .padding(.horizontal, 8).padding(.vertical, 5)
                    .background(RoundedRectangle(cornerRadius: 10).fill(eigene ? Color.blue.opacity(0.25) : Color.primary.opacity(0.1)))
                HStack(spacing: 3) {
                    Text(m.datum.formatted(date: .omitted, time: .shortened))
                    if eigene { status }
                }
                .font(.caption2).foregroundStyle(.secondary)
                if eigene, let f = m.fehler { Text(f).font(.caption2).foregroundStyle(.red).lineLimit(3) }
            }
            if !eigene { Spacer(minLength: 40) }
        }
    }

    @ViewBuilder private var status: some View {
        switch m.status {
        case .fehler: Text("Nicht zugestellt").foregroundStyle(.red)
        case .gesendet: Text("✓").help("Gesendet")
        case .zugestellt: Text("✓✓").help("Zugestellt")
        case .gelesen: Text("✓✓").foregroundStyle(.blue).help("Gelesen")
        }
    }
}
