import Foundation
import os

/// Schnittstelle zu telrise (phoneapp.py, /client/v1/...).
/// Anmeldung mit dem App-Schlüssel aus telrise (Tab Softphone).
enum ClientAPI {
    struct Info: Decodable {
        struct Gateway: Decodable {
            var host: String; var port: Int; var transport: String
            /// SIP_PUBLIC_DOMAIN und der TCP-Port von Kamailio für Anrufe von draußen (fehlt bei älterem telrise)
            var domain: String?; var ext_port: Int?
            /// SIP_PUBLIC_DOMAIN und weitere Domains (Aliasse), die Kamailio annimmt
            var domains: [String]?
            /// Rand-Proxys: dieselbe Anlage, wenn host nicht antwortet (gleicher Port, Zertifikat von host)
            var ausweich: [String]?
        }
        /// Redundanz: [Hauptserver, Zweitserver]; domain = SIP-Domain dieses Servers, web = telrise dort
        struct Server: Codable, Equatable, Sendable {
            var host: String; var port: Int; var domain: String; var web: String
            /// Anmeldung über TLS möglich: name = Name im Zertifikat, tls_port (fehlt bei älterem telrise: TCP wie bisher)
            var tls: Bool?; var name: String?; var tls_port: Int?
            var mitTLS: Bool { tls == true && !(name ?? "").isEmpty }
            /// Ziel der SIP-Anmeldung: mit TLS der Name aus dem Zertifikat, sonst die Adresse im eigenen Netz
            var sipHost: String { mitTLS ? name ?? host : host }
            var sipPort: Int { mitTLS ? tls_port ?? 5061 : port }
        }
        struct LocalPush: Decodable { var host: String; var port: Int; var secret: String; var ssids: [String] }
        /// erlaubt: vom Administrator (fehlt bei älteren Servern: erlaubt)
        struct Recording: Decodable { var available: Bool; var mode: String; var erlaubt: Bool? }
        /// SIP-Zugangsdaten des Pools (CME verlangt sie von Soft-Clients); leer, wenn telrise keine kennt
        struct Auth: Decodable { var username: String?; var password: String? }
        /// Zugang für die Tischtelefon-Steuerung (CGI/Execute) – Telrise beantwortet die Authentication URL – und die
        /// Telefone, an denen die eigene Nummer hängt (fehlt bei älteren Servern)
        struct DeskAuth: Decodable { var user: String?; var password: String?; var telefone: [DeskPhone]? }
        var ext: String
        /// Nummer des Geräts in telrise (leer, wenn telrise das Gerät nicht kennt)
        var number: String?
        var deviceName: String
        var cmeHost: String
        var gateway: Gateway
        var localpush: LocalPush
        var voicemail: String
        var recording: Recording
        var auth: Auth?
        /// iPhone/iPad (Anmeldung über das Push-Gateway): Zugang des Pools MOB<Nummer>, gilt für alle Mobilgeräte
        var mobileAuth: Auth?
        var deskphone: DeskAuth?
        /// IP der CME (From beim Halten)
        var cmeIP: String?
        /// Schlüssel für verschlüsselte Anrufer-Angaben im Push (nur ohne CME, nur über TLS); Base64 von 32 Byte
        var pushKey: String?
        /// Erste 8 Hex-Zeichen von SHA-256 des Schlüssels in telrise – passt er nicht zum eigenen: löschen
        var pushKeyID: String?
        /// Chat intern eingeschaltet (fehlt bei älterem telrise: aus)
        var chat: Bool?
        /// Code „Konferenz“ (gehaltene Gespräche zusammenschalten, *3); leer oder fehlt: gibt es nicht
        var konferenz: String?
        /// Klingelton, den der Benutzer in Telrise für diese Nummer gewählt hat (leer: Ton der App)
        struct Klingelton: Decodable { var name: String?; var id: String? }
        var klingelton: Klingelton?
        /// Admin-Tab für dieses Gerät freigeschaltet (fehlt: nein)
        var admin: Bool?
        /// Nur mit gekoppeltem zweiten Server
        var server: [Server]?
        /// https-Adresse von telrise (leer: keine, fehlt bei älteren Servern)
        var web: String?

