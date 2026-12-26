// ui_video.cpp – Videofenster mit Anruf-Leiste (wie Videofenster und Leiste am Mac).
// Oben eine Leiste mit Name, Dauer und den Knöpfen des Anruf-Fensters (Stumm, Halten, Aufnahme, Video, Teilen,
// Tasten, Vollbild, Auflegen); darunter das Bild der Gegenstelle, eigenes Bild klein unten rechts (gespiegelt,
// geteilter Bildschirm nicht). Solange das Fenster offen ist, ersetzt es das Anruf-Fenster unten rechts.
// Beim Bildschirm teilen schrumpft es zu einer schmalen Leiste oben in der Mitte (Bild aufklappbar) und ist von
// der Aufnahme ausgenommen (taucht im geteilten Bild nicht auf). Schwebt über anderen Fenstern.
// Öffnet sich mit dem ersten Bild der Gegenstelle; Schließen blendet es für dieses Gespräch aus (dann wieder das
// Anruf-Fenster, „Mehr …“ → Videofenster holt es zurück).
//
// Die Bilder kommen aus dem Kamera- bzw. baresip-Thread (telrisesip_video_h). Dort nur nach BGRA wandeln und unter
// einer Sperre ablegen; gezeichnet wird im Hauptthread (höchstens eine Nachricht unterwegs).
#include "app.h"
#include "features.h"
#include "markieren.h"
#include "settings.h"
#include "sip.h"
#include "telrisesip.h"
#include "sprache.h"
#include <dwmapi.h>
#include <windowsx.h>
#include <algorithm>
#include <atomic>
#include <ctime>
#include <mutex>
#include <objidl.h>
// gdiplus.h braucht min/max, die NOMINMAX abschaltet
namespace Gdiplus { using std::min; using std::max; }
#include <gdiplus.h>

#ifndef WDA_EXCLUDEFROMCAPTURE
#define WDA_EXCLUDEFROMCAPTURE 0x00000011
#endif

namespace {

struct Image {
	std::vector<uint32_t> px;   // BGRA, oben nach unten
	int w = 0, h = 0;
	DWORD time = 0;             // GetTickCount beim letzten Bild
};

std::mutex g_mx;
Image g_remote, g_local;
std::atomic<bool> g_posted{ false };

HWND g_win = nullptr;
std::string g_callId;           // Gespräch, zu dem das Fenster gehört
std::string g_dismissed;        // für dieses Gespräch vom Benutzer geschlossen
bool g_full = false;            // Vollbild
bool g_compact = false;         // schmale Leiste oben (beim Teilen)
bool g_expanded = false;        // in der schmalen Leiste: Bild aufgeklappt
WINDOWPLACEMENT g_place{ sizeof(g_place) };
LONG_PTR g_style = 0;

enum { B_MUTE = 1, B_HOLD, B_REC, B_VIDEO, B_SHARE, B_KEYS, B_EXPAND, B_FULL, B_HANGUP,
       B_POINTER, B_MARK, B_TIME, B_UNDO, B_CLEAR, B_MARKEND, B_TOOL = 40, B_COLOR = 50 };
struct Button {
	int id;
	const wchar_t *glyph;   // Segoe MDL2 Assets
	std::wstring help;      // erscheint beim Darüberfahren in der zweiten Zeile
	COLORREF color;
	bool enabled;
	RECT rc;
	std::wstring text;      // breiter Knopf mit Text neben dem Zeichen
};
std::vector<Button> g_buttons;
int g_hover = 0;

const COLORREF kGray = RGB(78, 80, 86), kRed = RGB(222, 60, 60), kOrange = RGB(230, 140, 20), kBlue = RGB(40, 110, 220),
               kBar = RGB(36, 37, 41), kDisabled = RGB(55, 56, 60);

inline uint8_t Clamp(int v) { return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v); }

// NV12 (BT.601, eingeschränkter Bereich) -> BGRA; step 2 = halbe Größe (Vorschau)
void Convert(const telrisesip_frame *f, Image &img, int step)
{
	int w = (int)f->width / step, h = (int)f->height / step;
	img.px.resize((size_t)w * h);
	img.w = w;
	img.h = h;
	for (int r = 0; r < h; r++) {
		const uint8_t *y = f->y + (size_t)(r * step) * f->y_stride;
		const uint8_t *uv = f->uv + (size_t)((r * step) / 2) * f->uv_stride;
		uint32_t *o = img.px.data() + (size_t)r * w;
		for (int c = 0; c < w; c++) {
			int x = c * step;
			int cy = 298 * (y[x] - 16);
			int d = uv[(x & ~1)] - 128, e = uv[(x & ~1) + 1] - 128;
			uint8_t R = Clamp((cy + 409 * e + 128) >> 8);
			uint8_t G = Clamp((cy - 100 * d - 208 * e + 128) >> 8);
			uint8_t B = Clamp((cy + 516 * d + 128) >> 8);
			o[c] = (uint32_t)B | ((uint32_t)G << 8) | ((uint32_t)R << 16);
		}
	}
	img.time = GetTickCount();
}

