// http.cpp – siehe http.h
#include "http.h"
#include "app.h"
#include "settings.h"
#include "kollegen_logik.h"
#include "chat_logik.h"
#include "sprache.h"
#include <winhttp.h>
#include <atomic>
#include <cctype>
#include <cstring>
#include <mutex>

std::string UrlEncode(const std::string &s)
{
	static const char *hex = "0123456789ABCDEF";
	std::string o;
	for (unsigned char c : s) {
		if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~')
			o += (char)c;
		else {
			o += '%';
			o += hex[c >> 4];
			o += hex[c & 15];
		}
	}
	return o;
}

namespace {

// Unterwegs ohne VPN ist die interne telrise-Adresse nicht erreichbar: dann über den Namen des SIP-Gateways
// (dort gibt der Proxy nur /client/v1/ frei). Der zuletzt erfolgreiche Weg wird zuerst versucht.
std::atomic<bool> g_viaGateway{ false };

std::string BaseURL(const Settings &st)
{
	std::string b = st.telriseURL;
	while (!b.empty() && (b.back() == '/' || b.back() == ' '))
		b.pop_back();
	while (!b.empty() && b.front() == ' ')
		b.erase(b.begin());
	if (!b.empty() && _strnicmp(b.c_str(), "http", 4) != 0)
		b = "https://" + b;
	return b;
}

struct Url {
	bool https = true;
	std::wstring host;
	INTERNET_PORT port = 443;
	std::wstring path;
};

bool Crack(const std::string &url, Url &u)
{
	std::wstring w = W(url);
	URL_COMPONENTS c{};
	c.dwStructSize = sizeof(c);
	wchar_t host[256], path[2048], extra[2048];
	c.lpszHostName = host; c.dwHostNameLength = 256;
	c.lpszUrlPath = path; c.dwUrlPathLength = 2048;
	c.lpszExtraInfo = extra; c.dwExtraInfoLength = 2048;
	if (!WinHttpCrackUrl(w.c_str(), 0, 0, &c))
		return false;
	u.https = c.nScheme == INTERNET_SCHEME_HTTPS;
	u.host.assign(host, c.dwHostNameLength);
	u.port = c.nPort;
	u.path.assign(path, c.dwUrlPathLength);
	u.path.append(extra, c.dwExtraInfoLength);
	return true;
}

bool IsFallbackError(DWORD e)
{
	switch (e) {
	case ERROR_WINHTTP_SECURE_FAILURE:
	case ERROR_WINHTTP_CANNOT_CONNECT:
	case ERROR_WINHTTP_NAME_NOT_RESOLVED:
	case ERROR_WINHTTP_TIMEOUT:
	case ERROR_WINHTTP_CONNECTION_ERROR:
	case ERROR_WINHTTP_SECURE_INVALID_CA:
	case ERROR_WINHTTP_SECURE_CERT_CN_INVALID:
	case ERROR_WINHTTP_SECURE_CERT_DATE_INVALID:
		return true;
	default:
		return false;
	}
}

std::string WinHttpErrText(DWORD e)
{
	switch (e) {
	case ERROR_WINHTTP_NAME_NOT_RESOLVED: return T("Name nicht gefunden");
	case ERROR_WINHTTP_CANNOT_CONNECT: return T("keine Verbindung");
	case ERROR_WINHTTP_TIMEOUT: return T("Zeitüberschreitung");
	case ERROR_WINHTTP_SECURE_FAILURE:
	case ERROR_WINHTTP_SECURE_INVALID_CA:
	case ERROR_WINHTTP_SECURE_CERT_CN_INVALID:
	case ERROR_WINHTTP_SECURE_CERT_DATE_INVALID: return T("TLS-Fehler (Zertifikat)");
	case ERROR_WINHTTP_CONNECTION_ERROR: return T("Verbindung abgebrochen");
	default: return TF("Fehler {0}", { std::to_string(e) });
	}
}

HINTERNET Session()
{
	static HINTERNET s = nullptr;
	static std::once_flag once;
	std::call_once(once, [] {
		std::wstring ua = W("Telrise Softphone/" TELRISE_BUILD_NUMBER " (Windows)");
		s = WinHttpOpen(ua.c_str(), WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_NO_PROXY_NAME,
		                WINHTTP_NO_PROXY_BYPASS, 0);
	});
	return s;
}

// Eine Anfrage; bei Verbindungsfehlern *winErr != 0
HttpResult Send(const Settings &st, const std::string &url, const wchar_t *method, const std::string &body,
                int timeoutMs, DWORD *winErr, size_t maxBody)
{
	HttpResult r;
	*winErr = 0;
	Url u;
	if (!Crack(url, u)) {
		r.error = T("telrise-Adresse ungültig");
		return r;
	}
	HINTERNET ses = Session();
	HINTERNET con = ses ? WinHttpConnect(ses, u.host.c_str(), u.port, 0) : nullptr;
	HINTERNET req = con ? WinHttpOpenRequest(con, method, u.path.c_str(), nullptr, WINHTTP_NO_REFERER,
	                                         WINHTTP_DEFAULT_ACCEPT_TYPES, u.https ? WINHTTP_FLAG_SECURE : 0)
	                    : nullptr;
	auto done = [&](DWORD e) {
		*winErr = e;
		r.error = "telrise: " + WinHttpErrText(e);
		if (req) WinHttpCloseHandle(req);
		if (con) WinHttpCloseHandle(con);
		return r;
	};
	if (!req)
		return done(GetLastError());
	WinHttpSetTimeouts(req, timeoutMs, timeoutMs, timeoutMs, timeoutMs);
	std::wstring hdr = W("Authorization: Bearer " + st.appToken + "\r\nAccept: application/json\r\n");
	// bindet das Gerät in telrise an diese App: das SIP-Kennwort bekommt sonst niemand
	if (GeheimnisGueltig(st.geraeteGeheimnis))
		hdr += W("X-Telrise-Geheim: " + st.geraeteGeheimnis + "\r\n");
	if (!body.empty())
		hdr += L"Content-Type: application/json\r\n";
	if (!WinHttpSendRequest(req, hdr.c_str(), (DWORD)-1L, (LPVOID)(body.empty() ? nullptr : body.data()),
	                        (DWORD)body.size(), (DWORD)body.size(), 0) ||
	    !WinHttpReceiveResponse(req, nullptr))
		return done(GetLastError());
	DWORD status = 0, sz = sizeof(status);
	WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX,
	                    &status, &sz, WINHTTP_NO_HEADER_INDEX);
	r.status = (int)status;
	for (;;) {
		DWORD avail = 0;
		if (!WinHttpQueryDataAvailable(req, &avail) || !avail)
			break;
		std::string chunk(avail, '\0');
		DWORD got = 0;
		if (!WinHttpReadData(req, chunk.data(), avail, &got) || !got)
			break;
		r.body.append(chunk.data(), got);
		if (r.body.size() > maxBody)
			break;
	}
	WinHttpCloseHandle(req);
	WinHttpCloseHandle(con);
	if (maxBody <= 4 * 1024 * 1024 || r.status != 200)   // Audiodateien nicht als JSON lesen
		Json::parse(r.body, r.json);
	if (r.status == 401)
		r.error = T("App-Schlüssel falsch (telrise → Softphone)");
	else if (r.status != 200) {
		std::string m = r.json["error"].s();
		r.error = m.empty() ? "telrise: HTTP " + std::to_string(r.status) : T(m);
	}
	return r;
}

