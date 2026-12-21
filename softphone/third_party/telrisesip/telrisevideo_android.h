/* telrisevideo_android.h – Verbindung zwischen der Video-Schicht (telrisevideo_android.c) und der JNI-Brücke */
#ifndef TELRISEVIDEO_ANDROID_H
#define TELRISEVIDEO_ANDROID_H

#include <stdbool.h>
#include <stdint.h>
#include <android/native_window.h>

/* Kamera öffnen (on) bzw. schließen; dev "front"/"back"/"" . Aufruf aus dem baresip-Thread: nicht warten. */
typedef void (telrisevideo_camera_h)(bool on, const char *dev);
void telrisevideo_set_camera_handler(telrisevideo_camera_h *h);
/* Neue Bildgröße (für das Seitenverhältnis der Ansicht), aus dem Kamera- bzw. baresip-Thread */
typedef void (telrisevideo_size_h)(bool remote, unsigned w, unsigned h);
void telrisevideo_set_size_handler(telrisevideo_size_h *h);
/* Ansicht für die Gegenstelle (remote) bzw. die eigene Kamera; NULL = keine. Übernimmt die Referenz. */
void telrisevideo_set_window(bool remote, ANativeWindow *w);
/* Ein Kamerabild (YUV_420_888); rot = Drehung im Uhrzeigersinn, damit es aufrecht steht */
void telrisevideo_camera_frame(const uint8_t *y, unsigned ys, const uint8_t *u, const uint8_t *v, unsigned uvs,
			       unsigned uvpx, unsigned w, unsigned h, int rot, uint64_t ts_us);
#endif
