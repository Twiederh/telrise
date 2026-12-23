// contacts.cpp – Anrufername aus Kontakten (wie ContactLookup.swift am Mac).
// Windows hat für Desktop-Apps keine Kontakte-Schnittstelle wie macOS. Deshalb liest die App eine vCard-Datei
// (.vcf, z.B. Export aus Outlook, Google Kontakte oder iCloud) – mehrere Kontakte in einer Datei, vCard 2.1–4.0.
#include "features.h"
#include "app.h"
#include "settings.h"
#include "sprache.h"
#include <cstdio>
#include <map>

namespace {

struct Entry {
	std::string name, label;
};
std::map<std::string, Entry> g_byNumber;   // Schlüssel: Normalform der Nummer
std::string g_loadedFile;
bool g_loaded = false;

// Normalform: nur Ziffern, nationale Schreibweise. +49… / 0049… → 0…, andere Länder +xx… → 00xx…
std::string Normalize(const std::string &in)
{
	std::string d;
	bool plus = false;
	for (char c : in) {
		if (c == '+' && d.empty())
			plus = true;
		else if (isdigit((unsigned char)c))
			d += c;
	}
	if (plus)
		d = "00" + d;
	if (d.rfind("0049", 0) == 0)
		d = "0" + d.substr(4);
	return d;
}

// Nummer wie von CME geliefert: "0711…", "+49711…", mit Amtsholung "00711…" oder "0+49…"
std::vector<std::string> Candidates(const std::string &n)
{
	std::vector<std::string> c = { n };
	if (n.rfind("0+", 0) == 0) c.push_back(n.substr(1));
	if (n.rfind("00", 0) == 0 && n.rfind("000", 0) != 0 && n.size() > 6) c.push_back(n.substr(1));   // Amtsholung 0 + 0711…
	return c;
}

std::string Label(const std::string &params)
{
	std::string p;
	for (char c : params) p += (char)toupper((unsigned char)c);
	if (p.find("CELL") != std::string::npos || p.find("MOBILE") != std::string::npos) return T("mobil");
	if (p.find("FAX") != std::string::npos) return T("Fax");
	if (p.find("WORK") != std::string::npos) return T("Arbeit");
	if (p.find("HOME") != std::string::npos) return T("privat");
	return "";
}

std::string DecodeQP(const std::string &s)
{
	std::string o;
	for (size_t i = 0; i < s.size(); i++) {
		if (s[i] == '=' && i + 2 < s.size() && isxdigit((unsigned char)s[i + 1]) && isxdigit((unsigned char)s[i + 2])) {
			o += (char)strtol(s.substr(i + 1, 2).c_str(), nullptr, 16);
			i += 2;
		} else {
			o += s[i];
		}
	}
	return o;
}

// Text im System-Zeichensatz (alte vCard 2.1 ohne CHARSET) nach UTF-8, wenn er kein gültiges UTF-8 ist
std::string ToUtf8(const std::string &s)
{
	if (s.empty() || MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), (int)s.size(), nullptr, 0) > 0)
		return s;
	int n = MultiByteToWideChar(CP_ACP, 0, s.data(), (int)s.size(), nullptr, 0);
	std::wstring w(n, L'\0');
	MultiByteToWideChar(CP_ACP, 0, s.data(), (int)s.size(), w.data(), n);
	return U(w);
}

std::string Unescape(const std::string &s)
{
	std::string o;
	for (size_t i = 0; i < s.size(); i++) {
		if (s[i] == '\\' && i + 1 < s.size()) {
			char n = s[++i];
			o += n == 'n' || n == 'N' ? ' ' : n;
		} else {
			o += s[i];
		}
	}
	return o;
}

