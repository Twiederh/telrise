/*
 * telrisevideo_android.c – Video für Telrise Softphone unter Android (Gegenstück zu telrisevideo.m):
 *
 *   vidsrc  "telrisecam"   Kamera. Öffnen und schließen tut die App (Camera2, Kotlin) auf Zuruf, die Bilder kommen
 *                          über telrisevideo_camera_frame und werden hier aufrecht gedreht (NV12)
 *   vidisp  "telrisedisp"  zeichnet auf das ANativeWindow aus telrisevideo_set_window
 *   vidcodec H264 (packetization-mode=1, Constrained Baseline 42e01f) und H265 über AMediaCodec
 *
 * RTP-Verpackung/-Entpackung wie telrisevideo.m (FU-A/STAP-A).
 */
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <dlfcn.h>
#include <android/native_window.h>
#include <media/NdkMediaCodec.h>
#include <media/NdkMediaFormat.h>
#include <re.h>
#include <rem.h>
#include <baresip.h>
#include "telrisesip.h"
#include "telrisecodec.h"
#include "telrisevideo_android.h"

enum {
	DECODE_MAXSZ = 1048576,
	COLOR_PLANAR = 19,
	COLOR_SEMIPLANAR = 21,
	FLAG_KEY = 1,
	FLAG_CONFIG = 2,
};

/* ---------------------------------------------------------------- Anzeige auf ANativeWindow */

static pthread_mutex_t win_mx = PTHREAD_MUTEX_INITIALIZER;
static ANativeWindow *win[2];                    /* 0 = eigene Kamera, 1 = Gegenstelle */
static telrisevideo_size_h *size_h;
static unsigned last_w[2], last_h[2];

void telrisevideo_set_window(bool remote, ANativeWindow *w)
{
	pthread_mutex_lock(&win_mx);
	if (win[remote])
		ANativeWindow_release(win[remote]);
	win[remote] = w;                         /* die Referenz geht an uns über */
	pthread_mutex_unlock(&win_mx);
}

void telrisevideo_set_size_handler(telrisevideo_size_h *h)
{
	size_h = h;
}

static inline uint8_t clamp8(int v)
{
	return v < 0 ? 0 : v > 255 ? 255 : (uint8_t)v;
}

/* NV12 -> RGBX (BT.601, begrenzter Bereich), jedes step-te Pixel; mirror spiegelt die Vorschau */
static void show(bool remote, unsigned w, unsigned h, const uint8_t *y, unsigned ys, const uint8_t *uv, unsigned uvs)
{
	const unsigned step = remote ? 1 : 4;
	unsigned dw = w / step, dh = h / step;
	ANativeWindow_Buffer b;

	if (last_w[remote] != w || last_h[remote] != h) {
		last_w[remote] = w;
		last_h[remote] = h;
		if (size_h)
			size_h(remote, w, h);
	}
	pthread_mutex_lock(&win_mx);
	if (!win[remote] || !dw || !dh)
		goto out;
	if (ANativeWindow_getWidth(win[remote]) != (int)dw || ANativeWindow_getHeight(win[remote]) != (int)dh ||
	    ANativeWindow_getFormat(win[remote]) != WINDOW_FORMAT_RGBX_8888)
		ANativeWindow_setBuffersGeometry(win[remote], (int)dw, (int)dh, WINDOW_FORMAT_RGBX_8888);
	if (ANativeWindow_lock(win[remote], &b, NULL) != 0)
		goto out;
	if (b.width < (int)dw)
		dw = (unsigned)b.width;
	if (b.height < (int)dh)
		dh = (unsigned)b.height;
	if (b.format == WINDOW_FORMAT_RGBX_8888 || b.format == WINDOW_FORMAT_RGBA_8888) {
		for (unsigned r = 0; r < dh; r++) {
			const uint8_t *py = y + (size_t)(r * step) * ys;
			const uint8_t *pc = uv + (size_t)(r * step / 2) * uvs;
			uint8_t *d = (uint8_t *)b.bits + (size_t)r * b.stride * 4;
			for (unsigned c = 0; c < dw; c++) {
				unsigned x = remote ? c : (dw - 1 - c) * step;
				int l = 298 * (py[x] - 16) + 128;
				int u = pc[x & ~1u] - 128, v = pc[x | 1u] - 128;
				d[0] = clamp8((l + 409 * v) >> 8);
				d[1] = clamp8((l - 100 * u - 208 * v) >> 8);
				d[2] = clamp8((l + 516 * u) >> 8);
				d[3] = 255;
				d += 4;
			}
		}
	}
	ANativeWindow_unlockAndPost(win[remote]);
 out:
	pthread_mutex_unlock(&win_mx);
}


