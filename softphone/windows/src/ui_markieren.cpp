// ui_markieren.cpp – Markieren beim Bildschirm teilen (wie ScreenMarker.swift am Mac): Stift, Textmarker, Pfeil und
// Rahmen, dauerhaft oder für einige Sekunden, dazu der hervorgehobene Mauszeiger.
// Gezeichnet wird auf einer durchsichtigen Fläche über dem geteilten Bereich. Sie ist von der Aufnahme ausgenommen, die
// Markierungen setzt telrisesip in das gesendete Bild ein (telrisesip_screen_marks). Die Werkzeuge stehen in der zweiten
// Zeile der Leiste (ui_video.cpp).
#include "app.h"
#include "markieren.h"
#include "sip.h"
#include "sprache.h"
#include "telrisesip.h"
#include <dwmapi.h>
#include <windowsx.h>
#include <algorithm>
#include <cmath>
#include <vector>
#include <objidl.h>
// gdiplus.h braucht min/max, die NOMINMAX abschaltet
namespace Gdiplus { using std::min; using std::max; }
#include <gdiplus.h>

#ifndef WDA_EXCLUDEFROMCAPTURE
#define WDA_EXCLUDEFROMCAPTURE 0x00000011
#endif

namespace {

const wchar_t *kSchluessel = L"Software\\Telrise Softphone\\Markieren";
constexpr float kAusblenden = 600.0f;   // ms

struct Punkt { float x, y; };   // 0…1 bezogen auf den geteilten Bereich, oben links = 0,0
struct Marke {
	std::vector<Punkt> p;
	Werkzeug art;
	int farbe;
	float breite;        // in Teilen der Breite des Bereichs
	int sekunden;        // 0 = bleibt
	bool fertig = false;
	ULONGLONG zeit = 0;  // GetTickCount64 beim Loslassen
};

HWND g_flaeche = nullptr;
RECT g_bereich{};
bool g_sichtbar = false;     // Bereich gerade zu sehen
bool g_aktiv = false;        // es wird gezeichnet
std::string g_ziel;          // screenSpec, zu dem die Markierungen gehören
std::vector<Marke> g_marken;
bool g_geladen = false;
MarkierEinstellungen g_e;

HDC g_dc = nullptr;
HBITMAP g_bmp = nullptr;
void *g_bits = nullptr;
int g_bw = 0, g_bh = 0;

float Deckkraft(const Marke &m)
{
	if (!m.sekunden || !m.fertig)
		return 1;
	float rest = m.sekunden * 1000.0f - (float)(GetTickCount64() - m.zeit);
	return std::max(0.0f, std::min(1.0f, rest / kAusblenden));
}

float Deckung(Werkzeug w) { return w == Werkzeug::Textmarker ? 0.4f : 1.0f; }

int Breite(Werkzeug w) { return w == Werkzeug::Textmarker ? 20 : w == Werkzeug::Stift ? 5 : 6; }

// Linienzüge einer Markierung; seite = Breite durch Höhe des Bereichs, für die Pfeilspitze
std::vector<std::vector<Punkt>> Linien(const Marke &m, float seite)
{
	Punkt a = m.p.front(), b = m.p.back();
	if (m.art == Werkzeug::Rahmen)
		return { { a, { b.x, a.y }, b, { a.x, b.y }, a } };
	if (m.art != Werkzeug::Pfeil)
		return { m.p };
	float dx = b.x - a.x, dy = (b.y - a.y) / seite, len = std::hypot(dx, dy);
	if (len <= 0)
		return { m.p };
	float kopf = std::min(m.breite * 5, len * 0.6f), w = std::atan2(dy, dx);
	auto spitze = [&](float k) { return Punkt{ b.x - kopf * std::cos(w + k), b.y - kopf * std::sin(w + k) * seite }; };
	return { { a, b }, { spitze(0.5f), b, spitze(-0.5f) } };
}

float Seite()
{
	int h = g_bereich.bottom - g_bereich.top;
	return h > 0 ? (float)(g_bereich.right - g_bereich.left) / h : 1.0f;
}

BOOL CALLBACK Monitor(HMONITOR m, HDC, LPRECT, LPARAM p)
{
	// Hauptbildschirm zuerst, gleiche Reihenfolge wie in telrisevideo_win.cpp
	MONITORINFO mi{ sizeof(mi) };
	if (GetMonitorInfoW(m, &mi)) {
		auto *l = (std::vector<RECT> *)p;
		l->insert(mi.dwFlags & MONITORINFOF_PRIMARY ? l->begin() : l->end(), mi.rcMonitor);
	}
	return TRUE;
}

bool Bereich(RECT &r)
{
	const std::string &s = g_sip.screenSpec();
	if (s.rfind("window:", 0) == 0) {
		HWND w = (HWND)(uintptr_t)_strtoui64(s.c_str() + 7, nullptr, 10);
		if (!IsWindow(w) || IsIconic(w) || !IsWindowVisible(w))
			return false;
		if (FAILED(DwmGetWindowAttribute(w, DWMWA_EXTENDED_FRAME_BOUNDS, &r, sizeof(r))))
			GetWindowRect(w, &r);
	} else {
		std::vector<RECT> l;
		EnumDisplayMonitors(nullptr, nullptr, Monitor, (LPARAM)&l);
		size_t n = s.rfind("monitor:", 0) == 0 ? (size_t)atoi(s.c_str() + 8) : 0;
		if (l.empty())
			return false;
		r = l[n < l.size() ? n : 0];
	}
	return r.right - r.left >= 16 && r.bottom - r.top >= 16;
}

// Fläche neu zeichnen (UpdateLayeredWindow: ganz durchsichtige Stellen lassen Klicks hindurch)
void Zeichnen()
{
	using namespace Gdiplus;
	if (!g_flaeche || !g_sichtbar)
		return;
	static ULONG_PTR token = 0;
	if (!token) {
		GdiplusStartupInput in;
		if (GdiplusStartup(&token, &in, nullptr) != Ok)
			return;
	}
	int w = g_bereich.right - g_bereich.left, h = g_bereich.bottom - g_bereich.top;
	if (!g_dc)
		g_dc = CreateCompatibleDC(nullptr);
	if (!g_bmp || w != g_bw || h != g_bh) {
		BITMAPINFO bi{};
		bi.bmiHeader.biSize = sizeof(bi.bmiHeader);
		bi.bmiHeader.biWidth = w;
		bi.bmiHeader.biHeight = -h;
		bi.bmiHeader.biPlanes = 1;
		bi.bmiHeader.biBitCount = 32;
		bi.bmiHeader.biCompression = BI_RGB;
		HBITMAP neu = CreateDIBSection(nullptr, &bi, DIB_RGB_COLORS, &g_bits, nullptr, 0);
		if (!neu)
			return;
		SelectObject(g_dc, neu);
		if (g_bmp)
			DeleteObject(g_bmp);
		g_bmp = neu;
		g_bw = w;
		g_bh = h;
	}
	GdiFlush();
	{
		Bitmap b(w, h, w * 4, PixelFormat32bppPARGB, (BYTE *)g_bits);
		Graphics g(&b);
		g.Clear(Color(g_aktiv ? 1 : 0, 0, 0, 0));
		g.SetSmoothingMode(SmoothingModeAntiAlias);
		std::vector<PointF> pts;
		for (auto &m : g_marken) {
			COLORREF c = MarkierFarben()[m.farbe];
			Pen pen(Color((BYTE)(255 * Deckkraft(m) * Deckung(m.art)), GetRValue(c), GetGValue(c), GetBValue(c)), m.breite * w);
			pen.SetStartCap(LineCapRound);
			pen.SetEndCap(LineCapRound);
			pen.SetLineJoin(LineJoinRound);
			for (auto &l : Linien(m, Seite())) {
				pts.clear();
				for (auto &p : l)
					pts.push_back(PointF(p.x * w, p.y * h));
				if (pts.size() == 1)
					pts.push_back(PointF(pts[0].X + 0.1f, pts[0].Y));
				g.DrawLines(&pen, pts.data(), (INT)pts.size());
			}
		}
	}
	POINT pos = { g_bereich.left, g_bereich.top }, null = { 0, 0 };
	SIZE sz = { w, h };
	BLENDFUNCTION bf = { AC_SRC_OVER, 0, 255, AC_SRC_ALPHA };
	UpdateLayeredWindow(g_flaeche, nullptr, &pos, &sz, g_dc, &null, 0, &bf, ULW_ALPHA);
}

// Markierungen und Mauszeiger an telrisesip geben
void Senden()
{
	std::vector<float> d;
	for (auto &m : g_marken) {
		COLORREF c = MarkierFarben()[m.farbe];
		for (auto &l : Linien(m, Seite())) {
			d.insert(d.end(), { 0, GetRValue(c) / 255.0f, GetGValue(c) / 255.0f, GetBValue(c) / 255.0f,
			                    Deckkraft(m) * Deckung(m.art), m.breite, (float)l.size() });
			for (auto &p : l) {
				d.push_back(p.x);
				d.push_back(p.y);
			}
		}
	}
	if (g_sichtbar && g_e.zeiger) {
		// Die Lage bestimmt telrisesip beim Aufnehmen selbst; beim Klicken kleiner und kräftiger, beim
		// Zeichnen nicht, das verdeckte den Strich
		bool unten = !g_aktiv && ((GetAsyncKeyState(VK_LBUTTON) | GetAsyncKeyState(VK_RBUTTON)) & 0x8000);
		COLORREF c = MarkierFarben()[1];
		float r = (unten ? 18 : 24) * GetDpiForWindow(g_flaeche) / 96.0f / (g_bereich.right - g_bereich.left);
		d.insert(d.end(), { 1, GetRValue(c) / 255.0f, GetGValue(c) / 255.0f, GetBValue(c) / 255.0f,
		                    unten ? 0.6f : 0.35f, r, 1, 0, 0 });
	}
	telrisesip_screen_marks(d.data(), d.size());
}

void Anzeigen()
{
	if (g_sichtbar && (g_aktiv || !g_marken.empty())) {
		LONG_PTR ex = GetWindowLongPtrW(g_flaeche, GWL_EXSTYLE), soll = g_aktiv ? ex & ~WS_EX_TRANSPARENT : ex | WS_EX_TRANSPARENT;
		if (ex != soll)
			SetWindowLongPtrW(g_flaeche, GWL_EXSTYLE, soll);
		Zeichnen();
		if (!IsWindowVisible(g_flaeche)) {
			ShowWindow(g_flaeche, SW_SHOWNOACTIVATE);
			VideoLeisteNeu();   // die Leiste bleibt über der Fläche
		}
	} else {
		ShowWindow(g_flaeche, SW_HIDE);
	}
}

void Takt()
{
	bool neu = false;
	for (auto &m : g_marken)
		neu |= Deckkraft(m) < 1;
	size_t vorher = g_marken.size();
	g_marken.erase(std::remove_if(g_marken.begin(), g_marken.end(), [](const Marke &m) { return Deckkraft(m) <= 0; }), g_marken.end());
	RECT r{};
	bool da = Bereich(r);
	if (da != g_sichtbar || (da && !EqualRect(&r, &g_bereich))) {
		g_sichtbar = da;
		if (da)
			g_bereich = r;
		neu = true;
	}
	if (neu)
		Anzeigen();
	if (vorher && g_marken.empty())
		VideoLeisteNeu();
	Senden();
}

void Fertig()
{
	if (g_marken.empty() || g_marken.back().fertig)
		return;
	Marke &m = g_marken.back();
	// Pfeil und Rahmen ohne Ausdehnung (nur geklickt) verwerfen
	if (m.p.size() < 2 && (m.art == Werkzeug::Pfeil || m.art == Werkzeug::Rahmen)) {
		g_marken.pop_back();
	} else {
		m.fertig = true;
		m.zeit = GetTickCount64();
	}
	Anzeigen();
	VideoLeisteNeu();
}

Punkt Lage(LPARAM lp)
{
	float w = (float)(g_bereich.right - g_bereich.left), h = (float)(g_bereich.bottom - g_bereich.top);
	return { std::max(0.0f, std::min(1.0f, GET_X_LPARAM(lp) / w)), std::max(0.0f, std::min(1.0f, GET_Y_LPARAM(lp) / h)) };
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_MOUSEACTIVATE:
		return MA_NOACTIVATE;
	case WM_SETCURSOR:
		// normaler Pfeil wie ohne Markieren (und wie am Mac)
		SetCursor(LoadCursorW(nullptr, IDC_ARROW));
		return TRUE;
	case WM_LBUTTONDOWN:
		if (!g_aktiv)
			return 0;
		SetCapture(h);
		g_marken.push_back({ { Lage(lp) }, g_e.werkzeug, g_e.farbe,
		                     Breite(g_e.werkzeug) * GetDpiForWindow(h) / 96.0f / (g_bereich.right - g_bereich.left), g_e.sekunden });
		Zeichnen();
		return 0;
	case WM_MOUSEMOVE:
		if (GetCapture() == h && !g_marken.empty() && !g_marken.back().fertig) {
			Marke &m = g_marken.back();
			if (m.p.size() > 1 && (m.art == Werkzeug::Pfeil || m.art == Werkzeug::Rahmen))
				m.p.back() = Lage(lp);
			else
				m.p.push_back(Lage(lp));
			Zeichnen();
		}
		return 0;
	case WM_LBUTTONUP:
		if (GetCapture() == h)
			ReleaseCapture();
		return 0;
	case WM_CAPTURECHANGED:
		Fertig();
		return 0;
	case WM_HOTKEY:
		MarkierenSetzen(false);
		return 0;
	case WM_TIMER:
		Takt();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

// Fenster aus der Aufnahme nehmen kann Windows ab 10 2004; davor erschiene statt der Fläche ein schwarzes Bild
bool KannAusnehmen()
{
	typedef LONG(WINAPI * Fn)(OSVERSIONINFOW *);
	OSVERSIONINFOW v{ sizeof(v) };
	Fn f = (Fn)(void *)GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlGetVersion");
	return f && f(&v) == 0 && v.dwBuildNumber >= 19041;
}

void Erzeugen()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.lpfnWndProc = Proc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"TelriseMarkieren";
	RegisterClassExW(&wc);
	g_flaeche = CreateWindowExW(WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
	                            wc.lpszClassName, L"", WS_POPUP, 0, 0, 16, 16, nullptr, nullptr, g_app.inst, nullptr);
	if (g_flaeche && KannAusnehmen())
		SetWindowDisplayAffinity(g_flaeche, WDA_EXCLUDEFROMCAPTURE);
}

DWORD Lesen(const wchar_t *name, DWORD vorgabe)
{
	DWORD v = 0, n = sizeof(v);
	return RegGetValueW(HKEY_CURRENT_USER, kSchluessel, name, RRF_RT_REG_DWORD, nullptr, &v, &n) == ERROR_SUCCESS ? v : vorgabe;
}

void Schreiben(const wchar_t *name, DWORD v)
{
	RegSetKeyValueW(HKEY_CURRENT_USER, kSchluessel, name, REG_DWORD, &v, sizeof(v));
}

} // namespace

