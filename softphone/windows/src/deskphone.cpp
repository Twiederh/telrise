// deskphone.cpp – Tischtelefon fernsteuern (wie DeskPhoneController.swift / CiscoXML.swift / DialogInfo.swift).
// Befehle: HTTP POST http://<telefon>/CGI/Execute mit CiscoIPPhoneExecute (Dial:, Key:, SendDigits:), Zugang
// Basic-Auth (Benutzer/Passwort von telrise, das die Authentication URL der Telefone beantwortet).
// Status: SUBSCRIBE presence auf die Nebenstelle des Telefons über das eigene Konto. CME liefert für SIP-Telefone
// nur presence (frei/belegt); „dialog“ nimmt sie an, schickt aber nie NOTIFYs.
#include "features.h"
#include "app.h"
#include "http.h"
#include "settings.h"
#include "sip.h"
#include "telrisesip.h"
#include "sprache.h"
#include <winhttp.h>
#include <wincrypt.h>
#include <algorithm>
#include <regex>

namespace {

DeskStatus g_status;
std::string g_pending, g_lastResult, g_lastBody;
int g_subId = 0;
int g_retryGen = 0, g_pendingGen = 0;

std::string Lower(std::string s)
{
	std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) { return (char)tolower(c); });
	return s;
}

// Nur Ziffern, *, #, + und Zeichen für SIP-Adressen – nichts, was das XML aufbrechen kann
std::string Sanitize(const std::string &s)
{
	std::string o;
	for (unsigned char c : s)
		if (isalnum(c) || strchr("*#+@.:-_", c))
			o += (char)c;
	return o;
}

std::string XmlEscape(const std::string &s)
{
	std::string o;
	for (char c : s) {
		switch (c) {
		case '&': o += "&amp;"; break;
		case '"': o += "&quot;"; break;
		case '<': o += "&lt;"; break;
		case '>': o += "&gt;"; break;
		default: o += c;
		}
	}
	return o;
}

std::string Base64(const std::string &s)
{
	DWORD n = 0;
	CryptBinaryToStringA((const BYTE *)s.data(), (DWORD)s.size(), CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, nullptr, &n);
	std::string o(n, '\0');
	CryptBinaryToStringA((const BYTE *)s.data(), (DWORD)s.size(), CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, o.data(), &n);
	o.resize(n);
	return o;
}

std::string ErrorText(int n)
{
	switch (n) {
	case 1: return T("Fehler beim Parsen des CiscoIPPhoneExecute-Objekts");
	case 2: return T("Fehler beim Bilden des Antwortobjekts");
	case 3: return T("Interner Dateifehler");
	case 4: return T("Authentifizierung fehlgeschlagen (url authentication / Zugangsdaten prüfen)");
	case 6: return T("Telefon im falschen Zustand für diese Aktion");
	default: return "unbekannt";
	}
}

