import AppKit

final class Dienst: NSObject, StandardAppDienst, NSXPCListenerDelegate {
    func listener(_ listener: NSXPCListener, shouldAcceptNewConnection c: NSXPCConnection) -> Bool {
        c.exportedInterface = NSXPCInterface(with: StandardAppDienst.self)
        c.exportedObject = self
        c.resume()
        return true
    }

    func setzen(app: String, schemata: [String], antwort: @escaping (String?) -> Void) {
        let ziel = URL(fileURLWithPath: app).standardizedFileURL
        Task {
            var gesetzt = false
            do {
                for s in schemata where standardSchemata.contains(s) {
                    guard let probe = URL(string: s + ":0"),
                          NSWorkspace.shared.urlsForApplications(toOpen: probe).contains(where: { $0.standardizedFileURL.path == ziel.path })
                    else { continue }       // z. B. sips: nicht jede App kennt es
                    try await NSWorkspace.shared.setDefaultApplication(at: ziel, toOpenURLsWithScheme: s)
                    gesetzt = true
                }
                antwort(gesetzt ? nil : standardNichtMoeglich)
            } catch { antwort(error.localizedDescription) }
        }
    }
}

let dienst = Dienst()
let lauscher = NSXPCListener.service()
lauscher.delegate = dienst
lauscher.resume()
