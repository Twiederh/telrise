// ui_dialpad.cpp – Hauptfenster mit Reitern (Strg+D, Klick aufs Symbol, Taskleiste).
// Reiter „Telefon“: Aufbau wie die Anruf-Ansicht gängiger Büro-Telefonie: Eingabefeld mit Akzentlinie, große Ziffern
// mit Buchstaben darunter, Knopf „Anruf“ mit Kamera-Feld rechts für Videoanrufe (wie am Mac), darunter die eigene
// Nummer und der Status.
// Die übrigen Reiter (Anrufliste, Voicemail, Kollegen, Nachrichten, Einstellungen, Protokoll) sind Kindfenster
// („Bereiche“) der jeweiligen Module unter der Reiterleiste, wie die Reiter am Mac. Jeder Reiter hat seine eigene
// Fenstergröße (Telefon und Einstellungen fest, die anderen mit der Maus änderbar, gemerkt in der Registry).
//
// Das Fenster hat einen festen Knopf in der Taskleiste: Schließen (X, Esc) minimiert nur. Beenden über das
// Menü des Symbols im Infobereich.
//   * Leer + Anruf wählt die zuletzt gewählte Nummer (wie am Mac).
//   * Langes Drücken von 0 oder * gibt „+“ (wie 0 auf iPhone/Mac).
//   * Im Gespräch schicken die Tasten DTMF, der Knopf legt auf.
#include "app.h"
#include "features.h"
#include "settings.h"
#include "sip.h"
#include "kollegen.h"
#include "chat.h"
#include "sprache.h"
#include <windowsx.h>
#include <dwmapi.h>
#include <algorithm>

std::string HistoryLastNumber();   // ui_history.cpp

