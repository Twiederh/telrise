// ui_kollegen.cpp – Fenster „Kollegen“: Besetztanzeige der internen Anschlüsse (telrise /client/v1/praesenz).
// Liste mit Punkt in der Zustandsfarbe, Name, Nummer und Zustand. Doppelklick wählt, das Kontextmenü (WM_CONTEXTMENU)
// bietet Anrufen, Heranholen (nur bei „klingelt“ und wenn telrise es anbietet) und Ausblenden/Einblenden.
// Häkchen „Unsichtbar“: andere sehen „Status unbekannt“ (vom Administrator festgelegt: gesperrt).
// UI nur im Hauptthread, HTTP in Hintergrundthreads (Ergebnis per RunOnMain). Abfragen laufen nur bei sichtbarem
// Fenster: sip.cpp schickt `praesenz` im Long-Poll nur dann mit (KollegenAktiv) und lädt bei neuem Stand neu.
#include "kollegen.h"
#include "app.h"
#include "http.h"
#include "kollegen_logik.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <commctrl.h>
#include <atomic>

using namespace kollegen;

namespace {

HWND g_win = nullptr, g_list = nullptr, g_status = nullptr;
enum { ID_LIST = 10, ID_CALL = 11, ID_UNSICHTBAR = 12, ID_AUSGEBL = 13 };
enum { CMD_ANRUFEN = 1, CMD_HERANHOLEN, CMD_AUSBLENDEN };

// Hauptthread
Antwort g_antwort;                // letzte erfolgreich geladene Antwort (kollegen = volle Liste)
std::vector<size_t> g_rows;       // Zeile in der ListView -> Index in g_antwort.kollegen
std::wstring g_fehler;
bool g_geladen = false;

// aus jedem Thread
std::atomic<bool> g_aktiv{ false };
std::atomic<long long> g_stand{ -1 };
std::atomic<bool> g_laedt{ false }, g_nochmal{ false };

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

bool ZeigeAusgeblendete() { return g_win && IsDlgButtonChecked(g_win, ID_AUSGEBL) == BST_CHECKED; }

COLORREF Rgb(unsigned c) { return RGB((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF); }

int SelectedIndex()   // Index in g_antwort.kollegen, -1 ohne Auswahl
{
	int row = ListView_GetNextItem(g_list, -1, LVNI_SELECTED);
	return row >= 0 && (size_t)row < g_rows.size() ? (int)g_rows[(size_t)row] : -1;
}

void UpdateStatus()
{
	std::wstring t = g_fehler;
	if (t.empty()) {
		if (!g_geladen)
			t = T(L"Wird geladen …");
		else if (g_rows.empty())
			t = T(L"Keine Kollegen");
		else if (g_antwort.unsichtbarFest)
			t = T(L"„Unsichtbar“ ist vom Administrator festgelegt.");
	}
	SetWindowTextW(g_status, t.c_str());
}

// Liste neu füllen; die Auswahl bleibt über die Nummer erhalten
void Fill()
{
	if (!g_list)
		return;
	std::string merke;
	int sel = SelectedIndex();
	if (sel >= 0)
		merke = g_antwort.kollegen[(size_t)sel].nummer;
	SendMessageW(g_list, WM_SETREDRAW, FALSE, 0);
	ListView_DeleteAllItems(g_list);
	g_rows.clear();
	bool alle = ZeigeAusgeblendete();
	int selRow = -1;
	for (size_t i = 0; i < g_antwort.kollegen.size(); i++) {
		const Kollege &k = g_antwort.kollegen[i];
		if (k.ausgeblendet && !alle)
			continue;
		int row = (int)g_rows.size();
		g_rows.push_back(i);
		std::wstring name = W(Anzeigename(k)), nr = W(k.nummer), zu = W(ZustandText(k));
		LVITEMW it{};
		it.mask = LVIF_TEXT;
		it.iItem = row;
		it.pszText = (LPWSTR)L"●";
		ListView_InsertItem(g_list, &it);
		ListView_SetItemText(g_list, row, 1, (LPWSTR)name.c_str());
		ListView_SetItemText(g_list, row, 2, (LPWSTR)nr.c_str());
		ListView_SetItemText(g_list, row, 3, (LPWSTR)zu.c_str());
		if (!merke.empty() && k.nummer == merke)
			selRow = row;
	}
	if (selRow >= 0)
		ListView_SetItemState(g_list, selRow, LVIS_SELECTED | LVIS_FOCUSED, LVIS_SELECTED | LVIS_FOCUSED);
	SendMessageW(g_list, WM_SETREDRAW, TRUE, 0);
	InvalidateRect(g_list, nullptr, TRUE);
	CheckDlgButton(g_win, ID_UNSICHTBAR, g_antwort.unsichtbar ? BST_CHECKED : BST_UNCHECKED);
	EnableWindow(GetDlgItem(g_win, ID_UNSICHTBAR), g_geladen && !g_antwort.unsichtbarFest);
	UpdateStatus();
}

// Hauptthread: Ergebnis eines Ladevorgangs. Bei Fehler bleibt die alte Liste stehen.
void Uebernehmen(const Antwort &a, bool ok, const std::string &fehler)
{
	if (!g_win)
		return;
	if (ok) {
		g_antwort = a;
		g_geladen = true;
		g_fehler.clear();
	} else {
		g_fehler = W(fehler);
	}
	Fill();
}

void LadenThread()
{
	for (;;) {
		HttpResult r = ClientAPI::Praesenz();
		Antwort a;
		bool ok = r.ok() && ParseAntwort(r.body, a);
		std::string err;
		if (!ok) {
			err = r.error.empty() ? T("Antwort von telrise nicht lesbar") : r.error;
			Log(TF("Kollegen: {0}", { err }));
		} else {
			g_stand = a.stand;   // nur nach Erfolg: sonst gilt ein Stand, den wir nie gesehen haben
		}
		RunOnMain([a, ok, err] { Uebernehmen(a, ok, err); });
		g_laedt = false;
		// Anforderung, die während des Ladens kam, nachholen – aber nur, wenn nicht schon ein anderer Lauf startete
		if (!g_nochmal.exchange(false) || g_laedt.exchange(true))
			return;
	}
}

void Anrufen(int idx)
{
	if (idx < 0)
		return;
	g_sip.PlaceCall(g_antwort.kollegen[(size_t)idx].nummer);
}

void Heranholen(int idx)
{
	if (idx < 0 || !KannHeranholen(g_antwort, g_antwort.kollegen[(size_t)idx]))
		return;
	g_sip.PlaceCall(HeranholenNummer(g_antwort.kollegen[(size_t)idx]));
}

// Fehler eines Schreibvorgangs anzeigen und den Serverstand wieder laden (macht die Änderung rückgängig)
void SchreibenFehlgeschlagen(const std::string &fehler)
{
	g_fehler = W(fehler);
	if (g_win) {
		CheckDlgButton(g_win, ID_UNSICHTBAR, g_antwort.unsichtbar ? BST_CHECKED : BST_UNCHECKED);
		UpdateStatus();
	}
	KollegenLaden();
}

void SetUnsichtbarAnfordern(bool an)
{
	if (g_antwort.unsichtbarFest)
		return;
	g_antwort.unsichtbar = an;   // sofort anzeigen; bei Fehler (z. B. 409) holt SchreibenFehlgeschlagen den Stand zurück
	RunInBackground([an] {
		HttpResult r = ClientAPI::SetUnsichtbar(an);
		std::string err = r.ok() ? "" : (r.error.empty() ? T("Unsichtbar: Fehler") : r.error);
		Log(TF("Kollegen: unsichtbar {0}{1}", { (an ? T("an") : T("aus")), (r.ok() ? "" : " – " + err) }));
		RunOnMain([an, ok = r.ok(), err] {
			if (ok) {
				g_fehler.clear();
				KollegenLaden();
			} else {
				// lokalen Wert zurücknehmen, bis der Server-Stand da ist
				g_antwort.unsichtbar = !an;
				SchreibenFehlgeschlagen(err);
			}
		});
	});
}

void AusblendenAnfordern(int idx, bool aus)
{
	if (idx < 0)
		return;
	std::vector<Kollege> neu = g_antwort.kollegen;
	neu[(size_t)idx].ausgeblendet = aus;
	g_antwort.kollegen = neu;   // sofort anzeigen
	Fill();
	std::string body = AuswahlJson(SettingsCopy().extensionNumber, neu);
	RunInBackground([body] {
		HttpResult r = ClientAPI::SetAuswahl(body);
		std::string err = r.ok() ? "" : (r.error.empty() ? T("Auswahl nicht gespeichert") : r.error);
		if (!r.ok())
			Log(TF("Kollegen: {0}", { err }));
		RunOnMain([ok = r.ok(), err] {
			if (ok) {
				g_fehler.clear();
				KollegenLaden();
			} else {
				SchreibenFehlgeschlagen(err);
			}
		});
	});
}

void ContextMenu(LPARAM lp)
{
	static bool open = false;   // nicht verschachtelt öffnen
	if (open)
		return;
	int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
	int row = -1;
	if (lp == (LPARAM)-1) {   // Tastatur: ausgewählte Zeile
		row = ListView_GetNextItem(g_list, -1, LVNI_SELECTED);
		RECT rc{};
		if (row >= 0 && ListView_GetItemRect(g_list, row, &rc, LVIR_BOUNDS)) {
			POINT p{ rc.left + S(20), rc.bottom };
			ClientToScreen(g_list, &p);
			x = p.x;
			y = p.y;
		} else {
			POINT p{ 0, 0 };
			ClientToScreen(g_list, &p);
			x = p.x;
			y = p.y;
		}
	} else {
		LVHITTESTINFO ht{};
		ht.pt = { x, y };
		ScreenToClient(g_list, &ht.pt);
		row = ListView_HitTest(g_list, &ht);
		if (row >= 0)
			ListView_SetItemState(g_list, row, LVIS_SELECTED | LVIS_FOCUSED, LVIS_SELECTED | LVIS_FOCUSED);
	}
	if (row < 0 || (size_t)row >= g_rows.size())
		return;
	int idx = (int)g_rows[(size_t)row];
	const Kollege k = g_antwort.kollegen[(size_t)idx];   // Kopie: das Menü lässt Nachrichten durch, die die Liste ersetzen
	struct Guard { Guard() { open = true; } ~Guard() { open = false; } } guard;
	HMENU m = CreatePopupMenu();
	AppendMenuW(m, MF_STRING, CMD_ANRUFEN, T(L"Anrufen"));
	if (KannHeranholen(g_antwort, k))
		AppendMenuW(m, MF_STRING, CMD_HERANHOLEN, T(L"Heranholen"));
	AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
	AppendMenuW(m, MF_STRING, CMD_AUSBLENDEN, k.ausgeblendet ? T(L"Einblenden") : T(L"Ausblenden"));
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY, x, y, 0, g_win, nullptr);
	DestroyMenu(m);
	PostMessageW(g_win, WM_NULL, 0, 0);
	// Die Liste kann sich während des Menüs geändert haben: Nummer wieder suchen
	int now = -1;
	for (size_t i = 0; i < g_antwort.kollegen.size(); i++)
		if (g_antwort.kollegen[i].nummer == k.nummer)
			now = (int)i;
	if (now < 0)
		return;
	switch (cmd) {
	case CMD_ANRUFEN: Anrufen(now); break;
	case CMD_HERANHOLEN: Heranholen(now); break;
	case CMD_AUSBLENDEN: AusblendenAnfordern(now, !g_antwort.kollegen[(size_t)now].ausgeblendet); break;
	}
}

void LayoutWin()
{
	if (!g_win || !g_list || !g_status)   // WM_SIZE kommt schon während CreateWindowEx
		return;
	RECT rc;
	GetClientRect(g_win, &rc);
	int pad = S(10), bh = S(28), sh = S(20);
	int listH = rc.bottom - 4 * pad - bh - sh;
	if (listH < S(60))
		listH = S(60);
	MoveWindow(g_list, pad, pad, rc.right - 2 * pad, listH, TRUE);
	int y = pad + listH + pad;
	MoveWindow(GetDlgItem(g_win, ID_UNSICHTBAR), pad, y, S(110), bh, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_AUSGEBL), pad + S(120), y, S(190), bh, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_CALL), rc.right - pad - S(110), y, S(110), bh, TRUE);
	MoveWindow(g_status, pad, y + bh + pad, rc.right - 2 * pad, sh, TRUE);
}

