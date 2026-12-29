// sip.cpp – siehe sip.h
#include "sip.h"
#include "markieren.h"
#include "app.h"
#include "http.h"
#include "json.h"
#include "kollegen.h"
#include "chat.h"
#include "settings.h"
#include "telrisesip.h"
#include "features.h"
#include "sprache.h"
#include <mmsystem.h>
#include <algorithm>
#include <atomic>
#include <thread>
#include <utility>

Sip g_sip;

namespace {

std::atomic<bool> g_pollRunning{ false };
std::atomic<int> g_pollGeneration{ 0 };

// Läuft im baresip-Thread: nur kopieren und an den Hauptthread geben
void Callback(int ev, const char *callId, const char *peer, const char *text, void *)
{
	if (ev == TELRISESIP_LOG) {
		std::string t = text ? text : "";
		while (!t.empty() && (t.back() == '\n' || t.back() == '\r'))
			t.pop_back();
		Log(t);
		return;
	}
	if (ev == TELRISESIP_TRACE) {
		Log(std::string("SIP ") + (peer ? peer : "") + "\n" + (text ? text : ""));
		return;
	}
	auto *e = new SipEvent{ ev, callId ? callId : "", peer ? peer : "", text ? text : "" };
	if (!g_app.hwnd || !PostMessageW(g_app.hwnd, WM_APP_SIP, 0, (LPARAM)e))
		delete e;
}

// libre liest Konfigurationswerte nur bis zum ersten Leerzeichen (kein Quoting). Liegt die App z. B. in
// „…\Programs\Telrise Softphone“, kam nur „…\Programs\Telrise“ an: keine Wurzelzertifikate, Anmeldung über TLS
// scheiterte mit „protocol error“. Deshalb der kurze 8.3-Pfad; fehlt der (8.3-Namen abgeschaltet), der relative
// Name aus dem Programmordner als Arbeitsverzeichnis (OpenSSL liest die Datei beim Start von baresip).
static std::string CaPfadOhneLeerzeichen(const std::wstring &pfad)
{
	std::string lang = U(pfad);
	if (lang.find_first_of(" \t") == std::string::npos) return lang;
	wchar_t kurz[MAX_PATH];
	DWORD n = GetShortPathNameW(pfad.c_str(), kurz, MAX_PATH);
	if (n > 0 && n < MAX_PATH) {
		std::string k = U(kurz);
		if (k.find_first_of(" \t") == std::string::npos) return k;
	}
	SetCurrentDirectoryW(g_app.exeDir.c_str());
	return "cacert.pem";
}

std::string BaresipConfig(const Settings &s)
{
	std::string out = s.audioOutputId.empty() ? "default" : s.audioOutputId;
	std::string in = s.audioInputId.empty() ? "default" : s.audioInputId;
	std::wstring caW = g_app.exeDir + L"\\cacert.pem";
	bool caDa = GetFileAttributesW(caW.c_str()) != INVALID_FILE_ATTRIBUTES;
	std::string ca = CaPfadOhneLeerzeichen(caW);
	std::string cfg =
		// Port egal (Anmeldung über das Gateway per TCP/TLS mit RFC 5626); dns_getaddrinfo: Resolver des Systems
		"sip_listen 0.0.0.0:0\n"
		"filter_registrar udp,tcp,tls\n"
		"sip_transports tcp,tls\n"   // kein UDP: spart je lokaler Adresse einen Socket
		// Nur IPv4: Gateway und CME sind IPv4. Windows hat oft Dutzende (temporaere) IPv6-Adressen, die nach
		// Ruhezustand wegfallen; baresip bindet an jede einzeln, eine ungueltige laesst alle Transporte scheitern.
		"net_af ipv4\n"
		"dns_getaddrinfo yes\n"
		"audio_player wasapi," + out + "\n"
		"audio_source wasapi," + in + "\n"
		"audio_alert wasapi," + out + "\n"
		"rtp_ports 30000-30999\n"
		"rtp_timeout 60\n"
		"opus_bitrate 32000\n"
		// Video (telrisevideo_win.cpp): Kamera über Media Foundation, H.264 über die Windows-Codecs. NV12 ohne
		// Umwandlung durch baresip (am Mac legte die Umwandlung einen Puffer nur in der Größe des ersten Bildes an).
		"video_source telrisecam," + s.videoDeviceId + "\n"
		"video_display telrisedisp,app\n"
		"video_size 1280x720\n"
		"video_fps 30\n"
		"videnc_format nv12\n"
		"video_bitrate 1500000\n"
		"opus_stereo no\n"
		"opus_sprop_stereo no\n";
	if (caDa)
		cfg += "sip_cafile " + ca + "\nsip_verify_server yes\n";
	else
		cfg += "sip_verify_server yes\n";
	return cfg;
}

std::string UserPart(const std::string &uri)
{
	std::string u = uri;
	if (u.rfind("sip:", 0) == 0) u = u.substr(4);
	else if (u.rfind("sips:", 0) == 0) u = u.substr(5);
	size_t at = u.find('@');
	return at == std::string::npos ? u : u.substr(0, at);
}

} // namespace

