// ui_log.cpp – Protokollfenster (letzte Zeilen inkl. SIP-Nachrichten); die Datei liegt in %APPDATA%\Telrise Softphone.
#include "app.h"
#include "sprache.h"
#include <shellapi.h>

std::vector<std::string> LogSnapshot(unsigned long *seq);   // app.cpp

namespace {

HWND g_win = nullptr, g_edit = nullptr;
unsigned long g_shown = (unsigned long)-1;
enum { ID_OPEN = 10 };

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

void Refresh()
{
	unsigned long seq = 0;
	std::vector<std::string> lines = LogSnapshot(&seq);
	if (seq == g_shown)
		return;
	g_shown = seq;
	std::string all;
	for (auto &l : lines) {
		std::string x;
		for (char c : l) {
			if (c == '\n') x += "\r\n";
			else if (c != '\r') x += c;
		}
		all += x + "\r\n";
	}
	SetWindowTextW(g_edit, W(all).c_str());
	int len = GetWindowTextLengthW(g_edit);
	SendMessageW(g_edit, EM_SETSEL, len, len);
	SendMessageW(g_edit, EM_SCROLLCARET, 0, 0);
}

void LayoutWin()
{
	RECT rc;
	GetClientRect(g_win, &rc);
	int pad = S(8), bh = S(28);
	MoveWindow(g_edit, 0, 0, rc.right, rc.bottom - bh - 2 * pad, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_OPEN), pad, rc.bottom - bh - pad, S(160), bh, TRUE);
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_SIZE: LayoutWin(); return 0;
	case WM_TIMER: Refresh(); return 0;
	case WM_COMMAND:
		if (LOWORD(wp) == ID_OPEN) {
			ShellExecuteW(nullptr, L"open", g_app.dataDir.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
			return 0;
		}
		if (LOWORD(wp) == IDCANCEL) { ReiterZurueck(); return 0; }
		break;
	case WM_SHOWWINDOW:
		if (wp) {
			g_shown = (unsigned long)-1;
			Refresh();
			SetTimer(h, 1, 1000, nullptr);
			PostMessageW(g_edit, EM_SCROLLCARET, 0, 0);   // erst sichtbar und in voller Größe scrollt das Feld ans Ende
		}
		else KillTimer(h, 1);
		break;
	case WM_CLOSE:   // Esc im mehrzeiligen Feld schickt WM_CLOSE ans Elternfenster; nie zerstören
		ReiterZurueck();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

} // namespace

void ShowLog()
{
	if (!g_win) {
		g_win = ReiterBereichErzeugen(L"TelriseLog", Proc);   // Reiter „Protokoll“ im Hauptfenster
		g_edit = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | WS_HSCROLL | ES_MULTILINE |
		                         ES_READONLY | ES_AUTOVSCROLL | ES_AUTOHSCROLL, 0, 0, 10, 10, g_win, nullptr, g_app.inst, nullptr);
		SendMessageW(g_edit, EM_SETLIMITTEXT, 0, 0);
		CreateWindowExW(0, L"BUTTON", T(L"Ordner öffnen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, 10, 10, g_win,
		                (HMENU)ID_OPEN, g_app.inst, nullptr);
		SetDialogFont(g_win);
		HFONT mono = CreateFontW(-MulDiv(9, (int)GetDpiForSystem(), 72), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
		                         CLEARTYPE_QUALITY, FIXED_PITCH, L"Consolas");
		SendMessageW(g_edit, WM_SETFONT, (WPARAM)mono, TRUE);
		LayoutWin();
	}
	ReiterZeigen(Reiter::Protokoll, g_win);
}
