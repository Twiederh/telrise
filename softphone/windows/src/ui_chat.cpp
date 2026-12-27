// ui_chat.cpp – Fenster „Nachrichten“: Chat zwischen internen Anschlüssen (telrise /client/v1/chat…).
// Links die Unterhaltungen (Gegenüber, Zahl ungelesen, letzte Nachricht), rechts der Verlauf, unten die Eingabe
// (Enter sendet, Strg+Enter = neue Zeile, per Unterklasse des Eingabefelds). „Neue Nachricht“ öffnet eine Liste der Anschlüsse mit App.
// Regeln (Paging, Stand, ungelesen, Länge in Unicode-Scalars) stehen in chat_logik.h und sind dort getestet.
// UI und Modell nur im Hauptthread, HTTP in Hintergrundthreads (Ergebnis per RunOnMain, Generationszähler gegen
// veraltete Ergebnisse nach Nummernwechsel oder Abschalten). Fehler beim Laden: Statuszeile unten; Fehler beim
// Senden: Zeile über der Eingabe, gelöscht beim nächsten Senden oder bei Texteingabe. Gelesen wird lokal erst
// nach der Bestätigung von telrise vermerkt. Der Text einer Nachricht kommt nie ins Protokoll.
#include "chat.h"
#include "kollegen.h"
#include "app.h"
#include "chat_logik.h"
#include "http.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <commctrl.h>
#include <mmsystem.h>
#include <cstdio>
#include <ctime>
#include <map>
#include <set>

using namespace chat;