std::wstring ErrText(int err)
{
	char buf[128] = {};
	strerror_s(buf, sizeof(buf), err);
	return W(std::string(buf) + " (" + std::to_string(err) + ")");
}

Call *Sip::find(const std::string &id)
{
	for (auto &c : calls_)
		if (c.id == id)
			return &c;
	return nullptr;
}

std::string Sip::StatusText() const
{
	std::string ext = g_settings.extensionNumber.empty() ? "" : " (" + g_settings.extensionNumber + ")";
	switch (reg_) {
	case RegState::Ok: return T("Angemeldet") + ext;
	case RegState::Progress: return T("Anmeldung läuft") + ext;
	case RegState::Failed: return TF("Anmeldung fehlgeschlagen: {0}", { regText_ });
	default:
		if (!g_settings.hasTelrise() || g_settings.extensionNumber.empty())
			return T("Nicht eingerichtet – Einstellungen öffnen");
		return T("Nicht angemeldet") + ext;
	}
}

void Sip::Changed()
{
	TrayUpdate();
	ToastUpdate();
	DialpadOnCallsChanged();
	VideoOnCallsChanged();
	TastaturAktualisieren();
}

// Läuft das Gespräch (noch) mit Video? Fragt baresip im Hintergrund und aktualisiert die Fenster.
void Sip::RefreshVideo(const std::string &id)
{
	RunInBackground([id] {
		bool v = telrisesip_call_video_active(id.c_str());   // ruhend angebotenes Video (inactive) zählt nicht
		RunOnMain([id, v] {
			if (Call *x = g_sip.find(id)) {
				if (x->video != v)
					Log(TF("Video {0}: {1}", { (v ? T("an") : T("aus")), x->remoteURI }));
				x->video = v;
				g_sip.Changed();
			}
		});
	});
}

void Sip::RefreshInfo(const std::string &id)
{
	Call *c = find(id);
	if (!c || !c->answered() || (c->infoTick && GetTickCount64() - c->infoTick < 2000))
		return;
	c->infoTick = GetTickCount64();
	RunInBackground([id] {
		char buf[256] = {};
		if (telrisesip_call_info(id.c_str(), buf, sizeof(buf)) != 0)
			return;
		std::string info = buf;
		bool video = telrisesip_call_video_active(id.c_str());
		RunOnMain([id, info, video] {
			Call *x = g_sip.find(id);
			if (!x)
				return;
			if (x->video != video) {   // die Gegenstelle hat Video zu- oder abgeschaltet
				x->video = video;
				Log(TF("Video {0}: {1}", { (video ? T("an") : T("aus")), x->remoteURI }));
				g_sip.Changed();
			}
			if (x->info == info)
				return;
			x->info = info;
			Log(TF("Gespräch {0}: {1}", { x->remoteURI, info }));
			ToastUpdate();
		});
	});
}

void Sip::Start()
{
	if (started_)
		return;
	Settings s = SettingsCopy();
	std::string software = "Telrise Softphone/" TELRISE_BUILD_NUMBER " (Windows)";
	int err = telrisesip_start(software.c_str(), BaresipConfig(s).c_str(), "g711,libg722,opus,srtp,wasapi", Callback, nullptr);
	if (err) {
		Log(TF("baresip-Start fehlgeschlagen: {0}", { U(ErrText(err)) }));
		reg_ = RegState::Failed;
		regText_ = T("baresip startet nicht");
		Changed();
		return;
	}
	started_ = true;
	telrisesip_set_trace(true);
	telrisesip_set_video_handler(VideoOnFrame, nullptr);
	// Feste Geräte-ID (+sip.instance): Kamailio ersetzt damit die vorige Anmeldung dieses Geräts (RFC 5626)
	telrisesip_set_instance(s.sipInstance.c_str());
	Log(TF("Telrise Softphone {0}, baresip gestartet", { g_app.buildText }));
	StartEventPoll();
	if (s.hasTelrise())
		Provision(true);
	else
		ApplyAccount();
}

void Sip::Shutdown()
{
	g_pollRunning = false;
	if (!started_)
		return;
	started_ = false;
	Log(T("Beenden: abmelden …"));
	// Wächter: Beenden muss immer klappen. Hängt das Aufräumen (baresip-Thread, Audio), Prozess hart beenden.
	static HANDLE done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
	std::thread([] {
		if (WaitForSingleObject(done, 5000) == WAIT_TIMEOUT) {
			Log(T("Beenden hängt – Prozess wird hart beendet"));
			TerminateProcess(GetCurrentProcess(), 1);
		}
	}).detach();
	telrisesip_unsubscribe(0);
	Log(T("Beenden: Abos beendet"));
	if (accountActive_) {
		telrisesip_unregister();
		// Abmeldung abschicken lassen (läuft im baresip-Thread)
		Sleep(700);
		Log(T("Beenden: abgemeldet"));
	}
	telrisesip_stop();
	SetEvent(done);
	Log(T("Beendet"));
}

