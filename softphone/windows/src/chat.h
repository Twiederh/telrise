// chat.h – Chat „Nachrichten“ (ui_chat.cpp). Gegenstück zu ChatModell/ChatBereich am Mac.
// Änderungen meldet telrise im Long-Poll (`type: "chat"`, ohne Text); die App holt dann `seit=<stand>`.
#pragma once

void ShowChat();              // Fenster „Nachrichten“ öffnen (nur Hauptthread)
void ChatAnAus(bool an);      // Modul laut /client/v1/info (nur Hauptthread); bei „an“ wird geladen
bool ChatAn();                // Modul eingeschaltet? (nur Hauptthread)
void ChatLaden();             // Nachrichten neu holen (nur Hauptthread; gleichzeitige Aufrufe werden gebündelt)
void ChatZustaendeNeu();      // Besetztanzeige geändert: Punkte vor den Namen neu zeichnen (nur Hauptthread)
int ChatUngelesen();         // Anzahl ungelesener eingegangener Nachrichten (nur Hauptthread)