const Call *VideoCall()
{
	for (auto &c : g_sip.calls())
		if (c.answered() && c.video && !c.heldLocal)
			return &c;
	return nullptr;
}

int Scale(int v) { return MulDiv(v, g_win ? (int)GetDpiForWindow(g_win) : (int)GetDpiForSystem(), 96); }
int BarH() { return Scale(58); }
// Zweite Zeile mit den Werkzeugen, solange markiert wird
int TopH() { return BarH() + (g_compact && MarkierenAktiv() ? Scale(44) : 0); }
int CompactW() { return Scale(710); }
int CompactVideoH() { return CompactW() * 9 / 16; }

std::string NumberOf(const std::string &uri)
{
	std::string u = uri;
	for (const char *p : { "sips:", "sip:", "tel:" })
		if (u.rfind(p, 0) == 0)
			u = u.substr(strlen(p));
	u = u.substr(0, u.find(';'));
	size_t at = u.find('@');
	if (at == std::string::npos)
		return u;
	std::string user = u.substr(0, at);
	return !user.empty() && user.find_first_not_of("+0123456789*#") == std::string::npos ? user : u;
}

std::wstring TimeText(int s) { return s ? TF(L"{0} Sekunden", { std::to_wstring(s) }) : std::wstring(T(L"Dauerhaft")); }

// Werkzeuge zum Markieren: Art, Farbe, Dauer, zurück, alles weg, beenden
void LayoutTools(int width)
{
	const MarkierEinstellungen &e = MarkierenEinstellungen();
	const struct { const wchar_t *glyph, *help; } tools[] = { { L"\xE76D", T(L"Stift") }, { L"\xE7E6", T(L"Textmarker") },
	                                                          { L"\xE8AD", T(L"Pfeil") }, { L"\xE739", T(L"Rahmen") } };
	std::vector<Button> row;
	for (int i = 0; i < 4; i++)
		row.push_back({ B_TOOL + i, tools[i].glyph, tools[i].help, (int)e.werkzeug == i ? kBlue : kGray, true, {} });
	for (int i = 0; i < kMarkierFarben; i++)
		row.push_back({ B_COLOR + i, e.farbe == i ? L"\xE73E" : L"", T(L"Farbe"), MarkierFarben()[i], true, {} });
	row.push_back({ B_TIME, e.sekunden ? L"\xE916" : L"\xE718", T(L"Wie lange neue Markierungen stehen bleiben"), kGray, true, {},
	                TimeText(e.sekunden) });
	bool any = MarkierenVorhanden();
	row.push_back({ B_UNDO, L"\xE7A7", T(L"Letzte Markierung entfernen"), kGray, any, {} });
	row.push_back({ B_CLEAR, L"\xE74D", T(L"Alle Markierungen entfernen"), kGray, any, {} });
	row.push_back({ B_MARKEND, L"\xE711", T(L"Markieren beenden (Esc)"), kGray, true, {} });
	int d = Scale(32), gap = Scale(6), group = Scale(14), wide = Scale(140);
	auto space = [&](int id) { return id == B_TOOL + 3 || id == B_COLOR + kMarkierFarben - 1 || id == B_TIME ? group : gap; };
	int total = 0;
	for (auto &b : row)
		total += (b.text.empty() ? d : wide) + (b.id == B_MARKEND ? 0 : space(b.id));
	int x = (width - total) / 2, y = BarH() + Scale(2);
	for (auto &b : row) {
		int w = b.text.empty() ? d : wide;
		b.rc = { x, y, x + w, y + d };
		x += w + space(b.id);
		g_buttons.push_back(b);
	}
}