const COLORREF *MarkierFarben()
{
	static const COLORREF f[kMarkierFarben] = { RGB(242, 38, 38), RGB(255, 204, 0), RGB(26, 191, 64), RGB(26, 115, 255) };
	return f;
}

const MarkierEinstellungen &MarkierenEinstellungen()
{
	if (!g_geladen) {
		g_geladen = true;
		g_e.werkzeug = (Werkzeug)std::min<DWORD>(Lesen(L"Werkzeug", 0), 3);
		g_e.farbe = (int)std::min<DWORD>(Lesen(L"Farbe", 0), kMarkierFarben - 1);
		g_e.sekunden = (int)std::min<DWORD>(Lesen(L"Sekunden", 5), 3600);
		g_e.zeiger = Lesen(L"Zeiger", 1) != 0;
	}
	return g_e;
}

void MarkierenEinstellen(const MarkierEinstellungen &e)
{
	g_e = e;
	Schreiben(L"Werkzeug", (DWORD)e.werkzeug);
	Schreiben(L"Farbe", (DWORD)e.farbe);
	Schreiben(L"Sekunden", (DWORD)e.sekunden);
	Schreiben(L"Zeiger", e.zeiger ? 1 : 0);
}

bool MarkierenAktiv() { return g_aktiv; }
bool MarkierenVorhanden() { return !g_marken.empty(); }