/* ---------------------------------------------------------------- Kamera */

struct vidsrc_st {
	vidsrc_frame_h *frameh;
	void *arg;
};

static pthread_mutex_t cam_mx = PTHREAD_MUTEX_INITIALIZER;
static struct vidsrc_st *cam;                    /* höchstens eine Kamera zugleich */
static telrisevideo_camera_h *camera_h;
static uint8_t *cam_buf;
static size_t cam_size;

void telrisevideo_set_camera_handler(telrisevideo_camera_h *h)
{
	camera_h = h;
}

static void cam_destructor(void *arg)
{
	struct vidsrc_st *st = arg;
	bool aus = false;

	pthread_mutex_lock(&cam_mx);
	if (cam == st) {
		cam = NULL;
		aus = true;
	}
	pthread_mutex_unlock(&cam_mx);
	if (aus && camera_h)
		camera_h(false, "");
}

static int cam_alloc(struct vidsrc_st **stp, const struct vidsrc *vs, struct vidsrc_prm *prm, const struct vidsz *size,
		     const char *fmt, const char *dev, vidsrc_frame_h *frameh, vidsrc_packet_h *packeth,
		     vidsrc_error_h *errorh, void *arg)
{
	struct vidsrc_st *st;
	(void)vs; (void)prm; (void)size; (void)fmt; (void)packeth; (void)errorh;

	if (!stp || !frameh)
		return EINVAL;
	st = mem_zalloc(sizeof(*st), cam_destructor);
	if (!st)
		return ENOMEM;
	st->frameh = frameh;
	st->arg = arg;
	pthread_mutex_lock(&cam_mx);
	cam = st;
	pthread_mutex_unlock(&cam_mx);
	if (camera_h)
		camera_h(true, dev ? dev : "");
	*stp = st;
	return 0;
}

/* Ziel (dw x dh) aus der Quelle, um rot Grad im Uhrzeigersinn gedreht */
static void rotate_plane(uint8_t *d, unsigned dw, unsigned dh, const uint8_t *s, unsigned stride, unsigned px,
			 unsigned sw, unsigned sh, int rot, unsigned dpx)
{
	const ptrdiff_t st = (ptrdiff_t)stride, p = (ptrdiff_t)px;
	const uint8_t *o;
	ptrdiff_t dc, dr;                        /* Schritt je Spalte bzw. Zeile des Ziels */

	switch (rot) {
	case 90:  o = s + (sh - 1) * st;                  dc = -st; dr = p;   break;
	case 180: o = s + (sh - 1) * st + (sw - 1) * p;   dc = -p;  dr = -st; break;
	case 270: o = s + (sw - 1) * p;                   dc = st;  dr = -p;  break;
	default:  o = s;                                  dc = p;   dr = st;  break;
	}
	for (unsigned r = 0; r < dh; r++) {
		const uint8_t *q = o + (ptrdiff_t)r * dr;
		uint8_t *z = d + (size_t)r * dw * dpx;
		if (dc == 1 && dpx == 1) {
			memcpy(z, q, dw);
			continue;
		}
		for (unsigned c = 0; c < dw; c++, q += dc, z += dpx)
			*z = *q;
	}
}

void telrisevideo_camera_frame(const uint8_t *y, unsigned ys, const uint8_t *u, const uint8_t *v, unsigned uvs,
			       unsigned uvpx, unsigned w, unsigned h, int rot, uint64_t ts_us)
{
	w &= ~1u;
	h &= ~1u;
	const bool quer = rot == 90 || rot == 270;
	const unsigned dw = quer ? h : w, dh = quer ? w : h;
	const size_t need = (size_t)dw * dh * 3 / 2;
	struct vidframe f;

	if (!y || !u || !v || !w || !h)
		return;
	pthread_mutex_lock(&cam_mx);
	if (!cam)
		goto out;
	if (cam_size < need) {
		uint8_t *n = realloc(cam_buf, need);
		if (!n)
			goto out;
		cam_buf = n;
		cam_size = need;
	}
	uint8_t *duv = cam_buf + (size_t)dw * dh;
	rotate_plane(cam_buf, dw, dh, y, ys, 1, w, h, rot, 1);
	rotate_plane(duv, dw / 2, dh / 2, u, uvs, uvpx, w / 2, h / 2, rot, 2);
	rotate_plane(duv + 1, dw / 2, dh / 2, v, uvs, uvpx, w / 2, h / 2, rot, 2);
	show(false, dw, dh, cam_buf, dw, duv, dw);

	memset(&f, 0, sizeof(f));
	f.fmt = VID_FMT_NV12;
	f.size.w = dw;
	f.size.h = dh;
	f.data[0] = cam_buf;
	f.linesize[0] = (uint16_t)dw;
	f.data[1] = duv;
	f.linesize[1] = (uint16_t)dw;
	cam->frameh(&f, ts_us, cam->arg);
 out:
	pthread_mutex_unlock(&cam_mx);
}


