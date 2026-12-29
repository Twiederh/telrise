import Foundation

/// Sprache zwischen der iPhone-App (UhrBruecke) und der App auf der Apple Watch (WatchConnectivity).
/// Die Uhr hat keine Zugangsdaten und fragt Telrise nie selbst: Alles läuft über das iPhone.
///
/// Uhr -> iPhone:  ["b": UhrBefehl, weitere Werte]   Antwort: ["d": JSON oder Ton, "ende": Bool] bzw. ["f": Fehlertext]
/// iPhone -> Uhr:  ["stand": JSON von UhrStand] bei jeder Änderung
enum UhrBefehl: String {
    case stand, kollegen, voicemail
    case anrufen            // nummer
    case annehmen, auflegen // id
    case stumm, nichtStoeren // an
    case halten             // id, an
    case ton                // id, ab: Stück der Aufnahme ab diesem Byte
    case loeschen           // id
}

struct UhrStand: Codable, Equatable {
    struct Gespraech: Codable, Equatable, Identifiable {
        var id: String
        var titel: String
        var eingehend: Bool
        var gehalten: Bool
        /// nil, solange es klingelt
        var beginn: Date?
    }
    struct Anruf: Codable, Equatable, Identifiable {
        var id: UUID
        var titel: String
        var nummer: String
        var datum: Date
        var symbol: String
        var verpasst: Bool
    }
    var zeit = Date()
    var eingerichtet = false
    var bereit = false
    var status = ""
    var nichtStoeren = false
    var stumm = false
    var gespraeche: [Gespraech] = []
    var anrufe: [Anruf] = []
}

struct UhrKollegen: Codable {
    struct Eintrag: Codable, Identifiable {
        var id: String { nummer }
        var nummer: String
        var name: String
        var zustand: String
        var text: String
        var gruppe: String
    }
    var titel: String
    var liste: [Eintrag]
}

struct UhrVoicemail: Codable, Identifiable {
    var id: String
    var titel: String
    var nummer: String
    var datum: Date
    var dauer: Int
    var neu: Bool
}
