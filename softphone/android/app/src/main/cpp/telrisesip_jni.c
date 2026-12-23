/*
 * telrisesip_jni.c – JNI-Brücke von der Java-/Kotlin-Schicht der Android-App zur C-Schnittstelle telrisesip.
 *
 * Eine Instanz pro Prozess (telrisesip ist global). Die Ereignisse kommen aus dem baresip-Thread:
 * dort wird der Thread an die JVM angehängt und der Java-Listener aufgerufen. Der Listener muss
 * deshalb schnell zurückkehren (in der App auf den Hauptthread weiterreichen).
 */
#include <jni.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include <android/log.h>

#include <android/native_window_jni.h>

#include "telrisesip.h"
#include "telrisevideo_android.h"

#define TAG "telrisesip_jni"
#define CLS "org/telrise/softphone/sip/TelriseSipNative"

static JavaVM *g_vm;
static jobject g_listener;          /* globale Referenz auf den Listener */
static jmethodID g_on_event;        /* void onEvent(int, String, String, String) */
static jmethodID g_on_camera;       /* void onCamera(boolean, String) */
static jmethodID g_on_size;         /* void onVideoSize(boolean, int, int) */

/* ---------- Hilfen ---------- */

static const char *jstr(JNIEnv *env, jstring s, char **tmp)
{
	*tmp = NULL;
	if (!s)
		return NULL;
	const char *c = (*env)->GetStringUTFChars(env, s, NULL);
	return c;
}

static void jstr_done(JNIEnv *env, jstring s, const char *c)
{
	if (s && c)
		(*env)->ReleaseStringUTFChars(env, s, c);
}

/* UTF-8 -> Java. NewStringUTF erwartet „modified UTF-8“: Emoji und kaputte Bytes (Namen aus dem Netz) wären falsch,
 * mit CheckJNI bräche die App ab. Ungültiges wird U+FFFD. */
static jstring to_jstring(JNIEnv *env, const char *s)
{
	if (!s)
		return NULL;
	const size_t n = strlen(s);
	jchar *z = malloc((n + 1) * sizeof(*z));
	if (!z)
		return NULL;
	const unsigned char *p = (const unsigned char *)s, *ende = p + n;
	jsize k = 0;
	while (p < ende) {
		uint32_t c = *p++;
		int mehr = c < 0x80 ? 0 : c >= 0xc2 && c < 0xe0 ? 1 : c >= 0xe0 && c < 0xf0 ? 2 : c >= 0xf0 && c < 0xf5 ? 3 : -1;
		if (mehr > 0) {
			uint32_t w = c & (0x3f >> mehr);
			int i = 0;
			while (i < mehr && p + i < ende && (p[i] & 0xc0) == 0x80)
				w = w << 6 | (p[i++] & 0x3f);
			p += i;
			c = i < mehr || (mehr == 2 && (w < 0x800 || (w >= 0xd800 && w < 0xe000))) ||
				(mehr == 3 && (w < 0x10000 || w > 0x10ffff)) ? 0xfffd : w;
		} else if (mehr < 0) {
			c = 0xfffd;
		}
		if (c >= 0x10000) {
			z[k++] = (jchar)(0xd800 + ((c - 0x10000) >> 10));
			z[k++] = (jchar)(0xdc00 + ((c - 0x10000) & 0x3ff));
		} else {
			z[k++] = (jchar)c;
		}
	}
	jstring j = (*env)->NewString(env, z, k);
	free(z);
	return j;
}

/* Ereignisse aus dem baresip-Thread an Java weiterreichen */
static void event_cb(int ev, const char *call_id, const char *peer, const char *text, void *arg)
{
	(void)arg;
	JNIEnv *env = NULL;
	bool attached = false;

	if (!g_vm || !g_listener || !g_on_event)
		return;

	jint r = (*g_vm)->GetEnv(g_vm, (void **)&env, JNI_VERSION_1_6);
	if (r == JNI_EDETACHED) {
		if ((*g_vm)->AttachCurrentThread(g_vm, &env, NULL) != JNI_OK)
			return;
		attached = true;
	} else if (r != JNI_OK) {
		return;
	}

	jstring jcall = to_jstring(env, call_id);
	jstring jpeer = to_jstring(env, peer);
	jstring jtext = to_jstring(env, text);
	(*env)->CallVoidMethod(env, g_listener, g_on_event, (jint)ev, jcall, jpeer, jtext);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionClear(env);
		__android_log_print(ANDROID_LOG_WARN, TAG, "Java-Listener hat eine Ausnahme ausgelöst");
	}
	if (jcall) (*env)->DeleteLocalRef(env, jcall);
	if (jpeer) (*env)->DeleteLocalRef(env, jpeer);
	if (jtext) (*env)->DeleteLocalRef(env, jtext);

	if (attached)
		(*g_vm)->DetachCurrentThread(g_vm);
}

