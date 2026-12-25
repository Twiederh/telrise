// ui_history.cpp – Anrufliste (%APPDATA%\Telrise Softphone\history.json, die letzten 300 Gespräche).
// Oben die Rufumleitung der eigenen Nummer, immer und nach Zeit (telrise /client/v1/umleitung), wenn die Anlage sie anbietet.
// Doppelklick bzw. „Anrufen“ wählt die Nummer unverändert zurück, „Videoanruf“ (auch im Kontextmenü) mit Video.
#include "app.h"
#include "http.h"
#include "json.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <commctrl.h>
#include <windowsx.h>
#include <algorithm>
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
enum { ID_LIST = 10, ID_CALL = 11, ID_CLEAR = 12, ID_VIDEO = 13, ID_UM_SEK = 14, ID_UM_INFO = 15,
       ID_UM_TEXT = 20, ID_UM_WAHL, ID_UM_NUMMER, ID_UM_SETZEN,   // Zeile „nach Zeit“: + 10
       ID_UM_ASS = 100,   // Schalter der Assistenz: + Stelle in assistenten
       TIMER_UM = 1 };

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

// --- Rufumleitung: Zeile 0 = immer, Zeile 1 = nach Zeit (niemand nimmt ab). Gespeichert nur in Telrise, derselbe Stand wie
// auf der Benutzerseite; solange der Reiter offen ist, alle 5 s abgeglichen. Nur Hauptthread, HTTP im Hintergrund. ---
struct UmStand {
	std::string ziel[2], name[2];
	int sekunden = 20;
	bool ki = false, voicemail = false, assistenz = false;
	struct Assistent {       // nummer „ki“ = KI-Assistent
		std::string nummer, name;
		bool an;
		bool operator==(const Assistent &o) const { return nummer == o.nummer && name == o.name && an == o.an; }
	};
	bool schalter = false;   // telrise nennt assistenten (ab 25.12.2026)
	std::vector<Assistent> assistenten;
	bool operator==(const UmStand &o) const
	{
		return ziel[0] == o.ziel[0] && ziel[1] == o.ziel[1] && name[0] == o.name[0] && name[1] == o.name[1] &&
		       sekunden == o.sekunden && ki == o.ki && voicemail == o.voicemail && assistenz == o.assistenz &&
		       schalter == o.schalter && assistenten == o.assistenten;
	}
};
const char *kUmFeld[2] = { "immer", "keine" };
UmStand g_um;
bool g_umDa = false, g_umLaeuft = false;
bool g_umEingabe[2] = {};                  // „Rufnummer“ gewählt, noch nicht gespeichert
int g_umLauf = 0;                          // Antworten auf Abfragen von vor einer Änderung gelten nicht mehr
std::string g_umFuer;                      // Nebenstelle, für die g_um gilt
std::wstring g_umFehler;
std::vector<std::string> g_umWahl[2];      // Eintrag der Auswahl -> Ziel, "nummer" = Rufnummer
std::vector<int> g_umSek;

void LayoutWin();

const size_t kUmAssMax = 21;               // KI-Assistent und höchstens 20 Personen (assistenz.py)

bool UmAssistenz() { return g_umDa && (g_um.ziel[0] == "assistenz" || g_um.ziel[1] == "assistenz"); }

HWND UmCtl(int id, int zeile) { return GetDlgItem(g_win, id + 10 * zeile); }

bool UmNummer(const std::string &z) { return !z.empty() && z != "voicemail" && z != "ki" && z != "assistenz"; }

bool UmMitNummer(int z) { return g_umEingabe[z] || UmNummer(g_um.ziel[z]); }