/* ---------------------------------------------------------------- Bild der Gegenstelle */

struct vidisp_st {
	uint8_t *uv;
	size_t size;
};

static void disp_destructor(void *arg)
{
	struct vidisp_st *st = arg;
	free(st->uv);
}

static int disp_alloc(struct vidisp_st **vp, const struct vidisp *vd, struct vidisp_prm *prm, const char *dev,
		      vidisp_resize_h *resizeh, void *arg)
{
	(void)vd; (void)prm; (void)dev; (void)resizeh; (void)arg;
	*vp = mem_zalloc(sizeof(struct vidisp_st), disp_destructor);
	return *vp ? 0 : ENOMEM;
}

static int disp_disp(struct vidisp_st *st, const char *title, const struct vidframe *f, uint64_t ts)
{
	(void)title; (void)ts;
	if (!f || !f->data[0])
		return 0;
	const unsigned w = f->size.w & ~1u, h = f->size.h & ~1u;
	if (f->fmt == VID_FMT_NV12) {
		show(true, w, h, f->data[0], f->linesize[0], f->data[1], f->linesize[1]);
		return 0;
	}
	if (f->fmt != VID_FMT_YUV420P)
		return ENOTSUP;
	const size_t need = (size_t)w * h / 2;
	if (st->size < need) {
		uint8_t *n = realloc(st->uv, need);
		if (!n)
			return ENOMEM;
		st->uv = n;
		st->size = need;
	}
	for (unsigned r = 0; r < h / 2; r++) {
		const uint8_t *u = f->data[1] + (size_t)r * f->linesize[1], *v = f->data[2] + (size_t)r * f->linesize[2];
		uint8_t *d = st->uv + (size_t)r * w;
		for (unsigned c = 0; c < w / 2; c++) {
			d[2 * c] = u[c];
			d[2 * c + 1] = v[c];
		}
	}
	show(true, w, h, f->data[0], f->linesize[0], st->uv, w);
	return 0;
}


/* ---------------------------------------------------------------- Kodierer */

struct videnc_state {
	bool h265;
	struct videnc_param prm;
	videnc_packet_h *pkth;
	const struct video *vid;
	AMediaCodec *mc;
	struct vidsz size;
	unsigned stride, slice;
	struct mbuf *out;                        /* Annex-B des zuletzt kodierten Bildes */
	struct mbuf *cfg;                        /* SPS/PPS */
};

static void enc_reset(struct videnc_state *st)
{
	if (st->mc) {
		AMediaCodec_stop(st->mc);
		AMediaCodec_delete(st->mc);
		st->mc = NULL;
	}
	st->size.w = st->size.h = 0;
}

static void enc_destructor(void *arg)
{
	struct videnc_state *st = arg;
	enc_reset(st);
	mem_deref(st->out);
	mem_deref(st->cfg);
}

static bool enc_start(struct videnc_state *st, unsigned w, unsigned h, unsigned fps, unsigned br, bool profil)
{
	AMediaFormat *f = AMediaFormat_new();
	media_status_t s;

	const char *mime = st->h265 ? "video/hevc" : "video/avc";
	st->mc = AMediaCodec_createEncoderByType(mime);
	if (!st->mc) {
		AMediaFormat_delete(f);
		return false;
	}
	AMediaFormat_setString(f, "mime", mime);
	AMediaFormat_setInt32(f, "width", (int32_t)w);
	AMediaFormat_setInt32(f, "height", (int32_t)h);
	AMediaFormat_setInt32(f, "bitrate", (int32_t)br);
	AMediaFormat_setInt32(f, "frame-rate", (int32_t)fps);
	AMediaFormat_setInt32(f, "i-frame-interval", 5);
	AMediaFormat_setInt32(f, "color-format", COLOR_SEMIPLANAR);
	AMediaFormat_setInt32(f, "stride", (int32_t)w);
	AMediaFormat_setInt32(f, "slice-height", (int32_t)h);
	AMediaFormat_setInt32(f, "priority", 0);
	if (profil) {
		/* Baseline 3.1 ohne B-Bilder: das verstehen die Cisco-Telefone und Webex (42e01f im SDP) */
		/* H.265: Main, Level 3.1 */
		AMediaFormat_setInt32(f, "profile", 1);
		AMediaFormat_setInt32(f, "level", st->h265 ? 0x100 : 0x200);
		AMediaFormat_setInt32(f, "bitrate-mode", 2);
		AMediaFormat_setInt32(f, "max-bframes", 0);
		AMediaFormat_setInt32(f, "latency", 1);
	}
	s = AMediaCodec_configure(st->mc, f, NULL, NULL, AMEDIACODEC_CONFIGURE_FLAG_ENCODE);
	if (s == AMEDIA_OK)
		s = AMediaCodec_start(st->mc);
	AMediaFormat_delete(f);
	if (s != AMEDIA_OK) {
		AMediaCodec_delete(st->mc);
		st->mc = NULL;
	}
	return s == AMEDIA_OK;
}

