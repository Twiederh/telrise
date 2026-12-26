/*
 * telrisevideo_stub.c – Video-Teil der C-Schicht für Plattformen ohne telrisevideo.m (Windows).
 * Die Windows-App telefoniert vorerst nur mit Ton: keine Kamera, keine Anzeige, keine Bildschirmfreigabe.
 */
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include "telrisesip.h"

#ifndef ENOTSUP
#define ENOTSUP 129
#endif

int telrisevideo_init(void) { return 0; }
void telrisevideo_close(void) {}

void telrisesip_set_video_handler(telrisesip_video_h *h, void *arg) { (void)h; (void)arg; }

int telrisesip_video_devices(char *buf, size_t size)
{
	if (!buf || !size)
		return EINVAL;
	buf[0] = '\0';
	return 0;
}

void telrisesip_screen_filter(void *filter) { (void)filter; }
int telrisesip_screen_update(void *filter) { (void)filter; return ENOTSUP; }
void telrisesip_screen_marks(const float *data, size_t n) { (void)data; (void)n; }