        enum CodingKeys: String, CodingKey {
            case ext, number, gateway, localpush, voicemail, recording, auth, deskphone
            case deviceName = "device_name"
            case cmeIP = "cme_ip"
            case mobileAuth = "mobile_auth"
            case cmeHost = "cme_host"
            case pushKey = "push_key"
            case pushKeyID = "push_key_id"
            case chat, server, konferenz, klingelton, admin, web
        }
    }

    /// Tischtelefon mit der eigenen Nummer: Name aus der Konfiguration, Adresse der Anmeldung, Leitungstaste der Nummer
    struct DeskPhone: Codable, Equatable, Identifiable, Sendable {
        var name: String
        var modell: String
        var adresse: String
        var leitung: Int
        var id: String { name }
    }

    /// Laufendes externes Gespräch beim telrise-recorder.
    struct RecCall: Decodable, Identifiable, Equatable {
        var id: String
        var other: String
        var recording: Bool
        var start: Double
    }

    enum APIError: LocalizedError {
        case notConfigured, http(Int, String), invalid
        var errorDescription: String? {
            switch self {
            case .notConfigured: return L("telrise-Adresse oder App-Schlüssel fehlt")
            case .http(401, _): return L("App-Schlüssel falsch (telrise → Softphone)")
            case .http(let c, let m): return m.isEmpty ? "telrise: HTTP \(c)" : Sprache.meldung(m)
            case .invalid: return L("Unerwartete Antwort von telrise")
            }
        }
    }

    private struct CallsResponse: Decodable { var calls: [RecCall] }
    private struct ErrorResponse: Decodable { var error: String? }