namespace {

HWND g_win = nullptr, g_list = nullptr, g_kopf = nullptr, g_verlauf = nullptr, g_eingabe = nullptr;
HWND g_senden = nullptr, g_zaehler = nullptr, g_sendefehler = nullptr, g_status = nullptr, g_neu = nullptr, g_gruppe = nullptr;
enum { ID_LIST = 20, ID_VERLAUF, ID_EINGABE, ID_SENDEN, ID_NEU, ID_ZAEHLER, ID_SENDEFEHLER, ID_GRUPPE };
enum { CMD_GRUPPE_NEU = 997, CMD_GRUPPE = 998, CMD_GRUPPE_BASE = 3000, CMD_ADRESSE = 999, CMD_ZIEL_BASE = 1000, CMD_LOESCHEN = 900, CMD_KORB_BASE = 2000 };

// --- Zustand (nur Hauptthread) ---
Modell g_m;
bool g_an = false;                 // Modul bei telrise eingeschaltet
int g_gen = 0;                     // zählt hoch, wenn Ergebnisse laufender Anfragen nicht mehr gelten
bool g_laedt = false, g_nochmal = false, g_wiederholung = false;
bool g_sendet = false;
bool g_fuellt = false;             // Liste wird gerade gefüllt: Auswahl-Meldungen ignorieren
std::string g_offen;               // Nummer der geöffneten Unterhaltung
std::vector<std::string> g_zeilen; // Zeile der Liste -> Nummer
std::vector<std::string> g_listeSig;   // Inhalt der Liste beim letzten Füllen
std::wstring g_fehler, g_zieleFehler, g_sendeFehler;
std::map<std::string, long long> g_gemeldet;   // „gelesen“-Meldungen unterwegs: Nummer -> bis
std::wstring g_verlaufText;
std::string g_verlaufFuer;
size_t g_verlaufAnzahl = 0;

int S(int v) { return MulDiv(v, (int)GetDpiForSystem(), 96); }

// Text auf n Unicode-Scalars kürzen (nie mitten in einer UTF-8-Folge), Zeilenumbrüche zu Leerzeichen
std::string Kuerzen(const std::string &s, int n, bool einzeilig)
{
	std::string o;
	int z = 0;
	for (size_t i = 0; i < s.size(); i++) {
		unsigned char c = (unsigned char)s[i];
		if ((c & 0xC0) != 0x80) {
			if (z == n)
				return o + "\xE2\x80\xA6";   // …
			z++;
		}
		o += (einzeilig && (c == '\n' || c == '\r' || c == '\t')) ? ' ' : (char)c;
	}
	return o;
}

std::string ZeitText(double z)
{
	time_t t = (time_t)z, jetzt = time(nullptr);
	tm l{}, h{};
	localtime_s(&l, &t);
	localtime_s(&h, &jetzt);
	char b[40];
	if (l.tm_year == h.tm_year && l.tm_yday == h.tm_yday)
		snprintf(b, sizeof(b), "%02d:%02d", l.tm_hour, l.tm_min);
	else
		strftime(b, sizeof(b), T("%d.%m. %H:%M").c_str(), &l);
	return b;
}

std::string AnzeigeName(const std::string &nr)
{
	std::string n = g_m.Name(nr);
	return n.empty() ? g_m.Rufnummer(nr) : n;
}

// Eingegebener Text, wie er gesendet würde: Zeilenenden vereinheitlicht, außen zugeschnitten
std::string EingabeText()
{
	int n = GetWindowTextLengthW(g_eingabe);
	std::wstring w((size_t)n + 1, L'\0');
	int got = GetWindowTextW(g_eingabe, w.data(), n + 1);
	w.resize((size_t)(got > 0 ? got : 0));
	return Zuschneiden(Zeilenenden(U(w)));
}

bool FensterVorn() { return g_win && IsWindowVisible(g_win) && ReiterVorn(Reiter::Nachrichten); }

// --- Anzeige ---

void UpdateStatus()
{
	std::wstring t = g_fehler;
	if (t.empty() && !g_m.initial())
		t = T(L"Wird geladen …");
	if (t.empty() && !g_zieleFehler.empty())
		t = g_zieleFehler;
	SetWindowTextW(g_status, t.c_str());
}

void UpdateEingabe()
{
	if (!g_win)
		return;
	std::string t = EingabeText();
	int n = Laenge(t);
	std::wstring z = std::to_wstring(n) + L"/" + std::to_wstring(kMaxZeichen);
	SetWindowTextW(g_zaehler, z.c_str());
	EnableWindow(g_senden, !g_offen.empty() && !g_sendet && KannSenden(t));
	EnableWindow(g_eingabe, !g_offen.empty());
	SetWindowTextW(g_sendefehler, g_sendeFehler.c_str());
}

struct Zeile { std::string nummer, name, vorschau; int ungelesen; };

void FuelleListe()
{
	if (!g_list)
		return;
	std::vector<Zeile> z;
	bool dabei = false;
	for (const Unterhaltung &u : g_m.Unterhaltungen()) {
		z.push_back({ u.nummer, u.anzeige(), u.letzte.id ? Kuerzen(g_m.Vorschau(u.letzte), 60, true) : u.rufnummer, u.ungelesen });
		if (u.nummer == g_offen)
			dabei = true;
	}
	if (!g_offen.empty() && !dabei)   // neue Unterhaltung ohne Nachrichten: oben einfügen
		z.insert(z.begin(), Zeile{ g_offen, AnzeigeName(g_offen), "", 0 });
	// Unverändert (z. B. nach einem Ladevorgang ohne Neues): Liste nicht anfassen, das vermeidet Flackern und
	// verschachtelte Auswahl-Meldungen
	std::vector<std::string> sig;
	for (const Zeile &x : z)
		sig.push_back(x.nummer + "\n" + x.name + "\n" + x.vorschau + "\n" + std::to_string(x.ungelesen));
	int sel = -1;
	for (size_t i = 0; i < z.size(); i++)
		if (z[i].nummer == g_offen)
			sel = (int)i;
	g_fuellt = true;
	if (sig != g_listeSig) {
		g_listeSig = sig;
		SendMessageW(g_list, WM_SETREDRAW, FALSE, 0);
		ListView_DeleteAllItems(g_list);
		g_zeilen.clear();
		for (size_t i = 0; i < z.size(); i++) {
			std::wstring name = W(z[i].name + (z[i].ungelesen > 0 ? " (" + std::to_string(z[i].ungelesen) + ")" : ""));
			std::wstring vor = W(z[i].vorschau);
			LVITEMW it{};
			it.mask = LVIF_TEXT;
			it.iItem = (int)i;
			it.pszText = (LPWSTR)(IstGruppe(z[i].nummer) ? L"\xE716" : IstAdresse(z[i].nummer) ? L"@" : L"●");   // E716 = Personen
			ListView_InsertItem(g_list, &it);
			ListView_SetItemText(g_list, (int)i, 1, (LPWSTR)name.c_str());
			ListView_SetItemText(g_list, (int)i, 2, (LPWSTR)vor.c_str());
			g_zeilen.push_back(z[i].nummer);
		}
		SendMessageW(g_list, WM_SETREDRAW, TRUE, 0);
		InvalidateRect(g_list, nullptr, TRUE);
	}
	if (sel >= 0 && ListView_GetItemState(g_list, sel, LVIS_SELECTED) == 0)
		ListView_SetItemState(g_list, sel, LVIS_SELECTED | LVIS_FOCUSED, LVIS_SELECTED | LVIS_FOCUSED);
	g_fuellt = false;
}

void FuelleVerlauf()
{
	if (!g_verlauf)
		return;
	std::wstring kopf = g_offen.empty() ? T(L"Keine Unterhaltung ausgewählt")
	                                    : W(AnzeigeName(g_offen) + (g_m.Name(g_offen).empty() ? "" : " · " + g_m.Rufnummer(g_offen)));
	SetWindowTextW(g_kopf, kopf.c_str());
	std::vector<Nachricht> v = g_m.Verlauf(g_offen);
	if (v.size() > 500)
		v.erase(v.begin(), v.end() - 500);
	std::string t;
	for (const Nachricht &m : v) {
		bool eigene = m.von == g_m.nummer();
		t += (eigene ? T("Ich") : AnzeigeName(m.autor.empty() ? m.von : m.autor)) + "  " + ZeitText(m.zeit);
		if (eigene)
			t += std::string("  ") + StatusMarke(StatusVon(m)) + (m.fehler.empty() ? "" : ": " + T(m.fehler));
		t += "\r\n";
		for (char c : m.text) {
			if (c == '\n')
				t += "\r\n";
			else
				t += c;
		}
		t += "\r\n\r\n";
	}
	std::wstring w = W(t);
	bool anderes = g_verlaufFuer != g_offen;
	if (!anderes && w == g_verlaufText)
		return;
	SCROLLINFO si{ sizeof(si), SIF_ALL };
	bool unten = !GetScrollInfo(g_verlauf, SB_VERT, &si) || si.nMax == 0 || si.nPos + (int)si.nPage >= si.nMax;
	int zeile = (int)SendMessageW(g_verlauf, EM_GETFIRSTVISIBLELINE, 0, 0);
	SetWindowTextW(g_verlauf, w.c_str());
	if (anderes || unten || v.size() > g_verlaufAnzahl) {
		SendMessageW(g_verlauf, EM_SETSEL, (WPARAM)-1, (LPARAM)-1);
		SendMessageW(g_verlauf, EM_SCROLLCARET, 0, 0);
	} else {
		SendMessageW(g_verlauf, EM_LINESCROLL, 0, zeile);
	}
	g_verlaufText = w;
	g_verlaufFuer = g_offen;
	g_verlaufAnzahl = v.size();
}

// Chat mit einem Kollegen, aus dem sich eine Gruppe machen lässt
bool KannErweitern(const std::string &nr)
{
	const auto &z = g_m.ziele();
	return g_m.KannGruppen() && !IstAdresse(nr) && std::any_of(z.begin(), z.end(), [&](const Ziel &x) { return x.nummer == nr; });
}

void Anzeigen()
{
	DialpadOnCallsChanged();   // Reiter „Nachrichten“ im Hauptfenster (Zahl ungelesen)
	if (!g_win)
		return;
	FuelleListe();
	FuelleVerlauf();
	UpdateStatus();
	UpdateEingabe();
	ShowWindow(g_gruppe, g_m.GruppeZu(g_offen) || KannErweitern(g_offen) ? SW_SHOWNA : SW_HIDE);
}

// --- Zurücksetzen, Laden ---

void Zuruecksetzen()
{
	g_gen++;
	g_m.Zuruecksetzen();
	g_offen.clear();
	g_fehler.clear();
	g_zieleFehler.clear();
	g_sendeFehler.clear();
	g_gemeldet.clear();
	g_laedt = g_nochmal = g_sendet = false;
	g_verlaufText.clear();
	g_verlaufFuer.clear();
	g_verlaufAnzahl = 0;
	g_listeSig.clear();
	g_zeilen.clear();
	if (g_win) {
		g_fuellt = true;
		ListView_DeleteAllItems(g_list);
		g_fuellt = false;
		SetWindowTextW(g_verlauf, L"");
		SetWindowTextW(g_kopf, T(L"Keine Unterhaltung ausgewählt"));
		ShowWindow(g_gruppe, SW_HIDE);
		SetWindowTextW(g_eingabe, L"");
	}
	Anzeigen();
}

void MarkiereGelesen()
{
	if (!g_an || g_offen.empty() || !FensterVorn())
		return;
	std::string mit = g_offen;
	long long bis = g_m.OffenBis(mit);
	if (bis == 0)
		return;
	auto it = g_gemeldet.find(mit);
	if (it != g_gemeldet.end() && it->second >= bis)
		return;   // diese Meldung ist schon unterwegs
	g_gemeldet[mit] = bis;
	int gen = g_gen;
	RunInBackground([mit, bis, gen] {
		HttpResult r = ClientAPI::ChatGelesen(mit, bis);
		std::string err = r.ok() ? "" : (r.error.empty() ? T("Fehler") : r.error);
		RunOnMain([mit, bis, gen, err] {
			if (gen != g_gen)
				return;
			g_gemeldet.erase(mit);
			if (!err.empty()) {   // lokal nichts ändern: die Nachricht bleibt ungelesen
				Log(TF("Chat: gelesen melden fehlgeschlagen ({0})", { err }));
				return;
			}
			g_m.GelesenBestaetigt(mit, bis);
			Anzeigen();
			MarkiereGelesen();   // inzwischen Eingegangenes
		});
	});
}

void Oeffnen(const std::string &roh);

// Infobereich-Meldung für neu eingegangene Nachrichten, ein Klick öffnet die Unterhaltung; im Gespräch ohne Ton (NIIF_NOSOUND)
void Benachrichtigen(const std::vector<Nachricht> &neu)
{
	std::vector<const Nachricht *> offen;
	for (const Nachricht &m : neu)
		if (!(FensterVorn() && m.von == g_offen))
			offen.push_back(&m);
	// Nachricht in der offenen Unterhaltung: keine Meldung, nur ein kurzer Ton (abschaltbar; nicht im Gespräch)
	if (offen.empty()) {
		bool ton;
		{
			std::lock_guard<std::mutex> l(g_settingsLock);
			ton = g_settings.chatTon;
		}
		if (!neu.empty() && ton && g_sip.calls().empty())
			PlaySoundW(L"Notification.IM", nullptr, SND_ALIAS | SND_ASYNC | SND_NODEFAULT);
		return;
	}
	std::vector<std::string> absender;
	for (const Nachricht *m : offen)
		if (std::find(absender.begin(), absender.end(), m->von) == absender.end())
			absender.push_back(m->von);
	std::wstring titel, text;
	if (offen.size() == 1) {
		titel = W(Kuerzen(AnzeigeName(offen[0]->von), 30, true));
		text = W(Kuerzen(g_m.Vorschau(*offen[0]), 100, true));
	} else {
		titel = W(TF("{0} neue Nachrichten", { std::to_string(offen.size()) }));
		std::string von;
		for (const std::string &a : absender)
			von += (von.empty() ? "" : ", ") + AnzeigeName(a);
		text = W(TF("von {0}", { Kuerzen(von, 100, true) }));
	}
	std::string von = offen.back()->von;
	TrayBalloon(titel, text, !g_sip.calls().empty(), [von] {
		ShowChat();
		Oeffnen(von);
	});
}

void LadenFertig(int gen, bool ok, const std::string &f, const std::vector<Seite> &seiten)
{
	if (gen != g_gen || !g_an)
		return;
	g_laedt = false;
	std::vector<Nachricht> neu;
	bool erstes = !g_m.initial();
	for (const Seite &s : seiten)   // jede erfolgreich geholte Seite zählt, auch wenn eine spätere scheiterte
		g_m.Uebernehmen(s, erstes, neu);
	if (ok) {
		g_m.InitialFertig();
		g_fehler.clear();
	} else {
		g_fehler = W(f);
		Log(TF("Chat: Laden fehlgeschlagen ({0})", { f }));
	}
	Anzeigen();
	MarkiereGelesen();
	Benachrichtigen(neu);   // auch Seiten, die vor einem Fehler geladen wurden
	if (!ok) {
		// später noch einmal versuchen (ein Ereignis aus dem Long-Poll kommt nur bei Änderungen)
		if (!g_wiederholung) {
			g_wiederholung = true;
			RunInBackground([] {
				Sleep(20000);
				RunOnMain([] {
					g_wiederholung = false;
					ChatLaden();
				});
			});
		}
	} else if (g_nochmal) {
		g_nochmal = false;
		ChatLaden();
	}
}

Ergebnis Holen(long long seit)
{
	Ergebnis e;
	HttpResult r = ClientAPI::Chat(seit);
	e.ok = r.ok() && ParseSeite(r.body, e.seite);
	if (!e.ok)
		e.fehler = r.error.empty() ? T("Antwort von telrise nicht lesbar") : r.error;
	return e;
}

void ZieleLaden()
{
	if (!g_an)
		return;
	int gen = g_gen;
	RunInBackground([gen] {
		HttpResult r = ClientAPI::ChatZiele();
		std::vector<Ziel> z;
		bool ok = r.ok() && ParseZiele(r.body, z);
		EigeneAdresse eigene = ok ? ParseEigeneAdresse(r.body) : EigeneAdresse{};
		std::string err = ok ? "" : (r.error.empty() ? T("Antwort von telrise nicht lesbar") : r.error);
		RunOnMain([gen, ok, z, eigene, err] {
			if (gen != g_gen)
				return;
			if (ok) {
				g_m.SetzeZiele(z);
				g_m.SetzeEigeneAdresse(eigene);
				g_zieleFehler.clear();
			} else {
				g_zieleFehler = W(err);
			}
			Anzeigen();
		});
	});
}

// --- Auswählen, Senden ---

void Oeffnen(const std::string &roh)
{
	std::string nr = chat::Normal(roh);   // Unterhaltungen tragen die normalisierte Nummer (letzte 8 Ziffern)
	if (nr.empty() || nr == g_offen)
		return;
	g_offen = nr;
	g_sendeFehler.clear();
	if (g_win)
		SetWindowTextW(g_eingabe, L"");
	Anzeigen();
	MarkiereGelesen();
}

void SendenAnfordern()
{
	std::string t = EingabeText();
	if (g_offen.empty() || g_sendet || !KannSenden(t))
		return;
	g_sendet = true;
	g_sendeFehler.clear();
	UpdateEingabe();
	std::string an = g_offen;
	int gen = g_gen;
	int zeichen = Laenge(t);
	RunInBackground([an, t, gen, zeichen] {
		HttpResult r = ClientAPI::ChatSenden(an, t);
		Nachricht m;
		bool ok = r.ok() && ParseGesendet(r.body, m);
		std::string err = ok ? "" : (r.error.empty() ? T("Antwort von telrise nicht lesbar") : r.error);
		if (ok)
			Log(TF("Chat: gesendet an {0} ({1} Zeichen)", { (IstGruppe(an) ? std::string(T("eine Gruppe")) : IstAdresse(an) ? std::string(T("eine Adresse")) : an), std::to_string(zeichen) }));   // nie der Text
		RunOnMain([an, t, gen, ok, m, err] {
			if (gen != g_gen)
				return;
			g_sendet = false;
			if (ok) {
				g_m.Gesendet(m);
				if (EingabeText() == t && g_offen == an)   // inzwischen weitergetippt oder gewechselt: nichts löschen
					SetWindowTextW(g_eingabe, L"");
			} else {
				g_sendeFehler = W(err);
			}
			Anzeigen();
		});
	});
}

// Kleines Eingabefenster für eine Adresse draußen (name@domain), ohne Ressource im Programm
struct AdressDialog { std::wstring hinweis; std::string adresse; };

INT_PTR CALLBACK AdressProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	enum { ID_ADRESSE = 100 };
	switch (msg) {
	case WM_INITDIALOG: {
		auto *d = (AdressDialog *)lp;
		SetWindowLongPtrW(h, GWLP_USERDATA, (LONG_PTR)d);
		SetWindowTextW(h, T(L"Nachricht an eine Adresse"));
		RECT r{ 0, 0, S(360), S(124) };
		AdjustWindowRectEx(&r, (DWORD)GetWindowLongPtrW(h, GWL_STYLE), FALSE, (DWORD)GetWindowLongPtrW(h, GWL_EXSTYLE));
		RECT p{};
		GetWindowRect(GetParent(h), &p);
		int w = r.right - r.left, hoch = r.bottom - r.top;
		SetWindowPos(h, nullptr, (p.left + p.right - w) / 2, (p.top + p.bottom - hoch) / 2, w, hoch, SWP_NOZORDER);
		HWND e = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
		                         S(12), S(12), S(336), S(26), h, (HMENU)(INT_PTR)ID_ADRESSE, g_app.inst, nullptr);
		SendMessageW(e, EM_SETCUEBANNER, TRUE, (LPARAM)L"name@domain");
		SendMessageW(e, EM_SETLIMITTEXT, 320, 0);
		CreateWindowExW(0, L"STATIC", d->hinweis.c_str(), WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP, S(12), S(46), S(336),
		                S(20), h, nullptr, g_app.inst, nullptr);
		CreateWindowExW(0, L"BUTTON", T(L"Weiter"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_DISABLED | BS_DEFPUSHBUTTON,
		                S(148), S(82), S(96), S(28), h, (HMENU)(INT_PTR)IDOK, g_app.inst, nullptr);
		CreateWindowExW(0, L"BUTTON", T(L"Abbrechen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, S(252), S(82),
		                S(96), S(28), h, (HMENU)(INT_PTR)IDCANCEL, g_app.inst, nullptr);
		SetDialogFont(h);
		SetFocus(e);
		return FALSE;
	}
	case WM_COMMAND: {
		wchar_t b[400]{};
		GetDlgItemTextW(h, ID_ADRESSE, b, 400);
		std::string a = U(b);
		if (LOWORD(wp) == ID_ADRESSE && HIWORD(wp) == EN_CHANGE) {
			EnableWindow(GetDlgItem(h, IDOK), GueltigeAdresse(a));
			return TRUE;
		}
		if (LOWORD(wp) == IDOK && GueltigeAdresse(a)) {
			((AdressDialog *)GetWindowLongPtrW(h, GWLP_USERDATA))->adresse = a;
			EndDialog(h, IDOK);
			return TRUE;
		}
		if (LOWORD(wp) == IDCANCEL) {
			EndDialog(h, IDCANCEL);
			return TRUE;
		}
		break;
	}
	}
	return FALSE;
}

void AdresseEingeben()
{
	// Vorlage ohne Steuerelemente: DLGTEMPLATE, danach Menü, Klasse und Titel leer (die Felder legt WM_INITDIALOG an)
	alignas(DWORD) struct { DLGTEMPLATE t; WORD leer[3]; } v{};
	v.t.style = WS_POPUP | WS_CAPTION | WS_SYSMENU | DS_MODALFRAME;
	v.t.cx = 200;
	v.t.cy = 70;
	AdressDialog d;
	d.hinweis = W(TF("Absender: {0}", { g_m.eigeneAdresse().adresse }));
	if (DialogBoxIndirectParamW(g_app.inst, &v.t, GetAncestor(g_win, GA_ROOT), AdressProc, (LPARAM)&d) == IDOK)
		Oeffnen(d.adresse);
}

// Gruppe anlegen (id leer) oder ändern: Name, Liste der Kollegen mit Häkchen, verlassen
struct GruppeDialog {
	Gruppe g;
	std::vector<std::pair<std::string, std::string>> wahl;   // Nummer, Name
	bool verlassen = false;
};

INT_PTR CALLBACK GruppeProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	enum { ID_NAME = 100, ID_WAHL, ID_VERLASSEN };
	auto *d = (GruppeDialog *)GetWindowLongPtrW(h, GWLP_USERDATA);
	auto pruefen = [h] {
		int an = 0;
		HWND l = GetDlgItem(h, ID_WAHL);
		for (int i = 0; i < ListView_GetItemCount(l); i++)
			an += ListView_GetCheckState(l, i) ? 1 : 0;
		EnableWindow(GetDlgItem(h, IDOK), an > 0 && GetWindowTextLengthW(GetDlgItem(h, ID_NAME)) > 0);
	};
	switch (msg) {
	case WM_INITDIALOG: {
		d = (GruppeDialog *)lp;
		SetWindowTextW(h, d->g.id.empty() ? T(L"Neue Gruppe") : T(L"Gruppe"));
		RECT r{ 0, 0, S(360), S(400) };
		AdjustWindowRectEx(&r, (DWORD)GetWindowLongPtrW(h, GWL_STYLE), FALSE, (DWORD)GetWindowLongPtrW(h, GWL_EXSTYLE));
		RECT p{};
		GetWindowRect(GetParent(h), &p);
		int w = r.right - r.left, hoch = r.bottom - r.top;
		SetWindowPos(h, nullptr, (p.left + p.right - w) / 2, (p.top + p.bottom - hoch) / 2, w, hoch, SWP_NOZORDER);
		HWND e = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", W(d->g.name).c_str(), WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL,
		                         S(12), S(12), S(336), S(26), h, (HMENU)(INT_PTR)ID_NAME, g_app.inst, nullptr);
		SendMessageW(e, EM_SETCUEBANNER, TRUE, (LPARAM)(LPCWSTR)std::wstring(T(L"Name der Gruppe")).c_str());
		SendMessageW(e, EM_SETLIMITTEXT, 60, 0);
		HWND l = CreateWindowExW(WS_EX_CLIENTEDGE, WC_LISTVIEWW, L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | LVS_REPORT |
		                         LVS_SINGLESEL | LVS_NOCOLUMNHEADER, S(12), S(48), S(336), S(300), h, (HMENU)(INT_PTR)ID_WAHL,
		                         g_app.inst, nullptr);
		ListView_SetExtendedListViewStyle(l, LVS_EX_CHECKBOXES | LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);
		LVCOLUMNW col{};
		col.mask = LVCF_WIDTH;
		col.cx = S(336) - GetSystemMetrics(SM_CXVSCROLL) - S(6);
		ListView_InsertColumn(l, 0, &col);
		for (size_t i = 0; i < d->wahl.size(); i++) {
			std::wstring t = W(d->wahl[i].second);
			LVITEMW it{};
			it.mask = LVIF_TEXT;
			it.iItem = (int)i;
			it.pszText = (LPWSTR)t.c_str();
			ListView_InsertItem(l, &it);
			const auto &m = d->g.mitglieder;
			ListView_SetCheckState(l, (int)i, std::find(m.begin(), m.end(), d->wahl[i].first) != m.end());
		}
		if (!d->g.id.empty())
			CreateWindowExW(0, L"BUTTON", T(L"Verlassen …"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, S(12), S(360),
			                S(110), S(28), h, (HMENU)(INT_PTR)ID_VERLASSEN, g_app.inst, nullptr);
		CreateWindowExW(0, L"BUTTON", T(L"Speichern"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
		                S(148), S(360), S(96), S(28), h, (HMENU)(INT_PTR)IDOK, g_app.inst, nullptr);
		CreateWindowExW(0, L"BUTTON", T(L"Abbrechen"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, S(252), S(360),
		                S(96), S(28), h, (HMENU)(INT_PTR)IDCANCEL, g_app.inst, nullptr);
		SetWindowLongPtrW(h, GWLP_USERDATA, (LONG_PTR)d);   // erst jetzt: vorher melden sich die Felder schon
		SetDialogFont(h);
		pruefen();
		SetFocus(e);
		return FALSE;
	}
	case WM_NOTIFY:
		if (d && ((NMHDR *)lp)->idFrom == ID_WAHL && ((NMHDR *)lp)->code == LVN_ITEMCHANGED)
			pruefen();
		break;
	case WM_COMMAND:
		if (!d)
			break;
		if (LOWORD(wp) == ID_NAME && HIWORD(wp) == EN_CHANGE) {
			pruefen();
			return TRUE;
		}
		if (LOWORD(wp) == ID_VERLASSEN) {
			if (MessageBoxW(h, T(L"Gruppe verlassen? Du bekommst danach keine Nachrichten dieser Gruppe mehr."), L"Telrise Softphone",
			                MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) == IDYES) {
				d->verlassen = true;
				EndDialog(h, IDOK);
			}
			return TRUE;
		}
		if (LOWORD(wp) == IDOK && IsWindowEnabled(GetDlgItem(h, IDOK))) {
			wchar_t b[200]{};
			GetDlgItemTextW(h, ID_NAME, b, 200);
			d->g.name = U(b);
			d->g.mitglieder.clear();
			for (size_t i = 0; i < d->wahl.size(); i++)
				if (ListView_GetCheckState(GetDlgItem(h, ID_WAHL), (int)i))
					d->g.mitglieder.push_back(d->wahl[i].first);
			EndDialog(h, IDOK);
			return TRUE;
		}
		if (LOWORD(wp) == IDCANCEL) {
			EndDialog(h, IDCANCEL);
			return TRUE;
		}
		break;
	}
	return FALSE;
}

// id leer = neue Gruppe, `mit` ist darin schon angehakt
void GruppeBearbeiten(const std::string &id, const std::string &mit = "")
{
	GruppeDialog d;
	if (const Gruppe *g = g_m.GruppeZu(id))
		d.g = *g;
	else if (!id.empty())
		return;
	else if (!mit.empty())
		d.g.mitglieder.push_back(mit);
	for (const Ziel &z : g_m.ziele())
		d.wahl.push_back({ z.nummer, z.anzeige() });
	for (const std::string &n : d.g.mitglieder)   // wer schon dabei ist, aber keine App mehr hat
		if (n != g_m.nummer() && std::none_of(d.wahl.begin(), d.wahl.end(), [&](const auto &x) { return x.first == n; }))
			d.wahl.push_back({ n, AnzeigeName(n) });
	alignas(DWORD) struct { DLGTEMPLATE t; WORD leer[3]; } v{};
	v.t.style = WS_POPUP | WS_CAPTION | WS_SYSMENU | DS_MODALFRAME;
	v.t.cx = 200;
	v.t.cy = 200;
	if (DialogBoxIndirectParamW(g_app.inst, &v.t, GetAncestor(g_win, GA_ROOT), GruppeProc, (LPARAM)&d) != IDOK)
		return;
	int gen = g_gen;
	RunInBackground([d, gen] {
		HttpResult r = d.verlassen ? ClientAPI::ChatGruppeVerlassen(d.g.id) : ClientAPI::ChatGruppe(d.g.id, d.g.name, d.g.mitglieder);
		Gruppe g;
		bool ok = r.ok() && ParseGespeicherteGruppe(r.body, g);
		std::string err = ok ? "" : (r.error.empty() ? T("Antwort von telrise nicht lesbar") : r.error);
		RunOnMain([d, gen, ok, g, err] {
			if (gen != g_gen)
				return;
			if (!ok) {
				MessageBoxW(GetAncestor(g_win, GA_ROOT), W(err).c_str(), L"Telrise Softphone", MB_OK | MB_ICONWARNING);
				return;
			}
			if (d.verlassen) {
				if (g_offen == g.id) {
					g_offen.clear();
					SetWindowTextW(g_eingabe, L"");
				}
			} else {
				g_m.GruppeGespeichert(g);
				Oeffnen(g.id);
			}
			Anzeigen();
			ChatLaden();
		});
	});
}

void NeueNachricht()
{
	if (g_m.ziele().empty() && !g_m.eigeneAdresse().moeglich) {
		if (g_zieleFehler.empty())
			g_zieleFehler = T(L"Keine Anschlüsse mit App");
		UpdateStatus();
		ZieleLaden();   // beim nächsten Klick stimmt die Liste vielleicht
		return;
	}
	static bool offen = false;   // nicht verschachtelt öffnen
	if (offen)
		return;
	struct Guard { Guard() { offen = true; } ~Guard() { offen = false; } } guard;
	std::vector<Ziel> z = g_m.ziele();   // Kopie: das Menü lässt Nachrichten durch
	std::vector<Gruppe> gr = g_m.gruppen();
	HMENU m = CreatePopupMenu();
	if (g_m.KannGruppen() && !z.empty()) {
		AppendMenuW(m, MF_STRING, CMD_GRUPPE_NEU, T(L"Neue Gruppe …"));
		for (size_t i = 0; i < gr.size(); i++)
			AppendMenuW(m, MF_STRING, CMD_GRUPPE_BASE + (UINT)i, W(gr[i].name + "  (" + g_m.Rufnummer(gr[i].id) + ")").c_str());
		AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
	}
	if (g_m.eigeneAdresse().moeglich) {
		bool da = !g_m.eigeneAdresse().adresse.empty();
		AppendMenuW(m, MF_STRING | (da ? 0 : MF_GRAYED), CMD_ADRESSE,
		            da ? T(L"Adresse eingeben …") : T(L"Adresse eingeben … (für diese Nummer keine eingetragen)"));
		if (!z.empty())
			AppendMenuW(m, MF_SEPARATOR, 0, nullptr);
	}
	for (size_t i = 0; i < z.size(); i++) {
		std::string t = z[i].name.empty() ? z[i].angezeigteNummer() : z[i].name + "  (" + z[i].angezeigteNummer() + ")";
		AppendMenuW(m, MF_STRING, CMD_ZIEL_BASE + (UINT)i, W(t).c_str());
	}
	RECT rc{};
	GetWindowRect(g_neu, &rc);
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY, rc.left, rc.bottom, 0, g_win, nullptr);
	DestroyMenu(m);
	PostMessageW(g_win, WM_NULL, 0, 0);
	if (cmd == CMD_GRUPPE_NEU)
		GruppeBearbeiten("");
	else if (cmd >= CMD_GRUPPE_BASE && cmd < CMD_GRUPPE_BASE + gr.size())
		Oeffnen(gr[cmd - CMD_GRUPPE_BASE].id);
	else if (cmd == CMD_ADRESSE)
		AdresseEingeben();
	else if (cmd >= CMD_ZIEL_BASE && cmd < CMD_ZIEL_BASE + z.size())
		Oeffnen(z[cmd - CMD_ZIEL_BASE].nummer);
}

// Unterhaltung in den Papierkorb, zurück oder endgültig löschen (nur für die eigene Nummer)
void Loeschen(const std::string &nr, const std::string &aktion)
{
	long long bis = aktion == "papierkorb" ? g_m.Hoechste(nr) : 0;
	if (aktion == "papierkorb" && bis == 0)
		return;
	int gen = g_gen;
	RunInBackground([nr, aktion, bis, gen] {
		HttpResult r = ClientAPI::ChatLoeschen(nr, aktion, bis);
		std::string err = r.ok() ? "" : (r.error.empty() ? T("Fehler") : r.error);
		RunOnMain([nr, aktion, gen, err] {
			if (gen != g_gen)
				return;
			if (!err.empty()) {
				g_fehler = W(err);
				UpdateStatus();
				return;
			}
			if (aktion == "papierkorb" && g_offen == nr) {
				g_offen.clear();
				SetWindowTextW(g_eingabe, L"");
			}
			ChatLaden();
		});
	});
}

// Rechtsklick auf die Liste: Unterhaltung löschen, darunter der Papierkorb
void ListenMenue(int zeile)
{
	if (!g_m.KannLoeschen())
		return;
	std::string nr = zeile >= 0 && (size_t)zeile < g_zeilen.size() ? g_zeilen[(size_t)zeile] : "";
	std::vector<Unterhaltung> korb = g_m.Papierkorb();   // Kopie: das Menü lässt Nachrichten durch
	if (korb.size() > 200)
		korb.resize(200);
	HMENU m = CreatePopupMenu();
	if (g_m.GruppeZu(nr))
		AppendMenuW(m, MF_STRING, CMD_GRUPPE, T(L"Gruppe bearbeiten …"));
	if (!nr.empty() && g_m.Hoechste(nr) > 0)
		AppendMenuW(m, MF_STRING, CMD_LOESCHEN, T(L"In den Papierkorb"));
	HMENU k = CreatePopupMenu();
	for (size_t i = 0; i < korb.size(); i++) {
		HMENU u = CreatePopupMenu();
		AppendMenuW(u, MF_STRING, CMD_KORB_BASE + 2 * (UINT)i, T(L"Wiederherstellen"));
		AppendMenuW(u, MF_STRING, CMD_KORB_BASE + 2 * (UINT)i + 1, T(L"Endgültig löschen …"));
		AppendMenuW(k, MF_POPUP, (UINT_PTR)u, W(korb[i].anzeige()).c_str());
	}
	AppendMenuW(m, MF_POPUP | (korb.empty() ? MF_GRAYED : 0), (UINT_PTR)k, T(L"Papierkorb"));
	POINT p;
	GetCursorPos(&p);
	UINT cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY, p.x, p.y, 0, g_win, nullptr);
	DestroyMenu(m);   // samt Untermenüs
	if (cmd == CMD_GRUPPE) {
		GruppeBearbeiten(nr);
	} else if (cmd == CMD_LOESCHEN) {
		Loeschen(nr, "papierkorb");
	} else if (cmd >= CMD_KORB_BASE && cmd < CMD_KORB_BASE + 2 * korb.size()) {
		const Unterhaltung &u = korb[(cmd - CMD_KORB_BASE) / 2];
		if ((cmd - CMD_KORB_BASE) % 2 == 0)
			Loeschen(u.nummer, "zurueck");
		else if (MessageBoxW(g_win, W(TF("Unterhaltung mit {0} endgültig löschen?", { u.anzeige() })).c_str(), L"Telrise Softphone",
		                     MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) == IDYES)
			Loeschen(u.nummer, "endgueltig");
	}
}

