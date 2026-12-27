// kollegen.h – Besetztanzeige „Kollegen“ (ui_kollegen.cpp). Gegenstück zu KollegenModell/LobbyWatcher am Mac.
// Präsenz kommt nie per Push: Der Long-Poll in sip.cpp fragt sie nur mit, solange der Reiter „Kollegen“ oder „Nachrichten“ zu sehen ist.
#pragma once
#include <string>

std::wstring KollegenTitel();   // Name der Liste: „Kollegen“ oder der eigene aus telrise (nur Hauptthread)
void ShowKollegen();           // Fenster „Kollegen“ öffnen (nur Hauptthread)
void KollegenBeobachten(bool an);                  // Reiter „Nachrichten“ zeigt die Zustände (nur Hauptthread)
unsigned KollegenFarbe(const std::string &nummer); // 0xRRGGBB zu einer Nummer aus dem Chat, grau = unbekannt (nur Hauptthread)
bool KollegenAktiv();          // Zustände zu sehen? (aus jedem Thread)
long long KollegenStand();     // Stand der zuletzt geladenen Liste, -1 = noch keine (aus jedem Thread)
void KollegenLaden();          // Liste neu holen (aus jedem Thread; läuft im Hintergrund, gleichzeitige Aufrufe werden gebündelt)
