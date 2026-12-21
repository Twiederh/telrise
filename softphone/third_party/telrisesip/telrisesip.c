/*
 * telrisesip.c – baresip für Telrise Softphone (siehe telrisesip.h).
 *
 * Ein Thread führt libre/baresip (re_main). Befehle aus anderen Threads laufen über eine mqueue im
 * baresip-Thread (run()); der Aufrufer wartet auf das Ergebnis. Mit re_thread_enter() hielte der Aufrufer
 * die Ereignisschleife fest – das Starten des Tons beim Annehmen wartet aber auf genau diese Schleife.
 *
 * Reines C11 (keine Blocks), Threads über libre (thrd/mtx/cnd): gleicher Code für macOS, iOS und Windows.
 */
#if defined(__APPLE__)
#include <TargetConditionals.h>
#endif
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <stdio.h>
#include <errno.h>
#include <re.h>
#include <rem.h>
#include <baresip.h>
#include "telrisesip.h"
#include "telrisecodec.h"

#if defined(_WIN32)
#define strncasecmp _strnicmp
#define strdup _strdup
#else
#include <strings.h>
#endif

#ifndef TARGET_OS_IPHONE
#define TARGET_OS_IPHONE 0
#endif

/* telrisevideo.m (Apple) bzw. telrisevideo_stub.c (Windows) */
int  telrisevideo_init(void);
void telrisevideo_close(void);

static struct {
	thrd_t thread;
	mtx_t lock;     /* nur für Start/Stopp */
	cnd_t cond;
	bool ready;
	bool running;
	int start_err;
	char *software, *config, *modules;
	telrisesip_event_h *eh;
	void *arg;
	struct ua *ua;
	struct ua *ua2;             /* Zweitserver (Redundanz), dieselbe Nummer */
	bool zweit;                  /* waehlen ueber ua2 */
	struct mqueue *mq;
} g;

/* H.265 zur Gegenstelle (telrisecodec.h): zuletzt gesehen je Video, Prüfung einmal je Sekunde im baresip-Thread */
enum { PEERS = 8, PEER_MS = 12000 };
static struct { const struct video *vid; uint64_t bis; } g_peer[PEERS];
static const struct video *g_biete[PEERS];
static mtx_t g_peer_mx;
static struct tmr g_codec_tmr;

static once_flag g_once = ONCE_FLAG_INIT;

static void g_init(void)
{
	(void)mtx_init(&g.lock, mtx_plain);
	(void)mtx_init(&g_peer_mx, mtx_plain);
	(void)cnd_init(&g.cond);
}


void telrisesip_peer_h265(const struct video *vid, bool kann)
{
	const uint64_t jetzt = tmr_jiffies();
	int frei = -1;

	if (!vid)
		return;
	mtx_lock(&g_peer_mx);
	for (int i = 0; i < PEERS; i++) {
		if (g_peer[i].vid == vid) {
			frei = i;
			break;
		}
		if (frei < 0 && g_peer[i].bis < jetzt)
			frei = i;
	}
	if (frei >= 0) {
		g_peer[frei].vid = vid;
		g_peer[frei].bis = kann ? jetzt + PEER_MS : 0;
	}
	mtx_unlock(&g_peer_mx);
}

static bool peer_kann_h265(const struct video *vid)
{
	const uint64_t jetzt = tmr_jiffies();
	bool ja = false;

	mtx_lock(&g_peer_mx);
	for (int i = 0; i < PEERS; i++)
		ja = ja || (g_peer[i].vid == vid && g_peer[i].bis > jetzt);
	mtx_unlock(&g_peer_mx);
	return ja;
}

/* Darf der Kodierer von vid „ich kann H.265“ mitschicken? Nur wenn H.265 auf der eigenen Strecke ausgehandelt ist. */
bool telrisesip_biete_h265(const struct video *vid)
{
	bool ja = false;

	mtx_lock(&g_peer_mx);
	for (int i = 0; i < PEERS; i++)
		ja = ja || (vid && g_biete[i] == vid);
	mtx_unlock(&g_peer_mx);
	return ja;
}

static void codec_pruefen(struct call *call, void *arg)
{
	struct video *v = call_video(call);
	const struct vidcodec *vc;
	const struct sdp_format *f, *f265;
	struct sdp_media *m;
	unsigned *n = arg;

	if (!v || !call_has_video(call) || !(vc = video_codec(v, true)))
		return;
	m = stream_sdpmedia(video_strm(v));
	f265 = sdp_media_rformat(m, "H265");
	if (f265 && f265->data && *n < PEERS) {
		const bool neu = !telrisesip_biete_h265(v);
		mtx_lock(&g_peer_mx);
		g_biete[(*n)++] = v;
		mtx_unlock(&g_peer_mx);
		if (neu)                 /* der SEI-Block steht nur in Schlüsselbildern: gleich eins schicken */
			video_req_keyframe(v);
	}
	const bool ja = f265 && f265->data && peer_kann_h265(v);
	const char *soll = ja ? "H265" : "H264";
	if (0 == str_casecmp(vc->name, soll))
		return;
	f = ja ? f265 : sdp_media_rformat(m, "H264");
	if (f && f->data && 0 == video_encoder_set(v, f->data, f->pt, f->params))
		info("telrisesip: Video jetzt mit %s\n", soll);
}

static void codec_timer(void *arg)
{
	unsigned n = 0;
	(void)arg;

	uag_filter_calls(codec_pruefen, NULL, &n);
	mtx_lock(&g_peer_mx);
	while (n < PEERS)
		g_biete[n++] = NULL;
	mtx_unlock(&g_peer_mx);
	if (uag_call_count())
		tmr_start(&g_codec_tmr, 1000, codec_timer, NULL);
}


static struct list subl;

static void emit(int ev, const char *call_id, const char *peer, const char *text)
{
	if (g.eh)
		g.eh(ev, call_id, peer, text, g.arg);
}


static void log_handler(uint32_t level, const char *msg)
{
	(void)level;
	emit(TELRISESIP_LOG, NULL, NULL, msg);
}


static struct log lg = { .h = log_handler };



/* SIP INFO im Gespräch: Webex/Cisco fordern per „application/media_control+xml“ (picture_fast_update) ein neues
 * Videobild an, mehrmals pro Sekunde, solange es fehlt. Ohne Handler antwortete baresip 488, und nach
 * Paketverlust blieb das Bild der Gegenseite gestört bis zum nächsten regulären Keyframe. */
