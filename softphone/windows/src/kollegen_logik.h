// kollegen_logik.h – Regeln der Besetztanzeige „Kollegen“ ohne Windows-Aufrufe (Gegenstück zu Kollegen.swift):
// Auswertung der Antwort von GET /client/v1/praesenz, Zustandstexte und -farben, Heranholen, Auswahl als JSON.
// Nur die Standardbibliothek und json.h, damit sich die Logik auch ohne MSVC prüfen lässt.
#pragma once
#include <string>
#include <vector>
#include "json.h"
#include "sprache.h"

namespace kollegen {

enum class Zustand { Frei, Klingelt, Spricht, Gehalten, Termin, Unbekannt };

struct Kollege {
	std::string nummer, name, zustand, bis;   // zustand = API-Wert
	bool ausgeblendet = false;
	std::string gruppe;                       // eigene Gruppe in der Liste, leer = keine
};

struct Antwort {
	long long stand = -1;
	bool heranholen = false, unsichtbar = false, unsichtbarFest = false;
	std::vector<Kollege> kollegen;
	bool kannGruppen = false;                 // älteres telrise: nein
	std::vector<std::string> gruppen;         // in ihrer Reihenfolge
	std::string titel;                        // eigener Name der Liste, leer = „Kollegen“
};

// Unbekannte Werte (z. B. von einem neueren Server) gelten wie „unbekannt“
inline Zustand ZustandVon(const std::string &api)
{
	if (api == "frei") return Zustand::Frei;
	if (api == "klingelt") return Zustand::Klingelt;
	if (api == "spricht") return Zustand::Spricht;
	if (api == "gehalten") return Zustand::Gehalten;
	if (api == "termin") return Zustand::Termin;
	return Zustand::Unbekannt;
}

inline std::string ZustandText(const Kollege &k)
{
	switch (ZustandVon(k.zustand)) {
	case Zustand::Frei: return T("frei");
	case Zustand::Klingelt: return T("klingelt");
	case Zustand::Spricht: return T("spricht");
	case Zustand::Gehalten: return T("gehalten");
	case Zustand::Termin: return k.bis.empty() ? T("im Termin") : TF("im Termin bis {0}", { k.bis });
	default: return T("Status unbekannt");
	}
}

// 0xRRGGBB: frei grün, klingelt gelb, spricht rot, gehalten orange, im Termin violett, unbekannt grau
inline unsigned ZustandFarbe(Zustand z)
{
	switch (z) {
	case Zustand::Frei: return 0x2EA043;
	case Zustand::Klingelt: return 0xE6B800;
	case Zustand::Spricht: return 0xD73030;
	case Zustand::Gehalten: return 0xF08A00;
	case Zustand::Termin: return 0x8A4FD0;
	default: return 0x909090;
	}
}

inline std::string Anzeigename(const Kollege &k) { return k.name.empty() ? k.nummer : k.name; }

// Heranholen nur, wenn der Server es anbietet (ohne CME) und der Anschluss klingelt
inline bool KannHeranholen(const Antwort &a, const Kollege &k)
{
	return a.heranholen && ZustandVon(k.zustand) == Zustand::Klingelt;
}
inline std::string HeranholenNummer(const Kollege &k) { return "**" + k.nummer; }

// false, wenn die Antwort keine Besetztanzeige ist (kein Objekt, ohne stand oder kollegen)
inline bool ParseAntwort(const std::string &text, Antwort &out)
{
	Json j;
	if (!Json::parse(text, j) || j.type != Json::Object || !j.has("stand") || j["kollegen"].type != Json::Array)
		return false;
	Antwort a;
	a.stand = j["stand"].i(-1);
	a.heranholen = j["heranholen"].truthy();
	a.unsichtbar = j["unsichtbar"].truthy();
	a.unsichtbarFest = j["unsichtbar_fest"].truthy();
	a.titel = j["titel"].s();
	a.kannGruppen = j["gruppen"].type == Json::Array;
	for (const Json &g : j["gruppen"].arr)
		a.gruppen.push_back(g.s());
	for (const Json &e : j["kollegen"].arr) {
		Kollege k;
		k.nummer = e["nummer"].s();
		if (k.nummer.empty())
			continue;
		k.name = e["name"].s();
		k.zustand = e["zustand"].s("unbekannt");
		k.ausgeblendet = e["ausgeblendet"].truthy();
		k.bis = e["bis"].s();
		k.gruppe = e["gruppe"].s();
		a.kollegen.push_back(k);
	}
	out = a;
	return true;
}

// Körper für PUT /client/v1/praesenz/auswahl: ausgeblendete Nummern und die volle Reihenfolge
inline std::string AuswahlJson(const std::string &ext, const std::vector<Kollege> &liste)
{
	std::string aus, alle;
	for (const Kollege &k : liste) {
		if (k.ausgeblendet)
			aus += (aus.empty() ? "" : ",") + JsonEscape(k.nummer);
		alle += (alle.empty() ? "" : ",") + JsonEscape(k.nummer);
	}
	return "{\"ext\":" + JsonEscape(ext) + ",\"aus\":[" + aus + "],\"reihenfolge\":[" + alle + "]}";
}

// Körper für PUT /client/v1/praesenz/gruppe
inline std::string EinordnenJson(const std::string &ext, const std::string &nummer, const std::string &gruppe)
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"nummer\":" + JsonEscape(nummer) + ",\"gruppe\":" + JsonEscape(gruppe) + "}";
}
inline std::string UmbenennenJson(const std::string &ext, const std::string &gruppe, const std::string &name)   // leer = auflösen
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"gruppe\":" + JsonEscape(gruppe) + ",\"name\":" + JsonEscape(name) + "}";
}
inline std::string GruppenJson(const std::string &ext, const std::vector<std::string> &gruppen)
{
	std::string alle;
	for (const std::string &g : gruppen)
		alle += (alle.empty() ? "" : ",") + JsonEscape(g);
	return "{\"ext\":" + JsonEscape(ext) + ",\"gruppen\":[" + alle + "]}";
}

inline std::string UnsichtbarJson(const std::string &ext, bool an)
{
	return "{\"ext\":" + JsonEscape(ext) + ",\"an\":" + (an ? "true" : "false") + "}";
}

} // namespace kollegen