// Ergebnis „OK“ oder Fehlertext
std::string Execute(const Settings &s, const std::string &uri)
{
	if (s.deskPhoneHost.empty())
		return T("Keine Telefon-Adresse eingestellt");
	std::string xml = "<?xml version=\"1.0\" encoding=\"utf-8\"?><CiscoIPPhoneExecute><ExecuteItem Priority=\"0\" URL=\"" +
	                  XmlEscape(uri) + "\"/></CiscoIPPhoneExecute>";
	std::string body = "XML=" + UrlEncode(xml);
	HINTERNET ses = WinHttpOpen(L"Telrise Softphone", WINHTTP_ACCESS_TYPE_NO_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
	if (!ses)
		return T("WinHTTP fehlt");
	std::string result;
	HINTERNET con = WinHttpConnect(ses, W(s.deskPhoneHost).c_str(), INTERNET_DEFAULT_HTTP_PORT, 0);
	HINTERNET req = con ? WinHttpOpenRequest(con, L"POST", L"/CGI/Execute", nullptr, WINHTTP_NO_REFERER,
	                                         WINHTTP_DEFAULT_ACCEPT_TYPES, 0)
	                    : nullptr;
	if (req) {
		WinHttpSetTimeouts(req, 5000, 5000, 5000, 5000);
		std::wstring hdr = W("Content-Type: application/x-www-form-urlencoded\r\nAuthorization: Basic " +
		                     Base64(s.deskPhoneUser + ":" + s.deskPhonePassword) + "\r\n");
		if (WinHttpSendRequest(req, hdr.c_str(), (DWORD)-1L, (LPVOID)body.data(), (DWORD)body.size(), (DWORD)body.size(), 0) &&
		    WinHttpReceiveResponse(req, nullptr)) {
			DWORD status = 0, sz = sizeof(status);
			WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX,
			                    &status, &sz, WINHTTP_NO_HEADER_INDEX);
			std::string resp;
			for (;;) {
				DWORD avail = 0, got = 0;
				if (!WinHttpQueryDataAvailable(req, &avail) || !avail)
					break;
				std::string chunk(avail, '\0');
				if (!WinHttpReadData(req, chunk.data(), avail, &got) || !got)
					break;
				resp.append(chunk.data(), got);
				if (resp.size() > 65536)
					break;
			}
			std::smatch m;
			if (status == 401 || status == 403) {
				result = "CiscoIPPhoneError 4: " + ErrorText(4);
			} else if (std::regex_search(resp, m, std::regex("CiscoIPPhoneError[^>]*Number=\"(\\d+)\""))) {
				int n = atoi(m[1].str().c_str());
				result = "CiscoIPPhoneError " + std::to_string(n) + ": " + ErrorText(n);
			} else if (resp.find("CiscoIPPhoneResponse") != std::string::npos) {
				result = "OK";
				std::regex item("ResponseItem[^>]*Status=\"(-?\\d+)\"[^>]*");
				for (auto it = std::sregex_iterator(resp.begin(), resp.end(), item); it != std::sregex_iterator(); ++it)
					if ((*it)[1].str() != "0")
						result = "Status " + (*it)[1].str() + " (" + (*it)[0].str() + ")";
			} else {
				result = TF("Unerwartete Antwort: {0}", { resp.substr(0, 120) });
			}
		} else {
			result = TF("Telefon nicht erreichbar (Fehler {0})", { std::to_string(GetLastError()) });
		}
		WinHttpCloseHandle(req);
	} else {
		result = T("Telefon-Adresse ungültig");
	}
	if (con)
		WinHttpCloseHandle(con);
	WinHttpCloseHandle(ses);
	return result;
}

void SetPending(const std::string &number)
{
	g_pending = number;
	int gen = ++g_pendingGen;
	if (number.empty())
		return;
	// Kein Gespräch zustande gekommen (oder kein Statusabo): Anzeige nicht ewig stehen lassen
	RunInBackground([gen] {
		Sleep(60000);
		RunOnMain([gen] {
			if (gen == g_pendingGen && g_status.state != DeskState::Busy) {
				g_pending.clear();
				g_sip.Changed();
			}
		});
	});
}

void Run(const std::string &label, const std::string &uri, bool clearPendingOnFail = false)
{
	Settings s = SettingsCopy();
	RunInBackground([s, label, uri, clearPendingOnFail] {
		std::string r = Execute(s, uri);
		RunOnMain([label, r, clearPendingOnFail] {
			g_lastResult = label + ": " + r;
			Log(TF("Tischtelefon – {0}", { g_lastResult }));
			if (r != "OK") {
				if (clearPendingOnFail)
					SetPending("");
				TrayBalloon(T(L"Tischtelefon"), W(g_lastResult));
			}
			g_sip.Changed();
		});
	});
}

std::string Key(const std::string &k) { return k.rfind("Key:", 0) == 0 ? k : "Key:" + k; }

std::string NumberFromIdentity(std::string s)
{
	for (const char *p : { "sips:", "sip:", "tel:" })
		if (s.rfind(p, 0) == 0)
			s = s.substr(strlen(p));
	size_t at = s.find('@');
	if (at != std::string::npos) s = s.substr(0, at);
	size_t semi = s.find(';');
	if (semi != std::string::npos) s = s.substr(0, semi);
	return s;
}