static bool sip_info_handler(struct call *call, const char *ctype, const uint8_t *body, size_t len,
			     const struct sip_msg *msg, void *arg)
{
	struct pl b = PL_INIT;
	(void)msg; (void)arg;

	if (!ctype || 0 != strncasecmp(ctype, "application/media_control+xml", 29))
		return false;
	b.p = (const char *)body;
	b.l = len;
	if (0 == re_regex(b.p, b.l, "picture_fast_update")) {
		struct video *v = call_video(call);
		if (v)
			video_req_keyframe(v);
	}
	return true;   /* 200 OK */
}
static bool von_ua2(const struct bevent *event)
{
	return g.ua2 && bevent_get_ua(event) == g.ua2;
}

static void event_handler(enum bevent_ev ev, struct bevent *event, void *arg)
{
	struct call *call = bevent_get_call(event);
	const char *txt = bevent_get_text(event);
	const char *cid = call ? call_id(call) : NULL;
	const char *peer = call ? call_peeruri(call) : NULL;
	(void)arg;

	switch (ev) {
	case BEVENT_SIPSESS_CONN: {
		/* Eingehender Anruf: annehmen (klingeln), die App entscheidet dann über Annehmen/Ablehnen */
		const struct sip_msg *msg = bevent_get_msg(event);
		struct ua *ua = uag_find_msg(msg);
		char cidb[256];
		int err;

		/* Zweiter Zweig desselben Anrufs (z.B. Kamailio nach zwei Anmeldungen kurz nacheinander): als
		 * "Merged Request" ablehnen (RFC 3261 8.2.2.2). Sonst gäbe es zwei Gespräche mit derselben Call-ID,
		 * und das CANCEL des einen beendete in der App das angenommene. */
		pl_strcpy(&msg->callid, cidb, sizeof(cidb));
		if (uag_call_find(cidb)) {
			info("telrisesip: zweites INVITE zu %s – 482\n", cidb);
			(void)sip_treply(NULL, uag_sip(), msg, 482, "Loop Detected");
			bevent_stop(event);
			break;
		}
		err = ua ? ua_accept(ua, msg) : ENOENT;
		if (err) {
			warning("telrisesip: eingehender Anruf nicht angenommen: %m\n", err);
			if (!ua)
				(void)sip_treply(NULL, uag_sip(), msg, 404, "Not Found");
		}
		bevent_stop(event);
		break;
	}
	case BEVENT_REGISTER_OK:
		emit(von_ua2(event) ? TELRISESIP_REGISTER2_OK : TELRISESIP_REGISTER_OK, NULL, NULL, txt);
		break;
	case BEVENT_REGISTER_FAIL:
		emit(von_ua2(event) ? TELRISESIP_REGISTER2_FAIL : TELRISESIP_REGISTER_FAIL, NULL, NULL, txt);
		break;
	case BEVENT_UNREGISTERING:
		if (!von_ua2(event))
			emit(TELRISESIP_UNREGISTERED, NULL, NULL, txt);
		break;
	case BEVENT_CALL_INCOMING:
		call_set_sip_info_handler(call, sip_info_handler, NULL);
		emit(TELRISESIP_CALL_INCOMING, cid, peer, call ? call_peername(call) : NULL);
		break;
	case BEVENT_CALL_OUTGOING:
		call_set_sip_info_handler(call, sip_info_handler, NULL);
		emit(TELRISESIP_CALL_OUTGOING, cid, peer, txt);
		break;
	case BEVENT_CALL_RINGING:     emit(TELRISESIP_CALL_RINGING, cid, peer, txt); break;
	case BEVENT_CALL_PROGRESS:    emit(TELRISESIP_CALL_PROGRESS, cid, peer, txt); break;
	case BEVENT_CALL_ESTABLISHED:
		tmr_start(&g_codec_tmr, 300, codec_timer, NULL);
		emit(TELRISESIP_CALL_ESTABLISHED, cid, peer, txt); break;
	case BEVENT_CALL_CLOSED:      emit(TELRISESIP_CALL_CLOSED, cid, peer, txt); break;
	case BEVENT_CALL_HOLD:        emit(TELRISESIP_CALL_HOLD, cid, peer, txt); break;
	case BEVENT_CALL_RESUME:      emit(TELRISESIP_CALL_RESUME, cid, peer, txt); break;
	case BEVENT_CALL_MENC:        emit(TELRISESIP_CALL_MENC, cid, peer, txt); break;
	case BEVENT_CALL_DTMF_START:  emit(TELRISESIP_CALL_DTMF, cid, peer, txt); break;
	default: {
		char buf[160];
		re_snprintf(buf, sizeof(buf), "telrisesip: Ereignis %s %s\n", bevent_str(ev), txt ? txt : "");
		emit(TELRISESIP_LOG, cid, peer, buf);
		break;
	}
	}
}


/* Befehle an den baresip-Thread (weckt die Ereignisschleife auf) */
enum { MQ_STOP = 1, MQ_CALL };

typedef int (cmd_fn)(void *a);

struct telrisesip_cmd {
	cmd_fn *fn;
	void *a;
	int err;
	bool done;
	mtx_t m;
	cnd_t c;
};

static void mqueue_handler(int id, void *data, void *arg)
{
	(void)arg;
	if (id == MQ_STOP) {
		re_cancel();
	}
	else if (id == MQ_CALL) {
		struct telrisesip_cmd *c = data;
		int err = c->fn(c->a);
		mtx_lock(&c->m);
		c->err = err;
		c->done = true;
		cnd_signal(&c->c);
		mtx_unlock(&c->m);
	}
}


/* --- Lokale Aufnahme: Audiofilter mischt Mikrofon (tx) und Gegenstelle (rx) in eine WAV-Datei (mono, 16 bit) --- */

#define REC_RING 48000   /* Puffer für die Gegenstelle: 1 s bei 48 kHz */

struct rec_ctx {
	struct le le;
	const struct audio *au;
	mtx_t *mtx;
	FILE *f;
	uint32_t srate;
	size_t bytes;
	int16_t ring[REC_RING];
	size_t rpos, rlen;
};

struct rec_enc { struct aufilt_enc_st af; struct rec_ctx *ctx; };
struct rec_dec { struct aufilt_dec_st af; struct rec_ctx *ctx; };

static struct list recl;
static mtx_t *recl_mtx;