void Layout()
{
	g_buttons.clear();
	const Call *c = g_sip.find(g_callId);
	bool muted = g_sip.muted(), held = c && c->heldLocal, video = c && c->video;
	bool sharing = c && g_sip.screenCall() == c->id;
	const RecState &rec = RecordingState();
	g_buttons.push_back({ B_MUTE, muted ? L"\xE74F" : L"\xE720", muted ? T(L"Mikrofon wieder einschalten") : T(L"Stummschalten"),
	                      muted ? kOrange : kGray, true, {} });
	g_buttons.push_back({ B_HOLD, held ? L"\xE768" : L"\xE769", held ? T(L"Fortsetzen") : T(L"Halten"), held ? kOrange : kGray,
	                      true, {} });
	if (rec.source != RecSource::None)
		g_buttons.push_back({ B_REC, L"\xE7C8", rec.on ? T(L"Aufnahme beenden") : T(L"Aufnahme starten"), rec.on ? kRed : kGray,
		                      !rec.busy, {} });
	g_buttons.push_back({ B_VIDEO, L"\xE714", video ? T(L"Video ausschalten") : T(L"Video einschalten"), video ? kGray : kOrange,
	                      true, {} });
	g_buttons.push_back({ B_SHARE, L"\xE7F4", sharing ? T(L"Anderen Bildschirm / anderes Fenster teilen oder Teilen beenden")
	                                                  : video ? T(L"Bildschirm oder Fenster teilen")
	                                                          : T(L"Bildschirm teilen (nur mit eingeschaltetem Video)"),
	                      sharing ? kBlue : kGray, video, {} });
	if (sharing && g_compact) {
		bool z = MarkierenEinstellungen().zeiger, m = MarkierenAktiv();
		g_buttons.push_back({ B_POINTER, L"\xE7C9", z ? T(L"Mauszeiger nicht mehr hervorheben") : T(L"Mauszeiger für die Gegenseite hervorheben"),
		                      z ? kBlue : kGray, true, {} });
		g_buttons.push_back({ B_MARK, L"\xE70F", m ? T(L"Markieren beenden (Esc)") : T(L"Auf dem geteilten Bild markieren"),
		                      m ? kBlue : kGray, true, {} });
	}
	g_buttons.push_back({ B_KEYS, L"\xE75F", T(L"Wähltastatur (Tonwahl)"), kGray, true, {} });
	if (g_compact)
		g_buttons.push_back({ B_EXPAND, g_expanded ? L"\xE70E" : L"\xE70D", g_expanded ? T(L"Bild einklappen") : T(L"Bild ausklappen"),
		                      kGray, true, {} });
	else
		g_buttons.push_back({ B_FULL, g_full ? L"\xE73F" : L"\xE740", g_full ? T(L"Vollbild beenden (Esc)") : T(L"Vollbild (F11)"),
		                      kGray, true, {} });
	g_buttons.push_back({ B_HANGUP, L"\xE778", T(L"Auflegen"), kRed, true, {} });

	RECT rc;
	GetClientRect(g_win, &rc);
	int d = Scale(38), gap = Scale(6), n = (int)g_buttons.size();
	int x = rc.right - Scale(12) - n * d - (n - 1) * gap, y = (BarH() - d) / 2;
	for (auto &b : g_buttons) {
		b.rc = { x, y, x + d, y + d };
		x += d + gap;
	}
	if (TopH() > BarH())
		LayoutTools(rc.right);
}

void DrawImage(HDC dc, const Image &img, RECT dst, bool mirror)
{
	if (img.px.empty())
		return;
	BITMAPINFO bi{};
	bi.bmiHeader.biSize = sizeof(bi.bmiHeader);
	bi.bmiHeader.biWidth = img.w;
	bi.bmiHeader.biHeight = -img.h;   // oben nach unten
	bi.bmiHeader.biPlanes = 1;
	bi.bmiHeader.biBitCount = 32;
	bi.bmiHeader.biCompression = BI_RGB;
	int dw = dst.right - dst.left, dh = dst.bottom - dst.top;
	SetStretchBltMode(dc, HALFTONE);
	SetBrushOrgEx(dc, 0, 0, nullptr);
	// Spiegeln selbst: StretchDIBits mit negativer Breite stellt Bilder „oben nach unten“ zusätzlich auf den Kopf
	const void *px = img.px.data();
	static std::vector<uint32_t> mirrored;
	if (mirror) {
		mirrored.resize((size_t)img.w * img.h);
		const uint32_t *src = (const uint32_t *)img.px.data();
		for (int y = 0; y < img.h; y++) {
			const uint32_t *s = src + (size_t)y * img.w;
			uint32_t *d = mirrored.data() + (size_t)y * img.w;
			for (int x = 0; x < img.w; x++)
				d[x] = s[img.w - 1 - x];
		}
		px = mirrored.data();
	}
	StretchDIBits(dc, dst.left, dst.top, dw, dh, 0, 0, img.w, img.h, px, &bi, DIB_RGB_COLORS, SRCCOPY);
}