static int enc_open(struct videnc_state *st, unsigned w, unsigned h)
{
	const unsigned fps = st->prm.fps > 0 ? (unsigned)(st->prm.fps + 0.5) : 30;
	const unsigned br = st->prm.bitrate ? st->prm.bitrate : 1500000;
	typedef AMediaFormat *(infmt_h)(AMediaCodec *);

	enc_reset(st);
	if (!enc_start(st, w, h, fps, br, true) && !enc_start(st, w, h, fps, br, false)) {
		warning("telrisevideo: %s-Kodierer %ux%u startet nicht\n", st->h265 ? "H.265" : "H.264", w, h);
		return ENODEV;
	}
	st->size.w = w;
	st->size.h = h;
	st->stride = w;
	st->slice = h;
	/* Zeilenabstand des Eingangspuffers (AMediaCodec_getInputFormat gibt es ab Android 9) */
	infmt_h *infmt = (infmt_h *)dlsym(RTLD_DEFAULT, "AMediaCodec_getInputFormat");
	AMediaFormat *f = infmt ? infmt(st->mc) : NULL;
	if (f) {
		int32_t v;
		if (AMediaFormat_getInt32(f, "stride", &v) && v >= (int32_t)w)
			st->stride = (unsigned)v;
		if (AMediaFormat_getInt32(f, "slice-height", &v) && v >= (int32_t)h)
			st->slice = (unsigned)v;
		AMediaFormat_delete(f);
	}
	mbuf_rewind(st->cfg);
	info("telrisevideo: Kodierer %s %ux%u (Zeile %u), %u kbit/s\n", st->h265 ? "H265" : "H264", w, h, st->stride, br / 1000);
	return 0;
}

static int enc_update(struct videnc_state **vesp, const struct vidcodec *vc, struct videnc_param *prm,
		      const char *fmtp, videnc_packet_h *pkth, const struct video *vid)
{
	struct videnc_state *st;
	(void)fmtp;

	if (!vesp || !vc || !prm || !pkth)
		return EINVAL;
	if (*vesp) {
		(*vesp)->prm = *prm;
		return 0;
	}
	st = mem_zalloc(sizeof(*st), enc_destructor);
	if (!st)
		return ENOMEM;
	st->h265 = 0 == str_casecmp(vc->name, "H265");
	st->prm = *prm;
	st->pkth = pkth;
	st->vid = vid;
	st->out = mbuf_alloc(65536);
	st->cfg = mbuf_alloc(128);
	if (!st->out || !st->cfg) {
		mem_deref(st);
		return ENOMEM;
	}
	*vesp = st;
	return 0;
}

/* Fertige Bilder abholen und als RTP verschicken */
static int enc_drain(struct videnc_state *st)
{
	int err = 0;
	for (;;) {
		AMediaCodecBufferInfo bi;
		ssize_t i = AMediaCodec_dequeueOutputBuffer(st->mc, &bi, 0);
		if (i == AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED || i == AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED)
			continue;
		if (i < 0)
			return err;
		size_t cap = 0;
		uint8_t *p = AMediaCodec_getOutputBuffer(st->mc, (size_t)i, &cap);
		if (p && bi.size > 0) {
			p += bi.offset;
			if (bi.flags & FLAG_CONFIG) {
				mbuf_rewind(st->cfg);
				mbuf_write_mem(st->cfg, p, (size_t)bi.size);
			}
			else {
				const uint64_t t = video_calc_rtp_timestamp_fix((uint64_t)bi.presentationTimeUs);
				err |= telrise_bild(st->out, p, (size_t)bi.size, st->cfg, st->h265,
						    !st->h265 && telrisesip_biete_h265(st->vid));
				err |= st->h265
					? h265_packetize(t, st->out->buf, st->out->end, st->prm.pktsize,
							 (h265_packet_h *)st->pkth, (void *)st->vid)
					: h264_packetize(t, st->out->buf, st->out->end, st->prm.pktsize,
							 (h264_packet_h *)st->pkth, (void *)st->vid);
			}
		}
		AMediaCodec_releaseOutputBuffer(st->mc, (size_t)i, false);
	}
}