void Sip::Provision(bool thenApply)
{
	if (provisioning_)
		return;
	if (!thenApply && !calls_.empty()) {   // geänderte Zugangsdaten bauten das Konto neu auf und beendeten das Gespräch
		provisionNachher_ = true;
		return;
	}
	Settings s = SettingsCopy();
	if (!s.hasTelrise() || s.extensionNumber.empty()) {
		if (thenApply)
			ApplyAccount();
		return;
	}
	provisioning_ = true;
	RunInBackground([thenApply] {
		std::string alt = SettingsCopy().telriseURL;
		HttpResult r = ClientAPI::Info();
		// Noch mit http://<IP> eingerichtet: auf die https-Adresse der Anlage umstellen, sobald sie antwortet
		std::string neu = r.ok() && _strnicmp(alt.c_str(), "http://", 7) == 0 ? r.json["web"].s() : "";
		if (!neu.empty() && !ClientAPI::Antwortet(neu))
			neu.clear();
		RunOnMain([r, thenApply, alt, neu] {
			Sip &sip = g_sip;
			sip.provisioning_ = false;
			bool changed = false;
			if (r.ok()) {
				changed = g_settings.apply(r.json);
				if (!neu.empty() && g_settings.telriseURL == alt) {
					{
						std::lock_guard<std::mutex> l(g_settingsLock);
						g_settings.telriseURL = neu;
						g_settings.save();
					}
					Log(TF("telrise-Adresse umgestellt auf {0}", { neu }));
				}
				KlingeltonAbgleichen(r.json["klingelton"]["id"].s(), r.json["klingelton"]["name"].s());
				ChatAnAus(r.json["chat"].truthy());   // fehlt das Feld (älteres telrise): aus
				std::string st = TF("Von telrise übernommen ({0})", { NowText().substr(11, 5) });
				if (r.json["mobile_auth"]["password"].s().empty())
					st = g_settings.deviceLabel.empty()
						? T("Gerätename fehlt – in telrise (Tab Softphone → Mobilgeräte) anlegen und hier eintragen")
						: TF("{0} ist in telrise nicht als Mobilgerät angelegt (Tab Softphone → Mobilgeräte)", { g_settings.deviceLabel });
				{
					std::lock_guard<std::mutex> l(g_settingsLock);
					g_settings.provisioningStatus = st;
				}
				Log(TF("telrise: Einstellungen übernommen, Gateway {0}:{1} {2}", { g_settings.gatewayHost, std::to_string(g_settings.gatewayPort), g_settings.transport }));
			} else {
				std::lock_guard<std::mutex> l(g_settingsLock);
				g_settings.provisioningStatus = r.error;
				Log(TF("telrise: {0}", { r.error }));
			}
			if (thenApply || changed || !sip.accountActive_)
				sip.ApplyAccount();
			sip.Changed();
		});
	});
}

void Sip::ApplyAccount()
{
	if (!started_) {
		Start();
		return;
	}
	int generation = ++applyGeneration_;
	bool wasRegistered = accountActive_ && (reg_ == RegState::Ok || reg_ == RegState::Progress);
	reg_ = RegState::None;
	if (accountActive_) {
		telrisesip_remove_account();
		accountActive_ = false;
	}
	Changed();
	if (wasRegistered) {
		// erst die alte Anmeldung beenden lassen, dann neu anmelden
		Log(T("Konto wird neu angemeldet – alte Anmeldung wird zuerst beendet"));
		RunInBackground([generation] {
			Sleep(3000);
			RunOnMain([generation] {
				if (g_sip.applyGeneration_ == generation)
					g_sip.AddAccount();
			});
		});
	} else {
		AddAccount();
	}
}

