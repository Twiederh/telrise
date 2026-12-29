import Foundation
import Combine

/// Ein Codec-Eintrag in der Prioritätsliste (Reihenfolge = SDP-Angebotsreihenfolge).
struct CodecEntry: Codable, Identifiable, Hashable {
    /// MIME-Typ wie in liblinphone (`PayloadType.mimeType`), z.B. "PCMA", "G722", "opus", "H264", "H265".
    var mime: String
    var enabled: Bool
    var id: String { mime }

    var displayName: String {
        switch mime.uppercased() {
        case "PCMA": return "G.711 A-law"
        case "PCMU": return "G.711 µ-law"
        case "G722": return "G.722"
        case "OPUS": return "Opus"
        case "H264": return "H.264"
        case "H265": return "H.265 / HEVC"
        default: return mime
        }
    }
}

enum SIPTransport: String, Codable, CaseIterable, Identifiable {
    case udp, tcp, tls
    var id: String { rawValue }
}

/// Betriebsart der Mac-App.
enum MacMode: String, Codable, CaseIterable, Identifiable {
    /// Der Mac telefoniert selbst (liblinphone, eigenes Headset/Mikrofon).
    case softphone
    /// Der Mac steuert ein Cisco-SIP-Tischtelefon (XML Execute + Statusabo).
    case deskPhone
    var id: String { rawValue }
    var label: String { self == .softphone ? L("Softphone (Mac telefoniert)") : L("Tischtelefon steuern") }
}

/// Persistente Einstellungen.
/// iOS: UserDefaults der App – die werden in der Einstellungen-App bearbeitet (Settings.bundle),
///      die App hat keine eigene Einstellungsseite.
/// macOS: App-Group-UserDefaults (Einstellungsfenster der Menüleisten-App).
/// Gateway, CME, Local Push und Voicemail-Nummer holt die App aus telrise (`Provisioning`),
/// wenn telrise-Adresse und App-Schlüssel eingetragen sind.
final class PhoneSettings: ObservableObject {
    static let shared = PhoneSettings()
    #if os(iOS)
    private let defaults = UserDefaults.standard
    #else
    // macOS: eigene UserDefaults der App (Sandbox-Container). Keine App-Group: Der Mac hat keine Extension,
    // und ohne Freigabe im Developer-ID-Profil fragt macOS auf fremden Macs beim Zugriff nach „Daten anderer
    // Apps“. Die einmalige Übernahme aus der App-Group (bis 13.12.) ist entfallen.
    private let defaults = UserDefaults.standard
    #endif

    // MARK: telrise (liefert den Rest der Einstellungen)
    /// z.B. https://telrise.example.com
    @Published var telriseURL: String { didSet { save() } }
    /// App-Schlüssel aus telrise (Tab Softphone)
    @Published var appToken: String { didSet { save() } }
    /// Voicemail-Nummer (aus telrise) – Ziel für "Voicemail" bei eingehenden Anrufen
    @Published var voicemailNumber: String { didSet { save() } }
    /// Letzter Abruf aus telrise (Anzeige)
    @Published var provisioningStatus: String { didSet { save() } }

    // MARK: Konto
    /// Nebenstelle in CME, z.B. "21".
    @Published var extensionNumber: String { didSet { save() } }
    @Published var displayName: String { didSet { save() } }
    /// SIP-Domain = Adresse der CME (Request-URI-Ziel). Standard: 192.168.20.4
    @Published var cmeHost: String { didSet { save() } }
    /// IP der CME (aus telrise) – steht im From beim Halten (Shared Line)
    @Published var cmeIP: String { didSet { save() } }
    /// Gerätename des Pools laut telrise (bleibt, wenn der Pool auf eine andere Nummer umgestellt wird)
    @Published var poolDeviceName: String { didSet { save() } }
    /// Gerätename, wie in telrise angelegt (Mac: Pool vom Typ Telrise Softphone, z.B. SIPMacMini; iPhone/iPad:
    /// Mobilgerät, z.B. MOBIphone). Leer: telrise sucht den Pool über die Nummer.
    @Published var deviceLabel: String { didSet { save() } }
    /// SIP-Passwort des Pools (CME verlangt es von Soft-Clients; kommt aus telrise)
    @Published var password: String { didSet { save() } }
    /// SIP-Benutzername des Pools (leer = Nebenstelle ohne "+")
    @Published var authUser: String { didSet { save() } }

