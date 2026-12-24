import AppKit
import CoreImage
import Vision

enum Format: String, CaseIterable, Identifiable {
    case a4, a5, letter, lang
    var id: Self { self }
    /// Breite und Höhe in Zoll
    var zoll: CGSize {
        switch self {
        case .a4: return CGSize(width: 8.27, height: 11.69)
        case .a5: return CGSize(width: 5.83, height: 8.27)
        case .letter: return CGSize(width: 8.5, height: 11)
        case .lang: return CGSize(width: 8.5, height: 14.1)
        }
    }
    var titel: String {
        switch self {
        case .a4: return "A4"
        case .a5: return "A5"
        case .letter: return "Letter"
        case .lang: return T("Lang (bis 35,8 cm)", "Long (up to 14.1 in)")
        }
    }
}

struct Zeile { let text: String; let ecken: [CGPoint] }   // unten links, unten rechts, oben links; 0…1

struct Aufbereitung {
    var format = Format.a4
    var dpi = 300
    var sw = false
    var gerade = true        // Lage und Schräglage aus der Schrift
    var texterkennung = true
    var leereWeg = true
}

struct Seite: Identifiable {
    let id = UUID()
    var bild: CGImage
    var dpi: Int
    var zeilen: [Zeile] = []
    var mini: NSImage
    var drehung = 0          // von Hand, in Vierteldrehungen im Uhrzeigersinn
    var sw = false
}

enum Bild {
    private static let ci = CIContext(options: [.cacheIntermediates: false])

    /// Liefert nil, wenn die Seite leer ist und leere Seiten wegfallen sollen.
    static func aufbereiten(_ jpeg: Data, _ a: Aufbereitung) -> Seite? {
        guard let q = CGImageSourceCreateWithData(jpeg as CFData, nil), var b = CGImageSourceCreateImageAtIndex(q, 0, nil) else { return nil }
        // Der Einzug führt mittig: auf Papierbreite zuschneiden
        let breite = min(b.width, Int(a.format.zoll.width * Double(a.dpi)))
        let hoehe = min(b.height, Int(a.format.zoll.height * Double(a.dpi)))
        b = b.cropping(to: CGRect(x: (b.width - breite) / 2, y: 0, width: breite, height: hoehe)) ?? b
        if a.leereWeg && anteilDunkel(b) < 0.0004 { return nil }
        var zeilen: [Zeile] = []
        if a.gerade || a.texterkennung {
            var (z, guete) = lesen(b)
            if a.gerade {
                // Kopf voran eingelegt steht die Seite auf dem Kopf: die besser lesbare Lage gewinnt
                if let g = gedreht(b, grad: 180) {
                    let (z2, guete2) = lesen(g)
                    if guete2 > guete { b = g; z = z2; guete = guete2 }
                }
                let w = schraege(z, b)
                if abs(w) > 0.15 && abs(w) < 10, let g = gedreht(b, grad: w) { b = g; if a.texterkennung { z = lesen(b).0 } }
            }
            zeilen = a.texterkennung ? z : []
        }
        if a.sw { b = schwarzweiss(b) ?? b }
        return Seite(bild: b, dpi: a.dpi, zeilen: zeilen, mini: verkleinert(b, 360), sw: a.sw)
    }

    static func grau(_ b: CGImage, _ breite: Int, _ hoehe: Int) -> [UInt8] {
        var p = [UInt8](repeating: 255, count: breite * hoehe)
        p.withUnsafeMutableBytes { z in
            guard let c = CGContext(data: z.baseAddress, width: breite, height: hoehe, bitsPerComponent: 8, bytesPerRow: breite, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return }
            c.interpolationQuality = .medium
            c.draw(b, in: CGRect(x: 0, y: 0, width: breite, height: hoehe))
        }
        return p
    }

    /// Anteil deutlich dunkler Punkte ohne den Rand (Schatten, Lochung); durchscheinende Schrift zählt nicht.
    static func anteilDunkel(_ b: CGImage) -> Double {
        let w = 1000, h = max(1, b.height * w / b.width), p = grau(b, w, h)
        let rx = w * 5 / 100, ry = h * 4 / 100
        var n = 0
        for y in ry..<max(ry + 1, h - ry) { for x in rx..<(w - rx) where p[y * w + x] < 150 { n += 1 } }
        return Double(n) / Double(max(1, (w - 2 * rx) * (h - 2 * ry)))
    }

