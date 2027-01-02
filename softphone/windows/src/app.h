// app.h – gemeinsame Deklarationen der Windows-App (Telrise Softphone).
// Alle UI-Objekte leben im Hauptthread. baresip (telrisesip) und HTTP laufen in eigenen Threads und melden sich
// per PostMessage an das unsichtbare Hauptfenster (g_app.hwnd).
#pragma once
#include <windows.h>
#include <string>
#include <vector>
#include <functional>

// Nachrichten an das Hauptfenster
enum : UINT {
	WM_APP_TRAY = WM_APP + 1,   // Infobereich-Symbol
	WM_APP_SIP,                 // lParam: SipEvent* (Empfänger löscht)
	WM_APP_TASK,                // lParam: std::function<void()>* (im Hauptthread ausführen, Empfänger löscht)
	WM_APP_NETCHANGE,           // Netzwerkadresse geändert
};

// Text: intern UTF-8 (std::string), für Win32 nach UTF-16 umwandeln
std::wstring W(const std::string &s);
std::string U(const std::wstring &s);

// Im Hauptthread ausführen (aus beliebigem Thread)
void RunOnMain(std::function<void()> fn);
// Hintergrundthread starten (losgelöst)
void RunInBackground(std::function<void()> fn);

// Protokoll (Datei + Fenster „Protokoll“), aus beliebigem Thread
void Log(const std::string &line);

struct App {
	HINSTANCE inst = nullptr;
	HWND hwnd = nullptr;          // unsichtbares Hauptfenster (Nachrichten, Infobereich)
	HICON icon = nullptr;         // App-Symbol groß
	HICON iconSmall = nullptr;
	HFONT font = nullptr;         // Segoe UI für Fenster
	HFONT fontBold = nullptr;
	HFONT fontBig = nullptr;
	std::wstring exeDir;
	std::wstring dataDir;         // %APPDATA%\Telrise Softphone
	std::string buildText;        // "Build 512 (abc1234)"
};
extern App g_app;

// App beenden und neu starten (z. B. andere Sprache)
void AppNeustart();

// Infobereich
void TrayUpdate();
void TrayBalloon(const std::wstring &title, const std::wstring &text, bool leise = false,   // leise = NIIF_NOSOUND
                 std::function<void()> klick = nullptr);                        // Klick auf die Meldung

// Fenster
void ShowDialpad(const std::string &number = "");
void ShowDialpadAtStart(bool minimized);   // Hauptfenster mit Taskleisten-Knopf
void ShowHistory();
void ShowSettings();
void ShowLog();
void ShowLizenzen();               // Open-Source-Lizenzen (ui_lizenzen.cpp)
std::wstring CodecText(const std::string &info, bool video);   // "G.722 · H.265 · SRTP" (ui_toast.cpp)
void ToastUpdate();            // Anruf-Fenster an den aktuellen Zustand anpassen
void DialpadOnCallsChanged();

// Reiter des Hauptfensters (ui_dialpad.cpp, wie die Reiter am Mac). Anrufliste, Voicemail, Kollegen, Nachrichten,
// Einstellungen und Protokoll sind Kindfenster des Hauptfensters (Bereiche), keine eigenen Fenster. Jeder Reiter
// hat seine eigene, gemerkte Fenstergröße.
enum class Reiter { Telefon, Anrufliste, Voicemail, Kollegen, Nachrichten, Einstellungen, Protokoll };
HWND ReiterHost();                          // Elternfenster der Bereiche (Hauptfenster, wird bei Bedarf erzeugt)
HWND ReiterBereichErzeugen(const wchar_t *klasse, WNDPROC proc);   // unsichtbares Kindfenster im Hauptfenster
void ReiterZeigen(Reiter r, HWND bereich);  // Reiter wählen, Bereich zeigen, Hauptfenster nach vorn
void ReiterNeuZeichnen();                   // Namen in der Reiterleiste haben sich geändert
void ReiterZurueck();                       // zurück zum Reiter „Telefon“ (Esc, Abbrechen, Speichern)
bool ReiterVorn(Reiter r);                  // Reiter gewählt, Hauptfenster nicht minimiert und im Vordergrund
// An den gezeigten Bereich, wenn das Hauptfenster aktiviert oder der Reiter gewählt wird (statt WM_ACTIVATE)
constexpr UINT WM_REITER_AKTIV = WM_APP + 60;
void ShowVideo();                 // Videofenster des laufenden Gesprächs (ui_video.cpp)
bool VideoWindowActive(const std::string &callId);   // Videofenster mit Anruf-Leiste offen (ersetzt das Anruf-Fenster)
void CallShareMenu(const std::string &callId, POINT screenPt);   // Auswahl Bildschirm/Fenster teilen (ui_toast.cpp)
void VideoOnCallsChanged();
void VideoOnFrame(bool remote, void *pixelBuffer, void *arg);   // telrisesip_video_h, beliebiger Thread

// Hilfen
std::string NormalizeNumber(const std::string &in);   // tel:-Link / Eingabe -> wählbare Nummer oder Adresse
std::string NowText();                                // "2026-12-10 15:42:01"
std::wstring ErrText(int err);
void SetDialogFont(HWND parent);