    // MARK: Push-Gateway (Flexisip)
    /// Die App meldet sich immer über das Gateway (Kamailio) an; Adresse und Port kommen von telrise.
    @Published var gatewayHost: String { didSet { save() } }
    @Published var gatewayPort: Int { didSet { save() } }
    /// Öffentliche SIP-Domain (Räume/Aliasse <name>@domain)
    @Published var publicDomain: String { didSet { save() } }
    /// Weitere Domains mit denselben Aliassen (telrise, Tab Softphone)
    @Published var otherDomains: [String] { didSet { save() } }
    /// Redundanz (telrise, Tab Redundanz): der andere der beiden Server, die App meldet sich auch dort an
    @Published var zweitserver: ClientAPI.Info.Server? { didSet { save() } }
    /// Rand-Proxys, über die das Gateway zu erreichen ist, wenn es selbst nicht antwortet (nur TLS)
    @Published var ausweich: [String] { didSet { save() } }
    @Published var transport: SIPTransport { didSet { save() } }

    // MARK: Local Push
    @Published var localPushEnabled: Bool { didSet { save() } }
    /// Komma-getrennte SSIDs des Heim-WLANs.
    @Published var localPushSSIDs: String { didSet { save() } }
    @Published var relayHost: String { didSet { save() } }
    @Published var relayPort: Int { didSet { save() } }
    @Published var relaySecret: String { didSet { save() } }

    // MARK: Medien
    @Published var audioCodecs: [CodecEntry] { didSet { save() } }
    @Published var videoCodecs: [CodecEntry] { didSet { save() } }
    @Published var videoEnabled: Bool { didSet { save() } }

    // MARK: macOS / Tischtelefon
    @Published var macMode: MacMode { didSet { save() } }
    /// Gewähltes Tischtelefon: Name aus der Konfiguration in Telrise (Gerätename bzw. Beschreibung des Pools)
    @Published var deskPhoneName: String { didSet { save() } }
    /// Telefone, an denen die eigene Nummer hängt (von Telrise, /client/v1/telefone bzw. info.deskphone)
    @Published var deskPhones: [ClientAPI.DeskPhone] { didSet { save() } }
    /// Adresse des gewählten Telefons (aus der Liste, nicht von Hand)
    @Published var deskPhoneHost: String { didSet { save() } }
    /// Nebenstelle des Tischtelefons (Statusabo / Anzeige) = eigene Nummer
    @Published var deskPhoneExtension: String { didSet { save() } }
    /// Zugangsdaten für CGI/Execute: kommen von Telrise, keine Eingabe
    @Published var deskPhoneUser: String { didSet { save() } }
    @Published var deskPhonePassword: String { didSet { save() } }
    /// Leitungstaste der eigenen Nummer am gewählten Telefon (SendDigits)
    @Published var deskPhoneLine: Int { didSet { save() } }
    /// Tasten-URIs (modellabhängig, daher einstellbar).
    @Published var keyAnswer: String { didSet { save() } }
    @Published var keyHangup: String { didSet { save() } }
    @Published var keyHold: String { didSet { save() } }
    @Published var keyDecline: String { didSet { save() } }
    /// Tasten-URI für "an Voicemail umleiten" am Tischtelefon (z.B. iDivert-Softkey).
    @Published var keyVoicemail: String { didSet { save() } }
    /// Call-Toast bei eingehendem Anruf am Tischtelefon.
    @Published var deskPhoneNotify: Bool { didSet { save() } }
    /// Interne Gespräche im Softphone-Modus lokal aufnehmen (externe nimmt telrise-recorder auf).
    @Published var localRecording: Bool { didSet { save() } }
    /// Code der Anlage, der alle gehaltenen Gespräche zur Konferenz zusammenschaltet; leer: gibt es nicht
    @Published var konferenzCode: String { didSet { save() } }
    /// Admin-Tab (iOS), von einem Administrator in Telrise für dieses Gerät freigeschaltet
    @Published var adminTab: Bool { didSet { save() } }
    /// Vom Administrator in telrise: Aufnehmen in der App erlaubt
    @Published var aufnahmeErlaubt: Bool { didSet { save() } }
    /// Kurzer Ton bei einer neuen Nachricht, wenn die Unterhaltung gerade offen ist
    @Published var chatTon: Bool { didSet { save() } }
    /// Darstellung der Wähltastatur (Mac)
    @Published var dialpadOutlined: Bool { didSet { save() } }
    /// Gewählte Audiogeräte (Mac), leer = Systemstandard
    @Published var audioInputId: String { didSet { save() } }
    /// Kamera (liblinphone-Gerätename, z.B. "AVFoundation: FaceTime HD-Kamera"); leer = Standard
    @Published var videoDeviceId: String { didSet { save() } }
    @Published var audioOutputId: String { didSet { save() } }

