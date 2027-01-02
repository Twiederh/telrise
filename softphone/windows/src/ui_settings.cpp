// ui_settings.cpp – Einstellungen: telrise-Adresse, App-Schlüssel, Nebenstelle, Gerätename; Audio, Codecs.
// Alles Weitere (Gateway, Domain, SIP-Zugang, Voicemail) kommt von telrise.
#include "app.h"
#include "settings.h"
#include "sip.h"
#include "telrisesip.h"
#include "features.h"
#include "sprache.h"
#include <shellapi.h>
#include <commdlg.h>

struct AudioDevice {
	std::string id, name;
};
std::vector<AudioDevice> ListAudioDevices(bool capture);

namespace {

HWND g_win = nullptr;
enum {
	ID_URL = 10, ID_TOKEN, ID_EXT, ID_DEVICE, ID_NAME, ID_MIC, ID_SPK, ID_G722, ID_PCMA, ID_PCMU, ID_OPUS, ID_AUTOSTART,
	ID_STATUS, ID_DEFAULTAPP, ID_VIDEO, ID_CAM, ID_LOCALREC, ID_CONTACTS, ID_CONTACTS_BROWSE, ID_DESKMODE, ID_DESKHOST,
	ID_DESKEXT, ID_VIDEOIDLE, ID_CHATTON, ID_SPRACHE, ID_LIZENZEN,
};
constexpr UINT WM_SPRACHE = WM_APP + 70;
std::vector<AudioDevice> g_mics, g_spks, g_cams;

// Kameras aus telrisesip ("link<TAB>Name\n" je Zeile)
std::vector<AudioDevice> ListCameras()
{
	std::vector<AudioDevice> out;
	std::string buf(8192, '\0');
	if (telrisesip_video_devices(buf.data(), buf.size()) != 0)
		return out;
	buf.resize(strlen(buf.c_str()));
	size_t pos = 0;
	while (pos < buf.size()) {
		size_t nl = buf.find('\n', pos);
		std::string line = buf.substr(pos, nl == std::string::npos ? std::string::npos : nl - pos);
		size_t tab = line.find('\t');
		if (tab != std::string::npos)
			out.push_back({ line.substr(0, tab), line.substr(tab + 1) });
		if (nl == std::string::npos)
			break;
		pos = nl + 1;
	}
	return out;
}
const wchar_t *kTokenKept = L"••••••••";

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

std::string Text(int id)
{
	HWND h = GetDlgItem(g_win, id);
	int n = GetWindowTextLengthW(h);
	std::wstring w(n + 1, L'\0');
	GetWindowTextW(h, w.data(), n + 1);
	w.resize(n);
	std::string s = U(w);
	while (!s.empty() && isspace((unsigned char)s.back())) s.pop_back();
	while (!s.empty() && isspace((unsigned char)s.front())) s.erase(s.begin());
	return s;
}

bool Checked(int id) { return IsDlgButtonChecked(g_win, id) == BST_CHECKED; }

void UpdateStatus()
{
	std::string st = g_sip.StatusText();
	Settings s = SettingsCopy();
	if (!s.provisioningStatus.empty())
		st += "\r\n" + s.provisioningStatus;
	if (!s.gatewayHost.empty())
		st += "\r\nGateway: " + s.gatewayHost + ":" + std::to_string(s.gatewayPort) + " (" + s.transport + ")";
	if (s.deskMode && !s.deskPhoneHost.empty()) {
		st += "\r\n" + TF("Tischtelefon {0}", { s.deskPhoneName.empty() ? s.deskPhoneHost : s.deskPhoneName + " (" + s.deskPhoneHost + ")" }) +
		      ": " + U(DeskStateLabel(DeskGetStatus().state));
		if (s.deskPhonePassword.empty())
			st += " – " + T("Zugang fehlt (kommt von Telrise)");
		if (!DeskLastResult().empty())
			st += " · " + DeskLastResult();
	}
	SetDlgItemTextW(g_win, ID_STATUS, W(st).c_str());
}

void FillCombo(int id, const std::vector<AudioDevice> &devs, const std::string &sel, const wchar_t *first = T(L"Windows-Standard"))
{
	HWND c = GetDlgItem(g_win, id);
	SendMessageW(c, CB_RESETCONTENT, 0, 0);
	SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)first);
	int cur = 0;
	for (size_t i = 0; i < devs.size(); i++) {
		SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)W(devs[i].name).c_str());
		if (devs[i].id == sel)
			cur = (int)i + 1;
	}
	SendMessageW(c, CB_SETCURSEL, cur, 0);
}

