import SwiftUI
import UIKit
import Intents
import Combine

@main
struct TelriseApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(SIPManager.shared)
                .environmentObject(PhoneSettings.shared)
                .environmentObject(LocalPushController.shared)
                // Anrufen aus "Zuletzt", Kontakte, Siri (INStartCallIntent)
                .onContinueUserActivity("INStartCallIntent") { CallRouter.handle(activity: $0) }
                // tel:-Links, wenn Telrise Softphone die Standard-App für Anrufe ist (iOS 18.2+)
                .onOpenURL { CallRouter.handle(url: $0) }
        }
    }
}

@MainActor
enum CallRouter {
    static func handle(activity: NSUserActivity) {
        guard let intent = activity.interaction?.intent else { return }
        var handle: String?
        var video = false
        if let i = intent as? INStartCallIntent {
            handle = i.contacts?.first?.personHandle?.value
            video = i.callCapability == .videoCall
        }   // INStartAudio-/INStartVideoCallIntent schickt iOS seit 13 nicht mehr (alles kommt als INStartCallIntent)
        guard let number = handle.map(clean), !number.isEmpty else { return }
        CallKitProvider.shared.startOutgoing(number: number, video: video)
    }

    static func handle(url: URL) {
        // Einrichtung per QR-Code/Link aus telrise (Kamera-App öffnet telrise://setup?…)
        if let link = SetupLink(url) {
            confirmSetup(link)
            return
        }
        guard let scheme = url.scheme?.lowercased(), ["tel", "telprompt", "sip", "telrise"].contains(scheme) else { return }
        var s = url.absoluteString
        if let r = s.range(of: ":") { s = String(s[r.upperBound...]) }
        s = s.replacingOccurrences(of: "//", with: "").removingPercentEncoding ?? s
        if scheme == "telrise", s.hasPrefix("dial/") { s = String(s.dropFirst(5)) }
        if let semi = s.firstIndex(of: ";") { s = String(s[..<semi]) }
        let nachwahl = DialInput.nachwahl(&s)
        let number = clean(s)
        guard !number.isEmpty else { return }
        guard DialInput.linkAllowed(s), DialInput.linkAllowed(number) else {
            SIPManager.shared.log(L("Link mit Steuercode nicht gewählt"))
            return
        }
        // Erst nachfragen: Ein Link (Webseite, Mail, andere App) soll nicht von selbst wählen
        let alert = UIAlertController(title: L("Nummer aus einem Link anrufen?"), message: number, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: L("Abbrechen"), style: .cancel))
        alert.addAction(UIAlertAction(title: L("Anrufen"), style: .default) { _ in
            SIPManager.shared.nachwahl = nachwahl.isEmpty ? nil : (number, nachwahl)
            CallKitProvider.shared.startOutgoing(number: number, video: false)
        })
        let root = UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first?.rootViewController
        var top = root
        while let p = top?.presentedViewController { top = p }
        top?.present(alert, animated: true)
    }

    /// Rückfrage vor dem Übernehmen der Einrichtung (ein fremder Link soll die App nicht umstellen)
    static func confirmSetup(_ link: SetupLink) {
        let alert = UIAlertController(title: L("Telrise Softphone einrichten?"), message: link.summary, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: L("Abbrechen"), style: .cancel))
        alert.addAction(UIAlertAction(title: L("Einrichten"), style: .default) { _ in link.apply() })
        let root = UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first?.rootViewController
        var top = root
        while let p = top?.presentedViewController { top = p }
        top?.present(alert, animated: true)
    }

    /// "+49 711 1234-5" -> "+4971112345"; sip:21@... -> 21
    static func clean(_ s: String) -> String {
        if DialInput.isAddress(s) { return DialInput.uriChars(s) }   // URI-Wahl (name@domain) aus „Zuletzt“/Siri
        var v = s
        if v.lowercased().hasPrefix("sip:") { v = String(v.dropFirst(4)) }
        if let at = v.firstIndex(of: "@") { v = String(v[..<at]) }
        let plus = v.trimmingCharacters(in: .whitespaces).hasPrefix("+")
        let digits = v.filter { "0123456789*#".contains($0) }
        return (plus ? "+" : "") + digits
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    private var cancellables = Set<AnyCancellable>()

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        Sprache.anwenden()
        // Reihenfolge wichtig: CallKit-Provider und Local-Push-Delegate müssen stehen,
        // bevor iOS einen per Push gestarteten Anruf zustellt.
        _ = CallKitProvider.shared
        // Anrufliste der App (iPad/Vision Pro haben keine Telefon-App mit „Zuletzt“)
        SIPManager.shared.addCallStateHandler { call, state in
            MainActor.assumeIsolated {
                switch state {
                case .StreamsRunning: CallHistory.shared.softphoneConnected(id: call.id)
                case .Released:
                    CallHistory.shared.softphoneEnded(
                        id: call.id, incoming: call.isIncoming, number: call.remote, name: call.displayName,
                        start: Date().addingTimeInterval(-TimeInterval(call.duration)), duration: call.duration)
                default: break
                }
            }
        }
        SIPManager.shared.start()
        LocalPushController.shared.load()
        MainActor.assumeIsolated {
            // Mitteilungen „gehalten – übernehmen“ (normaler Push, Token an telrise)
            HeldCallNotifications.shared.setup(application)
            // Anmeldestatus in der Einstellungen-App anzeigen
            SIPManager.shared.$registration
                .removeDuplicates()
                .sink { PhoneSettings.shared.publishStatus($0.label) }
                .store(in: &cancellables)
            // Änderungen aus der Einstellungen-App übernehmen
            NotificationCenter.default.publisher(for: UserDefaults.didChangeNotification)
                .debounce(for: .milliseconds(400), scheduler: RunLoop.main)
                .sink { _ in MainActor.assumeIsolated { Self.settingsChanged() } }
                .store(in: &cancellables)
            UhrBruecke.shared.start()
            Provisioning.refresh()
            if SiriAnruf.an {
                Publishers.CombineLatest3(KollegenModell.shared.$kollegen.map { $0.map(\.name) }.removeDuplicates(),
                                          ChatModell.shared.$ziele.removeDuplicates(), ChatModell.shared.$gruppen.removeDuplicates())
                    .sink { _ in Task { @MainActor in SiriAnruf.namen() } }
                    .store(in: &cancellables)
                NotificationCenter.default.publisher(for: UIScene.didActivateNotification)
                    .sink { _ in Task { @MainActor in SiriAnruf.erlaubnis() } }
                    .store(in: &cancellables)
            }
        }
        return true
    }

    /// Siri: Anrufe und Nachrichten (nur mit CARPLAY=1)
    func application(_ application: UIApplication, handlerFor intent: INIntent) -> Any? {
        switch intent {
        case is INStartCallIntent, is INSearchCallHistoryIntent: return SiriAnruf.shared
        case is INSendMessageIntent, is INSearchForMessagesIntent, is INSetMessageAttributeIntent: return SiriNachrichten.shared
        default: return nil
        }
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        MainActor.assumeIsolated { HeldCallNotifications.shared.didRegister(token: deviceToken) }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        MainActor.assumeIsolated { SIPManager.shared.log(L("Mitteilungen: kein Push-Token (\(error.localizedDescription))")) }
    }

    /// Stiller Push "heldEnd": Gespräch läuft wieder bzw. ist beendet – Mitteilung entfernen.
    func application(_ application: UIApplication, didReceiveRemoteNotification userInfo: [AnyHashable: Any],
                     fetchCompletionHandler completionHandler: @escaping (UIBackgroundFetchResult) -> Void) {
        if userInfo["server"] != nil {      // Serverdaten in telrise geändert: neu abrufen
            MainActor.assumeIsolated { Provisioning.refresh() }
            DispatchQueue.main.asyncAfter(deadline: .now() + 20) { completionHandler(.newData) }
            return
        }
        let handled = MainActor.assumeIsolated { HeldCallNotifications.shared.handleBackground(userInfo) }
        completionHandler(handled ? .newData : .noData)
    }

    func applicationDidBecomeActive(_ application: UIApplication) {
        MainActor.assumeIsolated {
            Self.settingsChanged()
            Provisioning.refresh()
        }
    }

    func applicationWillEnterForeground(_ application: UIApplication) {
        MainActor.assumeIsolated { SIPManager.shared.ensureRegistered() }
    }

    @MainActor private static var lastBundle = ""

    @MainActor
    private static func settingsChanged() {
        Sprache.anwenden()
        let s = PhoneSettings.shared
        let fp = s.settingsBundleFingerprint
        guard fp != lastBundle else { return }
        lastBundle = fp
        let before = (s.telriseURL, s.appToken, s.extensionNumber, s.deviceLabel)
        let konto = s.readSettingsBundle()
        // Zugang, Nummer oder Gerätename geändert: erst von telrise holen, dann anmelden (sonst mit den alten Daten)
        let neuHolen = (s.telriseURL, s.appToken, s.extensionNumber, s.deviceLabel) != before
            && s.hasTelrise && !s.extensionNumber.isEmpty
        if konto {
            SIPManager.shared.applyMediaSettings()
            if !neuHolen { SIPManager.shared.applyAccount() }
        }
        if neuHolen { Provisioning.anmelden() }
        LocalPushController.shared.apply()
    }
}