namespace {

HWND g_pad = nullptr, g_edit = nullptr;
enum { ID_EDIT = 10, TIMER_LONG = 1 };
const char *kKeys = "123456789*0#";
const wchar_t *kLetters[12] = { L"", L"ABC", L"DEF", L"GHI", L"JKL", L"MNO", L"PQRS", L"TUV", L"WXYZ", L"", L"+", L"" };

// Farben (hell)
const COLORREF kBg = RGB(250, 250, 250), kText = RGB(36, 36, 36), kSub = RGB(97, 97, 97);
// Akzent = Blau aus der Mitte des App-Symbols (Verlauf 81,142,242 → 24,168,176), etwas dunkler für weiße Schrift
const COLORREF kAccent = RGB(40, 132, 220), kAccentHover = RGB(28, 110, 192), kAccentLine = RGB(125, 178, 236), kKeyHover = RGB(237, 237, 242),
               kKeyDown = RGB(224, 224, 232), kDisabled = RGB(224, 224, 224), kDisabledText = RGB(166, 166, 166),
               kRed = RGB(196, 49, 75), kRedHover = RGB(170, 38, 62), kLine = RGB(209, 209, 209);

// Bereiche (Client-Koordinaten), bei jeder Größen-/DPI-Änderung neu
// Reiter-IDs in der Reihenfolge von enum class Reiter
enum Hit { H_NONE = 0, H_TAB_PHONE, H_TAB_HISTORY, H_TAB_MEDIA, H_TAB_KOLLEGEN, H_TAB_CHAT, H_TAB_SETTINGS, H_TAB_LOG,
           H_BACK, H_CALL, H_MENU, H_VOICEMAIL, H_KEY0 = 100 };
struct Area { int id; RECT rc; };
std::vector<Area> g_areas;
RECT g_editLine{};
int g_hover = H_NONE, g_down = H_NONE;
bool g_longDone = false;        // langes Drücken hat „+“ geschrieben

HFONT g_fTitle, g_fTab, g_fDigit, g_fLetters, g_fEdit, g_fSmall, g_fButton, g_fIcon, g_fTabKlein, g_fTabIcon, g_fBadge;
std::wstring g_iconFace;

// Reiter und Bereich (Kindfenster des Moduls; beim Reiter „Telefon“ keiner)
Reiter g_reiter = Reiter::Telefon;
HWND g_bereich = nullptr, g_fokus = nullptr;   // g_fokus: zuletzt fokussiertes Element im Bereich

int TabId(Reiter r) { return H_TAB_PHONE + (int)r; }
bool IsTab(int id) { return id >= H_TAB_PHONE && id <= H_TAB_LOG; }

// Größe je Reiter: Client-Fläche samt Reiterleiste in 96-dpi-Punkten; min = Standard heißt feste Größe
struct Groesse { int w, h, minW, minH; };
const Groesse kGroesse[7] = {
	{ 352, 520, 352, 520 },   // Telefon (fest, schmal wie vor den Reitern)
	{ 560, 500, 400, 300 },   // Anrufliste
	{ 760, 580, 640, 420 },   // Voicemail (Knopfreihe braucht 640)
	{ 520, 540, 460, 300 },   // Kollegen
	{ 800, 580, 560, 360 },   // Nachrichten
	{ 500, 792, 500, 792 },   // Einstellungen (feste Anordnung, fest)
	{ 900, 650, 480, 300 },   // Protokoll
};
SIZE g_groesse[7];             // gemerkte Größen (96 dpi)
const wchar_t *kFensterKey = L"Software\\Telrise Softphone\\Fenster";

int Scale(int v) { return MulDiv(v, g_pad ? (int)GetDpiForWindow(g_pad) : (int)GetDpiForSystem(), 96); }
int Unscale(int v) { return MulDiv(v, 96, g_pad ? (int)GetDpiForWindow(g_pad) : (int)GetDpiForSystem()); }
int KopfH() { return Scale(58); }   // Höhe der Reiterleiste

bool Fest(Reiter r) { const Groesse &g = kGroesse[(int)r]; return g.w == g.minW && g.h == g.minH; }

void GroessenLaden()
{
	for (int i = 0; i < 7; i++) {
		g_groesse[i] = { kGroesse[i].w, kGroesse[i].h };
		if (Fest((Reiter)i))
			continue;
		DWORD v = 0, n = sizeof(v);
		std::wstring name = L"Reiter" + std::to_wstring(i);
		if (RegGetValueW(HKEY_CURRENT_USER, kFensterKey, name.c_str(), RRF_RT_REG_DWORD, nullptr, &v, &n) == ERROR_SUCCESS) {
			g_groesse[i].cx = std::max<int>(LOWORD(v), kGroesse[i].minW);
			g_groesse[i].cy = std::max<int>(HIWORD(v), kGroesse[i].minH);
		}
	}
}

void GroesseMerken()
{
	int i = (int)g_reiter;
	if (Fest(g_reiter) || IsZoomed(g_pad) || IsIconic(g_pad))
		return;
	RECT rc;
	GetClientRect(g_pad, &rc);
	g_groesse[i] = { std::max(Unscale(rc.right), kGroesse[i].minW), std::max(Unscale(rc.bottom), kGroesse[i].minH) };
	DWORD v = MAKELONG(g_groesse[i].cx, g_groesse[i].cy);
	std::wstring name = L"Reiter" + std::to_wstring(i);
	RegSetKeyValueW(HKEY_CURRENT_USER, kFensterKey, name.c_str(), REG_DWORD, &v, sizeof(v));
}

// Fensterrahmen in Bildschirmpunkten zur Client-Größe (cw, ch) mit dem aktuellen Stil
SIZE RahmenGroesse(int cw, int ch)
{
	RECT r = { 0, 0, cw, ch };
	AdjustWindowRectExForDpi(&r, (DWORD)GetWindowLongW(g_pad, GWL_STYLE), FALSE, (DWORD)GetWindowLongW(g_pad, GWL_EXSTYLE),
	                         GetDpiForWindow(g_pad));
	return { r.right - r.left, r.bottom - r.top };
}

// Stil (änderbar oder fest) und Größe des Reiters anwenden; die obere rechte Ecke bleibt, wo sie war
void FensterAnpassen()
{
	bool fest = Fest(g_reiter);
	DWORD style = (DWORD)GetWindowLongW(g_pad, GWL_STYLE);
	DWORD neu = fest ? (style & ~(WS_THICKFRAME | WS_MAXIMIZEBOX)) : (style | WS_THICKFRAME | WS_MAXIMIZEBOX);
	if (IsZoomed(g_pad)) {
		if (!fest)
			return;   // maximiert bleibt maximiert
		ShowWindow(g_pad, SW_RESTORE);
	}
	if (neu != style)
		SetWindowLongW(g_pad, GWL_STYLE, (LONG)neu);
	const SIZE &g = g_groesse[(int)g_reiter];
	SIZE s = RahmenGroesse(Scale(g.cx), Scale(g.cy));
	RECT alt;
	GetWindowRect(g_pad, &alt);
	MONITORINFO mi{ sizeof(mi) };
	GetMonitorInfoW(MonitorFromWindow(g_pad, MONITOR_DEFAULTTONEAREST), &mi);
	RECT wa = mi.rcWork;
	int w = std::min<int>(s.cx, wa.right - wa.left), h = std::min<int>(s.cy, wa.bottom - wa.top);
	int x = std::clamp<int>(alt.right - w, wa.left, wa.right - w), y = std::clamp<int>(alt.top, wa.top, wa.bottom - h);
	SetWindowPos(g_pad, nullptr, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
}

// Bereich unter die Reiterleiste legen und je nach Zustand des Hauptfensters zeigen
void BereichAnordnen()
{
	if (!g_bereich)
		return;
	RECT rc;
	GetClientRect(g_pad, &rc);
	int top = KopfH();
	SetWindowPos(g_bereich, nullptr, 0, top, rc.right, std::max<int>(rc.bottom - top, 0),
	             SWP_NOZORDER | SWP_NOACTIVATE);
	bool zeigen = !IsIconic(g_pad);   // minimiert: verbergen, damit Kollegen/Protokoll nicht weiter abfragen
	if (zeigen != (IsWindowVisible(g_bereich) != FALSE))
		ShowWindow(g_bereich, zeigen ? SW_SHOWNA : SW_HIDE);
}

void BereichFokus()
{
	if (!g_bereich)
		return;
	HWND f = g_fokus && IsChild(g_bereich, g_fokus) && IsWindowVisible(g_fokus) && IsWindowEnabled(g_fokus)
	             ? g_fokus
	             : GetNextDlgTabItem(g_bereich, nullptr, FALSE);
	SetFocus(f ? f : g_bereich);
}

bool FontExists(const wchar_t *face)
{
	LOGFONTW lf{};
	lf.lfCharSet = DEFAULT_CHARSET;
	wcsncpy_s(lf.lfFaceName, face, _TRUNCATE);
	bool found = false;
	HDC dc = GetDC(nullptr);
	EnumFontFamiliesExW(dc, &lf, [](const LOGFONTW *, const TEXTMETRICW *, DWORD, LPARAM p) -> int {
		*(bool *)p = true;
		return 0;
	}, (LPARAM)&found, 0);
	ReleaseDC(nullptr, dc);
	return found;
}

HFONT MakeFont(int pt, int weight, const wchar_t *face = L"Segoe UI")
{
	int dpi = g_pad ? (int)GetDpiForWindow(g_pad) : (int)GetDpiForSystem();
	return CreateFontW(-MulDiv(pt, dpi, 72), 0, 0, 0, weight, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, face);
}

void MakeFonts()
{
	for (HFONT *f : { &g_fTitle, &g_fTab, &g_fDigit, &g_fLetters, &g_fEdit, &g_fSmall, &g_fButton, &g_fIcon, &g_fTabKlein,
	                  &g_fTabIcon, &g_fBadge })
		if (*f) { DeleteObject(*f); *f = nullptr; }
	if (g_iconFace.empty())   // Windows 11: Segoe Fluent Icons, Windows 10: Segoe MDL2 Assets
		g_iconFace = FontExists(L"Segoe Fluent Icons") ? L"Segoe Fluent Icons" : L"Segoe MDL2 Assets";
	g_fTitle = MakeFont(13, FW_BOLD);
	g_fTab = MakeFont(10, FW_NORMAL);
	g_fDigit = MakeFont(17, 350);   // halbleicht (GDI kennt kein FW_SEMILIGHT)
	g_fLetters = MakeFont(7, FW_NORMAL);
	g_fEdit = MakeFont(12, FW_NORMAL);
	g_fSmall = MakeFont(9, FW_NORMAL);
	g_fButton = MakeFont(10, FW_SEMIBOLD);
	g_fIcon = MakeFont(11, FW_NORMAL, g_iconFace.c_str());
	g_fTabKlein = MakeFont(8, FW_NORMAL);
	g_fTabIcon = MakeFont(12, FW_NORMAL, g_iconFace.c_str());
	g_fBadge = MakeFont(7, FW_BOLD);
}

bool InCall()
{
	for (auto &c : g_sip.calls())
		if (c.answered() && !c.heldLocal)
			return true;
	return false;
}

// Tischtelefon telefoniert: Tasten gehen als „SendDigits“ ans Telefon
bool DeskInCall() { return DeskActive() && DeskGetStatus().state == DeskState::Busy; }

std::string EditText()
{
	int n = GetWindowTextLengthW(g_edit);
	std::wstring w(n + 1, L'\0');
	GetWindowTextW(g_edit, w.data(), n + 1);
	w.resize(n);
	return U(w);
}

std::string RedialNumber() { return g_sip.lastDialed.empty() ? HistoryLastNumber() : g_sip.lastDialed; }

// Zustand des großen Knopfs
enum class CallBtn { Call, Redial, Disabled, Hangup };
CallBtn CallButtonState()
{
	if (InCall() || DeskInCall())
		return CallBtn::Hangup;
	if (!NormalizeNumber(EditText()).empty())
		return CallBtn::Call;
	return RedialNumber().empty() ? CallBtn::Disabled : CallBtn::Redial;
}

// Reiterleiste wie die Tab-Leiste am iPhone: Symbol, darunter der Name in kleiner Schrift; neue Voicemails und
// ungelesene Nachrichten als Zahl am Symbol. Einstellungen und Protokoll sind nur Symbole rechts.
// „Nachrichten“ ist der Chat (wie am Mac), Voicemail und Aufnahmen stehen unter „Voicemail“.
bool g_tabShort = false;   // zu eng: „Anrufe“ und „Nachr.“

const wchar_t *TabGlyph(int id)
{
	switch (id) {
	case H_TAB_PHONE: return L"\xE717";      // Telefon
	case H_TAB_HISTORY: return L"\xE81C";    // Verlauf
	case H_TAB_MEDIA: return L"\xE715";      // Umschlag (Voicemail)
	case H_TAB_KOLLEGEN: return L"\xE716";   // Personen
	case H_TAB_CHAT: return L"\xE8F2";       // Sprechblasen
	case H_TAB_SETTINGS: return L"\xE713";   // Zahnrad
	case H_TAB_LOG: return L"\xE8A5";        // Dokument
	}
	return L"";
}

std::wstring TabLabel(int id)
{
	switch (id) {
	case H_TAB_PHONE: return T(L"Telefon");
	case H_TAB_HISTORY: return g_tabShort ? T(L"Anrufe") : T(L"Anrufliste");
	case H_TAB_MEDIA: return L"Voicemail";
	case H_TAB_KOLLEGEN: return KollegenTitel();
	case H_TAB_CHAT: return g_tabShort ? T(L"Nachr.") : T(L"Nachrichten");
	}
	return L"";
}

int TabZahl(int id)
{
	return id == H_TAB_MEDIA ? MediaNewVoicemails() : id == H_TAB_CHAT ? ChatUngelesen() : 0;
}

int CW()
{
	RECT rc;
	GetClientRect(g_pad, &rc);
	return rc.right;
}

void Layout()
{
	g_areas.clear();
	int w = CW(), pad = Scale(16);
	// Reiter: gleich breite Felder (Symbol über dem Namen), rechts Einstellungen und Protokoll als Symbole
	{
		int top = Scale(6), bottom = KopfH() - Scale(4);
		int iw = Scale(30), right = w - Scale(6);
		g_areas.push_back({ H_TAB_LOG, { right - iw, top, right, bottom } });
		g_areas.push_back({ H_TAB_SETTINGS, { right - 2 * iw, top, right - iw, bottom } });
		std::vector<int> ids = { H_TAB_PHONE, H_TAB_HISTORY, H_TAB_MEDIA, H_TAB_KOLLEGEN };
		if (ChatAn())   // Chat bei telrise eingeschaltet (info.chat)
			ids.push_back(H_TAB_CHAT);
		int n = (int)ids.size(), x = Scale(6), avail = right - 2 * iw - Scale(8) - x;
		int cell = std::min(avail / n, Scale(92));
		// Kurze Namen, wenn ein Name nicht ins Feld passt
		HDC dc = GetDC(g_pad);
		HGDIOBJ of = SelectObject(dc, g_fTabKlein);
		g_tabShort = false;
		for (int id : ids) {
			std::wstring l = TabLabel(id);
			SIZE sz{};
			GetTextExtentPoint32W(dc, l.c_str(), (int)l.size(), &sz);
			if (sz.cx > cell - Scale(4))
				g_tabShort = true;
		}
		SelectObject(dc, of);
		ReleaseDC(g_pad, dc);
		for (int i = 0; i < n; i++) {
			g_areas.push_back({ ids[i], { x, top, x + cell, bottom } });
			x += cell;
		}
	}
	if (g_reiter != Reiter::Telefon)
		return;   // übrige Reiter: Bereich des Moduls unter der Leiste
	// Eingabe
	int ey = Scale(70);
	SetWindowPos(g_edit, nullptr, pad, ey, w - 2 * pad - Scale(36), Scale(30), SWP_NOZORDER | SWP_NOACTIVATE);
	g_areas.push_back({ H_BACK, { w - pad - Scale(32), ey, w - pad, ey + Scale(30) } });
	g_editLine = { pad, ey + Scale(32), w - pad, ey + Scale(34) };
	// Tasten
	int ky = Scale(122), kh = Scale(54), kgap = Scale(4);
	int kw = (w - 2 * pad - 2 * kgap) / 3;
	for (int i = 0; i < 12; i++) {
		int x = pad + (i % 3) * (kw + kgap), y = ky + (i / 3) * (kh + kgap);
		g_areas.push_back({ H_KEY0 + i, { x, y, x + kw, y + kh } });
	}
	// Anruf-Knopf, rechts daneben Videoanruf (wie am Mac, nur wenn Video eingeschaltet ist)
	int cy = ky + 4 * (kh + kgap) + Scale(10), ch = Scale(38);
	if (g_settings.videoEnabled) {
		g_areas.push_back({ H_CALL, { pad, cy, w - pad - Scale(48), cy + ch } });
		g_areas.push_back({ H_MENU, { w - pad - Scale(48), cy, w - pad, cy + ch } });
	} else {
		g_areas.push_back({ H_CALL, { pad, cy, w - pad, cy + ch } });
	}
	// Voicemail (nur mit Voicemail-Nummer)
	if (!g_settings.voicemailNumber.empty()) {
		int vy = cy + ch + Scale(66), vw = Scale(150);
		g_areas.push_back({ H_VOICEMAIL, { (w - vw) / 2, vy, (w + vw) / 2, vy + Scale(32) } });
	}
}

const RECT *AreaRect(int id)
{
	for (auto &a : g_areas)
		if (a.id == id)
			return &a.rc;
	return nullptr;
}

int HitTest(POINT p)
{
	for (auto &a : g_areas)
		if (PtInRect(&a.rc, p))
			return a.id;
	return H_NONE;
}

void Fill(HDC dc, const RECT &r, COLORREF c, int radius = 0)
{
	HBRUSH b = CreateSolidBrush(c);
	if (radius) {
		HPEN pen = CreatePen(PS_SOLID, 1, c);
		HGDIOBJ ob = SelectObject(dc, b), op = SelectObject(dc, pen);
		RoundRect(dc, r.left, r.top, r.right, r.bottom, radius, radius);
		SelectObject(dc, ob);
		SelectObject(dc, op);
		DeleteObject(pen);
	} else {
		FillRect(dc, &r, b);
	}
	DeleteObject(b);
}

void Text(HDC dc, const std::wstring &t, RECT r, HFONT f, COLORREF c, UINT fmt)
{
	SelectObject(dc, f);
	SetTextColor(dc, c);
	DrawTextW(dc, t.c_str(), -1, &r, fmt | DT_NOPREFIX);
}

void Paint(HWND h)
{
	PAINTSTRUCT ps;
	HDC dc0 = BeginPaint(h, &ps);
	RECT rc;
	GetClientRect(h, &rc);
	HDC dc = CreateCompatibleDC(dc0);
	HBITMAP bmp = CreateCompatibleBitmap(dc0, rc.right, rc.bottom);
	HGDIOBJ oldBmp = SelectObject(dc, bmp);
	HGDIOBJ oldFont = SelectObject(dc, g_fSmall);
	Fill(dc, rc, kBg);
	SetBkMode(dc, TRANSPARENT);
	int pad = Scale(16);

	// Kopf: Reiter mit Symbol und Namen; gewählter Reiter in Akzentfarbe, Zahl Neuer als roter Punkt am Symbol
	for (int id = H_TAB_PHONE; id <= H_TAB_LOG; id++) {
		const RECT *t = AreaRect(id);
		if (!t)
			continue;
		bool sel = id == TabId(g_reiter);
		if (g_hover == id && !sel)
			Fill(dc, { t->left + Scale(2), t->top, t->right - Scale(2), t->bottom }, kKeyHover, Scale(8));
		COLORREF c = sel ? kAccent : g_hover == id ? kText : kSub;
		RECT g = { t->left, t->top + Scale(4), t->right, t->top + Scale(28) };
		std::wstring label = TabLabel(id);
		if (label.empty())   // nur Symbol (Einstellungen, Protokoll): mittig
			g = *t;
		Text(dc, TabGlyph(id), g, g_fTabIcon, c, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
		if (!label.empty())
			Text(dc, label, { t->left, t->top + Scale(28), t->right, t->bottom - Scale(2) }, g_fTabKlein, c,
			     DT_SINGLELINE | DT_VCENTER | DT_CENTER | DT_END_ELLIPSIS);
		if (int n = TabZahl(id); n > 0) {
			std::wstring z = n > 99 ? L"99+" : std::to_wstring(n);
			SelectObject(dc, g_fBadge);
			SIZE zs{};
			GetTextExtentPoint32W(dc, z.c_str(), (int)z.size(), &zs);
			int bh = Scale(14), bw = std::max<int>(bh, zs.cx + Scale(8));
			int bx = (t->left + t->right) / 2 + Scale(6), by = g.top - Scale(1);
			RECT b = { bx, by, bx + bw, by + bh };
			Fill(dc, b, kRed, bh);
			Text(dc, z, b, g_fBadge, RGB(255, 255, 255), DT_SINGLELINE | DT_VCENTER | DT_CENTER);
		}
	}
	if (g_reiter != Reiter::Telefon) {   // Rest zeichnet der Bereich; hier nur eine Linie unter der Leiste
		Fill(dc, { 0, KopfH() - 1, rc.right, KopfH() }, kLine);
		BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
		SelectObject(dc, oldFont);
		SelectObject(dc, oldBmp);
		DeleteObject(bmp);
		DeleteDC(dc);
		EndPaint(h, &ps);
		return;
	}

	// Eingabe: Akzentlinie, Löschen-Taste
	Fill(dc, g_editLine, GetFocus() == g_edit ? kAccent : kLine);
	if (const RECT *b = AreaRect(H_BACK)) {
		if (g_hover == H_BACK)
			Fill(dc, *b, kKeyHover, Scale(6));
		Text(dc, L"\xE750", *b, g_fIcon, kSub, DT_SINGLELINE | DT_VCENTER | DT_CENTER);   // Backspace
	}

	// Tasten
	for (int i = 0; i < 12; i++) {
		const RECT *r = AreaRect(H_KEY0 + i);
		if (!r)
			continue;
		if (g_down == H_KEY0 + i)
			Fill(dc, *r, kKeyDown, Scale(8));
		else if (g_hover == H_KEY0 + i)
			Fill(dc, *r, kKeyHover, Scale(8));
		RECT d = *r, l = *r;
		d.bottom = r->top + (r->bottom - r->top) * 62 / 100;
		l.top = d.bottom;
		wchar_t digit[2] = { (wchar_t)kKeys[i], 0 };
		Text(dc, digit, d, g_fDigit, kAccent, DT_SINGLELINE | DT_CENTER | DT_BOTTOM);
		Text(dc, kLetters[i], l, g_fLetters, kSub, DT_SINGLELINE | DT_CENTER | DT_TOP);
	}

	// Anruf-Knopf
	CallBtn st = CallButtonState();
	const RECT *cr = AreaRect(H_CALL), *mr = AreaRect(H_MENU);
	if (cr) {
		bool enabled = st != CallBtn::Disabled;
		bool videoOk = mr && st == CallBtn::Call;   // Videoanruf nur mit eingegebener Nummer
		COLORREF bg = !enabled ? kDisabled : st == CallBtn::Hangup ? kRed : kAccent;
		COLORREF bgHover = st == CallBtn::Hangup ? kRedHover : kAccentHover;
		RECT all = { cr->left, cr->top, mr ? mr->right : cr->right, cr->bottom };
		Fill(dc, all, bg, Scale(8));
		if (enabled && g_hover == H_CALL)
			Fill(dc, { cr->left, cr->top, cr->right, cr->bottom }, bgHover, Scale(8));
		if (videoOk && g_hover == H_MENU)
			Fill(dc, *mr, bgHover, Scale(8));
		COLORREF fg = enabled ? RGB(255, 255, 255) : kDisabledText;
		std::wstring label = st == CallBtn::Hangup ? T(L"Auflegen") : st == CallBtn::Redial ? T(L"Wahlwiederholung") : T(L"Anruf");
		const wchar_t *glyph = st == CallBtn::Hangup ? L"\xE778" : L"\xE717";   // HangUp / Phone
		// Symbol + Text mittig
		SelectObject(dc, g_fButton);
		SIZE ts;
		GetTextExtentPoint32W(dc, label.c_str(), (int)label.size(), &ts);
		int gw = Scale(22), total = gw + ts.cx;
		int x0 = cr->left + (cr->right - cr->left - total) / 2;
		Text(dc, glyph, { x0, cr->top, x0 + gw, cr->bottom }, g_fIcon, fg, DT_SINGLELINE | DT_VCENTER | DT_LEFT);
		Text(dc, label, { x0 + gw, cr->top, cr->right, cr->bottom }, g_fButton, fg, DT_SINGLELINE | DT_VCENTER | DT_LEFT);
		if (mr && st != CallBtn::Hangup) {
			RECT sep = { mr->left, mr->top + Scale(8), mr->left + 1, mr->bottom - Scale(8) };
			Fill(dc, sep, enabled ? kAccentLine : kDisabledText);
			Text(dc, L"\xE714", *mr, g_fIcon, videoOk ? RGB(255, 255, 255) : kDisabledText,
			     DT_SINGLELINE | DT_VCENTER | DT_CENTER);   // Video (Kamera)
		}
		// Eigene Nummer und Status
		std::wstring own = g_settings.extensionNumber.empty() ? T(L"Keine Nebenstelle eingerichtet")
		                                                      : TF(L"Eigene Nummer: {0}", { W(g_settings.extensionNumber) });
		RECT o = { pad, cr->bottom + Scale(14), CW() - pad, cr->bottom + Scale(34) };
		Text(dc, own, o, g_fSmall, kSub, DT_SINGLELINE | DT_CENTER | DT_END_ELLIPSIS);
		std::wstring status = InCall() ? T(L"Im Gespräch – Tasten senden DTMF")
		                    : DeskInCall() ? T(L"Tischtelefon im Gespräch – Tasten gehen ans Telefon")
		                    : g_settings.deskMode && DeskActive() ? TF(L"Wählt über das Tischtelefon · {0}", { W(g_sip.StatusText()) })
		                                                          : W(g_sip.StatusText());
		RegState reg = g_sip.reg();
		COLORREF dot = reg == RegState::Ok ? RGB(19, 161, 14) : reg == RegState::Failed ? kRed : RGB(234, 163, 0);
		RECT s = { pad + Scale(14), o.bottom, CW() - pad, o.bottom + Scale(20) };
		SelectObject(dc, g_fSmall);
		SIZE ss;
		GetTextExtentPoint32W(dc, status.c_str(), (int)status.size(), &ss);
		int sw = std::min<int>(ss.cx, s.right - s.left);
		int sx = (CW() - sw - Scale(14)) / 2;
		RECT dr = { sx, s.top + Scale(6), sx + Scale(8), s.top + Scale(14) };
		Fill(dc, dr, dot, Scale(8));
		Text(dc, status, { sx + Scale(14), s.top, sx + Scale(14) + sw, s.bottom }, g_fSmall, kSub, DT_SINGLELINE | DT_END_ELLIPSIS);
	}

	// Voicemail (umrandet)
	if (const RECT *v = AreaRect(H_VOICEMAIL)) {
		Fill(dc, *v, g_hover == H_VOICEMAIL ? kKeyHover : RGB(255, 255, 255), Scale(6));
		HPEN pen = CreatePen(PS_SOLID, 1, kLine);
		HGDIOBJ op = SelectObject(dc, pen), ob = SelectObject(dc, GetStockObject(NULL_BRUSH));
		RoundRect(dc, v->left, v->top, v->right, v->bottom, Scale(6), Scale(6));
		SelectObject(dc, op);
		SelectObject(dc, ob);
		DeleteObject(pen);
		Text(dc, L"Voicemail", *v, g_fButton, kText, DT_SINGLELINE | DT_VCENTER | DT_CENTER);
	}

	BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
	SelectObject(dc, oldFont);
	SelectObject(dc, oldBmp);
	DeleteObject(bmp);
	DeleteDC(dc);
	EndPaint(h, &ps);
}

void Refresh()
{
	if (!g_pad)
		return;
	Layout();
	InvalidateRect(g_pad, nullptr, FALSE);
}

void Insert(const wchar_t *t)
{
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
	SendMessageW(g_edit, EM_REPLACESEL, FALSE, (LPARAM)t);
}

void Key(char k)
{
	wchar_t buf[2] = { (wchar_t)k, 0 };
	Insert(buf);
	if (InCall())
		g_sip.SendDtmf(k);
	else if (DeskInCall())
		DeskDigits(std::string(1, k));
}

void Dial(bool video)
{
	std::string n = EditText();
	if (NormalizeNumber(n).empty()) {
		n = RedialNumber();
		SetWindowTextW(g_edit, W(n).c_str());
		if (n.empty())
			return;
	}
	if (!g_sip.PlaceCall(n, video).empty())
		SetWindowTextW(g_edit, L"");
	Refresh();
}

void CallOrHangup()
{
	if (!InCall() && DeskInCall()) {
		DeskHangup();
		return;
	}
	if (InCall()) {
		for (auto &c : g_sip.calls())
			if (c.answered() && !c.heldLocal) {
				g_sip.Hangup(c.id);
				break;
			}
		return;
	}
	Dial(false);
}

void Backspace()
{
	int len = GetWindowTextLengthW(g_edit);
	if (len) {
		SendMessageW(g_edit, EM_SETSEL, len - 1, len);
		SendMessageW(g_edit, EM_REPLACESEL, FALSE, (LPARAM)L"");
	}
}

void Click(int id)
{
	switch (id) {
	case H_TAB_PHONE: ReiterZurueck(); return;
	case H_TAB_HISTORY: ShowHistory(); return;
	case H_TAB_MEDIA: ShowMedia(); return;
	case H_TAB_KOLLEGEN: ShowKollegen(); return;
	case H_TAB_CHAT: ShowChat(); return;
	case H_TAB_SETTINGS: ShowSettings(); return;
	case H_TAB_LOG: ShowLog(); return;
	case H_BACK: Backspace(); break;
	case H_CALL: if (CallButtonState() != CallBtn::Disabled) CallOrHangup(); break;
	case H_MENU: if (CallButtonState() == CallBtn::Call) Dial(true); break;   // Videoanruf
	case H_VOICEMAIL:
		if (!g_settings.voicemailNumber.empty())
			g_sip.PlaceCall(g_settings.voicemailNumber);
		break;
	default:
		if (id >= H_KEY0 && id < H_KEY0 + 12)
			Key(kKeys[id - H_KEY0]);
	}
	SetFocus(g_edit);
	Refresh();
}

// Ziffern im Eingabefeld: im Gespräch auch als DTMF senden; Änderungen färben den Anruf-Knopf um
WNDPROC g_editProc = nullptr;
LRESULT CALLBACK EditProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	if (msg == WM_CHAR && wp < 128 && wp && strchr(kKeys, (char)wp)) {
		if (InCall())
			g_sip.SendDtmf((char)wp);
		else if (DeskInCall())
			DeskDigits(std::string(1, (char)wp));
	}
	if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS)
		InvalidateRect(g_pad, &g_editLine, FALSE);
	return CallWindowProcW(g_editProc, h, msg, wp, lp);
}

bool LongPressKey(int id)
{
	return !InCall() && !DeskInCall() &&(id == H_KEY0 + 9 /* * */ || id == H_KEY0 + 10 /* 0 */);
}

LRESULT CALLBACK PadProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_PAINT:
		Paint(h);
		return 0;
	case WM_ERASEBKGND:
		return 1;
	case WM_CTLCOLOREDIT: {
		static HBRUSH bg = CreateSolidBrush(kBg);
		SetBkColor((HDC)wp, kBg);
		SetTextColor((HDC)wp, kText);
		return (LRESULT)bg;
	}
	case WM_COMMAND: {
		int id = LOWORD(wp);
		// Enter/Esc schickt IsDialogMessage ans Hauptfenster: im Bereich gelten sie dem Modul
		// (Enter = Standardknopf, Esc = zurück zum Reiter „Telefon“)
		if ((id == IDOK || id == IDCANCEL) && g_bereich && lp == 0) {
			SendMessageW(g_bereich, WM_COMMAND, wp, lp);
			return 0;
		}
		// Enter auf einem Knopf im Bereich: IsDialogMessage meldet ihn hier, er gehört seinem Elternfenster
		if (lp && GetParent((HWND)lp) != h) {
			SendMessageW(GetParent((HWND)lp), WM_COMMAND, wp, lp);
			return 0;
		}
		if (id == IDOK) { if (CallButtonState() != CallBtn::Disabled) CallOrHangup(); return 0; }
		if (id == IDCANCEL) { ShowWindow(h, SW_MINIMIZE); return 0; }
		if (id == ID_EDIT && HIWORD(wp) == EN_CHANGE) { Refresh(); return 0; }
		break;
	}
	case WM_MOUSEMOVE: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		int hov = HitTest(p);
		if (hov != g_hover) {
			g_hover = hov;
			InvalidateRect(h, nullptr, FALSE);
		}
		TRACKMOUSEEVENT t{ sizeof(t), TME_LEAVE, h, 0 };
		TrackMouseEvent(&t);
		return 0;
	}
	case WM_MOUSELEAVE:
		g_hover = H_NONE;
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_LBUTTONDOWN:
	case WM_LBUTTONDBLCLK: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		g_down = HitTest(p);
		g_longDone = false;
		if (g_down != H_NONE)
			SetCapture(h);
		if (LongPressKey(g_down))
			SetTimer(h, TIMER_LONG, 600, nullptr);
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	}
	case WM_TIMER:
		if (wp == TIMER_LONG) {
			KillTimer(h, TIMER_LONG);
			if (LongPressKey(g_down)) {
				Insert(L"+");
				g_longDone = true;
				Refresh();
			}
			return 0;
		}
		break;
	case WM_LBUTTONUP: {
		KillTimer(h, TIMER_LONG);
		// Erst merken: ReleaseCapture schickt WM_CAPTURECHANGED, das g_down zurücksetzt
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		int id = HitTest(p), down = g_down;
		g_down = H_NONE;
		ReleaseCapture();
		if (id == down && id != H_NONE && !g_longDone)
			Click(id);
		else
			SetFocus(g_edit);
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	}
	case WM_CAPTURECHANGED:
		KillTimer(h, TIMER_LONG);
		if (g_down != H_NONE) {
			g_down = H_NONE;
			InvalidateRect(h, nullptr, FALSE);
		}
		return 0;
	case WM_DPICHANGED: {
		auto *r = (RECT *)lp;
		SetWindowPos(h, nullptr, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE);
		MakeFonts();
		SendMessageW(g_edit, WM_SETFONT, (WPARAM)g_fEdit, TRUE);
		Refresh();
		return 0;
	}
	case WM_SIZE:
		if (wp != SIZE_MINIMIZED)
			Refresh();   // Reiterleiste hängt von der Breite ab
		BereichAnordnen();
		return 0;
	case WM_GETMINMAXINFO: {
		if (!g_pad)
			break;
		const Groesse &g = kGroesse[(int)g_reiter];
		SIZE s = RahmenGroesse(Scale(g.minW), Scale(g.minH));
		((MINMAXINFO *)lp)->ptMinTrackSize = { s.cx, s.cy };
		return 0;
	}
	case WM_EXITSIZEMOVE:
		GroesseMerken();
		return 0;
	case WM_CLOSE:   // Taskleisten-Knopf bleibt: nur minimieren
		ShowWindow(h, SW_MINIMIZE);
		return 0;
	case WM_ACTIVATE:
		if (LOWORD(wp) == WA_INACTIVE) {
			HWND f = GetFocus();
			if (g_bereich && f && IsChild(g_bereich, f))
				g_fokus = f;   // beim nächsten Aktivieren dorthin zurück
			break;
		}
		if (!HIWORD(wp)) {   // nicht minimiert
			MediaRefresh(false);   // Zahl neuer Nachrichten im Reiter
			Refresh();
			if (g_bereich) {
				BereichFokus();
				SendMessageW(g_bereich, WM_REITER_AKTIV, 0, 0);
			} else {
				SetFocus(g_edit);
			}
			return 0;
		}
		break;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.style = CS_DBLCLKS;
	wc.lpfnWndProc = PadProc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"TelriseDialpad";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	RegisterClassExW(&wc);

	GroessenLaden();
	int dpi = (int)GetDpiForSystem();
	RECT r = { 0, 0, MulDiv(g_groesse[0].cx, dpi, 96), MulDiv(g_groesse[0].cy, dpi, 96) };   // Reiter „Telefon“
	DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN;
	AdjustWindowRectExForDpi(&r, style, FALSE, WS_EX_CONTROLPARENT, dpi);
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	int w = r.right - r.left, hgt = r.bottom - r.top;
	g_pad = CreateWindowExW(WS_EX_CONTROLPARENT | WS_EX_APPWINDOW, wc.lpszClassName,
	                        L"Telrise Softphone – Build " TEXT(TELRISE_BUILD_NUMBER), style,
	                        wa.right - w - MulDiv(24, dpi, 96), wa.bottom - hgt - MulDiv(190, dpi, 96), w, hgt, nullptr,
	                        nullptr, g_app.inst, nullptr);
	DWORD corner = 2;   // DWMWCP_ROUND (Windows 11)
	DwmSetWindowAttribute(g_pad, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &corner, sizeof(corner));
	MakeFonts();
	g_edit = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL, 0, 0, 10, 10, g_pad,
	                         (HMENU)ID_EDIT, g_app.inst, nullptr);
	SendMessageW(g_edit, WM_SETFONT, (WPARAM)g_fEdit, TRUE);
	SendMessageW(g_edit, EM_SETCUEBANNER, TRUE, (LPARAM)T(L"Nummer oder Adresse eingeben"));
	g_editProc = (WNDPROC)SetWindowLongPtrW(g_edit, GWLP_WNDPROC, (LONG_PTR)EditProc);
	Layout();
}

} // namespace