static int enc_encode(struct videnc_state *st, bool update, const struct vidframe *f, uint64_t ts)
{
	if (!st || !f || (f->fmt != VID_FMT_NV12 && f->fmt != VID_FMT_YUV420P))
		return EINVAL;
	const unsigned w = f->size.w & ~1u, h = f->size.h & ~1u;
	if (!st->mc || st->size.w != w || st->size.h != h) {
		int err = enc_open(st, w, h);
		if (err)
			return err;
	}
	else if (update) {
		AMediaFormat *p = AMediaFormat_new();
		AMediaFormat_setInt32(p, "request-sync", 0);
		AMediaCodec_setParameters(st->mc, p);
		AMediaFormat_delete(p);
	}

	ssize_t i = AMediaCodec_dequeueInputBuffer(st->mc, 5000);
	if (i >= 0) {
		size_t cap = 0;
		uint8_t *d = AMediaCodec_getInputBuffer(st->mc, (size_t)i, &cap);
		const size_t ys = (size_t)st->stride * st->slice;
		size_t len = ys + (size_t)st->stride * (h / 2);
		if (!d || cap < ys + (size_t)st->stride * (h / 2 - 1) + w) {
			AMediaCodec_queueInputBuffer(st->mc, (size_t)i, 0, 0, ts, 0);
			warning("telrisevideo: Eingangspuffer zu klein (%zu)\n", cap);
			return EPROTO;
		}
		if (len > cap)
			len = cap;
		for (unsigned r = 0; r < h; r++)
			memcpy(d + (size_t)r * st->stride, f->data[0] + (size_t)r * f->linesize[0], w);
		for (unsigned r = 0; r < h / 2; r++) {
			uint8_t *z = d + ys + (size_t)r * st->stride;
			if (f->fmt == VID_FMT_NV12) {
				memcpy(z, f->data[1] + (size_t)r * f->linesize[1], w);
				continue;
			}
			const uint8_t *u = f->data[1] + (size_t)r * f->linesize[1];
			const uint8_t *v = f->data[2] + (size_t)r * f->linesize[2];
			for (unsigned c = 0; c < w / 2; c++) {
				z[2 * c] = u[c];
				z[2 * c + 1] = v[c];
			}
		}
		if (AMediaCodec_queueInputBuffer(st->mc, (size_t)i, 0, len, ts, 0) != AMEDIA_OK) {
			warning("telrisevideo: Kodieren gescheitert\n");
			enc_reset(st);
			return EPROTO;
		}
	}
	return enc_drain(st);
}


/* ---------------------------------------------------------------- Dekodierer */

struct viddec_state {
	bool h265;
	const struct video *vid;
	struct mbuf *mb;                         /* Annex-B des aktuellen Bildes */
	size_t frag_start;
	bool frag;
	uint16_t frag_seq;
	AMediaCodec *mc;
	bool bereit;                             /* Schlüsselbild mit SPS gesehen */
	unsigned w, h, x, y, stride, slice;
	unsigned fw, fh;                /* Größe des Bildes in frame (w/h können schon die nächste sein) */
	int color;
	uint8_t *frame;                          /* NV12, gültig bis zum nächsten Bild */
	size_t size;
	uint64_t n;
};

static void dec_reset(struct viddec_state *st)
{
	if (st->mc) {
		AMediaCodec_stop(st->mc);
		AMediaCodec_delete(st->mc);
		st->mc = NULL;
	}
	st->bereit = false;
}

static void dec_destructor(void *arg)
{
	struct viddec_state *st = arg;
	dec_reset(st);
	mem_deref(st->mb);
	free(st->frame);
}

static int dec_open(struct viddec_state *st)
{
	AMediaFormat *f = AMediaFormat_new();
	media_status_t s = AMEDIA_ERROR_UNKNOWN;

	const char *mime = st->h265 ? "video/hevc" : "video/avc";
	st->mc = AMediaCodec_createDecoderByType(mime);
	if (st->mc) {
		AMediaFormat_setString(f, "mime", mime);
		AMediaFormat_setInt32(f, "width", 1280);
		AMediaFormat_setInt32(f, "height", 720);
		AMediaFormat_setInt32(f, "max-input-size", DECODE_MAXSZ);
		AMediaFormat_setInt32(f, "color-format", COLOR_SEMIPLANAR);
		AMediaFormat_setInt32(f, "low-latency", 1);
		AMediaFormat_setInt32(f, "priority", 0);
		s = AMediaCodec_configure(st->mc, f, NULL, NULL, 0);
		if (s == AMEDIA_OK)
			s = AMediaCodec_start(st->mc);
	}
	AMediaFormat_delete(f);
	if (s != AMEDIA_OK) {
		warning("telrisevideo: %s-Dekodierer startet nicht (%d)\n", st->h265 ? "H.265" : "H.264", (int)s);
		if (st->mc)
			AMediaCodec_delete(st->mc);
		st->mc = NULL;
		return ENODEV;
	}
	st->w = st->h = 0;
	return 0;
}

