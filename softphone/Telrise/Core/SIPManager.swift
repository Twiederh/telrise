import Foundation
import os
import Combine
import AVFoundation
import Network
import TELRISESIP
#if canImport(UIKit)
import UIKit
import PushKit
typealias PlatformView = UIView
#else
import AppKit
typealias PlatformView = NSView
#endif

/// SIP-Schicht der Apps (iOS und Mac) über baresip (TELRISESIP.xcframework, C-Schicht `telrisesip`).
/// baresip läuft in einem eigenen Thread; seine Ereignisse kommen per DispatchQueue.main hier an.
/// iOS: PushKit (VoIP-Push über Kamailio/push-relay), CallKit, SRTP über das Gateway.
/// Mac: über Kamailio, ohne Gateway direkt an der CME; Rufton selbst.
@MainActor
final class SIPManager: ObservableObject {
    static let shared = SIPManager()

    enum RegistrationStatus: Equatable {
        case none, progress, ok, failed(String), cleared, doNotDisturb
        /// Hauptserver nicht erreichbar, telefoniert wird über den Zweitserver (Redundanz)
        case zweitserver
        var kannTelefonieren: Bool { self == .ok || self == .zweitserver }
        var label: String {
            switch self {
            case .none: return L("Nicht angemeldet")
            case .progress: return L("Anmeldung läuft …")
            case .ok: return L("Angemeldet")
            case .zweitserver: return L("Angemeldet am Zweitserver")
            case .failed(let m): return L("Fehler: \(m)")
            case .cleared: return L("Abgemeldet")
            case .doNotDisturb: return L("Nicht stören – abgemeldet")
            }
        }
    }

    /// Zustände wie bei liblinphone (gleiche Namen, damit die Oberfläche unverändert bleibt)
    enum CallState: String {
        case Idle, IncomingReceived, PushIncomingReceived, IncomingEarlyMedia, EarlyUpdating, EarlyUpdatedByRemote
        case OutgoingInit, OutgoingProgress, OutgoingRinging, OutgoingEarlyMedia
        case Connected, StreamsRunning, Pausing, Paused, PausedByRemote, Resuming, Updating, UpdatedByRemote
        case End, Error, Released
    }

    struct CallInfo: Identifiable, Equatable {
        let id: String            // SIP Call-ID
        var remote: String
        var displayName: String
        var state: CallState
        var isIncoming: Bool
        var hasVideo: Bool
        /// Unsere Kamera sendet (false, wenn nur die Gegenstelle Bild schickt)
        var sendsVideo = false
        var isPaused: Bool
        var audioCodec: String
        var videoCodec: String
        var duration: Int
        var isRecording: Bool
        var mediaDetails: [String] = []
        var isEstablished: Bool {
            switch state {
            case .Connected, .StreamsRunning, .Pausing, .Paused, .PausedByRemote, .Resuming, .Updating, .UpdatedByRemote:
                return true
            default: return false
            }
        }
    }

    struct AudioDevice: Identifiable, Hashable {
        let id: String            // Gerätename wie bei CoreAudio (baresip sucht danach)
        let canRecord: Bool
        let canPlay: Bool
    }

    @Published private(set) var registration: RegistrationStatus = .none
    @Published private(set) var calls: [CallInfo] = []
    /// „Nicht stören“: Konto ohne Anmeldung (regint 0). Kamailio hat dann keinen Contact dieses Geräts, es kommen
    /// weder Push noch INVITE. Selbst anrufen und Gehaltenes übernehmen geht weiter.
    @Published private(set) var doNotDisturb = UserDefaults.standard.bool(forKey: "doNotDisturb")
    /// Während eines Gesprächs umgeschaltet: Konto erst danach neu setzen (das Entfernen beendet Gespräche)
    private var applyAfterCalls = false
    /// Abmeldung steht noch aus: erst über eine frische Verbindung anmelden, dann abmelden. Nötig, wenn das Gerät beim
    /// Einschalten nicht angemeldet war, und auf iOS immer: Nach dem Aufwachen ist die alte Verbindung oft tot, ohne
    /// dass baresip es merkt. Die Abmeldung ging dann verloren, die Anmeldung (bis zu 7 Tage gültig) blieb bei
    /// Kamailio stehen, und das Gerät klingelte per Push weiter (13.12.). Gespeichert, falls iOS die App vorher beendet.
    private var signOffPending = UserDefaults.standard.bool(forKey: "signOffPending") {
        didSet { UserDefaults.standard.set(signOffPending, forKey: "signOffPending") }
    }
    private var registerZero: Bool { doNotDisturb && !signOffPending }
    @Published private(set) var micMuted = false
    @Published private(set) var speakerOn = false
    @Published private(set) var voipToken: String?
    @Published private(set) var lastLog: [String] = []

    private let settings = PhoneSettings.shared
    private var callStateHandlers: [(CallInfo, CallState) -> Void] = []
    private var durationTimer: Timer?
    private var started = false
    private var pathMonitor: NWPathMonitor?
    private var lastPath = ""

    func addCallStateHandler(_ handler: @escaping (CallInfo, CallState) -> Void) {
        callStateHandlers.append(handler)
    }

    private init() {}

    // MARK: - Start

    /// User-Agent "Telrise Softphone/<Build>" (telrise zeigt den Build an)
    private static let software = "Telrise Softphone/" + ((Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String) ?? "?")

    #if os(iOS)
    private static let audioModule = "audiounit"
    #else
    private static let audioModule = "coreaudio"
    #endif

    private var baresipConfig: String {
        // dns_getaddrinfo: Namen über den Resolver des Systems. baresips eigene DNS-UDP-Sockets legt es nur einmal an,
        // iOS macht sie im Ruhezustand unbrauchbar – nach dem Push scheiterte jede Anmeldung mit „Broken pipe“.
        let m = Self.audioModule
        let out = settings.audioOutputId.isEmpty ? "default" : settings.audioOutputId
        let inp = settings.audioInputId.isEmpty ? "default" : settings.audioInputId
        return """
        sip_listen 0.0.0.0:0
        filter_registrar udp,tcp,tls
        dns_getaddrinfo yes
        audio_player \(m),\(out)
        audio_source \(m),\(inp)
        audio_alert \(m),\(out)
        rtp_ports 30000-30999
        rtp_timeout 60
        video_source telrisecam,\(Self.cameraId(settings.videoDeviceId))
        video_display telrisedisp,app
        video_size 1280x720
        video_fps 30
        videnc_format nv12
        video_bitrate \(Self.videoBitrate)
        opus_bitrate 32000
        opus_stereo no
        opus_sprop_stereo no
        \(Self.tlsConfig)
        """
    }

    /// Mac im LAN: 4 Mbit/s (mit 1,5 Mbit/s sah das Bild auf großen Gegenstellen wie dem Webex Board 55 grob aus).
    /// iOS bleibt bei 1,5 Mbit/s (Mobilfunk).
    #if os(macOS)
    static let videoBitrate = 4_000_000
    #else
    static let videoBitrate = 1_500_000
    #endif

    /// TLS zum Gateway: Zertifikat gegen die mitgelieferten Wurzelzertifikate (cacert.pem, Mozilla-Liste aus macOS)
    /// und den Namen des Gateways prüfen
    private static var tlsConfig: String {
        if let ca = Bundle.main.path(forResource: "cacert", ofType: "pem") {
            return "sip_cafile \(ca)\nsip_verify_server yes"
        }
        return "sip_verify_server yes"      // ohne Liste kein TLS, statt ungeprüft
    }

    func start() {
        guard !started else { return }
        #if os(iOS)
        configureAudioSession()
        #endif
        let err = telrisesip_start(Self.software, baresipConfig, "g711,libg722,opus,srtp,\(Self.audioModule)", telrisesipCallback, nil)
        guard err == 0 else { log(L("baresip-Start fehlgeschlagen: \(Self.errText(err))")); return }
        started = true
        _ = telrisesip_set_trace(true)
        VideoRenderer.shared.install()
        // Feste Geräte-ID (+sip.instance): Kamailio ersetzt damit die vorige Anmeldung dieses Geräts, statt nach
        // jedem Aufwachen (neue TCP-Verbindung, neuer Port) einen weiteren Contact zu speichern. Der Mac braucht sie
        // für RFC 5626 (sipnat=outbound) über Kamailio.
        _ = telrisesip_set_instance(Self.sipInstanceUUID)
        #if os(iOS)
        // Nach einem Start durch den VoIP-Push kommt das Token erst später – bis dahin das zuletzt bekannte
        if voipToken == nil { voipToken = UserDefaults.standard.string(forKey: Self.voipTokenKey) }
        startPushKit()
        #endif
        log(L("Telrise Softphone \(BuildInfo.text), baresip gestartet"))
        startPathMonitor()
        applyAccount()
    }

