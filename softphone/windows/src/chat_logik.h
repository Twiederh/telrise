// chat_logik.h – Regeln des Chats „Nachrichten“ ohne Windows-Aufrufe (Gegenstück zu Chat.swift/ChatModell):
// Auswertung der Antworten von /client/v1/chat…, seitenweises Abholen, Unterhaltungen, ungelesen, Status,
// Textlänge in Unicode-Scalars. Nur die Standardbibliothek und json.h, damit sich die Logik ohne MSVC prüfen lässt.
// Der Text einer Nachricht darf nie in ein Protokoll (nur Anzahl Zeichen).
#pragma once
#include <algorithm>
#include <functional>
#include <map>
#include <string>
#include <vector>
#include "json.h"
#include "sprache.h"

namespace chat {

constexpr int kMaxZeichen = 2000;

// Wie praesenz.normal in telrise: nur Ziffern, davon die letzten 8. Der Server speichert und liefert Nummern in
// dieser Form (Nachrichten, namen, ziele[].nummer, ich); mit CME ist die eigene Nummer aber die volle DN (+49…).
// Verglichen wird deshalb immer nur diese Form.
// Adressen draußen (name@domain) bleiben ganz, klein geschrieben und ohne Schema und Ressource.
inline bool IstAdresse(const std::string &nr) { return nr.find('@') != std::string::npos; }

// Gruppe aus internen Anschlüssen: Kennung wie eine Adresse, steht in den Nachrichten an der Stelle der Nummer
inline bool IstGruppe(const std::string &nr)
{
	const std::string e = "@gruppe.telrise";
	return nr.size() > e.size() && nr.compare(nr.size() - e.size(), e.size(), e) == 0;
}

inline std::string Normal(const std::string &nr)
{
	if (IstAdresse(nr)) {
		std::string a;
		for (char c : nr)
			if (c != ' ' && c != '\t' && c != '\r' && c != '\n')
				a += (c >= 'A' && c <= 'Z') ? (char)(c - 'A' + 'a') : c;
		for (const char *schema : { "xmpp:", "sips:", "sip:" })
			if (a.rfind(schema, 0) == 0) {
				a.erase(0, std::string(schema).size());
				break;
			}
		return a.substr(0, a.find_first_of("/;?"));
	}
	std::string z;
	for (char c : nr)
		if (c >= '0' && c <= '9')
			z += c;
	return z.size() > 8 ? z.substr(z.size() - 8) : z;
}

// name@domain mit Punkt in der Domain; genauer prüft der Server
inline bool GueltigeAdresse(const std::string &roh)
{
	std::string a = Normal(roh);
	size_t at = a.find('@');
	if (at == std::string::npos || at == 0 || a.find('@', at + 1) != std::string::npos)
		return false;
	std::string d = a.substr(at + 1);
	return d.find('.') != std::string::npos && d.front() != '.' && d.back() != '.';
}

struct Nachricht {
	long long id = 0;
	std::string von, an, text;
	double zeit = 0;
	bool zugestellt = false, gelesen = false;   // Zeitstempel vorhanden
	std::string fehler;   // Grund, warum die Nachricht nicht ankam (nur bei Adressen draußen)
	std::string autor;    // wer in einer Gruppe geschrieben hat (von ist dann die Gruppe)
};

enum class Status { Gesendet, Zugestellt, Gelesen, Fehler };

inline Status StatusVon(const Nachricht &m)
{
	if (!m.fehler.empty())
		return Status::Fehler;
	return m.gelesen ? Status::Gelesen : (m.zugestellt ? Status::Zugestellt : Status::Gesendet);
}
inline std::string StatusMarke(Status s)   // UTF-8
{
	switch (s) {
	case Status::Fehler: return T("nicht zugestellt");
	case Status::Gelesen: return "\xE2\x9C\x93\xE2\x9C\x93 " + T("gelesen");
	case Status::Zugestellt: return "\xE2\x9C\x93\xE2\x9C\x93 " + T("zugestellt");
	default: return "\xE2\x9C\x93 " + T("gesendet");
	}
}

struct Gruppe {
	std::string id, name;
	std::vector<std::string> mitglieder;   // normalisierte Nummern, auch die eigene
};

struct Seite {
	bool kannGruppen = false;              // Feld „gruppen“ da (telrise ab 26.12.2026)
	std::vector<Gruppe> gruppen;           // die eigenen, immer vollständig
	std::string ich;   // eigene Nummer laut Server (normalisiert), leer bei älterem telrise
	long long stand = 0;
	bool mehr = false;
	std::vector<Nachricht> nachrichten;
	std::map<std::string, std::string> namen;
	bool kannLoeschen = false;                  // Feld „papierkorb“ da (telrise ab 20.12.2026)
	std::map<std::string, long long> korb, weg;  // Gegenüber -> bis id im Papierkorb bzw. endgültig gelöscht
};

struct Ziel {
	std::string nummer, name;   // nummer = Kennung wie in den Nachrichten (normalisiert)
	std::string rufnummer;      // zum Anzeigen (Feld „anzeige“ des Servers), leer = nummer
	const std::string &angezeigteNummer() const { return rufnummer.empty() ? nummer : rufnummer; }
	std::string anzeige() const { return name.empty() ? angezeigteNummer() : name; }
};

// Textlänge wie der Server (Python len): Unicode-Scalars, nicht Grapheme. Zählt jedes Byte, das kein
// Folgebyte (10xxxxxx) ist.
inline int Laenge(const std::string &utf8)
{
	int n = 0;
	for (unsigned char c : utf8)
		if ((c & 0xC0) != 0x80)
			n++;
	return n;
}

inline bool IstLeerzeichen(unsigned char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r'; }

// Text zum Senden: Leerraum außen weg (wie trimmingCharacters); leer, wenn nichts bleibt
inline std::string Zuschneiden(const std::string &t)
{
	size_t a = 0, b = t.size();
	while (a < b && IstLeerzeichen((unsigned char)t[a])) a++;
	while (b > a && IstLeerzeichen((unsigned char)t[b - 1])) b--;
	return t.substr(a, b - a);
}

// Zeilenenden wie der Server: \r\n und einzelnes \r werden zu \n (sonst zählt die App zu viel)
inline std::string Zeilenenden(const std::string &t)
{
	std::string o;
	o.reserve(t.size());
	for (size_t i = 0; i < t.size(); i++) {
		if (t[i] == '\r') {
			o += '\n';
			if (i + 1 < t.size() && t[i + 1] == '\n')
				i++;
		} else {
			o += t[i];
		}
	}
	return o;
}

// Enter im Eingabefeld: ohne Strg senden, mit Strg eine neue Zeile (das Feld ist mehrzeilig und schluckt Enter selbst)
enum class EnterAktion { Senden, NeueZeile };
inline EnterAktion EnterWirkung(bool strg) { return strg ? EnterAktion::NeueZeile : EnterAktion::Senden; }

inline bool KannSenden(const std::string &zugeschnitten) { return !zugeschnitten.empty() && Laenge(zugeschnitten) <= kMaxZeichen; }

inline Nachricht ParseNachricht(const Json &e)
{
	Nachricht m;
	m.id = e["id"].i(0);
	m.von = Normal(e["von"].s());
	m.an = Normal(e["an"].s());
	m.text = e["text"].s();
	m.zeit = e["zeit"].type == Json::Number ? e["zeit"].num : 0;
	m.zugestellt = e["zugestellt"].type == Json::Number;
	m.gelesen = e["gelesen"].type == Json::Number;
	m.fehler = e["fehler"].type == Json::String ? e["fehler"].s() : "";
	m.autor = e["autor"].type == Json::String ? Normal(e["autor"].s()) : "";
	return m;
}

inline Gruppe ParseGruppe(const Json &e)
{
	Gruppe g;
	g.id = Normal(e["id"].s());
	g.name = e["name"].s();
	if (e["mitglieder"].type == Json::Array)
		for (const Json &m : e["mitglieder"].arr)
			g.mitglieder.push_back(Normal(m.s()));
	return g;
}

// false, wenn die Antwort keine Chat-Antwort ist (kein Objekt, ohne stand oder nachrichten)
inline bool ParseSeite(const std::string &text, Seite &out)
{
	Json j;
	if (!Json::parse(text, j) || j.type != Json::Object || !j.has("stand") || j["nachrichten"].type != Json::Array)
		return false;
	Seite s;
	s.ich = Normal(j["ich"].s());
	s.stand = j["stand"].i(0);
	s.mehr = j["mehr"].truthy();
	for (const Json &e : j["nachrichten"].arr) {
		Nachricht m = ParseNachricht(e);
		if (m.id > 0 && !m.von.empty() && !m.an.empty())
			s.nachrichten.push_back(m);
	}
	if (j["namen"].type == Json::Object)
		for (const auto &kv : j["namen"].obj)
			s.namen[Normal(kv.first)] = kv.second.s();
	s.kannGruppen = j["gruppen"].type == Json::Array;
	if (s.kannGruppen)
		for (const Json &e : j["gruppen"].arr)
			s.gruppen.push_back(ParseGruppe(e));
	s.kannLoeschen = j["papierkorb"].type == Json::Object;
	if (s.kannLoeschen)
		for (const auto &kv : j["papierkorb"].obj)
			s.korb[kv.first] = kv.second["bis"].i(0);
	if (j["weg"].type == Json::Object)
		for (const auto &kv : j["weg"].obj)
			s.weg[kv.first] = kv.second.i(0);
	out = s;
	return true;
}

inline bool ParseGesendet(const std::string &text, Nachricht &out)
{
	Json j;
	if (!Json::parse(text, j) || j["nachricht"].type != Json::Object)
		return false;
	Nachricht m = ParseNachricht(j["nachricht"]);
	if (m.id <= 0)
		return false;
	out = m;
	return true;
}

inline bool ParseZiele(const std::string &text, std::vector<Ziel> &out)
{
	Json j;
	if (!Json::parse(text, j) || j["ziele"].type != Json::Array)
		return false;
	std::vector<Ziel> z;
	for (const Json &e : j["ziele"].arr) {
		Ziel x{ Normal(e["nummer"].s()), e["name"].s(), e["anzeige"].s() };
		if (!x.nummer.empty())
			z.push_back(x);
	}
	out = z;
	return true;
}

// Eigene Adresse für Nachrichten nach draußen aus der Antwort von /chat/ziele. `moeglich` false: gibt es nicht;
// true und leer: für diese Nummer ist keine eingetragen.
struct EigeneAdresse {
	bool moeglich = false;
	std::string adresse;
};
inline EigeneAdresse ParseEigeneAdresse(const std::string &text)
{
	Json j;
	if (!Json::parse(text, j) || j["adressen"].type != Json::String)
		return {};
	return { true, j["adressen"].s() };
}

inline std::string SendenJson(const std::string &ext, const std::string &an, const std::string &text, const std::string &device)
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"an\":" + JsonEscape(an) + ",\"text\":" + JsonEscape(text) +
	       ",\"device\":" + JsonEscape(device) + "}";
}

inline std::string GelesenJson(const std::string &ext, const std::string &mit, long long bis)
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"mit\":" + JsonEscape(mit) + ",\"bis\":" + std::to_string(bis) + "}";
}