void SetAktiv(bool an)
{
	bool vorher = g_aktiv.exchange(an);
	if (an && !vorher)
		KollegenLaden();
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_SIZE:
		LayoutWin();
		SetAktiv(wp != SIZE_MINIMIZED && IsWindowVisible(h));
		return 0;
	case WM_SHOWWINDOW:
		SetAktiv(wp != FALSE);
		break;
	case WM_COMMAND:
		switch (LOWORD(wp)) {
		case ID_CALL:
		case IDOK: Anrufen(SelectedIndex()); return 0;
		case IDCANCEL: ReiterZurueck(); return 0;
		case ID_UNSICHTBAR:
			if (HIWORD(wp) == BN_CLICKED)
				SetUnsichtbarAnfordern(IsDlgButtonChecked(h, ID_UNSICHTBAR) == BST_CHECKED);
			return 0;
		case ID_AUSGEBL:
			if (HIWORD(wp) == BN_CLICKED)
				Fill();
			return 0;
		}
		break;
	case WM_CONTEXTMENU:   // wie im Infobereich: nur WM_CONTEXTMENU, nicht zusätzlich NM_RCLICK
		if ((HWND)wp == g_list) {
			ContextMenu(lp);
			return 0;
		}
		break;
	case WM_NOTIFY: {
		auto *nm = (NMHDR *)lp;
		if (nm->idFrom != ID_LIST)
			break;
		if (nm->code == NM_DBLCLK) {
			Anrufen(SelectedIndex());
			return 0;
		}
		if (nm->code == NM_CUSTOMDRAW) {
			auto *cd = (NMLVCUSTOMDRAW *)lp;
			switch (cd->nmcd.dwDrawStage) {
			case CDDS_PREPAINT:
				return CDRF_NOTIFYITEMDRAW;
			case CDDS_ITEMPREPAINT:
				return CDRF_NOTIFYSUBITEMDRAW;
			case CDDS_ITEMPREPAINT | CDDS_SUBITEM: {
				size_t row = (size_t)cd->nmcd.dwItemSpec;
				if (row < g_rows.size() && g_rows[row] < g_antwort.kollegen.size()) {
					const Kollege &k = g_antwort.kollegen[g_rows[row]];
					if (cd->iSubItem == 0)
						cd->clrText = Rgb(ZustandFarbe(ZustandVon(k.zustand)));
					else if (k.ausgeblendet)
						cd->clrText = GetSysColor(COLOR_GRAYTEXT);
				}
				return CDRF_NEWFONT;
			}
			}
			return CDRF_DODEFAULT;
		}
		break;
	}
	case WM_CLOSE:   // Bereich im Hauptfenster: nie zerstören
		ReiterZurueck();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

} // namespace

