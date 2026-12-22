// sip.h – SIP-Steuerung der Windows-App über telrisesip (baresip), Gegenstück zu SIPManager.swift.
// Anmeldung wie die Mac-App über das Gateway (Kamailio): Pool MOB<Nummer>, RFC 5626 (sipnat=outbound), feste
// +sip.instance, SRTP (SDES). Alle Methoden nur im Hauptthread aufrufen.
#pragma once
#include <ctime>
#include <string>
#include <vector>

struct Json;

enum class CallState { Incoming, Outgoing, Ringing, Early, Established };
enum class RegState { None, Progress, Ok, Failed };

struct Call {
	std::string id;            // SIP-Call-ID
	std::string remoteURI;     // sip:0179...@cme
	std::string name;          // Anzeigename der Gegenstelle
	bool incoming = false;
	CallState state = CallState::Outgoing;
	time_t created = 0;
	time_t established = 0;
	bool heldLocal = false;    // wir halten
	bool heldRemote = false;   // Gegenstelle hält
	bool video = false;        // Video läuft (telrisesip_call_video_active)
	bool videoAfterSetup = false;   // nach dem Aufbau Video nachfordern (Übernehmen einer Adresse)
	bool recording = false;    // lokale Aufnahme läuft (telrisesip_record)
	std::string recordingPath;
	std::string info;          // "codec=G722/16000 menc=srtp vcodec=H264"
	unsigned long long infoTick = 0;    // zuletzt gelesen (RefreshInfo)
	bool answered() const { return state == CallState::Established; }
};

// Gespräch, das ein anderes Gerät derselben Nummer hält (Meldung von telrise) – hier übernehmbar
struct HeldLineCall {
	std::string callId, localTag, remoteTag, remoteURI, remoteName, holder;
};

struct SipEvent {
	int ev = 0;
	std::string callId, peer, text;
};

class Sip {
public:
	void Start();
	void Shutdown();                // abmelden, baresip beenden (beim Beenden der App)
	void ApplyAccount();            // Konto (neu) anmelden
	void Provision(bool thenApply); // Einstellungen von telrise holen
	void NetworkChanged();
	void OnEvent(const SipEvent &e);
	void OnAppEvent(const Json &ev);   // /client/v1/events

	// Anrufe
	// video: Videoanruf (nur mit Video in den Einstellungen); Adressen (name@domain) bekommen Video immer angeboten
	std::string PlaceCall(const std::string &number, bool video = false);
	void Accept(const std::string &id);
	void Hangup(const std::string &id);
	void Decline(const std::string &id, bool toVoicemail);
	void SetHeld(const std::string &id, bool held);
	void SetMuted(bool muted);
	void SendDtmf(char key);
	void TakeOver(const HeldLineCall &h);
	void DismissHeld(const std::string &callId);
	void SetAudioDevices(const std::string &input, const std::string &output);
	void SetVideo(const std::string &id, bool on);   // Video im Gespräch an/aus (re-INVITE)
	void SetVideoDevice(const std::string &dev);     // Kamera für neue Gespräche
	void SetLocalRecording(const std::string &id, bool on);   // WAV im Aufnahme-Ordner
	// Bildschirm teilen (nur in Gesprächen mit Video): spec "monitor:<n>" oder "window:<hwnd>", leer = beenden
	bool SetScreen(const std::string &id, const std::string &spec);
	const std::string &screenCall() const { return screenCall_; }
	const std::string &screenSpec() const { return screenSpec_; }
	void CheckScreenTarget();   // geteiltes Fenster geschlossen → zurück zur Kamera

	const std::vector<Call> &calls() const { return calls_; }
	Call *find(const std::string &id);
	void RefreshInfo(const std::string &id);   // Codecs lesen, höchstens alle 2 s (Video wechselt im Gespräch zu H.265)
	const std::vector<HeldLineCall> &heldOnLine() const { return held_; }
	RegState reg() const { return reg_; }
	const std::string &regText() const { return regText_; }
	bool muted() const { return muted_; }
	bool started() const { return started_; }
	std::string StatusText() const;
	std::string lastDialed;

private:
	void AddAccount();
	void ReportHeld(const Call &c, bool held);
	void StartEventPoll();
	void RefreshVideo(const std::string &id);
public:
	void Changed();   // Fenster und Infobereich auffrischen (auch für Tischtelefon/Aufnahme)
private:

	bool started_ = false;
	bool accountActive_ = false;
	bool provisionNachher_ = false;   // Einstellungen nach dem Gespräch neu holen
	int applyGeneration_ = 0;
	RegState reg_ = RegState::None;
	std::string regText_;
	bool muted_ = false;
	std::vector<Call> calls_;
	std::vector<HeldLineCall> held_;
	bool provisioning_ = false;
	std::string screenCall_, screenSpec_;
};

extern Sip g_sip;

// Anrufliste (ui_history.cpp)
void HistoryAdd(const Call &c, bool missed);