// Adresse mit dem Gateway-Namen statt der telrise-Adresse (leer, wenn es keinen gibt)
std::string GatewayURL(const Settings &st, const std::string &url)
{
	std::string gw = st.gatewayHost;
	if (gw.empty())
		return "";
	Url u;
	if (!Crack(url, u) || _wcsicmp(u.host.c_str(), W(gw).c_str()) == 0)
		return "";
	return "https://" + gw + U(u.path);
}

HttpResult Request(const std::string &pathAndQuery, const wchar_t *method, const std::string &body, int timeoutMs,
                   size_t maxBody = 4 * 1024 * 1024)
{
	HttpResult r;
	Settings st = SettingsCopy();
	if (!st.hasTelrise()) {
		r.error = T("telrise-Adresse oder App-Schlüssel fehlt");
		return r;
	}
	// telrise prüft bei jeder Anfrage, dass die Nummer zu diesem Gerät gehört: Gerätename immer mitschicken
	std::string pq = pathAndQuery;
	if (!st.deviceLabel.empty() && pq.rfind("/client/v1/", 0) == 0 && pq.find("?device=") == std::string::npos &&
	    pq.find("&device=") == std::string::npos)
		pq += (pq.find('?') == std::string::npos ? "?" : "&") + std::string("device=") + UrlEncode(st.deviceLabel);
	std::string url = BaseURL(st) + pq;
	std::string alt = GatewayURL(st, url);
	std::string first = url, second = alt;
	if (!alt.empty() && g_viaGateway)
		std::swap(first, second);
	DWORD e = 0;
	r = Send(st, first, method, body, timeoutMs, &e, maxBody);
	if (e && !second.empty() && IsFallbackError(e)) {
		DWORD e2 = 0;
		HttpResult r2 = Send(st, second, method, body, timeoutMs, &e2, maxBody);
		if (!e2) {
			g_viaGateway = (second == alt);
			return r2;
		}
	}
	return r;
}

} // namespace