std::string ComboId(int id, const std::vector<AudioDevice> &devs)
{
	int i = (int)SendDlgItemMessageW(g_win, id, CB_GETCURSEL, 0, 0);
	return i > 0 && (size_t)i <= devs.size() ? devs[(size_t)i - 1].id : "";
}

void Load()
{
	Settings s = SettingsCopy();
	{	// Sprache: 0 = wie Windows, sonst Sprachen() in der Reihenfolge der Liste
		HWND c = GetDlgItem(g_win, ID_SPRACHE);
		SendMessageW(c, CB_RESETCONTENT, 0, 0);
		SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)T(L"Automatisch (Windows)"));
		int cur = 0, i = 0;
		for (const Sprache &x : Sprachen()) {
			i++;
			SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)W(x.name).c_str());
			if (x.kuerzel == s.sprache) cur = i;
		}
		SendMessageW(c, CB_SETCURSEL, cur, 0);
	}
	SetDlgItemTextW(g_win, ID_URL, W(s.telriseURL).c_str());
	SetDlgItemTextW(g_win, ID_TOKEN, s.appToken.empty() ? L"" : kTokenKept);
	SetDlgItemTextW(g_win, ID_EXT, W(s.extensionNumber).c_str());
	SetDlgItemTextW(g_win, ID_DEVICE, W(s.deviceLabel).c_str());
	SetDlgItemTextW(g_win, ID_NAME, W(s.displayName).c_str());
	CheckDlgButton(g_win, ID_G722, s.codecG722);
	CheckDlgButton(g_win, ID_PCMA, s.codecPCMA);
	CheckDlgButton(g_win, ID_PCMU, s.codecPCMU);
	CheckDlgButton(g_win, ID_OPUS, s.codecOpus);
	CheckDlgButton(g_win, ID_AUTOSTART, s.autostart);
	g_mics = ListAudioDevices(true);
	g_spks = ListAudioDevices(false);
	FillCombo(ID_MIC, g_mics, s.audioInputId);
	FillCombo(ID_SPK, g_spks, s.audioOutputId);
	CheckDlgButton(g_win, ID_VIDEO, s.videoEnabled);
	g_cams = ListCameras();
	FillCombo(ID_CAM, g_cams, s.videoDeviceId, g_cams.empty() ? T(L"Keine Kamera gefunden") : T(L"Erste Kamera"));
	EnableWindow(GetDlgItem(g_win, ID_CAM), s.videoEnabled);
	CheckDlgButton(g_win, ID_VIDEOIDLE, s.videoIdleOffer);
	EnableWindow(GetDlgItem(g_win, ID_VIDEOIDLE), s.videoEnabled);
	CheckDlgButton(g_win, ID_CHATTON, s.chatTon);
	CheckDlgButton(g_win, ID_LOCALREC, s.localRecording);
	SetDlgItemTextW(g_win, ID_CONTACTS, W(s.contactsFile).c_str());
	CheckDlgButton(g_win, ID_DESKMODE, s.deskMode);
	{	// Telefone, die Telrise dieser Rufnummer zugewiesen hat
		HWND c = GetDlgItem(g_win, ID_DESKHOST);
		SendMessageW(c, CB_RESETCONTENT, 0, 0);
		int cur = 0;
		for (size_t i = 0; i < s.deskPhones.size(); i++) {
			const DeskPhone &d = s.deskPhones[i];
			std::string zeile = d.name;
			if (!d.modell.empty()) zeile += " – " + d.modell;
			zeile += d.adresse.empty() ? " " + T("(nicht angemeldet)")
			                            : " " + TF("({0}, Leitung {1})", { d.adresse, std::to_string(d.leitung) });
			SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)W(zeile).c_str());
			if (d.name == s.deskPhoneName) cur = (int)i;
		}
		if (s.deskPhones.empty())
			SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)T(L"Kein Tischtelefon für diese Nummer in Telrise"));
		SendMessageW(c, CB_SETCURSEL, cur, 0);
	}
	UpdateStatus();
}

void BrowseContacts()
{
	wchar_t file[MAX_PATH] = L"";
	std::wstring cur = W(Text(ID_CONTACTS));
	wcsncpy_s(file, cur.c_str(), _TRUNCATE);
	OPENFILENAMEW ofn{ sizeof(ofn) };
	ofn.hwndOwner = g_win;
	std::wstring filter = std::wstring(T(L"Kontakte (vCard)")) + L'\0' + L"*.vcf;*.vcard" + L'\0' + T(L"Alle Dateien") + L'\0' + L"*.*" + L'\0';
	ofn.lpstrFilter = filter.c_str();
	ofn.lpstrFile = file;
	ofn.nMaxFile = MAX_PATH;
	ofn.lpstrTitle = T(L"Kontakte (vCard-Datei) wählen");
	ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY;
	if (GetOpenFileNameW(&ofn))
		SetDlgItemTextW(g_win, ID_CONTACTS, file);
}

