// ui_toast.cpp – Anruf-Fenster unten rechts (wie CallToast.swift auf dem Mac)
//   eingehend:     Voicemail · Ablehnen · Annehmen
//   ausgehend:     Auflegen
//   im Gespräch:   Stumm · Halten · (Aufnahme) · Mehr (Tasten, Video, Bildschirm teilen) · Auflegen
//   gehalten auf einem anderen Gerät derselben Nummer: Schließen · Übernehmen
//   Tischtelefon (Modus in den Einstellungen): klingelt → Ablehnen · Annehmen, Gespräch → (Aufnahme) · Halten · Auflegen
#include "app.h"
#include "features.h"
#include "markieren.h"
#include "http.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <dwmapi.h>
#include <mmsystem.h>
#include <windowsx.h>
#include <algorithm>

std::wstring CodecText(const std::string &info, bool video)
{
	// "codec=G722/16000 menc=srtp vcodec=H265" → "G.722 · H.265 · SRTP"
	std::wstring r;
	auto wert = [&](const char *k) {
		std::string s = " " + info, key = std::string(" ") + k + "=";
		size_t p = s.find(key);
		if (p == std::string::npos) return std::string();
		p += key.size();
		std::string v = s.substr(p, s.find_first_of("/ ", p) - p);
		return v == "-" ? std::string() : v;
	};
	auto add = [&](const std::string &t) { if (!t.empty()) r += (r.empty() ? L"" : L" · ") + W(t); };
	std::string a = wert("codec"), v = video ? wert("vcodec") : "";
	add(a == "G722" ? "G.722" : a == "PCMA" ? "G.711 A" : a == "PCMU" ? "G.711 µ" : a == "opus" ? "Opus" : a);
	add(v == "H264" ? "H.264" : v == "H265" ? "H.265" : v.empty() && video ? "Video" : v);
	add(wert("menc") == "srtp" ? "SRTP" : "");
	return r;
}