static void wav_header(FILE *f, uint32_t srate, uint32_t bytes)
{
	uint8_t h[44];
	uint32_t v;
	memcpy(h, "RIFF", 4); v = 36 + bytes; memcpy(h + 4, &v, 4);
	memcpy(h + 8, "WAVEfmt ", 8); v = 16; memcpy(h + 16, &v, 4);
	h[20] = 1; h[21] = 0; h[22] = 1; h[23] = 0;           /* PCM, mono */
	memcpy(h + 24, &srate, 4); v = srate * 2; memcpy(h + 28, &v, 4);
	h[32] = 2; h[33] = 0; h[34] = 16; h[35] = 0;
	memcpy(h + 36, "data", 4); memcpy(h + 40, &bytes, 4);
	fseek(f, 0, SEEK_SET);
	fwrite(h, 1, sizeof(h), f);
	fseek(f, 0, SEEK_END);
}

/* mit ctx->mtx */
static void rec_close(struct rec_ctx *ctx)
{
	if (!ctx->f)
		return;
	wav_header(ctx->f, ctx->srate, (uint32_t)ctx->bytes);
	fclose(ctx->f);
	ctx->f = NULL;
	info("telrisesip: Aufnahme beendet (%zu Byte)\n", ctx->bytes);
}

static void rec_ctx_destructor(void *arg)
{
	struct rec_ctx *ctx = arg;
	mtx_lock(recl_mtx);
	list_unlink(&ctx->le);
	mtx_unlock(recl_mtx);
	mtx_lock(ctx->mtx);
	rec_close(ctx);
	mtx_unlock(ctx->mtx);
	mem_deref(ctx->mtx);
}

static int rec_ctx_get(struct rec_ctx **ctxp, void **ctx, const struct audio *au)
{
	struct rec_ctx *c = *ctx;
	struct le *le;
	/* Encoder und Decoder werden evtl. getrennt eingerichtet (eigenes ctx): vorhandenen Zustand suchen */
	if (!c) {
		mtx_lock(recl_mtx);
		for (le = list_head(&recl); le; le = le->next) {
			struct rec_ctx *x = le->data;
			if (x->au == au) {
				c = x;
				break;
			}
		}
		mtx_unlock(recl_mtx);
		if (c)
			*ctx = c;
	}
	if (!c) {
		c = mem_zalloc(sizeof(*c), rec_ctx_destructor);
		if (!c)
			return ENOMEM;
		if (mutex_alloc(&c->mtx)) {
			mem_deref(c);
			return ENOMEM;
		}
		c->au = au;
		mtx_lock(recl_mtx);
		list_append(&recl, &c->le, c);
		mtx_unlock(recl_mtx);
		*ctx = c;
		*ctxp = c;          /* erste Referenz */
	}
	else {
		*ctxp = mem_ref(c);
	}
	return 0;
}

static void rec_enc_destructor(void *arg) { mem_deref(((struct rec_enc *)arg)->ctx); }
static void rec_dec_destructor(void *arg) { mem_deref(((struct rec_dec *)arg)->ctx); }

static int rec_encupd(struct aufilt_enc_st **stp, void **ctx, const struct aufilt *af,
		      struct aufilt_prm *prm, const struct audio *au)
{
	struct rec_enc *st;
	int err;
	(void)af;
	if (!stp || !ctx || !prm)
		return EINVAL;
	if (*stp)
		return 0;
	st = mem_zalloc(sizeof(*st), rec_enc_destructor);
	if (!st)
		return ENOMEM;
	err = rec_ctx_get(&st->ctx, ctx, au);
	if (err) {
		mem_deref(st);
		return err;
	}
	mtx_lock(st->ctx->mtx);
	st->ctx->srate = prm->srate;
	mtx_unlock(st->ctx->mtx);
	*stp = (struct aufilt_enc_st *)st;
	return 0;
}

static int rec_decupd(struct aufilt_dec_st **stp, void **ctx, const struct aufilt *af,
		      struct aufilt_prm *prm, const struct audio *au)
{
	struct rec_dec *st;
	int err;
	(void)af; (void)prm;
	if (!stp || !ctx)
		return EINVAL;
	if (*stp)
		return 0;
	st = mem_zalloc(sizeof(*st), rec_dec_destructor);
	if (!st)
		return ENOMEM;
	err = rec_ctx_get(&st->ctx, ctx, au);
	if (err) {
		mem_deref(st);
		return err;
	}
	*stp = (struct aufilt_dec_st *)st;
	return 0;
}

/* Gegenstelle: in den Ring */
static int rec_decode(struct aufilt_dec_st *st, struct auframe *af)
{
	struct rec_ctx *c = ((struct rec_dec *)st)->ctx;
	const int16_t *s = af->sampv;
	size_t i;
	if (af->fmt != AUFMT_S16LE || af->ch != 1)
		return 0;
	mtx_lock(c->mtx);
	if (c->f && af->srate == c->srate) {
		for (i = 0; i < af->sampc; i++) {
			c->ring[(c->rpos + c->rlen) % REC_RING] = s[i];
			if (c->rlen < REC_RING)
				c->rlen++;
			else
				c->rpos = (c->rpos + 1) % REC_RING;
		}
	}
	mtx_unlock(c->mtx);
	return 0;
}