bool SaveAndApply()
{
	std::string url = Text(ID_URL), ext = Text(ID_EXT), dev = Text(ID_DEVICE), token = Text(ID_TOKEN);
	if (url.empty() || ext.empty() || dev.empty()) {
		MessageBoxW(g_win, T(L"Bitte telrise-Adresse, Nebenstelle und Gerätename eintragen."), L"Telrise Softphone", MB_ICONINFORMATION);
		return false;
	}
	std::string mic = ComboId(ID_MIC, g_mics), spk = ComboId(ID_SPK, g_spks), cam = ComboId(ID_CAM, g_cams);
	std::string contacts = Text(ID_CONTACTS), deskName;
	bool deskMode = Checked(ID_DESKMODE);
	{
		Settings s = SettingsCopy();
		int sel = (int)SendDlgItemMessageW(g_win, ID_DESKHOST, CB_GETCURSEL, 0, 0);
		if (sel >= 0 && sel < (int)s.deskPhones.size())
			deskName = s.deskPhones[sel].name;
		if (deskMode && s.deskPhones.empty() && s.deskPhoneHost.empty()) {
			MessageBoxW(g_win, T(L"Telrise meldet für diese Nummer kein steuerbares Tischtelefon."), L"Telrise Softphone",
			            MB_ICONINFORMATION);
			return false;
		}
	}
	bool audioChanged, camChanged, contactsChanged, deskChanged;
	{
		std::lock_guard<std::mutex> l(g_settingsLock);
		Settings &s = g_settings;
		audioChanged = mic != s.audioInputId || spk != s.audioOutputId;
		camChanged = cam != s.videoDeviceId;
		s.videoEnabled = Checked(ID_VIDEO);
		s.chatTon = Checked(ID_CHATTON);
		s.videoIdleOffer = Checked(ID_VIDEOIDLE);
		s.videoDeviceId = cam;
		s.telriseURL = url;
		if (token != U(kTokenKept))
			s.appToken = token;
		s.extensionNumber = ext;
		s.deviceLabel = dev;
		s.displayName = Text(ID_NAME);
		s.audioInputId = mic;
		s.audioOutputId = spk;
		s.codecG722 = Checked(ID_G722);
		s.codecPCMA = Checked(ID_PCMA);
		s.codecPCMU = Checked(ID_PCMU);
		s.codecOpus = Checked(ID_OPUS);
		s.autostart = Checked(ID_AUTOSTART);
		s.localRecording = Checked(ID_LOCALREC);
		contactsChanged = contacts != s.contactsFile;
		s.contactsFile = contacts;
		std::string vorher = s.deskPhoneName + "|" + s.deskPhoneHost + "|" + s.deskPhoneExtension;
		s.selectDeskPhone(deskName.empty() ? s.deskPhoneName : deskName);
		deskChanged = deskMode != s.deskMode || vorher != s.deskPhoneName + "|" + s.deskPhoneHost + "|" + s.deskPhoneExtension;
		s.deskMode = deskMode;
		s.provisioningStatus = T("Wird von telrise geholt …");
		s.save();
	}
	if (contactsChanged) {
		ContactsReload();
		if (!contacts.empty() && ContactsCount() == 0)
			MessageBoxW(g_win, T(L"In der vCard-Datei wurden keine Kontakte mit Telefonnummer gefunden."), L"Telrise Softphone",
			            MB_ICONINFORMATION);
	}
	if (deskChanged) {
		DeskStopMonitoring();
		DeskStartMonitoring();
	}
	ApplyAutostart(g_settings.autostart);
	if (audioChanged)
		g_sip.SetAudioDevices(mic.empty() ? "default" : mic, spk.empty() ? "default" : spk);
	if (camChanged)
		g_sip.SetVideoDevice(cam);
	Log(T("Einstellungen gespeichert"));
	g_sip.Provision(true);
	UpdateStatus();
	return true;
}

