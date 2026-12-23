// ui_history.cpp – Anrufliste (%APPDATA%\Telrise Softphone\history.json, die letzten 300 Gespräche).
// Doppelklick bzw. „Anrufen“ wählt die Nummer unverändert zurück, „Videoanruf“ (auch im Kontextmenü) mit Video.
#include "app.h"
#include "json.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <commctrl.h>
#include <windowsx.h>
#include <cstdio>
#include <deque>

namespace {

struct Entry {
	long long time = 0;
	bool incoming = false, missed = false;
	std::string uri, name;
	long duration = 0;
};

std::deque<Entry> g_entries;   // neueste zuerst
bool g_loaded = false;
HWND g_win = nullptr, g_list = nullptr;
enum { ID_LIST = 10, ID_CALL = 11, ID_CLEAR = 12, ID_VIDEO = 13 };

std::wstring FilePath() { return g_app.dataDir + L"\\history.json"; }

void Load()
{
	if (g_loaded)
		return;
	g_loaded = true;
	FILE *f = _wfopen(FilePath().c_str(), L"rb");
	if (!f)
		return;
	std::string text;
	char buf[8192];
	size_t n;
	while ((n = fread(buf, 1, sizeof(buf), f)) > 0)
		text.append(buf, n);
	fclose(f);
	Json j;
	if (!Json::parse(text, j))
		return;
	for (const Json &e : j.arr) {
		Entry x;
		x.time = e["time"].i();
		x.incoming = e["incoming"].truthy();
		x.missed = e["missed"].truthy();
		x.uri = e["uri"].s();
		x.name = e["name"].s();
		x.duration = (long)e["duration"].i();
		g_entries.push_back(x);
	}
}

void Save()
{
	std::string o = "[";
	for (size_t i = 0; i < g_entries.size(); i++) {
		const Entry &e = g_entries[i];
		if (i) o += ",\n";
		o += "{\"time\":" + std::to_string(e.time) + ",\"incoming\":" + (e.incoming ? "true" : "false") +
		     ",\"missed\":" + (e.missed ? "true" : "false") + ",\"uri\":" + JsonEscape(e.uri) +
		     ",\"name\":" + JsonEscape(e.name) + ",\"duration\":" + std::to_string(e.duration) + "}";
	}
	o += "]";
	std::wstring tmp = FilePath() + L".tmp";
	FILE *f = _wfopen(tmp.c_str(), L"wb");
	if (!f)
		return;
	fwrite(o.data(), 1, o.size(), f);
	fclose(f);
	MoveFileExW(tmp.c_str(), FilePath().c_str(), MOVEFILE_REPLACE_EXISTING);
}

std::string Number(const std::string &uri)
{
	std::string u = uri;
	if (u.rfind("sip:", 0) == 0) u = u.substr(4);
	size_t semi = u.find(';');
	if (semi != std::string::npos) u = u.substr(0, semi);
	size_t at = u.find('@');
	if (at == std::string::npos)
		return u;
	std::string user = u.substr(0, at);
	bool numeric = !user.empty() && user.find_first_not_of("+0123456789*#") == std::string::npos;
	return numeric ? user : u;
}

void Fill()
{
	if (!g_list)
		return;
	ListView_DeleteAllItems(g_list);
	int row = 0;
	for (const Entry &e : g_entries) {
		wchar_t when[64];
		time_t t = (time_t)e.time;
		tm lt;
		localtime_s(&lt, &t);
		wcsftime(when, 64, T(L"%d.%m.%Y %H:%M"), &lt);
		std::wstring dir = e.missed ? T(L"Verpasst") : e.incoming ? T(L"Eingehend") : T(L"Ausgehend");
		std::wstring who = W(e.name.empty() ? Number(e.uri) : e.name + " (" + Number(e.uri) + ")");
		wchar_t dur[32] = L"";
		if (e.duration > 0)
			swprintf_s(dur, L"%ld:%02ld", e.duration / 60, e.duration % 60);
		LVITEMW it{};
		it.mask = LVIF_TEXT | LVIF_PARAM;
		it.iItem = row;
		it.pszText = when;
		it.lParam = row;
		ListView_InsertItem(g_list, &it);
		ListView_SetItemText(g_list, row, 1, (LPWSTR)dir.c_str());
		ListView_SetItemText(g_list, row, 2, (LPWSTR)who.c_str());
		ListView_SetItemText(g_list, row, 3, dur);
		row++;
	}
}

void CallSelected(bool video = false)
{
	int i = ListView_GetNextItem(g_list, -1, LVNI_SELECTED);
	if (i < 0 || i >= (int)g_entries.size())
		return;
	g_sip.PlaceCall(Number(g_entries[(size_t)i].uri), video);
}

void ContextMenu(POINT pt)
{
	if (ListView_GetNextItem(g_list, -1, LVNI_SELECTED) < 0)
		return;
	HMENU m = CreatePopupMenu();
	AppendMenuW(m, MF_STRING, ID_CALL, T(L"Anrufen"));
	AppendMenuW(m, MF_STRING | (g_settings.videoEnabled ? 0 : MF_GRAYED), ID_VIDEO,
	            g_settings.videoEnabled ? T(L"Videoanruf") : T(L"Videoanruf (in den Einstellungen aus)"));
	SetMenuDefaultItem(m, ID_CALL, FALSE);
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, g_win, nullptr);
	DestroyMenu(m);
	if (cmd == ID_CALL || cmd == ID_VIDEO)
		CallSelected(cmd == ID_VIDEO);
}

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