    private static let session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 6
        cfg.httpCookieStorage = nil
        cfg.waitsForConnectivity = false
        return URLSession(configuration: cfg)
    }()

    static func request(_ path: String, query: [String: String] = [:], method: String = "GET",
                                body: [String: Any]? = nil) throws -> URLRequest {
        let s = PhoneSettings.shared
        var base = s.telriseURL.trimmingCharacters(in: .whitespaces)
        guard !base.isEmpty, !s.appToken.isEmpty else { throw APIError.notConfigured }
        if !base.lowercased().hasPrefix("http") { base = "https://" + base }
        while base.hasSuffix("/") { base.removeLast() }
        guard var comp = URLComponents(string: base + path) else { throw APIError.notConfigured }
        // telrise prüft bei jeder Anfrage, dass die Nummer zu diesem Gerät gehört: Gerätename immer mitschicken
        var query = query
        let geraet = s.deviceLabel.trimmingCharacters(in: .whitespaces)
        if query["device"] == nil, !geraet.isEmpty, path.hasPrefix("/client/v1/") { query["device"] = geraet }
        if !query.isEmpty { comp.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) } }
        guard let url = comp.url else { throw APIError.notConfigured }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("Bearer \(s.appToken)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        // bindet das Gerät in telrise an diese App: das SIP-Kennwort bekommt sonst niemand
        if let g = Geheimnis.geraet() { req.setValue(g, forHTTPHeaderField: "X-Telrise-Geheim") }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        return req
    }

    /// Unterwegs ohne VPN ist die interne telrise-Adresse nicht erreichbar (öffentlich zeigt der Name woanders hin:
    /// „TLS error“). Dann über den Gateway-Namen: Traefik gibt dort nur /client/v1/ frei. Der zuletzt erfolgreiche
    /// Weg wird zuerst versucht.
    private static let viaGateway = OSAllocatedUnfairLock(initialState: false)
    private static let fallbackErrors: Set<URLError.Code> = [
        .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
        .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid, .cannotFindHost, .cannotConnectToHost,
        .timedOut, .dnsLookupFailed, .networkConnectionLost, .appTransportSecurityRequiresSecureConnection]

    /// Neuer Server (QR-Code/Link): den gemerkten Weg über das alte Gateway vergessen, sonst fragt die App zuerst
    /// dort und bekommt 401 („App-Schlüssel falsch“), ohne die neue Adresse je zu versuchen (Umzug 18.12.).
    static func wegVergessen() {
        viaGateway.withLock { $0 = false }
    }

    private static func gatewayURL(_ url: URL?) -> URL? {
        let gw = PhoneSettings.shared.gatewayHost.trimmingCharacters(in: .whitespaces)
        guard let url, !gw.isEmpty, var c = URLComponents(url: url, resolvingAgainstBaseURL: false),
              c.host?.lowercased() != gw.lowercased() else { return nil }
        c.scheme = "https"; c.host = gw; c.port = nil
        return c.url
    }

    /// telrise auf dem Zweitserver. Nur wenn die App dort gerade angemeldet ist: Die Adresse ist eine private, in
    /// einem fremden Netz könnte dort jemand anders antworten und bekäme sonst den App-Schlüssel.
    private static func zweitURL(_ url: URL?) -> URL? {
        guard zweit.withLock({ $0.angemeldet }), let z = PhoneSettings.shared.zweitserver,
              let url, var c = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let w = URLComponents(string: z.web), let host = w.host, host != c.host else { return nil }
        c.scheme = w.scheme; c.host = host; c.port = w.port
        return c.url
    }

    /// Vom SIPManager: am Zweitserver angemeldet, Hauptserver ausgefallen (dann zuerst den Zweitserver fragen)
    private static let zweit = OSAllocatedUnfairLock(initialState: (angemeldet: false, zuerst: false))
    static func zweitserver(angemeldet: Bool, zuerst: Bool) {
        let neu = zweit.withLock { z in defer { z = (angemeldet, zuerst) }; return z.angemeldet != angemeldet }
        #if os(macOS)
        if neu { Task { @MainActor in PhoneSettings.shared.kalenderZugangAblegen() } }
        #else
        _ = neu
        #endif
    }
    static var zweitAngemeldet: Bool { zweit.withLock { $0.angemeldet } }

    private static func send(_ req: URLRequest, on s: URLSession = session) async throws -> (Data, URLResponse) {
        let alt = gatewayURL(req.url), z = zweitURL(req.url)
        var wege = [req.url, alt].compactMap { $0 }
        if alt != nil, viaGateway.withLock({ $0 }) { wege.reverse() }
        if let z { wege.insert(z, at: zweit.withLock { $0.zuerst } ? 0 : wege.count) }
        var erster: URLError?
        for (i, url) in wege.enumerated() {
            var r = req
            r.url = url
            do {
                let antwort = try await s.data(for: r)
                if alt != nil, url != z { viaGateway.withLock { $0 = url == alt } }
                return antwort
            } catch let e as URLError where fallbackErrors.contains(e.code) && i + 1 < wege.count {
                if erster == nil { erster = e }
            } catch {
                // die Ursache nennen, nicht den ebenfalls gescheiterten Ausweichweg
                if let erster, erster.code == .appTransportSecurityRequiresSecureConnection { throw erster }
                throw error
            }
        }
        throw erster ?? URLError(.cannotConnectToHost)
    }

    static func load<T: Decodable>(_ req: URLRequest, as: T.Type) async throws -> T {
        let (data, resp) = try await send(req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard code == 200 else {
            let msg = (try? JSONDecoder().decode(ErrorResponse.self, from: data))?.error ?? ""
            throw APIError.http(code, msg)
        }
        do { return try JSONDecoder().decode(T.self, from: data) } catch { throw APIError.invalid }
    }

    static func info(ext: String, device: String = "") async throws -> Info {
        var q = ["ext": ext]
        if !device.isEmpty { q["device"] = device; q["follow"] = "1" }   // Nummer in telrise geändert: übernehmen
        q["tls"] = "1"   // über TLS zum Gateway (Kamailio), auch von unterwegs ohne VPN; der Mac ebenso
        #if os(iOS)
        q["instance"] = SIPManager.sipInstanceUUID   // ordnet den Push-Schlüssel diesem Gerät zu (+sip.instance)
        #endif
        return try await load(try request("/client/v1/info", query: q), as: Info.self)
    }

    /// Antwortet telrise unter dieser https-Adresse diesem Gerät? Nur dort gefragt, ohne Ausweichweg über das Gateway.
    static func antwortet(_ adresse: String, ext: String, device: String) async -> Bool {
        guard let ziel = URLComponents(string: adresse), ziel.scheme?.lowercased() == "https", !(ziel.host ?? "").isEmpty,
              var req = try? request("/client/v1/info", query: ["ext": ext, "device": device, "follow": "1", "tls": "1"]),
              let query = req.url.flatMap({ URLComponents(url: $0, resolvingAgainstBaseURL: false) })?.percentEncodedQuery
        else { return false }
        var c = ziel
        while c.path.hasSuffix("/") { c.path.removeLast() }
        c.path += "/client/v1/info"
        c.percentEncodedQuery = query
        guard let url = c.url else { return false }
        req.url = url
        guard let (data, resp) = try? await session.data(for: req), (resp as? HTTPURLResponse)?.statusCode == 200,
              resp.url?.scheme?.lowercased() == "https" else { return false }
        return (try? JSONDecoder().decode(Info.self, from: data)) != nil
    }

    /// Tischtelefone der Nummer samt Zugang (Telefonsteuerung)
    static func telefone(ext: String) async throws -> Info.DeskAuth {
        try await load(try request("/client/v1/telefone", query: ["ext": ext]), as: Info.DeskAuth.self)
    }

    /// Ereignis der Nebenstelle (Mac: Long-Poll), z.B. „jemand wartet in der Lobby“ eines Jitsi-Raums
    struct AppEvent: Decodable, Sendable {
        var id: Int
        var type: String
        var room: String?
        var name: String?
        var url: String?
        // type "held"/"heldEnd": auf einem anderen Gerät gehaltenes Gespräch (Übernehmen per Replaces)
        var callId: String?
        var localTag: String?
        var remoteTag: String?
        var remoteURI: String?
        var remoteName: String?
        var holder: String?
    }
    /// `praesenz`: aktueller Stand der Besetztanzeige (fehlt bei älterem telrise)
    struct EventsResponse: Decodable, Sendable { var events: [AppEvent]; var last: Int; var praesenz: Int? }

    private static let pollSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 40   // telrise hält die Anfrage bis zu 25 s offen
        cfg.httpCookieStorage = nil
        cfg.waitsForConnectivity = false
        return URLSession(configuration: cfg)
    }()

    /// Neue Ereignisse seit `since` (0: nur den aktuellen Stand holen); wartet serverseitig bis zu `wait` s.
    /// Mit `praesenz` (letzter bekannter Stand) endet das Warten auch bei Änderungen der Besetztanzeige.
    static func events(ext: String, since: Int, wait: Int = 25, praesenz: Int? = nil) async throws -> EventsResponse {
        var q = ["ext": ext, "since": String(since), "wait": String(wait)]
        if let praesenz { q["praesenz"] = String(praesenz) }
        let req = try request("/client/v1/events", query: q)
        let (data, resp) = try await send(req, on: pollSession)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard code == 200 else { throw APIError.http(code, "") }
        do { return try JSONDecoder().decode(EventsResponse.self, from: data) } catch { throw APIError.invalid }
    }

    // MARK: Besetztanzeige „Kollegen“

    static func praesenz(ext: String) async throws -> PraesenzAntwort {
        try await load(try request("/client/v1/praesenz", query: ["ext": ext]), as: PraesenzAntwort.self)
    }

    /// 409: vom Administrator festgelegt
    static func setUnsichtbar(ext: String, an: Bool) async throws {
        _ = try await load(try request("/client/v1/praesenz/unsichtbar", method: "PUT",
                                       body: ["ext": ext, "an": an]), as: ErrorResponse.self)
    }

    static func setAuswahl(ext: String, aus: [String], reihenfolge: [String]) async throws {
        _ = try await load(try request("/client/v1/praesenz/auswahl", method: "PUT",
                                       body: ["ext": ext, "aus": aus, "reihenfolge": reihenfolge]),
                           as: ErrorResponse.self)
    }

    /// werte: nummer + gruppe (leer = keine), gruppe + name (leer = auflösen) oder gruppen (Reihenfolge)
    static func setGruppe(ext: String, werte: [String: Any]) async throws {
        _ = try await load(try request("/client/v1/praesenz/gruppe", method: "PUT",
                                       body: werte.merging(["ext": ext]) { $1 }), as: ErrorResponse.self)
    }

    // MARK: Rufumleitung (Umleitung.swift)

    static func umleitung(ext: String) async throws -> UmleitungStand {
        try await load(try request("/client/v1/umleitung", query: ["ext": ext]), as: UmleitungStand.self)
    }

    /// werte: nur das Geänderte aus immer, keine, sekunden
    static func setUmleitung(ext: String, werte: [String: Any]) async throws -> UmleitungStand {
        let geraet = PhoneSettings.shared.deviceLabel.trimmingCharacters(in: .whitespaces)
        return try await load(try request("/client/v1/umleitung", method: "PUT",
                                          body: werte.merging(["ext": ext, "device": geraet, "sprache": Sprache.aktiv]) { $1 }),
                              as: UmleitungStand.self)
    }

    static func calls(ext: String) async throws -> [RecCall] {
        try await load(try request("/client/v1/calls", query: ["ext": ext]), as: CallsResponse.self).calls
    }

    /// Normaler APNs-Token der App (Mitteilungen wie „gehalten – übernehmen“). env: "prod" (TestFlight/App Store)
    /// oder "sandbox" (aus Xcode installiert).
    static func registerPush(device: String, token: String, env: String) async throws {
        _ = try await load(try request("/client/v1/push", method: "POST",
                                       body: ["device": device, "token": token, "env": env, "bundle": SharedConfig.bundleId,
                                              "sprache": Sprache.aktiv]),
                           as: ErrorResponse.self)
    }

    /// Gespräch gehalten (mit Dialog-Daten für „Übernehmen“ auf den anderen Apps) bzw. nicht mehr gehalten
    static func reportHeld(device: String, held: Bool, callId: String, localTag: String, remoteTag: String,
                           remoteURI: String, remoteName: String) async throws {
        _ = try await load(try request("/client/v1/held", method: "POST",
                                       body: ["device": device, "held": held ? "1" : "0", "callId": callId,
                                              "localTag": localTag, "remoteTag": remoteTag,
                                              "remoteURI": remoteURI, "remoteName": remoteName]),
                           as: ErrorResponse.self)
    }

    // MARK: Voicemail und Gesprächsaufnahmen (telrise: Postfach bzw. Aufnahmen der Nebenstelle)

    struct VoicemailMessage: Decodable {
        var box: String, folder: String, file: String, time: Int, duration: Int
        var caller: String, callerName: String, isNew: Bool
        /// Nachricht mit Bild (fehlt bei älterem telrise und mit CME)
        var video: Bool? = nil
        enum CodingKeys: String, CodingKey {
            case box, folder, file, time, duration, caller, video, callerName = "caller_name", isNew = "new"
        }
    }
    private struct VoicemailResponse: Decodable { var messages: [VoicemailMessage] }

    struct ServerRecording: Decodable {
        var id: String, start: Double, duration: Double, direction: String, external: String
        var transcript: String, name: String
        private struct Party: Decodable { var number: String?; var name: String? }
        enum CodingKeys: String, CodingKey { case id, start, duration, direction, external, transcript, parties }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            start = (try? c.decode(Double.self, forKey: .start)) ?? 0
            duration = (try? c.decode(Double.self, forKey: .duration)) ?? 0
            direction = (try? c.decode(String.self, forKey: .direction)) ?? ""
            external = (try? c.decode(String.self, forKey: .external)) ?? ""
            transcript = (try? c.decode(String.self, forKey: .transcript)) ?? ""
            let parties = (try? c.decode([Party].self, forKey: .parties)) ?? []
            let ext = external
            name = parties.first { $0.number == ext }?.name ?? ""
        }
    }
    private struct RecordingsResponse: Decodable { var recordings: [ServerRecording] }

    static func voicemail(ext: String) async throws -> [VoicemailMessage] {
        try await load(try request("/client/v1/voicemail", query: ["ext": ext]), as: VoicemailResponse.self).messages
    }

    static func voicemailAudio(ext: String, _ m: VoicemailMessage) async throws -> Data {
        try await raw(try request("/client/v1/voicemail/\(m.box)/\(m.folder)/\(m.file)/audio", query: ["ext": ext]))
    }

    /// MP4 einer Videonachricht
    static func voicemailVideo(ext: String, _ m: VoicemailMessage) async throws -> Data {
        try await raw(try request("/client/v1/voicemail/\(m.box)/\(m.folder)/\(m.file)/video", query: ["ext": ext]))
    }

    static func setVoicemailHeard(ext: String, _ m: VoicemailMessage, heard: Bool) async throws {
        _ = try await load(try request("/client/v1/voicemail/\(m.box)/\(m.folder)/\(m.file)", method: "POST",
                                       body: ["ext": ext, "heard": heard]), as: ErrorResponse.self)
    }

    static func deleteVoicemail(ext: String, _ m: VoicemailMessage) async throws {
        _ = try await load(try request("/client/v1/voicemail/\(m.box)/\(m.folder)/\(m.file)", query: ["ext": ext],
                                       method: "DELETE"), as: ErrorResponse.self)
    }

    static func recordings(ext: String) async throws -> [ServerRecording] {
        try await load(try request("/client/v1/recordings", query: ["ext": ext]), as: RecordingsResponse.self).recordings
    }

    static func recordingAudio(ext: String, id: String) async throws -> Data {
        try await raw(try request("/client/v1/recordings/\(id)/audio", query: ["ext": ext]))
    }

    static func klingelton(ext: String) async throws -> Data {
        try await raw(try request("/client/v1/klingelton", query: ["ext": ext]))
    }

    static func deleteRecording(ext: String, id: String) async throws {
        _ = try await load(try request("/client/v1/recordings/\(id)", query: ["ext": ext], method: "DELETE"),
                           as: ErrorResponse.self)
    }

    /// Audiodatei laden (längere Zeit als die übrigen Anfragen erlaubt)
    private static func raw(_ req: URLRequest) async throws -> Data {
        var r = req
        r.timeoutInterval = 60
        let (data, resp) = try await send(r)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard code == 200 else {
            let msg = (try? JSONDecoder().decode(ErrorResponse.self, from: data))?.error ?? ""
            throw APIError.http(code, msg)
        }
        return data
    }

    static func setRecording(id: String, ext: String, on: Bool) async throws {
        _ = try await load(try request("/client/v1/calls/\(id)", method: "POST", body: ["ext": ext, "on": on]),
                           as: ErrorResponse.self)
    }
}