    /// Netzwechsel (WLAN, VPN): Transporte neu aufbauen und neu anmelden
    private func startPathMonitor() {
        let m = NWPathMonitor()
        m.pathUpdateHandler = { path in
            let key = path.availableInterfaces.map(\.name).joined(separator: ",") + "|\(path.status)"
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    let sip = SIPManager.shared
                    guard sip.started, key != sip.lastPath else { return }
                    let first = sip.lastPath.isEmpty
                    sip.lastPath = key
                    if !first, path.status == .satisfied {
                        sip.log(L("Netz geändert (\(key)) – Transporte neu"))
                        sip.zweitVergessen()
                        _ = telrisesip_network_changed()
                        sip.wegPruefen()
                    }
                }
            }
        }
        m.start(queue: .global(qos: .utility))
        pathMonitor = m
    }

    // MARK: - Konto

    private var connectRetry: DispatchWorkItem?
    private var connectFailures = 0     // Verbindungsfehler in Folge (für den Abstand der Wiederholung)
    private var applyGeneration = 0
    private var accountActive = false

    func applyAccount() {
        guard started else { start(); return }
        applyGeneration += 1
        let generation = applyGeneration
        connectRetry?.cancel(); connectRetry = nil
        let wasRegistered = accountActive && (registration == .ok || registration == .zweitserver || registration == .progress)
        registration = .none
        #if os(iOS)
        // Ab- und Anmeldung über eine frische Verbindung, über die alte kam nach dem Ruhezustand „Broken pipe“
        if accountActive, entries.isEmpty { _ = telrisesip_reset_transports() }
        #endif
        // CME kennt pro Pool nur EINE Anmeldung: erst die alte abmelden lassen, dann neu anmelden
        if accountActive {
            telrisesip_remove_account()
            accountActive = false
        }
        let go = { [weak self] in
            guard let self, self.applyGeneration == generation else { return }
            self.addConfiguredAccount()
        }
        if wasRegistered {
            log(L("Konto wird neu angemeldet – alte Anmeldung wird zuerst beendet"))
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { MainActor.assumeIsolated { go() } }
        } else {
            go()
        }
    }

    private func stopEngine() {
        telrisesip_unsubscribe(0)
        subHandlers.removeAll()
        telrisesip_stop()
        started = false
        hauptTimer?.invalidate(); hauptTimer = nil
        zweitAngemeldet = false; zweitAktiv = false
        entries.removeAll()
        refreshCalls()
    }

    /// Codecs in der Reihenfolge der Einstellungen (baresip-Namen mit Takt)
    private var codecList: String {
        settings.audioCodecs.filter(\.enabled).compactMap { c -> String? in
            switch c.mime.uppercased() {
            case "G722": return "G722/16000/1"
            case "PCMA": return "PCMA/8000/1"
            case "PCMU": return "PCMU/8000/1"
            case "OPUS": return "opus/48000/1"   // baresip führt Opus (Mono) so; im SDP steht opus/48000/2
            default: return nil
            }
        }.joined(separator: ",")
    }

    private func addConfiguredAccount() {
        guard settings.isConfigured else { log(L("Kein Konto konfiguriert")); return }
        let transport = settings.transport
        let tp = transport == .udp ? "udp" : (transport == .tls ? "tls" : "tcp")

        var aor = "<sip:\(settings.extensionNumber)@\(settings.sipHost)>"
        let eigene = aor
        if !settings.displayName.isEmpty {
            aor = "\"\(settings.displayName.replacingOccurrences(of: "\"", with: ""))\" " + aor
        }
        if !settings.password.isEmpty {
            let authId = settings.authUser.isEmpty ? String(settings.extensionNumber.drop(while: { $0 == "+" })) : settings.authUser
            aor += ";auth_user=\(authId);auth_pass=\(settings.password)"
        }
        let weg = ";outbound=\"sip:\(settings.gatewayHost):\(settings.gatewayPort);transport=\(tp)\""
        aor += weg
        #if os(iOS)
        // Über das Gateway mit Push: die Anmeldung muss bis zum nächsten Öffnen gelten (Kamailio max_expires 7 Tage)
        aor += ";regint=\(registerZero ? 0 : 7 * 24 * 3600)"
        #else
        aor += ";regint=\(registerZero ? 0 : 600)"
        #endif
        #if os(macOS)
        // Mac über Kamailio (TCP): RFC 5626 – baresip hält die Verbindung mit Keepalives offen und meldet sich nach
        // einem Abbruch sofort neu an. Sonst zeigte die Anmeldung auf eine geschlossene Verbindung, Kamailio
        // erreichte den Mac nicht (eingehende Anrufe klingelten dort nicht).
        aor += ";sipnat=outbound"
        #endif
        aor += ";answermode=manual;ptime=20"
        let codecs = codecList
        if !codecs.isEmpty { aor += ";audio_codecs=\(codecs)" }
        let vcodecs = settings.videoCodecs.filter(\.enabled).map(\.mime).joined(separator: ",")
        if !vcodecs.isEmpty { aor += ";video_codecs=\(vcodecs)" }
        // SRTP (SDES) immer: Kamailio/rtpengine verschlüsseln die Strecke zu den Apps. Über TLS verpflichtend
        // (baresip "srtp-mand": nur RTP/SAVP), sonst nicht (baresip "srtp": unverschlüsseltes RTP wird weiter
        // angenommen, die Schlüssel stünden ohne TLS ohnehin lesbar in der Signalisierung).
        let menc = ";mediaenc=" + (transport == .tls ? "srtp-mand" : "srtp")
        aor += menc

        var hdrParams: String?
        // Kamailio gibt Apps mit telrise-srtp=1 im Contact SRTP (SDES) statt RTP
        var uriParams: String? = "telrise-srtp=1"
        // CME ordnet INVITEs dem Pool über den Gerätenamen im Contact zu (MOB<Nummer>, meldet telrise an)
        hdrParams = "+u.sip!devicename.ccm.cisco.com=\"\(settings.mobilePoolName)\";+u.sip!model.ccm.cisco.com=\"503\""
        #if os(iOS)
        // RFC 8599 wie liblinphone: Kamailio schickt darüber den VoIP-Push (push-relay)
        if let tok = voipToken {
            #if DEBUG
            let provider = "apns.dev"
            #else
            let provider = "apns"
            #endif
            uriParams = "telrise-srtp=1;pn-provider=\(provider);pn-prid=\(tok):voip;pn-param=\(Self.teamID).\(SharedConfig.bundleId).voip"
            // Mit Push-Schlüssel (nur ohne CME): Name und Nummer im Push verschlüsselt (push-relay, Kamailio liest telrise-enc)
            if PushSchluessel.vorhanden { uriParams! += ";telrise-enc=1" }
        } else {
            log(L("Noch kein VoIP-Token – Anmeldung ohne Push"))
        }
        #endif

        registration = doNotDisturb ? .doNotDisturb : .progress
        zweitAngemeldet = false; zweitWaehlen(false)
        let err = telrisesip_set_account(aor, uriParams, hdrParams, nil)
        if err != 0 {
            log(L("Konto-Fehler: \(Self.errText(err))"))
            registration = .failed(Self.errText(err))
            return
        }
        accountActive = true
        log(L("Konto sip:\(settings.extensionNumber)@\(settings.sipHost) über ")
            + "\(settings.gatewayHost):\(settings.gatewayPort)"
            + ", Codecs \(codecs)")
        // Redundanz: dasselbe Konto am anderen Server. Der Realm dort ist dessen SIP-Domain. Mit Zertifikat über TLS
        // (geprüft gegen seinen Namen, SRTP verpflichtend), sonst wie bisher TCP im eigenen Netz.
        if let z = settings.zweitserver {
            let aor2 = aor.replacingOccurrences(of: eigene, with: "<sip:\(settings.extensionNumber)@\(z.domain)>")
                .replacingOccurrences(of: weg, with: ";outbound=\"sip:\(z.sipHost):\(z.sipPort);transport=\(z.mitTLS ? "tls" : "tcp")\"")
                .replacingOccurrences(of: menc, with: ";mediaenc=" + (z.mitTLS ? "srtp-mand" : "srtp"))
            let e2 = telrisesip_set_account2(aor2)
            log(L("Zweitserver \(z.sipHost):\(String(z.sipPort))\(e2 == 0 ? "" : ": \(Self.errText(e2))")"))
        }
        hauptPruefen()
        wegPruefen()
    }

    // MARK: - Ausweichen auf den Rand-Proxy

    private var ausweichIP: String?         // das Gateway wird gerade unter dieser Adresse erreicht
    private var wegRunde = 0

    /// Antwortet das Gateway nicht (unterwegs), geht die Anmeldung über einen Rand-Proxy. Alle werden zugleich gefragt:
    /// Nach einem Push zählt jede Sekunde. Das Gateway hat 1 s Vorsprung.
    private func wegPruefen() {
        guard accountActive, settings.transport == .tls, !settings.ausweich.isEmpty else { wegSetzen(nil); return }
        wegRunde += 1
        let runde = wegRunde, host = settings.gatewayHost, port = settings.gatewayPort
        var haupt: Bool?, anderer: (name: String, ip: String)?, vorsprung = true, fertig = false
        let entscheiden: @MainActor () -> Void = {
            let sip = SIPManager.shared
            guard !fertig, sip.wegRunde == runde, sip.settings.gatewayHost == host else { return }
            if haupt == true {
                fertig = true
                sip.wegSetzen(nil)
            } else if let a = anderer, haupt == false || !vorsprung {
                fertig = true
                guard !sip.zweitAngemeldet else { return }
                sip.wegSetzen(a.ip, name: a.name)
            }
        }
        verbindungPruefen(host, port) { ok, _ in haupt = ok; entscheiden() }
        for name in settings.ausweich where name != host {
            verbindungPruefen(name, port) { ok, ip in
                if ok, let ip, anderer == nil { anderer = (name, ip) }
                entscheiden()
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
            MainActor.assumeIsolated { vorsprung = false; entscheiden() }
        }
    }

    /// Nie während eines Gesprächs: Der Wechsel baut die Verbindungen neu auf
    private func wegSetzen(_ ip: String?, name: String = "") {
        guard ip != ausweichIP, entries.isEmpty else { return }
        ausweichIP = ip
        _ = telrisesip_set_host_addr(settings.gatewayHost, ip)
        log(ip.map { L("\(settings.gatewayHost) antwortet nicht – Anmeldung über \(name) (\($0))") }
            ?? L("\(settings.gatewayHost) wieder direkt"))
        guard accountActive else { return }
        connectRetry?.cancel(); connectRetry = nil
        _ = telrisesip_network_changed()
    }

    // MARK: - Zweitserver (Redundanz)

    private var zweitAngemeldet = false
    private var zweitAktiv = false          // neue Gespräche über den Zweitserver
    private var hauptFehler = 0             // gescheiterte Verbindungsversuche zum Hauptserver in Folge
    private var hauptTimer: Timer?
    private var hauptErneuert = Date.distantPast

    /// Verbindungen werden neu aufgebaut (Netzwechsel): Ob der Zweitserver noch erreichbar ist, zeigt erst seine nächste
    /// Antwort. Seine Adresse ist eine private, unterwegs stand sonst weiter „Angemeldet am Zweitserver“.
    private func zweitVergessen() {
        zweitAngemeldet = false
        zweitWaehlen(false)
        if registration == .zweitserver { registration = .progress }
    }

    /// Wählt ab jetzt über den Zweitserver bzw. wieder über den Hauptserver
    private func zweitWaehlen(_ an: Bool) {
        if an != zweitAktiv {
            zweitAktiv = an
            log(an ? L("Hauptserver nicht erreichbar – Anrufe über den Zweitserver") : L("Hauptserver wieder erreichbar"))
            _ = telrisesip_use_second(an)
        }
        ClientAPI.zweitserver(angemeldet: zweitAngemeldet, zuerst: an)
    }

    /// Host in Ziel-Adressen: die SIP-Domain des Servers, über den gewählt wird
    private var wahlHost: String { zweitAktiv ? settings.zweitserver?.domain ?? settings.sipHost : settings.sipHost }

    /// Solange die App läuft, alle 10 s eine TCP-Verbindung zum Hauptserver versuchen: baresip bemerkt einen
    /// ausgeschalteten Server sonst erst beim Auffrischen der Anmeldung oder beim Wählen.
    private func hauptPruefen() {
        hauptTimer?.invalidate(); hauptTimer = nil
        hauptFehler = 0
        guard accountActive, settings.zweitserver != nil || !settings.ausweich.isEmpty else { return }
        hauptTimer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { _ in
            MainActor.assumeIsolated { SIPManager.shared.hauptVersuchen() }
        }
    }

    private func hauptVersuchen() {
        let host = settings.gatewayHost
        verbindungPruefen(host, settings.gatewayPort) { ok, _ in SIPManager.shared.hauptErgebnis(ok, host: host) }
        if zweitAktiv { zweitPruefen() }
    }

    /// Antwortet der Zweitserver noch? Sonst zurück zum Hauptserver, mit frischen Verbindungen.
    private func zweitPruefen() {
        guard let z = settings.zweitserver else { return }
        verbindungPruefen(z.sipHost, z.sipPort) { ok, _ in
            let sip = SIPManager.shared
            guard !ok, sip.zweitAktiv, sip.settings.zweitserver?.host == z.host else { return }
            sip.log(L("Zweitserver \(z.host) nicht erreichbar"))
            guard sip.entries.isEmpty else { return }
            sip.ensureRegistered()
        }
    }

    private func verbindungPruefen(_ host: String, _ p: Int, _ ergebnis: @escaping @MainActor (Bool, String?) -> Void) {
        guard let port = NWEndpoint.Port(rawValue: UInt16(clamping: p)), !host.isEmpty else { return }
        let c = NWConnection(host: NWEndpoint.Host(host), port: port, using: .tcp)
        var fertig = false
        let ende: @MainActor (Bool) -> Void = { ok in
            guard !fertig else { return }
            fertig = true
            var ip: String?
            if ok, case .hostPort(let h, _)? = c.currentPath?.remoteEndpoint {
                switch h {
                case .ipv4(let a): ip = "\(a)".components(separatedBy: "%")[0]
                case .ipv6(let a): ip = "\(a)".components(separatedBy: "%")[0]
                default: break
                }
            }
            c.cancel()
            ergebnis(ok, ip)
        }
        c.stateUpdateHandler = { st in
            MainActor.assumeIsolated {
                switch st {
                case .ready: ende(true)
                case .failed, .waiting: ende(false)     // waiting: abgelehnt oder kein Weg
                default: break
                }
            }
        }
        c.start(queue: .main)
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { MainActor.assumeIsolated { ende(false) } }
    }

    private func hauptErgebnis(_ ok: Bool, host: String) {
        guard accountActive, !doNotDisturb, host == settings.gatewayHost else { return }
        guard ok else {
            hauptFehler += 1
            if hauptFehler == 1 { hauptVersuchen() }    // gleich noch einmal, dann gilt er als ausgefallen
            if hauptFehler >= 2 { if zweitAngemeldet { hauptWeg() } else { wegPruefen() } }
            return
        }
        hauptFehler = 0
        wegSetzen(nil)
        guard zweitAktiv else { return }
        // Erst die Antwort auf die Anmeldung (TELRISESIP_REGISTER_OK) schaltet zurück. Ohne Gespräch über frische
        // Verbindungen (höchstens alle 30 s): Die alte zum Hauptserver kann tot sein („Bad file descriptor“).
        if entries.isEmpty, Date().timeIntervalSince(hauptErneuert) > 30 {
            hauptErneuert = Date()
            connectRetry?.cancel(); connectRetry = nil
            ensureRegistered()
        } else if connectRetry == nil {
            _ = telrisesip_register()
        }
    }

    /// Hauptserver antwortet nicht: über den Zweitserver telefonieren, wenn die App dort angemeldet ist
    private func hauptWeg() {
        guard zweitAngemeldet, !doNotDisturb else { return }
        let neu = !zweitAktiv
        zweitWaehlen(true)
        registration = .zweitserver
        if neu { zweitPruefen() }
    }

    func refreshRegistration() { _ = telrisesip_register() }

    func setDoNotDisturb(_ on: Bool) {
        guard on != doNotDisturb else { return }
        doNotDisturb = on
        UserDefaults.standard.set(on, forKey: "doNotDisturb")
        log(L("Nicht stören \(on ? L("an – Gerät wird abgemeldet") : L("aus – Gerät wird angemeldet"))"))
        #if os(iOS)
        let fresh = on && accountActive && entries.isEmpty
        signOffPending = on && (fresh || registration != .ok)
        if on { HeldCallNotifications.shared.clearAll() }
        #else
        signOffPending = on && registration != .ok
        if on { clearHeldOnLine() }
        #endif
        guard started else { return }
        #if os(iOS)
        if fresh {
            // Nach der Bestätigung (TELRISESIP_REGISTER_OK) meldet applyAccount ab; scheitert die Anmeldung, wird sie wiederholt
            registration = .progress
            ensureRegistered()
            return
        }
        #endif
        if entries.isEmpty {
            applyAccount()
        } else {
            applyAfterCalls = true
            if on { _ = telrisesip_unregister() }
        }
    }

    func reRegister() {
        log(L("Neu anmelden (von Hand)"))
        if !started { start() } else { applyAccount() }
    }

    // MARK: - Gehaltene Gespräche auf der Shared Line (Übernehmen)

    struct HeldLineCall: Equatable, Identifiable {
        var id: String { callId }
        let callId: String
        let localTag: String     // Tag des haltenden Geräts
        let remoteTag: String    // Tag der CME
        let remoteURI: String    // Gegenstelle, z.B. sip:0179…@192.168.20.4
        let remoteName: String
        let holder: String       // Gerät, das hält
    }
    @Published private(set) var heldOnLine: [HeldLineCall] = []

    #if os(macOS)
    /// „gehalten“/„nicht mehr gehalten“ von telrise (Long-Poll, LobbyWatcher). Der Mac hat kein eigenes Abo
    /// auf die Shared Line.
    func handleHeldEvent(_ e: ClientAPI.AppEvent) {
        guard let callId = e.callId, !callId.isEmpty else { return }
        var list = heldOnLine.filter { $0.callId != callId }
        if e.type == "held", !doNotDisturb, let uri = e.remoteURI, !uri.isEmpty,
           let lt = e.localTag, !lt.isEmpty, let rt = e.remoteTag, !rt.isEmpty,
           entries[callId]?.established == nil,        // eigenes Gespräch
           (e.holder ?? "").caseInsensitiveCompare(settings.deviceLabel) != .orderedSame {
            list.append(HeldLineCall(callId: callId, localTag: lt, remoteTag: rt, remoteURI: uri,
                                     remoteName: e.remoteName ?? "", holder: e.holder ?? ""))
            log(L("Gehalten auf anderem Gerät: \(uri) (\(e.holder ?? ""))"))
        }
        if list != heldOnLine { heldOnLine = list }
    }

    func clearHeldOnLine() {
        if !heldOnLine.isEmpty { heldOnLine = [] }
    }
    #endif

    /// Übernehmen wie ein Cisco-Telefon: INVITE an die Gegenstelle mit
    /// "Replaces: <call-id>;to-tag=<Tag des haltenden Geräts>;from-tag=<Tag der CME>"
    @discardableResult
    func takeOver(_ h: HeldLineCall) -> String? {
        heldOnLine.removeAll { $0.callId == h.callId }
        log(L("Übernehme gehaltenes Gespräch \(h.remoteURI)"))
        // Über das Gateway: From mit der CME-IP, sonst ordnet CME das Gespräch keinem Pool der Shared Line zu
        let from = !settings.cmeIP.isEmpty ? "sip:\(settings.extensionNumber)@\(settings.cmeIP)" : nil
        // Gegenüber mit Adresse (name@domain, z. B. Webex): Video wieder anbieten wie beim Wählen (placeCall), sonst
        // geht das Bild beim Übernehmen verloren. Rufnummern (Trunk) nur mit Ton.
        let user = h.remoteURI.replacingOccurrences(of: "sip:", with: "").components(separatedBy: "@").first ?? ""
        let isAddress = !user.isEmpty && user.range(of: "^\\+?[0-9*#]+$", options: .regularExpression) == nil
        let video = isAddress && settings.videoEnabled
        let id = dial(h.remoteURI, from: from, replaces: "\(h.callId);to-tag=\(h.localTag);from-tag=\(h.remoteTag)",
                      remote: h.remoteURI, name: h.remoteName, video: video)
        // Die CME beantwortet das Übernehmen sofort mit dem Stand des gehaltenen Gesprächs (m=video 0), ohne
        // Video mit der Gegenstelle neu auszuhandeln. Nach dem Aufbau deshalb einmal selbst nachfragen (re-INVITE).
        if video, let id { videoAfterTakeover.insert(id) }
        return id
    }

    /// Übernommene Gespräche mit Adresse, bei denen Video nach dem Aufbau nachgeholt wird
    private var videoAfterTakeover = Set<String>()

    // MARK: - Abos (presence des Tischtelefons)

    private var subHandlers: [Int: (notify: (String) -> Void, closed: (String) -> Void)] = [:]

    /// Abo über das Konto. Ergebnis: Abo-Nummer oder nil
    @discardableResult
    func subscribe(uri: String, event: String, from: String? = nil, expires: Int, headers: [String: String],
                   onNotify: @escaping (String) -> Void, onClosed: @escaping (String) -> Void) -> Int? {
        let hdrs = headers.map { "\($0.key): \($0.value)\r\n" }.joined()
        let id = Int(telrisesip_subscribe(uri, event, from, UInt32(expires), hdrs))
        guard id > 0 else { log(L("Abo \(event) auf \(uri) fehlgeschlagen: \(Self.errText(Int32(-id)))")); return nil }
        subHandlers[id] = (onNotify, onClosed)
        return id
    }

    func unsubscribe(_ id: Int) {
        subHandlers[id] = nil
        telrisesip_unsubscribe(Int32(id))
    }

    // MARK: - Medien

    /// Codecs und SRTP stehen im Konto – neu anmelden übernimmt sie (applyAccount ruft das danach auf).
    func applyMediaSettings() {
        log("Audio: \(codecList) | SRTP")
    }

    // MARK: - Anrufe

    private final class Entry {
        let id: String
        var remoteURI: String
        var displayName: String
        let incoming: Bool
        var state: CallState
        let created = Date()
        var established: Date?
        var heldLocal = false
        var heldRemote = false
        var info = ""
        init(id: String, remoteURI: String, displayName: String, incoming: Bool, state: CallState) {
            self.id = id; self.remoteURI = remoteURI; self.displayName = displayName
            self.incoming = incoming; self.state = state
        }
    }
    private var entries: [String: Entry] = [:]
    private var order: [String] = []

    private func dial(_ uri: String, from: String?, replaces: String?, remote: String, name: String,
                      video: Bool = false, ruhend: Bool = false) -> String? {
        var buf = [CChar](repeating: 0, count: 256)
        #if os(iOS)
        // Nach dem Ruhezustand oder einem Neustart des Servers ist die Verbindung der Anmeldung oft tot. Das Senden klappt
        // trotzdem, der Anruf hing dann ohne Klingeln und ohne Fehler. Ohne laufendes Gespräch deshalb immer über eine
        // frische Verbindung wählen. (Test: third_party/tests/run_stale_conn_test.sh)
        if entries.isEmpty, accountActive {
            let e = registerZero ? telrisesip_reset_transports() : telrisesip_network_changed()
            if e != 0 { log(L("Frische Verbindung zum Wählen: \(Self.errText(e))")) }
        }
        #endif
        let err = ruhend && replaces == nil ? telrisesip_dial_idle_video(uri, from, &buf, buf.count)
            : telrisesip_dial(uri, from, replaces, video, &buf, buf.count)
        guard err == 0 else { log(L("Anruf fehlgeschlagen: \(Self.errText(err))")); return nil }
        let id = String(cString: buf)
        if entries[id] == nil {
            entries[id] = Entry(id: id, remoteURI: remote, displayName: name, incoming: false, state: .OutgoingInit)
            order.append(id)
        }
        if micMuted { _ = telrisesip_mute(id, true) }
        refreshCalls()
        return id
    }

    @discardableResult
    func placeCall(to number: String, video: Bool) -> String? {
        let target = number.contains("@") ? number : "sip:\(number)@\(wahlHost)"
        let uri = target.hasPrefix("sip") ? target : "sip:\(target)"
        // Videoanruf nur auf Wunsch: ein m=video im Angebot an reine Audio-Gegenstellen (Trunk) vermeiden. Adressen
        // (name@domain, z. B. Webex) immer mit Video anbieten: ohne Video-Stream ließe es sich später nicht zuschalten.
        let offerVideo = video || number.contains("@")
        guard settings.videoEnabled else { return dial(uri, from: nil, replaces: nil, remote: uri, name: "", video: false) }
        if offerVideo { return dial(uri, from: nil, replaces: nil, remote: uri, name: "", video: true) }
        // Sonst Video ruhend anbieten (m=video mit a=inactive): Das Gespräch beginnt ohne Bild, Video lässt sich
        // im Gespräch einschalten wie früher mit der CME. Ohne Video-Kanal von Anfang an geht das in baresip nicht.
        return dial(uri, from: nil, replaces: nil, remote: uri, name: "", video: false, ruhend: true)
    }

    /// Laufende Gespräche zur Konferenz zusammenschalten: alle halten, dann den Code der Anlage wählen (wie an jedem Telefon)
    var konferenzMoeglich: Bool {
        !settings.konferenzCode.isEmpty && calls.filter { $0.isEstablished }.count >= 2
    }

    func konferenz() {
        guard konferenzMoeglich else { return }
        for c in calls where c.isEstablished && !c.isPaused { setHeld(callId: c.id, held: true) }
        let code = settings.konferenzCode
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {        // die Anlage muss das Halten erst kennen
            MainActor.assumeIsolated { CallCenter.shared.startOutgoing(number: code, video: false) }
        }
    }

    /// Nicht auf dem Hauptthread warten: Beim Annehmen startet baresip Ton und ggf. Kamera, und AVFoundation
    /// braucht dafür teils den Hauptthread (sonst hängen beide, CallKit bekommt das fulfill nie).
    func accept(callId: String) {
        let id = callId
        let video = settings.videoEnabled
        DispatchQueue.global(qos: .userInitiated).async {
            let err = telrisesip_answer_video(id, video)
            guard err != 0 else { return }
            DispatchQueue.main.async {
                MainActor.assumeIsolated { SIPManager.shared.log(L("Annehmen fehlgeschlagen: \(SIPManager.errText(err))")) }
            }
        }
    }

    /// Wie accept: nicht auf dem Hauptthread warten (Abbau von Ton und Kamera), CallKit bekommt sein fulfill sofort
    func terminate(callId: String) {
        let id = callId
        DispatchQueue.global(qos: .userInitiated).async { _ = telrisesip_hangup(id, 0) }
    }

    /// Eingehenden Anruf abweisen. An die Voicemail: 302 auf die Voicemail-Nummer – CME leitet dann den GANZEN
    /// Anruf um (auch bei weiteren klingelnden Geräten). Ohne Nummer 486 (call-forward busy), sonst 603.
    func decline(callId: String, toVoicemail: Bool) {
        if toVoicemail, !settings.voicemailNumber.isEmpty {
            let err = telrisesip_redirect(callId, "sip:\(settings.voicemailNumber)@\(settings.sipHost)")
            if err == 0 { log(L("An Voicemail umgeleitet (\(settings.voicemailNumber))")); return }
            log(L("Umleiten an Voicemail fehlgeschlagen: \(Self.errText(err)) – lehne mit besetzt ab"))
        }
        _ = telrisesip_hangup(callId, toVoicemail ? 486 : 603)
    }

    /// Halten / Fortsetzen wie ein Cisco-Telefon: re-INVITE (sendonly/sendrecv) mit
    /// "Call-Info: <urn:x-cisco-remotecc:hold|resume>" – nur so sehen die anderen Geräte der Shared Line es.
    func setHeld(callId: String, held: Bool) {
        let hdr = "Call-Info: <urn:x-cisco-remotecc:\(held ? "hold" : "resume")>\r\n"
        let err = telrisesip_hold(callId, held, hdr)
        guard err == 0 else { log(L("Halten: \(Self.errText(err))")); return }
        entries[callId]?.heldLocal = held
        log(held ? L("Gespräch gehalten") : L("Gespräch fortgesetzt"))
        refreshCalls()
        reportHeld(callId: callId, held: held)
    }

    /// Gehalten/fortgesetzt an telrise melden: Für die CME sind alle Apps einer Nummer EIN Pool (MOB…), sie meldet
    /// das Halten den anderen Apps nicht. telrise schickt ihnen dann die Mitteilung „Übernehmen“ (Replaces mit
    /// Call-ID und Tags dieses Dialogs), beim Fortsetzen/Ende den stillen Push zum Entfernen.
    private func reportHeld(callId: String, held: Bool) {
        guard settings.hasTelrise, !settings.deviceLabel.isEmpty, let e = entries[callId] else { return }
        var localTag = "", remoteTag = ""
        if held {
            var buf = [CChar](repeating: 0, count: 256)
            let err = telrisesip_call_tags(callId, &buf, buf.count)
            guard err == 0 else { log(L("Halten melden: keine Dialog-Tags (\(Self.errText(err)))")); return }
            let parts = String(cString: buf).split(separator: " ").map(String.init)
            guard parts.count == 2 else { return }
            localTag = parts[0]; remoteTag = parts[1]
        }
        let device = settings.deviceLabel, uri = e.remoteURI, name = e.displayName
        Task { @MainActor in
            do {
                try await ClientAPI.reportHeld(device: device, held: held, callId: callId, localTag: localTag,
                                               remoteTag: remoteTag, remoteURI: uri, remoteName: name)
            } catch {
                self.log(L("Halten melden: \(error.localizedDescription)"))
            }
        }
    }

    func setMuted(_ muted: Bool) {
        micMuted = muted
        for id in entries.keys { _ = telrisesip_mute(id, muted) }
    }

    /// Aus einem Link (tel:Nummer,,PIN): Ziffern, die nach dem Verbinden mit genau dieser Nummer als Töne folgen
    var nachwahl: (nummer: String, ziffern: String)?

    func sendDTMF(_ digits: String, callId: String? = nil) {
        guard let id = callId ?? calls.first(where: { $0.isEstablished })?.id else { return }
        for ch in digits { _ = telrisesip_send_dtmf(id, CChar(ch.asciiValue ?? 0)) }
    }

    func toggleSpeaker() {
        #if os(iOS)
        let want = !speakerOn
        do {
            try AVAudioSession.sharedInstance().overrideOutputAudioPort(want ? .speaker : .none)
            speakerOn = want
        } catch { log(L("Lautsprecher: \(error.localizedDescription)")) }
        #endif
    }

    /// Blind Transfer (REFER)
    func transfer(callId: String, to number: String) {
        let err = telrisesip_transfer(callId, "sip:\(number)@\(wahlHost)")
        if err != 0 { log("Transfer: \(Self.errText(err))") }
    }

    // MARK: - Klingeln (baresip spielt keinen Rufton – eigener Ton über AVAudioPlayer)

    private var ringerEnabled = true
    /// Mac beim Bildschirmteilen: kein Dauerklingeln für einen zweiten Anruf (die Leiste zeigt ihn klein)
    var ringerQuiet = false { didSet { if oldValue != ringerQuiet { updateRinger() } } }
    private var ringPlayer: AVAudioPlayer?

    /// Telefonsteuerung: der Mac klingelt über die Shared Line nur stumm mit (Toast), es klingelt das Tischtelefon.
    func setRingerEnabled(_ on: Bool) {
        ringerEnabled = on
        updateRinger()
    }

    /// Anderer Klingelton aus Telrise: gilt ab dem nächsten Anruf
    func klingeltonGeaendert() {
        #if os(macOS)
        if ringPlayer?.isPlaying != true { ringPlayer = nil }
        #else
        CallKitProvider.shared.klingeltonSetzen()
        #endif
    }

    private func updateRinger() {
        #if os(macOS)   // iOS: CallKit klingelt
        let ringing = ringerEnabled && !ringerQuiet && entries.values.contains { $0.incoming && $0.state == .IncomingReceived }
        if ringing {
            if ringPlayer == nil {
                ringPlayer = Klingelton.datei.flatMap { try? AVAudioPlayer(contentsOf: $0) } ?? (try? AVAudioPlayer(data: Self.ringTone))
                ringPlayer?.numberOfLoops = -1
                ringPlayer?.volume = 0.6
            }
            if ringPlayer?.isPlaying == false { ringPlayer?.play() }
        } else if ringPlayer?.isPlaying == true {
            ringPlayer?.stop()
            ringPlayer = nil                 // beim nächsten Anruf neu, vielleicht mit einem anderen Ton
        }
        #endif
    }

    /// Triller wie ein Tischtelefon: 1 s abwechselnd 1000/1250 Hz (je 40 ms), 3 s Pause
    private static let ringTone: Data = {
        let rate = 16000
        var samples = [Int16]()
        let on = rate, off = 3 * rate
        for i in 0..<on {
            let t = Double(i) / Double(rate)
            let f = (i / (rate / 25)) % 2 == 0 ? 1000.0 : 1250.0
            let fade = min(1.0, Double(min(i, on - i)) / Double(rate / 100))
            samples.append(Int16(sin(2 * .pi * f * t) * 9000 * fade))
        }
        samples += [Int16](repeating: 0, count: off)
        var d = Data()
        func u32(_ v: Int) { var x = UInt32(v).littleEndian; d.append(Data(bytes: &x, count: 4)) }
        func u16(_ v: Int) { var x = UInt16(v).littleEndian; d.append(Data(bytes: &x, count: 2)) }
        d.append("RIFF".data(using: .ascii)!); u32(36 + samples.count * 2)
        d.append("WAVEfmt ".data(using: .ascii)!); u32(16); u16(1); u16(1); u32(rate); u32(rate * 2); u16(2); u16(16)
        d.append("data".data(using: .ascii)!); u32(samples.count * 2)
        samples.withUnsafeBytes { d.append(contentsOf: $0) }
        return d
    }()

    // MARK: - Lokale Aufnahme (interne Gespräche; externe nimmt telrise-recorder auf)

    static var recordingsFolder: URL {
        #if os(macOS)
        let base = FileManager.default.urls(for: .musicDirectory, in: .userDomainMask).first
            ?? FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("Telrise Softphone", isDirectory: true)
        #else
        let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Aufnahmen", isDirectory: true)
        #endif
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private var recordingCalls = Set<String>()

    private static func recordingPath(remote: String) -> String {
        let df = DateFormatter(); df.dateFormat = "yyyy-MM-dd HH.mm.ss"
        let who = remote.filter { $0.isNumber || $0 == "+" }
        return recordingsFolder.appendingPathComponent("\(df.string(from: Date())) \(who.isEmpty ? "Anruf" : who).wav").path
    }

    /// Lokale Aufnahme (telrisesip: Mikrofon und Gegenstelle gemischt, WAV); endet spätestens mit dem Gespräch
    func setLocalRecording(callId: String, on: Bool) {
        let path = on ? Self.recordingPath(remote: call(withId: callId)?.remote ?? "") : nil
        let err = telrisesip_record(callId, path)
        guard err == 0 else { log(L("Lokale Aufnahme: \(Self.errText(err))")); return }
        if on { recordingCalls.insert(callId) } else { recordingCalls.remove(callId) }
        log(L("Lokale Aufnahme \(on ? L("an: \(path ?? "")") : L("aus"))"))
        refreshCalls()
    }

    // MARK: - Audiogeräte

    var audioDevices: [AudioDevice] {
        func list(_ input: Bool) -> [String] {
            var buf = [CChar](repeating: 0, count: 8192)
            guard telrisesip_audio_devices(input, &buf, buf.count) == 0 else { return [] }
            return String(cString: buf).split(separator: "\n").map(String.init)
        }
        let ins = list(true), outs = list(false)
        var result: [AudioDevice] = []
        for n in ins { result.append(AudioDevice(id: n, canRecord: true, canPlay: outs.contains(n))) }
        for n in outs where !ins.contains(n) { result.append(AudioDevice(id: n, canRecord: false, canPlay: true)) }
        return result
    }

    /// Gespeicherte Audiogeräte setzen (leer = Systemstandard); gilt auch im laufenden Gespräch
    func applySavedAudioDevices() {
        guard started else { return }
        let devs = audioDevices
        let input = devs.contains { $0.id == settings.audioInputId && $0.canRecord } ? settings.audioInputId : ""
        let output = devs.contains { $0.id == settings.audioOutputId && $0.canPlay } ? settings.audioOutputId : ""
        _ = telrisesip_set_audio_devices(input, output)
    }

    // MARK: - Video (telrisevideo.m: Kamera, H.264/H.265 über VideoToolbox)

    /// Kameras als "uniqueID: Name" (Mac-Einstellungen zeigen den Teil nach ": ")
    var videoDevices: [String] {
        var buf = [CChar](repeating: 0, count: 4096)
        _ = telrisesip_video_devices(&buf, buf.count)
        return String(cString: buf).split(separator: "\n").compactMap { line in
            let p = line.split(separator: "\t", maxSplits: 1).map(String.init)
            return p.count == 2 ? "\(p[0]): \(p[1])" : nil
        }
    }
    var currentVideoDevice: String { videoDevices.first ?? "" }

    /// uniqueID aus "uniqueID: Name" (ältere Einstellung "AVFoundation: <Name>" -> Standardkamera)
    static func cameraId(_ setting: String) -> String {
        guard let r = setting.range(of: ": ") else { return setting }
        let id = String(setting[..<r.lowerBound])
        return id == "AVFoundation" ? "" : id
    }

    func applySavedVideoDevice() {
        guard started else { return }
        _ = telrisesip_set_video_device(Self.cameraId(settings.videoDeviceId))
    }

    func setVideo(callId: String, enabled: Bool) {
        let err = telrisesip_set_video(callId, enabled)
        if err == ENOTSUP {
            log(L("Video nachträglich einschalten geht nicht – Gespräch wurde ohne Video aufgebaut"))
        } else if err != 0 {
            log(L("Video \(enabled ? L("an") : L("aus")): \(Self.errText(err))"))
        }
        refreshCalls()
    }

    private var videoHosts: [VideoLayerHostView] = []

    /// Mac: Ansichten für Gegenstelle und Vorschau (NativeVideoView in CallToast/VideoWindow)
    func setVideoViews(remote: PlatformView?, preview: PlatformView?) {
        videoHosts.forEach { $0.removeFromSuperview() }
        videoHosts = []
        for (view, layer) in [(remote, VideoRenderer.shared.remoteLayer), (preview, VideoRenderer.shared.previewLayer)] {
            guard let view else { continue }
            let h = VideoLayerHostView(layer: layer)
            h.frame = view.bounds
            #if os(iOS)
            h.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            #endif
            view.addSubview(h)
            videoHosts.append(h)
        }
    }

    func call(withId callId: String) -> CallInfo? { calls.first { $0.id == callId } }

    /// Alle Gespräche beenden (CallKit-Reset)
    func terminateAll() { for id in entries.keys { _ = telrisesip_hangup(id, 0) } }

    /// App kommt nach vorn: Anmeldung auffrischen (im Hintergrund schläft baresip, die TCP-Verbindung ist evtl. weg)
    func ensureRegistered() {
        guard started else { start(); return }
        guard accountActive else { log(L("Neu anmelden übersprungen: kein Konto aktiv")); return }
        zweitVergessen()
        let err = telrisesip_network_changed()
        log(L("Verbindungen neu aufgebaut, \(registerZero ? L("Nicht stören: keine Anmeldung") : L("Anmeldung läuft"))\(err == 0 ? "" : L(" (Fehler \(Self.errText(err)))"))"))
        wegPruefen()
    }

    /// Von Local Push: Anmeldung erneuern, damit Kamailio das INVITE zustellt
    func processPush(callId: String) {
        start()
        ensureRegistered()
    }

    // MARK: - iOS: Audio-Sitzung, PushKit

    #if os(iOS)
    /// Kategorie für Telefonate; aktiv schaltet CallKit die Sitzung (didActivate → audioSession(active:))
    private func configureAudioSession() {
        let s = AVAudioSession.sharedInstance()
        do {
            try s.setCategory(.playAndRecord, mode: .voiceChat, options: [.allowBluetoothHFP, .allowBluetoothA2DP])
        } catch { log(L("Audio-Sitzung: \(error.localizedDescription)")) }
    }

    /// CallKit hat die Audio-Sitzung aktiviert bzw. beendet: Audio-Units starten/stoppen
    func audioSession(active: Bool) {
        log(L("Audio-Sitzung \(active ? L("aktiv") : L("inaktiv")) (CallKit)"))
        if active {
            let s = AVAudioSession.sharedInstance()
            // Videogespräch: Modus videoChat (Vision Pro: mit voiceChat scheiterte das Mikrofon beim Annehmen
            // mit Video, audiounit record -10875, 21.12. – Versuch)
            let video = calls.contains { $0.hasVideo }
            let mode: AVAudioSession.Mode = video ? .videoChat : .voiceChat
            if s.mode != mode {
                do { try s.setMode(mode) } catch { log(L("Audio-Sitzung: Modus \(mode.rawValue): \(error.localizedDescription)")) }
            }
            log(L("Audio-Sitzung: \(s.category.rawValue)/\(s.mode.rawValue), Eingang \(s.isInputAvailable ? L("da") : L("fehlt")) ")
                + "(\(s.currentRoute.inputs.map { $0.portType.rawValue }.joined(separator: ","))), "
                + L("Ausgang \(s.currentRoute.outputs.map { $0.portType.rawValue }.joined(separator: ",")), ")
                + "\(Int(s.sampleRate)) Hz, Video \(video)")
        }
        _ = telrisesip_audio_session(active)
    }

    private static let teamID = SharedConfig.teamId
    private static let voipTokenKey = "voipToken"

    private var pushRegistry: PKPushRegistry?
    private let pushDelegate = VoIPPushDelegate()
    /// Per VoIP-Push gemeldete Anrufe, deren INVITE noch fehlt (Call-ID -> Zeit)
    private var pushPending: [String: Date] = [:]
    /// Kürzlich beendete Anrufe: ein verspäteter Push dafür darf nicht mehr klingeln
    private var recentlyEnded: [String: Date] = [:]

    private func startPushKit() {
        guard pushRegistry == nil else { return }
        let r = PKPushRegistry(queue: .main)
        r.delegate = pushDelegate
        r.desiredPushTypes = [.voIP]
        pushRegistry = r
    }

    fileprivate func pushToken(_ token: String?) {
        UserDefaults.standard.set(token, forKey: Self.voipTokenKey)
        guard token != voipToken else { return }
        voipToken = token
        log(L("VoIP-Token \(token.map { String($0.prefix(8)) + "…" } ?? L("entfernt"))"))
        if let token { LocalPushController.shared.update(deviceToken: token) }
        // Push-Parameter stehen im Contact: Konto neu setzen (ersetzt die Anmeldung, gleiche +sip.instance)
        if accountActive { addConfiguredAccount() }
    }

    /// VoIP-Push von Kamailio/push-relay: SOFORT an CallKit melden (sonst beendet iOS die App), dann neu anmelden –
    /// Kamailio wartet bis 30 s auf die Anmeldung und stellt das INVITE (gleiche Call-ID) dann zu.
    fileprivate func incomingPush(_ payload: [AnyHashable: Any]) {
        let aps = payload["aps"] as? [String: Any] ?? [:]
        let callId = aps["call-id"] as? String ?? payload["call-id"] as? String ?? UUID().uuidString
        var from = payload["from-uri"] as? String ?? ""
        var name = payload["display-name"] as? String ?? ""
        if let enc = payload["enc"] as? String, !enc.isEmpty {
            // Verschlüsselt (telrise-enc=1): Scheitert es (veralteter Schlüssel), trotzdem melden – als „Unbekannt“,
            // sonst beendet iOS die App
            if let klar = PushSchluessel.entschluesseln(enc, callId: callId) {
                from = klar.fromURI; name = klar.name
            } else {
                from = ""; name = ""
                log(L("Push nicht entschlüsselbar (\(String(callId.prefix(8))))"))
            }
        }
        let handle = from.isEmpty ? L("Unbekannt") : Self.user(of: from)
        let cancel = (aps["cancel"] as? Bool ?? false) || (payload["cancel"] as? Bool ?? false)
        // iOS verlangt zu jedem VoIP-Push einen CallKit-Anruf – auch zum Abbruch (gleiche UUID: kein zweiter Anruf)
        // Video im Angebot: als Videoanruf melden – iOS holt die App dann nach dem Annehmen auf dem Sperrbildschirm nach vorn
        let video = settings.videoEnabled && (payload["video"] as? Bool ?? false)
        CallCenter.shared.reportIncoming(callId: callId, handle: handle, displayName: name, hasVideo: video, fromPush: true)
        if cancel {
            // CME hat abgebrochen (woanders angenommen, Anrufer aufgelegt). Kam das INVITE schon, beendet es das CANCEL.
            log(L("Abbruch-Push für \(String(callId.prefix(8)))"))
            recentlyEnded[callId] = Date()
            // Nur ein angenommenes Gespräch auf diesem Gerät bleibt stehen. Sonst sofort beenden: Kam der Push kurz
            // nach dem SIP-CANCEL (Anruf schon „End“, Eintrag noch 0,5 s da), hatte reportNewIncomingCall den
            // beendeten Anruf wieder klingeln lassen.
            let ringingStates: Set<CallState> = [.Idle, .IncomingReceived, .PushIncomingReceived, .IncomingEarlyMedia,
                                                 .EarlyUpdating, .EarlyUpdatedByRemote, .End, .Error, .Released]
            if let e = entries[callId], !ringingStates.contains(e.state) { return }
            pushPending.removeValue(forKey: callId)
            CallCenter.shared.reportEnded(callId: callId, failed: false)
            CallCenter.shared.forget(callId: callId)
            return
        }
        log(L("VoIP-Push für \(String(callId.prefix(8))) von \(handle)"))
        if let ended = recentlyEnded[callId], Date().timeIntervalSince(ended) < 120 {
            log(L("Push für bereits beendeten Anruf \(String(callId.prefix(8))) – beende sofort"))
            CallCenter.shared.reportEnded(callId: callId, failed: false)
            CallCenter.shared.forget(callId: callId)
            return
        }
        if entries[callId] != nil { return }   // INVITE war schneller
        if doNotDisturb {
            // Abmeldung noch nicht bei Kamailio angekommen: nicht klingeln
            log(L("Nicht stören – Push für \(String(callId.prefix(8))) wird nicht angezeigt"))
            CallCenter.shared.reportEnded(callId: callId, failed: false)
            CallCenter.shared.forget(callId: callId)
            return
        }
        // Zweiter Push zum selben Anruf (weitere Anmeldung desselben Geräts bei Kamailio): nicht noch einmal
        // neu anmelden – jede Anmeldung lässt Kamailio das INVITE erneut zustellen
        if pushPending[callId] != nil { return }
        pushPending[callId] = Date()
        start()
        ensureRegistered()
        // Kommt das INVITE nicht (am anderen Gerät angenommen, Anrufer hat aufgelegt): CallKit-Anruf beenden
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in
            MainActor.assumeIsolated {
                guard let self, self.pushPending.removeValue(forKey: callId) != nil, self.entries[callId] == nil else { return }
                self.log(L("Kein INVITE zum Push \(String(callId.prefix(8))) – Anruf beendet"))
                CallCenter.shared.reportEnded(callId: callId, failed: false)
                CallCenter.shared.forget(callId: callId)
            }
        }
    }
    #endif

    // MARK: - Ereignisse aus baresip

    fileprivate func handle(_ e: TelrisesipEvent) {
        switch e.kind {
        case TELRISESIP_LOG:
            let t = e.text.trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty { log("baresip: \(t)") }
        case TELRISESIP_TRACE:
            let first = e.text.prefix(while: { $0 != "\r" && $0 != "\n" })
            NSLog("[Telrise] SIP %@\n%@", e.peer, e.text)
            if !first.isEmpty, !first.hasPrefix("OPTIONS"), !(first.hasPrefix("SIP/2.0") && e.text.contains("CSeq: ") && e.text.contains(" OPTIONS")) {
                log("SIP \(e.peer): \(first)")
            }
        case TELRISESIP_REGISTER_OK:
            connectRetry?.cancel(); connectRetry = nil
            connectFailures = 0
            // Antwort auf das Abmelden während eines Gesprächs (setDoNotDisturb)
            if doNotDisturb {
                let signOff = signOffPending
                signOffPending = false
                registration = signOff ? .progress : .doNotDisturb      // .progress: applyAccount meldet zuerst ab
                if signOff { if entries.isEmpty { applyAccount() } else { applyAfterCalls = true; _ = telrisesip_unregister() } }
                return
            }
            if registration != .ok { log(L("Registrierung: Ok \(e.text)")) }
            hauptFehler = 0
            zweitWaehlen(false)
            registration = .ok
        case TELRISESIP_REGISTER_FAIL:
            log(L("Registrierung: Failed \(e.text)"))
            registration = .failed(e.text)
            if !(e.text.prefix(3).allSatisfy(\.isNumber) && e.text.count >= 3) { hauptWeg() }
            // Keine SIP-Antwort, sondern ein Verbindungsfehler (Kamailio startet neu, Netz weg: "Connection refused [61]",
            // "Broken pipe [32]"): bald wieder versuchen (5, 10, 20 … höchstens 60 s) statt auf baresips lange Pause zu
            // warten. Ablehnungen des Servers (401/403 …) nicht – fail2ban zählt sie als Fehlversuche.
            let sipStatus = e.text.prefix(3).allSatisfy(\.isNumber) && e.text.count >= 3
            let retryConnect = !sipStatus && accountActive
            if retryConnect, connectRetry == nil {
                let delay = min(60, 5 * pow(2, Double(min(connectFailures, 4))))
                connectFailures += 1
                let item = DispatchWorkItem { [weak self] in
                    MainActor.assumeIsolated {
                        guard let self else { return }
                        self.connectRetry = nil
                        self.log(L("Erneuter Anmeldeversuch (Verbindungsfehler)"))
                        // Nach einem Verbindungsfehler die Verbindungen verwerfen: telrisesip_register allein schrieb
                        // nach dem Aufwachen durch den Push wieder in die tote TLS-Verbindung („Broken pipe“)
                        // (nicht, solange über den Zweitserver telefoniert wird: das risse auch dessen Verbindung ab)
                        if !self.zweitAktiv { self.ensureRegistered() } else { _ = telrisesip_register() }
                    }
                }
                connectRetry = item
                DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: item)
            }
        case TELRISESIP_REGISTER2_OK:
            if !zweitAngemeldet { log(L("Zweitserver: angemeldet")) }
            zweitAngemeldet = true
            ClientAPI.zweitserver(angemeldet: true, zuerst: zweitAktiv)
            if case .failed = registration { hauptWeg() } else if hauptFehler >= 2 { hauptWeg() }
        case TELRISESIP_REGISTER2_FAIL:
            if zweitAngemeldet { log(L("Zweitserver: \(e.text)")) }
            zweitAngemeldet = false
            if zweitAktiv { zweitWaehlen(false); registration = .failed(L("kein Server erreichbar")) }
            ClientAPI.zweitserver(angemeldet: false, zuerst: false)
        case TELRISESIP_UNREGISTERED:
            registration = doNotDisturb ? .doNotDisturb : .cleared
        case TELRISESIP_NOTIFY:
            if let id = Int(e.callId) { subHandlers[id]?.notify(e.text) }
        case TELRISESIP_SUB_CLOSED:
            if let id = Int(e.callId), let h = subHandlers.removeValue(forKey: id) { h.closed(e.text) }
        default:
            handleCallEvent(e)
        }
    }

    private func handleCallEvent(_ e: TelrisesipEvent) {
        let id = e.callId
        guard !id.isEmpty else { return }
        let callKit = CallCenter.shared
        var entry = entries[id]
        let newState: CallState?
        switch e.kind {
        case TELRISESIP_CALL_INCOMING:
            #if os(iOS)
            pushPending[id] = nil
            #endif
            if let zeit = abgelehnt.removeValue(forKey: id), Date().timeIntervalSince(zeit) < 120 {
                // schon nach dem Push abgelehnt, bevor das INVITE da war: nicht noch einmal klingeln
                DispatchQueue.global(qos: .userInitiated).async { _ = telrisesip_hangup(id, 603) }
                return
            }
            if entry == nil {
                let c = Entry(id: id, remoteURI: e.peer, displayName: e.text, incoming: true, state: .IncomingReceived)
                entries[id] = c; order.append(id); entry = c
            }
            newState = .IncomingReceived
            callKit.reportIncoming(callId: id, handle: Self.party(of: e.peer), displayName: e.text,
                                   hasVideo: settings.videoEnabled && telrisesip_call_video_active(id))
        case TELRISESIP_CALL_OUTGOING:
            newState = .OutgoingProgress
            callKit.reportOutgoingStarted(callId: id)
        case TELRISESIP_CALL_RINGING: newState = .OutgoingRinging
        case TELRISESIP_CALL_PROGRESS: newState = entry?.incoming == true ? .IncomingEarlyMedia : .OutgoingEarlyMedia
        case TELRISESIP_CALL_ESTABLISHED:
            entry?.established = Date()
            newState = .StreamsRunning
            if entry?.incoming == false { callKit.reportOutgoingConnected(callId: id) }
            if micMuted { _ = telrisesip_mute(id, true) }
            startDurationTimer()
            if let n = nachwahl, entry?.incoming == false {
                nachwahl = nil
                if Self.party(of: entry?.remoteURI ?? "") == n.nummer {        // PIN der Konferenz, wenn die Ansage läuft
                    DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { [weak self] in self?.sendDTMF(n.ziffern, callId: id) }
                }
            }
            if videoAfterTakeover.remove(id) != nil {
                // Kurz warten, bis die CME ihr re-INVITE zur Gegenstelle abgeschlossen hat
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                    guard let self, self.call(withId: id) != nil, !telrisesip_call_video(id) else { return }
                    self.log(L("Übernommen ohne Video – Video nachfordern"))
                    self.setVideo(callId: id, enabled: true)
                }
            }
        case TELRISESIP_CALL_HOLD:
            entry?.heldRemote = true; newState = .PausedByRemote
        case TELRISESIP_CALL_RESUME:
            entry?.heldRemote = false; newState = .StreamsRunning
        case TELRISESIP_CALL_MENC:
            newState = nil
        case TELRISESIP_CALL_DTMF:
            newState = nil
        case TELRISESIP_CALL_CLOSED:
            videoAfterTakeover.remove(id)
            newState = .End
        default:
            newState = nil
        }
        guard let entry else { return }
        if !e.peer.isEmpty, entry.remoteURI.isEmpty { entry.remoteURI = e.peer }
        if let newState {
            entry.state = newState
            log("Call \(id.prefix(8)): \(newState) \(e.text)")
        }
        var info = [CChar](repeating: 0, count: 128)
        if newState != .End, telrisesip_call_info(id, &info, info.count) == 0 { entry.info = String(cString: info) }
        refreshCalls()
        if let newState { notifyHandlers(entry, newState) }
        if newState == .End {
            if entry.heldLocal { reportHeld(callId: id, held: false) }
            callKit.reportEnded(callId: id, failed: false)
            #if os(iOS)
            recentlyEnded[id] = Date()
            recentlyEnded = recentlyEnded.filter { Date().timeIntervalSince($0.value) < 120 }
            #endif
            // wie liblinphone: kurz "End", dann "Released" und weg
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
                MainActor.assumeIsolated {
                    guard let self, let c = self.entries[id] else { return }
                    c.state = .Released
                    self.refreshCalls()
                    self.notifyHandlers(c, .Released)
                    self.entries[id] = nil
                    self.order.removeAll { $0 == id }
                    self.refreshCalls()
                    callKit.forget(callId: id)
                    if self.applyAfterCalls, self.entries.isEmpty {
                        self.applyAfterCalls = false
                        self.applyAccount()
                    }
                }
            }
        }
    }

    private func notifyHandlers(_ c: Entry, _ state: CallState) {
        guard let info = calls.first(where: { $0.id == c.id }) else { return }
        callStateHandlers.forEach { $0(info, state) }
    }

    /// Gegenstelle für Anzeige und Anrufliste: Rufnummer bzw. bei Namen die ganze Adresse (konferenz@example.de),
    /// damit die Wahl aus der Anrufliste wieder dorthin geht
    static func party(of uri: String) -> String {
        let u = user(of: uri)
        // Anrufer von draußen: Kamailio legt die ganze Adresse in den Benutzerteil (max%40example.com@CME),
        // weil die CME die Domain durch ihre IP ersetzt
        if u.lowercased().contains("%40"), let d = u.removingPercentEncoding, d.contains("@") { return d.lowercased() }
        guard u.contains(where: { $0.isLetter }) else { return u }
        var s = uri
        if let r = s.range(of: "<") { s = String(s[r.upperBound...]) }
        guard let at = s.firstIndex(of: "@") else { return u }
        let host = s[s.index(after: at)...].prefix { !";>:".contains($0) }
        return host.isEmpty ? u : "\(u)@\(host)".lowercased()
    }

    private static func user(of uri: String) -> String {
        var s = uri
        if let r = s.range(of: "<") { s = String(s[r.upperBound...]) }
        if let r = s.range(of: ":") { s = String(s[r.upperBound...]) }
        return s.components(separatedBy: CharacterSet(charactersIn: "@;>")).first ?? uri
    }

    /// "codec=G722/16000 menc=srtp" -> ("G.722 16 kHz", "srtp")
    private static func parseInfo(_ s: String) -> (codec: String, menc: String) {
        var codec = "–", menc = "none"
        for part in s.split(separator: " ") {
            let kv = part.split(separator: "=", maxSplits: 1).map(String.init)
            guard kv.count == 2 else { continue }
            if kv[0] == "codec" {
                let c = kv[1].split(separator: "/").map(String.init)
                if c.count >= 2, c[0] != "-", let hz = Int(c[1]) { codec = "\(c[0] == "G722" ? "G.722" : c[0]) \(hz / 1000) kHz" }
            } else if kv[0] == "menc" { menc = kv[1] }
        }
        return (codec, menc)
    }

    /// "vcodec=H264" aus telrisesip_call_info, zur Anzeige als "H.264"
    private static func videoCodec(_ info: String) -> String? {
        for part in info.split(separator: " ") where part.hasPrefix("vcodec=") {
            let v = String(part.dropFirst(7))
            switch v.uppercased() {
            case "-": return nil
            case "H264": return "H.264"
            case "H265": return "H.265"
            default: return v
            }
        }
        return nil
    }

    /// iOS: nach dem Push abgelehnt, das INVITE kommt noch
    var abgelehnt: [String: Date] = [:]
    /// iOS: eingehende Anrufe, die CallKit noch nicht angenommen hat (siehe CallKitProvider.reportIncoming)
    var callKitOffen: Set<String> = []

    /// Einmal ausführen, wenn kein Gespräch mehr läuft (Neuanmeldung mit neuen Einstellungen)
    var nachGespraech: (() -> Void)?

    /// Codecs laufender Gespräche: Das Video wechselt erst nach dem Aufbau von H.264 zu H.265 (codec_pruefen in telrisesip.c).
    /// Nicht im Hauptthread, telrisesip_call_info wartet auf baresip.
    private var codecsUnterwegs = false
    private func codecsLesen() {
        let ids = entries.filter { $0.value.established != nil && $0.value.state != .End && $0.value.state != .Released }.map(\.key)
        guard !ids.isEmpty, !codecsUnterwegs else { return }
        codecsUnterwegs = true
        DispatchQueue.global(qos: .utility).async {
            var stand: [String: String] = [:]
            for id in ids {
                var info = [CChar](repeating: 0, count: 128)
                if telrisesip_call_info(id, &info, info.count) == 0 { stand[id] = String(cString: info) }
            }
            let neu = stand
            Task { @MainActor in
                let m = SIPManager.shared
                m.codecsUnterwegs = false
                for (id, info) in neu { m.entries[id]?.info = info }
            }
        }
    }

    /// Gespräch, dessen Video gerade zu sehen ist
    private var bildRuf: String?

    /// Letztes Bild wegnehmen, sobald sein Gespräch kein Video mehr hat, und noch einmal vor dem nächsten Gespräch
    /// (dazwischen kann ein verspätetes Bild ankommen). Sonst war das im letzten Gespräch geteilte Fenster zu
    /// sehen, bis das erste neue Bild kam (26.12.).
    private func altesBildWeg(vorherOhne: Bool) {
        let neu = calls.first(where: \.hasVideo)?.id
        if (vorherOhne && !calls.isEmpty) || (bildRuf != nil && neu != bildRuf) { VideoRenderer.shared.clear() }
        bildRuf = neu
    }

    func refreshCalls() {
        let vorherOhne = calls.isEmpty
        calls = order.compactMap { id in
            guard let c = entries[id], !callKitOffen.contains(id) else { return nil }
            let (codec, menc) = Self.parseInfo(c.info)
            let duration = c.established.map { Int(Date().timeIntervalSince($0)) } ?? 0
            var details: [String] = []
            if c.established != nil {
                details.append("Audio: \(codec)")
                if let v = Self.videoCodec(c.info) { details.append("Video: \(v)") }
                details.append(menc == "srtp" ? L("Verschlüsselung: SRTP") : L("Verschlüsselung: keine"))
            }
            details.append(L("Gegenstelle: \(c.remoteURI)"))
            var state = c.state
            if c.heldLocal, state == .StreamsRunning || state == .PausedByRemote { state = .Paused }
            return CallInfo(id: id, remote: Self.party(of: c.remoteURI), displayName: c.displayName, state: state,
                            isIncoming: c.incoming, hasVideo: c.established != nil && telrisesip_call_video_active(id),
                            sendsVideo: c.established != nil && telrisesip_call_video_sending(id), isPaused: c.heldLocal,
                            audioCodec: codec, videoCodec: "–", duration: duration, isRecording: recordingCalls.contains(id),
                            mediaDetails: details)
        }
        altesBildWeg(vorherOhne: vorherOhne)
        recordingCalls.formIntersection(Set(calls.map(\.id)))
        updateRinger()
        // ohne Gespräch: Stummschaltung zurücksetzen, sonst begänne der nächste Anruf stumm
        if calls.isEmpty, let f = nachGespraech { nachGespraech = nil; f() }
        if calls.isEmpty { durationTimer?.invalidate(); durationTimer = nil; speakerOn = false; if micMuted { micMuted = false } }
    }

    private func startDurationTimer() {
        guard durationTimer == nil else { return }
        durationTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { _ in
            Task { @MainActor in
                SIPManager.shared.codecsLesen()
                SIPManager.shared.refreshCalls()
            }
        }
    }

    static func errText(_ err: Int32) -> String {
        String(cString: strerror(err)) + " (\(err))"
    }

    /// Sperre: zwei gleichzeitige Aufrufer (Start, Provisionierung) dürfen nie zwei verschiedene UUIDs anlegen
    private nonisolated static let instanceLock = OSAllocatedUnfairLock()

    nonisolated static var sipInstanceUUID: String {
        instanceLock.withLock {
            let key = "sipInstanceUUID"
            if let u = UserDefaults.standard.string(forKey: key) { return u }
            let u = UUID().uuidString.lowercased()
            UserDefaults.standard.set(u, forKey: key)
            return u
        }
    }

    func log(_ line: String) {
        let df = DateFormatter(); df.dateFormat = "HH:mm:ss"
        lastLog.append("\(df.string(from: Date())) \(line)")
        if lastLog.count > 500 { lastLog.removeFirst(lastLog.count - 500) }
        #if os(macOS)
        // im Systemprotokoll lesbar (NSLog erscheint dort als <private>): log stream --predicate 'subsystem == "org.telrise.softphone"'
        Self.osLog.notice("\(line, privacy: .public)")
        #else
        NSLog("[Telrise] %@", line)   // devicectl --console zeigt stderr
        #endif
    }
    #if os(macOS)
    private static let osLog = Logger(subsystem: "org.telrise.softphone", category: "sip")
    #endif
}