namespace ClientAPI {

HttpResult Get(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query, int timeoutMs)
{
	std::string q;
	for (auto &kv : query)
		q += (q.empty() ? "?" : "&") + UrlEncode(kv.first) + "=" + UrlEncode(kv.second);
	return Request(path + q, L"GET", "", timeoutMs);
}

HttpResult Post(const std::string &path, const std::string &jsonBody, int timeoutMs)
{
	return Request(path, L"POST", jsonBody, timeoutMs);
}

static std::string Query(const std::vector<std::pair<std::string, std::string>> &query)
{
	std::string q;
	for (auto &kv : query)
		q += (q.empty() ? "?" : "&") + UrlEncode(kv.first) + "=" + UrlEncode(kv.second);
	return q;
}

HttpResult Delete(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query)
{
	return Request(path + Query(query), L"DELETE", "", 6000);
}

HttpResult Download(const std::string &path, const std::vector<std::pair<std::string, std::string>> &query)
{
	return Request(path + Query(query), L"GET", "", 60000, 64 * 1024 * 1024);
}

// --- Aufnahmen und Voicemail (phoneapp.py) ---

static std::string Ext() { return SettingsCopy().extensionNumber; }

HttpResult Calls(const std::string &ext) { return Get("/client/v1/calls", { { "ext", ext } }); }

HttpResult SetRecording(const std::string &id, const std::string &ext, bool on)
{
	return Post("/client/v1/calls/" + UrlEncode(id), JsonObject({ { "ext", ext } }, { { "on", on } }));
}

HttpResult Voicemail() { return Get("/client/v1/voicemail", { { "ext", Ext() } }); }

static std::string VmPath(const std::string &box, const std::string &folder, const std::string &file)
{
	return "/client/v1/voicemail/" + UrlEncode(box) + "/" + UrlEncode(folder) + "/" + UrlEncode(file);
}

HttpResult VoicemailAudio(const std::string &box, const std::string &folder, const std::string &file)
{
	return Download(VmPath(box, folder, file) + "/audio", { { "ext", Ext() } });
}

HttpResult VoicemailVideo(const std::string &box, const std::string &folder, const std::string &file)
{
	return Download(VmPath(box, folder, file) + "/video", { { "ext", Ext() } });
}

HttpResult SetVoicemailHeard(const std::string &box, const std::string &folder, const std::string &file, bool heard)
{
	return Post(VmPath(box, folder, file), JsonObject({ { "ext", Ext() } }, { { "heard", heard } }));
}

HttpResult DeleteVoicemail(const std::string &box, const std::string &folder, const std::string &file)
{
	return Delete(VmPath(box, folder, file), { { "ext", Ext() } });
}

HttpResult Recordings() { return Get("/client/v1/recordings", { { "ext", Ext() } }); }

HttpResult RecordingAudio(const std::string &id)
{
	return Download("/client/v1/recordings/" + UrlEncode(id) + "/audio", { { "ext", Ext() } });
}

HttpResult Klingelton()
{
	return Download("/client/v1/klingelton", { { "ext", Ext() } });
}

HttpResult DeleteRecording(const std::string &id)
{
	return Delete("/client/v1/recordings/" + UrlEncode(id), { { "ext", Ext() } });
}

HttpResult Put(const std::string &path, const std::string &jsonBody, int timeoutMs)
{
	return Request(path, L"PUT", jsonBody, timeoutMs);
}

static std::vector<std::pair<std::string, std::string>> InfoQuery(const Settings &st)
{
	std::vector<std::pair<std::string, std::string>> q = { { "ext", st.extensionNumber } };
	if (!st.deviceLabel.empty())
		q.push_back({ "device", st.deviceLabel });
	if (!st.deviceLabel.empty())
		q.push_back({ "follow", "1" });   // Nummer in telrise geändert: übernehmen
	q.push_back({ "tls", "1" });   // TLS zum Gateway (Kamailio), auch von unterwegs ohne VPN
	return q;
}

HttpResult Info() { return Get("/client/v1/info", InfoQuery(SettingsCopy())); }

bool Antwortet(const std::string &adresse)
{
	if (_strnicmp(adresse.c_str(), "https://", 8) != 0)
		return false;
	Settings st = SettingsCopy();
	st.telriseURL = adresse;
	DWORD e = 0;
	HttpResult r = Send(st, BaseURL(st) + "/client/v1/info" + Query(InfoQuery(st)), L"GET", "", 6000, &e, 4 * 1024 * 1024);
	return !e && r.ok() && r.json["ok"].truthy();
}

HttpResult Events(long long since, int wait, bool withPraesenz, long long praesenzStand)
{
	std::vector<std::pair<std::string, std::string>> q = { { "ext", SettingsCopy().extensionNumber },
	                                                       { "since", std::to_string(since) },
	                                                       { "wait", std::to_string(wait) } };
	if (withPraesenz)
		q.push_back({ "praesenz", std::to_string(praesenzStand) });
	return Get("/client/v1/events", q, (wait + 15) * 1000);
}

HttpResult Praesenz()
{
	return Get("/client/v1/praesenz", { { "ext", SettingsCopy().extensionNumber } });
}

HttpResult SetUnsichtbar(bool an)
{
	return Put("/client/v1/praesenz/unsichtbar", kollegen::UnsichtbarJson(SettingsCopy().extensionNumber, an));
}

HttpResult SetAuswahl(const std::string &jsonBody)
{
	return Put("/client/v1/praesenz/auswahl", jsonBody);
}

HttpResult SetKontaktgruppe(const std::string &jsonBody) { return Put("/client/v1/praesenz/gruppe", jsonBody); }

HttpResult Umleitung() { return Get("/client/v1/umleitung", { { "ext", SettingsCopy().extensionNumber } }); }

HttpResult SetUmleitung(const std::string &feld, const std::string &wert)
{
	Settings s = SettingsCopy();
	return Put("/client/v1/umleitung", "{\"ext\":" + JsonEscape(s.extensionNumber) + ",\"device\":" + JsonEscape(s.deviceLabel) +
	                                       ",\"sprache\":" + JsonEscape(SpracheAktuell()) + "," + JsonEscape(feld) + ":" +
	                                       (feld == "sekunden" ? wert : JsonEscape(wert)) + "}");
}

HttpResult Chat(long long seit)
{
	return Get("/client/v1/chat", { { "ext", SettingsCopy().extensionNumber }, { "seit", std::to_string(seit) },
	                                 { "adressen", "1" }, { "gruppen", "1" } });
}

HttpResult ChatSenden(const std::string &an, const std::string &text)
{
	Settings st = SettingsCopy();
	return Post("/client/v1/chat", chat::SendenJson(st.extensionNumber, an, text, st.deviceLabel));
}

HttpResult ChatGelesen(const std::string &mit, long long bis)
{
	return Post("/client/v1/chat/gelesen", chat::GelesenJson(SettingsCopy().extensionNumber, mit, bis));
}

HttpResult ChatLoeschen(const std::string &mit, const std::string &aktion, long long bis)
{
	return Post("/client/v1/chat/loeschen", chat::LoeschenJson(SettingsCopy().extensionNumber, mit, aktion, bis));
}

HttpResult ChatGruppe(const std::string &id, const std::string &name, const std::vector<std::string> &mitglieder)
{
	return Post("/client/v1/chat/gruppe", chat::GruppeJson(SettingsCopy().extensionNumber, id, name, mitglieder));
}

HttpResult ChatGruppeVerlassen(const std::string &id)
{
	return Post("/client/v1/chat/gruppe", chat::VerlassenJson(SettingsCopy().extensionNumber, id));
}

HttpResult ChatZiele()
{
	return Get("/client/v1/chat/ziele", { { "ext", SettingsCopy().extensionNumber } });
}

HttpResult ReportHeld(bool held, const std::string &callId, const std::string &localTag, const std::string &remoteTag,
                      const std::string &remoteURI, const std::string &remoteName)
{
	return Post("/client/v1/held",
	            JsonObject({ { "device", SettingsCopy().deviceLabel }, { "held", held ? "1" : "0" }, { "callId", callId },
	                         { "localTag", localTag }, { "remoteTag", remoteTag }, { "remoteURI", remoteURI },
	                         { "remoteName", remoteName } }));
}

} // namespace ClientAPI
