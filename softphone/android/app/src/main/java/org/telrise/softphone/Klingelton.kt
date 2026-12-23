package org.telrise.softphone

import android.app.NotificationManager
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import java.io.File

/**
 * Klingelton der eigenen Nummer, den der Benutzer in Telrise gewählt hat (Seite „Mein Telefon“). Ihn spielt die App selbst
 * in Schleife (der Ton eines Benachrichtigungskanals lässt sich nicht ändern); ohne eigenen Ton klingelt der des Telefons.
 */
object Klingelton {
    private var player: MediaPlayer? = null
    private val anrufe = mutableSetOf<String>()

    private fun datei(ctx: Context, id: String) = File(ctx.filesDir, "klingelton-$id.wav")

    fun eigener(ctx: Context): File? =
        Settings(ctx).klingelton.takeIf { it.isNotEmpty() }?.let { datei(ctx, it) }?.takeIf { it.isFile }

    /** Nach jeder Übernahme der Einstellungen (im Hintergrund aufrufen) */
    fun abgleichen(ctx: Context, s: Settings, info: org.json.JSONObject) {
        val id = info.optJSONObject("klingelton")?.optString("id").orEmpty()
        if (id.any { !it.isLetterOrDigit() }) return
        if (id == s.klingelton && (id.isEmpty() || datei(ctx, id).isFile)) return
        if (id.isNotEmpty()) {
            val neu = File(ctx.filesDir, "klingelton.neu")
            val r = TelriseApi.klingelton(s, neu)
            if (!r.ok || !neu.renameTo(datei(ctx, id))) {
                SipCore.post(L("Klingelton nicht geladen: {0}", r.error))
                neu.delete()
                return
            }
        }
        s.klingelton = id
        ctx.filesDir.listFiles { f -> f.name.startsWith("klingelton-") && f != datei(ctx, id) }?.forEach { it.delete() }
        SipCore.post(if (id.isEmpty()) L("Klingelton: wieder der des Telefons")
                     else L("Klingelton: {0} übernommen", info.optJSONObject("klingelton")?.optString("name")))
    }

    /** true: Die App klingelt mit dem eigenen Ton (oder schweigt, weil das Telefon stumm ist) */
    @Synchronized
    fun start(ctx: Context, callId: String): Boolean {
        val f = eigener(ctx) ?: return false
        anrufe.add(callId)
        if (player != null) return true
        val am = ctx.getSystemService(AudioManager::class.java)
        val nm = ctx.getSystemService(NotificationManager::class.java)
        if (am.ringerMode != AudioManager.RINGER_MODE_NORMAL ||
            nm.currentInterruptionFilter > NotificationManager.INTERRUPTION_FILTER_ALL) return true
        val p = MediaPlayer()
        return try {
            p.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
            p.setDataSource(f.path)
            p.isLooping = true
            p.prepare()
            p.start()
            player = p
            true
        } catch (e: Exception) {
            SipCore.post(L("Klingelton nicht spielbar: {0}", e.message))
            p.release()
            anrufe.remove(callId)
            false
        }
    }

    @Synchronized
    fun stopp(callId: String) {
        anrufe.remove(callId)
        if (anrufe.isNotEmpty()) return
        player?.release()
        player = null
    }
}
