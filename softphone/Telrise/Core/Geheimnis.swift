import Foundation
import Security
import os

/// Kennwörter der App. iOS: im Schlüsselbund (nur dieses Gerät, lesbar nach dem ersten Entsperren, nicht in Sicherungen).
/// Mac: im Schlüsselbund mit Datenschutz (kSecUseDataProtectionKeychain, hängt an Team und App, nicht an der Signatur
/// des einzelnen Builds: Der alte Schlüsselbund fragte dort nach jedem anders signierten Build). Fehlt dem Build die
/// Berechtigung dafür (ohne Profil signiert, errSecMissingEntitlement), bleibt es bei den Einstellungen der App
/// (Sandbox-Container).
enum Geheimnis {
    enum Art: String {
        case kennwort = "password", relay = "relaySecret", tischtelefon = "deskPhonePassword", geraet = "geraeteGeheimnis"
        /// App-Schlüssel, nur Mac (iOS: Einstellungen-App, Settings.bundle)
        case schluessel = "appToken"
    }

    /// Geheimnis dieses Geräts gegenüber telrise, beim ersten Mal erzeugt; nil, solange der Schlüsselbund gesperrt ist
    static func geraet() -> String? {
        let (da, lesbar) = lesen(.geraet)
        if !da.isEmpty { return da }
        guard lesbar else { return nil }
        var b = [UInt8](repeating: 0, count: 32)
        guard SecRandomCopyBytes(kSecRandomDefault, b.count, &b) == errSecSuccess else { return nil }
        let neu = b.map { String(format: "%02x", $0) }.joined()
        return setzen(neu, fuer: .geraet) ? neu : nil
    }

    #if os(iOS)
    private static func anfrage(_ art: Art) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "org.telrise.softphone.zugang",
         kSecAttrAccount as String: art.rawValue]
    }

    /// (Wert, lesbar): nicht lesbar vor dem ersten Entsperren. Einen Wert aus den Einstellungen (ältere Version) zieht
    /// das erste Lesen in den Schlüsselbund um.
    static func lesen(_ art: Art) -> (String, Bool) {
        var q = anfrage(art)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var aus: CFTypeRef?
        let st = SecItemCopyMatching(q as CFDictionary, &aus)
        if st == errSecSuccess, let d = aus as? Data { return (String(decoding: d, as: UTF8.self), true) }
        guard st == errSecItemNotFound else { return (UserDefaults.standard.string(forKey: art.rawValue) ?? "", false) }
        let alt = UserDefaults.standard.string(forKey: art.rawValue) ?? ""
        if !alt.isEmpty { setzen(alt, fuer: art) }
        return (alt, true)
    }

    @discardableResult
    static func setzen(_ wert: String, fuer art: Art) -> Bool {
        let daten = Data(wert.utf8)
        var st = SecItemUpdate(anfrage(art) as CFDictionary, [kSecValueData as String: daten] as CFDictionary)
        if st == errSecItemNotFound {
            var q = anfrage(art)
            q[kSecValueData as String] = daten
            q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            st = SecItemAdd(q as CFDictionary, nil)
        }
        // erst wenn er sicher im Schlüsselbund steht, aus den Einstellungen nehmen
        if st == errSecSuccess { UserDefaults.standard.removeObject(forKey: art.rawValue) }
        return st == errSecSuccess
    }
    #else
    private static func anfrage(_ art: Art) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "org.telrise.softphone.zugang",
         kSecAttrAccount as String: art.rawValue,
         kSecUseDataProtectionKeychain as String: true]
    }

    /// Der Schlüsselbund nahm einen Wert nicht an: bis zum nächsten Start nicht bei jedem Lesen neu versuchen
    private static let ohneSchluesselbund = OSAllocatedUnfairLock(initialState: false)

    /// Steht noch ein Wert in den Einstellungen (ältere Version, oder der Schlüsselbund nahm ihn zuletzt nicht an), ist er
    /// der neuere: Er zieht beim Lesen in den Schlüsselbund um.
    static func lesen(_ art: Art) -> (String, Bool) {
        let alt = UserDefaults.standard.string(forKey: art.rawValue) ?? ""
        if !alt.isEmpty {
            if !ohneSchluesselbund.withLock({ $0 }) { setzen(alt, fuer: art) }
            return (alt, true)
        }
        var q = anfrage(art)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var aus: CFTypeRef?
        if SecItemCopyMatching(q as CFDictionary, &aus) == errSecSuccess, let d = aus as? Data {
            return (String(decoding: d, as: UTF8.self), true)
        }
        return ("", true)
    }

    @discardableResult
    static func setzen(_ wert: String, fuer art: Art) -> Bool {
        if wert.isEmpty {
            SecItemDelete(anfrage(art) as CFDictionary)
            UserDefaults.standard.removeObject(forKey: art.rawValue)
            return true
        }
        let daten = Data(wert.utf8)
        var st = SecItemUpdate(anfrage(art) as CFDictionary, [kSecValueData as String: daten] as CFDictionary)
        if st == errSecItemNotFound {
            var q = anfrage(art)
            q[kSecValueData as String] = daten
            q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            st = SecItemAdd(q as CFDictionary, nil)
        }
        if st == errSecSuccess {
            // erst wenn er sicher im Schlüsselbund steht, aus den Einstellungen nehmen
            UserDefaults.standard.removeObject(forKey: art.rawValue)
        } else {
            // Schlüsselbund nicht benutzbar: wie bisher in den Einstellungen; ein älterer Wert dort darf nicht gelten
            SecItemDelete(anfrage(art) as CFDictionary)
            UserDefaults.standard.set(wert, forKey: art.rawValue)
            ohneSchluesselbund.withLock { $0 = true }
        }
        return true
    }
    #endif
}
