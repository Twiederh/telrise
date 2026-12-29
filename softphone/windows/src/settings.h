// settings.h – Einstellungen (Registry HKCU\Software\Telrise Softphone, Geheimnisse per DPAPI verschlüsselt).
// Wie PhoneSettings.swift: In der App stehen nur Nebenstelle, telrise-Adresse, App-Schlüssel und Gerätename,
// alles Weitere kommt von telrise (GET /client/v1/info).
#pragma once
#include <string>
#include <vector>

struct Json;

// Tischtelefon, das Telrise dieser Rufnummer zugewiesen hat (Name aus der Konfiguration)
struct DeskPhone {
	std::string name, modell, adresse;
	int leitung = 1;
};

struct Settings {
	// vom Benutzer
	std::string telriseURL;         // z.B. https://telrise.example.de
	std::string appToken;          // App-Schlüssel (telrise → Softphone)
	std::string extensionNumber;   // Nebenstelle / Rufnummer
	std::string deviceLabel;       // Gerätename wie in telrise (Tab Softphone → Mobilgeräte)
	std::string displayName;
	std::string audioInputId;      // WASAPI-Geräte-ID, leer = Standard
	std::string audioOutputId;
	std::string sprache;           // Sprache der Oberfläche ("de", "en"), leer = wie Windows
	bool codecG722 = true, codecPCMA = true, codecPCMU = true, codecOpus = true;
	bool autostart = true;
	bool videoEnabled = true;      // Videoanrufe (Kamera, H.264); aus = nur Ton, auch bei Angeboten mit Video
	bool chatTon = true;           // kurzer Ton bei neuer Nachricht in der offenen Unterhaltung
	bool videoIdleOffer = true;    // Anrufe ohne Video bieten Video ruhend an (a=inactive), zuschaltbar im Gespräch
	std::string videoDeviceId;     // Kamera (symbolischer Link aus telrisesip_video_devices), leer = erste
	bool localRecording = true;    // interne Gespräche in der App aufnehmen (WAV), externe nimmt der telrise-recorder auf
	std::string contactsFile;      // vCard-Datei (.vcf) für Anrufernamen, leer = keine

	// Tischtelefon fernsteuern (Cisco XML Execute, wie die Mac-App im Modus „Tischtelefon“)
	bool deskMode = false;         // Wählen/Annehmen/Auflegen über das Tischtelefon
	std::string deskPhoneHost;     // IP oder Name des Telefons (http://<host>/CGI/Execute)
	std::string deskPhoneExtension;// Nebenstelle des Telefons (Statusabo presence)
	std::string deskPhoneUser = "telrise";   // Zugang kommt von telrise (info.deskphone)
	std::string deskPhonePassword;
	int deskPhoneLine = 1;
	std::string deskPhoneName;     // gewähltes Telefon (Name wie in Telrise)
	std::vector<DeskPhone> deskPhones;   // Auswahl, kommt von Telrise (info.deskphone.telefone)
	std::string keyAnswer = "Key:Speaker", keyHangup = "Key:Speaker", keyHold = "Key:Hold", keyDecline = "Key:Soft3";

	// von telrise
	std::string cmeHost;           // SIP-Domain (Request-URIs)
	std::string cmeIP;             // IP der CME (From beim Übernehmen)
	std::string gatewayHost = "";
	int gatewayPort = 5062;
	std::string transport = "tcp"; // tcp | tls
	std::string authUser;
	std::string password;
	std::string voicemailNumber;
	std::string publicDomain;
	std::string provisioningStatus;
	bool recordingAvailable = false;
	bool recordingAllowed = true;  // vom Administrator: Aufnehmen in der App erlaubt

	// intern
	std::string sipInstance;       // feste +sip.instance (urn:uuid:...)
	// Geheimnis dieses Geräts gegenüber telrise (X-Telrise-Geheim, bindet das Gerät an diese App); beim ersten Start
	// erzeugt, ein Einrichtungs-Link bringt ein neues mit. Registry: Binärwert geraeteGeheimnis (DPAPI)
	std::string geraeteGeheimnis;
	long long eventsSince = 0;

	void load();
	std::string spracheGewaehlt() const;   // sprache, sonst aus der Anzeigesprache von Windows (Deutsch oder Englisch)
	void save() const;
	// Telefon nach Namen wählen: Adresse, Leitung und Nebenstelle folgen der Liste
	void selectDeskPhone(const std::string &name);

	bool hasTelrise() const { return !telriseURL.empty() && !appToken.empty(); }
	bool isConfigured() const { return !extensionNumber.empty() && !cmeHost.empty() && !gatewayHost.empty(); }
	// Pool der Mobilgeräte in der CME (Gerätename im Contact)
	std::string mobilePoolName() const;
	// Werte aus /client/v1/info übernehmen; true = Konto muss neu angemeldet werden
	bool apply(const Json &info);
	std::string accountFingerprint() const;
	std::string codecList() const;   // baresip-Namen in fester Reihenfolge
};

extern Settings g_settings;
// Schreiben nur im Hauptthread und unter dieser Sperre; Hintergrundthreads lesen über SettingsCopy()
#include <mutex>
extern std::mutex g_settingsLock;
Settings SettingsCopy();
// Gültiges Gerätegeheimnis (32–80 Zeichen aus A–Z, a–z, 0–9, _ und -), wie telrise es prüft
bool GeheimnisGueltig(const std::string &g);

// Autostart (HKCU\...\Run) und Protokoll-Handler tel:/sip:/callto: registrieren
void ApplyAutostart(bool on);
void RegisterUrlHandlers();