// Gilt sofort, auch ohne „Speichern“ (das verlangt die Zugangsdaten). Die Fenster stehen schon, deshalb mit Neustart.
void SpracheGewaehlt()
{
	std::vector<Sprache> alle = Sprachen();
	int i = (int)SendDlgItemMessageW(g_win, ID_SPRACHE, CB_GETCURSEL, 0, 0);
	std::string neu = i > 0 && i <= (int)alle.size() ? alle[(size_t)i - 1].kuerzel : "";
	{
		std::lock_guard<std::mutex> l(g_settingsLock);
		if (g_settings.sprache == neu)
			return;
		g_settings.sprache = neu;
		g_settings.save();
	}
	if (g_settings.spracheGewaehlt() == SpracheAktuell())
		return;
	if (!g_sip.calls().empty())
		MessageBoxW(g_win, T(L"Die Sprache gilt ab dem nächsten Start der App."), L"Telrise Softphone", MB_ICONINFORMATION);
	else if (MessageBoxW(g_win, T(L"Die Sprache gilt nach einem Neustart der App. Jetzt neu starten?"), L"Telrise Softphone",
	                     MB_YESNO | MB_ICONQUESTION) == IDYES)
		AppNeustart();
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_COMMAND:
		switch (LOWORD(wp)) {
		case IDOK:
			if (SaveAndApply())
				ReiterZurueck();   // zurück zum Reiter „Telefon“, dort steht der Status der Anmeldung
			return 0;
		case IDCANCEL:
			Load();   // Änderungen verwerfen
			ReiterZurueck();
			return 0;
		case ID_VIDEO:
			EnableWindow(GetDlgItem(h, ID_CAM), Checked(ID_VIDEO));
			EnableWindow(GetDlgItem(h, ID_VIDEOIDLE), Checked(ID_VIDEO));
			return 0;
		case ID_SPRACHE:
			if (HIWORD(wp) == CBN_SELENDOK)
				PostMessageW(h, WM_SPRACHE, 0, 0);   // erst die Liste schließen lassen
			return 0;
		case ID_LIZENZEN:
			ShowLizenzen();
			return 0;
		case ID_CONTACTS_BROWSE:
			BrowseContacts();
			return 0;
		case ID_DEFAULTAPP:
			ShellExecuteW(nullptr, L"open", L"ms-settings:defaultapps?registeredAppUser=Telrise%20Softphone", nullptr, nullptr, SW_SHOWNORMAL);
			return 0;
		}
		break;
	case WM_SPRACHE:
		SpracheGewaehlt();
		return 0;
	case WM_TIMER:
		UpdateStatus();
		return 0;
	case WM_CTLCOLORSTATIC:
		SetBkMode((HDC)wp, TRANSPARENT);
		return (LRESULT)GetSysColorBrush(COLOR_WINDOW);
	case WM_CLOSE:   // Bereich im Hauptfenster: nie zerstören; wie Abbrechen
		Load();
		ReiterZurueck();
		return 0;
	case WM_SHOWWINDOW:
		if (wp) SetTimer(h, 1, 1000, nullptr);
		else KillTimer(h, 1);
		break;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

HWND Label(const wchar_t *t, int x, int y, int w, int hgt = 0)
{
	return CreateWindowExW(0, L"STATIC", t, WS_CHILD | WS_VISIBLE, x, y + S(4), w, hgt ? hgt : S(20), g_win, nullptr,
	                       g_app.inst, nullptr);
}

HWND Edit(int id, int x, int y, int w, DWORD extra = 0)
{
	return CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL | extra, x, y,
	                       w, S(26), g_win, (HMENU)(INT_PTR)id, g_app.inst, nullptr);
}

HWND Check(int id, const wchar_t *t, int x, int y, int w)
{
	return CreateWindowExW(0, L"BUTTON", t, WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX, x, y, w, S(24), g_win,
	                       (HMENU)(INT_PTR)id, g_app.inst, nullptr);
}