// application/dialog-info+xml (RFC 4235) oder application/pidf+xml
DeskStatus Parse(const std::string &body)
{
	DeskStatus st;
	std::string low = Lower(body);
	if (low.find("dialog-info") != std::string::npos) {
		// Dialoge: confirmed > early > trying/proceeding; terminated zählt nicht
		std::regex dlg("<(?:[a-z0-9]+:)?dialog\\s([^>]*)>([\\s\\S]*?)</(?:[a-z0-9]+:)?dialog>");
		std::regex state("<(?:[a-z0-9]+:)?state[^>]*>\\s*([a-z]+)\\s*<");
		std::regex dir("direction=\"([a-z]+)\"");
		std::regex remote("<(?:[a-z0-9]+:)?remote>[\\s\\S]*?<(?:[a-z0-9]+:)?identity([^>]*)>\\s*([^<]*)<");
		struct D { std::string state, direction, identity, display; };
		std::vector<D> ds;
		// im Original (Groß-/Kleinschreibung der Namen erhalten) per Position aus dem kleingeschriebenen Text
		for (auto it = std::sregex_iterator(low.begin(), low.end(), dlg); it != std::sregex_iterator(); ++it) {
			std::string attrs = (*it)[1].str(), inner = (*it)[2].str();
			std::string orig = body.substr((size_t)(*it).position(2), (size_t)(*it).length(2));
			D d;
			std::smatch m;
			if (std::regex_search(inner, m, state)) d.state = m[1].str();
			if (std::regex_search(attrs, m, dir)) d.direction = m[1].str();
			std::string origLow = Lower(orig);
			if (std::regex_search(origLow, m, remote)) {
				size_t pos = (size_t)m.position(2);
				d.identity = orig.substr(pos, (size_t)m.length(2));
				std::string a = orig.substr((size_t)m.position(1), (size_t)m.length(1));
				std::smatch dm;
				if (std::regex_search(a, dm, std::regex("display=\"([^\"]*)\"")))
					d.display = dm[1].str();
			}
			if (d.state != "terminated")
				ds.push_back(d);
		}
		const D *best = nullptr;
		for (const char *want : { "confirmed", "early" })
			for (auto &d : ds)
				if (!best && d.state == want)
					best = &d;
		if (!best && !ds.empty())
			best = &ds.front();
		if (!best) {
			st.state = DeskState::Idle;
			return st;
		}
		if (best->state == "confirmed") st.state = DeskState::Busy;
		else if (best->state == "early") st.state = best->direction == "initiator" ? DeskState::Dialing : DeskState::Ringing;
		else if (best->state == "trying" || best->state == "proceeding") st.state = DeskState::Dialing;
		st.remoteNumber = NumberFromIdentity(best->identity);
		st.remoteName = best->display;
		return st;
	}
	if (low.find("<presence") != std::string::npos || low.find(":presence") != std::string::npos) {
		bool busy = low.find("on-the-phone") != std::string::npos || std::regex_search(low, std::regex("<(?:[a-z0-9]+:)?busy"));
		std::smatch m;
		std::regex note("<(?:[a-z0-9]+:)?note[^>]*>([^<]*)<");
		for (auto it = std::sregex_iterator(low.begin(), low.end(), note); it != std::sregex_iterator(); ++it) {
			std::string n = (*it)[1].str();
			if (n.find("phone") != std::string::npos || n.find("busy") != std::string::npos || n.find("besetzt") != std::string::npos)
				busy = true;
		}
		if (busy)
			st.state = DeskState::Busy;
		else if (std::regex_search(low, m, std::regex("<(?:[a-z0-9]+:)?basic>\\s*([a-z]+)")))
			st.state = m[1].str() == "open" ? DeskState::Idle : m[1].str() == "closed" ? DeskState::Busy : DeskState::Unknown;
	}
	return st;
}

