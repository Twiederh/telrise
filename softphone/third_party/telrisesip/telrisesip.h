/*
 * telrisesip.h – schlanke C-Schnittstelle zwischen Telrise Softphone (Swift) und baresip.
 *
 * baresip läuft in einem eigenen Thread (re_main). Alle Funktionen dürfen aus jedem Thread aufgerufen
 * werden, außer aus dem Ereignis-Rückruf selbst (der läuft im baresip-Thread – dort nur Daten kopieren
 * und an die App weiterreichen, z.B. per DispatchQueue.main.async).
 *
 * Gespräche werden über ihre SIP-Call-ID angesprochen.
 */
#ifndef TELRISESIP_H
#define TELRISESIP_H

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

enum telrisesip_event {
	TELRISESIP_REGISTER_OK = 1,     /* text: Statuszeile */
	TELRISESIP_REGISTER_FAIL,       /* text: Fehler/Statuszeile */
	TELRISESIP_UNREGISTERED,
	TELRISESIP_CALL_INCOMING,       /* peer: Gegenstelle, text: Anzeigename */
	TELRISESIP_CALL_OUTGOING,
	TELRISESIP_CALL_RINGING,
	TELRISESIP_CALL_PROGRESS,       /* frühe Medien (183) */
	TELRISESIP_CALL_ESTABLISHED,
	TELRISESIP_CALL_CLOSED,         /* text: Grund */
	TELRISESIP_CALL_HOLD,           /* Gegenstelle hält */
	TELRISESIP_CALL_RESUME,         /* Gegenstelle setzt fort */
	TELRISESIP_CALL_MENC,           /* text: Verschlüsselung, z.B. "srtp" */
	TELRISESIP_CALL_DTMF,           /* text: Taste */
	TELRISESIP_LOG,                 /* text: Logzeile */
	TELRISESIP_TRACE,               /* text: SIP-Nachricht; peer: "tx"/"rx" + Gegenstelle */
	TELRISESIP_NOTIFY,              /* call_id: Abo-Nummer, peer: Event, text: Body */
	TELRISESIP_SUB_CLOSED,          /* call_id: Abo-Nummer, peer: Event, text: Grund */
	TELRISESIP_REGISTER2_OK,        /* Zweitserver (telrisesip_set_account2); text wie TELRISESIP_REGISTER_OK */
	TELRISESIP_REGISTER2_FAIL
};

/* ev: enum telrisesip_event; call_id/peer/text können NULL sein */
typedef void (telrisesip_event_h)(int ev, const char *call_id, const char *peer,
			      const char *text, void *arg);

/* Startet baresip. config: Inhalt einer baresip-Konfiguration (Zeilen "name wert"),
 * modules: durch Komma getrennte Modulnamen (z.B. "g711,libg722,opus,srtp,audiounit"). */
int  telrisesip_start(const char *software, const char *config, const char *modules,
		  telrisesip_event_h *eh, void *arg);
void telrisesip_stop(void);
bool telrisesip_running(void);

/* Konto setzen (ersetzt ein vorhandenes). aor im baresip-Format, z.B.
 * "<sip:+49...@cme.local>;auth_user=...;auth_pass=...;outbound=\"sip:gw:5062;transport=tcp\";regint=600"
 * uri_params: hängt an jeden Contact in <...> (z.B. "pn-provider=apns;pn-prid=...;pn-param=...")
 * hdr_params: hängt hinter jeden Contact (z.B. "+u.sip!devicename.ccm.cisco.com=\"SIPMacMini\"")
 * reg_hdr: zusätzlicher Header nur für REGISTER ("Name: Wert") oder NULL
 * Mit regint > 0 meldet sich das Konto gleich an. */
int  telrisesip_set_account(const char *aor, const char *uri_params, const char *hdr_params,
			const char *reg_hdr);
/* Zweites Konto derselben Nummer an einem weiteren Server (Redundanz), nach telrisesip_set_account aufrufen: das
 * setzt die Contact-Parameter für beide und entfernt ein bisheriges zweites. NULL/"" = entfernen. */
