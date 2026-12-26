import AppKit
@preconcurrency import UserNotifications

/// „Anna wartet in der Lobby von team“: telrise meldet Gäste in der Lobby eines Jitsi-Raums (Tab Jitsi →
/// Benachrichtigen). Der Mac hat keinen Push, deshalb fragt die App per Long-Poll (/client/v1/events). Ein Klick
/// auf die Mitteilung öffnet den Raum im Browser.
/// Auf demselben Weg kommt „auf einem anderen Gerät gehalten“ (held/heldEnd) für den Toast „Übernehmen“.
@MainActor
final class LobbyWatcher: NSObject {
    static let shared = LobbyWatcher()
    nonisolated static let category = "JITSI_LOBBY"
    nonisolated static let openAction = "OPEN"
    private var task: Task<Void, Never>?

    func start() {
        guard task == nil else { return }
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.setNotificationCategories([
            UNNotificationCategory(identifier: Self.category,
                                   actions: [UNNotificationAction(identifier: Self.openAction, title: L("Raum öffnen"), options: [.foreground])],
                                   intentIdentifiers: [], options: [])
        ])
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        ChatModell.shared.beiNeuen = { [weak self] in self?.chatNeu($0) }
        task = Task { await self.loop() }
    }

    private func loop() async {
        var since = 0
        var ext = ""
        var failures = 0
        var lastOk = Date()
        /// zuletzt gemeldeter Stand der Besetztanzeige (unabhängig davon, ob das Laden der Liste klappte)
        var pStand: Int?
        var chatGeladen = false
        while !Task.isCancelled {
            let s = PhoneSettings.shared
            let now = s.extensionNumber.trimmingCharacters(in: .whitespaces)
            if now != ext { ext = now; since = 0; SIPManager.shared.clearHeldOnLine() }
            guard s.hasTelrise, !ext.isEmpty else {
                try? await Task.sleep(for: .seconds(30)); continue
            }
            do {
                var chatHolen = false
                // Präsenz nur bei geöffnetem Menüfenster mitfragen, sonst wie bisher
                let kollegen = KollegenModell.shared
                let beginn = Date()
                let r = try await ClientAPI.events(ext: ext, since: since, wait: since == 0 ? 0 : 25,
                                                   praesenz: kollegen.aktiv ? (pStand ?? -1) : nil)
                if kollegen.aktiv, let p = r.praesenz {
                    if p != kollegen.stand { kollegen.laden() }
                    pStand = p
                }
                // Absicherung: sofortige Antwort ohne Ereignisse darf nie zur Dauerabfrage werden
                if since > 0, r.events.isEmpty, Date().timeIntervalSince(beginn) < 1 {
                    try? await Task.sleep(for: .seconds(2))
                }
                if since == 0 { SIPManager.shared.log(L("Lobby: warte auf Mitteilungen für \(ext)")) }
                // telrise bewahrt Ereignisse 10 min auf. Nach einer längeren Lücke (Ruhezustand) kann ein "heldEnd"
                // fehlen, der Toast bliebe sonst stehen.
                if Date().timeIntervalSince(lastOk) > 540 { SIPManager.shared.clearHeldOnLine() }
                lastOk = Date()
                for e in r.events {
                    switch e.type {
                    case "lobby": show(e)
                    case "server": Provisioning.refresh()      // Serverdaten in telrise geändert
                    case "held", "heldEnd": SIPManager.shared.handleHeldEvent(e)
                    case "chat": chatHolen = true
                    default: break
                    }
                }
                since = max(r.last, 1)
                failures = 0
                // Chat: bei Ereignis, beim ersten Durchlauf und nach einem früheren Fehler neu holen
                let chat = ChatModell.shared
                if chat.an, chatHolen || chat.fehler != nil || !chatGeladen {
                    chatGeladen = true
                    await chat.aktualisieren()   // meldet neue über beiNeuen
                }
            } catch {
                failures += 1
                if failures == 1 { SIPManager.shared.log(L("Lobby: telrise nicht erreichbar: \(error.localizedDescription)")) }
                try? await Task.sleep(for: .seconds(min(60, 5 * failures)))
            }
        }
    }