void LayoutWin()
{
	RECT rc;
	GetClientRect(g_win, &rc);
	int pad = S(10), bh = S(30);
	MoveWindow(g_list, pad, pad, rc.right - 2 * pad, rc.bottom - 3 * pad - bh, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_CALL), rc.right - pad - S(120), rc.bottom - pad - bh, S(120), bh, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_VIDEO), rc.right - pad - S(120) - S(6) - S(120), rc.bottom - pad - bh, S(120), bh, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_CLEAR), pad, rc.bottom - pad - bh, S(120), bh, TRUE);
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_SIZE:
		LayoutWin();
		return 0;
	case WM_COMMAND:
		if (LOWORD(wp) == ID_CALL || LOWORD(wp) == IDOK) { CallSelected(); return 0; }
		if (LOWORD(wp) == ID_VIDEO) { CallSelected(true); return 0; }
		if (LOWORD(wp) == IDCANCEL) { ReiterZurueck(); return 0; }
		if (LOWORD(wp) == ID_CLEAR) {
			if (MessageBoxW(h, T(L"Anrufliste wirklich leeren?"), L"Telrise Softphone", MB_YESNO | MB_ICONQUESTION) == IDYES) {
				g_entries.clear();
				Save();
				Fill();
			}
			return 0;
		}
		break;
	case WM_NOTIFY: {
		auto *nm = (NMHDR *)lp;
		if (nm->idFrom == ID_LIST && nm->code == NM_DBLCLK) {
			CallSelected();
			return 0;
		}
		break;
	}
	case WM_CONTEXTMENU:
		if ((HWND)wp == g_list) {
			POINT pt = { GET_X_LPARAM(lp), GET_Y_LPARAM(lp) };
			if (pt.x == -1 && pt.y == -1) {   // Tastatur (Umschalt+F10)
				RECT r{};
				int i = ListView_GetNextItem(g_list, -1, LVNI_SELECTED);
				ListView_GetItemRect(g_list, i < 0 ? 0 : i, &r, LVIR_LABEL);
				pt = { r.left, r.bottom };
				ClientToScreen(g_list, &pt);
			}
			ContextMenu(pt);
			return 0;
		}
		break;
	case WM_CLOSE:   // Bereich im Hauptfenster: nie zerstören
		ReiterZurueck();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

} // namespace

void HistoryAdd(const Call &c, bool missed)
{
	Load();
	Entry e;
	e.time = (long long)c.created;
	e.incoming = c.incoming;
	e.missed = missed;
	e.uri = c.remoteURI;
	e.name = c.name;
	e.duration = c.established ? (long)(time(nullptr) - c.established) : 0;
	g_entries.push_front(e);
	while (g_entries.size() > 300)
		g_entries.pop_back();
	Save();
	Fill();
}

std::string HistoryLastNumber()
{
	Load();
	for (const Entry &e : g_entries)
		if (!e.incoming)
			return Number(e.uri);
	return "";
}

void ShowHistory()
{
	Load();
	if (!g_win) {
		g_win = ReiterBereichErzeugen(L"TelriseHistory", Proc);   // Reiter „Anrufliste“ im Hauptfenster
		g_list = CreateWindowExW(0, WC_LISTVIEWW, L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | LVS_REPORT | LVS_SINGLESEL |
		                         LVS_SHOWSELALWAYS, 0, 0, 10, 10, g_win, (HMENU)ID_LIST, g_app.inst, nullptr);
		ListView_SetExtendedListViewStyle(g_list, LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);
		const wchar_t *cols[] = { T(L"Zeit"), T(L"Richtung"), T(L"Gegenstelle"), T(L"Dauer") };
		int widths[] = { S(120), S(80), S(220), S(60) };
		for (int i = 0; i < 4; i++) {
			LVCOLUMNW col{};
			col.mask = LVCF_TEXT | LVCF_WIDTH;
			col.pszText = (LPWSTR)cols[i];
			col.cx = widths[i];
			ListView_InsertColumn(g_list, i, &col);
		}
		CreateWindowExW(0, L"BUTTON", T(L"Anrufen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON, 0, 0, 10, 10, g_win,
		                (HMENU)ID_CALL, g_app.inst, nullptr);
		HWND vb = CreateWindowExW(0, L"BUTTON", T(L"Videoanruf"), WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, 10, 10, g_win,
		                          (HMENU)ID_VIDEO, g_app.inst, nullptr);
		EnableWindow(vb, g_settings.videoEnabled);
		CreateWindowExW(0, L"BUTTON", T(L"Liste leeren"), WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, 10, 10, g_win,
		                (HMENU)ID_CLEAR, g_app.inst, nullptr);
		SetDialogFont(g_win);
		LayoutWin();
		Fill();
	}
	EnableWindow(GetDlgItem(g_win, ID_VIDEO), g_settings.videoEnabled);
	ReiterZeigen(Reiter::Anrufliste, g_win);
}