inline std::string LoeschenJson(const std::string &ext, const std::string &mit, const std::string &aktion, long long bis)
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"mit\":" + JsonEscape(mit) + ",\"aktion\":" + JsonEscape(aktion) +
	       ",\"bis\":" + std::to_string(bis) + "}";
}

inline bool ParseGespeicherteGruppe(const std::string &text, Gruppe &out)
{
	Json j;
	if (!Json::parse(text, j) || j["gruppe"].type != Json::Object)
		return false;
	out = ParseGruppe(j["gruppe"]);
	return !out.id.empty();
}

// id leer = neue Gruppe
inline std::string GruppeJson(const std::string &ext, const std::string &id, const std::string &name, const std::vector<std::string> &mitglieder)
{
	std::string m;
	for (const std::string &n : mitglieder)
		m += (m.empty() ? "" : ",") + JsonEscape(n);
	return "{\"ext\":" + JsonEscape(ext) + (id.empty() ? "" : ",\"id\":" + JsonEscape(id)) + ",\"name\":" + JsonEscape(name) +
	       ",\"mitglieder\":[" + m + "]}";
}

inline std::string VerlassenJson(const std::string &ext, const std::string &id)
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"id\":" + JsonEscape(id) + ",\"verlassen\":true}";
}

struct Unterhaltung {
	std::string nummer, name;
	std::string rufnummer;   // zum Anzeigen, leer = nummer
	Nachricht letzte;        // id 0: Gruppe, in der noch nichts geschrieben wurde
	int ungelesen = 0;
	std::string anzeige() const { return !name.empty() ? name : (rufnummer.empty() ? nummer : rufnummer); }
};

