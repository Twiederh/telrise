import Foundation

/// Kleine Übersetzung: Deutsch auf deutschen Systemen, sonst Englisch.
func T(_ deutsch: String, _ englisch: String) -> String {
    (Locale.preferredLanguages.first ?? "de").hasPrefix("de") ? deutsch : englisch
}