namespace {

enum class Phase { None, Incoming, Outgoing, Active, Held, Desk };

struct Button {
	int id;
	std::wstring label;
	COLORREF color;
	RECT rc;
};

enum { B_VOICEMAIL = 1, B_DECLINE, B_ACCEPT, B_HANGUP, B_MUTE, B_HOLD, B_KEYS, B_CLOSE, B_TAKEOVER, B_VIDEO, B_REC, B_MORE,
       B_DESK_ANSWER, B_DESK_DECLINE, B_DESK_HOLD, B_DESK_HANGUP };

HWND g_toast = nullptr;
Phase g_phase = Phase::None;
std::string g_callId;          // Gespräch bzw. gehaltenes Gespräch (Call-ID)
std::vector<Button> g_buttons;
int g_hover = 0;
bool g_ringing = false;

const COLORREF kBg = RGB(32, 33, 36), kText = RGB(240, 240, 240), kSub = RGB(170, 172, 178);
const COLORREF kGreen = RGB(48, 176, 88), kRed = RGB(222, 60, 60), kGray = RGB(84, 86, 92), kOrange = RGB(230, 140, 30);

int Scale(int v) { return MulDiv(v, g_toast ? (int)GetDpiForWindow(g_toast) : 96, 96); }

std::string DisplayNumber(const std::string &uri)
{
	std::string u = uri;
	if (u.rfind("sip:", 0) == 0) u = u.substr(4);
	size_t semi = u.find(';');
	if (semi != std::string::npos) u = u.substr(0, semi);
	size_t at = u.find('@');
	if (at == std::string::npos)
		return u;
	std::string user = u.substr(0, at), host = u.substr(at + 1);
	bool numeric = !user.empty() && user.find_first_not_of("+0123456789*#") == std::string::npos;
	// Rufnummern ohne Domain zeigen, Adressen (name@domain) vollständig
	return numeric ? user : u;
}

const Call *CurrentCall()
{
	const auto &cs = g_sip.calls();
	for (auto &c : cs)
		if (c.incoming && !c.answered())
			return &c;
	for (auto &c : cs)
		if (c.answered() && !c.heldLocal)
			return &c;
	for (auto &c : cs)
		if (c.answered())
			return &c;
	return cs.empty() ? nullptr : &cs.front();
}

std::wstring Duration(time_t since)
{
	long s = (long)(time(nullptr) - since);
	if (s < 0) s = 0;
	wchar_t b[32];
	if (s >= 3600)
		swprintf_s(b, L"%ld:%02ld:%02ld", s / 3600, (s / 60) % 60, s % 60);
	else
		swprintf_s(b, L"%02ld:%02ld", s / 60, s % 60);
	return b;
}

std::wstring g_klingelton;   // Datei des in Telrise gewählten Tons, leer = Ton von Windows

void Ring(bool on)
{
	if (on == g_ringing)
		return;
	g_ringing = on;
	if (on) {
		std::wstring f = L"C:\\Windows\\Media\\Ring01.wav";
		if (!g_klingelton.empty() &&
		    PlaySoundW(g_klingelton.c_str(), nullptr, SND_FILENAME | SND_ASYNC | SND_LOOP | SND_NODEFAULT))
			return;
		if (!PlaySoundW(f.c_str(), nullptr, SND_FILENAME | SND_ASYNC | SND_LOOP | SND_NODEFAULT))
			PlaySoundW(L"SystemExclamation", nullptr, SND_ALIAS | SND_ASYNC);
	} else {
		PlaySoundW(nullptr, nullptr, 0);
	}
}

void Layout()
{
	RECT rc;
	GetClientRect(g_toast, &rc);
	int pad = Scale(14), h = Scale(36), gap = Scale(8);
	int n = (int)g_buttons.size();
	if (!n)
		return;
	int w = (rc.right - 2 * pad - (n - 1) * gap) / n;
	int y = rc.bottom - pad - h;
	for (int i = 0; i < n; i++) {
		int x = pad + i * (w + gap);
		g_buttons[i].rc = { x, y, x + w, y + h };
	}
}

bool DeskShown()
{
	if (!DeskActive())
		return false;
	DeskState s = DeskGetStatus().state;
	return s == DeskState::Ringing || s == DeskState::Dialing || s == DeskState::Busy || !DeskPendingDial().empty();
}

// Name zur Nummer aus den Kontakten, wenn die Gegenstelle keinen schickt
std::string NameFor(const std::string &name, const std::string &num, std::string *label)
{
	if (!name.empty() && name != num)
		return name;
	ContactMatch m;
	if (ContactLookup(num, m)) {
		if (label) *label = m.label;
		return m.name;
	}
	return name;
}

void Place()
{
	int n = (int)g_buttons.size();
	int w = std::max(Scale(380), Scale(28) + n * Scale(84) + (n - 1) * Scale(8)), h = Scale(150);
	RECT wa;
	SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
	int m = Scale(16);
	SetWindowPos(g_toast, HWND_TOPMOST, wa.right - w - m, wa.bottom - h - m, w, h, SWP_NOACTIVATE);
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
	HBRUSH bg = CreateSolidBrush(kBg);
	FillRect(dc, &rc, bg);
	DeleteObject(bg);
	SetBkMode(dc, TRANSPARENT);

	int dpi = (int)GetDpiForWindow(h);
	HFONT big = CreateFontW(-MulDiv(15, dpi, 72), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HFONT fontSmall = CreateFontW(-MulDiv(10, dpi, 72), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
	HFONT btn = CreateFontW(-MulDiv(10, dpi, 72), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");

	std::wstring title, sub, extra;
	const Call *c = g_phase == Phase::Held ? nullptr : g_sip.find(g_callId);
	if (c) {
		std::string num = DisplayNumber(c->remoteURI), label;
		std::string name = NameFor(c->name, num, &label);
		title = W(name.empty() ? num : name);
		std::wstring n2 = name.empty() ? L"" : W(num) + (label.empty() ? L"" : L" (" + W(label) + L")") + L" · ";
		switch (g_phase) {
		case Phase::Incoming: sub = n2 + T(L"Eingehender Anruf"); break;
		case Phase::Outgoing:
			sub = n2 + (c->state == CallState::Ringing ? T(L"Klingelt …") : c->state == CallState::Early ? T(L"Verbindung …") : T(L"Wählt …"));
			break;
		default: {
			sub = n2 + Duration(c->established ? c->established : c->created);
			std::wstring codec = CodecText(c->info, c->video);
			if (!codec.empty()) sub += L" · " + codec;
			if (c->heldLocal) sub += L" · " + std::wstring(T(L"Gehalten"));
			else if (c->heldRemote) sub += L" · " + std::wstring(T(L"Gegenstelle hält"));
			if (g_sip.muted()) sub += L" · " + std::wstring(T(L"Stummgeschaltet"));
			if (RecordingState().on) sub += L" · " + std::wstring(T(L"Aufnahme"));
			if (g_sip.screenCall() == c->id) sub += L" · " + std::wstring(T(L"Bildschirm geteilt"));
		}
		}
		size_t others = g_sip.calls().size() - 1;
		if (others)
			extra = others == 1 ? std::wstring(T(L"+1 weiteres Gespräch")) : TF(L"+{0} weitere Gespräche", { std::to_wstring(others) });
	} else if (g_phase == Phase::Held) {
		for (auto &hc : g_sip.heldOnLine())
			if (hc.callId == g_callId) {
				std::string num = DisplayNumber(hc.remoteURI);
				title = W(hc.remoteName.empty() ? num : hc.remoteName);
				sub = (hc.remoteName.empty() ? L"" : W(num) + L" · ") + TF(L"Gehalten auf {0}", { W(hc.holder.empty() ? T("anderem Gerät") : hc.holder) });
			}
	} else if (g_phase == Phase::Desk) {
		const DeskStatus &ds = DeskGetStatus();
		std::string num = !ds.remoteNumber.empty() ? ds.remoteNumber : DeskPendingDial(), label;
		std::string name = num.empty() ? ds.remoteName : NameFor(ds.remoteName, num, &label);
		title = W(!name.empty() ? name : !num.empty() ? num : TF("Tischtelefon {0}", { g_settings.deskPhoneExtension }));
		std::wstring state = ds.state == DeskState::Unknown || ds.state == DeskState::Idle ? T(L"Wählt …") : DeskStateLabel(ds.state);
		sub = (!name.empty() && !num.empty() ? W(num) + L" · " : L"") + state + L" · " + T(L"Tischtelefon");
		if (RecordingState().on) sub += L" · " + std::wstring(T(L"Aufnahme"));
		if (!DeskLastResult().empty() && DeskLastResult().find(": OK") == std::string::npos)
			extra = W(DeskLastResult());
	}

	int pad = Scale(14);
	RECT r = { pad, pad, rc.right - pad, pad + Scale(26) };
	SelectObject(dc, big);
	SetTextColor(dc, kText);
	DrawTextW(dc, title.c_str(), -1, &r, DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
	r = { pad, pad + Scale(28), rc.right - pad, pad + Scale(48) };
	SelectObject(dc, fontSmall);
	SetTextColor(dc, kSub);
	DrawTextW(dc, sub.c_str(), -1, &r, DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
	if (!extra.empty()) {
		r = { pad, pad + Scale(48), rc.right - pad, pad + Scale(66) };
		DrawTextW(dc, extra.c_str(), -1, &r, DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
	}

	SelectObject(dc, btn);
	for (auto &b : g_buttons) {
		COLORREF col = b.color;
		if (b.id == g_hover)
			col = RGB(std::min(255, GetRValue(col) + 25), std::min(255, GetGValue(col) + 25), std::min(255, GetBValue(col) + 25));
		HBRUSH br = CreateSolidBrush(col);
		HPEN pen = CreatePen(PS_SOLID, 1, col);
		HGDIOBJ ob = SelectObject(dc, br), op = SelectObject(dc, pen);
		RoundRect(dc, b.rc.left, b.rc.top, b.rc.right, b.rc.bottom, Scale(18), Scale(18));
		SelectObject(dc, ob);
		SelectObject(dc, op);
		DeleteObject(br);
		DeleteObject(pen);
		SetTextColor(dc, RGB(255, 255, 255));
		RECT tr = b.rc;
		DrawTextW(dc, b.label.c_str(), -1, &tr, DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_NOPREFIX);
	}

	BitBlt(dc0, 0, 0, rc.right, rc.bottom, dc, 0, 0, SRCCOPY);
	SelectObject(dc, oldBmp);
	DeleteObject(bmp);
	DeleteDC(dc);
	DeleteObject(big);
	DeleteObject(fontSmall);
	DeleteObject(btn);
	EndPaint(h, &ps);
}

// --- Menü „Mehr“: Wähltastatur, Videofenster, Bildschirm teilen ---

struct ShareWindow {
	HWND hwnd;
	std::wstring title;
};

BOOL CALLBACK AddWindow(HWND w, LPARAM p)
{
	auto *list = (std::vector<ShareWindow> *)p;
	if (list->size() >= 25 || !IsWindowVisible(w) || GetWindow(w, GW_OWNER) ||
	    (GetWindowLongW(w, GWL_EXSTYLE) & WS_EX_TOOLWINDOW))
		return TRUE;
	DWORD cloaked = 0;
	DwmGetWindowAttribute(w, DWMWA_CLOAKED, &cloaked, sizeof(cloaked));
	DWORD pid = 0;
	GetWindowThreadProcessId(w, &pid);
	if (cloaked || pid == GetCurrentProcessId())
		return TRUE;
	wchar_t t[256];
	if (GetWindowTextW(w, t, 256) <= 0)
		return TRUE;
	list->push_back({ w, t });
	return TRUE;
}

BOOL CALLBACK AddMonitor(HMONITOR m, HDC, LPRECT, LPARAM p)
{
	MONITORINFO mi = { sizeof(mi) };
	if (GetMonitorInfoW(m, &mi)) {
		auto *l = (std::vector<RECT> *)p;
		if (mi.dwFlags & MONITORINFOF_PRIMARY)
			l->insert(l->begin(), mi.rcMonitor);   // Reihenfolge wie telrisevideo_win.cpp: Hauptbildschirm zuerst
		else
			l->push_back(mi.rcMonitor);
	}
	return TRUE;
}

// Fenster teilen und nach vorn holen (wie am Mac). Minimiert: vorher wiederherstellen, sonst gäbe es nichts aufzunehmen.
// Nach vorn erst danach, weil das Teilen das Videofenster zur Leiste umbaut. Hängende Programme nicht anfassen.
void ShareWindowAndRaise(const std::string &callId, HWND w)
{
	bool ok = IsWindow(w) && !IsHungAppWindow(w);
	if (ok && IsIconic(w))
		ShowWindow(w, SW_RESTORE);
	if (g_sip.SetScreen(callId, "window:" + std::to_string((uintptr_t)w)) && ok)
		SetForegroundWindow(w);
}

// Menü „Mehr“ (Anruf-Fenster) bzw. nur die Auswahl zum Teilen (Leiste im Videofenster)
void MenuAt(const std::string &callId, POINT pt, bool shareOnly, UINT align)
{
	const Call *c = g_sip.find(callId);
	if (!c)
		return;
	enum { M_KEYS = 1, M_VIDEO, M_STOPSHARE, M_VIDEO_ON, M_VIDEO_OFF, M_MARK, M_MON = 100, M_WIN = 200 };
	HMENU m = CreatePopupMenu();
	if (!shareOnly) {
		AppendMenuW(m, MF_STRING, M_KEYS, T(L"Wähltastatur"));
		if (g_settings.videoEnabled)
			AppendMenuW(m, MF_STRING, c->video ? M_VIDEO_OFF : M_VIDEO_ON, c->video ? T(L"Video ausschalten") : T(L"Video einschalten"));
	}
	std::vector<RECT> mons;
	std::vector<ShareWindow> wins;
	if (c->video) {
		if (!shareOnly) {
			AppendMenuW(m, MF_STRING, M_VIDEO, T(L"Videofenster"));
			AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
		}
		EnumDisplayMonitors(nullptr, nullptr, AddMonitor, (LPARAM)&mons);
		EnumWindows(AddWindow, (LPARAM)&wins);
		HMENU share = shareOnly ? m : CreatePopupMenu();
		for (size_t i = 0; i < mons.size(); i++) {
			std::wstring t = TF(i == 0 ? L"Bildschirm {0} ({1}×{2}) – Hauptbildschirm" : L"Bildschirm {0} ({1}×{2})",
			                    { std::to_wstring(i + 1), std::to_wstring(mons[i].right - mons[i].left),
			                      std::to_wstring(mons[i].bottom - mons[i].top) });
			AppendMenuW(share, MF_STRING, M_MON + (UINT)i, t.c_str());
		}
		if (!wins.empty()) {
			AppendMenuW(share, MF_SEPARATOR, 0, nullptr);
			for (size_t i = 0; i < wins.size(); i++) {
				std::wstring t = wins[i].title.size() > 60 ? wins[i].title.substr(0, 60) + L"…" : wins[i].title;
				AppendMenuW(share, MF_STRING, M_WIN + (UINT)i, t.c_str());
			}
		}
		bool sharing = g_sip.screenCall() == c->id;
		if (shareOnly) {
			if (sharing) {
				AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
				AppendMenuW(m, MF_STRING, M_STOPSHARE, T(L"Teilen beenden (zurück zur Kamera)"));
			}
		} else {
			AppendMenuW(m, MF_POPUP, (UINT_PTR)share, sharing ? T(L"Anderen Bildschirm / anderes Fenster teilen") : T(L"Bildschirm teilen"));
			if (sharing)
				AppendMenuW(m, MF_STRING, M_MARK, T(L"Auf dem geteilten Bild markieren"));
			if (sharing)
				AppendMenuW(m, MF_STRING, M_STOPSHARE, T(L"Teilen beenden (zurück zur Kamera)"));
		}
	} else {
		AppendMenuW(m, MF_STRING | MF_GRAYED, 0, T(L"Bildschirm teilen (nur mit eingeschaltetem Video)"));
	}
	SetForegroundWindow(g_app.hwnd);
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | align | TPM_LEFTBUTTON | TPM_NONOTIFY, pt.x, pt.y, 0, g_app.hwnd, nullptr);
	DestroyMenu(m);
	PostMessageW(g_app.hwnd, WM_NULL, 0, 0);
	std::string id = callId;
	if (cmd == M_KEYS)
		ShowDialpad();
	else if (cmd == M_VIDEO_ON || cmd == M_VIDEO_OFF)
		g_sip.SetVideo(id, cmd == M_VIDEO_ON);
	else if (cmd == M_VIDEO)
		ShowVideo();
	else if (cmd == M_MARK) {
		ShowVideo();   // die Leiste mit den Werkzeugen
		MarkierenSetzen(true);
	} else if (cmd == M_STOPSHARE)
		g_sip.SetScreen(id, "");
	else if (cmd >= M_MON && cmd < M_MON + mons.size())
		g_sip.SetScreen(id, "monitor:" + std::to_string(cmd - M_MON));
	else if (cmd >= M_WIN && cmd < M_WIN + wins.size())
		ShareWindowAndRaise(id, wins[cmd - M_WIN].hwnd);
}

void MoreMenu()
{
	const Button *b = nullptr;
	for (auto &x : g_buttons)
		if (x.id == B_MORE) b = &x;
	POINT pt = { b ? b->rc.left : 0, b ? b->rc.top : 0 };
	ClientToScreen(g_toast, &pt);
	MenuAt(g_callId, pt, false, TPM_BOTTOMALIGN);
}

void Click(int id)
{
	std::string cid = g_callId;
	switch (id) {
	case B_REC: RecordingToggle(); break;
	case B_MORE: MoreMenu(); break;
	case B_DESK_ANSWER: DeskAnswer(); break;
	case B_DESK_DECLINE: DeskDecline(); break;
	case B_DESK_HOLD: DeskHold(); break;
	case B_DESK_HANGUP: DeskHangup(); break;
	case B_ACCEPT: g_sip.Accept(cid); break;
	case B_DECLINE: g_sip.Decline(cid, false); break;
	case B_VOICEMAIL: g_sip.Decline(cid, true); break;
	case B_HANGUP: g_sip.Hangup(cid); break;
	case B_MUTE: g_sip.SetMuted(!g_sip.muted()); break;
	case B_HOLD:
		if (const Call *c = g_sip.find(cid))
			g_sip.SetHeld(cid, !c->heldLocal);
		break;
	case B_KEYS: ShowDialpad(); break;
	case B_VIDEO: ShowVideo(); break;
	case B_CLOSE: g_sip.DismissHeld(cid); break;
	case B_TAKEOVER:
		for (auto &h : g_sip.heldOnLine())
			if (h.callId == cid) {
				HeldLineCall copy = h;
				g_sip.TakeOver(copy);
				break;
			}
		break;
	}
	ToastUpdate();
}

LRESULT CALLBACK ToastProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_PAINT:
		Paint(h);
		return 0;
	case WM_ERASEBKGND:
		return 1;
	case WM_MOUSEMOVE: {
		POINT p = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
		int hov = 0;
		for (auto &b : g_buttons)
			if (PtInRect(&b.rc, p)) hov = b.id;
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
		for (auto &b : g_buttons)
			if (PtInRect(&b.rc, p)) {
				Click(b.id);
				return 0;
			}
		return 0;
	}
	case WM_MOUSEACTIVATE:
		return MA_NOACTIVATE;
	case WM_TIMER:
		// Aufnahme-Stand beim telrise-recorder nachfragen (höchstens alle 2 s), geteiltes Fenster noch da?
		if (g_phase == Phase::Active) {
			if (const Call *c = g_sip.find(g_callId))
				RecordingTrack(g_settings.extensionNumber, c->id), g_sip.RefreshInfo(c->id);
			g_sip.CheckScreenTarget();
		} else if (g_phase == Phase::Desk && DeskGetStatus().state == DeskState::Busy) {
			RecordingTrack(g_settings.deskPhoneExtension, "");
		}
		InvalidateRect(h, nullptr, FALSE);
		return 0;
	case WM_DPICHANGED:
		Place();
		Layout();
		return 0;
	case WM_DISPLAYCHANGE:
	case WM_SETTINGCHANGE:
		if (IsWindowVisible(h)) { Place(); Layout(); }
		break;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.lpfnWndProc = ToastProc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"TelriseToast";
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	RegisterClassExW(&wc);
	g_toast = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, wc.lpszClassName, T(L"Telrise Softphone – Anruf"),
	                          WS_POPUP, 0, 0, 380, 150, nullptr, nullptr, g_app.inst, nullptr);
	DWORD corner = 2;   // DWMWCP_ROUND (Windows 11)
	DwmSetWindowAttribute(g_toast, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &corner, sizeof(corner));
	BOOL dark = TRUE;
	DwmSetWindowAttribute(g_toast, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
}

} // namespace

void KlingeltonAbgleichen(const std::string &id, const std::string &name)
{
	for (char c : id)
		if (!isxdigit((unsigned char)c))
			return;
	if (id.empty()) {
		g_klingelton.clear();
		return;
	}
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	std::wstring dir = std::wstring(tmp) + L"telrise-media";
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring file = dir + L"\\klingelton-" + W(id) + L".wav";
	if (GetFileAttributesW(file.c_str()) != INVALID_FILE_ATTRIBUTES) {
		g_klingelton = file;
		return;
	}
	RunInBackground([file, name] {
		HttpResult r = ClientAPI::Klingelton();
		bool ok = r.ok() && !r.body.empty();
		if (ok) {
			FILE *f = _wfopen(file.c_str(), L"wb");
			ok = f && fwrite(r.body.data(), 1, r.body.size(), f) == r.body.size();
			if (f) fclose(f);
			if (!ok) DeleteFileW(file.c_str());
		}
		RunOnMain([file, name, ok, r] {
			if (ok) g_klingelton = file;
			Log(ok ? TF("Klingelton: {0} übernommen", { name }) : TF("Klingelton nicht geladen: {0}", { r.error }));
		});
	});
}

void CallShareMenu(const std::string &callId, POINT screenPt)
{
	MenuAt(callId, screenPt, true, TPM_TOPALIGN);
}

void ToastUpdate()
{
	if (!g_toast)
		Create();
	Phase phase = Phase::None;
	std::string id;
	const Call *c = CurrentCall();
	if (c) {
		id = c->id;
		if (c->incoming && !c->answered()) phase = Phase::Incoming;
		else if (!c->answered()) phase = Phase::Outgoing;
		else phase = Phase::Active;
	} else if (DeskShown()) {
		phase = Phase::Desk;
		id = "desk";
	} else if (!g_sip.heldOnLine().empty()) {
		phase = Phase::Held;
		id = g_sip.heldOnLine().back().callId;
	}

	Ring(phase == Phase::Incoming);

	// Aufnahme: nur im Gespräch (Softphone) bzw. wenn das Tischtelefon telefoniert
	if (phase == Phase::Active && c)
		RecordingTrack(g_settings.extensionNumber, c->id);
	else if (phase == Phase::Desk && DeskGetStatus().state == DeskState::Busy)
		RecordingTrack(g_settings.deskPhoneExtension, "");
	else
		RecordingStop();
	const RecState &rec = RecordingState();
	bool recAvail = rec.source != RecSource::None;
	Button recBtn = { B_REC, rec.on ? T(L"● Aufnahme") : T(L"Aufnehmen"), rec.on ? kRed : kGray, {} };

	// Gespräch mit offenem Videofenster: Die Leiste oben im Videofenster übernimmt (wie die Leiste am Mac)
	if (phase == Phase::Active && c && VideoWindowActive(c->id))
		phase = Phase::None;

	if (phase == Phase::None) {
		KillTimer(g_toast, 1);
		ShowWindow(g_toast, SW_HIDE);
		g_phase = Phase::None;
		g_callId.clear();
		return;
	}
	bool changed = phase != g_phase || id != g_callId;
	size_t oldButtons = g_buttons.size();
	g_phase = phase;
	g_callId = id;
	g_buttons.clear();
	switch (phase) {
	case Phase::Incoming:
		if (!g_settings.voicemailNumber.empty())
			g_buttons.push_back({ B_VOICEMAIL, L"Voicemail", kGray, {} });
		g_buttons.push_back({ B_DECLINE, T(L"Ablehnen"), kRed, {} });
		g_buttons.push_back({ B_ACCEPT, T(L"Annehmen"), kGreen, {} });
		break;
	case Phase::Outgoing:
		g_buttons.push_back({ B_HANGUP, T(L"Auflegen"), kRed, {} });
		break;
	case Phase::Active:
		g_buttons.push_back({ B_MUTE, g_sip.muted() ? T(L"Ton an") : T(L"Stumm"), g_sip.muted() ? kOrange : kGray, {} });
		g_buttons.push_back({ B_HOLD, c && c->heldLocal ? T(L"Fortsetzen") : T(L"Halten"), c && c->heldLocal ? kOrange : kGray, {} });
		if (recAvail)
			if (g_settings.recordingAllowed) g_buttons.push_back(recBtn);
		g_buttons.push_back({ B_MORE, T(L"Mehr …"), kGray, {} });
		g_buttons.push_back({ B_HANGUP, T(L"Auflegen"), kRed, {} });
		break;
	case Phase::Desk: {
		DeskState ds = DeskGetStatus().state;
		if (ds == DeskState::Ringing) {
			g_buttons.push_back({ B_DESK_DECLINE, T(L"Ablehnen"), kRed, {} });
			g_buttons.push_back({ B_DESK_ANSWER, T(L"Annehmen"), kGreen, {} });
		} else {
			if (recAvail && ds == DeskState::Busy)
				if (g_settings.recordingAllowed) g_buttons.push_back(recBtn);
			g_buttons.push_back({ B_DESK_HOLD, T(L"Halten"), kGray, {} });
			g_buttons.push_back({ B_KEYS, T(L"Tasten"), kGray, {} });
			g_buttons.push_back({ B_DESK_HANGUP, T(L"Auflegen"), kRed, {} });
		}
		break;
	}
	case Phase::Held:
		g_buttons.push_back({ B_CLOSE, T(L"Schließen"), kGray, {} });
		g_buttons.push_back({ B_TAKEOVER, T(L"Übernehmen"), kGreen, {} });
		break;
	default:
		break;
	}
	if (!changed && IsWindowVisible(g_toast) && oldButtons != g_buttons.size())
		Place();   // Breite folgt der Zahl der Knöpfe
	if (changed || !IsWindowVisible(g_toast)) {
		Place();
		ShowWindow(g_toast, SW_SHOWNOACTIVATE);
		SetWindowPos(g_toast, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
	}
	Layout();
	SetTimer(g_toast, 1, 1000, nullptr);
	InvalidateRect(g_toast, nullptr, FALSE);
}