struct Ergebnis {   // eines Abrufs einer Seite (vom HTTP-Teil gefüllt)
	bool ok = false;
	std::string fehler;
	Seite seite;
};

using SeitenHolen = std::function<Ergebnis(long long seit)>;

// Holt Seiten ab `seit`, bis `mehr` falsch ist. Aus jedem Thread nutzbar (keine Modell-Zugriffe). Bei einem
// Fehler bleiben die bis dahin geholten Seiten in `seiten`. „mehr“ ohne Fortschritt des Stands bricht ab (nie endlos fragen).
inline bool SeitenAbrufen(const SeitenHolen &holen, long long seit, std::vector<Seite> &seiten, std::string &fehler)
{
	for (;;) {
		Ergebnis r = holen(seit);
		if (!r.ok) {
			fehler = r.fehler.empty() ? T("Nachrichten konnten nicht geladen werden") : r.fehler;
			return false;
		}
		bool vorwaerts = r.seite.stand > seit;
		bool mehr = r.seite.mehr;
		// Stand des Servers übernehmen, auch wenn er kleiner ist (zurückgespielte telrise-chat.db), wie Chat.swift
		seit = r.seite.stand;
		seiten.push_back(std::move(r.seite));
		if (!mehr)
			break;
		if (!vorwaerts) {
			fehler = T("Antwort von telrise nicht plausibel");
			return false;
		}
	}
	fehler.clear();
	return true;
}

