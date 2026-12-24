import SwiftUI
import UniformTypeIdentifiers

@MainActor final class Modell: ObservableObject {
    @Published var seiten: [Seite] = []
    @Published var auswahl: UUID?
    @Published var laeuft = false
    @Published var sendet = false
    @Published var ablegenZeigen = false
    @Published var meldung = ""
    @Published var fehler: String?
    @Published var name = Modell.vorschlag()
    @Published var gesichert = true

    @AppStorage("farbe") var farbe = ScanAuftrag.Farbe.farbe
    @AppStorage("dpi") var dpi = 300
    @AppStorage("beidseitig") var beidseitig = true
    @AppStorage("format") var format = Format.a4
    @AppStorage("gerade") var gerade = true
    @AppStorage("text") var text = true
    @AppStorage("leereWeg") var leereWeg = true
    @AppStorage("doppel") var doppel = true

    private var aufgabe: Task<Void, Never>?

    static func vorschlag() -> String {
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH-mm"
        return "Scan " + f.string(from: Date())
    }

    func scannen(_ suche: Suche) {
        guard !laeuft, !suche.adresse.isEmpty else { return }
        laeuft = true; suche.pause = true; meldung = T("Scanner wird vorbereitet …", "Preparing scanner …")
        var s = ScanAuftrag()
        let g = suche.geraet, glas = g.glas
        if !g.aufloesungen.contains(dpi) { dpi = g.aufloesungen.min { abs($0 - dpi) < abs($1 - dpi) }! }
        s.farbe = farbe; s.dpi = dpi; s.beidseitig = beidseitig && g.beidseitig; s.doppeleinzug = doppel && g.doppeleinzug; s.breite = format.zoll.width
        s.laenge = Int(min(14.1, format.zoll.height + 0.01) * 1200)
        let a = Aufbereitung(format: format, dpi: dpi, sw: farbe == .sw, gerade: gerade, texterkennung: text, leereWeg: leereWeg && !glas)
        let scanner = suche.geraet.quelle(suche.adresse)
        if seiten.isEmpty { name = Self.vorschlag() }
        aufgabe = Task {
            // Einlesen und Aufbereiten laufen nebeneinander, die Reihenfolge bleibt
            let (strom, zufuhr) = AsyncStream<Rohseite>.makeStream()
            let bearbeiten = Task { () -> (Int, Int) in
                var da = 0, leer = 0
                for await r in strom {
                    let fertig = await Task.detached(priority: .userInitiated) { Bild.aufbereiten(r.jpeg, a) }.value
                    if let f = fertig { self.seiten.append(f); self.auswahl = f.id; self.gesichert = false; da += 1 } else { leer += 1 }
                }
                return (da, leer)
            }
            var problem: Error?
            var zahl = 0
            do {
                try await scanner.scannen(s) { r in
                    zufuhr.yield(r)
                    await MainActor.run { zahl += 1; self.meldung = T("Seite \(zahl) gelesen …", "Page \(zahl) read …") }
                }
            } catch { problem = error; NSLog("Scan: %@", error.localizedDescription) }
            zufuhr.finish()
            if problem == nil { self.meldung = T("Seiten werden aufbereitet …", "Processing pages …") }
            let (da, leer) = await bearbeiten.value
            self.meldung = (da == 1 ? T("1 Seite übernommen", "1 page added") : T("\(da) Seiten übernommen", "\(da) pages added")) + (leer > 0 ? T(", \(leer) leere entfernt", ", \(leer) blank removed") : "")
            if let p = problem {
                if (p as? ScanFehler) == .abgebrochen { self.meldung = T("Abgebrochen.", "Cancelled.") }
                else { self.fehler = p.localizedDescription }
            }
            self.laeuft = false; suche.pause = false
        }
    }

    func abbrechen() { aufgabe?.cancel(); meldung = T("Wird abgebrochen …", "Cancelling …") }

    func loeschen(_ id: UUID?) {
        guard let i = seiten.firstIndex(where: { $0.id == id }) else { return }
        seiten.remove(at: i)
        auswahl = seiten.isEmpty ? nil : seiten[min(i, seiten.count - 1)].id
        if seiten.isEmpty { gesichert = true }
    }

    func drehen(_ id: UUID?, _ um: Int) {
        guard let i = seiten.firstIndex(where: { $0.id == id }) else { return }
        seiten[i].drehung = (seiten[i].drehung + um + 4) % 4
        gesichert = false
    }

