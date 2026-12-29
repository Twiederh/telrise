// app.cpp – Hilfsfunktionen, Protokoll, Infobereich-Symbol und Hauptfenster (unsichtbar)
#include <winsock2.h>
#include <ws2ipdef.h>
#include <iphlpapi.h>
#include <netioapi.h>
#include "app.h"
#include "features.h"
#include "settings.h"
#include "sip.h"
#include "kollegen.h"
#include "chat.h"
#include "sprache.h"
#include <shellapi.h>
#include <shlobj.h>
#include <commctrl.h>
#include <cstdio>
#include <deque>
#include <map>
#include <mutex>
#include <thread>

App g_app;

std::wstring W(const std::string &s)
{
	if (s.empty())
		return L"";
	int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
	std::wstring w(n, L'\0');
	MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), w.data(), n);
	return w;
}

std::string U(const std::wstring &w)
{
	if (w.empty())
		return "";
	int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
	std::string s(n, '\0');
	WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), s.data(), n, nullptr, nullptr);
	return s;
}

void RunOnMain(std::function<void()> fn)
{
	auto *p = new std::function<void()>(std::move(fn));
	if (!g_app.hwnd || !PostMessageW(g_app.hwnd, WM_APP_TASK, 0, (LPARAM)p))
		delete p;
}

void RunInBackground(std::function<void()> fn)
{
	std::thread(std::move(fn)).detach();
}

std::string NowText()
{
	SYSTEMTIME t;
	GetLocalTime(&t);
	char b[32];
	snprintf(b, sizeof(b), "%04d-%02d-%02d %02d:%02d:%02d", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
	return b;
}

// tel:+49 (3027) 123-45 → +4930271234; sip:/Adressen (name@domain) bleiben unverändert
std::string NormalizeNumber(const std::string &in)
{
	std::string s = in;
	while (!s.empty() && isspace((unsigned char)s.front())) s.erase(s.begin());
	while (!s.empty() && isspace((unsigned char)s.back())) s.pop_back();
	for (const char *p : { "tel:", "callto:", "callto://" }) {
		if (_strnicmp(s.c_str(), p, strlen(p)) == 0)
			s = s.substr(strlen(p));
	}
	// %20 usw. aus URLs
	std::string d;
	for (size_t i = 0; i < s.size(); i++) {
		if (s[i] == '%' && i + 2 < s.size() && isxdigit((unsigned char)s[i + 1]) && isxdigit((unsigned char)s[i + 2])) {
			d += (char)strtol(s.substr(i + 1, 2).c_str(), nullptr, 16);
			i += 2;
		} else {
			d += s[i];
		}
	}
	s = d;
	if (_strnicmp(s.c_str(), "sip:", 4) == 0 || _strnicmp(s.c_str(), "sips:", 5) == 0 || s.find('@') != std::string::npos) {
		size_t q = s.find('?');
		return q == std::string::npos ? s : s.substr(0, q);
	}
	size_t semi = s.find(';');   // tel:...;phone-context=...
	if (semi != std::string::npos)
		s = s.substr(0, semi);
	std::string r;
	for (char c : s)
		if (isdigit((unsigned char)c) || c == '*' || c == '#' || (c == '+' && r.empty()))
			r += c;
	return r;
}

void SetDialogFont(HWND parent)
{
	EnumChildWindows(parent, [](HWND h, LPARAM f) -> BOOL {
		SendMessageW(h, WM_SETFONT, (WPARAM)f, TRUE);
		return TRUE;
	}, (LPARAM)g_app.font);
}

// --- Protokoll ---

static std::mutex g_logMx;
static FILE *g_logFile = nullptr;
std::deque<std::string> g_logLines;   // für das Protokollfenster (ui_log.cpp)
unsigned long g_logSeq = 0;

void Log(const std::string &line)
{
	std::lock_guard<std::mutex> l(g_logMx);
	std::string stamp = NowText();
	if (!g_logFile) {
		std::wstring dir = g_app.dataDir;
		if (!dir.empty()) {
			std::wstring path = dir + L"\\telrise.log";
			WIN32_FILE_ATTRIBUTE_DATA fa;
			if (GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &fa) && fa.nFileSizeLow > 5 * 1024 * 1024) {
				std::wstring old = dir + L"\\telrise.1.log";
				MoveFileExW(path.c_str(), old.c_str(), MOVEFILE_REPLACE_EXISTING);
			}
			g_logFile = _wfopen(path.c_str(), L"ab");
		}
	}
	if (g_logFile) {
		fprintf(g_logFile, "%s %s\r\n", stamp.c_str(), line.c_str());
		fflush(g_logFile);
	}
	g_logLines.push_back(stamp.substr(11) + " " + line);
	while (g_logLines.size() > 3000)
		g_logLines.pop_front();
	g_logSeq++;
}