/// Holt die Einstellungen aus telrise und meldet die App bei Änderungen neu an.
@MainActor
enum Provisioning {
    private static var running = false
    /// Während eines Abrufs kam „anmelden“ mit neuen Angaben: dessen Antwort verwerfen und danach neu holen
    private static var nochmal = false
    /// Neuanmeldung verlangt, aber der Abruf gelang noch nicht: beim nächsten erfolgreichen nachholen
    private static var ausstehend = false
    /// telrise-Adresse, von der die jetzigen Einstellungen stammen
    private static let quelleKey = "provisionedFrom"

    /// Nach geänderten Angaben (Adresse, Schlüssel, Nummer, Gerätename): erst von telrise holen, dann anmelden.
    /// Scheitert der Abruf, nennt provisioningStatus den Grund; die alte Anmeldung bleibt nur beim selben Server.
    static func anmelden() {
        let s = PhoneSettings.shared
        // Anderer Server (oder unbekannt, woher die Daten stammen): Registrar, Anmeldename und Kennwort des alten
        // verwerfen und dort abmelden. Sonst meldete sich die App nach einem gescheiterten Abruf weiter damit an.
        if s.hasTelrise, UserDefaults.standard.string(forKey: quelleKey) != s.telriseURL {
            s.zugangVerwerfen()
            ClientAPI.wegVergessen()
            SIPManager.shared.log(L("Anderer Server – alte Zugangsdaten verworfen"))
            SIPManager.shared.applyAccount()
        }
        s.provisioningStatus = L("Wird von telrise geholt …")
        refresh(forceApply: true)
    }

