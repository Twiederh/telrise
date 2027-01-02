// ui_lizenzen.cpp – Fenster „Open-Source-Lizenzen“ (Knopf in den Einstellungen). Den Text erzeugt tools/lizenzen.py
// (res/lizenzen.txt, in der EXE enthalten), die Lizenzen bleiben im Wortlaut englisch.
#include "app.h"
#include "../res/resource.h"
#include "sprache.h"

namespace {

HWND g_win = nullptr, g_edit = nullptr;
HFONT g_mono = nullptr;

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_SIZE:
		if (g_edit) MoveWindow(g_edit, 0, 0, LOWORD(lp), HIWORD(lp), TRUE);
		return 0;
	case WM_SETFOCUS:
		if (g_edit) SetFocus(g_edit);
		return 0;
	case WM_CTLCOLORSTATIC:   // nur lesbares Feld: weiß statt grau
		SetBkColor((HDC)wp, GetSysColor(COLOR_WINDOW));
		SetTextColor((HDC)wp, GetSysColor(COLOR_WINDOWTEXT));
		return (LRESULT)GetSysColorBrush(COLOR_WINDOW);
	case WM_DESTROY:          // auch nach Esc (das mehrzeilige Feld schickt WM_CLOSE)
		g_win = g_edit = nullptr;
		if (g_mono) DeleteObject(g_mono);
		g_mono = nullptr;
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

std::string Lizenztext()
{
	HRSRC r = FindResourceW(g_app.inst, MAKEINTRESOURCEW(IDR_LIZENZEN), RT_RCDATA);
	HGLOBAL g = r ? LoadResource(g_app.inst, r) : nullptr;
	const char *p = g ? (const char *)LockResource(g) : nullptr;
	std::string aus;
	if (!p) return aus;
	for (DWORD i = 0, n = SizeofResource(g_app.inst, r); i < n; i++) {   // Zeilenenden je nach git: immer CRLF
		if (p[i] == '\r') continue;
		if (p[i] == '\n') aus += '\r';
		aus += p[i];
	}
	return aus;
}

} // namespace

void ShowLizenzen()
{
	if (g_win) {
		ShowWindow(g_win, IsIconic(g_win) ? SW_RESTORE : SW_SHOW);
		SetForegroundWindow(g_win);
		return;
	}
	WNDCLASSEXW wc{ sizeof(wc) };
	wc.lpfnWndProc = Proc;
	wc.hInstance = g_app.inst;
	wc.lpszClassName = L"TelriseLizenzen";
	wc.hIcon = g_app.icon;
	wc.hIconSm = g_app.iconSmall;
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
	RegisterClassExW(&wc);   // beim zweiten Mal schon da
	int dpi = (int)GetDpiForSystem();
	g_win = CreateWindowExW(0, L"TelriseLizenzen", T(L"Open-Source-Lizenzen"), WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT,
	                        MulDiv(760, dpi, 96), MulDiv(600, dpi, 96), nullptr, nullptr, g_app.inst, nullptr);
	if (!g_win) return;
	RECT rc;
	GetClientRect(g_win, &rc);
	g_edit = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL,
	                         0, 0, rc.right, rc.bottom, g_win, nullptr, g_app.inst, nullptr);
	g_mono = CreateFontW(-MulDiv(9, dpi, 72), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH, L"Consolas");
	SendMessageW(g_edit, WM_SETFONT, (WPARAM)g_mono, FALSE);
	SendMessageW(g_edit, EM_SETLIMITTEXT, 0, 0);
	SetWindowTextW(g_edit, W(Lizenztext()).c_str());
	ShowWindow(g_win, SW_SHOW);
	SetForegroundWindow(g_win);
}
