import Intents

/// „Schreib … mit Telrise“ und „Lies meine Nachrichten von Telrise“: Siri diktiert, fragt nach und liest vor,
/// hier stehen nur Empfänger, Suche, Senden und Gelesen-Melden. Auch der Reiter „Nachrichten“ in CarPlay arbeitet darüber.
/// Wirkt nur mit CARPLAY=1 (INIntentsSupported und Entitlement in project.yml). Der Text steht nie im Protokoll.
final class SiriNachrichten: NSObject, INSendMessageIntentHandling, INSearchForMessagesIntentHandling, INSetMessageAttributeIntentHandling {
    static let shared = SiriNachrichten()
    private static let hoechstens = 30

    /// Von Siri als vorgelesen gemeldet (siehe `gelesenMelden`)
    @MainActor private var vorgelesen = Set<Int>()

    // MARK: Schreiben

    func resolveRecipients(for intent: INSendMessageIntent) async -> [INSendMessageRecipientResolutionResult] {
        guard await ChatModell.shared.bereit() else { return [.unsupported(forReason: .offline)] }
        // Antwort in einer Unterhaltung oder an eine Gruppe: Empfänger steht schon fest
        if await Self.unterhaltung(intent.conversationIdentifier) != nil { return [.notRequired()] }
        if intent.speakableGroupName != nil { return [.notRequired()] }
        guard let personen = intent.recipients, let p = personen.first else { return [.needsValue()] }
        // Mehrere Empfänger wären mehrere Nachrichten, von denen einzelne scheitern können: dafür gibt es Gruppen
        guard personen.count == 1 else { return personen.map { _ in .unsupported() } }
        let treffer = await Self.suchen(p)
        switch treffer.count {
        case 0: return [.unsupported(forReason: .noValidHandle)]
        case 1: return [.success(with: await Self.person(treffer[0]))]
        default:
            var wahl: [INPerson] = []
            for nr in treffer { wahl.append(await Self.person(nr)) }
            return [.disambiguation(with: wahl)]
        }
    }

    func resolveSpeakableGroupName(for intent: INSendMessageIntent) async -> INSpeakableStringResolutionResult {
        guard let name = intent.speakableGroupName else { return .notRequired() }
        guard await ChatModell.shared.bereit() else { return .unsupported() }
        if await Self.unterhaltung(intent.conversationIdentifier) != nil { return .success(with: name) }
        let treffer = await Self.gruppen(name)
        switch treffer.count {
        case 0: return .unsupported()
        case 1: return .success(with: treffer[0])
        default: return .disambiguation(with: treffer)
        }
    }

    func resolveContent(for intent: INSendMessageIntent) async -> INStringResolutionResult {
        let text = (intent.content ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return .needsValue() }
        return await ChatModell.laenge(text) <= ChatModell.maxZeichen ? .success(with: text) : .unsupported()
    }

    func confirm(intent: INSendMessageIntent) async -> INSendMessageIntentResponse {
        INSendMessageIntentResponse(code: await ChatModell.shared.bereit() ? .ready : .failureMessageServiceNotAvailable, userActivity: nil)
    }

    func handle(intent: INSendMessageIntent) async -> INSendMessageIntentResponse {
        guard await ChatModell.shared.bereit() else { return .init(code: .failureMessageServiceNotAvailable, userActivity: nil) }
        guard let ziel = await Self.ziel(intent), let text = intent.content,
              await ChatModell.shared.senden(an: ziel, text: text) else { return .init(code: .failure, userActivity: nil) }
        return .init(code: .success, userActivity: nil)
    }

    /// Nur ein eindeutiges Ziel; im Zweifel wird nicht gesendet
    @MainActor static func ziel(_ intent: INSendMessageIntent) -> String? {
        if let nr = unterhaltung(intent.conversationIdentifier) { return nr }
        if let g = intent.speakableGroupName {
            let treffer = gruppen(g)
            return treffer.count == 1 ? treffer[0].vocabularyIdentifier : nil
        }
        guard let p = intent.recipients, p.count == 1 else { return nil }
        let treffer = suchen(p[0])
        return treffer.count == 1 ? treffer[0] : nil
    }

    // MARK: Vorlesen

