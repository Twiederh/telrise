// ui_media.cpp – Fenster „Voicemail und Aufnahmen“ (vorher „Nachrichten“, der Name gehört jetzt dem Chat): Voicemail und Gesprächsaufnahmen der Nebenstelle (aus telrise) plus
// lokale Aufnahmen dieses PCs (wie MediaLibrary.swift). Abspielen, Rückruf, als gehört/neu markieren, löschen.
// Abspielen über MCI (WAV und MP3); Dateien aus telrise werden einmal nach %TEMP%\telrise-media geladen.
#include "features.h"
#include "app.h"
#include "http.h"
#include "json.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <commctrl.h>
#include <mmsystem.h>
#include <shellapi.h>
#include <algorithm>
#include <cstdio>

namespace {

enum class Kind { Voicemail, Server, Local };

struct Item {
	Kind kind = Kind::Voicemail;
	std::string key;                 // eindeutig (Cache-Dateiname)
	std::string box, folder, file;   // Voicemail
	std::string recId;               // telrise-recorder
	std::wstring path;               // lokale Datei
	std::string number, name, transcript;
	long long time = 0;
	int duration = 0;
	bool isNew = false, incoming = true;
	bool video = false;              // Videonachricht (MP4, nur ohne CME)
	std::string Title() const { return name.empty() ? (number.empty() ? T("Unbekannt") : number) : name; }
	std::string Dialable() const
	{
		std::string d;
		for (char c : number)
			if (isdigit((unsigned char)c) || c == '+')
				d += c;
		return d;
	}
};

std::vector<Item> g_items;       // Voicemail zuerst, dann Aufnahmen (neueste zuerst)
std::string g_error;
bool g_loading = false;
ULONGLONG g_lastRefresh = 0;
int g_newCount = 0;
std::string g_playing, g_downloading;

HWND g_win = nullptr, g_list = nullptr, g_text = nullptr, g_status = nullptr;
enum { ID_LIST = 10, ID_PLAY, ID_CALLBACK, ID_HEARD, ID_DELETE, ID_REFRESH, ID_FOLDER, ID_TEXT, ID_STATUSLINE };

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

// "<yyyy-MM-dd HH.mm.ss> <Nummer>.wav"
std::vector<Item> LocalRecordings()
{
	std::vector<Item> out;
	std::wstring dir = RecordingsFolder();
	WIN32_FIND_DATAW fd;
	HANDLE h = FindFirstFileW((dir + L"\\*.wav").c_str(), &fd);
	if (h == INVALID_HANDLE_VALUE)
		return out;
	do {
		Item it;
		it.kind = Kind::Local;
		it.path = dir + L"\\" + fd.cFileName;
		std::string name = U(fd.cFileName);
		name = name.substr(0, name.size() - 4);
		it.key = "local-" + name;
		int Y, M, D, h2, mi, s;
		if (sscanf_s(name.c_str(), "%d-%d-%d %d.%d.%d", &Y, &M, &D, &h2, &mi, &s) == 6) {
			tm t = {};
			t.tm_year = Y - 1900; t.tm_mon = M - 1; t.tm_mday = D; t.tm_hour = h2; t.tm_min = mi; t.tm_sec = s;
			t.tm_isdst = -1;
			it.time = (long long)mktime(&t);
		} else {
			FILETIME ft = fd.ftCreationTime;
			ULARGE_INTEGER u{ { ft.dwLowDateTime, ft.dwHighDateTime } };
			it.time = (long long)(u.QuadPart / 10000000ULL - 11644473600ULL);
		}
		if (name.size() > 20)
			it.number = name.substr(20);
		if (it.number == "Anruf")
			it.number.clear();
		// Dauer aus dem WAV-Kopf (16 bit mono: Bytes/s im Kopf)
		ULARGE_INTEGER size{ { fd.nFileSizeLow, fd.nFileSizeHigh } };
		FILE *f = _wfopen(it.path.c_str(), L"rb");
		if (f) {
			unsigned char hdr[44] = {};
			if (fread(hdr, 1, 44, f) == 44) {
				unsigned rate = hdr[28] | hdr[29] << 8 | hdr[30] << 16 | (unsigned)hdr[31] << 24;
				if (rate)
					it.duration = (int)((size.QuadPart > 44 ? size.QuadPart - 44 : 0) / rate);
			}
			fclose(f);
		}
		out.push_back(it);
	} while (FindNextFileW(h, &fd));
	FindClose(h);
	return out;
}

std::wstring When(long long t)
{
	time_t tt = (time_t)t, now = time(nullptr);
	tm lt, ln;
	localtime_s(&lt, &tt);
	localtime_s(&ln, &now);
	wchar_t b[64];
	if (lt.tm_year == ln.tm_year && lt.tm_yday == ln.tm_yday)
		wcsftime(b, 64, T(L"heute %H:%M"), &lt);
	else if (lt.tm_year == ln.tm_year && lt.tm_yday == ln.tm_yday - 1)
		wcsftime(b, 64, T(L"gestern %H:%M"), &lt);
	else
		wcsftime(b, 64, T(L"%d.%m.%Y %H:%M"), &lt);
	return b;
}

std::wstring Dur(int s)
{
	wchar_t b[32];
	if (s >= 60)
		swprintf_s(b, L"%d:%02d min", s / 60, s % 60);
	else
		swprintf_s(b, L"%d s", s);
	return b;
}

int Selected()
{
	if (!g_list)
		return -1;
	int i = ListView_GetNextItem(g_list, -1, LVNI_SELECTED);
	return i >= 0 && i < (int)g_items.size() ? i : -1;
}

void UpdateButtons()
{
	if (!g_win)
		return;
	int i = Selected();
	const Item *it = i >= 0 ? &g_items[(size_t)i] : nullptr;
	EnableWindow(GetDlgItem(g_win, ID_PLAY), it && g_downloading != it->key);
	SetDlgItemTextW(g_win, ID_PLAY, it && g_playing == it->key ? T(L"Stopp") : T(L"Abspielen"));
	EnableWindow(GetDlgItem(g_win, ID_CALLBACK), it && !it->Dialable().empty());
	EnableWindow(GetDlgItem(g_win, ID_HEARD), it && it->kind == Kind::Voicemail);
	SetDlgItemTextW(g_win, ID_HEARD, it && it->kind == Kind::Voicemail && !it->isNew ? T(L"Als neu markieren") : T(L"Als gehört markieren"));
	EnableWindow(GetDlgItem(g_win, ID_DELETE), it != nullptr);
	SetWindowTextW(g_text, it ? W(it->transcript).c_str() : L"");
	std::wstring st = g_loading ? T(L"Lädt …") : W(g_error);
	if (!g_downloading.empty())
		st = T(L"Lädt Audio …");
	SetWindowTextW(g_status, st.c_str());
}

void Fill()
{
	if (!g_list)
		return;
	std::string sel;
	if (int i = Selected(); i >= 0)
		sel = g_items[(size_t)i].key;
	ListView_DeleteAllItems(g_list);
	for (size_t r = 0; r < g_items.size(); r++) {
		const Item &it = g_items[r];
		std::wstring kind = it.kind == Kind::Voicemail ? (it.isNew ? L"● Voicemail" : L"Voicemail") : T(L"Aufnahme");
		std::wstring who = W(it.Title());
		if (!it.name.empty() && !it.number.empty())
			who += L" (" + W(it.number) + L")";
		std::wstring info;
		if (it.kind == Kind::Local) info = T(L"auf diesem PC");
		else if (it.kind == Kind::Server) info = it.incoming ? T(L"eingehend") : T(L"abgehend");
		else info = it.isNew ? T(L"neu") : T(L"gehört");
		if (it.video) info += L" · Video";
		if (g_playing == it.key) info = L"▶ " + info;
		std::wstring when = When(it.time), dur = Dur(it.duration);
		LVITEMW li{};
		li.mask = LVIF_TEXT;
		li.iItem = (int)r;
		li.pszText = kind.data();
		ListView_InsertItem(g_list, &li);
		ListView_SetItemText(g_list, (int)r, 1, when.data());
		ListView_SetItemText(g_list, (int)r, 2, who.data());
		ListView_SetItemText(g_list, (int)r, 3, dur.data());
		ListView_SetItemText(g_list, (int)r, 4, info.data());
		if (it.key == sel)
			ListView_SetItemState(g_list, (int)r, LVIS_SELECTED | LVIS_FOCUSED, LVIS_SELECTED | LVIS_FOCUSED);
	}
	UpdateButtons();   // Zahl neuer Nachrichten steht im Reiter „Voicemail“
}

void StopPlayback()
{
	mciSendStringW(L"close telrisemedia", nullptr, 0, nullptr);
	g_playing.clear();
}

void Play(const Item &it, const std::wstring &file)
{
	StopPlayback();
	if (it.video) {                   // MP4 im Standardprogramm für Videos
		if ((INT_PTR)ShellExecuteW(g_win, L"open", file.c_str(), nullptr, nullptr, SW_SHOWNORMAL) <= 32)
			g_error = TF("Abspielen: {0}", { T("kein Programm für MP4-Dateien") });
		else
			g_error.clear();
		return;
	}
	std::wstring cmd = L"open \"" + file + L"\" type mpegvideo alias telrisemedia";
	MCIERROR e = mciSendStringW(cmd.c_str(), nullptr, 0, nullptr);
	if (!e)
		e = mciSendStringW(L"play telrisemedia notify", nullptr, 0, g_win);
	if (e) {
		wchar_t msg[256] = L"";
		mciGetErrorStringW(e, msg, 256);
		g_error = TF("Abspielen: {0}", { U(msg) });
		mciSendStringW(L"close telrisemedia", nullptr, 0, nullptr);
		return;
	}
	g_playing = it.key;
	g_error.clear();
}

void SetHeard(const Item &it, bool heard);

void TogglePlay()
{
	int i = Selected();
	if (i < 0)
		return;
	Item it = g_items[(size_t)i];
	if (g_playing == it.key) {
		StopPlayback();
		Fill();
		return;
	}
	if (it.kind == Kind::Local) {
		Play(it, it.path);
		Fill();
		return;
	}
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	std::wstring dir = std::wstring(tmp) + L"telrise-media";
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring file = dir + L"\\" + W(it.key) + (it.video ? L".mp4" : it.kind == Kind::Voicemail ? L".wav" : L".mp3");
	if (GetFileAttributesW(file.c_str()) != INVALID_FILE_ATTRIBUTES) {
		Play(it, file);
		if (it.isNew)
			SetHeard(it, true);
		Fill();
		return;
	}
	g_downloading = it.key;
	UpdateButtons();
	RunInBackground([it, file] {
		HttpResult r = it.video                     ? ClientAPI::VoicemailVideo(it.box, it.folder, it.file)
		             : it.kind == Kind::Voicemail ? ClientAPI::VoicemailAudio(it.box, it.folder, it.file)
		                                          : ClientAPI::RecordingAudio(it.recId);
		bool ok = r.ok() && !r.body.empty();
		if (ok) {
			FILE *f = _wfopen(file.c_str(), L"wb");
			ok = f && fwrite(r.body.data(), 1, r.body.size(), f) == r.body.size();
			if (f) fclose(f);
			if (!ok) DeleteFileW(file.c_str());
		}
		RunOnMain([it, file, ok, r] {
			g_downloading.clear();
			if (!ok) {
				g_error = TF("Abspielen: {0}", { r.error.empty() ? T("keine Daten") : r.error });
			} else {
				Play(it, file);
				if (it.isNew)
					SetHeard(it, true);
			}
			Fill();
		});
	});
}

void SetHeard(const Item &it, bool heard)
{
	if (it.kind != Kind::Voicemail)
		return;
	for (auto &x : g_items)
		if (x.key == it.key)
			x.isNew = !heard;
	RunInBackground([it, heard] {
		HttpResult r = ClientAPI::SetVoicemailHeard(it.box, it.folder, it.file, heard);
		RunOnMain([r] {
			if (!r.ok())
				g_error = "Voicemail: " + r.error;
			// Asterisk verschiebt die Nachricht (INBOX <-> Old): neuen Dateinamen holen
			MediaRefresh(true);
		});
	});
}

void Delete()
{
	int i = Selected();
	if (i < 0)
		return;
	Item it = g_items[(size_t)i];
	std::wstring q = TF(it.kind == Kind::Voicemail ? L"Nachricht von {0} ({1}) löschen?" : L"Aufnahme mit {0} ({1}) löschen?",
	                    { W(it.Title()), When(it.time) });
	if (MessageBoxW(g_win, q.c_str(), L"Telrise Softphone", MB_YESNO | MB_ICONQUESTION) != IDYES)
		return;
	if (g_playing == it.key)
		StopPlayback();
	g_items.erase(g_items.begin() + i);
	Fill();
	RunInBackground([it] {
		std::string err;
		if (it.kind == Kind::Voicemail) {
			HttpResult r = ClientAPI::DeleteVoicemail(it.box, it.folder, it.file);
			if (!r.ok()) err = r.error;
		} else if (it.kind == Kind::Server) {
			HttpResult r = ClientAPI::DeleteRecording(it.recId);
			if (!r.ok()) err = r.error;
		} else if (!DeleteFileW(it.path.c_str())) {
			err = TF("Datei nicht gelöscht ({0})", { std::to_string(GetLastError()) });
		}
		RunOnMain([err] {
			if (!err.empty())
				g_error = TF("Löschen: {0}", { err });
			MediaRefresh(true);
		});
	});
}

void LayoutWin()
{
	RECT rc;
	GetClientRect(g_win, &rc);
	int pad = S(10), bh = S(30), th = S(70), sh = S(20);
	int listH = rc.bottom - 4 * pad - bh - th - sh;
	MoveWindow(g_list, pad, pad, rc.right - 2 * pad, listH, TRUE);
	MoveWindow(g_text, pad, pad + listH + pad, rc.right - 2 * pad, th, TRUE);
	MoveWindow(g_status, pad, pad + listH + pad + th + S(4), rc.right - 2 * pad, sh, TRUE);
	int y = rc.bottom - pad - bh, x = pad;
	struct { int id, w; } left[] = { { ID_PLAY, 100 }, { ID_CALLBACK, 90 }, { ID_HEARD, 150 }, { ID_DELETE, 80 } };
	for (auto &b : left) {
		MoveWindow(GetDlgItem(g_win, b.id), x, y, S(b.w), bh, TRUE);
		x += S(b.w) + S(6);
	}
	MoveWindow(GetDlgItem(g_win, ID_FOLDER), rc.right - pad - S(110), y, S(110), bh, TRUE);
	MoveWindow(GetDlgItem(g_win, ID_REFRESH), rc.right - pad - S(110) - S(6) - S(100), y, S(100), bh, TRUE);
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_SIZE:
		LayoutWin();
		return 0;
	case WM_COMMAND:
		switch (LOWORD(wp)) {
		case ID_PLAY: TogglePlay(); return 0;
		case ID_CALLBACK:
			if (int i = Selected(); i >= 0)
				g_sip.PlaceCall(g_items[(size_t)i].Dialable());
			return 0;
		case ID_HEARD:
			if (int i = Selected(); i >= 0) {
				Item it = g_items[(size_t)i];
				SetHeard(it, it.isNew);
				Fill();
			}
			return 0;
		case ID_DELETE: Delete(); return 0;
		case ID_REFRESH: MediaRefresh(true); return 0;
		case ID_FOLDER: ShellExecuteW(nullptr, L"open", RecordingsFolder().c_str(), nullptr, nullptr, SW_SHOWNORMAL); return 0;
		case IDCANCEL: ReiterZurueck(); return 0;   // Wiedergabe läuft weiter, wie beim Reiterwechsel
		}
		break;
	case WM_NOTIFY: {
		auto *nm = (NMHDR *)lp;
		if (nm->idFrom == ID_LIST) {
			if (nm->code == NM_DBLCLK) { TogglePlay(); return 0; }
			if (nm->code == LVN_ITEMCHANGED) { UpdateButtons(); return 0; }
		}
		break;
	}
	case MM_MCINOTIFY:
		if (wp == MCI_NOTIFY_SUCCESSFUL) {
			StopPlayback();
			Fill();
		}
		return 0;
	case WM_CLOSE:   // Esc in der Abschrift (mehrzeilig) schickt WM_CLOSE ans Elternfenster; nie zerstören
		ReiterZurueck();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

void Create()
{
	g_win = ReiterBereichErzeugen(L"TelriseMedia", Proc);   // Reiter „Voicemail“ im Hauptfenster
	g_list = CreateWindowExW(0, WC_LISTVIEWW, L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | LVS_REPORT | LVS_SINGLESEL |
	                         LVS_SHOWSELALWAYS, 0, 0, 10, 10, g_win, (HMENU)ID_LIST, g_app.inst, nullptr);
	ListView_SetExtendedListViewStyle(g_list, LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);
	const wchar_t *cols[] = { T(L"Art"), T(L"Zeit"), T(L"Gegenstelle"), T(L"Dauer"), L"" };
	int widths[] = { S(100), S(130), S(260), S(70), S(120) };
	for (int i = 0; i < 5; i++) {
		LVCOLUMNW col{};
		col.mask = LVCF_TEXT | LVCF_WIDTH;
		col.pszText = (LPWSTR)cols[i];
		col.cx = widths[i];
		ListView_InsertColumn(g_list, i, &col);
	}
	g_text = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_VSCROLL | ES_MULTILINE | ES_READONLY |
	                         ES_AUTOVSCROLL, 0, 0, 10, 10, g_win, (HMENU)ID_TEXT, g_app.inst, nullptr);
	SendMessageW(g_text, EM_SETCUEBANNER, TRUE, (LPARAM)T(L"Abschrift (wenn vorhanden)"));
	g_status = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFT | SS_ENDELLIPSIS, 0, 0, 10, 10, g_win,
	                           (HMENU)ID_STATUSLINE, g_app.inst, nullptr);
	struct { int id; const wchar_t *t; } btns[] = { { ID_PLAY, T(L"Abspielen") }, { ID_CALLBACK, T(L"Rückruf") },
		{ ID_HEARD, T(L"Als gehört markieren") }, { ID_DELETE, T(L"Löschen") }, { ID_REFRESH, T(L"Aktualisieren") },
		{ ID_FOLDER, T(L"Aufnahme-Ordner") } };
	for (auto &b : btns)
		CreateWindowExW(0, L"BUTTON", b.t, WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, 10, 10, g_win, (HMENU)(INT_PTR)b.id,
		                g_app.inst, nullptr);
	SetDialogFont(g_win);
	LayoutWin();
}

} // namespace