// Seitenverhältnis erhalten, im Rechteck zentriert
RECT Fit(int w, int h, RECT box)
{
	int bw = box.right - box.left, bh = box.bottom - box.top;
	if (w <= 0 || h <= 0 || bw <= 0 || bh <= 0)
		return box;
	int dw = bw, dh = (int)((long long)bw * h / w);
	if (dh > bh) {
		dh = bh;
		dw = (int)((long long)bh * w / h);
	}
	int x = box.left + (bw - dw) / 2, y = box.top + (bh - dh) / 2;
	return { x, y, x + dw, y + dh };
}

// Kreise und abgerundete Flächen mit GDI+ (geglättete Kanten; GDI zeichnet sie gezackt)
void FillRound(HDC dc, RECT r, COLORREF col, int radius, bool ellipse = false)
{
	using namespace Gdiplus;
	static ULONG_PTR token = 0;
	if (!token) {
		GdiplusStartupInput in;
		GdiplusStartup(&token, &in, nullptr);
	}
	Graphics g(dc);
	g.SetSmoothingMode(SmoothingModeAntiAlias);
	g.SetPixelOffsetMode(PixelOffsetModeHalf);
	SolidBrush br(Color(255, GetRValue(col), GetGValue(col), GetBValue(col)));
	REAL x = (REAL)r.left, y = (REAL)r.top, w = (REAL)(r.right - r.left), h = (REAL)(r.bottom - r.top);
	if (ellipse) {
		g.FillEllipse(&br, x, y, w, h);
	} else if (radius <= 0) {
		g.FillRectangle(&br, x, y, w, h);
	} else {
		REAL d = (REAL)radius;
		GraphicsPath p;
		p.AddArc(x, y, d, d, 180, 90);
		p.AddArc(x + w - d, y, d, d, 270, 90);
		p.AddArc(x + w - d, y + h - d, d, d, 0, 90);
		p.AddArc(x, y + h - d, d, d, 90, 90);
		p.CloseFigure();
		g.FillPath(&br, &p);
	}
}