static int dec_update(struct viddec_state **vdsp, const struct vidcodec *vc, const char *fmtp, const struct video *vid)
{
	struct viddec_state *st;
	(void)fmtp;

	if (!vdsp || !vc)
		return EINVAL;
	if (*vdsp)
		return 0;
	st = mem_zalloc(sizeof(*st), dec_destructor);
	if (!st)
		return ENOMEM;
	st->h265 = 0 == str_casecmp(vc->name, "H265");
	st->vid = vid;
	st->mb = mbuf_alloc(65536);
	if (!st->mb) {
		mem_deref(st);
		return ENOMEM;
	}
	*vdsp = st;
	return 0;
}

static void dec_format(struct viddec_state *st)
{
	AMediaFormat *f = AMediaCodec_getOutputFormat(st->mc);
	int32_t w = 0, h = 0, v, l, r, t, b;

	if (!f)
		return;
	AMediaFormat_getInt32(f, "width", &w);
	AMediaFormat_getInt32(f, "height", &h);
	st->stride = AMediaFormat_getInt32(f, "stride", &v) && v >= w ? (unsigned)v : (unsigned)w;
	st->slice = AMediaFormat_getInt32(f, "slice-height", &v) && v >= h ? (unsigned)v : (unsigned)h;
	st->color = AMediaFormat_getInt32(f, "color-format", &v) ? v : COLOR_SEMIPLANAR;
	st->x = st->y = 0;
	st->w = (unsigned)w;
	st->h = (unsigned)h;
	if (AMediaFormat_getInt32(f, "crop-left", &l) && AMediaFormat_getInt32(f, "crop-right", &r) &&
	    AMediaFormat_getInt32(f, "crop-top", &t) && AMediaFormat_getInt32(f, "crop-bottom", &b) &&
	    l >= 0 && t >= 0 && r > l && b > t && r < (int32_t)st->stride && b < (int32_t)st->slice) {
		st->x = (unsigned)l & ~1u;
		st->y = (unsigned)t & ~1u;
		st->w = (unsigned)(r - l + 1);
		st->h = (unsigned)(b - t + 1);
	}
	st->w &= ~1u;
	st->h &= ~1u;
	AMediaFormat_delete(f);
	info("telrisevideo: Dekodierer %s %ux%u (Zeile %u, Höhe %u, Farbe %d)\n", st->h265 ? "H265" : "H264", st->w, st->h, st->stride, st->slice,
	     st->color);
}

/* Bild aus dem Ausgangspuffer nach st->frame (NV12) */
static bool dec_copy(struct viddec_state *st, const uint8_t *p, size_t len)
{
	const unsigned w = st->w, h = st->h;
	const bool planar = st->color == COLOR_PLANAR;
	const size_t need = (size_t)w * h * 3 / 2, ys = (size_t)st->stride * st->slice;
	const unsigned cs = planar ? st->stride / 2 : st->stride;
	const size_t ende = planar ? ys + (size_t)cs * (st->slice / 2) + (size_t)cs * ((st->y + h) / 2 - 1) + (st->x + w) / 2
		: ys + (size_t)cs * ((st->y + h) / 2 - 1) + st->x + w;

	if (!w || !h || len < ende)
		return false;
	if (st->size < need) {
		uint8_t *n = realloc(st->frame, need);
		if (!n)
			return false;
		st->frame = n;
		st->size = need;
	}
	st->fw = w;
	st->fh = h;
	for (unsigned r = 0; r < h; r++)
		memcpy(st->frame + (size_t)r * w, p + (size_t)(r + st->y) * st->stride + st->x, w);
	uint8_t *duv = st->frame + (size_t)w * h;
	for (unsigned r = 0; r < h / 2; r++) {
		uint8_t *d = duv + (size_t)r * w;
		if (!planar) {
			memcpy(d, p + ys + (size_t)(r + st->y / 2) * cs + st->x, w);
			continue;
		}
		const uint8_t *u = p + ys + (size_t)(r + st->y / 2) * cs + st->x / 2;
		const uint8_t *v = u + (size_t)cs * (st->slice / 2);
		for (unsigned c = 0; c < w / 2; c++) {
			d[2 * c] = u[c];
			d[2 * c + 1] = v[c];
		}
	}
	return true;
}