    private static func text(_ error: Error) -> String {
        if (error as? URLError)?.code == .appTransportSecurityRequiresSecureConnection {
            return L("Über http geht nur die IP-Adresse des Servers, kein Name. Bitte z. B. http://192.168.10.10:8080 eintragen.")
        }
        return "telrise: \(error.localizedDescription)"
    }

    /// forceApply: Konto auch dann neu anmelden, wenn telrise nichts Neues liefert (Einrichtungs-Link: andere Nummer)
    static func refresh(forceApply: Bool = false) {
        let s = PhoneSettings.shared
        guard s.hasTelrise, !s.extensionNumber.isEmpty else { return }
        if forceApply { ausstehend = true }
        if running { nochmal = nochmal || forceApply; return }
        running = true
        Task { @MainActor in
            defer {
                running = false
                if nochmal { nochmal = false; refresh(forceApply: true) }
            }
            let quelle = s.telriseURL
            do {
                let info = try await ClientAPI.info(ext: s.extensionNumber, device: s.deviceLabel)
                if nochmal { return }
                UserDefaults.standard.set(quelle, forKey: quelleKey)
                #if os(iOS)
                let hatteSchluessel = PushSchluessel.vorhanden
                #endif
                let changed = s.apply(info: info)
                ChatModell.shared.setAn(info.chat == true)
                Klingelton.abgleichen(info, ext: s.extensionNumber)
                #if os(iOS)
                let hatSchluessel = PushSchluessel.vorhanden
                if !(info.pushKey ?? "").isEmpty && !hatSchluessel {
                    SIPManager.shared.log(L("Push-Schlüssel nicht gespeichert"))
                } else if hatSchluessel != hatteSchluessel {
                    SIPManager.shared.log(hatSchluessel ? L("Push-Schlüssel erhalten (Anrufer verschlüsselt)")
                                                        : L("Push-Schlüssel gelöscht (telrise kennt ihn nicht mehr)"))
                }
                HeldCallNotifications.shared.sendToken()
                #endif
                s.provisioningStatus = L("Von telrise übernommen (\(Date().formatted(date: .omitted, time: .shortened)))")
                let ohneZugang = (info.mobileAuth?.password ?? "").isEmpty
                if ohneZugang {
                    // Über das Push-Gateway braucht jedes Gerät einen eigenen Namen in telrise
                    s.provisioningStatus = s.deviceLabel.isEmpty
                        ? L("Gerätename fehlt – das Gerät in telrise anlegen (Tab Anlage bzw. Softphone) und den Namen hier eintragen")
                        : L("\(s.deviceLabel) gibt es in telrise nicht als App (Tab Anlage bzw. Softphone) – nicht angemeldet")
                }
                SIPManager.shared.log(L("telrise: Einstellungen übernommen, Gateway \(info.gateway.host):\(String(info.gateway.port))"))
                // Ohne Zugang dieses Geräts nicht mit den alten Daten anmelden (gäbe nur „unauthorized“)
                if ohneZugang && (info.auth?.password ?? "").isEmpty {
                    SIPManager.shared.log(s.provisioningStatus)
                } else if (changed || ausstehend) && !SIPManager.shared.calls.isEmpty {
                    // Ein neues Konto bräche das Gespräch ab: erst danach
                    ausstehend = true
                    SIPManager.shared.nachGespraech = { refresh() }
                } else if changed || ausstehend {
                    ausstehend = false
                    SIPManager.shared.applyAccount()
                }
                #if os(iOS)
                LocalPushController.shared.apply()
                #endif
                // Noch mit http://<IP> eingerichtet: auf die https-Adresse der Anlage umstellen, sobald sie antwortet
                if let neu = info.web, neu != quelle, quelle.lowercased().hasPrefix("http://"),
                   await ClientAPI.antwortet(neu, ext: s.extensionNumber, device: s.deviceLabel),
                   !nochmal, s.telriseURL == quelle {
                    UserDefaults.standard.set(neu, forKey: quelleKey)      // derselbe Server, die Zugangsdaten bleiben
                    s.telriseURL = neu
                    SIPManager.shared.log(L("telrise-Adresse umgestellt auf \(neu)"))
                }
            } catch {
                if nochmal { return }
                s.provisioningStatus = text(error)
                SIPManager.shared.log(s.provisioningStatus)
            }
        }
    }
}