HWND ReiterHost()
{
	if (!g_pad)
		Create();
	return g_pad;
}

HWND ReiterBereichErzeugen(const wchar_t *klasse, WNDPROC proc)
{
	HWND host = ReiterHost();
	WNDCLASSEXW wc{ sizeof(wc) };
	if (!GetClassInfoExW(g_app.inst, klasse, &wc)) {
		wc = { sizeof(wc) };
		wc.lpfnWndProc = proc;
		wc.hInstance = g_app.inst;
		wc.lpszClassName = klasse;
		wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
		wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
		RegisterClassExW(&wc);
	}
	RECT rc;
	GetClientRect(host, &rc);
	return CreateWindowExW(WS_EX_CONTROLPARENT, klasse, L"", WS_CHILD | WS_CLIPCHILDREN | WS_CLIPSIBLINGS, 0, KopfH(),
	                       rc.right, std::max<int>(rc.bottom - KopfH(), Scale(100)), host, nullptr, g_app.inst, nullptr);
}

void ReiterZeigen(Reiter r, HWND bereich)
{
	ReiterHost();
	if (r == Reiter::Telefon)
		bereich = nullptr;
	if (g_bereich && g_bereich != bereich)
		ShowWindow(g_bereich, SW_HIDE);
	if (g_bereich != bereich)
		g_fokus = nullptr;
	bool wechsel = r != g_reiter;
	g_reiter = r;
	g_bereich = bereich;
	g_hover = H_NONE;
	ShowWindow(g_edit, r == Reiter::Telefon ? SW_SHOW : SW_HIDE);
	if (IsIconic(g_pad))
		ShowWindow(g_pad, SW_RESTORE);
	if (wechsel || !IsWindowVisible(g_pad))
		FensterAnpassen();
	ShowWindow(g_pad, IsZoomed(g_pad) ? SW_SHOW : SW_SHOWNORMAL);   // SW_SHOWNORMAL höbe die Maximierung auf
	BereichAnordnen();
	Refresh();
	SetForegroundWindow(g_pad);
	if (g_bereich) {
		BereichFokus();
		SendMessageW(g_bereich, WM_REITER_AKTIV, 0, 0);
	} else {
		SetFocus(g_edit);
	}
}

void ReiterNeuZeichnen() { Refresh(); }

void ReiterZurueck() { ReiterZeigen(Reiter::Telefon, nullptr); }

bool ReiterVorn(Reiter r)
{
	return g_pad && g_reiter == r && !IsIconic(g_pad) && IsWindowVisible(g_pad) && GetForegroundWindow() == g_pad;
}

void ShowDialpad(const std::string &number)
{
	ReiterZurueck();
	if (!number.empty())
		SetWindowTextW(g_edit, W(number).c_str());
	Refresh();
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
}

// Beim Start: Fenster mit Taskleisten-Knopf, bei Autostart nur minimiert
void ShowDialpadAtStart(bool minimized)
{
	if (!g_pad)
		Create();
	Refresh();
	if (minimized)
		ShowWindow(g_pad, SW_SHOWMINNOACTIVE);
	else
		ShowDialpad();
}

void DialpadOnCallsChanged()
{
	if (g_pad && IsWindowVisible(g_pad))
		Refresh();
}
