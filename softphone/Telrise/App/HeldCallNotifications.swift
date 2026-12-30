import Foundation
import UIKit
import CallKit
@preconcurrency import UserNotifications

/// Mitteilung „Max Handy – Gehalten, tippen zum Übernehmen“: Hält ein anderes Gerät der Shared Line ein Gespräch
/// (Tischtelefon, Mac, Gigaset), meldet telrise das per normalem Push (Kategorie HELD_CALL, Daten unter "held").
/// "Übernehmen" startet über CallKit ein INVITE mit "Replaces" – CME verbindet den Anrufer mit dem iPhone.
/// Wird das Gespräch dort fortgesetzt oder beendet, kommt ein stiller Push ("heldEnd") und die Mitteilung verschwindet.
@MainActor
final class HeldCallNotifications: NSObject, ObservableObject {
    static let shared = HeldCallNotifications()
    /// Gehaltene Gespräche anderer Geräte, zu denen eine Mitteilung vorliegt – die App zeigt sie mit „Übernehmen“
    /// an (wie der Toast auf dem Mac)
    @Published private(set) var held: [SIPManager.HeldLineCall] = []
    nonisolated static let category = "HELD_CALL"
    nonisolated static let takeOverAction = "TAKEOVER"
    /// „Anna wartet in der Lobby von team“ (telrise, Tab Jitsi → Benachrichtigen): Tippen öffnet den Raum
    nonisolated static let lobbyCategory = "JITSI_LOBBY"
    nonisolated static let openAction = "OPEN"
    /// Neue Nachricht (Chat intern): Daten unter "chat" = {von, id}, thread-id `chat-<von>`
    nonisolated static let chatCategory = "CHAT"

    /// Zuletzt von iOS vergebener Push-Token (hex) – wird bei jeder Einstellungs-Aktualisierung an telrise gemeldet.
    private(set) var token = ""
    private var sentFor = ""
    private var wiederholung: Task<Void, Never>?

    private var env: String {
        #if DEBUG
        return "sandbox"
        #else
        return "prod"
        #endif
    }

    func setup(_ application: UIApplication) {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        let take = UNNotificationAction(identifier: Self.takeOverAction, title: L("Übernehmen"), options: [.foreground])
        center.setNotificationCategories([
            UNNotificationCategory(identifier: Self.category, actions: [take], intentIdentifiers: [], options: []),
            UNNotificationCategory(identifier: Self.lobbyCategory,
                                   actions: [UNNotificationAction(identifier: Self.openAction, title: L("Raum öffnen"), options: [.foreground])],
                                   intentIdentifiers: [], options: []),
            UNNotificationCategory(identifier: Self.chatCategory, actions: [], intentIdentifiers: [], options: []),
            UNNotificationCategory(identifier: UhrBruecke.anrufKategorie,
                                   actions: [UNNotificationAction(identifier: UhrBruecke.ablehnen, title: L("Ablehnen"), options: [.destructive])],
                                   intentIdentifiers: [], options: [])
        ])
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        application.registerForRemoteNotifications()
    }

    func didRegister(token data: Data) {
        token = data.map { String(format: "%02x", $0) }.joined()
        sendToken()
    }

    /// An telrise melden (nur Mobilgeräte über das Push-Gateway mit Gerätenamen); nach Änderungen erneut.
    func sendToken() {
        let s = PhoneSettings.shared
        guard !token.isEmpty, !s.deviceLabel.isEmpty, s.hasTelrise else { return }
        let key = "\(s.deviceLabel)|\(token)|\(env)|\(s.telriseURL)"      // Sprache ändert sich nur mit einem Neustart der App
        guard key != sentFor else { return }
        let device = s.deviceLabel, token = token, env = env
        Task { @MainActor in
            do {
                try await ClientAPI.registerPush(device: device, token: token, env: env)
                self.sentFor = key
                SIPManager.shared.log(L("Mitteilungen: Push-Token an telrise gemeldet (\(env))"))
            } catch {
                SIPManager.shared.log(L("Mitteilungen: Push-Token nicht gemeldet: \(error.localizedDescription)"))
                // ohne Token kommt keine Mitteilung an: weiter versuchen
                self.wiederholung?.cancel()
                self.wiederholung = Task { @MainActor in
                    try? await Task.sleep(for: .seconds(30))
                    if !Task.isCancelled { self.sendToken() }
                }
            }
        }
    }

    /// Stiller Push "heldEnd": Mitteilung zu diesem Gespräch entfernen.
    func handleBackground(_ userInfo: [AnyHashable: Any]) -> Bool {
        guard let end = userInfo["heldEnd"] as? [String: Any], let callId = end["callId"] as? String else { return false }
        ended(callId: callId)
        return true
    }

    private func ended(callId: String) {
        removeNotifications(callId: callId)
        held.removeAll { $0.callId == callId }
    }

    /// „Nicht stören“ eingeschaltet: alle Angebote zum Übernehmen entfernen
    func clearAll() {
        for h in held { removeNotifications(callId: h.callId) }
        held = []
    }

    /// Gehaltenes Gespräch übernehmen (aus der App oder der Mitteilung)
    func takeOver(_ h: SIPManager.HeldLineCall) {
        held.removeAll { $0.callId == h.callId }
        removeNotifications(callId: h.callId)
        SIPManager.shared.start()
        CallKitProvider.shared.startTakeover(h)
    }

    /// In der App ausblenden (die Mitteilung verschwindet mit)
    func dismiss(_ h: SIPManager.HeldLineCall) {
        held.removeAll { $0.callId == h.callId }
        removeNotifications(callId: h.callId)
    }