void MediaRefresh(bool force)
{
	if (g_loading || (!force && GetTickCount64() - g_lastRefresh < 5000 && g_lastRefresh))
		return;
	g_lastRefresh = GetTickCount64();
	g_loading = true;
	UpdateButtons();
	bool cme = g_settings.hasTelrise() && !g_settings.extensionNumber.empty();
	RunInBackground([cme] {
		std::vector<Item> vms, recs;
		std::string err;
		if (cme) {
			HttpResult v = ClientAPI::Voicemail();
			if (v.ok()) {
				for (const Json &m : v.json["messages"].arr) {
					Item it;
					it.kind = Kind::Voicemail;
					it.box = m["box"].s();
					it.folder = m["folder"].s();
					it.file = m["file"].s();
					it.time = m["time"].i();
					// mit CME vergibt Asterisk msgNNNN neu: ohne die Zeit spielte die App eine frühere Nachricht aus dem Zwischenspeicher
					it.key = "vm-" + it.box + "-" + it.folder + "-" + it.file + "-" + std::to_string(it.time);
					it.duration = (int)m["duration"].i();
					it.number = m["caller"].s();
					it.name = m["caller_name"].s();
					it.isNew = m["new"].truthy();
					it.video = m["video"].truthy();
					vms.push_back(it);
				}
			} else {
				err = "Voicemail: " + v.error;
			}
			HttpResult r = ClientAPI::Recordings();
			if (r.ok()) {
				for (const Json &x : r.json["recordings"].arr) {
					Item it;
					it.kind = Kind::Server;
					it.recId = x["id"].s();
					it.key = "rec-" + it.recId;
					it.time = (long long)x["start"].num;
					it.duration = (int)(x["duration"].num + 0.5);
					it.incoming = x["direction"].s() != "out";
					it.number = x["external"].s();
					it.transcript = x["transcript"].s();
					for (const Json &p : x["parties"].arr)
						if (p["number"].s() == it.number)
							it.name = p["name"].s();
					recs.push_back(it);
				}
			} else if (err.empty()) {
				err = TF("Aufnahmen: {0}", { r.error });
			}
		}
		for (auto &l : LocalRecordings())
			recs.push_back(l);
		std::sort(vms.begin(), vms.end(), [](const Item &a, const Item &b) { return a.time > b.time; });
		std::sort(recs.begin(), recs.end(), [](const Item &a, const Item &b) { return a.time > b.time; });
		RunOnMain([vms, recs, err] {
			g_loading = false;
			g_items = vms;
			g_items.insert(g_items.end(), recs.begin(), recs.end());
			g_error = err;
			g_newCount = 0;
			for (auto &i : g_items)
				if (i.kind == Kind::Voicemail && i.isNew)
					g_newCount++;
			// Namen aus den Kontakten ergänzen
			for (auto &i : g_items) {
				ContactMatch m;
				if (i.name.empty() && !i.number.empty() && ContactLookup(i.number, m))
					i.name = m.name;
			}
			Fill();
			DialpadOnCallsChanged();   // Zahl neuer Nachrichten im Reiter
		});
	});
}

int MediaNewVoicemails() { return g_newCount; }

void ShowMedia()
{
	if (!g_win)
		Create();
	MediaRefresh(false);
	Fill();
	ReiterZeigen(Reiter::Voicemail, g_win);
}