// Zugriff für ui_log.cpp
std::vector<std::string> LogSnapshot(unsigned long *seq)
{
	std::lock_guard<std::mutex> l(g_logMx);
	if (seq)
		*seq = g_logSeq;
	return std::vector<std::string>(g_logLines.begin(), g_logLines.end());
}

// --- Infobereich ---

static NOTIFYICONDATAW g_nid{};
static const UINT kTrayId = 1;

static void TrayAdd()
{
	g_nid.cbSize = sizeof(g_nid);
	g_nid.hWnd = g_app.hwnd;
	g_nid.uID = kTrayId;
	g_nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP | NIF_SHOWTIP;
	g_nid.uCallbackMessage = WM_APP_TRAY;
	g_nid.hIcon = g_app.iconSmall;
	wcscpy_s(g_nid.szTip, L"Telrise Softphone");
	Shell_NotifyIconW(NIM_ADD, &g_nid);
	g_nid.uVersion = NOTIFYICON_VERSION_4;
	Shell_NotifyIconW(NIM_SETVERSION, &g_nid);
}

void TrayUpdate()
{
	std::wstring tip = L"Telrise Softphone – " + W(g_sip.StatusText());
	if (!g_sip.calls().empty())
		tip += L"\n" + (g_sip.calls().size() == 1 ? std::wstring(T(L"1 Gespräch"))
		                                         : TF(L"{0} Gespräche", { std::to_wstring(g_sip.calls().size()) }));
	wcsncpy_s(g_nid.szTip, tip.c_str(), _TRUNCATE);
	g_nid.uFlags = NIF_TIP | NIF_SHOWTIP;
	Shell_NotifyIconW(NIM_MODIFY, &g_nid);
}

static std::function<void()> g_balloonKlick;   // Klick auf die zuletzt gezeigte Meldung

void TrayBalloon(const std::wstring &title, const std::wstring &text, bool leise, std::function<void()> klick)
{
	g_balloonKlick = std::move(klick);
	NOTIFYICONDATAW n = g_nid;
	n.uFlags = NIF_INFO;
	n.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON | (leise ? NIIF_NOSOUND : 0);
	n.hBalloonIcon = g_app.icon;
	wcsncpy_s(n.szInfoTitle, title.c_str(), _TRUNCATE);
	wcsncpy_s(n.szInfo, text.c_str(), _TRUNCATE);
	Shell_NotifyIconW(NIM_MODIFY, &n);
}

enum {
	ID_STATUS = 100, ID_DIALPAD, ID_HISTORY, ID_MEDIA, ID_SETTINGS, ID_LOG, ID_REREGISTER, ID_AUTOSTART, ID_QUIT,
	ID_KOLLEGEN, ID_CHAT,
	ID_HELD_BASE = 200,
};