void Create()
{
	// Reiter „Einstellungen“ im Hauptfenster; feste Anordnung, die Größe des Reiters (ui_dialpad.cpp) passt dazu
	g_win = ReiterBereichErzeugen(L"TelriseSettings", Proc);
	int pad = S(16), lw = S(150), fw = S(300), row = S(34);
	int cw = pad + lw + fw + pad;

	int x2 = pad + lw, y = pad;
	Label(T(L"Sprache"), pad, y, lw);
	CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, x2, y, S(150), S(300),
	                g_win, (HMENU)(INT_PTR)ID_SPRACHE, g_app.inst, nullptr);
	Label(W(g_app.buildText).c_str(), x2 + S(158), y, fw - S(158)); y += row;
	Label(T(L"telrise-Adresse"), pad, y, lw); Edit(ID_URL, x2, y, fw); y += row;
	Label(T(L"App-Schlüssel"), pad, y, lw); Edit(ID_TOKEN, x2, y, fw, ES_PASSWORD); y += row;
	Label(T(L"Nebenstelle"), pad, y, lw); Edit(ID_EXT, x2, y, S(120)); y += row;
	Label(T(L"Gerätename"), pad, y, lw); Edit(ID_DEVICE, x2, y, S(180));
	Label(T(L"(wie in Telrise)"), x2 + S(186), y, fw - S(186)); y += row;
	Label(T(L"Anzeigename"), pad, y, lw); Edit(ID_NAME, x2, y, fw); y += row + S(10);

	Label(T(L"Mikrofon"), pad, y, lw);
	CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, x2, y, fw, S(300),
	                g_win, (HMENU)ID_MIC, g_app.inst, nullptr);
	y += row;
	Label(T(L"Lautsprecher"), pad, y, lw);
	CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, x2, y, fw, S(300),
	                g_win, (HMENU)ID_SPK, g_app.inst, nullptr);
	y += row;
	Label(L"Video", pad, y, lw);
	Check(ID_VIDEO, L"Video", x2, y, S(70));
	CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, x2 + S(74), y,
	                fw - S(74), S(300), g_win, (HMENU)ID_CAM, g_app.inst, nullptr);
	y += row;
	Check(ID_VIDEOIDLE, T(L"Video im Gespräch zuschaltbar"), x2, y, fw);
	y += S(28) + S(10);

	Label(L"Codecs", pad, y, lw);
	Check(ID_G722, L"G.722", x2, y, S(70));
	Check(ID_PCMA, L"G.711 A", x2 + S(74), y, S(80));
	Check(ID_PCMU, L"G.711 µ", x2 + S(158), y, S(80));
	Check(ID_OPUS, L"Opus", x2 + S(242), y, S(60));
	y += S(28);
	Check(ID_AUTOSTART, T(L"Mit Windows starten"), x2, y, S(148));
	CreateWindowExW(0, L"BUTTON", T(L"Open-Source-Lizenzen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP, x2 + S(150), y, fw - S(150), S(25),
	                g_win, (HMENU)(INT_PTR)ID_LIZENZEN, g_app.inst, nullptr);
	y += S(28);
	Label(T(L"Nachrichten"), pad, y, lw);
	Check(ID_CHATTON, T(L"Ton auch bei geöffneter Unterhaltung"), x2, y, fw);
	y += S(28);
	Label(T(L"Aufnahme"), pad, y, lw);
	Check(ID_LOCALREC, T(L"Interne Gespräche lokal aufnehmen (WAV)"), x2, y, fw);
	y += S(28);
	Label(T(L"Kontakte (vCard)"), pad, y, lw);
	Edit(ID_CONTACTS, x2, y, fw - S(36));
	CreateWindowExW(0, L"BUTTON", L"…", WS_CHILD | WS_VISIBLE | WS_TABSTOP, x2 + fw - S(32), y, S(32), S(26), g_win,
	                (HMENU)ID_CONTACTS_BROWSE, g_app.inst, nullptr);
	y += row + S(10);

	Label(T(L"Tischtelefon"), pad, y, lw);
	Check(ID_DESKMODE, T(L"Anrufe über das Tischtelefon führen (Cisco XML)"), x2, y, fw);
	y += S(28);
	Label(T(L"Telefon"), pad, y, lw);
	CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, x2, y, fw, S(300),
	                g_win, (HMENU)(INT_PTR)ID_DESKHOST, g_app.inst, nullptr);
	y += row + S(10);

	CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFT, pad, y, cw - 2 * pad, S(70), g_win, (HMENU)ID_STATUS,
	                g_app.inst, nullptr);
	y += S(70) + S(14);

	CreateWindowExW(0, L"BUTTON", T(L"Standard-App für Anrufe …"), WS_CHILD | WS_VISIBLE | WS_TABSTOP, pad, y, S(200), S(32),
	                g_win, (HMENU)ID_DEFAULTAPP, g_app.inst, nullptr);
	CreateWindowExW(0, L"BUTTON", T(L"Abbrechen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP, cw - pad - S(240), y, S(100), S(32), g_win,
	                (HMENU)IDCANCEL, g_app.inst, nullptr);
	CreateWindowExW(0, L"BUTTON", T(L"Speichern"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON, cw - pad - S(130), y,
	                S(130), S(32), g_win, (HMENU)IDOK, g_app.inst, nullptr);
	SetDialogFont(g_win);
}

} // namespace

void ShowSettings()
{
	if (!g_win)
		Create();
	if (!IsWindowVisible(g_win))
		Load();   // schon offen: Eingaben nicht überschreiben
	ReiterZeigen(Reiter::Einstellungen, g_win);
}