std::wstring Subtitle(const Call *c)
{
	if (g_hover)
		for (auto &b : g_buttons)
			if (b.id == g_hover)
				return b.help;
	std::wstring s;
	if (c && c->established) {
		long d = (long)(time(nullptr) - c->established);
		wchar_t b[32];
		swprintf_s(b, L"%ld:%02ld", d / 60, d % 60);
		s = b;
	}
	auto add = [&](const wchar_t *t) { s += (s.empty() ? L"" : L" · ") + std::wstring(t); };
	if (c && g_sip.screenCall() == c->id) add(T(L"Bildschirm wird geteilt"));
	if (c && c->heldLocal) add(T(L"Gehalten"));
	else if (c && c->heldRemote) add(T(L"Gegenstelle hält"));
	if (g_sip.muted()) add(T(L"Stummgeschaltet"));
	if (RecordingState().on) add(T(L"Aufnahme"));
	if (c && !c->video) add(T(L"Video aus"));
	std::wstring codec = c && c->established ? CodecText(c->info, c->video) : L"";
	if (!codec.empty()) add(codec.c_str());
	return s;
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
	FillRect(dc, &rc, (HBRUSH)GetStockObject(BLACK_BRUSH));
	SetBkMode(dc, TRANSPARENT);
	int dpi = (int)GetDpiForWindow(h);
	HFONT fTitle = CreateFontW(-MulDiv(11, dpi, 72), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HFONT fSub = CreateFontW(-MulDiv(9, dpi, 72), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HFONT fIcon = CreateFontW(-MulDiv(12, dpi, 72), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe MDL2 Assets");
	HGDIOBJ oldFont = SelectObject(dc, fSub);

	// Bildbereich unter der Leiste
	RECT area = { 0, TopH(), rc.right, rc.bottom };
	DWORD now = GetTickCount();
	if (area.bottom - area.top > Scale(40)) {
		std::lock_guard<std::mutex> l(g_mx);
		bool remoteLive = !g_remote.px.empty() && now - g_remote.time < 3000;
		if (remoteLive) {
			DrawImage(dc, g_remote, Fit(g_remote.w, g_remote.h, area), false);
		} else {
			SetTextColor(dc, RGB(200, 200, 200));
			RECT t = area;
			const Call *c = g_sip.find(g_callId);
			DrawTextW(dc, c && !c->video ? T(L"Video ist aus") : T(L"Warte auf das Bild der Gegenstelle …"), -1, &t,
			          DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_NOPREFIX);
		}
		if (!g_local.px.empty() && now - g_local.time < 3000) {
			int pw = std::max(Scale(110), (int)((area.right - area.left) / 4));
			int ph = (int)((long long)pw * g_local.h / std::max(1, g_local.w));
			int m = Scale(12);
			RECT p = { area.right - m - pw, area.bottom - m - ph, area.right - m, area.bottom - m };
			HBRUSH frame = CreateSolidBrush(RGB(90, 90, 96));
			RECT fr = { p.left - 1, p.top - 1, p.right + 1, p.bottom + 1 };
			FrameRect(dc, &fr, frame);
			DeleteObject(frame);
			DrawImage(dc, g_local, p, g_sip.screenCall().empty());   // geteilter Bildschirm ungespiegelt
		}
	}

	// Leiste
	RECT bar = { 0, 0, rc.right, TopH() };
	if (g_compact)
		FillRound(dc, bar, kBar, Scale(14));
	else
		FillRect(dc, &bar, (HBRUSH)GetStockObject(BLACK_BRUSH)), FillRound(dc, bar, kBar, 0);
	const Call *c = g_sip.find(g_callId);
	int left = Scale(16), right = g_buttons.empty() ? rc.right : g_buttons.front().rc.left - Scale(10);
	RECT dot = { left, BarH() / 2 - Scale(4), left + Scale(8), BarH() / 2 + Scale(4) };
	FillRound(dc, dot, c && c->heldLocal ? kOrange : RGB(19, 161, 14), 0, true);
	left += Scale(16);
	std::wstring title;
	if (c) {
		std::string num = NumberOf(c->remoteURI), name = c->name;
		ContactMatch m;
		if ((name.empty() || name == num) && ContactLookup(num, m))
			name = m.name;
		title = W(name.empty() ? num : name);
	}
	SelectObject(dc, fTitle);
	SetTextColor(dc, RGB(255, 255, 255));
	RECT tr = { left, Scale(9), right, BarH() / 2 + Scale(2) };
	DrawTextW(dc, title.c_str(), -1, &tr, DT_SINGLELINE | DT_BOTTOM | DT_END_ELLIPSIS | DT_NOPREFIX);
	SelectObject(dc, fSub);
	SetTextColor(dc, RGB(175, 178, 186));
	std::wstring sub = Subtitle(c);
	RECT sr = { left, BarH() / 2 + Scale(3), right, BarH() - Scale(6) };
	DrawTextW(dc, sub.c_str(), -1, &sr, DT_SINGLELINE | DT_TOP | DT_END_ELLIPSIS | DT_NOPREFIX);

	SelectObject(dc, fIcon);
	for (auto &b : g_buttons) {
		COLORREF col = b.enabled ? b.color : kDisabled;
		if (b.enabled && b.id == g_hover)
			col = RGB(std::min(255, GetRValue(col) + 28), std::min(255, GetGValue(col) + 28), std::min(255, GetBValue(col) + 28));
		FillRound(dc, b.rc, col, b.rc.bottom - b.rc.top, b.text.empty());
		SetTextColor(dc, b.enabled ? RGB(255, 255, 255) : RGB(120, 122, 128));
		RECT ir = b.rc;
		if (!b.text.empty()) {
			ir.right = ir.left + (b.rc.bottom - b.rc.top);
			RECT txt = { ir.right, b.rc.top, b.rc.right - Scale(8), b.rc.bottom };
			SelectObject(dc, fSub);
			DrawTextW(dc, b.text.c_str(), -1, &txt, DT_SINGLELINE | DT_LEFT | DT_VCENTER | DT_END_ELLIPSIS | DT_NOPREFIX);
			SelectObject(dc, fIcon);
		}
		DrawTextW(dc, b.glyph, -1, &ir, DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_NOPREFIX);
	}

	BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
	SelectObject(dc, oldFont);
	DeleteObject(fTitle);
	DeleteObject(fSub);
	DeleteObject(fIcon);
	SelectObject(dc, oldBmp);
	DeleteObject(bmp);
	DeleteDC(dc);
	EndPaint(h, &ps);
}

void SetFull(bool on)
{
	if (on == g_full || g_compact)
		return;
	g_full = on;
	if (on) {
		GetWindowPlacement(g_win, &g_place);
		g_style = GetWindowLongPtrW(g_win, GWL_STYLE);
		MONITORINFO mi{ sizeof(mi) };
		GetMonitorInfoW(MonitorFromWindow(g_win, MONITOR_DEFAULTTONEAREST), &mi);
		SetWindowLongPtrW(g_win, GWL_STYLE, (g_style & ~WS_OVERLAPPEDWINDOW) | WS_POPUP);
		SetWindowPos(g_win, HWND_TOP, mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right - mi.rcMonitor.left,
		             mi.rcMonitor.bottom - mi.rcMonitor.top, SWP_FRAMECHANGED | SWP_NOOWNERZORDER);
	} else {
		SetWindowLongPtrW(g_win, GWL_STYLE, g_style);
		SetWindowPlacement(g_win, &g_place);
		SetWindowPos(g_win, nullptr, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED);
	}
	Layout();
	InvalidateRect(g_win, nullptr, FALSE);
}

// Schmale Leiste oben in der Mitte (beim Teilen) bzw. zurück zum normalen Fenster
void PlaceCompact()
{
	MONITORINFO mi{ sizeof(mi) };
	GetMonitorInfoW(MonitorFromWindow(g_win, MONITOR_DEFAULTTONEAREST), &mi);
	int w = CompactW(), h = TopH() + (g_expanded ? CompactVideoH() : 0);
	RECT wr;
	GetWindowRect(g_win, &wr);
	// Nach dem Verschieben durch den Benutzer die Lage behalten, sonst oben mittig
	int x = mi.rcWork.left + (mi.rcWork.right - mi.rcWork.left - w) / 2, y = mi.rcWork.top + Scale(8);
	static bool placed = false;
	if (placed && wr.right - wr.left == w) {
		x = wr.left;
		y = wr.top;
	}
	placed = true;
	SetWindowPos(g_win, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_FRAMECHANGED);
	// abgerundete Ecken unter Windows 11
	DWORD pref = 2;   // DWMWCP_ROUND
	DwmSetWindowAttribute(g_win, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &pref, sizeof(pref));
}

void SetCompact(bool on)
{
	if (on == g_compact)
		return;
	if (on) {
		SetFull(false);
		GetWindowPlacement(g_win, &g_place);
		g_style = GetWindowLongPtrW(g_win, GWL_STYLE);
		g_compact = true;
		g_expanded = false;
		SetWindowLongPtrW(g_win, GWL_STYLE, (g_style & ~WS_OVERLAPPEDWINDOW) | WS_POPUP);
		PlaceCompact();
	} else {
		g_compact = false;
		SetWindowLongPtrW(g_win, GWL_STYLE, g_style);
		SetWindowPlacement(g_win, &g_place);
		SetWindowPos(g_win, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED);
	}
	Layout();
	InvalidateRect(g_win, nullptr, FALSE);
}

void UpdateMode()
{
	if (!g_win || !IsWindowVisible(g_win))
		return;
	const Call *c = g_sip.find(g_callId);
	SetCompact(c && g_sip.screenCall() == c->id);
}

void TimeMenu()
{
	static const int secs[] = { 0, 2, 3, 5, 10, 15, 30, 60 };
	MarkierEinstellungen e = MarkierenEinstellungen();
	POINT pt{};
	for (auto &b : g_buttons)
		if (b.id == B_TIME)
			pt = { b.rc.left, b.rc.bottom + Scale(4) };
	ClientToScreen(g_win, &pt);
	HMENU m = CreatePopupMenu();
	for (int i = 0; i < (int)(sizeof(secs) / sizeof(secs[0])); i++)
		AppendMenuW(m, MF_STRING | (secs[i] == e.sekunden ? MF_CHECKED : 0), (UINT_PTR)i + 1, TimeText(secs[i]).c_str());
	SetForegroundWindow(g_win);
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_NONOTIFY | TPM_LEFTBUTTON, pt.x, pt.y, 0, g_win, nullptr);
	DestroyMenu(m);
	if (cmd) {
		e = MarkierenEinstellungen();
		e.sekunden = secs[cmd - 1];
		MarkierenEinstellen(e);
	}
}

void Click(int id)
{
	if (id >= B_TOOL) {
		MarkierEinstellungen e = MarkierenEinstellungen();
		if (id >= B_COLOR)
			e.farbe = id - B_COLOR;
		else
			e.werkzeug = (Werkzeug)(id - B_TOOL);
		MarkierenEinstellen(e);
		VideoLeisteNeu();
		return;
	}
	const Call *c = g_sip.find(g_callId);
	if (!c)
		return;
	std::string cid = c->id;
	switch (id) {
	case B_MUTE: g_sip.SetMuted(!g_sip.muted()); break;
	case B_HOLD: g_sip.SetHeld(cid, !c->heldLocal); break;
	case B_REC: RecordingToggle(); break;
	case B_VIDEO: g_sip.SetVideo(cid, !c->video); break;
	case B_SHARE:
		for (auto &b : g_buttons)
			if (b.id == B_SHARE) {
				POINT pt = { b.rc.left, b.rc.bottom + Scale(4) };
				ClientToScreen(g_win, &pt);
				CallShareMenu(cid, pt);
			}
		break;
	case B_POINTER: {
		MarkierEinstellungen e = MarkierenEinstellungen();
		e.zeiger = !e.zeiger;
		MarkierenEinstellen(e);
		break;
	}
	case B_MARK: MarkierenSetzen(!MarkierenAktiv()); break;
	case B_MARKEND: MarkierenSetzen(false); break;
	case B_TIME: TimeMenu(); break;
	case B_UNDO: MarkierenZurueck(); break;
	case B_CLEAR: MarkierenLeeren(); break;
	case B_KEYS: ShowDialpad(); break;
	case B_EXPAND:
		g_expanded = !g_expanded;
		PlaceCompact();
		break;
	case B_FULL: SetFull(!g_full); break;
	case B_HANGUP: g_sip.Hangup(cid); break;
	}
	Layout();
	InvalidateRect(g_win, nullptr, FALSE);
}

void Hide()
{
	if (!g_win)
		return;
	MarkierenSetzen(false);   // ohne Leiste ließe es sich nur mit Esc beenden
	SetCompact(false);
	SetFull(false);
	bool was = IsWindowVisible(g_win);
	ShowWindow(g_win, SW_HIDE);
	if (was)
		Log(T("Videofenster zu"));
	if (was)
		ToastUpdate();   // Anruf-Fenster übernimmt wieder
}

const Button *HitButton(POINT p)
{
	for (auto &b : g_buttons)
		if (PtInRect(&b.rc, p))
			return &b;
	return nullptr;
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_PAINT:
		Paint(h);
		return 0;
	case WM_ERASEBKGND:
		return 1;
	case WM_SIZE:
		Layout();
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_NCHITTEST: {
		// Leiste (außer den Knöpfen) zum Verschieben
		LRESULT r = DefWindowProcW(h, msg, wp, lp);
		if (r != HTCLIENT || g_full)
			return r;
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		ScreenToClient(h, &p);
		if (p.y < TopH() && !HitButton(p))
			return HTCAPTION;
		return r;
	}
	case WM_NCLBUTTONDBLCLK:
		if (g_compact)
			return 0;   // kein Maximieren der schmalen Leiste
		break;
	case WM_MOUSEMOVE: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		const Button *b = HitButton(p);
		int hov = b ? b->id : 0;
		if (hov != g_hover) {
			g_hover = hov;
			InvalidateRect(h, nullptr, FALSE);
		}
		TRACKMOUSEEVENT t{ sizeof(t), TME_LEAVE, h, 0 };
		TrackMouseEvent(&t);
		return 0;
	}
	case WM_MOUSELEAVE:
		g_hover = 0;
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_LBUTTONUP: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		if (const Button *b = HitButton(p))
			if (b->enabled)
				Click(b->id);
		return 0;
	}
	case WM_LBUTTONDBLCLK: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		if (p.y >= BarH() && !g_compact)
			SetFull(!g_full);
		return 0;
	}
	case WM_KEYDOWN:
		if (wp == VK_ESCAPE && g_full) {
			SetFull(false);
			return 0;
		}
		if (wp == VK_F11) {
			SetFull(!g_full);
			return 0;
		}
		break;
	case WM_TIMER: {
		// Dauer, „Warte auf Bild“, Aufnahme-Stand beim telrise-recorder, geteiltes Fenster noch da?
		if (const Call *c = g_sip.find(g_callId)) {
			RecordingTrack(g_settings.extensionNumber, c->id);
			g_sip.RefreshInfo(c->id);
			g_sip.CheckScreenTarget();
		}
		UpdateMode();
		Layout();
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	}
	case WM_CLOSE:
		g_dismissed = g_callId;
		Hide();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.style = CS_DBLCLKS;
	wc.lpfnWndProc = Proc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"TelriseVideo";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	RegisterClassExW(&wc);
	int dpi = (int)GetDpiForSystem();
	int w = MulDiv(720, dpi, 96), h = MulDiv(500, dpi, 96);
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	// Schwebt über anderen Fenstern (wie das Videofenster am Mac)
	g_win = CreateWindowExW(WS_EX_TOPMOST, wc.lpszClassName, L"Telrise Softphone – Video", WS_OVERLAPPEDWINDOW,
	                        wa.right - w - MulDiv(24, dpi, 96), wa.bottom - h - MulDiv(24, dpi, 96), w, h, nullptr, nullptr,
	                        g_app.inst, nullptr);
	BOOL dark = TRUE;
	DwmSetWindowAttribute(g_win, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
	// Beim Bildschirm teilen nicht im geteilten Bild (Windows 10 2004 und neuer)
	SetWindowDisplayAffinity(g_win, WDA_EXCLUDEFROMCAPTURE);
	SetTimer(g_win, 1, 1000, nullptr);
}

