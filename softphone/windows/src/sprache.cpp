// sprache.cpp – Texttabellen der Oberfläche, siehe sprache.h
#include "sprache.h"
#include <unordered_map>

namespace {

struct Eintrag { const char *de, *text; };   // UTF-8

const Eintrag kEn[] = {
#include "sprache_en.inc"
};

struct Tabelle { const char *kuerzel, *name; const Eintrag *e; size_t n; };
const Tabelle kSprachen[] = {
	{ "de", "Deutsch", nullptr, 0 },
	{ "en", "English", kEn, sizeof(kEn) / sizeof(kEn[0]) },
};

std::string g_aktuell = "de";
// nach SpracheSetzen nur noch gelesen, deshalb ohne Sperre
std::unordered_map<std::string, std::string> g_schmal;
std::unordered_map<std::wstring, std::wstring> g_breit;

std::wstring Breit(const char *s)   // UTF-8 -> wchar_t (UTF-16 unter Windows, sonst UTF-32)
{
	std::wstring o;
	for (const auto *p = (const unsigned char *)s; *p;) {
		int mehr = *p >= 0xF0 ? 3 : *p >= 0xE0 ? 2 : *p >= 0xC0 ? 1 : 0;
		char32_t c = mehr == 3 ? *p & 0x07 : mehr == 2 ? *p & 0x0F : mehr == 1 ? *p & 0x1F : *p;
		for (p++; mehr && *p; mehr--, p++)
			c = c << 6 | (*p & 0x3F);
		if (sizeof(wchar_t) == 2 && c > 0xFFFF) {
			o += (wchar_t)(0xD800 + ((c - 0x10000) >> 10));
			o += (wchar_t)(0xDC00 + ((c - 0x10000) & 0x3FF));
		} else
			o += (wchar_t)c;
	}
	return o;
}

template <class S> S Einsetzen(const S &t, const std::initializer_list<S> &werte)
{
	S o;
	for (size_t i = 0; i < t.size(); i++) {
		size_t n = i + 2 < t.size() && t[i] == '{' && t[i + 2] == '}' ? (size_t)(t[i + 1] - '0') : werte.size();
		if (n < werte.size()) {
			o += *(werte.begin() + n);
			i += 2;
		} else
			o += t[i];
	}
	return o;
}

} // namespace

std::vector<Sprache> Sprachen()
{
	std::vector<Sprache> o;
	for (const Tabelle &t : kSprachen)
		o.push_back({ t.kuerzel, t.name });
	return o;
}

void SpracheSetzen(const std::string &kuerzel)
{
	g_aktuell = "de";
	g_schmal.clear();
	g_breit.clear();
	for (const Tabelle &t : kSprachen)
		if (kuerzel == t.kuerzel) {
			g_aktuell = kuerzel;
			for (size_t i = 0; i < t.n; i++) {
				g_schmal[t.e[i].de] = t.e[i].text;
				g_breit[Breit(t.e[i].de)] = Breit(t.e[i].text);
			}
		}
}

const std::string &SpracheAktuell() { return g_aktuell; }

const wchar_t *T(const wchar_t *de)
{
	auto i = g_breit.find(de);
	return i == g_breit.end() ? de : i->second.c_str();
}

std::string T(const std::string &de)
{
	auto i = g_schmal.find(de);
	return i == g_schmal.end() ? de : i->second;
}

std::string T(const char *de) { return T(std::string(de)); }

std::wstring TF(const wchar_t *de, std::initializer_list<std::wstring> werte) { return Einsetzen(std::wstring(T(de)), werte); }
std::string TF(const char *de, std::initializer_list<std::string> werte) { return Einsetzen(T(de), werte); }