class Modell {
public:
	// Eigene Nummer (Einstellung, auch +49…); gespeichert normalisiert. Bei einem Wechsel gilt alles
	// Gespeicherte nicht mehr.
	void SetzeNummer(const std::string &nr)
	{
		std::string n = Normal(nr);
		if (n == meine_)
			return;
		Zuruecksetzen();
		meine_ = n;
	}
	void Zuruecksetzen()
	{
		nach_.clear();
		namen_.clear();
		korb_.clear();
		weg_.clear();
		kannLoeschen_ = kannGruppen_ = false;
		gruppen_.clear();
		ziele_.clear();
		eigene_ = {};
		stand_ = -1;
		initial_ = false;
	}

	const std::string &nummer() const { return meine_; }
	long long stand() const { return stand_; }
	bool geladen() const { return stand_ >= 0; }

	// Erstes vollständiges Laden geschafft? Bis dahin meldet Uebernehmen keine „neuen“ Nachrichten (auch nicht
	// nach einem Abbruch mitten im ersten Laden: sonst kämen alte Nachrichten der späteren Seiten als neu).
	bool initial() const { return initial_; }
	void InitialFertig() { initial_ = true; }

	// Übernimmt eine erfolgreich geholte Seite; der Stand rückt nur hier vor. `erstes` = erster Abruf überhaupt
	// (dann meldet `neu` nichts). `neu` bekommt die neu eingegangenen fremden Nachrichten.
	void Uebernehmen(const Seite &s, bool erstes, std::vector<Nachricht> &neu)
	{
		kannLoeschen_ = s.kannLoeschen;
		kannGruppen_ = s.kannGruppen;
		gruppen_ = s.gruppen;
		korb_ = s.korb;
		weg_ = s.weg;
		for (const Nachricht &m : s.nachrichten) {
			if (!erstes && nach_.find(m.id) == nach_.end() && m.von != meine_ && m.id > Bis(korb_, m.von))
				neu.push_back(m);
			nach_[m.id] = m;
		}
		for (const auto &kv : s.namen)
			namen_[kv.first] = kv.second;
		if (!s.ich.empty())
			meine_ = s.ich;   // eigene Nummer, wie der Server sie vergleicht
		stand_ = s.stand;   // Stand des Servers, auch kleiner (zurückgespielte Datenbank): dann holt der nächste Abruf ab dort
	}

