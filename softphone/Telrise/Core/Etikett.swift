import Foundation

/// Barcodes auf dem Etikett eines Cisco-Telefons oder seiner Verpackung: MAC-Adresse und Modell.
/// Dort stehen auch Seriennummer und Artikelnummer; genommen wird nur, was eindeutig eine MAC-Adresse ist.
enum Etikett {
    /// 12 Hexziffern, auch mit Trennzeichen oder „SEP“, „ATA“, „MAC“ davor; sonst nil
    static func mac(_ text: String) -> String? {
        let t = text.uppercased()
        let muster = #"(?:^|[^0-9A-Z]|SEP|ATA|MAC(?: ID| ADDRESS)?[:= ]*)((?:[0-9A-F]{2}[:-]?){5}[0-9A-F]{2}|(?:[0-9A-F]{4}\.){2}[0-9A-F]{4})(?![0-9A-Z])"#
        guard let re = try? NSRegularExpression(pattern: muster) else { return nil }
        for m in re.matches(in: t, range: NSRange(t.startIndex..., in: t)) {
            guard let r = Range(m.range(at: 1), in: t) else { continue }
            let hex = t[r].filter(\.isHexDigit)
            // Bit 0 des ersten Bytes gesetzt: Gruppenadresse, kein Gerät
            if hex.count == 12, let erstes = UInt8(hex.prefix(2), radix: 16), erstes & 1 == 0, hex != "000000000000" { return String(hex) }
        }
        return nil
    }

    /// Telefontyp aus der Produktnummer, z. B. „CP-8845-K9“ → „8845“, „ATA192-K9“ → „ata“; sonst nil
    static func typ(_ text: String) -> String? {
        let t = text.uppercased()
        if t.range(of: #"(^|[^0-9A-Z])(CP-)?ATA-?19[12]"#, options: .regularExpression) != nil { return "ata" }
        guard let r = t.range(of: #"(?<![0-9A-Z])CP-[0-9]{4}"#, options: .regularExpression) else { return nil }
        return String(t[r].suffix(4))
    }
}
