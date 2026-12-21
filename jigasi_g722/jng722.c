/*
 * libjng722 für Jigasi: die native Seite zu org.jitsi.impl.neomedia.codec.audio.g722.JNIEncoder/JNIDecoder
 * (Klassen in jitsi-lgpl-dependencies). Seit Jigasi 1.1-422 fehlt die Bibliothek im Paket.
 * Codec: libg722 (github.com/sippy/libg722, v_1_2_0, CMU/gemeinfrei), 64 kbit/s, 16 kHz.
 *
 * Aufrufkonvention (aus JNIEncoderImpl/JNIDecoderImpl):
 *   encoder_process(h, in, inOff, out, outOff, outLen): outLen Bytes G.722 aus 2*outLen Samples (16 bit)
 *   decoder_process(h, in, inOff, out, outOff, outLen): outLen Bytes PCM (outLen/2 Samples) aus outLen/4 Bytes G.722
 *
 * Bauen (telrise, Tab Jitsi → „G.722 für Jigasi einrichten“):
 *   gcc -O2 -shared -fPIC -I$JDK/include -I$JDK/include/linux *.c -o /usr/share/jigasi/lib/libjng722.so
 */
#include <jni.h>
#include <stdint.h>
#include "g722_encoder.h"
#include "g722_decoder.h"

#define CLS(n) Java_org_jitsi_impl_neomedia_codec_audio_g722_##n

JNIEXPORT jlong JNICALL CLS(JNIEncoder_g722_1encoder_1open)(JNIEnv *env, jclass c)
{
    return (jlong)(intptr_t)g722_encoder_new(64000, 0);
}

JNIEXPORT void JNICALL CLS(JNIEncoder_g722_1encoder_1close)(JNIEnv *env, jclass c, jlong h)
{
    if (h)
        g722_encoder_destroy((G722_ENC_CTX *)(intptr_t)h);
}

JNIEXPORT void JNICALL CLS(JNIEncoder_g722_1encoder_1process)(JNIEnv *env, jclass c, jlong h, jbyteArray in,
                                                              jint inOff, jbyteArray out, jint outOff, jint outLen)
{
    if (!h || outLen <= 0)
        return;
    jsize inSize = (*env)->GetArrayLength(env, in), outSize = (*env)->GetArrayLength(env, out);
    if (inOff < 0 || outOff < 0 || (jlong)inOff + 4L * outLen > inSize || (jlong)outOff + outLen > outSize)
        return;
    jbyte *o = (*env)->GetPrimitiveArrayCritical(env, out, NULL);
    if (!o)
        return;
    jbyte *i = (*env)->GetPrimitiveArrayCritical(env, in, NULL);
    if (i) {
        g722_encode((G722_ENC_CTX *)(intptr_t)h, (const int16_t *)(i + inOff), 2 * outLen, (uint8_t *)(o + outOff));
        (*env)->ReleasePrimitiveArrayCritical(env, in, i, JNI_ABORT);
    }
    (*env)->ReleasePrimitiveArrayCritical(env, out, o, 0);
}

JNIEXPORT jlong JNICALL CLS(JNIDecoder_g722_1decoder_1open)(JNIEnv *env, jclass c)
{
    return (jlong)(intptr_t)g722_decoder_new(64000, 0);
}

JNIEXPORT void JNICALL CLS(JNIDecoder_g722_1decoder_1close)(JNIEnv *env, jclass c, jlong h)
{
    if (h)
        g722_decoder_destroy((G722_DEC_CTX *)(intptr_t)h);
}

JNIEXPORT void JNICALL CLS(JNIDecoder_g722_1decoder_1process)(JNIEnv *env, jclass c, jlong h, jbyteArray in,
                                                              jint inOff, jbyteArray out, jint outOff, jint outLen)
{
    if (!h || outLen <= 0)
        return;
    jsize inSize = (*env)->GetArrayLength(env, in), outSize = (*env)->GetArrayLength(env, out);
    if (inOff < 0 || outOff < 0 || (jlong)inOff + outLen / 4 > inSize || (jlong)outOff + outLen > outSize)
        return;
    jbyte *o = (*env)->GetPrimitiveArrayCritical(env, out, NULL);
    if (!o)
        return;
    jbyte *i = (*env)->GetPrimitiveArrayCritical(env, in, NULL);
    if (i) {
        g722_decode((G722_DEC_CTX *)(intptr_t)h, (const uint8_t *)(i + inOff), outLen / 4, (int16_t *)(o + outOff));
        (*env)->ReleasePrimitiveArrayCritical(env, in, i, JNI_ABORT);
    }
    (*env)->ReleasePrimitiveArrayCritical(env, out, o, 0);
}