void Sip::AddAccount()
{
	Settings s = SettingsCopy();
	if (!s.isConfigured() || s.password.empty()) {
		Log(T("Kein Konto konfiguriert (Nebenstelle, telrise, Gerätename prüfen)"));
		Changed();
		return;
	}
	std::string tp = s.transport == "tls" ? "tls" : "tcp";
	std::string aor = "<sip:" + s.extensionNumber + "@" + s.cmeHost + ">";
	if (!s.displayName.empty()) {
		std::string dn = s.displayName;
		dn.erase(std::remove(dn.begin(), dn.end(), '"'), dn.end());
		aor = "\"" + dn + "\" " + aor;
	}
	std::string authId = s.authUser;
	if (authId.empty()) {
		authId = s.extensionNumber;
		if (!authId.empty() && authId[0] == '+')
			authId.erase(0, 1);
	}
	aor += ";auth_user=" + authId + ";auth_pass=" + s.password;
	aor += ";outbound=\"sip:" + s.gatewayHost + ":" + std::to_string(s.gatewayPort) + ";transport=" + tp + "\"";
	// RFC 5626: baresip hält die Verbindung mit Keepalives offen und meldet sich nach einem Abbruch sofort neu an
	aor += ";regint=600;sipnat=outbound;answermode=manual;ptime=20";
	std::string codecs = s.codecList();
	if (!codecs.empty())
		aor += ";audio_codecs=" + codecs;
	// Kamailio/rtpengine verschlüsseln die Strecke zu den Apps: über TLS verpflichtend (nur RTP/SAVP), sonst nicht
	aor += tp == "tls" ? ";mediaenc=srtp-mand" : ";mediaenc=srtp";

	// CME ordnet INVITEs dem Pool über den Gerätenamen im Contact zu (MOB<Nummer>)
	std::string hdrParams = "+u.sip!devicename.ccm.cisco.com=\"" + s.mobilePoolName() +
	                        "\";+u.sip!model.ccm.cisco.com=\"503\"";
	reg_ = RegState::Progress;
	regText_.clear();
	int err = telrisesip_set_account(aor.c_str(), "telrise-srtp=1", hdrParams.c_str(), nullptr);
	if (err) {
		Log(TF("Konto-Fehler: {0}", { U(ErrText(err)) }));
		reg_ = RegState::Failed;
		regText_ = U(ErrText(err));
		Changed();
		return;
	}
	accountActive_ = true;
	Log(TF("Konto sip:{0}@{1} über {2}:{3} ({4}), Codecs {5}", { s.extensionNumber, s.cmeHost, s.gatewayHost, std::to_string(s.gatewayPort), tp, codecs }));
	Changed();
}

void Sip::NetworkChanged()
{
	if (!started_)
		return;
	Log(T("Netz geändert – Transporte neu"));
	RunInBackground([] { telrisesip_network_changed(); });
}

void Sip::OnEvent(const SipEvent &e)
{
	Call *c = e.callId.empty() ? nullptr : find(e.callId);
	switch (e.ev) {
	case TELRISESIP_REGISTER_OK:
		reg_ = RegState::Ok;
		regText_ = e.text;
		Log(TF("Angemeldet: {0}", { e.text }));
		DeskStartMonitoring();   // Statusabo des Tischtelefons läuft über dieses Konto
		break;
	case TELRISESIP_REGISTER_FAIL:
		reg_ = RegState::Failed;
		regText_ = e.text;
		Log(TF("Anmeldung fehlgeschlagen: {0}", { e.text }));
		break;
	case TELRISESIP_UNREGISTERED:
		if (reg_ == RegState::Ok)
			reg_ = RegState::None;
		break;
	case TELRISESIP_CALL_INCOMING: {
		if (!c) {
			Call n;
			n.id = e.callId;
			n.remoteURI = e.peer;
			n.name = e.text;
			n.incoming = true;
			n.state = CallState::Incoming;
			n.created = time(nullptr);
			calls_.push_back(n);
		}
		Log(TF("Eingehender Anruf von {0}{1}", { e.peer, (e.text.empty() ? "" : " (" + e.text + ")") }));
		// Beim Bildschirm teilen weitere Anrufe ohne Anzeige an die Voicemail (wie am Mac)
		if (!screenCall_.empty() && screenCall_ != e.callId) {
			Log(T("Bildschirm wird geteilt – Anruf geht an die Voicemail"));
			Decline(e.callId, true);
		}
		break;
	}
	case TELRISESIP_CALL_OUTGOING:
		if (!c) {
			Call n;
			n.id = e.callId;
			n.remoteURI = e.peer;
			n.state = CallState::Outgoing;
			n.created = time(nullptr);
			calls_.push_back(n);
		}
		break;
	case TELRISESIP_CALL_RINGING:
		if (c) c->state = CallState::Ringing;
		break;
	case TELRISESIP_CALL_PROGRESS:
		if (c) c->state = CallState::Early;
		break;
	case TELRISESIP_CALL_ESTABLISHED:
		if (c) {
			c->state = CallState::Established;
			c->established = time(nullptr);
			std::string id = c->id;
			if (muted_)
				RunInBackground([id] { telrisesip_mute(id.c_str(), true); });
			RefreshVideo(id);
			if (c->videoAfterSetup) {
				// Die CME beantwortet das Übernehmen mit dem Stand des gehaltenen Gesprächs (m=video 0), ohne Video
				// mit der Gegenstelle neu auszuhandeln. Deshalb nach dem Aufbau einmal selbst nachfordern (wie am Mac).
				c->videoAfterSetup = false;
				RunInBackground([id] {
					Sleep(1500);
					RunOnMain([id] { if (g_sip.find(id)) g_sip.SetVideo(id, true); });
				});
			}
			RefreshInfo(id);
		}
		break;
	case TELRISESIP_CALL_CLOSED:
		if (c) {
			Log(TF("Gespräch beendet: {0}{1}", { c->remoteURI, (e.text.empty() ? "" : " (" + e.text + ")") }));
			if (c->heldLocal)
				ReportHeld(*c, false);
			if (c->recording)
				Log(TF("Lokale Aufnahme gespeichert: {0}", { c->recordingPath }));
			if (c->id == screenCall_) {
				screenCall_.clear();
				screenSpec_.clear();
				MarkierenTeilenGeaendert();
			}
			HistoryAdd(*c, c->incoming && !c->answered());
			bool skipped = !screenCall_.empty();   // beim Teilen an die Voicemail gegeben
			if (c->incoming && !c->answered() && !skipped) {
				std::string num = UserPart(c->remoteURI), name = c->name;
				ContactMatch m;
				if ((name.empty() || name == num) && ContactLookup(num, m))
					name = m.name;
				TrayBalloon(T(L"Verpasster Anruf"), W(name.empty() || name == num ? num : name + " (" + num + ")"));
			}
			std::string id = c->id;
			calls_.erase(std::remove_if(calls_.begin(), calls_.end(), [&](const Call &x) { return x.id == id; }), calls_.end());
			if (calls_.empty() && provisionNachher_) {
				provisionNachher_ = false;
				Provision(false);
			}
		}
		break;
	case TELRISESIP_CALL_HOLD:
		if (c) c->heldRemote = true;
		break;
	case TELRISESIP_CALL_RESUME:
		if (c) c->heldRemote = false;
		break;
	case TELRISESIP_CALL_MENC:
		Log(TF("Verschlüsselung: {0}", { e.text }));
		break;
	case TELRISESIP_NOTIFY:
		DeskOnNotify(atoi(e.callId.c_str()), e.text);
		break;
	case TELRISESIP_SUB_CLOSED:
		DeskOnSubClosed(atoi(e.callId.c_str()), e.text);
		break;
	default:
		break;
	}
	Changed();
}