    /// Der erste Lauf der Texterkennung dauert bis zu 40 s (macOS richtet das Modell ein), danach unter 1 s.
    static func vorwaermen() {
        guard let c = CGContext(data: nil, width: 200, height: 60, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0) else { return }
        c.setFillColor(gray: 1, alpha: 1); c.fill(CGRect(x: 0, y: 0, width: 200, height: 60))
        c.textPosition = CGPoint(x: 20, y: 20)
        CTLineDraw(CTLineCreateWithAttributedString(NSAttributedString(string: "Test 123", attributes: [.font: NSFont.systemFont(ofSize: 24)])), c)
        if let b = c.makeImage() { _ = lesen(b) }
    }

    static func lesen(_ b: CGImage) -> ([Zeile], Double) {
        let r = VNRecognizeTextRequest()
        r.recognitionLevel = .accurate
        r.recognitionLanguages = ["de-DE", "en-US"]
        r.usesLanguageCorrection = true
        do { try VNImageRequestHandler(cgImage: b).perform([r]) } catch { NSLog("Texterkennung: %@", "\(error)") }
        var z: [Zeile] = [], g = 0.0
        for o in r.results ?? [] {
            guard let t = o.topCandidates(1).first else { continue }
            z.append(Zeile(text: t.string, ecken: [o.bottomLeft, o.bottomRight, o.topLeft]))
            // Auf dem Kopf erkannte Zeilen haben eine umgekehrte Grundlinie
            if o.bottomRight.x > o.bottomLeft.x { g += Double(t.confidence) * Double(t.string.count) }
        }
        return (z, g)
    }

    /// Mittlere Schräglage langer Zeilen in Grad (positiv = im Uhrzeigersinn geraderücken).
    static func schraege(_ z: [Zeile], _ b: CGImage) -> Double {
        let w = z.filter { $0.ecken[1].x - $0.ecken[0].x > 0.2 }.map { l -> Double in
            atan2(Double(l.ecken[1].y - l.ecken[0].y) * Double(b.height), Double(l.ecken[1].x - l.ecken[0].x) * Double(b.width)) * 180 / .pi
        }.sorted()
        return w.count < 3 ? 0 : w[w.count / 2]
    }

    /// Dreht im Uhrzeigersinn; 90er-Schritte tauschen die Kanten, sonst bleibt die Größe (weißer Grund).
    static func gedreht(_ b: CGImage, grad: Double) -> CGImage? {
        let quer = Int(grad.rounded()) % 180 != 0 && Int(grad.rounded()) % 90 == 0 && grad == grad.rounded() && grad != 0
        let w = quer ? b.height : b.width, h = quer ? b.width : b.height
        let einfarbig = b.colorSpace?.model == .monochrome
        guard let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                space: einfarbig ? CGColorSpaceCreateDeviceGray() : CGColorSpace(name: CGColorSpace.sRGB)!,
                                bitmapInfo: einfarbig ? CGImageAlphaInfo.none.rawValue : CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
        c.setFillColor(gray: 1, alpha: 1); c.fill(CGRect(x: 0, y: 0, width: w, height: h))
        c.interpolationQuality = .high
        c.translateBy(x: CGFloat(w) / 2, y: CGFloat(h) / 2)
        c.rotate(by: -grad * .pi / 180)
        c.draw(b, in: CGRect(x: -CGFloat(b.width) / 2, y: -CGFloat(b.height) / 2, width: CGFloat(b.width), height: CGFloat(b.height)))
        return c.makeImage()
    }