/* Mikrofon: mit der Gegenstelle mischen und schreiben (Takt der Aufnahme) */
static int rec_encode(struct aufilt_enc_st *st, struct auframe *af)
{
	struct rec_ctx *c = ((struct rec_enc *)st)->ctx;
	const int16_t *s = af->sampv;
	int16_t buf[960];
	size_t i, done = 0;
	if (af->fmt != AUFMT_S16LE || af->ch != 1)
		return 0;
	mtx_lock(c->mtx);
	while (c->f && done < af->sampc) {
		size_t n = af->sampc - done;
		if (n > RE_ARRAY_SIZE(buf))
			n = RE_ARRAY_SIZE(buf);
		for (i = 0; i < n; i++) {
			int32_t v = s[done + i];
			if (c->rlen) {
				v += c->ring[c->rpos];
				c->rpos = (c->rpos + 1) % REC_RING;
				c->rlen--;
			}
			buf[i] = (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
		}
		c->bytes += fwrite(buf, 2, n, c->f) * 2;
		done += n;
	}
	mtx_unlock(c->mtx);
	return 0;
}

static struct aufilt rec_filt = {
	.name = "telriserec",
	.enabled = true,
	.encupdh = rec_encupd, .ench = rec_encode,
	.decupdh = rec_decupd, .dech = rec_decode,
};


static int load_modules(const char *list)
{
	char name[64];
	const char *p = list;
	int err = 0;

	while (p && *p) {
		const char *e = strchr(p, ',');
		size_t n = e ? (size_t)(e - p) : strlen(p);
		if (n && n < sizeof(name)) {
			int e2;
			memcpy(name, p, n);
			name[n] = '\0';
			e2 = module_load(".", name);
			if (e2) {
				warning("telrisesip: Modul %s: %m\n", name, e2);
				err = e2;
			}
		}
		p = e ? e + 1 : NULL;
	}
	return err;
}


static int thread_main(void *unused)
{
	int err;
	(void)unused;

	err = libre_init();
	if (err)
		goto out;

	log_register_handler(&lg);
	log_enable_stdout(false);

	err = conf_configure_buf((const uint8_t *)g.config, str_len(g.config));
	if (err)
		goto out;
	err = baresip_init(conf_config());
	if (err)
		goto out;
	err = ua_init(g.software, true, true, true);   /* TLS zum SIP-Gateway (OpenSSL) */
	if (err)
		goto out;
	err = load_modules(g.modules);
	if (err)
		goto out;
	err = bevent_register(event_handler, NULL);
	if (err)
		goto out;
	if (!err)
		err = mutex_alloc(&recl_mtx);
	if (!err)
		aufilt_register(baresip_aufiltl(), &rec_filt);
	if (!err)
		err = telrisevideo_init();
	err = mqueue_alloc(&g.mq, mqueue_handler, NULL);

 out:
	mtx_lock(&g.lock);
	g.start_err = err;
	g.ready = true;
	g.running = !err;
	cnd_broadcast(&g.cond);
	mtx_unlock(&g.lock);

	if (!err)
		re_main(NULL);

	/* Aufräumen im selben Thread */
	tmr_cancel(&g_codec_tmr);
	list_flush(&subl);
	aufilt_unregister(&rec_filt);
	telrisevideo_close();
	recl_mtx = mem_deref(recl_mtx);
	bevent_unregister(event_handler);
	g.mq = mem_deref(g.mq);
	g.ua2 = mem_deref(g.ua2);
	g.ua = mem_deref(g.ua);
	ua_stop_all(true);
	ua_close();
	baresip_close();
	mod_close();
	log_unregister_handler(&lg);
	libre_close();

	mtx_lock(&g.lock);
	g.running = false;
	mtx_unlock(&g.lock);
	return 0;
}


int telrisesip_start(const char *software, const char *config, const char *modules,
		 telrisesip_event_h *eh, void *arg)
{
	int err;

	call_once(&g_once, g_init);
	mtx_lock(&g.lock);
	if (g.running) {
		mtx_unlock(&g.lock);
		return EALREADY;
	}
	free(g.software); free(g.config); free(g.modules);
	g.software = strdup(software ? software : "Telrise Softphone");
	g.config = strdup(config ? config : "");
	g.modules = strdup(modules ? modules : "");
	g.eh = eh;
	g.arg = arg;
	g.ready = false;
	g.start_err = 0;
	mtx_unlock(&g.lock);

	if (thrd_create(&g.thread, thread_main, NULL) != thrd_success)
		return ENOMEM;

	mtx_lock(&g.lock);
	while (!g.ready)
		cnd_wait(&g.cond, &g.lock);
	err = g.start_err;
	mtx_unlock(&g.lock);

	if (err)
		thrd_join(g.thread, NULL);
	return err;
}


void telrisesip_stop(void)
{
	if (!telrisesip_running())
		return;
	mqueue_push(g.mq, MQ_STOP, NULL);
	thrd_join(g.thread, NULL);
}


bool telrisesip_running(void)
{
	bool r;
	call_once(&g_once, g_init);
	mtx_lock(&g.lock);
	r = g.running;
	mtx_unlock(&g.lock);
	return r;
}


/* fn(a) im baresip-Thread ausführen und auf das Ergebnis warten */
static int run(cmd_fn *fn, void *a)
{
	struct telrisesip_cmd c;
	int err;

	if (!telrisesip_running())
		return ESRCH;
	if (thrd_equal(thrd_current(), g.thread))
		return fn(a);

	memset(&c, 0, sizeof(c));
	c.fn = fn;
	c.a = a;
	mtx_init(&c.m, mtx_plain);
	cnd_init(&c.c);
	err = mqueue_push(g.mq, MQ_CALL, &c);
	if (!err) {
		mtx_lock(&c.m);
		while (!c.done)
			cnd_wait(&c.c, &c.m);
		err = c.err;
		mtx_unlock(&c.m);
	}
	cnd_destroy(&c.c);
	mtx_destroy(&c.m);
	return err;
}


static struct call *find_call(const char *call_id)
{
	return call_id ? uag_call_find(call_id) : NULL;
}


/* --- Konto --- */

struct account_args { const char *aor, *uri_params, *hdr_params, *reg_hdr; };

static int do_set_account(void *p)
{
	const struct account_args *a = p;
	int err;
	g.ua2 = mem_deref(g.ua2);
	g.ua = mem_deref(g.ua);
	err = sip_contact_set_params(a->uri_params, a->hdr_params);
	if (!err)
		err = ua_alloc(&g.ua, a->aor);
	if (!err && a->reg_hdr && *a->reg_hdr) {
		/* "Name: Wert" */
		const char *c = strchr(a->reg_hdr, ':');
		char name[64];
		if (c && (size_t)(c - a->reg_hdr) < sizeof(name)) {
			memcpy(name, a->reg_hdr, c - a->reg_hdr);
			name[c - a->reg_hdr] = '\0';
			c++;
			while (*c == ' ')
				c++;
			err = ua_set_reg_hdr(g.ua, name, c);
		}
	}
	if (!err && account_regint(ua_account(g.ua)) > 0)
		err = ua_register(g.ua);
	return err;
}

int telrisesip_set_account(const char *aor, const char *uri_params, const char *hdr_params,
		       const char *reg_hdr)
{
	struct account_args a = { aor, uri_params, hdr_params, reg_hdr };
	return run(do_set_account, &a);
}


static int do_set_account2(void *p)
{
	const char *aor = p;
	int err;
	g.ua2 = mem_deref(g.ua2);
	if (!aor || !*aor)
		return 0;
	err = ua_alloc(&g.ua2, aor);
	if (!err && account_regint(ua_account(g.ua2)) > 0)
		err = ua_register(g.ua2);
	return err;
}

int telrisesip_set_account2(const char *aor)
{
	return run(do_set_account2, (void *)aor);
}


static int do_use_second(void *p)
{
	g.zweit = *(const bool *)p;
	return 0;
}

int telrisesip_use_second(bool on)
{
	return run(do_use_second, &on);
}


static int do_register(void *p)
{
	(void)p;
	return g.ua ? ua_register(g.ua) : ENOENT;
}

int telrisesip_register(void)
{
	return run(do_register, NULL);
}


static int do_unregister(void *p)
{
	(void)p;
	if (g.ua)
		ua_unregister(g.ua);
	if (g.ua2)
		ua_unregister(g.ua2);
	return 0;
}

int telrisesip_unregister(void)
{
	return run(do_unregister, NULL);
}


static int do_remove_account(void *p)
{
	(void)p;
	if (g.ua2) {
		ua_unregister(g.ua2);
		g.ua2 = mem_deref(g.ua2);
	}
	if (g.ua) {
		ua_unregister(g.ua);
		g.ua = mem_deref(g.ua);
	}
	return 0;
}

void telrisesip_remove_account(void)
{
	(void)run(do_remove_account, NULL);
}


static bool readd_laddr(const char *ifname, const struct sa *sa, void *arg)
{
	struct network *net = arg;

	if (net_ifaddr_filter(net, ifname, sa))
		(void)net_add_address_ifname(net, sa, ifname);
	return false;
}

static int do_network_changed(void *p)
{
	struct network *net = baresip_network();
	(void)p;
	/* Lokale Adressen neu einlesen: baresip kennt sonst nur die vom Start. Nach Ruhezustand/Netzwechsel
	   sind z. B. temporaere IPv6-Adressen weg, das Binden scheitert (Windows 10049), und ohne Transport
	   scheitert jede Anmeldung mit „address not available“. */
	net_flush_addresses(net);
	(void)net_if_apply(readd_laddr, net);
	net_dns_refresh(net);
	return uag_reset_transp(true, true);
}

int telrisesip_network_changed(void)
{
	return run(do_network_changed, NULL);
}


static int do_reset_transports(void *p)
{
	struct network *net = baresip_network();
	(void)p;
	net_flush_addresses(net);
	(void)net_if_apply(readd_laddr, net);
	net_dns_refresh(net);
	return uag_reset_transp(false, false);
}

int telrisesip_reset_transports(void)
{
	return run(do_reset_transports, NULL);
}


static int do_set_host_addr(void *p)
{
	const char **a = p;
	return sip_set_host_addr(a[0], a[1]);
}

int telrisesip_set_host_addr(const char *host, const char *addr)
{
	const char *a[2] = {host, addr};
	return run(do_set_host_addr, a);
}


/* --- Gespräche --- */

/* Replaces-Wert für den URI-Header escapen */
static int print_escaped(struct re_printf *pf, const char *s)
{
	int err = 0;
	for (; s && *s && !err; s++) {
		if (*s == ';' || *s == '=' || *s == '@' || *s == ' ' || *s == '?' || *s == '&')
			err = re_hprintf(pf, "%%%02X", (unsigned char)*s);
		else
			err = re_hprintf(pf, "%c", *s);
	}
	return err;
}


struct dial_args {
	const char *uri, *from_uri, *replaces;
	bool video;
	char *cid_out;
	size_t cid_size;
	bool video_idle;   /* Video mit a=inactive anbieten */
};

static bool conn_lost(int err)
{
	return err == EPIPE || err == ENOTCONN || err == ECONNRESET || err == ECONNABORTED || err == EBADF;
}

static int do_dial(void *p)
{
	const struct dial_args *a = p;
	struct call *call = NULL;
	char *target = NULL;
	struct ua *ua = g.zweit && g.ua2 ? g.ua2 : g.ua;
	int err;

	if (!ua)
		return ENOENT;
	if (a->replaces && *a->replaces)
		err = re_sdprintf(&target, "<%s?Replaces=%H>", a->uri, print_escaped, a->replaces);
	else
		err = re_sdprintf(&target, "%s", a->uri);
	if (!err && a->video_idle)
		err = ua_connect_dir(ua, &call, a->from_uri, target, VIDMODE_ON, SDP_SENDRECV, SDP_INACTIVE);
	else if (!err)
		err = ua_connect(ua, &call, a->from_uri, target, a->video ? VIDMODE_ON : VIDMODE_OFF);
	if (conn_lost(err)) {
		/* Nach dem Ruhezustand ist die Verbindung der Anmeldung tot, ohne dass baresip es merkt: erst das
		   Senden scheitert, der Anruf wäre sofort weg. Verbindungen neu aufbauen, einmal wiederholen. */
		info("telrisesip: Verbindung war tot (%m), Wahl ueber eine neue\n", err);
		call = NULL;
		err = do_network_changed(NULL);
		if (!err && a->video_idle)
			err = ua_connect_dir(ua, &call, a->from_uri, target, VIDMODE_ON, SDP_SENDRECV, SDP_INACTIVE);
		else if (!err)
			err = ua_connect(ua, &call, a->from_uri, target, a->video ? VIDMODE_ON : VIDMODE_OFF);
	}
	if (!err && call && a->cid_out && a->cid_size)
		str_ncpy(a->cid_out, call_id(call), a->cid_size);
	mem_deref(target);
	return err;
}

int telrisesip_dial(const char *uri, const char *from_uri, const char *replaces, bool video,
		char *cid_out, size_t cid_size)
{
	struct dial_args a = { uri, from_uri, replaces, video, cid_out, cid_size, false };
	if (!uri)
		return EINVAL;
	return run(do_dial, &a);
}

int telrisesip_dial_idle_video(const char *uri, const char *from_uri, char *cid_out, size_t cid_size)
{
	struct dial_args a = { uri, from_uri, NULL, true, cid_out, cid_size, true };
	if (!uri)
		return EINVAL;
	return run(do_dial, &a);
}


struct answer_args { const char *call_id; bool video; };

static int do_answer(void *p)
{
	const struct answer_args *a = p;
	struct call *call = find_call(a->call_id);
	bool video;
	if (!call)
		return ENOENT;
	/* mit Video nur, wenn die Gegenstelle es anbietet (sonst bliebe ein m=video im Angebot) */
	video = a->video && call_has_video(call);
	/* Will die Gegenstelle jetzt kein Bild von uns (ruhend angeboten), nur empfangen: Sonst schaltete sie mit einem
	   spaeteren re-INVITE unsere Kamera ein. Das darf nur telrisesip_set_video (Knopf im Gespraech). */
	if (video && !(sdp_media_dir(stream_sdpmedia(video_strm(call_video(call)))) & SDP_SENDONLY))
		call_set_media_direction(call, SDP_SENDRECV, SDP_RECVONLY);
	return ua_answer(call_get_ua(call), call, video ? VIDMODE_ON : VIDMODE_OFF);
}

int telrisesip_answer(const char *call_id)
{
	struct answer_args a = { call_id, true };
	return run(do_answer, &a);
}

int telrisesip_answer_video(const char *call_id, bool video)
{
	struct answer_args a = { call_id, video };
	return run(do_answer, &a);
}


struct hangup_args { const char *call_id; unsigned scode; };

static int do_hangup(void *p)
{
	const struct hangup_args *a = p;
	struct call *call = find_call(a->call_id);
	if (!call)
		return ENOENT;
	ua_hangup(call_get_ua(call), call, (uint16_t)a->scode, NULL);
	return 0;
}

int telrisesip_hangup(const char *call_id, unsigned scode)
{
	struct hangup_args a = { call_id, scode };
	return run(do_hangup, &a);
}


struct hold_args { const char *call_id; bool hold; const char *hdrs; };

static int do_hold(void *p)
{
	const struct hold_args *a = p;
	struct call *call = find_call(a->call_id);
	int err;
	if (!call)
		return ENOENT;
	err = call_set_reinvite_hdrs(call, a->hdrs);
	if (!err)
		err = call_hold(call, a->hold);
	(void)call_set_reinvite_hdrs(call, NULL);
	return err;
}

int telrisesip_hold(const char *call_id, bool hold, const char *hdrs)
{
	struct hold_args a = { call_id, hold, hdrs };
	return run(do_hold, &a);
}


struct mute_args { const char *call_id; bool mute; };

static int do_mute(void *p)
{
	const struct mute_args *a = p;
	struct call *call = find_call(a->call_id);
	if (!call)
		return ENOENT;
	audio_mute(call_audio(call), a->mute);
	return 0;
}

int telrisesip_mute(const char *call_id, bool mute)
{
	struct mute_args a = { call_id, mute };
	return run(do_mute, &a);
}


struct dtmf_args { const char *call_id; char key; };

static int do_send_dtmf(void *p)
{
	const struct dtmf_args *a = p;
	struct call *call = find_call(a->call_id);
	int err = call ? call_send_digit(call, a->key) : ENOENT;
	if (!err)
		err = call_send_digit(call, KEYCODE_REL);
	return err;
}

int telrisesip_send_dtmf(const char *call_id, char key)
{
	struct dtmf_args a = { call_id, key };
	return run(do_send_dtmf, &a);
}


struct buf_args { const char *call_id; char *buf; size_t size; };

static int do_call_info(void *p)
{
	const struct buf_args *a = p;
	struct call *call = find_call(a->call_id);
	const struct aucodec *ac;
	struct stream *s;
	const struct vidcodec *vc;
	if (!call)
		return ENOENT;
	ac = audio_codec(call_audio(call), true);
	s = audio_strm(call_audio(call));
	vc = call_video(call) ? video_codec(call_video(call), true) : NULL;
	re_snprintf(a->buf, a->size, "codec=%s/%u menc=%s vcodec=%s",
		    ac ? ac->name : "-", ac ? ac->srate : 0,
		    s && stream_is_secure(s) ? "srtp" : "none", vc ? vc->name : "-");
	return 0;
}

int telrisesip_call_info(const char *call_id, char *buf, size_t size)
{
	struct buf_args a = { call_id, buf, size };
	if (!buf || !size)
		return EINVAL;
	return run(do_call_info, &a);
}


static int do_call_tags(void *p)
{
	const struct buf_args *a = p;
	struct call *call = find_call(a->call_id);
	const char *l, *r;
	if (!call)
		return ENOENT;
	l = call_dialog_ltag(call);
	r = call_dialog_rtag(call);
	if (!l || !r)
		return ENOENT;
	re_snprintf(a->buf, a->size, "%s %s", l, r);
	return 0;
}

int telrisesip_call_tags(const char *call_id, char *buf, size_t size)
{
	struct buf_args a = { call_id, buf, size };
	if (!buf || !size)
		return EINVAL;
	return run(do_call_tags, &a);
}


static int do_call_count(void *p)
{
	int *n = p;
	struct le *le;
	for (le = list_head(uag_list()); le; le = le->next)
		*n += (int)list_count(ua_calls(le->data));
	return 0;
}

int telrisesip_call_count(void)
{
	int n = 0;
	(void)run(do_call_count, &n);
	return n;
}


/* Geheimes in der Nachricht unkenntlich machen, bevor sie ins Protokoll geht: SDES-Schluessel (a=crypto … inline:…)
   und die Digest-Antwort. Gleiche Laenge, nur die Kopie fuer das Protokoll. */
static void trace_redact(char *msg)
{
	static const char *const marks[] = { "inline:", "response=\"" };
	for (size_t i = 0; i < RE_ARRAY_SIZE(marks); i++) {
		char *p = msg;
		while ((p = strstr(p, marks[i]))) {
			for (p += strlen(marks[i]); *p && !strchr("\"|; \r\n", *p); p++)
				*p = '*';
		}
	}
}

static void trace_handler(bool tx, enum sip_transp tp, const struct sa *src, const struct sa *dst,
			  const uint8_t *pkt, size_t len, void *arg)
{
	char who[80];
	char *msg = NULL;
	(void)arg;

	re_snprintf(who, sizeof(who), "%s %s %J", tx ? "tx" : "rx", sip_transp_name(tp), tx ? dst : src);
	if (re_sdprintf(&msg, "%b", pkt, len))
		return;
	trace_redact(msg);
	emit(TELRISESIP_TRACE, NULL, who, msg);
	mem_deref(msg);
}


static int do_set_trace(void *p)
{
	sip_set_trace_handler(uag_sip(), *(bool *)p ? trace_handler : NULL);
	return 0;
}

int telrisesip_set_trace(bool on)
{
	return run(do_set_trace, &on);
}


/* --- Abos (SUBSCRIBE/NOTIFY) --- */

struct csub {
	struct le le;
	struct sipsub *sub;
	int id;
	char event[32];
	char idstr[16];
};

static int sub_next = 1;

static void csub_destructor(void *data)
{
	struct csub *cs = data;
	list_unlink(&cs->le);
	mem_deref(cs->sub);
}

static int sub_auth_handler(char **username, char **password, const char *realm, void *arg)
{
	(void)arg;
	return g.ua ? account_auth(ua_account(g.ua), username, password, realm) : ENOENT;
}

static void sub_notify_handler(struct sip *sip, const struct sip_msg *msg, void *arg)
{
	struct csub *cs = arg;
	char *body = NULL;

	(void)sip_treply(NULL, sip, msg, 200, "OK");
	if (mbuf_get_left(msg->mb))
		(void)re_sdprintf(&body, "%b", mbuf_buf(msg->mb), mbuf_get_left(msg->mb));
	emit(TELRISESIP_NOTIFY, cs->idstr, cs->event, body ? body : "");
	mem_deref(body);
}

static void sub_close_handler(int err, const struct sip_msg *msg,
			      const struct sipevent_substate *substate, void *arg)
{
	struct csub *cs = arg;
	char txt[96];
	(void)substate;

	if (msg)
		re_snprintf(txt, sizeof(txt), "%u %r", msg->scode, &msg->reason);
	else
		re_snprintf(txt, sizeof(txt), "%m", err);
	emit(TELRISESIP_SUB_CLOSED, cs->idstr, cs->event, txt);
	mem_deref(cs);
}

struct sub_args {
	const char *uri, *event, *from_uri;
	unsigned expires;
	const char *hdrs;
	int id;
};

static int do_subscribe(void *p)
{
	struct sub_args *a = p;
	struct csub *cs;
	const char *routev[1];
	int e;

	if (!g.ua)
		return ENOENT;
	cs = mem_zalloc(sizeof(*cs), csub_destructor);
	if (!cs)
		return ENOMEM;
	cs->id = sub_next++;
	re_snprintf(cs->idstr, sizeof(cs->idstr), "%d", cs->id);
	str_ncpy(cs->event, a->event, sizeof(cs->event));
	routev[0] = ua_outbound(g.ua);
	e = sipevent_subscribe(&cs->sub, uag_sipevent_sock(), a->uri, NULL,
			       a->from_uri ? a->from_uri : account_aor(ua_account(g.ua)),
			       a->event, NULL, a->expires, ua_cuser(g.ua),
			       routev, routev[0] ? 1 : 0,
			       sub_auth_handler, NULL, true, NULL,
			       sub_notify_handler, sub_close_handler, cs,
			       "%s", a->hdrs ? a->hdrs : "");
	if (e) {
		mem_deref(cs);
		return e;
	}
	list_append(&subl, &cs->le, cs);
	a->id = cs->id;
	return 0;
}

int telrisesip_subscribe(const char *uri, const char *event, const char *from_uri, unsigned expires,
		     const char *hdrs)
{
	struct sub_args a = { uri, event, from_uri, expires, hdrs, 0 };
	int err;
	if (!uri || !event)
		return -EINVAL;
	err = run(do_subscribe, &a);
	return err ? -err : a.id;
}

static int do_unsubscribe(void *p)
{
	int id = *(int *)p;
	struct le *le = list_head(&subl);
	while (le) {
		struct csub *cs = le->data;
		le = le->next;
		if (id == 0 || cs->id == id)
			mem_deref(cs);   /* beendet das Abo (SUBSCRIBE Expires: 0) */
	}
	return 0;
}

void telrisesip_unsubscribe(int id)
{
	(void)run(do_unsubscribe, &id);
}


/* --- Umleiten, Weitergeben --- */

struct uri_args { const char *call_id, *uri; };

static int do_redirect(void *p)
{
	const struct uri_args *a = p;
	struct call *call = find_call(a->call_id);
	if (!call)
		return ENOENT;
	/* ua_hangupf: meldet CALL_CLOSED und gibt das Gespräch frei (call_hangupf allein tut das nicht) */
	ua_hangupf(call_get_ua(call), call, 302, "Moved Temporarily", "Contact: <%s>\r\nContent-Length: 0\r\n\r\n", a->uri);
	return 0;
}

int telrisesip_redirect(const char *call_id, const char *uri)
{
	struct uri_args a = { call_id, uri };
	if (!uri)
		return EINVAL;
	return run(do_redirect, &a);
}

static int do_transfer(void *p)
{
	const struct uri_args *a = p;
	struct call *call = find_call(a->call_id);
	return call ? call_transfer(call, a->uri) : ENOENT;
}

int telrisesip_transfer(const char *call_id, const char *uri)
{
	struct uri_args a = { call_id, uri };
	if (!uri)
		return EINVAL;
	return run(do_transfer, &a);
}


/* --- Audiogeräte --- */

static void devlist_print(const struct list *l, char *buf, size_t size)
{
	struct le *le;
	size_t n = 0;
	buf[0] = '\0';
	for (le = list_head(l); le; le = le->next) {
		const struct mediadev *d = le->data;
		int w = re_snprintf(buf + n, size - n, "%s\n", d->name);
		if (w < 0)
			break;
		n += (size_t)w;
	}
}

struct dev_args { bool input; char *buf; size_t size; };

static int do_audio_devices(void *p)
{
	const struct dev_args *a = p;
	struct config_audio *ca = &conf_config()->audio;
	if (a->input) {
		const struct ausrc *s = ausrc_find(baresip_ausrcl(), ca->src_mod);
		if (!s)
			return ENOENT;
		devlist_print(&s->dev_list, a->buf, a->size);
	}
	else {
		const struct auplay *pl = auplay_find(baresip_auplayl(), ca->play_mod);
		if (!pl)
			return ENOENT;
		devlist_print(&pl->dev_list, a->buf, a->size);
	}
	return 0;
}

int telrisesip_audio_devices(bool input, char *buf, size_t size)
{
	struct dev_args a = { input, buf, size };
	if (!buf || !size)
		return EINVAL;
	return run(do_audio_devices, &a);
}

struct setdev_args { const char *input, *output; };

static int do_set_audio_devices(void *p)
{
	const struct setdev_args *a = p;
	struct config_audio *ca = &conf_config()->audio;
	struct le *le;
	if (a->input)
		str_ncpy(ca->src_dev, *a->input ? a->input : "default", sizeof(ca->src_dev));
	if (a->output) {
		str_ncpy(ca->play_dev, *a->output ? a->output : "default", sizeof(ca->play_dev));
		str_ncpy(ca->alert_dev, ca->play_dev, sizeof(ca->alert_dev));
	}
	/* laufende Gespräche umschalten */
	for (le = list_head(uag_list()); le; le = le->next) {
		struct le *lc;
		for (lc = list_head(ua_calls(le->data)); lc; lc = lc->next) {
			struct audio *au = call_audio(lc->data);
			if (a->input)
				(void)audio_set_source(au, ca->src_mod, ca->src_dev);
			if (a->output)
				(void)audio_set_player(au, ca->play_mod, ca->play_dev);
		}
	}
	return 0;
}

int telrisesip_set_audio_devices(const char *input, const char *output)
{
	struct setdev_args a = { input, output };
	return run(do_set_audio_devices, &a);
}


/* --- Geräte-ID, Audio-Sitzung --- */

static int do_set_instance(void *p)
{
	const char *uuid = p;
	struct config *cfg = conf_config();
	str_ncpy(cfg->sip.uuid, uuid ? uuid : "", sizeof(cfg->sip.uuid));
	return 0;
}

int telrisesip_set_instance(const char *uuid)
{
	return run(do_set_instance, (void *)uuid);
}

#if TARGET_OS_IPHONE
/* modules/audiounit/sess.c: stoppt (true) bzw. startet (false) alle Audio-Units */
void audiosess_interrupt(bool interrupted);
extern bool audiounit_fehler;

static int do_audio_session(void *p)
{
	bool active = *(bool *)p;
	struct le *le;
	audiosess_interrupt(!active);
	if (!active)
		return 0;
	/* Nur neu aufbauen, wenn vorher etwas gescheitert ist: Der Neustart wartete auf der Vision Pro, bis die
	 * Kamera lief (18 s), und hielt so lange den baresip-Thread samt ACK und Video auf (21.12.). */
	if (!audiounit_fehler)
		return 0;
	audiounit_fehler = false;
	/* Ton neu aufbauen: Startete er vor der Freigabe durch CallKit (Annehmen kommt vor didActivate),
	 * lehnte iOS die Audio-Units ab ('!pri'), und audio_update brach ab – ohne Player, Mikrofon
	 * und Empfang. */
	for (le = list_head(uag_list()); le; le = le->next) {
		struct le *lc;
		for (lc = list_head(ua_calls(le->data)); lc; lc = lc->next) {
			struct audio *au = call_audio(lc->data);
			if (au && stream_sdpmedia(audio_strm(au))) {
				int err = audio_update(au);
				info("telrisesip: Audio nach Aktivierung neu gestartet (%m)\n", err);
			}
		}
	}
	return 0;
}
#endif

int telrisesip_audio_session(bool active)
{
#if TARGET_OS_IPHONE
	return run(do_audio_session, &active);
#else
	(void)active;
	return 0;
#endif
}


/* --- Lokale Aufnahme an/aus --- */

struct rec_args { const char *call_id, *path; };

static int do_record(void *p)
{
	const struct rec_args *a = p;
	struct call *call = find_call(a->call_id);
	const struct audio *au;
	struct le *le;
	int err = ENOENT;
	if (!call)
		return ENOENT;
	au = call_audio(call);
	mtx_lock(recl_mtx);
	for (le = list_head(&recl); le; le = le->next) {
		struct rec_ctx *c = le->data;
		if (c->au != au)
			continue;
		mtx_lock(c->mtx);
		rec_close(c);
		err = 0;
		if (a->path && *a->path) {
			c->f = fopen(a->path, "w+b");
			if (!c->f) {
				err = errno;
			}
			else {
				c->bytes = 0;
				c->rlen = c->rpos = 0;
				wav_header(c->f, c->srate ? c->srate : 16000, 0);
				info("telrisesip: Aufnahme nach %s (%u Hz)\n", a->path, c->srate);
			}
		}
		mtx_unlock(c->mtx);
		break;
	}
	mtx_unlock(recl_mtx);
	return err;
}

int telrisesip_record(const char *call_id, const char *path)
{
	struct rec_args a = { call_id, path };
	return run(do_record, &a);
}


/* --- Video (Geräte und Anzeige in telrisevideo.m) --- */

static int do_call_video(void *p)
{
	struct call *call = find_call(p);
	return call && call_video(call) && call_has_video(call) ? 1 : 0;
}

bool telrisesip_call_video(const char *call_id)
{
	return 1 == run(do_call_video, (void *)call_id);
}

static int do_call_video_active(void *p)
{
	struct call *call = find_call(p);
	struct video *v = call ? call_video(call) : NULL;
	if (!v || !call_has_video(call))
		return 0;
	return sdp_media_dir(stream_sdpmedia(video_strm(v))) != SDP_INACTIVE ? 1 : 0;
}

bool telrisesip_call_video_active(const char *call_id)
{
	return 1 == run(do_call_video_active, (void *)call_id);
}

static int do_call_video_sending(void *p)
{
	struct call *call = find_call(p);
	struct video *v = call ? call_video(call) : NULL;
	if (!v || !call_has_video(call))
		return 0;
	return sdp_media_dir(stream_sdpmedia(video_strm(v))) & SDP_SENDONLY ? 1 : 0;
}

bool telrisesip_call_video_sending(const char *call_id)
{
	return 1 == run(do_call_video_sending, (void *)call_id);
}


static int do_set_video_device(void *p)
{
	const char *dev = p;
	struct config *cfg = conf_config();
	str_ncpy(cfg->video.src_mod, "telrisecam", sizeof(cfg->video.src_mod));
	str_ncpy(cfg->video.src_dev, dev ? dev : "", sizeof(cfg->video.src_dev));
	return 0;
}

int telrisesip_set_video_device(const char *dev)
{
	return run(do_set_video_device, (void *)dev);
}


struct onoff_args { const char *call_id; bool on; };

static int do_set_screen(void *p)
{
	const struct onoff_args *a = p;
	struct call *call = find_call(a->call_id);
	struct video *v;
	const struct config *cfg;
	int err;
	if (!call)
		return ENOENT;
	v = call_video(call);
	if (!v || !call_has_video(call))
		return ENOTSUP;
	cfg = conf_config();
	err = a->on ? video_set_source(v, "telrisescreen", "")
		: video_set_source(v, "telrisecam", cfg->video.src_dev);
	/* Video war evtl. aus: nur dann neu verhandeln. Sonst ging bei jedem Umschalten ein re-INVITE raus,
	 * das die CME (mit Webex) zeitweise nicht beantwortete – nach 5 s kam BYE. */
	if (!err && a->on && sdp_media_ldir(stream_sdpmedia(video_strm(v))) != SDP_SENDRECV)
		err = call_set_video_dir(call, SDP_SENDRECV);
	return err;
}

int telrisesip_set_screen(const char *call_id, bool on)
{
	struct onoff_args a = { call_id, on };
	return run(do_set_screen, &a);
}


static int do_set_video(void *p)
{
	const struct onoff_args *a = p;
	struct call *call = find_call(a->call_id);
	if (!call)
		return ENOENT;
	if (!call_video(call))
		return ENOTSUP;   /* Gespräch ohne Video-Stream (als Audio-Anruf aufgebaut) */
	return call_set_video_dir(call, a->on ? SDP_SENDRECV : SDP_INACTIVE);
}

int telrisesip_set_video(const char *call_id, bool on)
{
	struct onoff_args a = { call_id, on };
	return run(do_set_video, &a);
}
