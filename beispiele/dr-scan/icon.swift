// Zeichnet das Logo von DR-Scan (Blatt läuft in den Einzugsscanner, leuchtende Scanlinie) in allen Größen.
// Draws the DR-Scan logo in all sizes. Aufruf / usage: swift icon.swift <Ordner.iconset> [fax]   (fax: Logo von / of “Telrise Fax”)
import AppKit
let ziel = CommandLine.arguments[1], fax = CommandLine.arguments.dropFirst(2).first == "fax"
func f(_ r: Int, _ g: Int, _ b: Int, _ a: CGFloat = 1) -> CGColor { CGColor(srgbRed: CGFloat(r)/255, green: CGFloat(g)/255, blue: CGFloat(b)/255, alpha: a) }
func rund(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ r: CGFloat) -> CGPath { CGPath(roundedRect: CGRect(x: x, y: y, width: w, height: h), cornerWidth: r, cornerHeight: r, transform: nil) }

func zeichnen(_ c: CGContext, klein: Bool) {      // Zeichenfläche 1024 × 1024, Ursprung unten links
    func verlauf(_ p: CGPath, _ farben: [CGColor], _ von: CGPoint, _ bis: CGPoint) {
        c.saveGState(); c.addPath(p); c.clip()
        c.drawLinearGradient(CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: farben as CFArray, locations: nil)!, start: von, end: bis, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        c.restoreGState()
    }
    func schatten(_ p: CGPath, _ farbe: CGColor, _ y: CGFloat, _ weich: CGFloat, _ a: CGFloat) {
        c.saveGState(); c.setShadow(offset: CGSize(width: 0, height: y * c.ctm.a), blur: weich * c.ctm.a, color: f(0, 12, 40, a)); c.setFillColor(farbe); c.addPath(p); c.fillPath(); c.restoreGState()
    }
    // Grundfläche
    let grund = rund(100, 100, 824, 824, 186)
    schatten(grund, f(20, 60, 140), -10, 22, 0.35)
    verlauf(grund, fax ? [f(84, 132, 250), f(35, 118, 220), f(24, 178, 164)] : [f(72, 199, 232), f(37, 118, 226), f(43, 58, 168)], CGPoint(x: 300, y: 924), CGPoint(x: 700, y: 100))
    c.saveGState(); c.addPath(grund); c.clip()
    c.drawRadialGradient(CGGradient(colorsSpace: nil, colors: [f(255, 255, 255, 0.28), f(255, 255, 255, 0)] as CFArray, locations: nil)!, startCenter: CGPoint(x: 330, y: 860), startRadius: 0, endCenter: CGPoint(x: 330, y: 860), endRadius: 560, options: [])

    // Blatt, leicht perspektivisch nach hinten geneigt
    let blatt = CGMutablePath()
    blatt.move(to: CGPoint(x: 312, y: 400)); blatt.addLine(to: CGPoint(x: 712, y: 400))
    blatt.addLine(to: CGPoint(x: 694, y: 728)); blatt.addLine(to: CGPoint(x: 606, y: 816))
    blatt.addArc(tangent1End: CGPoint(x: 331, y: 816), tangent2End: CGPoint(x: 312, y: 400), radius: 22); blatt.closeSubpath()
    schatten(blatt, f(255, 255, 255), -8, 34, 0.38)
    verlauf(blatt, [f(255, 255, 255), f(226, 236, 250)], CGPoint(x: 512, y: 816), CGPoint(x: 512, y: 420))
    // Eselsohr
    let ohr = CGMutablePath(); ohr.move(to: CGPoint(x: 606, y: 816)); ohr.addLine(to: CGPoint(x: 694, y: 728))
    ohr.addArc(tangent1End: CGPoint(x: 603, y: 726), tangent2End: CGPoint(x: 606, y: 816), radius: 18); ohr.closeSubpath()
    schatten(ohr, f(190, 210, 238), -4, 12, 0.25); verlauf(ohr, [f(214, 228, 247), f(168, 194, 230)], CGPoint(x: 660, y: 790), CGPoint(x: 612, y: 730))
    // Textzeilen, die erste farbig
    let zeilen: [(CGFloat, CGFloat, CGColor)] = klein ? [(664, 200, f(37, 118, 226)), (568, 300, f(150, 172, 204))]
        : [(716, 170, f(37, 118, 226)), (650, 300, f(163, 183, 212)), (594, 270, f(163, 183, 212)), (538, 300, f(163, 183, 212))]
    for (y, w, farbe) in zeilen { let h: CGFloat = klein ? 44 : 26; c.setFillColor(farbe); c.addPath(rund(364, y, w, h, h / 2)); c.fillPath() }

    // Gehäuse
    let gehaeuse = rund(206, 236, 612, 238, 62)
    schatten(gehaeuse, f(236, 241, 249), -16, 40, 0.45)
    verlauf(gehaeuse, [f(255, 255, 255), f(214, 223, 237)], CGPoint(x: 512, y: 474), CGPoint(x: 512, y: 236))
    if fax {      // Hörer links, Tasten rechts
        let h = CGMutablePath()
        for y: CGFloat in [262, 382] { h.addPath(rund(250, y, 104, 66, 26)) }
        h.addPath(rund(250, 270, 58, 170, 28))
        verlauf(h, [f(52, 84, 150), f(30, 48, 100)], CGPoint(x: 260, y: 448), CGPoint(x: 340, y: 262))
        let n = klein ? 2 : 3, g: CGFloat = klein ? 52 : 34, a: CGFloat = klein ? 78 : 54
        for i in 0..<n { for j in 0..<n { c.setFillColor(i == n - 1 && j == 0 ? f(24, 178, 164) : f(120, 146, 188)); c.addPath(rund(610 + CGFloat(i) * a, 282 + CGFloat(j) * a, g, g, g / 3)); c.fillPath() } }
        if !klein { c.setFillColor(f(190, 214, 240)); c.addPath(rund(400, 350, 160, 76, 16)); c.fillPath(); c.setFillColor(f(176, 190, 212)); c.addPath(rund(400, 296, 160, 18, 9)); c.fillPath() }
        c.restoreGState(); return
    }
    // Einzugsschlitz mit leuchtender Scanlinie
    let schlitz = rund(258, 384, 508, 48, 24)
    verlauf(schlitz, [f(24, 34, 66), f(44, 60, 104)], CGPoint(x: 512, y: 432), CGPoint(x: 512, y: 384))
    c.saveGState(); c.setShadow(offset: .zero, blur: 34 * c.ctm.a, color: f(40, 240, 220, 1))
    c.setFillColor(f(90, 255, 232)); c.addPath(rund(292, klein ? 396 : 401, 440, klein ? 24 : 14, klein ? 12 : 7)); c.fillPath(); c.fillPath(); c.restoreGState()
    // Ausgabe und Startknopf
    if !klein {
        c.setFillColor(f(176, 190, 212)); c.addPath(rund(266, 296, 300, 14, 7)); c.fillPath()
        c.setFillColor(f(196, 207, 225)); c.addPath(rund(266, 326, 210, 14, 7)); c.fillPath()
    }
    let knopf = CGPath(ellipseIn: CGRect(x: 674, y: 276, width: 76, height: 76), transform: nil)
    schatten(knopf, f(37, 118, 226), -4, 12, 0.3)
    verlauf(knopf, [f(72, 199, 232), f(37, 100, 220)], CGPoint(x: 690, y: 352), CGPoint(x: 730, y: 276))
    c.restoreGState()
}
for (n, k) in [("16x16",16),("16x16@2x",32),("32x32",32),("32x32@2x",64),("128x128",128),("128x128@2x",256),("256x256",256),("256x256@2x",512),("512x512",512),("512x512@2x",1024)] {
    let c = CGContext(data: nil, width: k, height: k, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    c.interpolationQuality = .high; c.scaleBy(x: CGFloat(k) / 1024, y: CGFloat(k) / 1024)
    zeichnen(c, klein: k <= 32)
    try! NSBitmapImageRep(cgImage: c.makeImage()!).representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "\(ziel)/icon_\(n).png"))
}