#if os(iOS)
/// PushKit-Delegate (Queue .main): Token und eingehende VoIP-Pushes an den SIPManager
final class VoIPPushDelegate: NSObject, PKPushRegistryDelegate {
    func pushRegistry(_ registry: PKPushRegistry, didUpdate pushCredentials: PKPushCredentials, for type: PKPushType) {
        let hex = pushCredentials.token.map { String(format: "%02x", $0) }.joined()
        MainActor.assumeIsolated { SIPManager.shared.pushToken(hex) }
    }

    func pushRegistry(_ registry: PKPushRegistry, didInvalidatePushTokenFor type: PKPushType) {
        MainActor.assumeIsolated { SIPManager.shared.pushToken(nil) }
    }

    func pushRegistry(_ registry: PKPushRegistry, didReceiveIncomingPushWith payload: PKPushPayload,
                      for type: PKPushType, completion: @escaping () -> Void) {
        MainActor.assumeIsolated { SIPManager.shared.incomingPush(payload.dictionaryPayload) }
        completion()
    }
}
#endif

/// Ereignis aus dem baresip-Thread (Strings schon kopiert)
fileprivate struct TelrisesipEvent: Sendable {
    let kind: telrisesip_event
    let callId: String
    let peer: String
    let text: String
}

/// C-Rückruf (baresip-Thread): nur kopieren und an den Main-Thread geben
private let telrisesipCallback: @convention(c) (Int32, UnsafePointer<CChar>?, UnsafePointer<CChar>?,
                                            UnsafePointer<CChar>?, UnsafeMutableRawPointer?) -> Void = { ev, cid, peer, text, _ in
    let e = TelrisesipEvent(kind: telrisesip_event(rawValue: UInt32(ev)),
                        callId: cid.map { String(cString: $0) } ?? "",
                        peer: peer.map { String(cString: $0) } ?? "",
                        text: text.map { String(cString: $0) } ?? "")
    DispatchQueue.main.async { MainActor.assumeIsolated { SIPManager.shared.handle(e) } }
}