// Auswahl an den Stand anpassen; nummern: auch die Nummernfelder (sonst bleibt eine angefangene Eingabe stehen)
void UmZeigen(bool nummern)
{
	if (!g_win)
		return;
	for (int z = 0; z < 2; z++) {
		HWND wahl = UmCtl(ID_UM_WAHL, z);
		SendMessageW(wahl, CB_RESETCONTENT, 0, 0);
		g_umWahl[z].clear();
		std::string jetzt = UmMitNummer(z) ? "nummer" : g_um.ziel[z];
		auto dazu = [&](const char *ziel, const wchar_t *text) {
			SendMessageW(wahl, CB_ADDSTRING, 0, (LPARAM)text);
			g_umWahl[z].push_back(ziel);
			if (jetzt == ziel)
				SendMessageW(wahl, CB_SETCURSEL, g_umWahl[z].size() - 1, 0);
		};
		dazu("", T(L"Aus"));
		if (g_um.voicemail || jetzt == "voicemail")
			dazu("voicemail", T(L"Sprachbox"));
		if ((g_um.ki && !g_um.schalter) || jetzt == "ki")
			dazu("ki", T(L"KI-Assistent"));
		if (g_um.assistenz || jetzt == "assistenz")
			dazu("assistenz", T(L"Assistenz"));
		dazu("nummer", T(L"Rufnummer"));
		if (nummern && !g_umEingabe[z])
			SetWindowTextW(UmCtl(ID_UM_NUMMER, z), UmNummer(g_um.ziel[z]) ? W(g_um.ziel[z]).c_str() : L"");
		for (int id : { ID_UM_WAHL, ID_UM_NUMMER, ID_UM_SETZEN })
			EnableWindow(UmCtl(id, z), !g_umLaeuft);
	}
	for (size_t i = 0; i < g_um.assistenten.size(); i++) {
		HWND a = GetDlgItem(g_win, ID_UM_ASS + (int)i);
		SetWindowTextW(a, g_um.assistenten[i].nummer == "ki" ? T(L"KI-Assistent") : W(g_um.assistenten[i].name).c_str());
		SendMessageW(a, BM_SETCHECK, g_um.assistenten[i].an ? BST_CHECKED : BST_UNCHECKED, 0);
		EnableWindow(a, !g_umLaeuft);
	}
	HWND sek = GetDlgItem(g_win, ID_UM_SEK);
	SendMessageW(sek, CB_RESETCONTENT, 0, 0);
	g_umSek = { 5, 10, 15, 20, 25, 30, 45, 60, 90, 120 };
	if (std::find(g_umSek.begin(), g_umSek.end(), g_um.sekunden) == g_umSek.end())
		g_umSek.insert(std::lower_bound(g_umSek.begin(), g_umSek.end(), g_um.sekunden), g_um.sekunden);
	for (size_t i = 0; i < g_umSek.size(); i++) {
		SendMessageW(sek, CB_ADDSTRING, 0, (LPARAM)(std::to_wstring(g_umSek[i]) + L" s").c_str());
		if (g_umSek[i] == g_um.sekunden)
			SendMessageW(sek, CB_SETCURSEL, i, 0);
	}
	EnableWindow(sek, !g_umLaeuft);
	SetWindowTextW(GetDlgItem(g_win, ID_UM_INFO), g_umFehler.c_str());
	LayoutWin();
}

bool UmLesen(const HttpResult &r, UmStand &u)
{
	Json j;
	if (!r.ok() || !Json::parse(r.body, j) || !j.has("immer"))
		return false;
	for (int z = 0; z < 2; z++) {
		u.ziel[z] = j[kUmFeld[z]].s();
		u.name[z] = j[std::string(kUmFeld[z]) + "_name"].s();
	}
	u.sekunden = (int)j["sekunden"].i(20);
	u.ki = j["ki"].truthy();
	u.voicemail = j["voicemail"].truthy();
	u.assistenz = j["assistenz"].truthy();
	u.schalter = j.has("assistenten");
	for (const Json &a : j["assistenten"].arr)
		if (u.assistenten.size() < kUmAssMax)
			u.assistenten.push_back({ a["nummer"].s(), a["name"].s(), a["an"].truthy() });
	return true;
}

// Kein Erfolg (Anlage mit CME, ältere telrise): Felder bleiben weg bzw. beim letzten Stand
void UmLaden()
{
	std::string ext = SettingsCopy().extensionNumber;
	if (ext != g_umFuer) {
		g_umFuer = ext;
		g_um = {};
		g_umDa = g_umEingabe[0] = g_umEingabe[1] = false;
		g_umFehler.clear();
		UmZeigen(true);
	}
	if (ext.empty() || g_umLaeuft)
		return;
	RunInBackground([ext, lauf = g_umLauf] {
		UmStand u;
		if (!UmLesen(ClientAPI::Umleitung(), u))
			return;
		RunOnMain([u, ext, lauf] {
			// offene Auswahl nicht unter der Maus neu füllen: beim nächsten Mal
			bool offen = SendMessageW(UmCtl(ID_UM_WAHL, 0), CB_GETDROPPEDSTATE, 0, 0) ||
			             SendMessageW(UmCtl(ID_UM_WAHL, 1), CB_GETDROPPEDSTATE, 0, 0) ||
			             SendMessageW(GetDlgItem(g_win, ID_UM_SEK), CB_GETDROPPEDSTATE, 0, 0);
			if (ext != g_umFuer || lauf != g_umLauf || offen || (g_umDa && g_um == u))
				return;
			bool nummern = !g_umDa || g_um.ziel[0] != u.ziel[0] || g_um.ziel[1] != u.ziel[1];
			g_um = u;
			g_umDa = true;
			UmZeigen(nummern);
		});
	});
}

