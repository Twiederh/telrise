// tastatur.cpp – Logitech-Tastatur für Cisco (UC Keyboard K725-C, USB 046D:B321): Anruftasten und Display.
// Das Bedienteil ist ein eigenes HID-Gerät neben der normalen Tastatur und braucht keinen Treiber. Keine Beschreibung von
// Logitech, am Gerät herausgefunden (25.12.):
//   Tasten:  Bericht 1, 3 Byte. Byte 1 = Anruftasten (T_…), Byte 3 Bit 6/7 = lauter/leiser (stellt Windows selbst).
//   Display: 396 × 81 Bildpunkte in Graustufen, Berichte 1 bis 3 mit je 7128 Byte = je 27 Zeilen. Das Bild steht auf dem
//            Kopf (letzter Bildpunkt zuerst), je drei Punkte stecken in 16 Bit (5, 6, 5 Bit, höheres Byte zuerst).
//   Die kurzen Berichte 4 bis 8 (2 Byte) sind unbekannt und werden nicht benutzt.
#include "app.h"
#include "features.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <setupapi.h>
#include <hidsdi.h>
#include <atomic>
#include <mutex>
#include <string>
#include <vector>

namespace {

constexpr int BREITE = 396, HOEHE = 81, TEIL = 7128;
// von links nach rechts: Voicemail, Hörer, Headset, Lautsprecher, [Display], Halten (liegender Hörer), Abheben (Hörer mit
// Schallwellen); darunter Kamera und Mikrofon
constexpr BYTE T_VOICEMAIL = 0x20, T_HOERER = 0x10, T_HEADSET = 0x08, T_LAUTSPRECHER = 0x04, T_HALTEN = 0x02, T_ABHEBEN = 0x01,
               T_VIDEO = 0x80, T_STUMM = 0x40;

std::mutex g_sperre;
std::vector<BYTE> g_bild;             // fertig gepackt, 3 × 7128 Byte
HANDLE g_neu = nullptr;               // neues Bild
std::atomic<bool> g_da{ false };      // Tastatur angesteckt
UINT_PTR g_takt = 0;

void Zeichnen();

// --- Tasten (Hauptthread) ---

const char *g_ton = nullptr;          // gewähltes Gerät dieses Gesprächs (nullptr = wie eingestellt)

// Ton auf Hörer, Headset oder Lautsprecher legen und einen klingelnden Anruf damit annehmen. Gilt bis zum Ende des
// Gesprächs, danach wieder die Geräte aus den Einstellungen.
void Ton(TonArt art, const Call *ruft)
{
	const char *name = art == TonArt::Hoerer ? "Hörer" : art == TonArt::Headset ? "Headset" : "Lautsprecher";
	if (g_sip.calls().empty()) {
		ShowDialpad();
		return;
	}
	std::string ein, aus;
	if (TonGeraet(art, ein, aus)) {
		g_sip.SetAudioDevices(ein.empty() ? "default" : ein, aus);
		g_ton = name;
		Log(TF("Tastatur: Ton auf {0}", { T(name) }));
	} else {
		Log(TF("Tastatur: {0} nicht angeschlossen", { T(name) }));
	}
	if (ruft) g_sip.Accept(ruft->id);
	Zeichnen();
}

void Taste(BYTE t)
{
	const Call *ruft = nullptr, *aktiv = nullptr, *gehalten = nullptr, *raus = nullptr;
	for (auto &c : g_sip.calls()) {
		if (!c.answered()) (c.incoming ? ruft : raus) = &c;
		else (c.heldLocal ? gehalten : aktiv) = &c;
	}
	switch (t) {
	case T_ABHEBEN:   // annehmen, sonst auflegen, sonst fortsetzen
		if (ruft) g_sip.Accept(ruft->id);
		else if (raus) g_sip.Hangup(raus->id);
		else if (aktiv) g_sip.Hangup(aktiv->id);
		else if (gehalten) g_sip.SetHeld(gehalten->id, false);
		else if (DeskActive() && DeskGetStatus().state == DeskState::Ringing) DeskAnswer();
		else if (DeskActive() && DeskGetStatus().state != DeskState::Idle && DeskGetStatus().state != DeskState::Unknown) DeskHangup();
		else ShowDialpad();
		break;
	case T_HOERER: Ton(TonArt::Hoerer, ruft); break;
	case T_HEADSET: Ton(TonArt::Headset, ruft); break;
	case T_LAUTSPRECHER: Ton(TonArt::Lautsprecher, ruft); break;
	case T_HALTEN:
		if (aktiv) g_sip.SetHeld(aktiv->id, true);
		else if (gehalten) g_sip.SetHeld(gehalten->id, false);
		else if (DeskActive() && DeskGetStatus().state == DeskState::Busy) DeskHold();
		break;
	case T_STUMM:
		if (aktiv || gehalten || raus) g_sip.SetMuted(!g_sip.muted());
		break;
	case T_VIDEO:
		if (aktiv && g_settings.videoEnabled) g_sip.SetVideo(aktiv->id, !aktiv->video);
		break;
	case T_VOICEMAIL:   // klingelt es, geht der Anruf an die Voicemail
		if (ruft) g_sip.Decline(ruft->id, true);
		else ShowMedia();
		break;
	}
}

// --- Display (Hauptthread) ---

std::wstring Zeit(time_t seit)
{
	long s = (long)(time(nullptr) - seit);
	wchar_t b[32];
	if (s >= 3600) swprintf(b, 32, L"%ld:%02ld:%02ld", s / 3600, s / 60 % 60, s % 60);
	else swprintf(b, 32, L"%ld:%02ld", s / 60, s % 60);
	return b;
}

std::string Nummer(const std::string &uri)
{
	size_t a = uri.find(':'), b = uri.find('@');
	a = a == std::string::npos ? 0 : a + 1;
	std::string u = uri.substr(a, b == std::string::npos ? b : b - a);
	// Rufnummer ohne Domain, Adresse (name@domain) ganz
	return u.find_first_not_of("+0123456789*#") == std::string::npos ? u : uri.substr(a, uri.find(';') == std::string::npos ? std::string::npos : uri.find(';') - a);
}

void Schreiben(HDC dc, const wchar_t *schrift, int groesse, int dicke, COLORREF f, RECT r, const std::wstring &t, UINT art = 0)
{
	HFONT font = CreateFontW(-groesse, 0, 0, 0, dicke, 0, 0, 0, DEFAULT_CHARSET, 0, 0, ANTIALIASED_QUALITY, 0, schrift);
	HGDIOBJ alt = SelectObject(dc, font);
	SetTextColor(dc, f);
	DrawTextW(dc, t.c_str(), -1, &r, DT_SINGLELINE | DT_NOPREFIX | DT_VCENTER | DT_END_ELLIPSIS | art);
	SelectObject(dc, alt);
	DeleteObject(font);
}

void Zeichnen()
{
	if (!g_da)
		return;
	BITMAPINFO bi{};
	bi.bmiHeader = { sizeof(BITMAPINFOHEADER), BREITE, -HOEHE, 1, 32, BI_RGB };
	DWORD *px = nullptr;
	HDC dc = CreateCompatibleDC(nullptr);
	HBITMAP bmp = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, (void **)&px, nullptr, 0);
	if (!bmp) {
		DeleteDC(dc);
		return;
	}
	HGDIOBJ alt = SelectObject(dc, bmp);
	SetBkMode(dc, TRANSPARENT);
	const COLORREF dunkel = RGB(0, 0, 0);
	RECT alles{ 0, 0, BREITE, HOEHE };
	FillRect(dc, &alles, (HBRUSH)GetStockObject(WHITE_BRUSH));   // der Rand des Displays ist auch weiß