    static let defaultAudio: [CodecEntry] = [
        .init(mime: "G722", enabled: true),
        .init(mime: "PCMA", enabled: true),
        .init(mime: "PCMU", enabled: true),
        .init(mime: "opus", enabled: true),
    ]
    static let defaultVideo: [CodecEntry] = [
        .init(mime: "H264", enabled: true),
        .init(mime: "H265", enabled: true),
    ]

    private var loading = true

    private init() {
        let d = defaults
        telriseURL = d.string(forKey: "cmeWebURL") ?? ""
        #if os(macOS)
        appToken = Self.geheimLesen(.schluessel)     // Schlüsselbund, ein Wert aus den Einstellungen zieht um
        #else
        appToken = d.string(forKey: "appToken") ?? ""    // iOS: wird in der Einstellungen-App bearbeitet
        #endif
        voicemailNumber = d.string(forKey: "voicemailNumber") ?? ""
        provisioningStatus = d.string(forKey: "provisioningStatus") ?? ""
        extensionNumber = d.string(forKey: "extensionNumber") ?? ""
        displayName = d.string(forKey: "displayName") ?? ""
        cmeHost = d.string(forKey: "cmeHost") ?? "192.168.20.4"
        cmeIP = d.string(forKey: "cmeIP") ?? "192.168.20.4"
        poolDeviceName = d.string(forKey: "poolDeviceName") ?? ""
        deviceLabel = d.string(forKey: "deviceLabel") ?? ""
        password = Self.geheimLesen(.kennwort)
        authUser = d.string(forKey: "authUser") ?? ""
        gatewayHost = d.string(forKey: "gatewayHost") ?? "sip.example.com"
        gatewayPort = d.object(forKey: "gatewayPort") as? Int ?? 5062
        publicDomain = d.string(forKey: "publicDomain") ?? ""
        otherDomains = d.stringArray(forKey: "otherDomains") ?? []
        ausweich = d.stringArray(forKey: "ausweich") ?? []
        zweitserver = d.data(forKey: "zweitserver").flatMap { try? JSONDecoder().decode(ClientAPI.Info.Server.self, from: $0) }
        transport = SIPTransport(rawValue: d.string(forKey: "transport") ?? "") ?? .tcp
        localPushEnabled = d.object(forKey: "localPushEnabled") as? Bool ?? true
        localPushSSIDs = d.string(forKey: "localPushSSIDs") ?? ""
        relayHost = d.string(forKey: "relayHost") ?? "sip.example.com"
        relayPort = d.object(forKey: "relayPort") as? Int ?? 5072
        relaySecret = Self.geheimLesen(.relay)
        audioCodecs = Self.decode(d.data(forKey: "audioCodecs")) ?? Self.defaultAudio
        videoCodecs = Self.decode(d.data(forKey: "videoCodecs")) ?? Self.defaultVideo
        videoEnabled = d.object(forKey: "videoEnabled") as? Bool ?? true
        macMode = MacMode(rawValue: d.string(forKey: "macMode") ?? "") ?? .softphone
        deskPhoneName = d.string(forKey: "deskPhoneName") ?? ""
        deskPhones = Self.decode(d.data(forKey: "deskPhones")) ?? []
        deskPhoneHost = d.string(forKey: "deskPhoneHost") ?? ""
        deskPhoneExtension = d.string(forKey: "deskPhoneExtension") ?? ""
        deskPhoneUser = d.string(forKey: "deskPhoneUser") ?? "telrise"
        deskPhonePassword = Self.geheimLesen(.tischtelefon)
        deskPhoneLine = d.object(forKey: "deskPhoneLine") as? Int ?? 1
        keyAnswer = d.string(forKey: "keyAnswer") ?? "Key:Speaker"
        keyHangup = d.string(forKey: "keyHangup") ?? "Key:Speaker"
        keyHold = d.string(forKey: "keyHold") ?? "Key:Hold"
        keyDecline = d.string(forKey: "keyDecline") ?? "Key:Soft3"
        keyVoicemail = d.string(forKey: "keyVoicemail") ?? "Key:Soft2"
        deskPhoneNotify = d.object(forKey: "deskPhoneNotify") as? Bool ?? true
        localRecording = d.object(forKey: "localRecording") as? Bool ?? true
        aufnahmeErlaubt = d.object(forKey: "aufnahmeErlaubt") as? Bool ?? true
        konferenzCode = d.string(forKey: "konferenzCode") ?? ""
        adminTab = d.bool(forKey: "adminTab")
        chatTon = d.object(forKey: "chatTon") as? Bool ?? true
        dialpadOutlined = d.object(forKey: "dialpadOutlined") as? Bool ?? false
        audioInputId = d.string(forKey: "audioInputId") ?? ""
        videoDeviceId = d.string(forKey: "videoDeviceId") ?? ""
        audioOutputId = d.string(forKey: "audioOutputId") ?? ""
        loading = false
        #if os(iOS)
        registerSettingsBundleDefaults()
        readSettingsBundle()
        #endif
    }

