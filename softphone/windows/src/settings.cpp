// settings.cpp – siehe settings.h
#include "settings.h"
#include "app.h"
#include "json.h"
#include "sprache.h"
#include <wincrypt.h>
#include <bcrypt.h>
#include <rpc.h>
#include <cctype>

Settings g_settings;
std::mutex g_settingsLock;

Settings SettingsCopy()
{
	std::lock_guard<std::mutex> l(g_settingsLock);
	return g_settings;
}

static const wchar_t *kKey = L"Software\\Telrise Softphone";

static std::string RegStr(HKEY k, const char *name, const std::string &def = "")
{
	std::wstring n = W(name);
	DWORD type = 0, size = 0;
	if (RegQueryValueExW(k, n.c_str(), nullptr, &type, nullptr, &size) != ERROR_SUCCESS || type != REG_SZ)
		return def;
	std::wstring v(size / sizeof(wchar_t), L'\0');
	if (RegQueryValueExW(k, n.c_str(), nullptr, &type, (BYTE *)v.data(), &size) != ERROR_SUCCESS)
		return def;
	while (!v.empty() && v.back() == L'\0')
		v.pop_back();
	return U(v);
}

static long long RegNum(HKEY k, const char *name, long long def)
{
	std::string s = RegStr(k, name, "");
	return s.empty() ? def : _atoi64(s.c_str());
}

static void RegSet(HKEY k, const char *name, const std::string &v)
{
	std::wstring w = W(v);
	RegSetValueExW(k, W(name).c_str(), 0, REG_SZ, (const BYTE *)w.c_str(), (DWORD)((w.size() + 1) * sizeof(wchar_t)));
}

// Geheimnisse: DPAPI (nur dieser Windows-Benutzer kann sie lesen)
static std::string RegSecret(HKEY k, const char *name)
{
	std::wstring n = W(name);
	DWORD type = 0, size = 0;
	if (RegQueryValueExW(k, n.c_str(), nullptr, &type, nullptr, &size) != ERROR_SUCCESS || type != REG_BINARY || !size)
		return "";
	std::vector<BYTE> buf(size);
	if (RegQueryValueExW(k, n.c_str(), nullptr, &type, buf.data(), &size) != ERROR_SUCCESS)
		return "";
	DATA_BLOB in{ size, buf.data() }, out{};
	if (!CryptUnprotectData(&in, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &out))
		return "";
	std::string s((const char *)out.pbData, out.cbData);
	SecureZeroMemory(out.pbData, out.cbData);
	LocalFree(out.pbData);
	return s;
}

static void RegSetSecret(HKEY k, const char *name, const std::string &v)
{
	if (v.empty()) {
		RegDeleteValueW(k, W(name).c_str());
		return;
	}
	DATA_BLOB in{ (DWORD)v.size(), (BYTE *)v.data() }, out{};
	if (!CryptProtectData(&in, L"Telrise Softphone", nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &out))
		return;
	RegSetValueExW(k, W(name).c_str(), 0, REG_BINARY, out.pbData, out.cbData);
	LocalFree(out.pbData);
}

static std::string NewUuid()
{
	UUID u;
	RPC_CSTR s = nullptr;
	if (UuidCreate(&u) != RPC_S_OK || UuidToStringA(&u, &s) != RPC_S_OK)
		return "";
	std::string r = (const char *)s;
	RpcStringFreeA(&s);
	return r;
}

bool GeheimnisGueltig(const std::string &g)
{
	if (g.size() < 32 || g.size() > 80)
		return false;
	for (unsigned char c : g)
		if (!isalnum(c) && c != '_' && c != '-')
			return false;
	return true;
}