// --- Fenster ---

// Eingabefeld: ein mehrzeiliges EDIT meldet WM_GETDLGCODE mit DLGC_WANTALLKEYS, IsDialogMessage kommt deshalb nie
// zum Standardknopf. Enter sendet hier selbst, Strg+Enter fügt eine neue Zeile ein. Das WM_CHAR zu Enter
// (\r, bei Strg+Enter \n) wird geschluckt, sonst entstünde zusätzlich ein Zeilenumbruch.
LRESULT CALLBACK EingabeProc(HWND h, UINT msg, WPARAM wp, LPARAM lp, UINT_PTR, DWORD_PTR)
{
	switch (msg) {
	case WM_KEYDOWN:
		if (wp == VK_RETURN) {
			if (EnterWirkung((GetKeyState(VK_CONTROL) & 0x8000) != 0) == EnterAktion::Senden)
				SendenAnfordern();
			else
				SendMessageW(h, EM_REPLACESEL, TRUE, (LPARAM)L"\r\n");
			return 0;
		}
		break;
	case WM_CHAR:
		if (wp == L'\r' || wp == L'\n')
			return 0;
		break;
	case WM_NCDESTROY:
		RemoveWindowSubclass(h, EingabeProc, 1);
		break;
	}
	return DefSubclassProc(h, msg, wp, lp);
}