/* Aufruf in Java aus einem beliebigen Thread */
static JNIEnv *env_holen(bool *attached)
{
	JNIEnv *env = NULL;
	*attached = false;
	if (!g_vm || !g_listener)
		return NULL;
	jint r = (*g_vm)->GetEnv(g_vm, (void **)&env, JNI_VERSION_1_6);
	if (r == JNI_EDETACHED) {
		if ((*g_vm)->AttachCurrentThread(g_vm, &env, NULL) != JNI_OK)
			return NULL;
		*attached = true;
	}
	else if (r != JNI_OK) {
		return NULL;
	}
	return env;
}

static void camera_cb(bool on, const char *dev)
{
	bool attached;
	JNIEnv *env = env_holen(&attached);
	if (!env)
		return;
	jstring d = to_jstring(env, dev);
	(*env)->CallVoidMethod(env, g_listener, g_on_camera, on ? JNI_TRUE : JNI_FALSE, d);
	if ((*env)->ExceptionCheck(env))
		(*env)->ExceptionClear(env);
	if (d)
		(*env)->DeleteLocalRef(env, d);
	if (attached)
		(*g_vm)->DetachCurrentThread(g_vm);
}

static void size_cb(bool remote, unsigned w, unsigned h)
{
	bool attached;
	JNIEnv *env = env_holen(&attached);
	if (!env)
		return;
	(*env)->CallVoidMethod(env, g_listener, g_on_size, remote ? JNI_TRUE : JNI_FALSE, (jint)w, (jint)h);
	if ((*env)->ExceptionCheck(env))
		(*env)->ExceptionClear(env);
	if (attached)
		(*g_vm)->DetachCurrentThread(g_vm);
}

/* ---------- Laden ---------- */

JNIEXPORT jint JNI_OnLoad(JavaVM *vm, void *reserved)
{
	(void)reserved;
	g_vm = vm;
	return JNI_VERSION_1_6;
}

/* ---------- Start / Stop ---------- */

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeStart(JNIEnv *env, jclass cls, jstring software,
	jstring config, jstring modules, jobject listener)
{
	if (g_listener) {
		(*env)->DeleteGlobalRef(env, g_listener);
		g_listener = NULL;
	}
	if (listener) {
		g_listener = (*env)->NewGlobalRef(env, listener);
		jclass lc = (*env)->GetObjectClass(env, listener);
		g_on_event = (*env)->GetMethodID(env, lc, "onEvent",
			"(ILjava/lang/String;Ljava/lang/String;Ljava/lang/String;)V");
		g_on_camera = (*env)->GetMethodID(env, lc, "onCamera", "(ZLjava/lang/String;)V");
		g_on_size = (*env)->GetMethodID(env, lc, "onVideoSize", "(ZII)V");
		(*env)->DeleteLocalRef(env, lc);
		if (!g_on_event || !g_on_camera || !g_on_size)
			return -1;
		telrisevideo_set_camera_handler(camera_cb);
		telrisevideo_set_size_handler(size_cb);
	}

	char *t;
	const char *sw = jstr(env, software, &t);
	const char *cf = jstr(env, config, &t);
	const char *md = jstr(env, modules, &t);
	int err = telrisesip_start(sw, cf, md, listener ? event_cb : NULL, NULL);
	jstr_done(env, software, sw);
	jstr_done(env, config, cf);
	jstr_done(env, modules, md);
	return err;
}

JNIEXPORT void JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeStop(JNIEnv *env, jclass cls)
{
	(void)cls;
	telrisesip_stop();
	if (g_listener) {
		(*env)->DeleteGlobalRef(env, g_listener);
		g_listener = NULL;
	}
}

JNIEXPORT jboolean JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeRunning(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return telrisesip_running() ? JNI_TRUE : JNI_FALSE;
}