/* fertiges Bild (Annex-B in st->mb) dekodieren */
static int dec_frame(struct viddec_state *st, struct vidframe *frame, bool *intra)
{
	bool got = false;

	*intra = telrise_key(st->mb->buf, st->mb->end, st->h265) != NULL;
	if (*intra)
		telrisesip_peer_h265(st->vid, st->h265 || telrise_sei_in(st->mb->buf, st->mb->end));
	if (!st->mc) {
		int err = dec_open(st);
		if (err)
			return err;
	}
	if (!st->bereit) {
		if (!telrise_sps(st->mb->buf, st->mb->end, st->h265))
			return EPROTO;           /* baresip fordert dann ein Schlüsselbild an */
		st->bereit = true;
	}
	ssize_t i = AMediaCodec_dequeueInputBuffer(st->mc, 5000);
	if (i >= 0) {
		size_t cap = 0;
		uint8_t *d = AMediaCodec_getInputBuffer(st->mc, (size_t)i, &cap);
		const size_t n = d && st->mb->end <= cap ? st->mb->end : 0;
		if (n)
			memcpy(d, st->mb->buf, n);
		if (AMediaCodec_queueInputBuffer(st->mc, (size_t)i, 0, n, st->n++ * 33333, 0) != AMEDIA_OK) {
			warning("telrisevideo: Dekodieren gescheitert\n");
			dec_reset(st);
			return EPROTO;
		}
	}
	for (int guard = 0; guard < 8; guard++) {
		AMediaCodecBufferInfo bi;
		ssize_t o = AMediaCodec_dequeueOutputBuffer(st->mc, &bi, 0);
		if (o == AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED) {
			dec_format(st);
			continue;
		}
		if (o == AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED)
			continue;
		if (o == AMEDIACODEC_INFO_TRY_AGAIN_LATER)
			break;
		if (o < 0) {
			warning("telrisevideo: Dekodierer-Ausgabe: %zd\n", o);
			dec_reset(st);
			return EPROTO;
		}
		size_t cap = 0;
		uint8_t *p = AMediaCodec_getOutputBuffer(st->mc, (size_t)o, &cap);
		if (p && bi.size > 0) {
			if (!st->w)
				dec_format(st);
			got = dec_copy(st, p + bi.offset, (size_t)bi.size) || got;
		}
		AMediaCodec_releaseOutputBuffer(st->mc, (size_t)o, false);
	}
	if (!got)
		return 0;
	frame->fmt = VID_FMT_NV12;
	frame->size.w = st->fw;
	frame->size.h = st->fh;
	frame->data[0] = st->frame;
	frame->linesize[0] = (uint16_t)st->fw;
	frame->data[1] = st->frame + (size_t)st->fw * st->fh;
	frame->linesize[1] = (uint16_t)st->fw;
	frame->data[2] = frame->data[3] = NULL;
	return 0;
}

static void frag_rewind(struct viddec_state *st)
{
	st->mb->pos = st->frag_start;
	st->mb->end = st->frag_start;
}

/* RTP -> Annex-B, wie telrisevideo.m (dec_decode_h264) */
static int dec_decode(struct viddec_state *st, struct vidframe *frame, struct viddec_packet *pkt)
{
	static const uint8_t sc[3] = { 0, 0, 1 };
	struct h264_nal_header hdr;
	struct mbuf *src;
	int err;

	if (!st || !frame || !pkt || !pkt->mb)
		return EINVAL;
	src = pkt->mb;
	pkt->intra = false;
	if (st->h265) {
		bool weg;
		err = telrise_h265_rtp(st->mb, &st->frag_start, &st->frag, &st->frag_seq, src, pkt->hdr->seq, &weg);
		if (weg)
			return 0;
		if (err)
			goto out;
		goto fertig;
	}
	err = h264_nal_header_decode(&hdr, src);
	if (err)
		return err;
	if (st->frag && hdr.type != H264_NALU_FU_A) {
		frag_rewind(st);
		st->frag = false;
	}
	if (1 <= hdr.type && hdr.type <= 23) {
		--src->pos;
		err = mbuf_write_mem(st->mb, sc, 3);
		err |= mbuf_write_mem(st->mb, mbuf_buf(src), mbuf_get_left(src));
	}
	else if (hdr.type == H264_NALU_FU_A) {
		struct h264_fu fu;
		err = h264_fu_hdr_decode(&fu, src);
		if (err)
			return err;
		hdr.type = fu.type;
		if (fu.s) {
			if (st->frag)
				frag_rewind(st);
			st->frag_start = st->mb->pos;
			st->frag = true;
			mbuf_write_mem(st->mb, sc, 3);
			err = h264_nal_header_encode(st->mb, &hdr);
		}
		else if (!st->frag || rtp_seq_diff(st->frag_seq, pkt->hdr->seq) != 1) {
			if (st->frag)
				frag_rewind(st);
			st->frag = false;
			return 0;
		}
		err |= mbuf_write_mem(st->mb, mbuf_buf(src), mbuf_get_left(src));
		if (fu.e)
			st->frag = false;
		st->frag_seq = pkt->hdr->seq;
	}
	else if (hdr.type == H264_NALU_STAP_A) {
		err = h264_stap_decode_annexb(st->mb, src);
	}
	else {
		return EBADMSG;
	}
	if (err)
		goto out;
 fertig:
	if (!pkt->hdr->m) {
		if (st->mb->end <= DECODE_MAXSZ)
			return 0;
		err = ENOMEM;
		goto out;
	}
	err = st->frag || !st->mb->end ? EPROTO : dec_frame(st, frame, &pkt->intra);
 out:
	mbuf_rewind(st->mb);
	st->frag = false;
	return err;
}


