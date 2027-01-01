import CarPlay
import Combine
import Intents
import UIKit

/// CarPlay: Kollegen, Anrufe, Voicemail und Nachrichten auf dem Bildschirm im Auto. Das Gespräch selbst zeigt iOS (CallKit).
/// Nur mit CARPLAY=1 gebaut sichtbar (Szene und Entitlement in project.yml, Apple gibt CarPlay auf Antrag frei).
/// Nachrichten liest und schreibt im Auto nur Siri (SiriNachrichten.swift), der Reiter zeigt deshalb nie Text.
@MainActor
final class CarPlaySzene: UIResponder, CPTemplateApplicationSceneDelegate {
    private var steuerung: CPInterfaceController?
    private var abos = Set<AnyCancellable>()
    private var abfrage: Task<Void, Never>?
    /// zuletzt gezeigter Inhalt je Reiter: nur bei Änderungen neu aufbauen, sonst springt die Liste beim Blättern
    private var gezeigt: [String: [String]] = [:]

    private let kollegen = CPListTemplate(title: nil, sections: [])
    private let anrufe = CPListTemplate(title: nil, sections: [])
    private let voicemail = CPListTemplate(title: "Voicemail", sections: [])
    private let nachrichten = CPListTemplate(title: nil, sections: [])
    private let reiter = CPTabBarTemplate(templates: [])

    // MARK: Verbindung

    func templateApplicationScene(_ scene: CPTemplateApplicationScene, didConnect controller: CPInterfaceController) {
        steuerung = controller
        SiriAnruf.carPlayGenutzt = true
        SIPManager.shared.ensureRegistered()
        Provisioning.refresh()

        kollegen.tabTitle = KollegenModell.shared.titel
        kollegen.tabImage = UIImage(systemName: "person.2.fill")
        anrufe.tabTitle = L("Anrufe")
        anrufe.tabImage = UIImage(systemName: "clock.fill")
        voicemail.tabTitle = "Voicemail"
        voicemail.tabImage = UIImage(systemName: "recordingtape")
        nachrichten.tabTitle = L("Nachrichten")
        nachrichten.tabImage = UIImage(systemName: "message.fill")
        aktualisieren()
        controller.setRootTemplate(reiter, animated: false, completion: nil)
        Task { await ChatModell.shared.aktualisieren() }

        // objectWillChange kommt vor der Änderung, deshalb erst im nächsten Durchlauf und gebündelt lesen
        Publishers.MergeMany(KollegenModell.shared.objectWillChange, CallHistory.shared.objectWillChange,
                             MediaLibrary.shared.objectWillChange, PhoneSettings.shared.objectWillChange,
                             ChatModell.shared.objectWillChange)
            .throttle(for: .milliseconds(300), scheduler: RunLoop.main, latest: true)
            .sink { [weak self] in Task { @MainActor in self?.aktualisieren() } }
            .store(in: &abos)
        // nach einem Gespräch: neue Voicemail
        SIPManager.shared.$calls.map(\.isEmpty).removeDuplicates().filter { $0 }
            .sink { _ in Task { @MainActor in MediaLibrary.shared.refresh(force: true) } }
            .store(in: &abos)
    }

    func templateApplicationScene(_ scene: CPTemplateApplicationScene, didDisconnectInterfaceController controller: CPInterfaceController) {
        abfrage?.cancel()
        abfrage = nil
        abos.removeAll()
        gezeigt.removeAll()
        steuerung = nil
    }

    // Besetztanzeige nur abfragen, solange Telrise im Auto zu sehen ist
    func sceneDidBecomeActive(_ scene: UIScene) {
        MediaLibrary.shared.refresh()
        Task { await ChatModell.shared.aktualisieren() }
        aktualisieren()             // Siri inzwischen erlaubt?
        if abfrage == nil { abfrage = Task { await KollegenModell.shared.beobachten() } }
    }

    func sceneWillResignActive(_ scene: UIScene) {
        abfrage?.cancel()
        abfrage = nil
    }

