package org.telrise.softphone.sip;

/**
 * Dünne Java-Schicht über telrisesip (C, baresip). Die Methoden entsprechen 1:1 der Datei telrisesip.h
 * und sind in cpp/telrisesip_jni.c umgesetzt. Rückgabe 0 = Erfolg, sonst ein negativer Fehlercode (errno-artig).
 *
 * Die Ereignisse kommen aus dem baresip-Thread: der Listener muss schnell zurückkehren.
 */
public final class TelriseSipNative {

    /** Ereignisse, Zahlen wie enum telrisesip_event in telrisesip.h. */
    public static final int REGISTER_OK = 1;
    public static final int REGISTER_FAIL = 2;
    public static final int UNREGISTERED = 3;
    public static final int CALL_INCOMING = 4;
    public static final int CALL_OUTGOING = 5;
    public static final int CALL_RINGING = 6;
    public static final int CALL_PROGRESS = 7;
    public static final int CALL_ESTABLISHED = 8;
    public static final int CALL_CLOSED = 9;
    public static final int CALL_HOLD = 10;
    public static final int CALL_RESUME = 11;
    public static final int CALL_MENC = 12;
    public static final int CALL_DTMF = 13;
    public static final int LOG = 14;
    public static final int TRACE = 15;
    public static final int NOTIFY = 16;
    public static final int SUB_CLOSED = 17;
    /** Zweitserver (nativeSetAccount2) */
    public static final int REGISTER2_OK = 18;
    public static final int REGISTER2_FAIL = 19;

    public interface Listener {
        /** Aufruf aus dem baresip-Thread. callId, peer und text können null sein. */
        void onEvent(int ev, String callId, String peer, String text);
        /** Kamera öffnen bzw. schließen (baresip-Thread, nicht warten). */
        void onCamera(boolean on, String dev);
        /** Neue Bildgröße der Gegenstelle bzw. der eigenen Kamera. */
        void onVideoSize(boolean remote, int w, int h);
    }

    static {
        System.loadLibrary("telrisesip_jni");
    }

    private TelriseSipNative() {}

    public static native int nativeStart(String software, String config, String modules, Listener listener);
    public static native void nativeStop();
    public static native boolean nativeRunning();

    public static native int nativeSetAccount(String aor, String uriParams, String hdrParams, String regHdr);
    public static native int nativeRegister();
    public static native int nativeUnregister();
    public static native void nativeRemoveAccount();
    public static native int nativeNetworkChanged();
    public static native int nativeSetInstance(String uuid);

    /** Neue Call-ID oder null. */
    public static native String nativeDial(String uri, String fromUri, String replaces, boolean video);
    public static native int nativeAnswer(String callId);
    public static native int nativeHangup(String callId, int scode);
    public static native int nativeHold(String callId, boolean hold, String hdrs);
    public static native int nativeMute(String callId, boolean mute);
    public static native int nativeSendDtmf(String callId, char key);
    public static native String nativeCallInfo(String callId);
    /** "<lokal> <entfernt>" – Übergabe per Replaces. */
    public static native String nativeCallTags(String callId);
    public static native int nativeCallCount();
    public static native int nativeRedirect(String callId, String uri);
    public static native int nativeTransfer(String callId, String uri);
    public static native int nativeRecord(String callId, String path);
    public static native int nativeAudioSession(boolean active);

    public static native int nativeSubscribe(String uri, String event, String fromUri, int expires, String hdrs);
    public static native void nativeUnsubscribe(int id);
    public static native int nativeSetTrace(boolean on);

    /** Zweites Konto derselben Nummer am anderen Server (null = entfernen), nach nativeSetAccount. */
    public static native int nativeSetAccount2(String aor);
    public static native int nativeUseSecond(boolean on);
    public static native int nativeResetTransports();
    /** host unter der Adresse addr erreichen (Rand-Proxy), TLS prüft weiter host; null = wieder per DNS. */
    public static native int nativeSetHostAddr(String host, String addr);

    /** Wie nativeDial, Video ruhend angeboten (lässt sich im Gespräch einschalten). */
    public static native String nativeDialIdleVideo(String uri, String fromUri);
    public static native int nativeAnswerVideo(String callId, boolean video);
    public static native int nativeSetVideo(String callId, boolean on);
    /** Bits: 1 Video-Kanal da, 2 Video läuft, 4 eigenes Bild geht hinaus */
    public static native int nativeCallVideo(String callId);
    /** "front" oder "back", für die nächste Kameraöffnung */
    public static native int nativeSetVideoDevice(String dev);
    public static native void nativeSetVideoSurface(boolean remote, android.view.Surface surface);
    public static native void nativeCameraFrame(java.nio.ByteBuffer y, int yStride, java.nio.ByteBuffer u,
        java.nio.ByteBuffer v, int uvStride, int uvPixel, int w, int h, int rotation, long tsUs);
}
