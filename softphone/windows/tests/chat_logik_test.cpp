// Test von chat_logik.h ohne Windows: clang++ -std=c++20 -I../src chat_logik_test.cpp ../src/json.cpp && ./a.out
// (siehe run_chat_logik_test.sh)
#include "chat_logik.h"
#include <cstdio>

using namespace chat;

static int fehler = 0, gesamt = 0;
#define CHECK(c) do { gesamt++; if (!(c)) { fehler++; printf("FEHLER Zeile %d: %s\n", __LINE__, #c); } } while (0)

static Nachricht N(long long id, const char *von, const char *an, const char *text = "x", bool z = false, bool g = false)
{
	Nachricht m; m.id = id; m.von = von; m.an = an; m.text = text; m.zugestellt = z; m.gelesen = g; return m;
}

int main()
{
	// Textlänge in Unicode-Scalars
	CHECK(Laenge("") == 0);
	CHECK(Laenge("abc") == 3);
	CHECK(Laenge("\xF0\x9F\x98\x80") == 1);                       // 😀
	CHECK(Laenge("\xC3\xA4") == 1);                                // ä
	CHECK(Laenge("\xF0\x9F\x91\xA8\xE2\x80\x8D\xF0\x9F\x91\xA9") == 3);   // Familie-Emoji: 3 Scalars (kein Graphem)
	CHECK(Laenge("e\xCC\x81") == 2);                               // e + Akzent
	std::string s2000;
	for (int i = 0; i < 1999; i++) s2000 += "a";
	s2000 += "\xF0\x9F\x98\x80";
	CHECK(Laenge(s2000) == 2000 && KannSenden(s2000));
	CHECK(!KannSenden(s2000 + "a"));
	CHECK(Zuschneiden("  \r\n hallo \t") == "hallo");
	CHECK(!KannSenden(Zuschneiden(" \n\t ")));
	CHECK(Zeilenenden("a\r\nb\rc\nd") == "a\nb\nc\nd");
	CHECK(Laenge(Zeilenenden("a\r\nb")) == 3);

	CHECK(EnterWirkung(false) == EnterAktion::Senden && EnterWirkung(true) == EnterAktion::NeueZeile);

	// Status
	CHECK(StatusVon(N(1, "21", "22")) == Status::Gesendet);
	CHECK(StatusVon(N(1, "21", "22", "x", true)) == Status::Zugestellt);
	CHECK(StatusVon(N(1, "21", "22", "x", true, true)) == Status::Gelesen);
	CHECK(StatusVon(N(1, "21", "22", "x", false, true)) == Status::Gelesen);

	// Auswertung der Antwort (JSON mit \u-Paar für Emoji, null-Zeitstempel, Zahl als Nummer)
	Seite sp;
	CHECK(ParseSeite("{\"ok\":true,\"stand\":7,\"mehr\":false,\"namen\":{\"21\":\"Anna\"},\"nachrichten\":["
	                 "{\"id\":1,\"von\":\"21\",\"an\":22,\"text\":\"Hi \\ud83d\\ude00\",\"zeit\":1.5,\"zugestellt\":null,\"gelesen\":null},"
	                 "{\"id\":2,\"von\":\"22\",\"an\":\"21\",\"text\":\"ok\",\"zeit\":2,\"zugestellt\":3,\"gelesen\":4},"
	                 "{\"id\":0,\"von\":\"\",\"an\":\"\"}]}", sp));
	CHECK(sp.stand == 7 && !sp.mehr && sp.nachrichten.size() == 2);
	CHECK(sp.nachrichten[0].an == "22" && sp.nachrichten[0].text == "Hi \xF0\x9F\x98\x80" && !sp.nachrichten[0].zugestellt);
	CHECK(sp.nachrichten[1].zugestellt && sp.nachrichten[1].gelesen);
	CHECK(sp.namen["21"] == "Anna");
	CHECK(!ParseSeite("{\"error\":\"x\"}", sp));
	CHECK(!ParseSeite("kaputt", sp));
	CHECK(!ParseSeite("{\"stand\":1}", sp));
	Nachricht g;
	CHECK(ParseGesendet("{\"ok\":true,\"nachricht\":{\"id\":9,\"von\":\"22\",\"an\":\"21\",\"text\":\"t\",\"zeit\":1}}", g) && g.id == 9);
	CHECK(!ParseGesendet("{\"ok\":true}", g));
	std::vector<Ziel> z;
	CHECK(ParseZiele("{\"ziele\":[{\"nummer\":\"21\",\"name\":\"Anna\"},{\"nummer\":\"23\",\"name\":\"\"},{\"nummer\":\"\"}]}", z));
	CHECK(z.size() == 2 && z[0].anzeige() == "Anna" && z[1].anzeige() == "23");

	// JSON-Körper
	CHECK(SendenJson("22", "21", "a\"b\n", "pc") == "{\"ext\":\"22\",\"an\":\"21\",\"text\":\"a\\\"b\\n\",\"device\":\"pc\"}");
	CHECK(GelesenJson("22", "21", 5) == "{\"ext\":\"22\",\"mit\":\"21\",\"bis\":5}");

	// Seitenweises Abholen: 3 Seiten, nichts doppelt, Stand je Seite
	{
		Modell m; m.SetzeNummer("22");
		std::vector<long long> angefragt;
		auto holen = [&](long long seit) {
			angefragt.push_back(seit);
			Ergebnis r; r.ok = true;
			if (seit == 0) { r.seite.stand = 10; r.seite.mehr = true; r.seite.nachrichten = { N(1, "21", "22"), N(2, "22", "21") }; }
			else if (seit == 10) { r.seite.stand = 20; r.seite.mehr = true; r.seite.nachrichten = { N(3, "21", "22") }; }
			else { r.seite.stand = 25; r.seite.mehr = false; r.seite.nachrichten = { N(4, "23", "22") }; }
			return r;
		};
		std::vector<Nachricht> neu; std::string f;
		CHECK(m.Abholen(holen, neu, f));
		CHECK((angefragt == std::vector<long long>{ 0, 10, 20 }));
		CHECK(m.stand() == 25 && m.geladen());
		CHECK(neu.empty());                                   // erstes Laden meldet nichts
		CHECK(m.UngelesenGesamt() == 3);
		CHECK(m.Verlauf("21").size() == 3 && m.Verlauf("23").size() == 1);
		auto u = m.Unterhaltungen();
		CHECK(u.size() == 2 && u[0].nummer == "23" && u[0].ungelesen == 1 && u[1].nummer == "21" && u[1].ungelesen == 2);
		CHECK(u[1].letzte.id == 3);
		// zweiter Abruf: nur Neues, Statusänderung einer alten Nachricht ist nicht „neu“
		auto holen2 = [&](long long seit) {
			Ergebnis r; r.ok = true; r.seite.stand = 30; r.seite.mehr = false;
			CHECK(seit == 25);
			r.seite.nachrichten = { N(2, "22", "21", "x", true, true), N(5, "21", "22") };
			return r;
		};
		neu.clear();
		CHECK(m.Abholen(holen2, neu, f));
		CHECK(neu.size() == 1 && neu[0].id == 5 && m.stand() == 30);
		CHECK(m.Verlauf("21").size() == 4);
		CHECK(StatusVon(m.Verlauf("21")[1]) == Status::Gelesen);
	}

	// Fehler auf der zweiten Seite: erste Seite bleibt, Stand nur bis dorthin; nächster Lauf macht weiter
	{
		Modell m; m.SetzeNummer("22");
		int aufruf = 0;
		auto holen = [&](long long seit) {
			Ergebnis r; aufruf++;
			if (seit == 0) { r.ok = true; r.seite.stand = 10; r.seite.mehr = true; r.seite.nachrichten = { N(1, "21", "22") }; }
			else { r.ok = false; r.fehler = "keine Verbindung"; }
			return r;
		};
		std::vector<Nachricht> neu; std::string f;
		CHECK(!m.Abholen(holen, neu, f) && f == "keine Verbindung");
		CHECK(m.stand() == 10 && m.Verlauf("21").size() == 1);
		auto weiter = [&](long long seit) {
			CHECK(seit == 10);
			Ergebnis r; r.ok = true; r.seite.stand = 12; r.seite.nachrichten = { N(2, "21", "22") };
			return r;
		};
		CHECK(m.Abholen(weiter, neu, f) && f.empty());
		CHECK(neu.empty() && m.initial() && m.stand() == 12);  // erstes Laden war nicht vollständig: nichts „neu“
		auto spaeter = [&](long long seit) {
			Ergebnis r; r.ok = true; r.seite.stand = seit + 1; r.seite.nachrichten = { N(3, "21", "22") };
			return r;
		};
		CHECK(m.Abholen(spaeter, neu, f) && neu.size() == 1 && neu[0].id == 3);
		// Fehler schon bei der ersten Seite: Stand bleibt -1
		Modell n; n.SetzeNummer("22");
		auto kaputt = [&](long long) { Ergebnis r; r.ok = false; return r; };
		neu.clear();
		CHECK(!n.Abholen(kaputt, neu, f) && !f.empty() && n.stand() == -1 && !n.geladen());
	}

	// „mehr“ ohne Fortschritt endet mit Fehler statt Endlosschleife
	{
		std::vector<Seite> seiten; std::string f; int n = 0;
		auto stur = [&](long long) { Ergebnis r; r.ok = true; r.seite.stand = 5; r.seite.mehr = true; n++; return r; };
		CHECK(!SeitenAbrufen(stur, 5, seiten, f) && n == 1 && !f.empty());
	}

	// Lesen: Bestätigung erst nach dem Server; nur die Nachrichten von „mit“ bis „bis“
	{
		Modell m; m.SetzeNummer("22");
		m.Gesendet(N(1, "21", "22")); m.Gesendet(N(2, "21", "22")); m.Gesendet(N(3, "23", "22")); m.Gesendet(N(4, "22", "21"));
		CHECK(m.OffenBis("21") == 2 && m.OffenBis("23") == 3 && m.OffenBis("99") == 0);
		CHECK(m.UngelesenGesamt() == 3);
		m.GelesenBestaetigt("21", 1);
		CHECK(m.UngelesenGesamt() == 2 && m.OffenBis("21") == 2);
		m.GelesenBestaetigt("21", 2);
		CHECK(m.OffenBis("21") == 0 && m.UngelesenGesamt() == 1);
		CHECK(StatusVon(m.Verlauf("21")[0]) == Status::Gelesen);   // gelesen heißt zugestellt
		CHECK(!m.Verlauf("21")[2].gelesen);                         // eigene Nachricht unberührt
	}

	// Namen und Nummernwechsel
	{
		Modell m; m.SetzeNummer("22");
		m.SetzeZiele({ { "21", "Anna", "" }, { "23", "", "" } });
		CHECK(m.Name("21") == "Anna" && m.Name("23").empty() && m.Name("99").empty());
		m.Gesendet(N(1, "21", "22"));
		m.SetzeNummer("22");
		CHECK(m.Verlauf("21").size() == 1);                   // gleiche Nummer: nichts verloren
		m.SetzeNummer("30");
		CHECK(m.Verlauf("21").empty() && m.stand() == -1 && m.ziele().empty());
	}

	// Nummern wie praesenz.normal: nur Ziffern, letzte 8
	CHECK(Normal("+4930274191283") == "74191283");
	CHECK(Normal("0049 3027 4191284") == "74191284");
	CHECK(Normal("21") == "21" && Normal("") == "" && Normal("**21") == "21");

	// Lange Nummern (CME: eigene Nummer ist die volle DN, der Server liefert die letzten 8 Ziffern)
	{
		Modell m; m.SetzeNummer("+4930274191283");
		CHECK(m.nummer() == "74191283");
		Seite sp;
		CHECK(ParseSeite("{\"ok\":true,\"ich\":\"74191283\",\"stand\":4,\"mehr\":false,\"namen\":{\"74191284\":\"Bert\"},"
		                 "\"nachrichten\":[{\"id\":1,\"von\":\"74191284\",\"an\":\"74191283\",\"text\":\"a\",\"zeit\":1},"
		                 "{\"id\":2,\"von\":\"74191283\",\"an\":\"74191284\",\"text\":\"b\",\"zeit\":2},"
		                 "{\"id\":3,\"von\":\"74191284\",\"an\":\"74191283\",\"text\":\"c\",\"zeit\":3}]}", sp));
		CHECK(sp.ich == "74191283");
		std::vector<Nachricht> neu;
		m.Uebernehmen(sp, true, neu);
		CHECK(m.nummer() == "74191283");
		auto u = m.Unterhaltungen();
		CHECK(u.size() == 1 && u[0].nummer == "74191284" && u[0].ungelesen == 2 && u[0].anzeige() == "Bert");   // nicht mit sich selbst
		CHECK(m.UngelesenGesamt() == 2);
		CHECK(m.Verlauf("0049 3027 4191284").size() == 3 && m.Verlauf("+4930274191284").size() == 3);
		CHECK(m.OffenBis("+4930274191284") == 3);
		m.GelesenBestaetigt("+4930274191284", 3);
		CHECK(m.UngelesenGesamt() == 0 && m.OffenBis("74191284") == 0);
		CHECK(m.Name("+4930274191284") == "Bert");
		m.SetzeNummer("004930274191283");                                    // gleiche Nummer anders geschrieben
		CHECK(m.Verlauf("74191284").size() == 3);
		// Neue Nachricht von der eigenen Nummer zählt nicht als neu
		Seite s2; s2.stand = 5; s2.nachrichten = { N(4, "74191283", "74191284"), N(5, "74191284", "74191283") };
		m.Uebernehmen(s2, false, neu);
		CHECK(neu.size() == 1 && neu[0].id == 5);
		// Ziele: Kennung normalisiert, Rufnummer zum Anzeigen
		std::vector<Ziel> z;
		CHECK(ParseZiele("{\"ziele\":[{\"nummer\":\"74191285\",\"anzeige\":\"+4930274191285\",\"name\":\"\"},"
		                 "{\"nummer\":\"+4930274191286\",\"name\":\"Dora\"}]}", z));
		CHECK(z.size() == 2 && z[0].nummer == "74191285" && z[0].anzeige() == "+4930274191285");
		CHECK(z[1].nummer == "74191286" && z[1].angezeigteNummer() == "74191286" && z[1].anzeige() == "Dora");
		m.SetzeZiele(z);
		CHECK(m.Rufnummer("74191285") == "+4930274191285" && m.Rufnummer("74191299") == "74191299");
		m.Gesendet(N(6, "74191283", "74191285"));
		auto u2 = m.Unterhaltungen();
		CHECK(u2[0].nummer == "74191285" && u2[0].anzeige() == "+4930274191285");
	}

	// Stand des Servers kleiner (zurückgespielte telrise-chat.db): übernehmen und ab dort weiter holen
	{
		Modell m; m.SetzeNummer("22");
		auto hoch = [&](long long) { Ergebnis r; r.ok = true; r.seite.stand = 30; return r; };
		std::vector<Nachricht> neu; std::string f;
		CHECK(m.Abholen(hoch, neu, f) && m.stand() == 30);
		auto zurueck = [&](long long seit) {
			CHECK(seit == 30);
			Ergebnis r; r.ok = true; r.seite.stand = 12; return r;
		};
		CHECK(m.Abholen(zurueck, neu, f) && m.stand() == 12);
		auto weiter = [&](long long seit) {
			CHECK(seit == 12);
			Ergebnis r; r.ok = true; r.seite.stand = 13; r.seite.nachrichten = { N(40, "21", "22") }; return r;
		};
		CHECK(m.Abholen(weiter, neu, f) && m.stand() == 13 && neu.size() == 1 && neu[0].id == 40);
		std::vector<Seite> seiten;
		auto klein = [&](long long) { Ergebnis r; r.ok = true; r.seite.stand = 3; return r; };
		CHECK(SeitenAbrufen(klein, 30, seiten, f) && seiten.size() == 1 && seiten[0].stand == 3);
	}

	// Adressen draußen (name@domain)
	{
		CHECK(Normal(" XMPP:Anna@Example.net/Handy ") == "anna@example.net" && Normal("bob21@example.net") == "bob21@example.net");
		CHECK(GueltigeAdresse("a@example.net") && !GueltigeAdresse("a@example") && !GueltigeAdresse("@example.net"));
		CHECK(!GueltigeAdresse("21") && !GueltigeAdresse("a@b@example.net") && !GueltigeAdresse("a@example."));
		Seite s;
		CHECK(ParseSeite("{\"ich\":\"21\",\"stand\":2,\"nachrichten\":[{\"id\":1,\"von\":\"21\",\"an\":\"anna@example.net\",\"text\":\"x\",\"zeit\":1,\"fehler\":\"unbekannt\"}]}", s));
		CHECK(s.nachrichten.size() == 1 && s.nachrichten[0].an == "anna@example.net" && StatusVon(s.nachrichten[0]) == Status::Fehler);
		CHECK(!ParseEigeneAdresse("{\"ziele\":[]}").moeglich);
		EigeneAdresse leer = ParseEigeneAdresse("{\"ziele\":[],\"adressen\":\"\"}");
		CHECK(leer.moeglich && leer.adresse.empty());
	}

	// Neue Gruppe ohne Nachrichten steht oben in der Liste, nach dem Löschen nicht mehr
	{
		const std::string g = "35c7b58c7782@gruppe.telrise", a = "{\"ich\":\"286\",\"stand\":2,\"gruppen\":[{\"id\":\"" + g +
			"\",\"name\":\"Projekt\",\"mitglieder\":[\"283\",\"192\",\"286\"]}],\"papierkorb\":{},";
		const std::string eine = "{\"id\":1,\"von\":\"283\",\"an\":\"286\",\"text\":\"x\",\"zeit\":1}";
		auto liste = [&](const std::string &rest) {
			Modell m; m.SetzeNummer("286");
			auto holen = [&](long long) { Ergebnis r; r.ok = ParseSeite(a + rest, r.seite); return r; };
			std::vector<Nachricht> neu; std::string f;
			CHECK(m.Abholen(holen, neu, f));
			return m.Unterhaltungen();
		};
		auto u = liste("\"nachrichten\":[" + eine + "]}");
		CHECK(u.size() == 2 && u[0].nummer == g && u[0].anzeige() == "Projekt" && u[0].letzte.id == 0 && u[1].nummer == "283");
		u = liste("\"nachrichten\":[" + eine + ",{\"id\":2,\"von\":\"" + g + "\",\"autor\":\"283\",\"an\":\"286\",\"text\":\"y\",\"zeit\":2}]}");
		CHECK(u.size() == 2 && u[0].nummer == g && u[0].letzte.id == 2);
		u = liste("\"weg\":{\"" + g + "\":5},\"nachrichten\":[" + eine + "]}");
		CHECK(u.size() == 1 && u[0].nummer == "283");
	}

	printf("%d/%d Prüfungen ok\n", gesamt - fehler, gesamt);
	return fehler ? 1 : 0;
}