int  telrisesip_set_account2(const char *aor);
/* Neue Gespräche über das zweite Konto wählen (solange es eines gibt) */
int  telrisesip_use_second(bool on);
int  telrisesip_register(void);
int  telrisesip_unregister(void);
void telrisesip_remove_account(void);
/* Netz gewechselt (WLAN/Mobilfunk, VPN): Transporte neu aufbauen und neu anmelden */
int  telrisesip_network_changed(void);
/* Ebenso, aber ohne neue Anmeldung: die nächste Anfrage geht über eine frische Verbindung */
int  telrisesip_reset_transports(void);
/* host unter der IP-Adresse addr erreichen (Rand-Proxy); TLS prüft weiter host. NULL = wieder per DNS.
 * Wirkt für neue Verbindungen, danach telrisesip_network_changed aufrufen. */
int  telrisesip_set_host_addr(const char *host, const char *addr);

/* Anruf. from_uri: eigener From (NULL = Konto), replaces: "call-id;to-tag=..;from-tag=.." oder NULL.
 * call_id: Puffer für die Call-ID des neuen Gesprächs. */
int  telrisesip_dial(const char *uri, const char *from_uri, const char *replaces, bool video,
		 char *call_id, size_t call_id_size);
/* Wie telrisesip_dial, aber Video ruhend anbieten (m=video mit a=inactive): Das Gespräch beginnt ohne Bild, Video
 * lässt sich später mit telrisesip_set_video einschalten (ohne Video-Kanal von Anfang an geht das in baresip nicht). */
int  telrisesip_dial_idle_video(const char *uri, const char *from_uri, char *call_id, size_t call_id_size);
int  telrisesip_answer(const char *call_id);
/* Annehmen; video=false lehnt ein angebotenes Video ab (m=video 0) */
int  telrisesip_answer_video(const char *call_id, bool video);
int  telrisesip_hangup(const char *call_id, unsigned scode);
/* Halten/Fortsetzen; hdrs: zusätzliche Header für das re-INVITE inkl. CRLF (z.B. Call-Info) oder NULL */
int  telrisesip_hold(const char *call_id, bool hold, const char *hdrs);
int  telrisesip_mute(const char *call_id, bool mute);
int  telrisesip_send_dtmf(const char *call_id, char key);
/* Kurzinfo für die Anzeige: "codec=G722/16000 menc=srtp" */
int  telrisesip_call_info(const char *call_id, char *buf, size_t size);
/* Tags des SIP-Dialogs als "<lokal> <entfernt>" (Übergabe an ein anderes Gerät per Replaces) */
int  telrisesip_call_tags(const char *call_id, char *buf, size_t size);
/* Anzahl laufender Gespräche */
int  telrisesip_call_count(void);
/* SIP-Nachrichten als TELRISESIP_TRACE-Ereignisse melden (für das Log der App) */
int  telrisesip_set_trace(bool on);

/* Abo (SUBSCRIBE) über das Konto. from_uri: eigener From (NULL = Konto), hdrs: zusätzliche Header inkl. CRLF.
 * NOTIFYs kommen als TELRISESIP_NOTIFY (200 OK schickt telrisesip selbst), das Ende als TELRISESIP_SUB_CLOSED.
 * Ergebnis: Abo-Nummer > 0 oder -Fehler. */
int  telrisesip_subscribe(const char *uri, const char *event, const char *from_uri, unsigned expires,
		      const char *hdrs);
/* Abo beenden (0 = alle) */
void telrisesip_unsubscribe(int id);

/* Eingehenden Anruf per 302 umleiten (z.B. an die Voicemail) */
int  telrisesip_redirect(const char *call_id, const char *uri);
/* Blind Transfer (REFER) */
int  telrisesip_transfer(const char *call_id, const char *uri);

/* Audiogeräte des Audiomoduls (Namen, je Zeile einer) */
int  telrisesip_audio_devices(bool input, char *buf, size_t size);
/* Geräte setzen (NULL = unverändert, "" = Systemstandard); gilt auch für laufende Gespräche */
int  telrisesip_set_audio_devices(const char *input, const char *output);

/* Feste Geräte-ID: Contact mit +sip.instance="<urn:uuid:...>" (Registrar ersetzt dann die alte Anmeldung).
 * Vor telrisesip_set_account aufrufen; NULL/"" = ohne. */