    /// Beim Öffnen der App: noch zugestellte Mitteilungen übernehmen
    func reloadDelivered() {
        UNUserNotificationCenter.current().getDeliveredNotifications { list in
            let calls = list.filter { $0.request.content.categoryIdentifier == Self.category }
                .compactMap { Self.held(from: $0.request.content.userInfo) }
            Task { @MainActor in self.held = calls }
        }
    }

    private func remember(_ h: SIPManager.HeldLineCall) {
        held.removeAll { $0.callId == h.callId }
        held.insert(h, at: 0)
    }

    private func removeNotifications(callId: String) {
        UNUserNotificationCenter.current().getDeliveredNotifications { list in
            let ids = list.filter { n in
                (n.request.content.userInfo["held"] as? [String: Any])?["callId"] as? String == callId
            }.map { $0.request.identifier }
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ids)
        }
    }

    nonisolated private static func held(from userInfo: [AnyHashable: Any]) -> SIPManager.HeldLineCall? {
        guard let h = userInfo["held"] as? [String: Any],
              let callId = h["callId"] as? String, let uri = h["remoteURI"] as? String, !uri.isEmpty else { return nil }
        return SIPManager.HeldLineCall(callId: callId, localTag: h["localTag"] as? String ?? "",
                                       remoteTag: h["remoteTag"] as? String ?? "", remoteURI: uri,
                                       remoteName: h["remoteName"] as? String ?? "", holder: h["holder"] as? String ?? "")
    }
}

extension HeldCallNotifications: UNUserNotificationCenterDelegate {
    /// Auch bei geöffneter App als Banner zeigen.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        let info = notification.request.content.userInfo
        if info["heldEnd"] != nil {         // ersetzt nur die alte Mitteilung, bei offener App nichts anzeigen
            let end = (info["heldEnd"] as? [String: Any])?["callId"] as? String ?? ""
            Task { @MainActor in HeldCallNotifications.shared.ended(callId: end) }
            return completionHandler([])
        }
        if let h = Self.held(from: info) {
            Task { @MainActor in HeldCallNotifications.shared.remember(h) }
        }
        if notification.request.content.categoryIdentifier == Self.chatCategory {
            // Eine Nachricht darf nie die Audio-Sitzung anfassen: nur Anzeige, Ton nur ohne Gespräch
            let von = ChatModell.normal((info["chat"] as? [String: Any])?["von"] as? String ?? "")
            let box = HandlerBox(completionHandler)
            Task { @MainActor in
                let chat = ChatModell.shared
                if chat.aktiv, !von.isEmpty, chat.offen == von {
                    // Unterhaltung ist offen: nichts zeigen (auf Wunsch kurzer Ton), als gelesen melden (sobald die Nachricht geladen ist)
                    Task { @MainActor in
                        _ = await chat.aktualisieren()
                        chat.gelesen(mit: von)
                    }
                    box.handler(PhoneSettings.shared.chatTon && !Self.imGespraech ? [.sound] : [])
                } else {
                    Task { await chat.aktualisieren() }
                    box.handler(Self.imGespraech ? [.banner, .list] : [.banner, .sound, .list])
                }
            }
            return
        }
        completionHandler([.banner, .sound, .list])
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        let content = response.notification.request.content
        let action = response.actionIdentifier
        let take = action == HeldCallNotifications.takeOverAction || action == UNNotificationDefaultActionIdentifier
        if content.categoryIdentifier == HeldCallNotifications.category, take,
           let h = Self.held(from: content.userInfo) {
            Task { @MainActor in HeldCallNotifications.shared.takeOver(h) }
        }
        if content.categoryIdentifier == UhrBruecke.anrufKategorie, let id = content.userInfo["anruf"] as? String {
            Task { @MainActor in UhrBruecke.shared.mitteilung(action, callId: id) }
        }
        if content.categoryIdentifier == HeldCallNotifications.chatCategory,
           action == UNNotificationDefaultActionIdentifier,
           let info = content.userInfo["chat"] as? [String: Any] {
            let von = info["von"] as? String ?? ""
            let id = (info["id"] as? NSNumber)?.intValue
            Task { @MainActor in
                if !von.isEmpty { ChatNavigation.shared.oeffnen(von) }
                else if let id { await ChatNavigation.shared.oeffnen(id: id) }
            }
        }
        if content.categoryIdentifier == HeldCallNotifications.lobbyCategory,
           action == HeldCallNotifications.openAction || action == UNNotificationDefaultActionIdentifier,
           let s = (content.userInfo["lobby"] as? [String: Any])?["url"] as? String,
           let url = URL(string: s), url.scheme == "https" {
            Task { @MainActor in UIApplication.shared.open(url) }
        }
        completionHandler()
    }
}

/// Läuft ein Gespräch (CallKit, also auch ein fremdes, oder die App selbst)? Dann gibt es für Nachrichten
/// kein Geräusch.
extension HeldCallNotifications {
    @MainActor static var imGespraech: Bool {
        !SIPManager.shared.calls.isEmpty || CXCallObserver().calls.contains { !$0.hasEnded }
    }
}

/// Der Abschluss-Handler von UserNotifications ist nicht Sendable, darf aber auf dem Hauptthread aufgerufen werden.
private final class HandlerBox: @unchecked Sendable {
    let handler: (UNNotificationPresentationOptions) -> Void
    init(_ h: @escaping (UNNotificationPresentationOptions) -> Void) { handler = h }
}