void Show(const Call &c)
{
	if (!g_win)
		Create();
	g_callId = c.id;
	std::wstring who = W(c.name.empty() ? NumberOf(c.remoteURI) : c.name);
	SetWindowTextW(g_win, (L"Telrise Softphone – " + who).c_str());
	Layout();
	bool wasVisible = IsWindowVisible(g_win);
	if (!wasVisible) {
		Log(TF("Videofenster auf: {0}", { c.remoteURI }));
		// beim Teilen bleibt das geteilte Fenster vorn
		bool teilt = g_sip.screenCall() == c.id;
		ShowWindow(g_win, teilt ? SW_SHOWNOACTIVATE : SW_SHOWNORMAL);
		if (!teilt)
			SetForegroundWindow(g_win);
	}
	UpdateMode();
	InvalidateRect(g_win, nullptr, FALSE);
	if (!wasVisible)
		ToastUpdate();   // Anruf-Fenster ausblenden, die Leiste übernimmt
}

// Im Hauptthread: neues Bild liegt bereit
void OnFramePosted()
{
	g_posted = false;
	const Call *c = VideoCall();
	if (!c)
		return;
	bool remote;
	{
		std::lock_guard<std::mutex> l(g_mx);
		remote = !g_remote.px.empty() && GetTickCount() - g_remote.time < 1000;
	}
	if (remote && g_dismissed != c->id && (!g_win || !IsWindowVisible(g_win)))
		Show(*c);
	if (g_win && IsWindowVisible(g_win))
		InvalidateRect(g_win, nullptr, FALSE);
}

} // namespace

