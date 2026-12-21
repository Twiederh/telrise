// json.h – kleiner JSON-Leser/-Schreiber für die Antworten von telrise (/client/v1/...).
#pragma once
#include <map>
#include <memory>
#include <string>
#include <vector>

struct Json {
	enum Type { Null, Bool, Number, String, Array, Object } type = Null;
	bool b = false;
	double num = 0;
	std::string str;
	std::vector<Json> arr;
	std::map<std::string, Json> obj;

	// Zugriff ohne Ausnahmen: fehlende Schlüssel liefern einen leeren Wert
	const Json &operator[](const std::string &key) const;
	const Json &operator[](size_t i) const;
	bool has(const std::string &key) const { return type == Object && obj.count(key) > 0; }
	std::string s(const std::string &def = "") const;    // String (Zahl/Bool als Text)
	long long i(long long def = 0) const;
	bool truthy() const;

	static bool parse(const std::string &text, Json &out, std::string *err = nullptr);
};

// Objekt aus Schlüssel/Wert-Paaren (nur Strings und Bools) als JSON-Text
std::string JsonObject(const std::vector<std::pair<std::string, std::string>> &strings,
                       const std::vector<std::pair<std::string, bool>> &bools = {});
std::string JsonEscape(const std::string &s);