    /// Pool der Mobilgeräte am Router (telrise, phoneapp.py: "MOB" + Nummer ohne "+"), z. B. MOB4930274191283.
    var mobilePoolName: String { "MOB" + extensionNumber.filter { $0.isNumber } }

    var hasTelrise: Bool { !telriseURL.trimmingCharacters(in: .whitespaces).isEmpty && !appToken.isEmpty }

    #if os(iOS)
    // MARK: Einstellungen-App (Settings.bundle)
    // Schalter für die Audio-Codecs (Reihenfolge fest: G.722, G.711 A-law, G.711 µ-law, Opus)
    private static let codecSwitches = ["G722": "codec_G722", "PCMA": "codec_PCMA", "PCMU": "codec_PCMU", "opus": "codec_opus"]

    private func registerSettingsBundleDefaults() {
        var reg: [String: Any] = ["videoEnabled": true, "localPushEnabled": true, "chatTon": true,
                                  "cmeHost": "192.168.20.4", "gatewayPort": 5062, "relayPort": 5072]
        for key in Self.codecSwitches.values { reg[key] = true }
        defaults.register(defaults: reg)
    }

    /// Übernimmt die Werte, die in der Einstellungen-App geändert wurden.
    /// Gibt true zurück, wenn sich etwas Anmelderelevantes geändert hat.
    @discardableResult
    func readSettingsBundle() -> Bool {
        let d = defaults
        let before = accountFingerprint
        loading = true
        telriseURL = (d.string(forKey: "cmeWebURL") ?? "").trimmingCharacters(in: .whitespaces)
        appToken = (d.string(forKey: "appToken") ?? "").trimmingCharacters(in: .whitespaces)
        extensionNumber = (d.string(forKey: "extensionNumber") ?? "").trimmingCharacters(in: .whitespaces)
        deviceLabel = (d.string(forKey: "deviceLabel") ?? "").trimmingCharacters(in: .whitespaces)
        displayName = d.string(forKey: "displayName") ?? ""
        cmeHost = d.string(forKey: "cmeHost") ?? "192.168.20.4"
        gatewayHost = d.string(forKey: "gatewayHost") ?? gatewayHost
        gatewayPort = d.object(forKey: "gatewayPort") as? Int ?? Int(d.string(forKey: "gatewayPort") ?? "") ?? 5062
        videoEnabled = d.bool(forKey: "videoEnabled")
        localPushEnabled = d.bool(forKey: "localPushEnabled")
        chatTon = d.bool(forKey: "chatTon")
        audioCodecs = Self.defaultAudio.map { CodecEntry(mime: $0.mime, enabled: d.bool(forKey: Self.codecSwitches[$0.mime] ?? "")) }
        loading = false
        save()
        return before != accountFingerprint
    }