    /// Schwelle je Bild nach Otsu, Ergebnis mit 1 Bit je Punkt.
    static func schwarzweiss(_ b: CGImage) -> CGImage? {
        let w = b.width, h = b.height, p = grau(b, w, h)
        var hist = [Double](repeating: 0, count: 256)
        for v in p { hist[Int(v)] += 1 }
        let summe = (0..<256).reduce(0.0) { $0 + Double($1) * hist[$1] }
        var wb = 0.0, sb = 0.0, best = 0.0, schwelle = 160
        for t in 0..<256 {
            wb += hist[t]; let wf = Double(p.count) - wb
            if wb == 0 || wf == 0 { continue }
            sb += Double(t) * hist[t]
            let d = sb / wb - (summe - sb) / wf, v = wb * wf * d * d
            if v > best { best = v; schwelle = t }
        }
        schwelle = min(200, max(90, schwelle))
        let zeile = (w + 7) / 8
        var bits = Data(count: zeile * h)
        bits.withUnsafeMutableBytes { (z: UnsafeMutableRawBufferPointer) in
            for y in 0..<h { for x in 0..<w where Int(p[y * w + x]) > schwelle { z[y * zeile + x / 8] |= 0x80 >> UInt8(x % 8) } }
        }
        guard let q = CGDataProvider(data: bits as CFData) else { return nil }
        return CGImage(width: w, height: h, bitsPerComponent: 1, bitsPerPixel: 1, bytesPerRow: zeile, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: [], provider: q, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    }

    static func verkleinert(_ b: CGImage, _ kante: Int) -> NSImage {
        let f = Double(kante) / Double(max(b.width, b.height)), w = max(1, Int(Double(b.width) * f)), h = max(1, Int(Double(b.height) * f))
        guard let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return NSImage() }
        c.interpolationQuality = .high
        c.draw(b, in: CGRect(x: 0, y: 0, width: w, height: h))
        return c.makeImage().map { NSImage(cgImage: $0, size: NSSize(width: w, height: h)) } ?? NSImage()
    }

    static func jpeg(_ b: CGImage, _ guete: Double, dpi: Int) -> Data? {
        let d = NSMutableData()
        guard let z = CGImageDestinationCreateWithData(d, "public.jpeg" as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(z, b, [kCGImageDestinationLossyCompressionQuality: guete, kCGImagePropertyDPIWidth: dpi, kCGImagePropertyDPIHeight: dpi] as CFDictionary)
        return CGImageDestinationFinalize(z) ? d as Data : nil
    }

    /// Mehrseitiges PDF; erkannter Text liegt unsichtbar über dem Bild (durchsuchbar, kopierbar).
    static func pdf(_ seiten: [Seite], titel: String) -> Data? {
        let d = NSMutableData()
        guard let ziel = CGDataConsumer(data: d), let c = CGContext(consumer: ziel, mediaBox: nil, [kCGPDFContextTitle: titel, kCGPDFContextCreator: "DR-Scan"] as CFDictionary) else { return nil }
        for s in seiten {
            let w = CGFloat(s.bild.width) / CGFloat(s.dpi) * 72, h = CGFloat(s.bild.height) / CGFloat(s.dpi) * 72
            let quer = s.drehung % 2 != 0
            var kasten = CGRect(x: 0, y: 0, width: quer ? h : w, height: quer ? w : h)
            c.beginPage(mediaBox: &kasten)
            c.saveGState()
            c.translateBy(x: kasten.width / 2, y: kasten.height / 2)
            c.rotate(by: -CGFloat(s.drehung) * .pi / 2)
            c.translateBy(x: -w / 2, y: -h / 2)
            var bild = s.bild
            if !s.sw, let j = jpeg(s.bild, 0.72, dpi: s.dpi), let q = CGDataProvider(data: j as CFData),
               let k = CGImage(jpegDataProviderSource: q, decode: nil, shouldInterpolate: true, intent: .defaultIntent) { bild = k }
            c.draw(bild, in: CGRect(x: 0, y: 0, width: w, height: h))
            c.setTextDrawingMode(.invisible)
            for z in s.zeilen {
                let p = z.ecken.map { CGPoint(x: $0.x * w, y: $0.y * h) }
                let lang = hypot(p[1].x - p[0].x, p[1].y - p[0].y), hoch = hypot(p[2].x - p[0].x, p[2].y - p[0].y)
                guard lang > 1, hoch > 1 else { continue }
                let schrift = CTFontCreateWithName("Helvetica" as CFString, hoch * 0.8, nil)
                let l = CTLineCreateWithAttributedString(NSAttributedString(string: z.text, attributes: [.font: schrift]))
                let breite = CTLineGetTypographicBounds(l, nil, nil, nil)
                guard breite > 0 else { continue }
                c.saveGState()
                c.translateBy(x: p[0].x, y: p[0].y)
                c.rotate(by: atan2(p[1].y - p[0].y, p[1].x - p[0].x))
                c.scaleBy(x: lang / breite, y: 1)
                c.textMatrix = .identity
                c.textPosition = CGPoint(x: 0, y: hoch * 0.2)
                CTLineDraw(l, c)
                c.restoreGState()
            }
            c.restoreGState()
            c.endPage()
        }
        c.closePDF()
        return d as Data
    }
}