void Load()
{
	std::string file = g_settings.contactsFile;
	if (g_loaded && file == g_loadedFile)
		return;
	g_loaded = true;
	g_loadedFile = file;
	g_byNumber.clear();
	if (file.empty())
		return;
	FILE *f = _wfopen(W(file).c_str(), L"rb");
	if (!f) {
		Log(TF("Kontakte: {0} nicht lesbar", { file }));
		return;
	}
	std::string text;
	char buf[65536];
	size_t n;
	while ((n = fread(buf, 1, sizeof(buf), f)) > 0 && text.size() < 64 * 1024 * 1024)
		text.append(buf, n);
	fclose(f);
	if (text.size() >= 3 && (unsigned char)text[0] == 0xEF && (unsigned char)text[1] == 0xBB && (unsigned char)text[2] == 0xBF)
		text.erase(0, 3);

	// Zeilen entfalten (Fortsetzung beginnt mit Leerzeichen/Tab; Quoted-Printable mit „=“ am Zeilenende)
	std::vector<std::string> lines;
	size_t pos = 0;
	while (pos < text.size()) {
		size_t nl = text.find('\n', pos);
		std::string line = text.substr(pos, nl == std::string::npos ? std::string::npos : nl - pos);
		pos = nl == std::string::npos ? text.size() : nl + 1;
		if (!line.empty() && line.back() == '\r')
			line.pop_back();
		if (!lines.empty() && !line.empty() && (line[0] == ' ' || line[0] == '\t'))
			lines.back() += line.substr(1);
		else if (!lines.empty() && !lines.back().empty() && lines.back().back() == '=' &&
		         lines.back().find("QUOTED-PRINTABLE") != std::string::npos) {
			lines.back().pop_back();
			lines.back() += line;
		} else
			lines.push_back(line);
	}

	std::string fn, org, nField;
	std::vector<std::pair<std::string, std::string>> tels;   // Nummer, Art
	int cards = 0;
	auto finish = [&] {
		std::string name = !fn.empty() ? fn : !nField.empty() ? nField : org;
		if (!name.empty())
			for (auto &t : tels) {
				std::string key = Normalize(t.first);
				if (key.size() >= 3 && !g_byNumber.count(key))
					g_byNumber[key] = { name, t.second };
			}
		fn.clear(); org.clear(); nField.clear(); tels.clear();
		cards++;
	};
	for (const std::string &l : lines) {
		size_t colon = l.find(':');
		if (colon == std::string::npos)
			continue;
		std::string head = l.substr(0, colon), value = l.substr(colon + 1);
		std::string up;
		for (char c : head) up += (char)toupper((unsigned char)c);
		size_t dot = up.find('.');   // item1.TEL
		if (dot != std::string::npos && dot < up.find(';'))
			up = up.substr(dot + 1);
		std::string prop = up.substr(0, up.find(';'));
		if (up.find("QUOTED-PRINTABLE") != std::string::npos)
			value = DecodeQP(value);
		value = ToUtf8(Unescape(value));
		if (prop == "BEGIN" && value.find("VCARD") != std::string::npos) {
			fn.clear(); org.clear(); nField.clear(); tels.clear();
		} else if (prop == "END") {
			finish();
		} else if (prop == "FN") {
			fn = value;
		} else if (prop == "N") {
			// Nachname;Vorname;… → „Vorname Nachname“
			size_t s1 = value.find(';');
			std::string last = value.substr(0, s1), first = s1 == std::string::npos ? "" : value.substr(s1 + 1);
			first = first.substr(0, first.find(';'));
			nField = first.empty() ? last : last.empty() ? first : first + " " + last;
		} else if (prop == "ORG") {
			org = value.substr(0, value.find(';'));
		} else if (prop == "TEL") {
			if (value.rfind("tel:", 0) == 0)
				value = value.substr(4);
			tels.push_back({ value, Label(up) });
		}
	}
	Log(TF("Kontakte: {0} Nummern aus {1} Kontakten ({2})", { std::to_string(g_byNumber.size()), std::to_string(cards), file }));
}

} // namespace

bool ContactLookup(const std::string &number, ContactMatch &out)
{
	Load();
	if (g_byNumber.empty())
		return false;
	std::string digits;
	for (char c : number)
		if (isdigit((unsigned char)c) || c == '+')
			digits += c;
	if (digits.size() < 3)
		return false;
	for (const std::string &cand : Candidates(digits)) {
		auto it = g_byNumber.find(Normalize(cand));
		if (it != g_byNumber.end()) {
			out.name = it->second.name;
			out.label = it->second.label;
			return true;
		}
	}
	// Unterschiedliche Schreibweisen (Durchwahl, Vorwahl ohne 0): letzte 8 Ziffern gleich
	std::string key = Normalize(digits);
	if (key.size() >= 8) {
		std::string tail = key.substr(key.size() - 8);
		for (auto &kv : g_byNumber)
			if (kv.first.size() >= 8 && kv.first.compare(kv.first.size() - 8, 8, tail) == 0) {
				out.name = kv.second.name;
				out.label = kv.second.label;
				return true;
			}
	}
	return false;
}

void ContactsReload()
{
	g_loaded = false;
	Load();
}

int ContactsCount()
{
	Load();
	return (int)g_byNumber.size();
}