    func sichernPDF() {
        let p = NSSavePanel()
        p.allowedContentTypes = [.pdf]; p.nameFieldStringValue = name + ".pdf"
        guard p.runModal() == .OK, let url = p.url else { return }
        let s = seiten, t = url.deletingPathExtension().lastPathComponent
        meldung = T("PDF wird erstellt …", "Creating PDF …")
        Task {
            let ok = await Task.detached { () -> Bool in
                guard let d = Bild.pdf(s, titel: t) else { return false }
                return (try? d.write(to: url, options: .atomic)) != nil
            }.value
            if ok { gesichert = true; name = t; meldung = T("Gesichert: ", "Saved: ") + url.lastPathComponent }
            else { meldung = ""; fehler = T("Das PDF konnte nicht gesichert werden.", "The PDF could not be saved.") }
        }
    }

    func sichernBilder() {
        let p = NSOpenPanel()
        p.canChooseDirectories = true; p.canChooseFiles = false; p.canCreateDirectories = true
        p.prompt = T("Hier sichern", "Save here")
        guard p.runModal() == .OK, let ordner = p.url else { return }
        let s = seiten, n = name
        Task {
            let zahl = await Task.detached { () -> Int in
                var z = 0
                for (i, x) in s.enumerated() {
                    let b = x.drehung == 0 ? x.bild : (Bild.gedreht(x.bild, grad: Double(x.drehung) * 90) ?? x.bild)
                    // Vorhandene Dateien nie überschreiben
                    let url = ordner.appendingPathComponent(String(format: "%@ %03d.jpg", n, i + 1))
                    if let d = Bild.jpeg(b, 0.85, dpi: x.dpi), (try? d.write(to: url, options: .withoutOverwriting)) != nil { z += 1 }
                }
                return z
            }.value
            meldung = T("\(zahl) Bilder gesichert", "\(zahl) images saved")
            if zahl == s.count { gesichert = true } else { fehler = T("\(s.count - zahl) Bilder wurden nicht gesichert (Datei vorhanden oder Ordner nicht beschreibbar).", "\(s.count - zahl) images were not saved (file exists or folder not writable).") }
        }
    }

    /// Das übliche Teilen-Menü von macOS mit dem fertigen PDF.
    func teilen() {
        guard !sendet, !laeuft, !seiten.isEmpty else { return }
        sendet = true; meldung = T("PDF wird erstellt …", "Creating PDF …")
        let s = seiten, t = name
        Task {
            do {
                guard let d = await Task.detached(operation: { Bild.pdf(s, titel: t) }).value else { throw Uebergabe.Problem(T("Das PDF konnte nicht erstellt werden.", "The PDF could not be created.")) }
                let u = try Ablage.schreiben(d, titel: t, ordner: FileManager.default.temporaryDirectory.appendingPathComponent("DR-Scan-" + UUID().uuidString))
                try Uebergabe.teilen(u)
            } catch { fehler = error.localizedDescription }
            meldung = ""; sendet = false
        }
    }

    struct Ziel {
        var titel = ""
        var ordner: String?                 // Vorlage mit {Jahr}, nil = nicht lokal
        var paperless: String?              // Adresse, nil = nicht hochladen
        var korrespondent: Int?, typ: Int?, tags: Set<Int> = []
        var zusatz: [Zusatz] = []
        var fax: FaxZiel?
    }