std::string Sip::PlaceCall(const std::string &number, bool video)
{
	std::string n = NormalizeNumber(number);
	if (n.empty())
		return "";
	// Modus Tischtelefon: das Telefon wählt (Cisco XML „Dial:“), Videoanrufe bleiben am PC
	if (g_settings.deskMode && DeskActive() && !video && n.find('@') == std::string::npos) {
		lastDialed = n;
		DeskDial(n);
		return "desk:" + n;
	}
	if (!started_ || !accountActive_) {
		TrayBalloon(L"Telrise Softphone", T(L"Nicht angemeldet – Anruf nicht möglich"));
		return "";
	}
	std::string target = n.find('@') != std::string::npos ? n : "sip:" + n + "@" + g_settings.cmeHost;
	if (target.rfind("sip", 0) != 0)
		target = "sip:" + target;
	// Video nur auf Wunsch: ein m=video im Angebot an reine Audio-Gegenstellen (Trunk) vermeiden. Adressen
	// (Webex u. a.) bekommen es immer angeboten, sonst lässt es sich dort nicht zuschalten (wie am Mac).
	bool offerVideo = g_settings.videoEnabled && (video || n.find('@') != std::string::npos);
	char buf[256] = {};
	// Ohne Video: auf Wunsch Video ruhend anbieten, damit es sich im Gespräch einschalten lässt (Versuch, 16.12.)
	bool idleVideo = !offerVideo && g_settings.videoEnabled && g_settings.videoIdleOffer;
	int err = idleVideo ? telrisesip_dial_idle_video(target.c_str(), nullptr, buf, sizeof(buf))
	                    : telrisesip_dial(target.c_str(), nullptr, nullptr, offerVideo, buf, sizeof(buf));
	if (err) {
		Log(TF("Anruf fehlgeschlagen: {0}", { U(ErrText(err)) }));
		TrayBalloon(T(L"Anruf fehlgeschlagen"), ErrText(err));
		return "";
	}
	lastDialed = n;
	std::string id = buf;
	if (!find(id)) {
		Call c;
		c.id = id;
		c.remoteURI = target;
		c.state = CallState::Outgoing;
		c.created = time(nullptr);
		calls_.push_back(c);
	}
	if (muted_)
		telrisesip_mute(id.c_str(), true);
	Log(TF(offerVideo ? "Videoanruf an {0}" : "Anruf an {0}", { target }));
	Changed();
	return id;
}

