import SwiftUI

/// Anrufliste der App (eigene Gespräche über Telrise Softphone): antippen ruft zurück, Wischen löscht.
/// Auf dem iPhone gibt es zusätzlich „Zuletzt“ in der Telefon-App, auf iPad und Vision Pro nur diese Liste.
struct CallHistoryView: View {
    @ObservedObject private var history = CallHistory.shared
    @ObservedObject private var chat = ChatModell.shared
    let onCall: (String) -> Void
    @State private var confirmClear = false

    var body: some View {
        VStack(spacing: 0) {
            UmleitungFeld()
                .padding(.horizontal, 20).padding(.vertical, 8)
            if history.entries.isEmpty {
                Text("Keine Anrufe").foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List {
                    ForEach(history.entries) { e in
                        // Zeile und „Nachricht“ liegen nebeneinander, nie ein Knopf im Label des anderen
                        HStack(spacing: 8) {
                            Button { onCall(e.number) } label: { row(e).contentShape(Rectangle()) }
                                .buttonStyle(.borderless)
                            if chat.hatZiel(DialInput.digits(e.number)) {
                                Button { ChatNavigation.shared.oeffnen(DialInput.digits(e.number)) } label: {
                                    Image(systemName: "bubble.left")
                                }
                                .buttonStyle(.borderless).accessibilityLabel("Nachricht")
                            }
                        }
                            .swipeActions {
                                Button(role: .destructive) { history.remove(e) } label: { Label("Löschen", systemImage: "trash") }
                            }
                    }
                }
            }
        }
        .toolbar {
            if !history.entries.isEmpty {
                Button("Leeren") { confirmClear = true }
            }
        }
        .confirmationDialog("Anrufliste leeren?", isPresented: $confirmClear, titleVisibility: .visible) {
            Button("Leeren", role: .destructive) { history.clear() }
        }
    }

    private func row(_ e: CallHistory.Entry) -> some View {
        HStack(spacing: 12) {
            Image(systemName: e.symbol)
                .foregroundStyle(e.direction == .missed ? .red : .secondary)
                .frame(width: 22)
            VStack(alignment: .leading, spacing: 2) {
                Text(e.title).foregroundStyle(e.direction == .missed ? .red : .primary).lineLimit(1)
                Text(e.untertitel).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            Text(e.wann).font(.caption).foregroundStyle(.secondary)
            Image(systemName: "phone.fill").font(.caption).foregroundStyle(.green)
        }
        .contentShape(Rectangle())
    }
}

/// Texte einer Zeile, auch für CarPlay
extension CallHistory.Entry {
    var untertitel: String {
        var parts: [String] = []
        if !name.isEmpty { parts.append(number) }
        switch direction {
        case .missed: parts.append(L("verpasst"))
        case .incoming: parts.append(L("eingehend"))
        case .outgoing: parts.append(L("abgehend"))
        }
        if duration > 0 { parts.append(String(format: "%d:%02d", duration / 60, duration % 60)) }
        return parts.joined(separator: " · ")
    }

    var wann: String {
        if Calendar.current.isDateInToday(date) { return date.formatted(date: .omitted, time: .shortened) }
        if Calendar.current.isDateInYesterday(date) { return L("gestern") }
        return date.formatted(.dateTime.day().month(.twoDigits))
    }
}