	// das Gespräch, um das es gerade geht: klingelnd vor laufend vor gehalten
	const Call *c = nullptr;
	int rang = -1;
	for (auto &x : g_sip.calls()) {
		int r = !x.answered() ? 2 : x.heldLocal ? 0 : 1;
		if (r > rang) rang = r, c = &x;
	}
	std::wstring oben, unten, rechts;
	wchar_t symbol = 0;
	if (c) {
		std::string nr = Nummer(c->remoteURI);
		oben = W(c->name.empty() ? nr : c->name);
		if (!c->answered()) {
			symbol = c->incoming ? 0xE717 : 0xE72A;
			unten = c->incoming ? T(L"Eingehender Anruf") : c->state == CallState::Ringing ? T(L"Klingelt …") : T(L"Wählt …");
		} else {
			symbol = c->heldLocal ? 0xE769 : g_sip.muted() ? 0xE74F : 0xE717;
			unten = c->heldLocal ? T(L"Gehalten") : c->heldRemote ? T(L"Gegenstelle hält") : g_sip.muted() ? T(L"Stummgeschaltet") : g_ton ? W(T(g_ton)) : L"";
			rechts = Zeit(c->established ? c->established : c->created);
		}
		if (!c->name.empty() && c->name != nr)
			unten = W(nr) + (unten.empty() ? L"" : L" · " + unten);
		if (g_sip.calls().size() > 1)
			unten += L"  +" + std::to_wstring(g_sip.calls().size() - 1);
	} else {
		wchar_t b[16];
		SYSTEMTIME t;
		GetLocalTime(&t);
		swprintf(b, 16, L"%02d:%02d", t.wHour, t.wMinute);
		rechts = b;
		oben = W(g_settings.displayName.empty() ? g_settings.extensionNumber : g_settings.displayName);
		int neu = MediaNewVoicemails();
		unten = neu ? TF(L"Neue Voicemails: {0}", { std::to_wstring(neu) }) : W(g_sip.StatusText());
		if (neu) symbol = 0xE77C;
	}
	int links = symbol ? 58 : 10;
	if (symbol)
		Schreiben(dc, L"Segoe MDL2 Assets", 34, FW_NORMAL, dunkel, { 10, 0, 54, HOEHE }, std::wstring(1, symbol));
	int ende = BREITE - 10;
	if (!rechts.empty()) {
		Schreiben(dc, L"Segoe UI", 30, FW_SEMIBOLD, dunkel, { 250, 4, ende, 44 }, rechts, DT_RIGHT);
		ende -= rechts.size() > 5 ? 116 : 88;
	}
	Schreiben(dc, L"Segoe UI", 28, FW_SEMIBOLD, dunkel, { links, 4, ende, 44 }, oben);
	// Grau und dünne Striche verschwimmen auf diesem Display, Tahoma sitzt genau auf den Bildpunkten
	Schreiben(dc, L"Tahoma", 22, FW_NORMAL, dunkel, { links, 44, BREITE - 6, 78 }, unten);
	GdiFlush();