// telrisesip_video_h: aus dem Kamera- bzw. baresip-Thread
void VideoOnFrame(bool remote, void *pixelBuffer, void *)
{
	auto *f = (const telrisesip_frame *)pixelBuffer;
	if (!f || !f->y || !f->uv || f->width < 2 || f->height < 2)
		return;
	{
		std::lock_guard<std::mutex> l(g_mx);
		Convert(f, remote ? g_remote : g_local, remote ? 1 : 2);
	}
	if (!g_posted.exchange(true))
		RunOnMain([] { OnFramePosted(); });
}

void VideoOnCallsChanged()
{
	const Call *c = VideoCall();
	if (!c) {
		// Gespräch ohne Video bzw. beendet: Fenster zu, alte Bilder weg
		const Call *cur = g_sip.find(g_callId);
		if (!cur || !cur->answered()) {
			Hide();
			std::lock_guard<std::mutex> l(g_mx);
			g_remote = Image();
			g_local = Image();
		} else if (g_win && IsWindowVisible(g_win)) {
			UpdateMode();
			Layout();   // „Video einschalten“ anbieten
			InvalidateRect(g_win, nullptr, FALSE);
		}
		return;
	}
	if (c->id != g_callId) {
		std::lock_guard<std::mutex> l(g_mx);
		g_remote = Image();
	}
	if (g_win && IsWindowVisible(g_win))
		Show(*c);
}

void VideoLeisteNeu()
{
	if (!g_win || !IsWindowVisible(g_win))
		return;
	if (g_compact)
		PlaceCompact();
	Layout();
	InvalidateRect(g_win, nullptr, FALSE);
}

bool VideoWindowActive(const std::string &callId)
{
	return g_win && IsWindowVisible(g_win) && g_callId == callId;
}

void ShowVideo()
{
	const Call *c = VideoCall();
	if (!c) {
		for (auto &x : g_sip.calls())
			if (x.answered() && !x.heldLocal)
				c = &x;
	}
	if (!c)
		return;
	g_dismissed.clear();
	Show(*c);
}
