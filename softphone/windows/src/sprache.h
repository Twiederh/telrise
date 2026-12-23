// sprache.h – Sprachen der Oberfläche. Der Quelltext bleibt deutsch, T("…") liefert den Text in der gewählten Sprache
// (ohne Eintrag: Deutsch). Nur die Standardbibliothek, damit auch die Logik-Tests ohne Windows damit bauen.
//   Neuer Text:     T(L"…") bzw. T("…") schreiben und in sprache_en.inc eintragen.
//   Platzhalter:    TF(L"Löschen: {0}", { wert })
//   Weitere Sprache: sprache_<kürzel>.inc anlegen (Kopie von sprache_en.inc) und in sprache.cpp in kSprachen eintragen.
// Protokollzeilen ebenso: Log(TF("Halten: {0}", { text })).
#pragma once
#include <initializer_list>
#include <string>
#include <vector>

struct Sprache { std::string kuerzel, name; };   // "en", "English"
std::vector<Sprache> Sprachen();                  // alle, Deutsch zuerst
// Einmal beim Start, vor allen Fenstern und Threads: "de", "en" …; unbekannt = Deutsch
void SpracheSetzen(const std::string &kuerzel);
const std::string &SpracheAktuell();

const wchar_t *T(const wchar_t *de);              // Zeiger bleibt bis zum Programmende gültig
std::string T(const char *de);
std::string T(const std::string &de);             // z. B. Meldungen des Servers
std::wstring TF(const wchar_t *de, std::initializer_list<std::wstring> werte);
std::string TF(const char *de, std::initializer_list<std::string> werte);