    /// Werte der Einstellungen-App als Text – ändert sich nur, wenn dort etwas geändert wurde
    /// (UserDefaults.didChangeNotification kommt auch bei eigenen Schreibzugriffen).
    var settingsBundleFingerprint: String {
        let keys = ["cmeWebURL", "appToken", "extensionNumber", "deviceLabel", "displayName", "cmeHost", "gatewayHost", "gatewayPort",
                    "videoEnabled", "localPushEnabled", "chatTon"] + Self.codecSwitches.values.sorted()
        return keys.map { "\(defaults.object(forKey: $0) ?? "")" }.joined(separator: "|")
    }

    /// Statuszeile in der Einstellungen-App (PSTitleValueSpecifier "status")
    func publishStatus(_ text: String) { defaults.set(text, forKey: "status") }
    #endif

    /// Alles, was eine Neuanmeldung erfordert.
    var accountFingerprint: String {
        [extensionNumber, displayName, cmeHost, password, authUser, gatewayHost, "\(gatewayPort)",
         transport.rawValue, audioCodecs.map { "\($0.mime)\($0.enabled)" }.joined(), "\(videoEnabled)",
         cmeIP, poolDeviceName, deviceLabel, pushSchluesselMarke,
         zweitserver.map { "\($0.sipHost):\($0.sipPort)@\($0.domain)\($0.mitTLS ? "/tls" : "")" } ?? ""].joined(separator: "|")
    }

    /// Mit Push-Schlüssel meldet sich iOS mit telrise-enc=1 an: Ändert sich das, ist eine Neuanmeldung nötig.
    private var pushSchluesselMarke: String {
        #if os(iOS)
        return "enc\(PushSchluessel.vorhanden)"
        #else
        return ""
        #endif
    }

    /// Zugang und Telefonliste der Telefonsteuerung übernehmen; ohne Auswahl gilt das erste Telefon
    func applyDesk(_ d: ClientAPI.Info.DeskAuth) {
        if let pw = d.password, !pw.isEmpty {
            deskPhoneUser = d.user ?? "telrise"
            deskPhonePassword = pw
        }
        guard let liste = d.telefone else { return }     // älterer Server: alte Einstellung bleibt
        if liste != deskPhones { deskPhones = liste }
        if !liste.contains(where: { $0.name == deskPhoneName }), let erstes = liste.first {
            deskPhoneName = erstes.name
        }
        selectDeskPhone(deskPhoneName)
    }

    /// Telefon nach Namen wählen: Adresse, Leitung und Nebenstelle folgen der Liste
    func selectDeskPhone(_ name: String) {
        if deskPhoneName != name { deskPhoneName = name }
        guard let t = deskPhones.first(where: { $0.name == name }) else { return }
        if !t.adresse.isEmpty, deskPhoneHost != t.adresse { deskPhoneHost = t.adresse }
        if deskPhoneLine != max(1, t.leitung) { deskPhoneLine = max(1, t.leitung) }
        if !extensionNumber.isEmpty, deskPhoneExtension != extensionNumber { deskPhoneExtension = extensionNumber }
    }