// zeile -1: feld (sekunden, assistent_an, assistent_aus)
void UmSetzen(int zeile, const std::string &wert, std::string feld = "sekunden")
{
	if (g_umLaeuft)
		return;
	g_umLaeuft = true;
	g_umLauf++;
	g_umFehler.clear();
	UmZeigen(false);
	if (zeile >= 0)
		feld = kUmFeld[zeile];
	RunInBackground([zeile, feld, wert] {
		HttpResult r = ClientAPI::SetUmleitung(feld, wert);
		UmStand u;
		bool ok = UmLesen(r, u);
		std::string err = ok ? "" : r.error.empty() ? T("Antwort von telrise nicht lesbar") : r.error;
		RunOnMain([u, ok, err, zeile] {
			g_umLaeuft = false;
			if (ok) {
				g_um = u;
				if (zeile >= 0)
					g_umEingabe[zeile] = false;
			} else {
				g_umFehler = W(err);
			}
			UmZeigen(ok && zeile >= 0);
		});
	});
}

void UmNummerSetzen(int z)
{
	wchar_t buf[64] = L"";
	GetWindowTextW(UmCtl(ID_UM_NUMMER, z), buf, 64);
	std::string n = U(buf);
	if (n.find_first_not_of(' ') != std::string::npos)
		UmSetzen(z, n);
}

void UmGewaehlt(int z)
{
	int i = (int)SendMessageW(UmCtl(ID_UM_WAHL, z), CB_GETCURSEL, 0, 0);
	if (i < 0 || (size_t)i >= g_umWahl[z].size())
		return;
	std::string ziel = g_umWahl[z][(size_t)i];
	if (ziel == "nummer") {
		g_umEingabe[z] = true;
		g_umFehler.clear();
		UmZeigen(false);
		SetFocus(UmCtl(ID_UM_NUMMER, z));
	} else if (ziel != g_um.ziel[z]) {
		UmSetzen(z, ziel);
	} else if (g_umEingabe[z]) {   // zurück zum gespeicherten Stand
		g_umEingabe[z] = false;
		UmZeigen(true);
	}
}

void UmSekundenGewaehlt()
{
	int i = (int)SendMessageW(GetDlgItem(g_win, ID_UM_SEK), CB_GETCURSEL, 0, 0);
	if (i >= 0 && (size_t)i < g_umSek.size() && g_umSek[(size_t)i] != g_um.sekunden)
		UmSetzen(-1, std::to_string(g_umSek[(size_t)i]));
}

