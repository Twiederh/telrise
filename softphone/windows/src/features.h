// features.h – Funktionen wie in der Mac-App: Aufnahme im Gespräch, Voicemail und Aufnahmen,
// Tischtelefon fernsteuern, Anrufernamen aus Kontakten. Alles im Hauptthread aufrufen.
#pragma once
#include <string>

// --- Aufnahme (recording.cpp), wie RecordingController.swift ---
// Externe Gespräche nimmt der telrise-recorder auf (Ein/Aus über telrise), interne die App selbst (WAV).
enum class RecSource { None, Server, Local };
struct RecState {
	RecSource source = RecSource::None;
	std::string id;          // Aufnahme-ID beim telrise-recorder bzw. SIP-Call-ID (lokal)
	bool on = false;
	bool busy = false;
	std::string message;     // warum keine Aufnahme möglich ist / letzter Fehler
};
// Laufendes Gespräch beobachten (ext = eigene Nebenstelle bzw. die des Tischtelefons, localCallId = SIP-Call-ID
// im Softphone, leer beim Tischtelefon). Mehrfach aufrufen ist billig: fragt telrise höchstens alle 2 s.
void RecordingTrack(const std::string &ext, const std::string &localCallId);
void RecordingStop();
const RecState &RecordingState();
void RecordingToggle();
// Klingelton, den der Benutzer in Telrise für seine Nummer gewählt hat (id, name aus /client/v1/info; leer: Ton von Windows)
void KlingeltonAbgleichen(const std::string &id, const std::string &name);
std::wstring RecordingsFolder();   // Musik\Telrise Softphone Aufnahmen

// --- Voicemail und Aufnahmen (ui_media.cpp), wie MediaLibrary.swift ---
void ShowMedia();
void MediaRefresh(bool force);     // im Hintergrund neu laden (höchstens alle 5 s, außer force)
int MediaNewVoicemails();          // neue Nachrichten (nach dem letzten Laden)

// --- Tischtelefon (deskphone.cpp), wie DeskPhoneController.swift ---
enum class DeskState { Unknown, Idle, Ringing, Dialing, Busy };
struct DeskStatus {
	DeskState state = DeskState::Unknown;
	std::string remoteNumber, remoteName;
};
bool DeskActive();                   // Modus Tischtelefon eingeschaltet und Adresse eingetragen
void DeskStartMonitoring();          // Statusabo (presence) auf die Nebenstelle des Telefons
void DeskStopMonitoring();
void DeskOnNotify(int subId, const std::string &body);
void DeskOnSubClosed(int subId, const std::string &why);
const DeskStatus &DeskGetStatus();
const std::string &DeskPendingDial();   // vom PC aus gewählte Nummer (bis zum Gespräch bzw. 60 s)
const std::string &DeskLastResult();
std::wstring DeskStateLabel(DeskState s);
void DeskDial(const std::string &number);
void DeskAnswer();
void DeskHangup();
void DeskDecline();
void DeskHold();
void DeskDigits(const std::string &digits);

// --- Audiogerät nach Art (audio_devices.cpp) ---
enum class TonArt { Hoerer, Headset, Lautsprecher };
bool TonGeraet(TonArt art, std::string &mikrofon, std::string &ausgabe);   // false = nicht angeschlossen

// --- Logitech-Tastatur für Cisco mit Anruftasten und Display (tastatur.cpp) ---
void TastaturStart();              // sucht das Gerät im Hintergrund, auch nach dem Anstecken
void TastaturAktualisieren();      // Display neu zeichnen (Anruf, Halten, Stumm)

// --- Kontakte (contacts.cpp), wie ContactLookup.swift: Name und Nummernart aus einer vCard-Datei ---
struct ContactMatch {
	std::string name, label;   // label z.B. "mobil", "Arbeit"
};
bool ContactLookup(const std::string &number, ContactMatch &out);
void ContactsReload();         // Datei neu lesen (nach Änderung in den Einstellungen)
int ContactsCount();