    func ablegen(_ z: Ziel) {
        guard !sendet else { return }
        sendet = true; meldung = T("PDF wird erstellt …", "Creating PDF …")
        let s = seiten, kennungen = s.map(\.id)
        Task {
            var erledigt: [String] = [], uebergeben: [String] = [], probleme: [String] = [], datei: URL?
            if let d = await Task.detached(operation: { Bild.pdf(s, titel: z.titel) }).value {
                if let o = z.ordner {
                    do { let u = try Ablage.schreiben(d, titel: z.titel, ordner: Ablage.ordner(o)); datei = u; erledigt.append(T("Lokal: ", "Local: ") + (u.path as NSString).abbreviatingWithTildeInPath) }
                    catch { probleme.append(T("Lokale Ablage: ", "Local folder: ") + error.localizedDescription) }
                }
                for x in z.zusatz where x.art == .ordner {
                    do { let u = try Ablage.schreiben(d, titel: z.titel, ordner: Ablage.ordner(x.ordner)); datei = datei ?? u; erledigt.append(x.anzeige + ": " + (u.path as NSString).abbreviatingWithTildeInPath) }
                    catch { probleme.append(x.anzeige + ": " + error.localizedDescription) }
                }
                // Ohne Ordner genügt eine vorübergehende Datei für die Übergabe
                func fuerUebergabe() throws -> URL {
                    if let u = datei { return u }
                    let u = try Ablage.schreiben(d, titel: z.titel, ordner: FileManager.default.temporaryDirectory.appendingPathComponent("DR-Scan-" + UUID().uuidString))
                    datei = u; return u
                }
                // Vor Paperless, damit niemand auf das Hochladen warten muss; das Teilen-Menü als letztes
                for x in z.zusatz.filter({ $0.art != .ordner }).sorted(by: { !($0.art == .senden && $0.programm.isEmpty) && $1.art == .senden && $1.programm.isEmpty }) {
                    do {
                        let u = try fuerUebergabe()
                        if x.art == .mail { try Uebergabe.mail(u, x, titel: z.titel) }
                        else if x.art == .web { try WebFenster.zeigen(u, x) }
                        else if !x.programm.isEmpty { try await Uebergabe.programm(u, x.programm) }
                        else { try Uebergabe.teilen(u) }
                        uebergeben.append(T("Übergeben: ", "Handed over: ") + x.anzeige)
                    } catch { probleme.append(x.anzeige + ": " + error.localizedDescription) }
                }
                if let f = z.fax, let an = Fax.ziel(f.an) {
                    do {
                        meldung = T("Fax wird übergeben …", "Handing over the fax …")
                        let dienst = try Fax(adresse: f.adresse, schluessel: Schluesselbund.lesen("telrise"))
                        // Schwarzweiß wird schärfer und schneller übertragen als ein Farbbild, das erst die Anlage rastert
                        guard let p = await Task.detached(operation: { Bild.pdf(s.map { x in var y = x; if !x.sw, let b = Bild.schwarzweiss(x.bild) { y.bild = b; y.sw = true }; return y }, titel: z.titel) }).value else { throw Uebergabe.Problem(T("Das PDF konnte nicht erstellt werden.", "The PDF could not be created.")) }
                        let auftrag = try await dienst.senden(p, an: an, von: f.von, kopf: f.kopf, datei: z.titel + ".pdf")
                        uebergeben.append(T("Fax an \(an) wird gesendet …", "Sending fax to \(an) …"))
                        verfolgen(dienst, auftrag)
                    } catch { probleme.append("Fax: " + error.localizedDescription) }
                }
                if let a = z.paperless {
                    do {
                        meldung = T("Wird an Paperless geschickt …", "Sending to Paperless …")
                        let p = try Paperless(adresse: a, token: Schluesselbund.lesen())
                        let auftrag = try await p.hochladen(d, titel: z.titel, korrespondent: z.korrespondent, typ: z.typ, tags: z.tags)
                        meldung = T("Paperless verarbeitet das Dokument …", "Paperless is processing the document …")
                        switch try await p.warten(auftrag) {
                        case .fertig: erledigt.append(T("In Paperless abgelegt", "Stored in Paperless"))
                        case .laeuftNoch: erledigt.append(T("Hochgeladen, Paperless verarbeitet es noch", "Uploaded, Paperless is still processing it"))
                        case .gescheitert(let g): probleme.append("Paperless: " + g)
                        }
                    } catch { probleme.append("Paperless: " + error.localizedDescription) }
                }
            } else { probleme.append(T("Das PDF konnte nicht erstellt werden.", "The PDF could not be created.")) }
            if !erledigt.isEmpty && probleme.isEmpty && seiten.map(\.id) == kennungen { gesichert = true }
            meldung = (erledigt + uebergeben).joined(separator: " · ")
            if !probleme.isEmpty { fehler = probleme.joined(separator: "\n") }
            sendet = false
        }
    }

    /// Das Ergebnis kommt erst nach Minuten; solange lässt sich normal weiterarbeiten.
    private func verfolgen(_ dienst: Fax, _ a: Fax.Auftrag) {
        Task {
            let j = await dienst.warten(a.id)
            if j?.status == "sent" { meldung = T("Fax an \(a.to) gesendet (\(a.pages) \(a.pages == 1 ? "Seite" : "Seiten"))", "Fax to \(a.to) sent (\(a.pages) \(a.pages == 1 ? "page" : "pages"))") }
            else { fehler = T("Fax an \(a.to): ", "Fax to \(a.to): ") + (j.map { T("nicht gesendet, ", "not sent, ") + $0.error } ?? T("noch kein Ergebnis, bitte in Telrise nachsehen.", "no result yet, please check in Telrise.")) }
        }
    }

    func leeren() { seiten = []; auswahl = nil; gesichert = true; meldung = ""; name = Self.vorschlag() }
}