    /// Neue fremde Nachrichten: offene Unterhaltung sofort gelesen, im Gespräch nur Banner ohne Ton, sonst
    /// Mitteilung mit Ton. Sind die Mitteilungen der App in macOS ausgeschaltet, zeigt sie ihr eigenes Banner mit Ton. Der Text steht nie im Protokoll.
    private func chatNeu(_ neu: [ChatNachricht]) {
        let chat = ChatModell.shared
        var ton = false
        for m in neu {
            if chat.aktiv, chat.offen == m.von, UserDefaults.standard.string(forKey: "menuPanelList") == "chat" {
                ton = true
                chat.gelesen(mit: m.von)
                continue
            }
            let name = chat.name(von: m.von).isEmpty ? chat.anzeige(von: m.von) : chat.name(von: m.von)
            let ganz = chat.vorschau(m)
            let text = ganz.count <= 100 ? ganz : String(ganz.prefix(100)) + "…"
            SIPManager.shared.log(L("Chat: neue Nachricht von \(ChatModell.istGruppe(m.von) ? L("einer Gruppe") : ChatModell.istAdresse(m.von) ? L("einer Adresse") : m.von)"))
            if ToastController.shared.imGespraech {
                ToastController.shared.chatBanner(nummer: m.von, name: name, text: text, ton: false)
            } else {
                mitteilung(m, name: name, text: text)
            }
        }
        // Unterhaltung ist offen: keine Mitteilung, nur ein kurzer Ton (abschaltbar)
        if ton, PhoneSettings.shared.chatTon, !ToastController.shared.imGespraech, !SIPManager.shared.doNotDisturb {
            NSSound(named: "Pop")?.play()
        }
    }

    private func mitteilung(_ m: ChatNachricht, name: String, text: String) {
        Task { @MainActor in
            let e = await UNUserNotificationCenter.current().notificationSettings()
            let erlaubt = e.authorizationStatus == .authorized && e.alertSetting == .enabled && e.alertStyle != .none
            if !erlaubt {
                SIPManager.shared.log(L("Chat: Mitteilungen in macOS ausgeschaltet, eigenes Banner"))
                ToastController.shared.chatBanner(nummer: m.von, name: name, text: text, ton: true)
            } else {
                let c = UNMutableNotificationContent()
                c.title = name
                c.body = text
                c.sound = .default
                c.threadIdentifier = "chat-\(m.von)"
                c.userInfo = ["chat": m.von]
                try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "chat-\(m.id)", content: c, trigger: nil))
            }
        }
    }

    private func show(_ e: ClientAPI.AppEvent) {
        let room = e.room ?? ""
        let c = UNMutableNotificationContent()
        c.title = L("Lobby \(room)")
        c.body = L("\(e.name ?? L("Jemand")) wartet – klicken zum Öffnen")
        c.sound = .default
        c.categoryIdentifier = Self.category
        c.threadIdentifier = "lobby"
        if let u = e.url { c.userInfo = ["url": u] }
        SIPManager.shared.log(L("Lobby: \(e.name ?? "?") wartet in \(room)"))
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "lobby-\(e.id)", content: c, trigger: nil))
    }
}

extension LobbyWatcher: UNUserNotificationCenterDelegate {
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound, .list])
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping () -> Void) {
        let a = response.actionIdentifier
        if let nr = response.notification.request.content.userInfo["chat"] as? String {
            Task { @MainActor in
                StatusBarController.shared.chatZeigen(nr)
            }
            completionHandler()
            return
        }
        if a == Self.openAction || a == UNNotificationDefaultActionIdentifier,
           let s = response.notification.request.content.userInfo["url"] as? String,
           let url = URL(string: s), url.scheme == "https" {
            Task { @MainActor in NSWorkspace.shared.open(url) }
        }
        completionHandler()
    }
}