bool KollegenAktiv() { return g_aktiv; }

long long KollegenStand() { return g_stand; }

void KollegenLaden()
{
	if (g_laedt.exchange(true)) {
		g_nochmal = true;   // läuft schon: danach noch einmal
		return;
	}
	RunInBackground(LadenThread);
}

void ShowKollegen()
{
	if (!g_win) {
		g_win = ReiterBereichErzeugen(L"TelriseKollegen", Proc);   // Reiter „Kollegen“ im Hauptfenster
		g_list = CreateWindowExW(0, WC_LISTVIEWW, L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | LVS_REPORT | LVS_SINGLESEL |
		                         LVS_SHOWSELALWAYS, 0, 0, 10, 10, g_win, (HMENU)(INT_PTR)ID_LIST, g_app.inst, nullptr);
		ListView_SetExtendedListViewStyle(g_list, LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);
		const wchar_t *cols[] = { L"", L"Name", T(L"Nummer"), T(L"Zustand") };
		int widths[] = { S(26), S(170), S(80), S(190) };
		for (int i = 0; i < 4; i++) {
			LVCOLUMNW col{};
			col.mask = LVCF_TEXT | LVCF_WIDTH;
			col.pszText = (LPWSTR)cols[i];
			col.cx = widths[i];
			ListView_InsertColumn(g_list, i, &col);
		}
		CreateWindowExW(0, L"BUTTON", T(L"Unsichtbar"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX, 0, 0, 10, 10,
		                g_win, (HMENU)(INT_PTR)ID_UNSICHTBAR, g_app.inst, nullptr);
		CreateWindowExW(0, L"BUTTON", T(L"Ausgeblendete anzeigen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX,
		                0, 0, 10, 10, g_win, (HMENU)(INT_PTR)ID_AUSGEBL, g_app.inst, nullptr);
		CreateWindowExW(0, L"BUTTON", T(L"Anrufen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON, 0, 0, 10, 10,
		                g_win, (HMENU)(INT_PTR)ID_CALL, g_app.inst, nullptr);
		g_status = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP, 0, 0, 10, 10, g_win,
		                           nullptr, g_app.inst, nullptr);
		SetDialogFont(g_win);
		LayoutWin();
		Fill();
	}
	ReiterZeigen(Reiter::Kollegen, g_win);   // WM_SHOWWINDOW setzt „aktiv“ und lädt die Liste
}