// Symbol vor dem Namen: Punkt in der Farbe des Zustands, Gruppen in der Symbolschrift
LRESULT ListeZeichnen(NMLVCUSTOMDRAW *cd)
{
	static HFONT symbole = [] {
		LOGFONTW f{};
		GetObjectW((HFONT)SendMessageW(g_list, WM_GETFONT, 0, 0), sizeof(f), &f);
		wcscpy_s(f.lfFaceName, L"Segoe MDL2 Assets");
		f.lfCharSet = DEFAULT_CHARSET;
		return CreateFontIndirectW(&f);
	}();
	switch (cd->nmcd.dwDrawStage) {
	case CDDS_PREPAINT: return CDRF_NOTIFYITEMDRAW;
	case CDDS_ITEMPREPAINT: return CDRF_NOTIFYSUBITEMDRAW;
	case CDDS_ITEMPREPAINT | CDDS_SUBITEM: {
		size_t i = (size_t)cd->nmcd.dwItemSpec;
		if (i >= g_zeilen.size())
			break;
		bool gruppe = IstGruppe(g_zeilen[i]), symbol = cd->iSubItem == 0;
		SelectObject(cd->nmcd.hdc, symbol && gruppe ? symbole : (HFONT)SendMessageW(g_list, WM_GETFONT, 0, 0));
		if (symbol && !IstAdresse(g_zeilen[i])) {
			unsigned c = KollegenFarbe(g_zeilen[i]);
			cd->clrText = RGB((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF);
		} else {
			cd->clrText = GetSysColor(symbol ? COLOR_GRAYTEXT : COLOR_WINDOWTEXT);
		}
		return CDRF_NEWFONT;
	}
	}
	return CDRF_DODEFAULT;
}

void LayoutWin()
{
	if (!g_win || !g_status)   // WM_SIZE kommt schon während CreateWindowEx
		return;
	RECT rc;
	GetClientRect(g_win, &rc);
	int pad = S(10), bh = S(28), sh = S(20);
	int lw = S(260);
	if (lw > rc.right / 2)
		lw = rc.right / 2;
	int statusY = rc.bottom - pad - sh;
	int listH = statusY - pad - bh - pad - pad;
	if (listH < S(60))
		listH = S(60);
	MoveWindow(g_list, pad, pad, lw, listH, TRUE);
	MoveWindow(g_neu, pad, pad + listH + pad, lw, bh, TRUE);
	int rx = pad + lw + pad, rw = rc.right - rx - pad;
	if (rw < S(100))
		rw = S(100);
	int inH = S(52), btnW = S(90);
	int inTop = statusY - pad - inH;
	int fehlerY = inTop - S(18) - S(2);
	MoveWindow(g_kopf, rx, pad, rw - S(88), S(20), TRUE);
	MoveWindow(g_gruppe, rx + rw - S(80), pad - S(5), S(80), S(25), TRUE);
	int vTop = pad + S(24), vH = fehlerY - S(4) - vTop;
	MoveWindow(g_verlauf, rx, vTop, rw, vH < S(40) ? S(40) : vH, TRUE);
	MoveWindow(g_sendefehler, rx, fehlerY, rw, S(18), TRUE);
	MoveWindow(g_eingabe, rx, inTop, rw - btnW - pad, inH, TRUE);
	MoveWindow(g_senden, rx + rw - btnW, inTop, btnW, bh, TRUE);
	MoveWindow(g_zaehler, rx + rw - btnW, inTop + bh + S(2), btnW, S(18), TRUE);
	MoveWindow(g_status, pad, statusY, rc.right - 2 * pad, sh, TRUE);
	int w0 = lw * 2 / 5;   // Spalten der Liste
	ListView_SetColumnWidth(g_list, 0, S(26));
	ListView_SetColumnWidth(g_list, 1, w0);
	ListView_SetColumnWidth(g_list, 2, lw - S(26) - w0 - GetSystemMetrics(SM_CXVSCROLL) - S(4));
}

LRESULT CALLBACK Proc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg) {
	case WM_SIZE:
		LayoutWin();
		return 0;
	case WM_SHOWWINDOW:
		KollegenBeobachten(wp != FALSE);
		if (wp) {
			ChatLaden();
			ZieleLaden();
		}
		break;
	case WM_REITER_AKTIV:   // Hauptfenster aktiviert bzw. Reiter gewählt
		MarkiereGelesen();
		return 0;
	case WM_COMMAND:
		switch (LOWORD(wp)) {
		case ID_SENDEN:
		case IDOK: SendenAnfordern(); return 0;
		case IDCANCEL: ReiterZurueck(); return 0;
		case ID_NEU: NeueNachricht(); return 0;
		case ID_GRUPPE:
			if (g_m.GruppeZu(g_offen))
				GruppeBearbeiten(std::string(g_offen));
			else if (KannErweitern(g_offen))
				GruppeBearbeiten("", std::string(g_offen));
			return 0;
		case ID_EINGABE:
			if (HIWORD(wp) == EN_CHANGE) {
				g_sendeFehler.clear();   // neuer Text: alter Sendefehler gilt nicht mehr
				UpdateEingabe();
			}
			return 0;
		}
		break;
	case WM_CTLCOLORSTATIC:
		if ((HWND)lp == g_sendefehler) {
			SetTextColor((HDC)wp, RGB(0xC0, 0x20, 0x20));
			SetBkMode((HDC)wp, TRANSPARENT);
			return (LRESULT)GetSysColorBrush(COLOR_WINDOW);
		}
		break;
	case WM_NOTIFY: {
		auto *nm = (NMHDR *)lp;
		if (nm->idFrom == ID_LIST && nm->code == NM_CUSTOMDRAW)
			return ListeZeichnen((NMLVCUSTOMDRAW *)lp);
		if (nm->idFrom == ID_LIST && nm->code == NM_RCLICK) {
			ListenMenue(((NMITEMACTIVATE *)lp)->iItem);
			return 0;
		}
		if (nm->idFrom == ID_LIST && nm->code == LVN_ITEMCHANGED && !g_fuellt) {
			auto *lv = (NMLISTVIEW *)lp;
			if ((lv->uChanged & LVIF_STATE) && (lv->uNewState & LVIS_SELECTED) && lv->iItem >= 0 &&
			    (size_t)lv->iItem < g_zeilen.size())
				Oeffnen(g_zeilen[(size_t)lv->iItem]);
		}
		break;
	}
	case WM_CLOSE:   // Esc im mehrzeiligen Feld schickt WM_CLOSE ans Elternfenster; nie zerstören
		ReiterZurueck();
		return 0;
	}
	return DefWindowProcW(h, msg, wp, lp);
}

} // namespace