    func resolveSenders(for intent: INSearchForMessagesIntent) async -> [INPersonResolutionResult] {
        guard let personen = intent.senders, !personen.isEmpty else { return [.notRequired()] }
        guard await ChatModell.shared.bereit() else { return personen.map { _ in .unsupported() } }
        var ergebnis: [INPersonResolutionResult] = []
        for p in personen {
            var wahl: [INPerson] = []
            for nr in await Self.suchen(p) { wahl.append(await Self.person(nr)) }
            ergebnis.append(wahl.isEmpty ? .unsupported() : wahl.count == 1 ? .success(with: wahl[0]) : .disambiguation(with: wahl))
        }
        return ergebnis
    }

    func handle(intent: INSearchForMessagesIntent) async -> INSearchForMessagesIntentResponse {
        guard await ChatModell.shared.bereit() else { return .init(code: .failureMessageServiceNotAvailable, userActivity: nil) }
        let antwort = INSearchForMessagesIntentResponse(code: .success, userActivity: nil)
        antwort.messages = await Self.finden(intent)
        return antwort
    }

    /// Älteste zuerst. Ohne jede Angabe: nur die ungelesenen
    @MainActor static func finden(_ i: INSearchForMessagesIntent) -> [INMessage] {
        let chat = ChatModell.shared
        // Kennungen von Mitteilungen kennt die App nicht; lieber nichts vorlesen als etwas anderes
        if !(i.notificationIdentifiers ?? []).isEmpty, (i.identifiers ?? []).isEmpty { return [] }
        var liste = chat.nachrichtenListe
        var gefiltert = false
        func nur(_ passt: (ChatNachricht) -> Bool) { liste = liste.filter(passt); gefiltert = true }

        if let ids = i.identifiers, !ids.isEmpty { nur { ids.contains(String($0.id)) } }
        if let u = i.conversationIdentifiers, !u.isEmpty { nur { u.contains(chat.partner($0)) } }
        if let g = i.speakableGroupNames, !g.isEmpty {
            let ids = Set(g.flatMap(gruppen).compactMap(\.vocabularyIdentifier))
            nur { ids.contains(chat.partner($0)) }
        }
        if let s = i.senders, !s.isEmpty {
            let nummern = Set(s.flatMap(suchen))
            nur { chat.eingegangen($0) && (nummern.contains($0.von) || $0.autor.map(nummern.contains) == true) }
        }
        if let r = i.recipients, !r.isEmpty {
            let nummern = Set(r.flatMap(suchen))
            nur { !chat.eingegangen($0) && nummern.contains($0.an) }
        }
        if let w = i.searchTerms, !w.isEmpty {
            nur { m in
                i.searchTermsOperator == .any ? w.contains { m.text.localizedStandardContains($0) }
                                              : w.allSatisfy { m.text.localizedStandardContains($0) }
            }
        }
        if let z = i.dateTimeRange {
            let von = z.startDateComponents.flatMap(Calendar.current.date)?.timeIntervalSince1970 ?? 0
            let bis = z.endDateComponents.flatMap(Calendar.current.date)?.timeIntervalSince1970 ?? .infinity
            nur { $0.zeit >= von && $0.zeit <= bis }
        }
        if i.attributes.contains(.read) { nur { $0.gelesen != nil || !chat.eingegangen($0) } }
        let ungelesen = i.attributes.contains(.unread) || !gefiltert
        if ungelesen { nur { chat.eingegangen($0) && $0.gelesen == nil } }
        // Ungelesene der Reihe nach, sonst die letzten
        return (ungelesen ? Array(liste.prefix(hoechstens)) : Array(liste.suffix(hoechstens))).map(nachricht)
    }

    @MainActor private static func nachricht(_ m: ChatNachricht) -> INMessage {
        let chat = ChatModell.shared
        let partner = chat.partner(m)
        let gruppe = ChatModell.istGruppe(partner) ? INSpeakableString(vocabularyIdentifier: partner, spokenPhrase: chat.titel(von: partner),
                                                                       pronunciationHint: nil) : nil
        let ich = INPerson(personHandle: INPersonHandle(value: PhoneSettings.shared.extensionNumber, type: .unknown), nameComponents: nil,
                           displayName: nil, image: nil, contactIdentifier: nil, customIdentifier: nil, isMe: true, suggestionType: .none)
        let rein = chat.eingegangen(m)
        return INMessage(identifier: String(m.id), conversationIdentifier: partner, content: m.text, dateSent: Date(timeIntervalSince1970: m.zeit),
                         sender: rein ? person(m.autor ?? m.von) : ich, recipients: [rein ? ich : person(partner)], groupName: gruppe,
                         messageType: .text)
    }