/* ---------------------------------------------------------------- SDP und Anmeldung */

static uint32_t packetization_mode(const char *fmtp)
{
	struct pl pl, mode;
	if (!fmtp)
		return 0;
	pl_set_str(&pl, fmtp);
	return fmt_param_get(&pl, "packetization-mode", &mode) ? pl_u32(&mode) : 0;
}

/* Cisco 8845/8865 bieten H.264 nur mit packetization-mode=0 an. Lehnt die App das ab, bleibt von „H264, H265“ nur H.265
 * übrig, das Telefon schickt aber H.264: kein Bild (25.12.). Die Antwort muss dieselbe Variante nennen (RFC 6184), sonst
 * verwirft Asterisk sie. Constrained Baseline, Level 3.1 (720p30) verstehen auch die Cisco-Telefone. */
static int h264_fmtp_enc(struct mbuf *mb, const struct sdp_format *fmt, bool offer, void *arg)
{
	(void)arg;
	if (!mb || !fmt)
		return 0;
	const uint32_t mode = (fmt->rparams || !offer) ? packetization_mode(fmt->rparams) : 1;
	return mbuf_printf(mb, "a=fmtp:%s packetization-mode=%u;profile-level-id=42e01f\r\n", fmt->id, mode);
}

static bool h264_fmtp_cmp(const char *lfmtp, const char *rfmtp, void *arg)
{
	(void)lfmtp; (void)arg;
	return packetization_mode(rfmtp) <= 1;   /* 2 (interleaved) kann die App nicht */
}

static struct vidcodec vc_h264 = {
	.name = "H264", .variant = "packetization-mode=1",
	.encupdh = enc_update, .ench = enc_encode, .decupdh = dec_update, .dech = dec_decode,
	.fmtp_ench = h264_fmtp_enc, .fmtp_cmph = h264_fmtp_cmp,
};
static struct vidcodec vc_h265 = {
	.name = "H265",
	.encupdh = enc_update, .ench = enc_encode, .decupdh = dec_update, .dech = dec_decode,
};
static struct vidsrc *camsrc;
static struct vidisp *disp;

int telrisevideo_init(void)
{
	int err;
	/* H264 zuerst; auf H265 schaltet telrisesip.c um, wenn die Gegenstelle es versteht (telrisecodec.h) */
	vidcodec_register(baresip_vidcodecl(), &vc_h264);
	vidcodec_register(baresip_vidcodecl(), &vc_h265);
	err = vidsrc_register(&camsrc, baresip_vidsrcl(), "telrisecam", cam_alloc, NULL);
	err |= vidisp_register(&disp, baresip_vidispl(), "telrisedisp", disp_alloc, NULL, disp_disp, NULL);
	return err;
}

void telrisevideo_close(void)
{
	camsrc = mem_deref(camsrc);
	disp = mem_deref(disp);
	vidcodec_unregister(&vc_h264);
	vidcodec_unregister(&vc_h265);
}

/* gibt es unter Android nicht: Auswahl der Kamera und Anzeige laufen über die Funktionen oben */
void telrisesip_set_video_handler(telrisesip_video_h *h, void *arg) { (void)h; (void)arg; }

int telrisesip_video_devices(char *buf, size_t size)
{
	if (!buf || !size)
		return EINVAL;
	str_ncpy(buf, "front\tFrontkamera\nback\tRückkamera\n", size);
	return 0;
}

void telrisesip_screen_filter(void *filter) { (void)filter; }
int telrisesip_screen_update(void *filter) { (void)filter; return ENOTSUP; }
void telrisesip_screen_marks(const float *data, size_t n) { (void)data; (void)n; }