static void TrayMenu()
{
	static bool open = false;   // nicht verschachtelt öffnen (Nachrichten laufen während des Menüs weiter)
	if (open)
		return;
	struct Guard { Guard() { open = true; } ~Guard() { open = false; } } guard;
	HMENU m = CreatePopupMenu();
	AppendMenuW(m, MF_STRING | MF_GRAYED, ID_STATUS, W(g_sip.StatusText()).c_str());
	AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
	AppendMenuW(m, MF_STRING, ID_DIALPAD, T(L"Wähltastatur\tStrg+D"));
	AppendMenuW(m, MF_STRING, ID_HISTORY, T(L"Anrufliste"));
	int vmNew = MediaNewVoicemails();
	// „Nachrichten“ ist der Chat (wie am Mac); Voicemail und Aufnahmen heißen deshalb nach ihrem Inhalt
	AppendMenuW(m, MF_STRING, ID_MEDIA, vmNew ? TF(L"Voicemail ({0} neu) und Aufnahmen", { std::to_wstring(vmNew) }).c_str() : T(L"Voicemail und Aufnahmen"));
	AppendMenuW(m, MF_STRING, ID_KOLLEGEN, KollegenTitel().c_str());
	if (ChatAn()) {   // Modul bei telrise eingeschaltet (info.chat), sonst kein Eintrag
		int offen = ChatUngelesen();
		AppendMenuW(m, MF_STRING, ID_CHAT, offen > 0 ? TF(L"Nachrichten ({0})", { std::to_wstring(offen) }).c_str() : T(L"Nachrichten"));
	}
	const auto &held = g_sip.heldOnLine();
	for (size_t i = 0; i < held.size() && i < 10; i++) {
		const auto &h = held[i];
		std::string who = h.remoteName.empty() ? h.remoteURI : h.remoteName;
		AppendMenuW(m, MF_STRING, ID_HELD_BASE + (UINT)i, TF(L"Übernehmen: {0}", { W(who) }).c_str());
	}
	AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
	AppendMenuW(m, MF_STRING, ID_SETTINGS, T(L"Einstellungen …"));
	AppendMenuW(m, MF_STRING, ID_REREGISTER, T(L"Neu anmelden"));
	AppendMenuW(m, MF_STRING, ID_LOG, T(L"Protokoll"));
	AppendMenuW(m, MF_STRING | (g_settings.autostart ? MF_CHECKED : 0), ID_AUTOSTART, T(L"Mit Windows starten"));
	AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
	AppendMenuW(m, MF_STRING | MF_GRAYED, 0, W("Telrise Softphone " + g_app.buildText).c_str());
	AppendMenuW(m, MF_STRING, ID_QUIT, T(L"Beenden"));
	SetMenuDefaultItem(m, ID_DIALPAD, FALSE);

	POINT pt;
	GetCursorPos(&pt);
	SetForegroundWindow(g_app.hwnd);
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY, pt.x, pt.y, 0, g_app.hwnd, nullptr);
	DestroyMenu(m);
	PostMessageW(g_app.hwnd, WM_NULL, 0, 0);
	if (cmd)
		Log(TF("Menü: Befehl {0}", { std::to_string(cmd) }));

	switch (cmd) {
	case ID_DIALPAD: ShowDialpad(); break;
	case ID_HISTORY: ShowHistory(); break;
	case ID_MEDIA: ShowMedia(); break;
	case ID_KOLLEGEN: ShowKollegen(); break;
	case ID_CHAT: ShowChat(); break;
	case ID_SETTINGS: ShowSettings(); break;
	case ID_LOG: ShowLog(); break;
	case ID_REREGISTER:
		Log(T("Neu anmelden (von Hand)"));
		g_sip.Provision(true);
		break;
	case ID_AUTOSTART: {
		std::lock_guard<std::mutex> l(g_settingsLock);
		g_settings.autostart = !g_settings.autostart;
		g_settings.save();
		ApplyAutostart(g_settings.autostart);
		break;
	}
	case ID_QUIT: DestroyWindow(g_app.hwnd); break;
	default:
		if (cmd >= ID_HELD_BASE && cmd < ID_HELD_BASE + 10) {
			size_t i = cmd - ID_HELD_BASE;
			if (i < held.size()) {
				HeldLineCall h = held[i];
				g_sip.TakeOver(h);
			}
		}
	}
}

// %XX in Abfrageparametern auflösen (+ = Leerzeichen, wie urlencode in telrise)
static std::string UrlDecode(const std::string &v)
{
	std::string out;
	for (size_t i = 0; i < v.size(); i++) {
		if (v[i] == '+')
			out += ' ';
		else if (v[i] == '%' && i + 2 < v.size() && isxdigit((unsigned char)v[i + 1]) && isxdigit((unsigned char)v[i + 2])) {
			out += (char)strtol(v.substr(i + 1, 2).c_str(), nullptr, 16);
			i += 2;
		} else
			out += v[i];
	}
	return out;
}