bool ChatAn() { return g_an; }

void ChatZustaendeNeu()
{
	if (g_list)
		InvalidateRect(g_list, nullptr, FALSE);
}

int ChatUngelesen() { return g_an ? g_m.UngelesenGesamt() : 0; }

void ChatAnAus(bool an)
{
	if (an == g_an) {
		if (an)
			ChatLaden();   // z. B. andere Nummer in den Einstellungen: ChatLaden erkennt den Wechsel und lädt neu
		return;
	}
	g_an = an;
	DialpadOnCallsChanged();   // Reiter „Nachrichten“ ein- oder ausblenden
	if (!an) {
		Zuruecksetzen();
		if (g_win && IsWindowVisible(g_win))
			ReiterZurueck();   // Reiter „Nachrichten“ gibt es nicht mehr
		return;
	}
	ChatLaden();
	ZieleLaden();
}

void ChatLaden()
{
	if (!g_an)
		return;
	Settings st = SettingsCopy();
	if (!st.hasTelrise() || st.extensionNumber.empty())
		return;
	if (g_m.nummer() != chat::Normal(st.extensionNumber)) {   // andere Nummer: alles Gespeicherte gilt nicht mehr
		Zuruecksetzen();
		g_m.SetzeNummer(st.extensionNumber);
	}
	if (g_laedt) {
		g_nochmal = true;   // läuft schon: danach noch einmal
		return;
	}
	g_laedt = true;
	g_nochmal = false;
	long long seit = g_m.stand() < 0 ? 0 : g_m.stand();
	int gen = g_gen;
	RunInBackground([seit, gen] {
		std::vector<Seite> seiten;
		std::string f;
		bool ok = SeitenAbrufen(Holen, seit, seiten, f);
		RunOnMain([gen, ok, f, seiten] { LadenFertig(gen, ok, f, seiten); });
	});
}