	// Holt alles seit dem letzten Stand seitenweise und übernimmt jede erfolgreiche Seite sofort. false bei
	// Fehler (`fehler` gesetzt); bereits übernommene Seiten bleiben, der Stand steht dann auf der letzten.
	bool Abholen(const SeitenHolen &holen, std::vector<Nachricht> &neu, std::string &fehler)
	{
		bool erstes = !initial_;
		std::vector<Seite> seiten;
		bool ok = SeitenAbrufen(holen, stand_ < 0 ? 0 : stand_, seiten, fehler);
		for (const Seite &s : seiten)
			Uebernehmen(s, erstes, neu);
		if (ok)
			initial_ = true;
		return ok;
	}

	// Eigene gesendete Nachricht (Antwort des Servers) einfügen
	void Gesendet(const Nachricht &m) { nach_[m.id] = m; }

	void SetzeZiele(const std::vector<Ziel> &z) { ziele_ = z; }
	const std::vector<Ziel> &ziele() const { return ziele_; }
	void SetzeEigeneAdresse(const EigeneAdresse &a) { eigene_ = a; }
	const EigeneAdresse &eigeneAdresse() const { return eigene_; }

	bool KannGruppen() const { return kannGruppen_; }
	const std::vector<Gruppe> &gruppen() const { return gruppen_; }
	const Gruppe *GruppeZu(const std::string &id) const
	{
		for (const Gruppe &g : gruppen_)
			if (g.id == id)
				return &g;
		return nullptr;
	}
	void GruppeGespeichert(const Gruppe &g)
	{
		namen_[g.id] = g.name;
		for (Gruppe &x : gruppen_)
			if (x.id == g.id) {
				x = g;
				return;
			}
		gruppen_.push_back(g);
	}
	// Text in Listen und Meldungen: in Gruppen mit dem Namen davor
	std::string Vorschau(const Nachricht &m) const
	{
		if (m.autor.empty())
			return m.text;
		std::string n = Name(m.autor);
		return (n.empty() ? Rufnummer(m.autor) : n) + ": " + m.text;
	}

	std::string Name(const std::string &roh) const
	{
		std::string nr = Normal(roh);
		auto it = namen_.find(nr);
		if (it != namen_.end() && !it->second.empty())
			return it->second;
		for (const Ziel &z : ziele_)
			if (z.nummer == nr && !z.name.empty())
				return z.name;
		return "";
	}

	std::string Gegenueber(const Nachricht &m) const { return m.von == meine_ ? m.an : m.von; }
	bool ImKorb(const Nachricht &m) const { return m.id <= Bis(korb_, Gegenueber(m)) && !Weg(m); }
	bool Weg(const Nachricht &m) const { return m.id <= Bis(weg_, Gegenueber(m)); }
	bool Sichtbar(const Nachricht &m) const { return !Weg(m) && !ImKorb(m); }
	bool Ungelesen(const Nachricht &m) const { return m.an == meine_ && !m.gelesen && Sichtbar(m); }
	bool KannLoeschen() const { return kannLoeschen_; }
	std::vector<Unterhaltung> Papierkorb() const { return Gruppiert(true); }
	// Höchste sichtbare id mit `mit` (für „In den Papierkorb“), 0 = keine
	long long Hoechste(const std::string &mit) const
	{
		std::vector<Nachricht> v = Verlauf(mit);
		return v.empty() ? 0 : v.back().id;
	}

	int UngelesenGesamt() const
	{
		int n = 0;
		for (const auto &kv : nach_)
			n += Ungelesen(kv.second) ? 1 : 0;
		return n;
	}