// Einrichtungs-Link aus telrise: telrise://setup?url=…&key=…&ext=…&device=…&geheim=… (QR-Code/Mail).
// Erst nachfragen – ein fremder Link soll die App nicht unbemerkt auf einen anderen Server umstellen.
static bool HandleSetupLink(const std::string &a)
{
	std::string lower = a;
	for (auto &c : lower) c = (char)tolower((unsigned char)c);
	if (lower.rfind("telrise://setup", 0) != 0)
		return false;
	std::map<std::string, std::string> q;
	size_t qm = a.find('?');
	if (qm != std::string::npos) {
		std::string rest = a.substr(qm + 1);
		size_t pos = 0;
		while (pos <= rest.size()) {
			size_t amp = rest.find('&', pos);
			std::string part = rest.substr(pos, amp == std::string::npos ? std::string::npos : amp - pos);
			size_t eq = part.find('=');
			if (eq != std::string::npos)
				q[part.substr(0, eq)] = UrlDecode(part.substr(eq + 1));
			if (amp == std::string::npos)
				break;
			pos = amp + 1;
		}
	}
	std::string url = q["url"], key = q["key"], ext = q["ext"], dev = q["device"];
	if (url.rfind("http", 0) != 0 || key.empty() || ext.empty() || dev.empty()) {
		MessageBoxW(nullptr, T(L"Der Einrichtungs-Link ist unvollständig."), L"Telrise Softphone", MB_ICONWARNING);
		return true;
	}
	std::wstring msg = TF(L"Telrise Softphone einrichten?\n\nGerät {0}, Rufnummer {1}\nServer: {2}\n\nDie bisherigen Einstellungen werden ersetzt.",
	                      { W(dev), W(ext), W(url) });
	if (MessageBoxW(nullptr, msg.c_str(), L"Telrise Softphone", MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND) != IDYES)
		return true;
	{
		std::lock_guard<std::mutex> l(g_settingsLock);
		Settings &s = g_settings;
		s.telriseURL = url;
		s.appToken = key;
		s.extensionNumber = ext;
		s.deviceLabel = dev;
		// neuer QR-Code bringt ein neues Geheimnis mit (fehlt bei älteren Servern: das eigene bleibt)
		if (GeheimnisGueltig(q["geheim"]))
			s.geraeteGeheimnis = q["geheim"];
		s.provisioningStatus = T("Wird von telrise geholt …");
		s.save();
	}
	Log(TF("Einrichtung aus telrise übernommen: {0} ({1})", { dev, ext }));
	g_sip.Provision(true);
	return true;
}

// Kommandozeile/tel:-Link aus einer zweiten Instanz oder beim Start
void HandleCommandLine(const std::wstring &arg)
{
	std::string a = U(arg);
	if (a.empty() || a == "--autostart")
		return;
	if (HandleSetupLink(a))
		return;
	std::string n = NormalizeNumber(a);
	if (n.empty())
		return;
	// Steuercodes nicht aus Links wählen: *21*… oder service-uri-cfwdall-… setzten sonst eine Rufumleitung
	std::string klein = n;
	for (char &c : klein)
		c = (char)tolower((unsigned char)c);
	if (klein.find_first_of("*#%") != std::string::npos || klein.find("service-uri") != std::string::npos) {
		Log(T("Link mit Steuercode nicht gewählt"));
		return;
	}
	if (g_sip.reg() == RegState::Ok)
		g_sip.PlaceCall(n);
	else
		ShowDialpad(n);
}

void AppNeustart()
{
	wchar_t exe[MAX_PATH];
	GetModuleFileNameW(nullptr, exe, MAX_PATH);
	Log(T("Neustart der App"));
	// Die neue Instanz wartet, bis diese beendet ist (main.cpp)
	if ((INT_PTR)ShellExecuteW(nullptr, L"open", exe, L"--neustart", nullptr, SW_SHOWNORMAL) > 32)
		PostMessageW(g_app.hwnd, WM_CLOSE, 0, 0);
}

static HANDLE g_netNotify = nullptr;