void LayoutWin()
{
	if (!g_win || !g_list)
		return;
	RECT rc;
	GetClientRect(g_win, &rc);
	int pad = S(10), bh = S(30), top = pad;
	auto zeigen = [](HWND w, bool an) { ShowWindow(w, an ? SW_SHOWNA : SW_HIDE); };
	zeigen(GetDlgItem(g_win, ID_UM_SEK), g_umDa);
	zeigen(GetDlgItem(g_win, ID_UM_INFO), g_umDa && !g_umFehler.empty());
	for (int z = 0; z < 2; z++) {
		bool nummer = g_umDa && UmMitNummer(z);
		zeigen(UmCtl(ID_UM_TEXT, z), g_umDa);
		zeigen(UmCtl(ID_UM_WAHL, z), g_umDa);
		zeigen(UmCtl(ID_UM_NUMMER, z), nummer);
		zeigen(UmCtl(ID_UM_SETZEN, z), nummer);
		if (!g_umDa)
			continue;
		int x = pad;
		MoveWindow(UmCtl(ID_UM_TEXT, z), x, top + S(4), S(84), S(20), TRUE);
		x += S(86);
		if (z == 1)
			MoveWindow(GetDlgItem(g_win, ID_UM_SEK), x, top, S(58), S(240), TRUE);
		x += S(62);
		MoveWindow(UmCtl(ID_UM_WAHL, z), x, top, S(104), S(200), TRUE);
		x += S(108);
		int kw = S(66), nw = std::min<int>(S(200), rc.right - pad - kw - S(4) - x);
		MoveWindow(UmCtl(ID_UM_NUMMER, z), x, top, nw, S(24), TRUE);
		MoveWindow(UmCtl(ID_UM_SETZEN, z), x + nw + S(4), top - S(1), kw, S(26), TRUE);
		top += S(32);
	}
	int ax = pad + S(86);
	for (size_t i = 0; i < kUmAssMax; i++) {
		HWND a = GetDlgItem(g_win, ID_UM_ASS + (int)i);
		bool da = UmAssistenz() && i < g_um.assistenten.size();
		zeigen(a, da);
		if (!da)
			continue;
		if (i && ax + S(170) > rc.right - pad) {
			ax = pad + S(86);
			top += S(24);
		}
		MoveWindow(a, ax, top, S(166), S(20), TRUE);
		ax += S(170);
	}
	if (UmAssistenz() && !g_um.assistenten.empty())
		top += S(28);
	if (g_umDa && !g_umFehler.empty()) {
		MoveWindow(GetDlgItem(g_win, ID_UM_INFO), pad, top, rc.right - 2 * pad, S(34), TRUE);
		top += S(38);
	}
	MoveWindow(g_list, pad, top, rc.right - 2 * pad, std::max<int>(rc.bottom - top - 2 * pad - bh, 0), TRUE);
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
	case WM_SHOWWINDOW:   // nur bei sichtbarem Reiter abgleichen
		if (wp) {
			UmLaden();
			SetTimer(h, TIMER_UM, 5000, nullptr);
		} else {
			KillTimer(h, TIMER_UM);
		}
		break;
	case WM_TIMER:
		if (wp == TIMER_UM) {
			UmLaden();
			return 0;
		}
		break;
	case WM_COMMAND:
		if (int i = LOWORD(wp) - ID_UM_ASS; i >= 0 && i < (int)g_um.assistenten.size() && HIWORD(wp) == BN_CLICKED) {
			UmSetzen(-1, g_um.assistenten[(size_t)i].nummer, g_um.assistenten[(size_t)i].an ? "assistent_aus" : "assistent_an");
			return 0;
		}
		for (int z = 0; z < 2; z++) {
			if (LOWORD(wp) == ID_UM_WAHL + 10 * z) {
				if (HIWORD(wp) == CBN_SELENDOK)
					UmGewaehlt(z);
				return 0;
			}
			if (LOWORD(wp) == ID_UM_SETZEN + 10 * z || (LOWORD(wp) == IDOK && GetFocus() == UmCtl(ID_UM_NUMMER, z))) {
				UmNummerSetzen(z);
				return 0;
			}
		}
		if (LOWORD(wp) == ID_UM_SEK) {
			if (HIWORD(wp) == CBN_SELENDOK)
				UmSekundenGewaehlt();
			return 0;
		}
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
		for (int z = 0; z < 2; z++) {
			auto id = [z](int i) { return (HMENU)(INT_PTR)(i + 10 * z); };
			CreateWindowExW(0, L"STATIC", z ? T(L"Nach Zeit") : T(L"Rufumleitung"), WS_CHILD, 0, 0, 10, 10, g_win, id(ID_UM_TEXT),
			                g_app.inst, nullptr);
			if (z)
				CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST, 0, 0, 10, 10, g_win,
				                (HMENU)(INT_PTR)ID_UM_SEK, g_app.inst, nullptr);
			CreateWindowExW(0, L"COMBOBOX", L"", WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST, 0, 0, 10, 10, g_win,
			                id(ID_UM_WAHL), g_app.inst, nullptr);
			CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_TABSTOP | ES_AUTOHSCROLL, 0, 0, 10, 10, g_win,
			                id(ID_UM_NUMMER), g_app.inst, nullptr);
			CreateWindowExW(0, L"BUTTON", T(L"Umleiten"), WS_CHILD | WS_TABSTOP, 0, 0, 10, 10, g_win, id(ID_UM_SETZEN),
			                g_app.inst, nullptr);
		}
		for (int i = 0; i < (int)kUmAssMax; i++)
			CreateWindowExW(0, L"BUTTON", L"", WS_CHILD | WS_TABSTOP | BS_CHECKBOX, 0, 0, 10, 10, g_win,
			                (HMENU)(INT_PTR)(ID_UM_ASS + i), g_app.inst, nullptr);
		CreateWindowExW(0, L"STATIC", L"", WS_CHILD | SS_NOPREFIX, 0, 0, 10, 10, g_win, (HMENU)ID_UM_INFO, g_app.inst, nullptr);
		SetDialogFont(g_win);
		UmZeigen(true);
		LayoutWin();
		Fill();
	}
	EnableWindow(GetDlgItem(g_win, ID_VIDEO), g_settings.videoEnabled);
	ReiterZeigen(Reiter::Anrufliste, g_win);   // WM_SHOWWINDOW lädt die Rufumleitung
}