    // MARK: Gelesen

    func resolveAttribute(for intent: INSetMessageAttributeIntent) async -> INMessageAttributeResolutionResult {
        intent.attribute == .read ? .success(with: .read) : .unsupported()
    }

    func handle(intent: INSetMessageAttributeIntent) async -> INSetMessageAttributeIntentResponse {
        guard intent.attribute == .read else { return .init(code: .failureMessageAttributeNotSet, userActivity: nil) }
        let ids = Set((intent.identifiers ?? []).compactMap(Int.init))
        guard !ids.isEmpty, await ChatModell.shared.bereit() else { return .init(code: .failure, userActivity: nil) }
        return .init(code: await gelesenMelden(ids) ? .success : .failureMessageAttributeNotSet, userActivity: nil)
    }

    /// telrise kennt nur „gelesen bis Nachricht n“. Deshalb höchstens so weit melden, wie wirklich alles vorgelesen ist:
    /// Eine übersprungene oder gerade erst eingetroffene Nachricht bleibt ungelesen.
    @MainActor func gelesenMelden(_ ids: Set<Int>) async -> Bool {
        let chat = ChatModell.shared
        vorgelesen.formUnion(ids)
        var gut = true
        for partner in Set(chat.nachrichtenListe.filter { ids.contains($0.id) }.map(chat.partner)) {
            let offen = chat.nachrichten(mit: partner).filter { chat.eingegangen($0) && $0.gelesen == nil }
            guard let bis = offen.prefix(while: { vorgelesen.contains($0.id) }).last?.id else { continue }
            if await !chat.gelesenMelden(mit: partner, bis: bis) { gut = false }
        }
        return gut
    }

    // MARK: Personen und Gruppen

    @MainActor static func person(_ nr: String) -> INPerson {
        INPerson(personHandle: INPersonHandle(value: nr, type: .unknown), nameComponents: nil, displayName: ChatModell.shared.titel(von: nr),
                 image: nil, contactIdentifier: nil, customIdentifier: nr)
    }

    /// Kennung einer Unterhaltung, wenn es sie gibt oder man dorthin schreiben kann
    @MainActor static func unterhaltung(_ kennung: String?) -> String? {
        guard let kennung, !kennung.isEmpty else { return nil }
        let chat = ChatModell.shared, nr = ChatModell.normal(kennung)
        return !nr.isEmpty && (chat.hatZiel(nr) || chat.gruppe(nr) != nil || chat.unterhaltungen.contains { $0.nummer == nr }) ? nr : nil
    }

    /// Erst die Nummer, dann der Name; ganzer Name vor Teil des Namens
    @MainActor static func suchen(_ p: INPerson) -> [String] {
        if let nr = unterhaltung(p.customIdentifier) ?? unterhaltung(p.personHandle?.value) { return [nr] }
        let gesucht = p.displayName.trimmingCharacters(in: .whitespaces)
        guard !gesucht.isEmpty else { return [] }
        let chat = ChatModell.shared
        var namen: [String: String] = [:]
        for u in chat.unterhaltungen where !u.name.isEmpty { namen[u.nummer] = u.name }
        for z in chat.ziele where !z.name.isEmpty { namen[z.nummer] = z.name }
        let gleich = namen.filter { istGleich($0.value, gesucht) }
        return (gleich.isEmpty ? namen.filter { $0.value.localizedStandardContains(gesucht) } : gleich)
            .sorted { ($0.value, $0.key) < ($1.value, $1.key) }.map(\.key)
    }

    @MainActor static func gruppen(_ name: INSpeakableString) -> [INSpeakableString] {
        let alle = ChatModell.shared.gruppen ?? []
        var treffer = alle.filter { $0.id == name.vocabularyIdentifier }
        if treffer.isEmpty { treffer = alle.filter { istGleich($0.name, name.spokenPhrase) } }
        if treffer.isEmpty { treffer = alle.filter { $0.name.localizedStandardContains(name.spokenPhrase) } }
        return treffer.map { INSpeakableString(vocabularyIdentifier: $0.id, spokenPhrase: $0.name, pronunciationHint: nil) }
    }

    private static func istGleich(_ a: String, _ b: String) -> Bool {
        a.compare(b, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame
    }
}