void MarkierenSetzen(bool an)
{
	if (an == g_aktiv || !g_flaeche || (an && g_sip.screenCall().empty()))
		return;
	g_aktiv = an;
	if (an) {
		RegisterHotKey(g_flaeche, 1, MOD_NOREPEAT, VK_ESCAPE);
	} else {
		UnregisterHotKey(g_flaeche, 1);
		if (GetCapture() == g_flaeche)
			ReleaseCapture();
		Fertig();
	}
	Anzeigen();
	VideoLeisteNeu();
}

void MarkierenZurueck()
{
	if (!g_marken.empty())
		g_marken.pop_back();
	if (g_flaeche)
		Anzeigen();
}

void MarkierenLeeren()
{
	g_marken.clear();
	if (g_flaeche)
		Anzeigen();
}

void MarkierenTeilenGeaendert()
{
	MarkierenEinstellungen();
	bool teilt = !g_sip.screenCall().empty();
	std::string ziel = teilt ? g_sip.screenSpec() : "";
	if (ziel == g_ziel)
		return;
	g_ziel = ziel;
	g_marken.clear();
	if (teilt) {
		if (!g_flaeche)
			Erzeugen();
		if (!g_flaeche)
			return;
		SetTimer(g_flaeche, 1, 50, nullptr);
		Takt();
		Anzeigen();
	} else if (g_flaeche) {
		MarkierenSetzen(false);
		KillTimer(g_flaeche, 1);
		g_sichtbar = false;
		Anzeigen();
		telrisesip_screen_marks(nullptr, 0);
	}
}