    /// Werte aus Telrise übernehmen (GET /client/v1/info).
    @discardableResult
    func apply(info: ClientAPI.Info) -> Bool {
        let before = accountFingerprint
        loading = true
        if !info.cmeHost.isEmpty { cmeHost = info.cmeHost }
        if let ip = info.cmeIP, !ip.isEmpty { cmeIP = ip }
        poolDeviceName = info.deviceName
        if let n = info.number, !n.isEmpty, n != extensionNumber { extensionNumber = n }
        aufnahmeErlaubt = info.recording.erlaubt ?? true
        konferenzCode = info.konferenz ?? ""
        adminTab = info.admin == true
        if !info.gateway.host.isEmpty {
            gatewayHost = info.gateway.host
            gatewayPort = info.gateway.port
            transport = SIPTransport(rawValue: info.gateway.transport) ?? .tcp
            ausweich = transport == .tls ? info.gateway.ausweich ?? [] : []
            if let dom = info.gateway.domain { publicDomain = dom }
            if let doms = info.gateway.domains { otherDomains = doms.filter { $0 != publicDomain } }
        }
        if !info.localpush.host.isEmpty {
            relayHost = info.localpush.host
            relayPort = info.localpush.port
            relaySecret = info.localpush.secret
            if !info.localpush.ssids.isEmpty { localPushSSIDs = info.localpush.ssids.joined(separator: ", ") }
        }
        // Redundanz: Das Gateway ist einer der beiden (im Alltag der Hauptserver), der andere ist das Ausweichziel
        let server = info.server ?? []
        zweitserver = server.count < 2 ? nil : server[1].host == gatewayHost ? server[0] : server[1]
        // Die Domain (Realm) gehört zum Gateway, nicht zu dem Server, der hier geantwortet hat
        if server.count == 2, let dom = (server.first { $0.host == gatewayHost } ?? server.first)?.domain, !dom.isEmpty { cmeHost = dom }
        voicemailNumber = info.voicemail
        // Kamailio ist Registrar, telrise prüft das Passwort des Pools MOB<Nummer> (gilt für alle Mobilgeräte).
        let mobile = info.mobileAuth.flatMap { ($0.password ?? "").isEmpty ? nil : $0 }
        if let a = mobile ?? info.auth, let pw = a.password, !pw.isEmpty {
            password = pw
            authUser = a.username ?? ""
        }
        if let d = info.deskphone { applyDesk(d) }
        #if os(iOS)
        // Push-Schlüssel (nur ohne CME): neuer Schlüssel ersetzt den alten; kennt telrise keinen oder einen
        // anderen, wird der eigene gelöscht – die App meldet sich dann ohne telrise-enc=1 an (Klartext-Push).
        if let k = info.pushKey, !k.isEmpty {
            // Ohne gültigen Schlüssel kein telrise-enc=1: einen alten nicht stehen lassen
            if !PushSchluessel.speichern(k) { PushSchluessel.loeschen() }
        } else if let id = info.pushKeyID, id == PushSchluessel.id {
            // passt, behalten
        } else if PushSchluessel.vorhanden {
            PushSchluessel.loeschen()
        }
        #endif
        loading = false
        save()
        return before != accountFingerprint
    }

    var isConfigured: Bool { !extensionNumber.isEmpty && !cmeHost.isEmpty && !gatewayHost.isEmpty }

    /// Alles vergessen, was der bisherige Server für die Anmeldung geliefert hat (Serverwechsel)
    func zugangVerwerfen() {
        cmeHost = ""; cmeIP = ""; poolDeviceName = ""
        password = ""; authUser = ""; zweitserver = nil; ausweich = []
        gatewayHost = ""; publicDomain = ""; otherDomains = []
    }

    /// Host für Request-URIs (Anmeldung, Anrufe, Abos): die SIP-Domain
    var sipHost: String { cmeHost }