void ShowChat()
{
	if (!g_an)
		return;
	if (!g_win) {
		g_win = ReiterBereichErzeugen(L"TelriseChat", Proc);   // Reiter „Nachrichten“ im Hauptfenster
		g_list = CreateWindowExW(0, WC_LISTVIEWW, L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | LVS_REPORT | LVS_SINGLESEL |
		                         LVS_SHOWSELALWAYS | LVS_NOCOLUMNHEADER, 0, 0, 10, 10, g_win, (HMENU)(INT_PTR)ID_LIST,
		                         g_app.inst, nullptr);
		ListView_SetExtendedListViewStyle(g_list, LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);
		for (int i = 0; i < 3; i++) {   // Symbol, Name, Vorschau
			LVCOLUMNW col{};
			col.mask = LVCF_WIDTH;
			col.cx = S(100);
			ListView_InsertColumn(g_list, i, &col);
		}
		g_neu = CreateWindowExW(0, L"BUTTON", T(L"Neue Nachricht"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, 0, 0,
		                        10, 10, g_win, (HMENU)(INT_PTR)ID_NEU, g_app.inst, nullptr);
		g_kopf = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP, 0, 0, 10, 10, g_win, nullptr,
		                         g_app.inst, nullptr);
		g_gruppe = CreateWindowExW(0, L"BUTTON", T(L"Gruppe"), WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON, 0, 0, 10, 10, g_win,
		                           (HMENU)(INT_PTR)ID_GRUPPE, g_app.inst, nullptr);
		g_verlauf = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
		                            ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL, 0, 0, 10, 10, g_win,
		                            (HMENU)(INT_PTR)ID_VERLAUF, g_app.inst, nullptr);
		SendMessageW(g_verlauf, EM_SETLIMITTEXT, 0x7FFFFFFE, 0);   // Standard wären 30000 Zeichen
		g_sendefehler = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP, 0, 0, 10, 10, g_win,
		                                (HMENU)(INT_PTR)ID_SENDEFEHLER, g_app.inst, nullptr);
		g_eingabe = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
		                            ES_MULTILINE | ES_AUTOVSCROLL, 0, 0, 10, 10, g_win, (HMENU)(INT_PTR)ID_EINGABE,
		                            g_app.inst, nullptr);
		SetWindowSubclass(g_eingabe, EingabeProc, 1, 0);
		SendMessageW(g_eingabe, EM_SETLIMITTEXT, 8000, 0);   // UTF-16-Einheiten; die Prüfung auf 2000 Zeichen steht im Senden-Knopf
		g_senden = CreateWindowExW(0, L"BUTTON", T(L"Senden"), WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON, 0, 0, 10,
		                           10, g_win, (HMENU)(INT_PTR)ID_SENDEN, g_app.inst, nullptr);
		g_zaehler = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_CENTER, 0, 0, 10, 10, g_win,
		                            (HMENU)(INT_PTR)ID_ZAEHLER, g_app.inst, nullptr);
		g_status = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP, 0, 0, 10, 10, g_win,
		                           nullptr, g_app.inst, nullptr);
		SetDialogFont(g_win);
		LayoutWin();
		Anzeigen();
	}
	ReiterZeigen(Reiter::Nachrichten, g_win);   // WM_SHOWWINDOW lädt Nachrichten und Anschlussliste
	SetFocus(g_offen.empty() ? g_list : g_eingabe);
}