    /// Siri im Auto: iOS reicht den Anruf an diese Szene weiter
    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        for a in options.userActivities { CallRouter.handle(activity: a) }
    }

    func scene(_ scene: UIScene, continue activity: NSUserActivity) { CallRouter.handle(activity: activity) }

    // MARK: Inhalt

    private func aktualisieren() {
        guard steuerung != nil else { return }
        zeigeKollegen()
        zeigeAnrufe()
        zeigeVoicemail()
        zeigeNachrichten()
        // Chat ist bei telrise ein eigenes Modul: ohne ihn kein Reiter
        let alle = ChatModell.shared.an ? [kollegen, anrufe, voicemail, nachrichten] : [kollegen, anrufe, voicemail]
        if reiter.templates.count != alle.count { reiter.updateTemplates(alle) }
    }

    /// true, wenn sich der Inhalt des Reiters geändert hat
    private func neu(_ reiter: String, _ inhalt: [String]) -> Bool {
        guard gezeigt[reiter] != inhalt else { return false }
        gezeigt[reiter] = inhalt
        return true
    }

    private func zeigeKollegen() {
        let m = KollegenModell.shared
        let gruppen = m.abschnitte(m.kollegen.filter { !$0.ausgeblendet })
        let leer = !PhoneSettings.shared.hasTelrise ? L("Keine Verbindung zu telrise eingerichtet.") : m.fehler ?? L("Keine Einträge")
        guard neu("kollegen", [leer, String(m.heranholen)] + gruppen.flatMap { g in
            [g.id] + g.leute.map { "\($0.nummer)|\($0.anzeigename)|\($0.zustandText)|\($0.bis ?? "")" }
        }) else { return }
        kollegen.emptyViewTitleVariants = [leer]
        var platz = Int(CPListTemplate.maximumItemCount)
        kollegen.updateSections(gruppen.prefix(Int(CPListTemplate.maximumSectionCount)).compactMap { g in
            let zeilen = g.leute.prefix(platz).map { k in
                eintrag(k.anzeigename, k.zustand.text(bis: k.bis), Self.punkt(UIColor(k.zustand.farbe))) { [weak self] in
                    self?.gewaehlt(k)
                }
            }
            platz -= zeilen.count
            return zeilen.isEmpty ? nil : CPListSection(items: zeilen, header: g.name == nil ? nil : g.titel, sectionIndexTitle: nil)
        })
    }

    private func zeigeAnrufe() {
        let liste = CallHistory.shared.entries.prefix(Int(CPListTemplate.maximumItemCount))
        guard neu("anrufe", [""] + liste.map { "\($0.id)|\($0.title)|\($0.untertitel)|\($0.wann)" }) else { return }
        anrufe.emptyViewTitleVariants = [L("Keine Anrufe")]
        anrufe.updateSections([CPListSection(items: liste.map { e in
            eintrag(e.title, "\(e.wann) · \(e.untertitel)",
                    Self.symbol(e.symbol, e.direction == .missed ? .systemRed : .systemGray)) { [weak self] in self?.anrufen(e.number) }
        })])
    }

    private func zeigeVoicemail() {
        let lib = MediaLibrary.shared
        let liste = (lib.voicemails.filter(\.isNew) + lib.voicemails.filter { !$0.isNew }).prefix(Int(CPListTemplate.maximumItemCount))
        let leer = lib.loading ? L("Lädt …") : lib.error.isEmpty ? L("Keine Nachrichten") : lib.error
        guard neu("voicemail", [leer, lib.playing ?? "", lib.downloading ?? ""]
                  + liste.map { "\($0.id)|\($0.title)|\($0.untertitel)|\($0.isNew)" }) else { return }
        voicemail.emptyViewTitleVariants = [leer]
        voicemail.showsTabBadge = lib.newVoicemails > 0
        voicemail.updateSections([CPListSection(items: liste.map { v in
            let laeuft = lib.playing == v.id
            let text = laeuft ? L("Wird abgespielt, antippen zum Beenden") : lib.downloading == v.id ? L("Lädt …") : v.untertitel
            let e = eintrag(v.title, text, Self.symbol(v.isNew ? "envelope.badge.fill" : "envelope.open", v.isNew ? .systemBlue : .systemGray)) {
                [weak self] in self?.gewaehlt(v)
            }
            e.isPlaying = laeuft
            return e
        })])
    }

    /// Antippen übernimmt iOS: Ungelesenes liest Siri vor, sonst fragt sie nach dem Text der neuen Nachricht
    private func zeigeNachrichten() {
        let chat = ChatModell.shared
        let siri = SiriAnruf.an ? INPreferences.siriAuthorizationStatus() : .denied
        let liste = siri == .authorized ? Array(chat.unterhaltungen.prefix(Int(CPListTemplate.maximumItemCount))) : []
        let leer = siri == .notDetermined ? L("Telrise auf dem iPhone öffnen und Siri erlauben")
            : siri != .authorized ? L("Siri ist für Telrise in den iPhone-Einstellungen ausgeschaltet") : chat.fehler ?? L("Keine Nachrichten")
        let zeilen = liste.map { u in
            (u, u.ungelesen > 0 ? L("\(u.ungelesen) neu") : u.anzeige == u.anzeigename ? "" : u.anzeige,
             u.letzte.map { Self.zeit(Date(timeIntervalSince1970: $0.zeit)) } ?? "")
        }
        guard neu("nachrichten", [leer] + zeilen.map { "\($0.0.nummer)|\($0.0.anzeigename)|\($0.1)|\($0.2)" }) else { return }
        nachrichten.emptyViewTitleVariants = [leer]
        nachrichten.showsTabBadge = chat.ungelesenGesamt > 0
        nachrichten.updateSections([CPListSection(items: zeilen.map { u, text, zeit in
            CPMessageListItem(conversationIdentifier: u.nummer, text: u.anzeigename,
                              leadingConfiguration: CPMessageListItemLeadingConfiguration(leadingItem: .none, leadingImage: nil, unread: u.ungelesen > 0),
                              trailingConfiguration: nil, detailText: text.isEmpty ? nil : text, trailingText: zeit)
        })])
    }

    private static func zeit(_ d: Date) -> String {
        Calendar.current.isDateInToday(d) ? d.formatted(date: .omitted, time: .shortened) : d.formatted(.dateTime.day().month(.twoDigits))
    }

    private func eintrag(_ titel: String, _ text: String, _ bild: UIImage?, _ antippen: @escaping @MainActor () -> Void) -> CPListItem {
        let e = CPListItem(text: titel, detailText: text, image: bild)
        e.handler = { _, fertig in
            MainActor.assumeIsolated { antippen() }
            fertig()
        }
        return e
    }

    /// Als fertiges Bild gezeichnet: Die Farbe eines SF-Symbols verwirft CarPlay und zeigt es schwarz (Tesla, 30.12.)
    private static func symbol(_ name: String, _ farbe: UIColor, anteil: CGFloat = 0.6) -> UIImage? {
        let flaeche = CPListItem.maximumImageSize
        guard flaeche.width > 0, flaeche.height > 0,
              let s = UIImage(systemName: name, withConfiguration: UIImage.SymbolConfiguration(pointSize: flaeche.height))?
                .withTintColor(farbe, renderingMode: .alwaysOriginal) else { return nil }
        let f = min(flaeche.width / s.size.width, flaeche.height / s.size.height) * anteil
        let g = CGSize(width: s.size.width * f, height: s.size.height * f)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        return UIGraphicsImageRenderer(size: flaeche, format: format).image { _ in
            s.draw(in: CGRect(x: (flaeche.width - g.width) / 2, y: (flaeche.height - g.height) / 2, width: g.width, height: g.height))
        }.withRenderingMode(.alwaysOriginal)
    }

    /// Zustand als Farbpunkt; der Text daneben sagt dasselbe
    private static func punkt(_ farbe: UIColor) -> UIImage? { symbol("circle.fill", farbe, anteil: 0.45) }

    // MARK: Antippen

    private func gewaehlt(_ k: Kollege) {
        // Zustand von jetzt, nicht vom Aufbau der Zeile
        let m = KollegenModell.shared
        guard m.heranholen, m.kollegen.first(where: { $0.nummer == k.nummer })?.zustand == .klingelt else { return anrufen(k.nummer) }
        auswahl(k.anzeigename, [(L("Heranholen"), { [weak self] in self?.anrufen("**" + k.nummer) }),
                                (L("Anrufen"), { [weak self] in self?.anrufen(k.nummer) })])
    }

    private func gewaehlt(_ v: MediaLibrary.Item) {
        let lib = MediaLibrary.shared
        // Während eines Gesprächs gehört der Ton dem Gespräch
        if lib.playing == v.id { return lib.stop() }
        var punkte: [(String, @MainActor () -> Void)] = []
        if SIPManager.shared.calls.isEmpty { punkte.append((L("Anhören"), { lib.togglePlay(v) })) }
        if !v.dialable.isEmpty { punkte.append((L("Rückruf"), { [weak self] in self?.anrufen(v.dialable) })) }
        if !punkte.isEmpty { auswahl(v.title, punkte) }
    }

    private func auswahl(_ titel: String, _ punkte: [(String, @MainActor () -> Void)]) {
        let aktionen = punkte.map { p in
            CPAlertAction(title: p.0, style: .default) { [weak self] _ in
                MainActor.assumeIsolated {
                    self?.steuerung?.dismissTemplate(animated: true, completion: nil)
                    p.1()
                }
            }
        } + [CPAlertAction(title: L("Abbrechen"), style: .cancel) { [weak self] _ in
            MainActor.assumeIsolated { self?.steuerung?.dismissTemplate(animated: true, completion: nil) }
        }]
        steuerung?.presentTemplate(CPActionSheetTemplate(title: titel, message: nil, actions: aktionen), animated: true, completion: nil)
    }

    /// Wie das Wahlfeld: über CallKit und SIPManager
    private func anrufen(_ nummer: String) {
        let n = DialInput.clean(nummer)
        guard DialInput.isDialable(n) else { return }
        MediaLibrary.shared.stop()
        CallKitProvider.shared.startOutgoing(number: n, video: false)
    }
}
