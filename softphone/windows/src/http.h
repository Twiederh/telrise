// http.h – Anfragen an telrise (/client/v1/...) über WinHTTP, wie ClientAPI.swift.
// Synchron: nur aus Hintergrundthreads aufrufen.
#pragma once
#include <string>
#include <vector>
#include "json.h"

struct HttpResult {
	int status = 0;           // HTTP-Status, 0 = keine Verbindung
	std::string body;
	std::string error;        // Text für die Anzeige (leer bei 200)
	Json json;
	bool ok() const { return status == 200; }
};

namespace ClientAPI {
// path z.B. "/client/v1/info", query als Schlüssel/Wert-Paare
HttpResult Get(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query,
               int timeoutMs = 6000);
HttpResult Post(const std::string &path, const std::string &jsonBody, int timeoutMs = 6000);
HttpResult Delete(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query);
// Datei (Audio) laden: bis 64 MB, 60 s; Inhalt in body
HttpResult Download(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query);

// Aufnahmen beim telrise-recorder und Voicemail der eigenen Nebenstelle
HttpResult Calls(const std::string &ext);                // {"calls":[{"id","other","recording","start"}]}
HttpResult SetRecording(const std::string &id, const std::string &ext, bool on);
HttpResult Voicemail();                                  // {"messages":[{"box","folder","file","time",...}]}
HttpResult VoicemailAudio(const std::string &box, const std::string &folder, const std::string &file);
HttpResult VoicemailVideo(const std::string &box, const std::string &folder, const std::string &file);   // MP4
HttpResult SetVoicemailHeard(const std::string &box, const std::string &folder, const std::string &file, bool heard);
HttpResult DeleteVoicemail(const std::string &box, const std::string &folder, const std::string &file);
HttpResult Recordings();                                 // {"recordings":[{"id","start","duration",...}]}
HttpResult RecordingAudio(const std::string &id);
HttpResult DeleteRecording(const std::string &id);
HttpResult Klingelton();                            // WAV des in Telrise gewählten Klingeltons
HttpResult Put(const std::string &path, const std::string &jsonBody, int timeoutMs = 6000);

HttpResult Info();                                  // Einstellungen für die App
// Antwortet telrise unter dieser https-Adresse diesem Gerät? Nur dort gefragt, ohne Ausweichweg über das Gateway
bool Antwortet(const std::string &adresse);
// Long-Poll (gehalten, Lobby, ...). Mit withPraesenz endet das Warten auch bei Änderungen der Besetztanzeige
// (Parameter praesenz = zuletzt bekannter Stand, -1 = unbekannt); ohne bleibt die Anfrage wie früher.
HttpResult Events(long long since, int wait, bool withPraesenz = false, long long praesenzStand = -1);
HttpResult Praesenz();                              // Besetztanzeige „Kollegen“
HttpResult SetUnsichtbar(bool an);                  // 409 = vom Administrator festgelegt
HttpResult SetAuswahl(const std::string &jsonBody); // ausgeblendet/Reihenfolge (Körper: kollegen::AuswahlJson)
HttpResult SetKontaktgruppe(const std::string &jsonBody);   // Gruppen der Liste „Kollegen“
HttpResult Umleitung();                             // Rufumleitung: {"immer","immer_name","keine","keine_name","sekunden","ki","voicemail","assistenz","assistenten"}
// feld: immer, keine (niemand nimmt ab): leer = aus, voicemail, ki, assistenz oder Rufnummer; sekunden: Zahl;
// assistent_an, assistent_aus: ki oder Nummer der Person. Antwort wie Umleitung()
HttpResult SetUmleitung(const std::string &feld, const std::string &wert);
// Chat „Nachrichten“ (chat_logik.h): nach Änderungen seit <stand> fragen, senden, als gelesen melden, Empfängerliste
HttpResult Chat(long long seit);
HttpResult ChatSenden(const std::string &an, const std::string &text);
HttpResult ChatGelesen(const std::string &mit, long long bis);
// aktion: papierkorb, zurueck, endgueltig (nur für die eigene Nummer)
HttpResult ChatLoeschen(const std::string &mit, const std::string &aktion, long long bis);
HttpResult ChatZiele();
HttpResult ChatGruppe(const std::string &id, const std::string &name, const std::vector<std::string> &mitglieder);   // id leer = neu
HttpResult ChatGruppeVerlassen(const std::string &id);
HttpResult ReportHeld(bool held, const std::string &callId, const std::string &localTag,
                      const std::string &remoteTag, const std::string &remoteURI, const std::string &remoteName);
}

std::string UrlEncode(const std::string &s);