	std::vector<BYTE> b(3 * TEIL);
	auto grau = [&](int i) { return (px[BREITE * HOEHE - 1 - i] >> 8) & 0xFF; };   // Grün, alles ist grau
	for (int i = 0, o = 0; i < BREITE * HOEHE; i += 3, o += 2) {
		unsigned w = (grau(i) >> 3) << 11 | (grau(i + 1) >> 2) << 5 | grau(i + 2) >> 3;
		b[o] = (BYTE)(w >> 8);
		b[o + 1] = (BYTE)w;
	}
	SelectObject(dc, alt);
	DeleteObject(bmp);
	DeleteDC(dc);
	{
		std::lock_guard<std::mutex> l(g_sperre);
		if (g_bild == b)
			return;
		g_bild = std::move(b);
	}
	SetEvent(g_neu);
}

void CALLBACK Takt(HWND, UINT, UINT_PTR, DWORD) { Zeichnen(); }   // Gesprächsdauer, Uhrzeit

// --- Gerät (eigener Thread) ---

HANDLE Oeffnen()
{
	GUID hid;
	HidD_GetHidGuid(&hid);
	HDEVINFO dev = SetupDiGetClassDevsW(&hid, nullptr, nullptr, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
	if (dev == INVALID_HANDLE_VALUE)
		return INVALID_HANDLE_VALUE;
	HANDLE h = INVALID_HANDLE_VALUE;
	SP_DEVICE_INTERFACE_DATA d{ sizeof(d) };
	for (DWORD i = 0; h == INVALID_HANDLE_VALUE && SetupDiEnumDeviceInterfaces(dev, nullptr, &hid, i, &d); i++) {
		DWORD n = 0;
		SetupDiGetDeviceInterfaceDetailW(dev, &d, nullptr, 0, &n, nullptr);
		if (!n)
			continue;
		std::vector<BYTE> buf(n);
		auto *det = (SP_DEVICE_INTERFACE_DETAIL_DATA_W *)buf.data();
		det->cbSize = sizeof(*det);
		if (!SetupDiGetDeviceInterfaceDetailW(dev, &d, det, n, nullptr, nullptr))
			continue;
		std::wstring pfad = det->DevicePath;
		CharLowerW(pfad.data());
		if (pfad.find(L"vid_046d&pid_b321") != std::wstring::npos)
			h = CreateFileW(det->DevicePath, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
			                OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr);
	}
	SetupDiDestroyDeviceInfoList(dev);
	return h;
}

bool Senden(HANDLE h, HANDLE ev, const std::vector<BYTE> &bild)
{
	for (int t = 0; t < 3; t++) {
		std::vector<BYTE> b(TEIL + 1);
		b[0] = (BYTE)(t + 1);
		memcpy(b.data() + 1, bild.data() + t * TEIL, TEIL);
		OVERLAPPED o{};
		o.hEvent = ev;
		DWORD n = 0;
		if (!WriteFile(h, b.data(), (DWORD)b.size(), nullptr, &o)) {
			if (GetLastError() != ERROR_IO_PENDING)
				return false;
			if (WaitForSingleObject(ev, 2000) != WAIT_OBJECT_0)
				CancelIoEx(h, &o);
		}
		if (!GetOverlappedResult(h, &o, &n, TRUE))   // wartet nach dem Abbrechen, solange zeigt Windows noch auf o und b
			return false;
	}
	return true;
}

void Bedienen(HANDLE h, HANDLE lesen, HANDLE schreiben)
{
	BYTE b[4] = {}, vorher = 0;
	OVERLAPPED o{};
	o.hEvent = lesen;
	for (;;) {
		ResetEvent(lesen);
		if (!ReadFile(h, b, sizeof(b), nullptr, &o) && GetLastError() != ERROR_IO_PENDING)
			return;
		for (;;) {
			HANDLE w[2] = { lesen, g_neu };
			if (WaitForMultipleObjects(2, w, FALSE, INFINITE) == WAIT_OBJECT_0)
				break;
			std::vector<BYTE> bild;
			{
				std::lock_guard<std::mutex> l(g_sperre);
				bild = g_bild;
			}
			if (!bild.empty() && !Senden(h, schreiben, bild)) {
				DWORD n;
				CancelIoEx(h, &o);
				GetOverlappedResult(h, &o, &n, TRUE);
				return;
			}
		}
		DWORD n = 0;
		if (!GetOverlappedResult(h, &o, &n, TRUE))
			return;   // abgezogen
		if (n < 2 || b[0] != 1)
			continue;
		BYTE neu = b[1] & ~vorher;
		vorher = b[1];
		for (int i = 0; i < 8; i++)
			if (neu & (1 << i))
				RunOnMain([i] { Taste((BYTE)(1 << i)); });
	}
}

void Schleife()
{
	HANDLE lesen = CreateEventW(nullptr, TRUE, FALSE, nullptr), schreiben = CreateEventW(nullptr, TRUE, FALSE, nullptr);
	for (;;) {
		HANDLE h = Oeffnen();
		if (h != INVALID_HANDLE_VALUE) {
			Log(T("Logitech-Tastatur gefunden, Anruftasten und Display bereit"));
			{
				std::lock_guard<std::mutex> l(g_sperre);
				g_bild.clear();   // nach dem Anstecken neu senden
			}
			g_da = true;
			RunOnMain([] { Zeichnen(); });
			Bedienen(h, lesen, schreiben);
			g_da = false;
			CloseHandle(h);
			Log(T("Logitech-Tastatur nicht mehr da"));
		}
		Sleep(5000);
	}
}

} // namespace

void TastaturStart()
{
	if (g_neu)
		return;
	g_neu = CreateEventW(nullptr, FALSE, FALSE, nullptr);
	g_takt = SetTimer(nullptr, 0, 1000, Takt);
	RunInBackground(Schleife);
}

void TastaturAktualisieren()
{
	if (g_ton && g_sip.calls().empty()) {   // Gespräch zu Ende: wieder die eingestellten Geräte
		g_ton = nullptr;
		g_sip.SetAudioDevices(g_settings.audioInputId.empty() ? "default" : g_settings.audioInputId,
		                      g_settings.audioOutputId.empty() ? "default" : g_settings.audioOutputId);
	}
	Zeichnen();
}
