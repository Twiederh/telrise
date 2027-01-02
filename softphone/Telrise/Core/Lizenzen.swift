import SwiftUI

/// Open-Source-Lizenzen der App. Die Texte erzeugt tools/lizenzen.py (lizenzen.json), sie bleiben im Wortlaut englisch.
struct Lizenz: Decodable, Identifiable {
    let name, version, lizenz, url, text: String
    let angepasst: Bool
    var id: String { name }

    static let alle: [Lizenz] = {
        guard let u = Bundle.main.url(forResource: "lizenzen", withExtension: "json"), let d = try? Data(contentsOf: u) else { return [] }
        return (try? JSONDecoder().decode([Lizenz].self, from: d)) ?? []
    }()
}

/// Liste der Bestandteile, gehört in einen NavigationStack
struct LizenzenView: View {
    var body: some View {
        List {
            Section {
                ForEach(Lizenz.alle) { l in
                    NavigationLink { LizenzText(lizenz: l) } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: l.version.isEmpty ? l.name : "\(l.name) \(l.version)")
                            Text(verbatim: l.lizenz).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            } header: {
                Text("Telrise Softphone enthält Software anderer Urheber. Hier stehen ihre Lizenzen im Wortlaut.")
                    .textCase(nil).padding(.bottom, 4)
            }
        }
        .navigationTitle("Open-Source-Lizenzen")
    }
}

private struct LizenzText: View {
    let lizenz: Lizenz

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text(verbatim: lizenz.lizenz).font(.headline)
                if let u = URL(string: lizenz.url) { Link(lizenz.url, destination: u).font(.callout) }
                if lizenz.angepasst { Text("Für Telrise angepasst").font(.callout).foregroundStyle(.secondary) }
                Text(verbatim: lizenz.text).font(.caption).textSelection(.enabled)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding()
        }
        .navigationTitle(Text(verbatim: lizenz.name))
    }
}