void Sip::Accept(const std::string &id)
{
	// Laufende Gespräche zuerst halten (Anklopfen)
	for (auto &c : calls_)
		if (c.id != id && c.answered() && !c.heldLocal)
			SetHeld(c.id, true);
	bool video = g_settings.videoEnabled;
	RunInBackground([id, video] {
		int err = telrisesip_answer_video(id.c_str(), video);
		if (err)
			Log(TF("Annehmen fehlgeschlagen: {0}", { U(ErrText(err)) }));
	});
}

void Sip::Hangup(const std::string &id)
{
	RunInBackground([id] { telrisesip_hangup(id.c_str(), 0); });
}

// Abweisen. An die Voicemail: 302 auf die Voicemail-Nummer – CME leitet dann den GANZEN Anruf um (auch bei
// weiteren klingelnden Geräten). Ohne Nummer 486 (call-forward busy), sonst 603.
void Sip::Decline(const std::string &id, bool toVoicemail)
{
	std::string vm = g_settings.voicemailNumber.empty() ? "" : "sip:" + g_settings.voicemailNumber + "@" + g_settings.cmeHost;
	RunInBackground([id, toVoicemail, vm] {
		if (toVoicemail && !vm.empty()) {
			int err = telrisesip_redirect(id.c_str(), vm.c_str());
			if (!err) {
				Log(TF("An Voicemail umgeleitet ({0})", { vm }));
				return;
			}
			Log(TF("Umleiten an Voicemail fehlgeschlagen: {0} – lehne mit besetzt ab", { U(ErrText(err)) }));
		}
		telrisesip_hangup(id.c_str(), toVoicemail ? 486 : 603);
	});
}

// Halten / Fortsetzen wie ein Cisco-Telefon: re-INVITE mit "Call-Info: <urn:x-cisco-remotecc:hold|resume>" –
// nur so sehen die anderen Geräte der Shared Line es.
void Sip::SetHeld(const std::string &id, bool held)
{
	std::string hdr = std::string("Call-Info: <urn:x-cisco-remotecc:") + (held ? "hold" : "resume") + ">\r\n";
	int err = telrisesip_hold(id.c_str(), held, hdr.c_str());
	if (err) {
		Log(TF("Halten: {0}", { U(ErrText(err)) }));
		return;
	}
	if (Call *c = find(id)) {
		c->heldLocal = held;
		ReportHeld(*c, held);
	}
	Log(held ? T("Gespräch gehalten") : T("Gespräch fortgesetzt"));
	Changed();
}

// Gehalten/fortgesetzt an telrise melden: Für die CME sind alle Apps einer Nummer EIN Pool (MOB…), sie meldet das
// Halten den anderen Apps nicht. telrise schickt ihnen dann „Übernehmen“ (Replaces mit Call-ID und Tags).
void Sip::ReportHeld(const Call &c, bool held)
{
	if (!g_settings.hasTelrise() || g_settings.deviceLabel.empty())
		return;
	std::string localTag, remoteTag;
	if (held) {
		char buf[256] = {};
		int err = telrisesip_call_tags(c.id.c_str(), buf, sizeof(buf));
		if (err) {
			Log(TF("Halten melden: keine Dialog-Tags ({0})", { U(ErrText(err)) }));
			return;
		}
		std::string t = buf;
		size_t sp = t.find(' ');
		if (sp == std::string::npos)
			return;
		localTag = t.substr(0, sp);
		remoteTag = t.substr(sp + 1);
	}
	std::string id = c.id, uri = c.remoteURI, name = c.name;
	RunInBackground([held, id, localTag, remoteTag, uri, name] {
		HttpResult r = ClientAPI::ReportHeld(held, id, localTag, remoteTag, uri, name);
		if (!r.ok())
			Log(TF("Halten melden: {0}", { r.error }));
	});
}

void Sip::SetMuted(bool muted)
{
	muted_ = muted;
	for (auto &c : calls_) {
		std::string id = c.id;
		RunInBackground([id, muted] { telrisesip_mute(id.c_str(), muted); });
	}
	Changed();
}

void Sip::SendDtmf(char key)
{
	for (auto &c : calls_)
		if (c.answered() && !c.heldLocal) {
			std::string id = c.id;
			RunInBackground([id, key] { telrisesip_send_dtmf(id.c_str(), key); });
			return;
		}
}

