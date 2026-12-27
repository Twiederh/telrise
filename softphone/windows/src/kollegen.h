// kollegen.h – Besetztanzeige „Kollegen“ (ui_kollegen.cpp). Gegenstück zu KollegenModell/LobbyWatcher am Mac.
// Präsenz kommt nie per Push: Der Long-Poll in sip.cpp fragt sie nur mit, solange das Fenster sichtbar ist.
#pragma once
#include <string>

std::wstring KollegenTitel();   // Name der Liste: „Kollegen“ oder der eigene aus telrise (nur Hauptthread)
void ShowKollegen();           // Fenster „Kollegen“ öffnen (nur Hauptthread)
bool KollegenAktiv();          // Fenster sichtbar? (aus jedem Thread)
long long KollegenStand();     // Stand der zuletzt geladenen Liste, -1 = noch keine (aus jedem Thread)
void KollegenLaden();          // Liste neu holen (aus jedem Thread; läuft im Hintergrund, gleichzeitige Aufrufe werden gebündelt)