void Handle(const DeskStatus &n)
{
	DeskStatus old = g_status;
	if (n.state == old.state && n.remoteNumber == old.remoteNumber)
		return;
	if (old.state == DeskState::Busy && n.state == DeskState::Idle)
		SetPending("");   // Gespräch nach Wahl vom PC beendet
	g_status = n;
	Log(TF("Tischtelefon {0}: {1}{2}", { (g_settings.deskPhoneName.empty() ? g_settings.deskPhoneExtension : g_settings.deskPhoneName), U(DeskStateLabel(n.state)), (n.remoteNumber.empty() ? "" : " " + n.remoteNumber) }));
	g_sip.Changed();   // Anruf-Fenster zeigt den Zustand
}

} // namespace

bool DeskActive() { return g_settings.deskMode && !g_settings.deskPhoneHost.empty(); }

std::wstring DeskStateLabel(DeskState s)
{
	switch (s) {
	case DeskState::Idle: return T(L"Frei");
	case DeskState::Ringing: return T(L"Klingelt");
	case DeskState::Dialing: return T(L"Wählt / Ruft");
	case DeskState::Busy: return T(L"Im Gespräch");
	default: return T(L"Unbekannt");
	}
}

void DeskStartMonitoring()
{
	if (g_subId > 0 || !DeskActive() || g_settings.deskPhoneExtension.empty() || g_settings.cmeHost.empty() ||
	    g_sip.reg() != RegState::Ok)
		return;
	std::string uri = "sip:" + g_settings.deskPhoneExtension + "@" + g_settings.cmeHost;
	int id = telrisesip_subscribe(uri.c_str(), "presence", nullptr, 3600, "Accept: application/pidf+xml\r\n");
	if (id > 0) {
		g_subId = id;
		Log(TF("Tischtelefon: Statusabo (presence) auf {0}", { uri }));
	} else {
		Log(TF("Tischtelefon: Statusabo fehlgeschlagen ({0})", { U(ErrText(-id)) }));
	}
}

void DeskStopMonitoring()
{
	g_retryGen++;
	if (g_subId > 0)
		telrisesip_unsubscribe(g_subId);
	g_subId = 0;
	g_lastBody.clear();
	g_status = DeskStatus();
	SetPending("");
	g_sip.Changed();
}

void DeskOnNotify(int subId, const std::string &body)
{
	if (subId != g_subId || subId <= 0)
		return;
	if (body == g_lastBody && !body.empty())
		return;
	g_lastBody = body;
	if (body.empty()) {
		Log(T("Tischtelefon: NOTIFY ohne Inhalt"));
		return;
	}
	DeskStatus n = Parse(body);
	if (n.state == DeskState::Unknown) {
		std::string snip = body.substr(0, 300);
		std::replace(snip.begin(), snip.end(), '\n', ' ');
		Log(TF("Tischtelefon: NOTIFY nicht auswertbar: {0}", { snip }));
	}
	Handle(n);
}

void DeskOnSubClosed(int subId, const std::string &why)
{
	if (subId != g_subId)
		return;
	g_subId = 0;
	Log(TF("Tischtelefon: Statusabo beendet ({0}) – erneuere in 30 s", { why }));
	int gen = ++g_retryGen;
	RunInBackground([gen] {
		Sleep(30000);
		RunOnMain([gen] {
			if (gen == g_retryGen)
				DeskStartMonitoring();
		});
	});
}

const DeskStatus &DeskGetStatus() { return g_status; }
const std::string &DeskPendingDial() { return g_pending; }
const std::string &DeskLastResult() { return g_lastResult; }

void DeskDial(const std::string &number)
{
	SetPending(number);
	g_sip.Changed();
	Run(TF("Wählen {0}", { number }), "Dial:" + Sanitize(number), true);
}

void DeskAnswer() { Run(T("Annehmen"), Key(g_settings.keyAnswer)); }

void DeskHangup()
{
	SetPending("");
	Run(T("Auflegen"), Key(g_settings.keyHangup));
	g_sip.Changed();
}

void DeskDecline() { Run(T("Ablehnen"), Key(g_settings.keyDecline)); }
void DeskHold() { Run(T("Halten"), Key(g_settings.keyHold)); }

void DeskDigits(const std::string &digits)
{
	Run(TF("Ziffern {0}", { digits }), "SendDigits:" + Sanitize(digits) + ":" + std::to_string(g_settings.deskPhoneLine));
}
