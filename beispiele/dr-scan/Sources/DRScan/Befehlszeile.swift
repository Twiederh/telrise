import Foundation

/// Zum Prüfen ohne Oberfläche:
///   DRScan --suche | --info <IP> | --scan <IP> <ziel.pdf> [farbe|grau|sw] [dpi] [einseitig] | --datei <bild.jpg> <ziel.pdf> <dpi> [sw]
enum Befehlszeile {
    static func lauf(_ a: [String]) async {
        do {
            switch a[0] {
            case "--suche":
                let s = await Suche()
                await s.start()
                for _ in 0..<20 {
                    try await Task.sleep(for: .seconds(1))
                    if case .bereit(let p) = await s.zustand { print("gefunden:", await s.modell, await s.adresse, "Papier:", p); return }
                }
                print("nicht gefunden")
            case "--plugin" where a.count > 1:   // --plugin <Ordner.drscanner> [Adresse] [ziel.pdf]: Plugin prüfen, ohne es zu importieren
                let p = try Plugin.lesen(URL(fileURLWithPath: a[1])), g = p.geraet
                print("Plugin:", p.id, p.name, p.version, "Glas:", g.glas, "beidseitig:", g.beidseitig, g.aufloesungen, "Unterschrift:", p.programm.map { Plugin.unterschrift($0) ?? "keine" } ?? "ohne Programm")
                var ort = a.count > 2 ? a[2] : ""
                if ort.isEmpty, g.suchtSelbst, let u = p.programm { ort = await PluginScanner(programm: u, adresse: "").finden() ?? "" }
                else if ort.isEmpty { ort = await Suche.finden(g) ?? "" }
                print("Adresse:", ort); guard !ort.isEmpty else { return }
                let q = g.quelle(ort)
                print(try await q.modell(frist: 5, versuche: 1), "| Papier:", try await q.papierLiegt(versuche: 1))
                guard a.count > 3 else { return }
                var s = ScanAuftrag(); s.beidseitig = g.beidseitig; s.doppeleinzug = g.doppeleinzug
                if a.contains("grau") { s.farbe = .grau }
                var fertig: [Seite] = []
                let auftrag = Task { [s] in try await q.scannen(s) { r in print("Seite", r.jpeg.count, "Byte", r.rueckseite ? "Rückseite" : "Vorderseite"); if let b = Bild.aufbereiten(r.jpeg, Aufbereitung(dpi: s.dpi, texterkennung: false, leereWeg: false)) { await MainActor.run { fertig.append(b) } } } }
                if a.contains("abbruch") { try await Task.sleep(for: .seconds(1)); auftrag.cancel() }
                try await auftrag.value
                try Bild.pdf(fertig, titel: "Scan")!.write(to: URL(fileURLWithPath: a[3])); print("Seiten:", fertig.count)
            case "--epson" where a.count > 1:   // --epson <IP> [ziel.pdf] [farbe|grau|sw] [dpi]
                let q = EsclScanner(adresse: a[1])
                print(try await q.modell(frist: 5, versuche: 1), "| bereit:", try await q.papierLiegt(versuche: 1))
                guard a.count > 2 else { return }
                var s = ScanAuftrag()
                for x in a.dropFirst(3) { if let f = ScanAuftrag.Farbe(rawValue: x) { s.farbe = f }; if let n = Int(x) { s.dpi = n } }
                let t = Date(), auf = Aufbereitung(dpi: s.dpi, sw: s.farbe == .sw, leereWeg: false)
                var fertig: [Seite] = []
                try await q.scannen(s) { r in print(String(format: "%.1f s", -t.timeIntervalSinceNow), r.jpeg.count, "Byte"); if let b = Bild.aufbereiten(r.jpeg, auf) { fertig.append(b) } }
                for b in fertig { print("\(b.bild.width)x\(b.bild.height)", "Zeilen:", b.zeilen.count, "Zustand danach frei:", (try? await q.papierLiegt(versuche: 1)) ?? false) }
                try Bild.pdf(fertig, titel: "Scan")!.write(to: URL(fileURLWithPath: a[2]))
            case "--info" where a.count > 1:
                let s = Scanner(adresse: a[1])
                print(try await s.modell(), "| Papier:", try await s.papierLiegt())
            case "--datei" where a.count > 3:
                let d = try Data(contentsOf: URL(fileURLWithPath: a[1])), t = Date()
                let seite = Bild.aufbereiten(d, Aufbereitung(dpi: Int(a[3])!, sw: a.contains("sw")))
                print(seite.map { "Zeilen: \($0.zeilen.count), \($0.bild.width)x\($0.bild.height)" } ?? "leer", String(format: "%.1f s", -t.timeIntervalSinceNow))
                if let s = seite { try Bild.pdf([s], titel: "Test")!.write(to: URL(fileURLWithPath: a[2])) }
            case "--scan" where a.count > 2:
                var s = ScanAuftrag()
                for x in a.dropFirst(3) {
                    if let f = ScanAuftrag.Farbe(rawValue: x) { s.farbe = f }
                    if let n = Int(x) { s.dpi = n }
                    if x == "einseitig" { s.beidseitig = false }
                }
                let t = Date(), auf = Aufbereitung(dpi: s.dpi, sw: s.farbe == .sw)
                var roh: [Rohseite] = []
                do { try await Scanner(adresse: a[1]).scannen(s) { r in
                    print(String(format: "%.1f s", -t.timeIntervalSinceNow), r.rueckseite ? "Rückseite" : "Vorderseite", r.jpeg.count, "Byte"); roh.append(r) }
                } catch { print("Fehler:", error.localizedDescription) }
                let fertig = roh.compactMap { Bild.aufbereiten($0.jpeg, auf) }
                print("Seiten:", roh.count, "davon behalten:", fertig.count, String(format: "%.1f s", -t.timeIntervalSinceNow))
                if !fertig.isEmpty { try Bild.pdf(fertig, titel: "Scan")!.write(to: URL(fileURLWithPath: a[2])) }
            case "--paperless" where a.count > 2:   // Token aus der Umgebung, nie als Argument
                let p = try Paperless(adresse: a[1], token: ProcessInfo.processInfo.environment["DRSCAN_TOKEN"] ?? "")
                print("Tags:", try await p.liste("tags").map(\.name))
                print("Neu:", try await p.anlegen("correspondents", "Praxis Ä"), try await p.anlegen("document_types", "Arztrechnung"))
                let n = try await p.hochladen(try Data(contentsOf: URL(fileURLWithPath: a[2])), titel: "Prüfung \"Ä\"", korrespondent: 3, typ: nil, tags: [7, 9])
                print("Auftrag", n, try await p.warten(n, sekunden: 10))
            case "--fax" where a.count > 1:   // Schlüssel aus der Umgebung; mit Zielnummer und PDF wird wirklich gefaxt
                let f = try Fax(adresse: a[1], schluessel: ProcessInfo.processInfo.environment["DRSCAN_FAX"] ?? ""), l = try await f.absender()
                print("Absender:", l.map(\.anzeige))
                if a.count > 3, let z = Fax.ziel(a[2]), let von = l.first {
                    let j = try await f.senden(try Data(contentsOf: URL(fileURLWithPath: a[3])), an: z, von: von.number, kopf: von.name, datei: "Prüfung \"Ä\".pdf")
                    print("Auftrag:", j.status, j.pages, "Seiten"); let e = await f.warten(j.id, takt: 1); print("Ergebnis:", e?.status ?? "keins", e?.error ?? "")
                }
            default: print("Aufruf: --suche | --info <IP> | --scan <IP> <ziel.pdf> [farbe|grau|sw] [dpi] [einseitig]")
            }
        } catch { print("Fehler:", error.localizedDescription) }
    }
}