int  telrisesip_set_instance(const char *uuid);
/* iOS: Audio-Sitzung aktiv (CallKit didActivate) bzw. inaktiv – startet/stoppt die Audio-Units */
int  telrisesip_audio_session(bool active);

/* Lokale Aufnahme des Gesprächs (Mikrofon + Gegenstelle gemischt, WAV mono 16 bit); path NULL = beenden.
 * Endet auch mit dem Gespräch. */
int  telrisesip_record(const char *call_id, const char *path);

/* Video (telrisevideo.m): Kamera "telrisecam", Anzeige "telrisedisp", H.264/H.265 über VideoToolbox.
 * Der Handler bekommt jedes Bild als CVPixelBufferRef (nur während des Aufrufs gültig – CFRetain zum Behalten);
 * remote = Bild der Gegenstelle, sonst Vorschau der eigenen Kamera. Aufruf aus beliebigen Threads. */
typedef void (telrisesip_video_h)(bool remote, void *pixel_buffer, void *arg);
#ifdef _WIN32
/* Windows (telrisevideo_win.cpp): pixel_buffer zeigt auf struct telrisesip_frame (NV12), nur während des Aufrufs
 * gültig – zum Behalten kopieren. Aufruf aus dem Kamera- bzw. baresip-Thread. */
struct telrisesip_frame {
	unsigned width, height;
	const unsigned char *y, *uv;   /* Helligkeit; Farbe U/V abwechselnd, halbe Höhe */
	unsigned y_stride, uv_stride;
};
#endif
void telrisesip_set_video_handler(telrisesip_video_h *h, void *arg);
/* Kameras: Zeilen "uniqueID<TAB>Name\n" */
int  telrisesip_video_devices(char *buf, size_t size);
/* Kamera für neue Gespräche (uniqueID, leer = Standard/Frontkamera) */
int  telrisesip_set_video_device(const char *dev);
/* Video im Gespräch an/aus (re-INVITE); ENOTSUP, wenn das Gespräch ohne Video aufgebaut wurde */
int  telrisesip_set_video(const char *call_id, bool on);
/* Gespräch mit Video? */
bool telrisesip_call_video(const char *call_id);
/* Video tatsächlich an (Kanal ausgehandelt und nicht inactive)? Für ruhend angebotenes Video. */
bool telrisesip_call_video_active(const char *call_id);
/* Senden wir gerade Bild? (false, wenn nur die Gegenstelle sendet) */
bool telrisesip_call_video_sending(const char *call_id);
/* macOS: Auswahl für die Bildschirmfreigabe (SCContentFilter aus SCContentSharingPicker, als
 * Unmanaged-Zeiger; telrisesip hält ihn selbst fest). NULL = keine.
 * Windows: Text (const char *) "monitor:<n>" (n-ter Bildschirm, 0 = Hauptbildschirm) oder "window:<hwnd dezimal>". */
void telrisesip_screen_filter(void *filter);
/* Neue Auswahl während des Teilens: laufende Aufnahme umstellen (0) bzw. ENOENT, wenn keine läuft */
int  telrisesip_screen_update(void *filter);
/* Im Gespräch Bildschirm (on, Auswahl vorher mit telrisesip_screen_filter) statt Kamera senden bzw. zurück zur
 * Kamera. Braucht ein Gespräch mit Video (ENOTSUP sonst). */
int  telrisesip_set_screen(const char *call_id, bool on);
/* Markierungen und Mauszeiger-Hervorhebung, die beim Teilen ins gesendete Bild gezeichnet werden (macOS, Windows).
 * n Zahlen, je Markierung: Art, Rot, Grün, Blau, Deckkraft, Breite, Anzahl Punkte, dann x, y je Punkt.
 *   Art 0 = Linienzug, 1 = Scheibe (ein Punkt, Breite = Radius; unter Windows immer am Mauszeiger)
 * Farben und Punkte 0…1, bezogen auf den geteilten Bereich (oben links = 0,0), Breite in Teilen seiner Breite.
 * n = 0 nimmt alles weg. Beim Teilen regelmäßig aufrufen, auch unverändert: Am Mac kommt von einem ruhigen
 * Bildschirm kein neues Bild, der Aufruf schickt dann das letzte mit den neuen Markierungen. */
void telrisesip_screen_marks(const float *data, size_t n);

#ifdef __cplusplus
}
#endif

#endif
