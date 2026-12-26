// markieren.h – Markieren beim Bildschirm teilen (ui_markieren.cpp), Bedienung in der Leiste (ui_video.cpp).
// Alles im Hauptthread aufrufen.
#pragma once
#include <windows.h>

enum class Werkzeug { Stift, Textmarker, Pfeil, Rahmen };
constexpr int kMarkierFarben = 4;
struct MarkierEinstellungen {
	Werkzeug werkzeug = Werkzeug::Stift;
	int farbe = 0;
	int sekunden = 5;      // so lange bleiben neue Markierungen stehen, 0 = dauerhaft
	bool zeiger = true;    // Mauszeiger für die Gegenseite hervorheben
};
const COLORREF *MarkierFarben();
const MarkierEinstellungen &MarkierenEinstellungen();
void MarkierenEinstellen(const MarkierEinstellungen &e);   // merkt sie auch in der Registry
bool MarkierenAktiv();             // es wird gerade gezeichnet
bool MarkierenVorhanden();
void MarkierenSetzen(bool an);     // nur beim Teilen; Esc beendet es
void MarkierenZurueck();           // letzte Markierung entfernen
void MarkierenLeeren();
void MarkierenTeilenGeaendert();   // von Sip: Teilen begonnen, gewechselt oder beendet
void VideoLeisteNeu();             // Leiste an den Stand anpassen (ui_video.cpp)