// Übernehmen wie ein Cisco-Telefon: INVITE an die Gegenstelle mit
// "Replaces: <call-id>;to-tag=<Tag des haltenden Geräts>;from-tag=<Tag der CME>"; From mit der CME-IP, sonst
// ordnet CME das Gespräch keinem Pool der Shared Line zu.
void Sip::TakeOver(const HeldLineCall &h)
{
	DismissHeld(h.callId);
	if (!started_ || !accountActive_)
		return;
	Log(TF("Übernehme gehaltenes Gespräch {0}", { h.remoteURI }));
	std::string from = g_settings.cmeIP.empty() ? "" : "sip:" + g_settings.extensionNumber + "@" + g_settings.cmeIP;
	std::string rep = h.callId + ";to-tag=" + h.localTag + ";from-tag=" + h.remoteTag;
	// Gegenüber mit Adresse (name@domain, z. B. Webex): Video wieder anbieten, sonst geht das Bild beim Übernehmen
	// verloren. Rufnummern (Trunk) nur mit Ton.
	std::string user = UserPart(h.remoteURI);
	bool isAddress = !user.empty() && user.find_first_not_of("+0123456789*#") != std::string::npos;
	bool video = isAddress && g_settings.videoEnabled;
	char buf[256] = {};
	int err = telrisesip_dial(h.remoteURI.c_str(), from.empty() ? nullptr : from.c_str(), rep.c_str(), video, buf, sizeof(buf));
	if (err) {
		Log(TF("Übernehmen fehlgeschlagen: {0}", { U(ErrText(err)) }));
		return;
	}
	Call c;
	c.id = buf;
	c.remoteURI = h.remoteURI;
	c.name = h.remoteName;
	c.state = CallState::Outgoing;
	c.created = time(nullptr);
	c.videoAfterSetup = video;
	if (!find(c.id))
		calls_.push_back(c);
	Changed();
}

void Sip::DismissHeld(const std::string &callId)
{
	held_.erase(std::remove_if(held_.begin(), held_.end(), [&](const HeldLineCall &x) { return x.callId == callId; }),
	            held_.end());
	Changed();
}

void Sip::SetVideo(const std::string &id, bool on)
{
	if (!started_)
		return;
	RunInBackground([id, on] {
		int err = telrisesip_set_video(id.c_str(), on);
		if (err)
			Log(TF("Video {0} fehlgeschlagen: {1}", { (on ? T("an") : T("aus")), U(ErrText(err)) }));
		if (err == ENOTSUP && on)
			// baresip legt bei Anrufen ohne Video keinen Video-Kanal an; zuschalten geht nur bei Videoanrufen
			RunOnMain([] {
				TrayBalloon(L"Video", T(L"Dieses Gespräch wurde ohne Video aufgebaut. Video lässt sich nur in Videoanrufen einschalten (Kamera-Knopf neben „Anruf“)."));
			});
		// Die Antwort der Gegenstelle kommt erst mit dem re-INVITE; danach den Stand neu holen
		Sleep(1500);
		RunOnMain([id] { g_sip.RefreshVideo(id); });
	});
}

void Sip::SetVideoDevice(const std::string &dev)
{
	if (!started_)
		return;
	RunInBackground([dev] { telrisesip_set_video_device(dev.c_str()); });
}

// Lokale Aufnahme (interne Gespräche): "<yyyy-MM-dd HH.mm.ss> <Nummer>.wav" im Aufnahme-Ordner wie am Mac
void Sip::SetLocalRecording(const std::string &id, bool on)
{
	Call *c = find(id);
	if (!c || !started_)
		return;
	std::string path;
	if (on) {
		SYSTEMTIME t;
		GetLocalTime(&t);
		char stamp[32];
		snprintf(stamp, sizeof(stamp), "%04d-%02d-%02d %02d.%02d.%02d", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute,
		         t.wSecond);
		std::string num = UserPart(c->remoteURI);
		for (char &ch : num)
			if (strchr("\\/:*?\"<>|", ch))
				ch = '_';
		path = U(RecordingsFolder()) + "\\" + stamp + " " + (num.empty() ? "Anruf" : num) + ".wav";
	}
	int err = telrisesip_record(id.c_str(), on ? path.c_str() : nullptr);
	if (err) {
		Log(TF("Lokale Aufnahme: {0}", { U(ErrText(err)) }));
		return;
	}
	if (on)
		c->recordingPath = path;
	else if (c->recording)
		Log(TF("Lokale Aufnahme gespeichert: {0}", { c->recordingPath }));
	c->recording = on;
	Log(on ? TF("Lokale Aufnahme: {0}", { path }) : T("Lokale Aufnahme beendet"));
	Changed();
}

bool Sip::SetScreen(const std::string &id, const std::string &spec)
{
	if (!started_ || !find(id))
		return false;
	bool on = !spec.empty();
	if (on)
		telrisesip_screen_filter((void *)spec.c_str());   // kopiert den Text
	int err = 0;
	if (on && screenCall_ == id)
		err = telrisesip_screen_update((void *)spec.c_str());   // nur die Auswahl wechseln
	else
		err = telrisesip_set_screen(id.c_str(), on);
	if (err) {
		Log(TF("Bildschirm teilen {0}: {1}", { (on ? T("an") : T("aus")), U(ErrText(err)) }));
		if (on)
			TrayBalloon(T(L"Bildschirm teilen"), T(L"Geht nur in Gesprächen mit Video"));
		return false;
	}
	screenCall_ = on ? id : "";
	screenSpec_ = spec;
	MarkierenTeilenGeaendert();
	Log(on ? TF("Bildschirm teilen: {0}", { spec }) : T("Bildschirm teilen beendet – zurück zur Kamera"));
	Changed();
	return true;
}

