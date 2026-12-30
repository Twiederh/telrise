package org.telrise.softphone

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Handler
import android.os.Looper
import android.view.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.File
import java.util.concurrent.Executors

/** Voicemail und Aufnahmen: von telrise bzw. (Aufnahmen in der App) aus dem Ordner „aufnahmen“ der App. */
object Medien {
    /** pfad: voicemail/<box>/<ordner>/<datei>, recordings/<id> oder datei:<name> */
    data class Eintrag(val pfad: String, val nummer: String, val name: String, val zeit: Long, val sekunden: Int,
                       val neu: Boolean, val text: String = "", val lokal: Boolean = false, val video: Boolean = false) {
        val titel: String get() = name.ifEmpty { nummer.ifEmpty { L("Unbekannt") } }
    }

    var voicemail by mutableStateOf<List<Eintrag>>(emptyList()); private set
    var aufnahmen by mutableStateOf<List<Eintrag>>(emptyList()); private set
    var fehler by mutableStateOf("")
        private set
    var laedt by mutableStateOf(false); private set
    val neue: Int get() = voicemail.count { it.neu }

    // Wiedergabe
    var spielt by mutableStateOf<String?>(null); private set
    var pause by mutableStateOf(false); private set
    var position by mutableIntStateOf(0); private set
    var dauer by mutableIntStateOf(0); private set
    /** Seitenverhältnis der laufenden Videonachricht, 0 = kein Bild */
    var bildformat by mutableFloatStateOf(0f); private set
    private var player: MediaPlayer? = null

    /** Musik anhalten, solange eine Nachricht läuft (auch die im Auto) */
    private val fokus by lazy {
        AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setOnAudioFocusChangeListener { if (it == AudioManager.AUDIOFOCUS_LOSS || it == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) stopp() }
            .build()
    }

    private val main = Handler(Looper.getMainLooper())
    private val bg = Executors.newSingleThreadExecutor()
    private lateinit var ctx: Context

    fun init(c: Context) { ctx = c.applicationContext }

    fun ordner(): File = File(ctx.filesDir, "aufnahmen").apply { mkdirs() }

    fun laden() {
        laedt = true
        bg.execute {
            val s = Settings(ctx)
            var f = ""
            var vm: List<Eintrag>? = null
            val auf = mutableListOf<Eintrag>()
            if (s.hasTelrise && s.extension.isNotEmpty()) {
                val v = TelriseApi.voicemail(s)
                v.json?.optJSONArray("messages")?.takeIf { v.ok }?.let { a ->
                    vm = (0 until a.length()).map { a.getJSONObject(it) }.map {
                        Eintrag("voicemail/" + listOf("box", "folder", "file").joinToString("/") { k -> TelriseApi.enc(it.optString(k)) },
                            it.optString("caller"), txt(it, "caller_name"), it.optLong("time") * 1000, it.optInt("duration"),
                            it.optBoolean("new"), video = it.optBoolean("video"))
                    }.sortedByDescending { it.zeit }
                } ?: run { f = v.error }
                val r = TelriseApi.recordings(s)
                r.json?.optJSONArray("recordings")?.takeIf { r.ok }?.let { a ->
                    for (i in 0 until a.length()) {
                        val o = a.getJSONObject(i)
                        val nr = txt(o, "external")
                        val p = o.optJSONArray("parties")
                        val name = (0 until (p?.length() ?: 0)).mapNotNull { p!!.optJSONObject(it) }
                            .firstOrNull { it.optString("number") == nr }?.let { txt(it, "name") }.orEmpty()
                        auf += Eintrag("recordings/" + TelriseApi.enc(o.optString("id")), nr, name,
                            (o.optDouble("start", 0.0) * 1000).toLong(), o.optDouble("duration", 0.0).toInt(), false, txt(o, "transcript"))
                    }
                } ?: run { if (f.isEmpty()) f = r.error }
            }
            for (d in ordner().listFiles().orEmpty()) {
                if (d.extension != "wav") continue
                // <Beginn in ms>_<Nummer>.wav, WAV mit 16 bit mono: Dauer aus Größe und Abtastrate im Kopf
                val zeit = d.name.substringBefore('_').toLongOrNull() ?: d.lastModified()
                auf += Eintrag("datei:" + d.name, d.nameWithoutExtension.substringAfter('_', ""), "", zeit, wavDauer(d), false, lokal = true)
            }
            auf.sortByDescending { it.zeit }
            main.post { vm?.let { voicemail = it }; aufnahmen = auf; fehler = f; laedt = false }
        }
    }