// 32 zufällige Bytes als base64url ohne Füllzeichen (43 Zeichen); leer, wenn Windows keine Zufallszahlen liefert
static std::string NeuesGeheimnis()
{
	unsigned char b[32];
	if (BCryptGenRandom(nullptr, b, sizeof(b), BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0)
		return "";
	static const char *z = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
	std::string o;
	for (size_t i = 0; i < sizeof(b); i += 3) {
		unsigned v = (unsigned)b[i] << 16;
		if (i + 1 < sizeof(b)) v |= (unsigned)b[i + 1] << 8;
		if (i + 2 < sizeof(b)) v |= b[i + 2];
		o += z[(v >> 18) & 63];
		o += z[(v >> 12) & 63];
		if (i + 1 < sizeof(b)) o += z[(v >> 6) & 63];
		if (i + 2 < sizeof(b)) o += z[v & 63];
	}
	SecureZeroMemory(b, sizeof(b));
	return o;
}

std::string Settings::spracheGewaehlt() const
{
	for (const Sprache &x : Sprachen())
		if (x.kuerzel == sprache)
			return sprache;
	return PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_GERMAN ? "de" : "en";
}

void Settings::load()
{
	HKEY k;
	if (RegCreateKeyExW(HKEY_CURRENT_USER, kKey, 0, nullptr, 0, KEY_READ | KEY_WRITE, nullptr, &k, nullptr) != ERROR_SUCCESS)
		return;
	sprache = RegStr(k, "sprache");
	telriseURL = RegStr(k, "cmeWebURL");
	appToken = RegSecret(k, "appToken");
	extensionNumber = RegStr(k, "extensionNumber");
	deviceLabel = RegStr(k, "deviceLabel");
	displayName = RegStr(k, "displayName");
	audioInputId = RegStr(k, "audioInputId");
	audioOutputId = RegStr(k, "audioOutputId");
	codecG722 = RegNum(k, "codecG722", 1) != 0;
	codecPCMA = RegNum(k, "codecPCMA", 1) != 0;
	codecPCMU = RegNum(k, "codecPCMU", 1) != 0;
	codecOpus = RegNum(k, "codecOpus", 1) != 0;
	autostart = RegNum(k, "autostart", 1) != 0;
	videoEnabled = RegNum(k, "videoEnabled", 1) != 0;
	chatTon = RegNum(k, "chatTon", 1) != 0;
	videoIdleOffer = RegNum(k, "videoIdleOffer", 1) != 0;
	videoDeviceId = RegStr(k, "videoDeviceId");
	cmeHost = RegStr(k, "cmeHost");
	cmeIP = RegStr(k, "cmeIP");
	gatewayHost = RegStr(k, "gatewayHost");
	gatewayPort = (int)RegNum(k, "gatewayPort", 5062);
	transport = RegStr(k, "transport", "tcp");
	authUser = RegStr(k, "authUser");
	password = RegSecret(k, "password");
	voicemailNumber = RegStr(k, "voicemailNumber");
	publicDomain = RegStr(k, "publicDomain");
	sipInstance = RegStr(k, "sipInstance");
	geraeteGeheimnis = RegSecret(k, "geraeteGeheimnis");
	eventsSince = RegNum(k, "eventsSince", 0);
	localRecording = RegNum(k, "localRecording", 1) != 0;
	contactsFile = RegStr(k, "contactsFile");
	deskMode = RegNum(k, "deskMode", 0) != 0;
	deskPhoneHost = RegStr(k, "deskPhoneHost");
	deskPhoneExtension = RegStr(k, "deskPhoneExtension");
	deskPhoneUser = RegStr(k, "deskPhoneUser", "telrise");
	deskPhonePassword = RegSecret(k, "deskPhonePassword");
	deskPhoneLine = (int)RegNum(k, "deskPhoneLine", 1);
	deskPhoneName = RegStr(k, "deskPhoneName");
	deskPhones.clear();
	{	// je Zeile: Name \t Modell \t Adresse \t Leitung
		std::string liste = RegStr(k, "deskPhones"), zeile;
		size_t pos = 0;
		while (pos < liste.size()) {
			size_t nl = liste.find('\n', pos);
			zeile = liste.substr(pos, nl == std::string::npos ? std::string::npos : nl - pos);
			pos = nl == std::string::npos ? liste.size() : nl + 1;
			std::vector<std::string> f;
			size_t a = 0;
			for (;;) {
				size_t t = zeile.find('\t', a);
				f.push_back(zeile.substr(a, t == std::string::npos ? std::string::npos : t - a));
				if (t == std::string::npos) break;
				a = t + 1;
			}
			if (f.size() < 4 || f[0].empty()) continue;
			DeskPhone d{ f[0], f[1], f[2], atoi(f[3].c_str()) };
			deskPhones.push_back(d);
		}
	}
	keyAnswer = RegStr(k, "keyAnswer", "Key:Speaker");
	keyHangup = RegStr(k, "keyHangup", "Key:Speaker");
	keyHold = RegStr(k, "keyHold", "Key:Hold");
	keyDecline = RegStr(k, "keyDecline", "Key:Soft3");
	RegCloseKey(k);
	bool neu = false;
	if (sipInstance.empty()) {
		sipInstance = NewUuid();
		neu = true;
	}
	if (!GeheimnisGueltig(geraeteGeheimnis)) {
		geraeteGeheimnis = NeuesGeheimnis();
		neu = neu || !geraeteGeheimnis.empty();
	}
	if (neu)
		save();
}

void Settings::save() const
{
	HKEY k;
	if (RegCreateKeyExW(HKEY_CURRENT_USER, kKey, 0, nullptr, 0, KEY_WRITE, nullptr, &k, nullptr) != ERROR_SUCCESS)
		return;
	RegSet(k, "sprache", sprache);
	RegSet(k, "cmeWebURL", telriseURL);
	RegSetSecret(k, "appToken", appToken);
	RegSet(k, "extensionNumber", extensionNumber);
	RegSet(k, "deviceLabel", deviceLabel);
	RegSet(k, "displayName", displayName);
	RegSet(k, "audioInputId", audioInputId);
	RegSet(k, "audioOutputId", audioOutputId);
	RegSet(k, "codecG722", codecG722 ? "1" : "0");
	RegSet(k, "codecPCMA", codecPCMA ? "1" : "0");
	RegSet(k, "codecPCMU", codecPCMU ? "1" : "0");
	RegSet(k, "codecOpus", codecOpus ? "1" : "0");
	RegSet(k, "autostart", autostart ? "1" : "0");
	RegSet(k, "videoEnabled", videoEnabled ? "1" : "0");
	RegSet(k, "chatTon", chatTon ? "1" : "0");
	RegSet(k, "videoIdleOffer", videoIdleOffer ? "1" : "0");
	RegSet(k, "videoDeviceId", videoDeviceId);
	RegSet(k, "cmeHost", cmeHost);
	RegSet(k, "cmeIP", cmeIP);
	RegSet(k, "gatewayHost", gatewayHost);
	RegSet(k, "gatewayPort", std::to_string(gatewayPort));
	RegSet(k, "transport", transport);
	RegSet(k, "authUser", authUser);
	RegSetSecret(k, "password", password);
	RegSet(k, "voicemailNumber", voicemailNumber);
	RegSet(k, "publicDomain", publicDomain);
	RegSet(k, "sipInstance", sipInstance);
	if (!geraeteGeheimnis.empty())   // nie löschen: ohne das gebundene Geheimnis gibt telrise kein Kennwort mehr heraus
		RegSetSecret(k, "geraeteGeheimnis", geraeteGeheimnis);
	RegSet(k, "eventsSince", std::to_string(eventsSince));
	RegSet(k, "localRecording", localRecording ? "1" : "0");
	RegSet(k, "contactsFile", contactsFile);
	RegSet(k, "deskMode", deskMode ? "1" : "0");
	RegSet(k, "deskPhoneHost", deskPhoneHost);
	RegSet(k, "deskPhoneExtension", deskPhoneExtension);
	RegSet(k, "deskPhoneUser", deskPhoneUser);
	RegSetSecret(k, "deskPhonePassword", deskPhonePassword);
	RegSet(k, "deskPhoneLine", std::to_string(deskPhoneLine));
	RegSet(k, "deskPhoneName", deskPhoneName);
	{
		std::string liste;
		for (const DeskPhone &d : deskPhones)
			liste += d.name + "\t" + d.modell + "\t" + d.adresse + "\t" + std::to_string(d.leitung) + "\n";
		RegSet(k, "deskPhones", liste);
	}
	RegSet(k, "keyAnswer", keyAnswer);
	RegSet(k, "keyHangup", keyHangup);
	RegSet(k, "keyHold", keyHold);
	RegSet(k, "keyDecline", keyDecline);
	RegCloseKey(k);
}

std::string Settings::mobilePoolName() const
{
	std::string d;
	for (char c : extensionNumber)
		if (isdigit((unsigned char)c))
			d += c;
	return "MOB" + d;
}

std::string Settings::accountFingerprint() const
{
	return extensionNumber + "|" + displayName + "|" + cmeHost + "|" + password + "|" + authUser + "|" + gatewayHost +
	       "|" + std::to_string(gatewayPort) + "|" + transport + "|" + codecList() + "|" + deviceLabel;
}

std::string Settings::codecList() const
{
	std::string r;
	auto add = [&](bool on, const char *n) { if (on) { if (!r.empty()) r += ","; r += n; } };
	add(codecG722, "G722/16000/1");
	add(codecPCMA, "PCMA/8000/1");
	add(codecPCMU, "PCMU/8000/1");
	add(codecOpus, "opus/48000/1");   // baresip führt Opus (Mono) so; im SDP steht opus/48000/2
	return r;
}

bool Settings::apply(const Json &info)
{
	std::lock_guard<std::mutex> l(g_settingsLock);
	std::string before = accountFingerprint();
	if (!info["cme_host"].s().empty())
		cmeHost = info["cme_host"].s();
	if (!info["cme_ip"].s().empty())
		cmeIP = info["cme_ip"].s();
	const Json &gw = info["gateway"];
	if (!gw["host"].s().empty()) {
		gatewayHost = gw["host"].s();
		gatewayPort = (int)gw["port"].i(5062);
		transport = gw["transport"].s("tcp");
		if (gw.has("domain"))
			publicDomain = gw["domain"].s();
	}
	voicemailNumber = info["voicemail"].s();
	recordingAvailable = info["recording"]["available"].truthy();
	recordingAllowed = !info["recording"].has("erlaubt") || info["recording"]["erlaubt"].truthy();
	if (!info["number"].s().empty())
		extensionNumber = info["number"].s();   // Nummer in telrise geändert
	// Über das Gateway (Kamailio): Zugang des Mobilgeräts (Pool MOB<Nummer>, eigener Anmeldename je Gerät)
	const Json &mob = info["mobile_auth"];
	const Json &a = !mob["password"].s().empty() ? mob : info["auth"];
	if (!a["password"].s().empty()) {
		password = a["password"].s();
		authUser = a["username"].s();
	}
	// Zugang und Telefone für die Tischtelefon-Steuerung (Telrise beantwortet die Authentication URL der Telefone)
	const Json &desk = info["deskphone"];
	if (!desk["password"].s().empty()) {
		deskPhoneUser = desk["user"].s("telrise");
		deskPhonePassword = desk["password"].s();
	}
	if (desk.has("telefone")) {   // älterer Server ohne Liste: alte Einstellung bleibt
		deskPhones.clear();
		for (const Json &t : desk["telefone"].arr) {
			DeskPhone d{ t["name"].s(), t["modell"].s(), t["adresse"].s(), (int)t["leitung"].i(1) };
			if (!d.name.empty())
				deskPhones.push_back(d);
		}
		selectDeskPhone(deskPhoneName);
	}
	save();
	return before != accountFingerprint();
}

void Settings::selectDeskPhone(const std::string &name)
{
	const DeskPhone *t = nullptr;
	for (const DeskPhone &d : deskPhones)
		if (d.name == name) t = &d;
	if (!t && !deskPhones.empty())
		t = &deskPhones.front();   // gewähltes Telefon gibt es nicht mehr: erstes nehmen
	if (!t)
		return;
	deskPhoneName = t->name;
	if (!t->adresse.empty())
		deskPhoneHost = t->adresse;
	deskPhoneLine = t->leitung < 1 ? 1 : t->leitung;
	if (!extensionNumber.empty())
		deskPhoneExtension = extensionNumber;
}

// --- Autostart, URL-Handler ---

void ApplyAutostart(bool on)
{
	HKEY k;
	if (RegOpenKeyExW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\CurrentVersion\\Run", 0, KEY_WRITE, &k) != ERROR_SUCCESS)
		return;
	if (on) {
		wchar_t exe[MAX_PATH];
		GetModuleFileNameW(nullptr, exe, MAX_PATH);
		std::wstring cmd = L"\"" + std::wstring(exe) + L"\" --autostart";
		RegSetValueExW(k, L"Telrise Softphone", 0, REG_SZ, (const BYTE *)cmd.c_str(), (DWORD)((cmd.size() + 1) * sizeof(wchar_t)));
	} else {
		RegDeleteValueW(k, L"Telrise Softphone");
	}
	RegCloseKey(k);
}

static void SetRegValue(HKEY root, const std::wstring &path, const wchar_t *name, const std::wstring &value)
{
	HKEY k;
	if (RegCreateKeyExW(root, path.c_str(), 0, nullptr, 0, KEY_WRITE, nullptr, &k, nullptr) != ERROR_SUCCESS)
		return;
	RegSetValueExW(k, name, 0, REG_SZ, (const BYTE *)value.c_str(), (DWORD)((value.size() + 1) * sizeof(wchar_t)));
	RegCloseKey(k);
}

// tel:, sip:, callto: – Windows zeigt Telrise Softphone dann unter Einstellungen → Apps → Standard-Apps zur Auswahl an
void RegisterUrlHandlers()
{
	wchar_t exe[MAX_PATH];
	GetModuleFileNameW(nullptr, exe, MAX_PATH);
	std::wstring cmd = L"\"" + std::wstring(exe) + L"\" \"%1\"";
	std::wstring prog = L"Software\\Classes\\Telrise.URL";
	SetRegValue(HKEY_CURRENT_USER, prog, nullptr, L"Telrise Softphone");
	SetRegValue(HKEY_CURRENT_USER, prog, L"URL Protocol", L"");
	SetRegValue(HKEY_CURRENT_USER, prog + L"\\DefaultIcon", nullptr, std::wstring(exe) + L",0");
	SetRegValue(HKEY_CURRENT_USER, prog + L"\\shell\\open\\command", nullptr, cmd);
	std::wstring cap = L"Software\\Telrise Softphone\\Capabilities";
	SetRegValue(HKEY_CURRENT_USER, cap, L"ApplicationName", L"Telrise Softphone");
	SetRegValue(HKEY_CURRENT_USER, cap, L"ApplicationDescription", T(L"Softphone für die Telefonanlage Telrise"));
	for (const wchar_t *p : { L"tel", L"sip", L"callto" })
		SetRegValue(HKEY_CURRENT_USER, cap + L"\\URLAssociations", p, L"Telrise.URL");
	SetRegValue(HKEY_CURRENT_USER, L"Software\\RegisteredApplications", L"Telrise Softphone", cap);
	// telrise://setup?… – Einrichtungs-Link aus telrise (Mail mit QR-Code); eigenes Schema, immer diese App
	std::wstring own = L"Software\\Classes\\telrise";
	SetRegValue(HKEY_CURRENT_USER, own, nullptr, L"URL:Telrise Softphone");
	SetRegValue(HKEY_CURRENT_USER, own, L"URL Protocol", L"");
	SetRegValue(HKEY_CURRENT_USER, own + L"\\DefaultIcon", nullptr, std::wstring(exe) + L",0");
	SetRegValue(HKEY_CURRENT_USER, own + L"\\shell\\open\\command", nullptr, cmd);
}