void Sip::CheckScreenTarget()
{
	if (screenSpec_.rfind("window:", 0) != 0)
		return;
	HWND w = (HWND)(uintptr_t)_strtoui64(screenSpec_.c_str() + 7, nullptr, 10);
	if (!IsWindow(w)) {
		Log(T("Geteiltes Fenster geschlossen"));
		SetScreen(screenCall_, "");
	}
}

void Sip::SetAudioDevices(const std::string &input, const std::string &output)
{
	if (!started_)
		return;
	std::string in = input, out = output;
	RunInBackground([in, out] { telrisesip_set_audio_devices(in.c_str(), out.c_str()); });
}

// --- Ereignisse von telrise (Long-Poll) ---

void Sip::OnAppEvent(const Json &ev)
{
	std::string type = ev["type"].s();
	if (type == "held") {
		HeldLineCall h{ ev["callId"].s(), ev["localTag"].s(), ev["remoteTag"].s(), ev["remoteURI"].s(),
		                ev["remoteName"].s(), ev["holder"].s() };
		if (h.callId.empty() || h.remoteURI.empty() || find(h.callId))
			return;   // eigenes Gespräch
		if (!g_settings.deviceLabel.empty() && _stricmp(h.holder.c_str(), g_settings.deviceLabel.c_str()) == 0)
			return;
		held_.erase(std::remove_if(held_.begin(), held_.end(), [&](const HeldLineCall &x) { return x.callId == h.callId; }),
		            held_.end());
		held_.push_back(h);
		Log(TF("Gehalten auf {0}: {1}", { h.holder, h.remoteURI }));
		PlaySoundW(L"SystemNotification", nullptr, SND_ALIAS | SND_ASYNC | SND_NODEFAULT);
		Changed();
	} else if (type == "heldEnd") {
		DismissHeld(ev["callId"].s());
	} else if (type == "server") {
		// Einstellungen in telrise geändert; während eines Gesprächs holt sie der nächste Abruf (neues Konto bräche es ab)
		if (calls_.empty())
			Provision(false);
		else
			provisionNachher_ = true;
	} else if (type == "chat") {
		ChatLaden();   // Ereignis ohne Inhalt: nur „es gibt Neues“, die App holt es selbst
	} else if (type == "lobby") {
		TrayBalloon(W("Lobby " + ev["room"].s()), W(TF("{0} wartet", { ev["name"].s(T("Jemand")) })));
	}
}

void Sip::StartEventPoll()
{
	int gen = ++g_pollGeneration;
	g_pollRunning = true;
	std::thread([gen] {
		long long since = 0;
		int failures = 0;
		// Zuletzt gemeldeter Stand der Besetztanzeige, unabhängig davon, ob das Laden der Liste klappte
		// (sonst Dauerabfrage). Nur relevant, solange das Fenster „Kollegen“ sichtbar ist.
		long long pStand = -1;
		bool einmal = true;   // einmal beim Start: der eigene Name der Liste „Kollegen“ steht am Reiter
		while (g_pollRunning && g_pollGeneration == gen) {
			Settings s = SettingsCopy();
			if (!s.hasTelrise() || s.extensionNumber.empty()) {
				Sleep(5000);
				continue;
			}
			bool praesenz = KollegenAktiv();   // ohne sichtbares Fenster: Anfrage wie früher, ohne `praesenz`
			ULONGLONG begin = GetTickCount64();
			HttpResult r = ClientAPI::Events(since, since > 0 ? 25 : 0, praesenz, pStand);
			if (!r.ok()) {
				failures++;
				Sleep((DWORD)std::min(60000, 2000 * failures));
				continue;
			}
			failures = 0;
			if (std::exchange(einmal, false))
				KollegenLaden();
			long long last = r.json["last"].i(since);
			if (praesenz && r.json.has("praesenz")) {
				long long p = r.json["praesenz"].i(-1);
				if (p != KollegenStand())
					KollegenLaden();
				pStand = p;
			}
			if (since > 0) {
				for (const Json &e : r.json["events"].arr) {
					Json copy = e;
					RunOnMain([copy] { g_sip.OnAppEvent(copy); });
				}
			}
			// Absicherung: eine sofortige Antwort ohne Ereignisse darf nie zur Dauerabfrage werden
			if (r.json["events"].arr.empty() && (since > 0 || last == 0) && GetTickCount64() - begin < 1000)
				Sleep(2000);
			since = last;
		}
	}).detach();
}