    private fun txt(o: org.json.JSONObject, k: String) = if (o.isNull(k)) "" else o.optString(k)

    private fun wavDauer(f: File): Int = try {
        f.inputStream().use { e ->
            val k = ByteArray(44)
            if (e.read(k) < 44) 0 else {
                val rate = (28..31).fold(0L) { a, i -> a or ((k[i].toLong() and 0xff) shl (8 * (i - 28))) }   // Byte je Sekunde
                if (rate > 0) ((f.length() - 44) / rate).toInt() else 0
            }
        }
    } catch (e: Exception) { 0 }

    fun abspielen(e: Eintrag) {
        if (spielt == e.pfad) {
            player?.let { if (it.isPlaying) { it.pause(); pause = true } else { it.start(); pause = false; ticken() } }
            return
        }
        stopp()
        if (SipCore.calls.isNotEmpty()) { fehler = L("Während eines Gesprächs nicht möglich"); return }
        spielt = e.pfad; fehler = ""
        bg.execute {
            val datei = if (e.lokal) File(ordner(), e.pfad.removePrefix("datei:")) else {
                val z = File(ctx.cacheDir, "wiedergabe")
                val r = if (e.video) TelriseApi.video(Settings(ctx), e.pfad, z) else TelriseApi.audio(Settings(ctx), e.pfad, z)
                if (!r.ok) { main.post { if (spielt == e.pfad) { spielt = null; fehler = r.error } }; return@execute }
                z
            }
            main.post { if (spielt == e.pfad) starten(e, datei) }
        }
    }

    private fun starten(e: Eintrag, datei: File) {
        try {
            player = MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                setDataSource(datei.path)
                setOnVideoSizeChangedListener { _, b, h -> if (b > 0 && h > 0) bildformat = b.toFloat() / h }
                setOnCompletionListener { stopp(); laden() }
                prepare()
                ctx.getSystemService(AudioManager::class.java).requestAudioFocus(fokus)
                start()
            }
            dauer = player?.duration ?: 0
            pause = false
            ticken()
            if (e.neu) gehoert(e, true)
        } catch (x: Exception) {
            stopp()
            fehler = L("Wiedergabe nicht möglich")
        }
    }

    private fun ticken() {
        val p = player ?: return
        position = p.currentPosition
        if (!pause) main.postDelayed({ if (player === p) ticken() }, 300)
    }

    /** Fläche für das Bild, null = weg (Zeile verschwindet); der Aufrufer gibt sie danach frei */
    fun zeigen(s: Surface?) { player?.setSurface(s) }

    fun springen(ms: Int) { player?.seekTo(ms); position = ms }

    fun stopp() {
        if (player != null) ctx.getSystemService(AudioManager::class.java).abandonAudioFocusRequest(fokus)
        player?.release(); player = null
        spielt = null; pause = false; position = 0; dauer = 0; bildformat = 0f
    }

    fun gehoert(e: Eintrag, ja: Boolean) {
        voicemail = voicemail.map { if (it.pfad == e.pfad) it.copy(neu = !ja) else it }
        bg.execute {
            val r = TelriseApi.voicemailGehoert(Settings(ctx), e.pfad.removePrefix("voicemail/"), ja)
            // Die Nachricht liegt danach in einem anderen Ordner; die Liste erst neu holen, wenn nichts mehr läuft
            main.post { if (!r.ok) fehler = r.error; if (spielt == null) laden() }
        }
    }

    fun loeschen(e: Eintrag) {
        if (spielt == e.pfad) stopp()
        bg.execute {
            val f = if (e.lokal) { if (File(ordner(), e.pfad.removePrefix("datei:")).delete()) "" else L("Nicht gelöscht") }
            else TelriseApi.loeschen(Settings(ctx), e.pfad).let { if (it.ok) "" else it.error }
            main.post { fehler = f; laden(); if (f.isNotEmpty()) fehler = f }
        }
    }
}