    var ssidList: [String] {
        localPushSSIDs.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    private static func decode<T: Decodable>(_ data: Data?) -> [T]? {
        guard let data else { return nil }
        return try? JSONDecoder().decode([T].self, from: data)
    }

    /// Stand im Speicher der Kennwörter: nur Änderungen schreiben, und nie „leer“ über einen Wert, der beim Start nur
    /// nicht lesbar war (iPhone vor dem ersten Entsperren)
    private static var geheimStand: [Geheimnis.Art: String] = [:]

    private static func geheimLesen(_ art: Geheimnis.Art) -> String {
        let (wert, _) = Geheimnis.lesen(art)
        geheimStand[art] = wert
        return wert
    }

    private func geheimSchreiben(_ wert: String, _ art: Geheimnis.Art) {
        guard Self.geheimStand[art] != wert else { return }
        if Geheimnis.setzen(wert, fuer: art) { Self.geheimStand[art] = wert }
    }

    #if os(macOS)
    /// Für die Kalender-Erweiterung (Räume der Konferenzbrücken im Apple-Kalender)
    func kalenderZugangAblegen() {
        guard hasTelrise, !deviceLabel.isEmpty, let g = Geheimnis.geraet() else { return }
        KalenderZugang(url: telriseURL, schluessel: appToken, geraet: deviceLabel, geheim: g,
                       zweit: ClientAPI.zweitAngemeldet ? zweitserver?.web : nil).ablegen()
    }
    #endif

    private func save() {
        guard !loading else { return }
        let d = defaults
        d.set(telriseURL, forKey: "cmeWebURL")
        #if os(macOS)
        geheimSchreiben(appToken, .schluessel)
        kalenderZugangAblegen()
        #else
        d.set(appToken, forKey: "appToken")
        #endif
        d.set(voicemailNumber, forKey: "voicemailNumber")
        d.set(provisioningStatus, forKey: "provisioningStatus")
        d.set(extensionNumber, forKey: "extensionNumber")
        d.set(displayName, forKey: "displayName")
        d.set(cmeHost, forKey: "cmeHost")
        d.set(cmeIP, forKey: "cmeIP")
        d.set(poolDeviceName, forKey: "poolDeviceName")
        d.set(deviceLabel, forKey: "deviceLabel")
        geheimSchreiben(password, .kennwort)
        d.set(authUser, forKey: "authUser")
        d.set(gatewayHost, forKey: "gatewayHost")
        d.set(gatewayPort, forKey: "gatewayPort")
        d.set(publicDomain, forKey: "publicDomain")
        d.set(otherDomains, forKey: "otherDomains")
        d.set(ausweich, forKey: "ausweich")
        d.set(zweitserver.flatMap { try? JSONEncoder().encode($0) }, forKey: "zweitserver")
        d.set(transport.rawValue, forKey: "transport")
        d.set(localPushEnabled, forKey: "localPushEnabled")
        d.set(localPushSSIDs, forKey: "localPushSSIDs")
        d.set(relayHost, forKey: "relayHost")
        d.set(relayPort, forKey: "relayPort")
        geheimSchreiben(relaySecret, .relay)
        d.set(try? JSONEncoder().encode(audioCodecs), forKey: "audioCodecs")
        d.set(try? JSONEncoder().encode(videoCodecs), forKey: "videoCodecs")
        d.set(videoEnabled, forKey: "videoEnabled")
        d.set(macMode.rawValue, forKey: "macMode")
        d.set(deskPhoneName, forKey: "deskPhoneName")
        d.set(try? JSONEncoder().encode(deskPhones), forKey: "deskPhones")
        d.set(deskPhoneHost, forKey: "deskPhoneHost")
        d.set(deskPhoneExtension, forKey: "deskPhoneExtension")
        d.set(deskPhoneUser, forKey: "deskPhoneUser")
        geheimSchreiben(deskPhonePassword, .tischtelefon)
        d.set(deskPhoneLine, forKey: "deskPhoneLine")
        d.set(keyAnswer, forKey: "keyAnswer")
        d.set(keyHangup, forKey: "keyHangup")
        d.set(keyHold, forKey: "keyHold")
        d.set(keyDecline, forKey: "keyDecline")
        d.set(keyVoicemail, forKey: "keyVoicemail")
        d.set(deskPhoneNotify, forKey: "deskPhoneNotify")
        d.set(localRecording, forKey: "localRecording")
        d.set(aufnahmeErlaubt, forKey: "aufnahmeErlaubt")
        d.set(konferenzCode, forKey: "konferenzCode")
        d.set(adminTab, forKey: "adminTab")
        d.set(chatTon, forKey: "chatTon")
        d.set(dialpadOutlined, forKey: "dialpadOutlined")
        d.set(audioInputId, forKey: "audioInputId")
        d.set(videoDeviceId, forKey: "videoDeviceId")
        d.set(audioOutputId, forKey: "audioOutputId")
        #if os(iOS)
        // Codec-Schalter der Einstellungen-App mitführen
        for c in audioCodecs { if let k = Self.codecSwitches[c.mime] { d.set(c.enabled, forKey: k) } }
        // Für die Local-Push-Extension (nur Diagnose) auch in die App-Group spiegeln
        let g = UserDefaults(suiteName: SharedConfig.appGroup)
        g?.set(relayHost, forKey: "relayHost"); g?.set(relayPort, forKey: "relayPort")
        #endif
    }
}