/* ---------- Konto ---------- */

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetAccount(JNIEnv *env, jclass cls, jstring aor,
	jstring uriParams, jstring hdrParams, jstring regHdr)
{
	(void)cls;
	char *t;
	const char *a = jstr(env, aor, &t);
	const char *u = jstr(env, uriParams, &t);
	const char *h = jstr(env, hdrParams, &t);
	const char *r = jstr(env, regHdr, &t);
	int err = telrisesip_set_account(a, u, h, r);
	jstr_done(env, aor, a);
	jstr_done(env, uriParams, u);
	jstr_done(env, hdrParams, h);
	jstr_done(env, regHdr, r);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeRegister(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return telrisesip_register();
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeUnregister(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return telrisesip_unregister();
}

JNIEXPORT void JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeRemoveAccount(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	telrisesip_remove_account();
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeNetworkChanged(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return telrisesip_network_changed();
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetInstance(JNIEnv *env, jclass cls, jstring uuid)
{
	(void)cls;
	char *t;
	const char *u = jstr(env, uuid, &t);
	int err = telrisesip_set_instance(u);
	jstr_done(env, uuid, u);
	return err;
}

/* ---------- Anrufe ---------- */

/* Gibt die neue Call-ID zurück oder null (Fehler wird als negative Zahl im Log gemeldet) */
JNIEXPORT jstring JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeDial(JNIEnv *env, jclass cls, jstring uri,
	jstring fromUri, jstring replaces, jboolean video)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *u = jstr(env, uri, &t);
	const char *f = jstr(env, fromUri, &t);
	const char *r = jstr(env, replaces, &t);
	int err = telrisesip_dial(u, f, r, video == JNI_TRUE, buf, sizeof(buf));
	jstr_done(env, uri, u);
	jstr_done(env, fromUri, f);
	jstr_done(env, replaces, r);
	if (err != 0 || !buf[0])
		return NULL;
	return to_jstring(env, buf);
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeAnswer(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = telrisesip_answer(c);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeHangup(JNIEnv *env, jclass cls, jstring callId,
	jint scode)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = telrisesip_hangup(c, (unsigned)scode);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeHold(JNIEnv *env, jclass cls, jstring callId,
	jboolean hold, jstring hdrs)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *h = jstr(env, hdrs, &t);
	int err = telrisesip_hold(c, hold == JNI_TRUE, h);
	jstr_done(env, callId, c);
	jstr_done(env, hdrs, h);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeMute(JNIEnv *env, jclass cls, jstring callId,
	jboolean mute)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = telrisesip_mute(c, mute == JNI_TRUE);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSendDtmf(JNIEnv *env, jclass cls, jstring callId,
	jchar key)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = telrisesip_send_dtmf(c, (char)key);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jstring JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeCallInfo(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *c = jstr(env, callId, &t);
	int err = telrisesip_call_info(c, buf, sizeof(buf));
	jstr_done(env, callId, c);
	return err == 0 ? to_jstring(env, buf) : NULL;
}

JNIEXPORT jstring JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeCallTags(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *c = jstr(env, callId, &t);
	int err = telrisesip_call_tags(c, buf, sizeof(buf));
	jstr_done(env, callId, c);
	return err == 0 ? to_jstring(env, buf) : NULL;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeCallCount(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return telrisesip_call_count();
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeRedirect(JNIEnv *env, jclass cls, jstring callId,
	jstring uri)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *u = jstr(env, uri, &t);
	int err = telrisesip_redirect(c, u);
	jstr_done(env, callId, c);
	jstr_done(env, uri, u);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeTransfer(JNIEnv *env, jclass cls, jstring callId,
	jstring uri)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *u = jstr(env, uri, &t);
	int err = telrisesip_transfer(c, u);
	jstr_done(env, callId, c);
	jstr_done(env, uri, u);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeRecord(JNIEnv *env, jclass cls, jstring callId,
	jstring path)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *p = jstr(env, path, &t);
	int err = telrisesip_record(c, p);
	jstr_done(env, callId, c);
	jstr_done(env, path, p);
	return err;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeAudioSession(JNIEnv *env, jclass cls, jboolean active)
{
	(void)env; (void)cls;
	return telrisesip_audio_session(active == JNI_TRUE);
}

/* ---------- Abos / Log ---------- */

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSubscribe(JNIEnv *env, jclass cls, jstring uri,
	jstring event, jstring fromUri, jint expires, jstring hdrs)
{
	(void)cls;
	char *t;
	const char *u = jstr(env, uri, &t);
	const char *e = jstr(env, event, &t);
	const char *f = jstr(env, fromUri, &t);
	const char *h = jstr(env, hdrs, &t);
	int err = telrisesip_subscribe(u, e, f, (unsigned)expires, h);
	jstr_done(env, uri, u);
	jstr_done(env, event, e);
	jstr_done(env, fromUri, f);
	jstr_done(env, hdrs, h);
	return err;
}

JNIEXPORT void JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeUnsubscribe(JNIEnv *env, jclass cls, jint id)
{
	(void)env; (void)cls;
	telrisesip_unsubscribe(id);
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetTrace(JNIEnv *env, jclass cls, jboolean on)
{
	(void)env; (void)cls;
	return telrisesip_set_trace(on == JNI_TRUE);
}

/* ---------- Zweitserver, Wege, Verbindungen ---------- */

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetAccount2(JNIEnv *env, jclass cls, jstring wert)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, wert, &t);
	int r = telrisesip_set_account2(c);
	jstr_done(env, wert, c);
	return r;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeUseSecond(JNIEnv *env, jclass cls, jboolean on)
{
	(void)env; (void)cls;
	return telrisesip_use_second(on == JNI_TRUE);
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeResetTransports(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return telrisesip_reset_transports();
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetHostAddr(JNIEnv *env, jclass cls, jstring host, jstring addr)
{
	(void)cls;
	char *t;
	const char *h = jstr(env, host, &t);
	const char *a = jstr(env, addr, &t);
	int err = telrisesip_set_host_addr(h, a);
	jstr_done(env, host, h);
	jstr_done(env, addr, a);
	return err;
}

/* ---------- Video ---------- */

JNIEXPORT jstring JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeDialIdleVideo(JNIEnv *env, jclass cls, jstring uri, jstring fromUri)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *u = jstr(env, uri, &t);
	const char *f = jstr(env, fromUri, &t);
	int err = telrisesip_dial_idle_video(u, f, buf, sizeof(buf));
	jstr_done(env, uri, u);
	jstr_done(env, fromUri, f);
	return err == 0 && buf[0] ? to_jstring(env, buf) : NULL;
}

JNIEXPORT void JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetVideoSurface(JNIEnv *env, jclass cls, jboolean remote, jobject surface)
{
	(void)cls;
	telrisevideo_set_window(remote == JNI_TRUE, surface ? ANativeWindow_fromSurface(env, surface) : NULL);
}

JNIEXPORT void JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeCameraFrame(JNIEnv *env, jclass cls, jobject y, jint ys, jobject u, jobject v, jint uvs, jint uvpx,
	jint w, jint h, jint rot, jlong tsUs)
{
	(void)cls;
	telrisevideo_camera_frame((*env)->GetDirectBufferAddress(env, y), (unsigned)ys,
		(*env)->GetDirectBufferAddress(env, u), (*env)->GetDirectBufferAddress(env, v), (unsigned)uvs,
		(unsigned)uvpx, (unsigned)w, (unsigned)h, rot, (uint64_t)tsUs);
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetVideoDevice(JNIEnv *env, jclass cls, jstring wert)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, wert, &t);
	int r = telrisesip_set_video_device(c);
	jstr_done(env, wert, c);
	return r;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeAnswerVideo(JNIEnv *env, jclass cls, jstring callId, jboolean video)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	jint r = telrisesip_answer_video(c, video == JNI_TRUE);
	jstr_done(env, callId, c);
	return r;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeSetVideo(JNIEnv *env, jclass cls, jstring callId, jboolean on)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	jint r = telrisesip_set_video(c, on == JNI_TRUE);
	jstr_done(env, callId, c);
	return r;
}

JNIEXPORT jint JNICALL
Java_org_telrise_softphone_sip_TelriseSipNative_nativeCallVideo(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	jint r = (telrisesip_call_video(c) ? 1 : 0) | (telrisesip_call_video_active(c) ? 2 : 0) |
		(telrisesip_call_video_sending(c) ? 4 : 0);
	jstr_done(env, callId, c);
	return r;
}