	// neueste zuerst
	std::vector<Unterhaltung> Unterhaltungen() const { return Gruppiert(false); }
	std::vector<Unterhaltung> Gruppiert(bool korb) const
	{
		std::map<std::string, Unterhaltung> je;
		for (const auto &kv : nach_) {
			const Nachricht &m = kv.second;
			if (korb ? !ImKorb(m) : !Sichtbar(m))
				continue;
			std::string g = Gegenueber(m);
			Unterhaltung &u = je[g];
			if (u.nummer.empty()) {
				u.nummer = g;
				u.name = Name(g);
				u.rufnummer = Rufnummer(g);
			}
			if (m.id >= u.letzte.id)
				u.letzte = m;
			if (Ungelesen(m))
				u.ungelesen++;
		}
		std::vector<Unterhaltung> v;
		for (auto &kv : je)
			v.push_back(kv.second);
		std::sort(v.begin(), v.end(), [](const Unterhaltung &a, const Unterhaltung &b) { return a.letzte.id > b.letzte.id; });
		if (korb)
			return v;
		// Neue Gruppen ohne Nachrichten oben; was im Papierkorb liegt oder gelöscht ist, zählt nicht als neu
		std::vector<Unterhaltung> leer;
		for (const Gruppe &g : gruppen_) {
			bool benutzt = korb_.count(g.id) || weg_.count(g.id);
			for (const auto &kv : nach_)
				benutzt = benutzt || Gegenueber(kv.second) == g.id;
			if (benutzt)
				continue;
			Unterhaltung u;
			u.nummer = g.id;
			u.name = g.name;
			u.rufnummer = Rufnummer(g.id);
			leer.push_back(u);
		}
		v.insert(v.begin(), leer.begin(), leer.end());
		return v;
	}

	// Rufnummer zum Anzeigen (aus den Zielen, sonst die Kennung)
	std::string Rufnummer(const std::string &roh) const
	{
		if (IstGruppe(roh)) {
			const Gruppe *g = GruppeZu(roh);
			return g ? TF("{0} Mitglieder", { std::to_string(g->mitglieder.size()) }) : T("Gruppe");
		}
		std::string nr = Normal(roh);
		for (const Ziel &z : ziele_)
			if (z.nummer == nr)
				return z.angezeigteNummer();
		return nr;
	}

	// aufsteigend nach id
	std::vector<Nachricht> Verlauf(const std::string &roh) const
	{
		std::string mit = Normal(roh);
		std::vector<Nachricht> v;
		for (const auto &kv : nach_)
			if (Gegenueber(kv.second) == mit && Sichtbar(kv.second))
				v.push_back(kv.second);
		return v;
	}

	// Höchste ungelesene eingegangene id von `mit`, 0 = nichts zu melden
	long long OffenBis(const std::string &roh) const
	{
		std::string mit = Normal(roh);
		long long bis = 0;
		for (const auto &kv : nach_)
			if (kv.second.von == mit && Ungelesen(kv.second))
				bis = std::max(bis, kv.first);
		return bis;
	}

	// Erst nach Bestätigung des Servers aufrufen: alles von `mit` bis `bis` ist gelesen (und damit zugestellt)
	void GelesenBestaetigt(const std::string &roh, long long bis)
	{
		std::string mit = Normal(roh);
		for (auto &kv : nach_) {
			Nachricht &m = kv.second;
			if (m.id <= bis && m.von == mit && m.an == meine_ && !m.gelesen) {
				m.gelesen = true;
				m.zugestellt = true;
			}
		}
	}

private:
	static long long Bis(const std::map<std::string, long long> &m, const std::string &nr)
	{
		auto it = m.find(nr);
		return it == m.end() ? 0 : it->second;
	}
	std::map<std::string, long long> korb_, weg_;
	bool kannLoeschen_ = false, kannGruppen_ = false;
	std::vector<Gruppe> gruppen_;
	std::string meine_;
	std::map<long long, Nachricht> nach_;
	std::map<std::string, std::string> namen_;
	std::vector<Ziel> ziele_;
	EigeneAdresse eigene_;
	long long stand_ = -1;
	bool initial_ = false;
};

} // namespace chat