static LRESULT CALLBACK MainProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	static UINT taskbarCreated = RegisterWindowMessageW(L"TaskbarCreated");
	switch (msg) {
	case WM_APP_TRAY:
		switch (LOWORD(lp)) {
		case WM_LBUTTONUP:
		case NIN_SELECT:
		case NIN_KEYSELECT:
			ShowDialpad();
			return 0;
		case NIN_BALLOONUSERCLICK:
			if (g_balloonKlick)
				g_balloonKlick();
			return 0;
		case WM_CONTEXTMENU:   // NOTIFYICON_VERSION_4: Rechtsklick/Tastatur. WM_RBUTTONUP kommt zusätzlich, nicht doppelt öffnen
			TrayMenu();
			return 0;
		}
		return 0;
	case WM_APP_SIP: {
		auto *e = (SipEvent *)lp;
		g_sip.OnEvent(*e);
		delete e;
		return 0;
	}
	case WM_APP_TASK: {
		auto *fn = (std::function<void()> *)lp;
		(*fn)();
		delete fn;
		return 0;
	}
	case WM_APP_NETCHANGE:
		KillTimer(h, 2);
		SetTimer(h, 2, 2000, nullptr);   // Wechsel bündeln (WLAN/VPN melden mehrere Adressen)
		return 0;
	case WM_TIMER:
		if (wp == 1) {   // Einstellungen alle 6 h neu holen (Passwort/Gateway geändert)
			g_sip.Provision(false);
		} else if (wp == 2) {
			KillTimer(h, 2);
			g_sip.NetworkChanged();
		}
		return 0;
	case WM_POWERBROADCAST:
		if (wp == PBT_APMRESUMEAUTOMATIC) {
			Log(T("Ruhezustand beendet"));
			g_sip.NetworkChanged();
			g_sip.Provision(false);
		}
		return TRUE;
	case WM_COPYDATA: {
		auto *cd = (COPYDATASTRUCT *)lp;
		if (cd->dwData == 0x54454C52 && cd->lpData) {   // 'TELR'
			std::wstring arg((const wchar_t *)cd->lpData, cd->cbData / sizeof(wchar_t));
			while (!arg.empty() && arg.back() == L'\0')
				arg.pop_back();
			if (arg.empty())
				ShowDialpad();
			else
				HandleCommandLine(arg);
		}
		return TRUE;
	}
	case WM_QUERYENDSESSION:
		return TRUE;
	case WM_ENDSESSION:
		if (wp) {
			Log((lp & ENDSESSION_CLOSEAPP) ? T("Installer beendet die App") : T("Windows wird beendet"));
			Shell_NotifyIconW(NIM_DELETE, &g_nid);
			g_sip.Shutdown();
			PostQuitMessage(0);
		}
		return 0;
	case WM_DESTROY:
		Log(T("Hauptfenster wird geschlossen"));
		Shell_NotifyIconW(NIM_DELETE, &g_nid);
		Log(T("Symbol entfernt"));
		g_sip.Shutdown();
		PostQuitMessage(0);
		return 0;
	default:
		if (msg == taskbarCreated) {   // Explorer neu gestartet
			TrayAdd();
			TrayUpdate();
			return 0;
		}
	}
	return DefWindowProcW(h, msg, wp, lp);
}

// Netzwerkänderungen (IP-Adressen) melden
static void CALLBACK OnIpChange(PVOID, PMIB_UNICASTIPADDRESS_ROW, MIB_NOTIFICATION_TYPE type)
{
	if (type != MibInitialNotification && g_app.hwnd)
		PostMessageW(g_app.hwnd, WM_APP_NETCHANGE, 0, 0);
}

bool CreateMainWindow()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.lpfnWndProc = MainProc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"TelriseMain";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	RegisterClassExW(&wc);
	g_app.hwnd = CreateWindowExW(0, wc.lpszClassName, L"Telrise Softphone", 0, 0, 0, 0, 0, nullptr, nullptr, g_app.inst, nullptr);
	if (!g_app.hwnd)
		return false;
	TrayAdd();
	TrayUpdate();
	SetTimer(g_app.hwnd, 1, 6 * 3600 * 1000, nullptr);
	NotifyUnicastIpAddressChange(AF_UNSPEC, OnIpChange, nullptr, FALSE, &g_netNotify);
	return true;
}
