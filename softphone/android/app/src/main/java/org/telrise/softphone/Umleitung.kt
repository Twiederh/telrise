package org.telrise.softphone

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Rufumleitung der eigenen Nummer, immer und nach Zeit (wie Umleitung.swift). Gespeichert nur in telrise, derselbe Stand wie auf
 * der Benutzerseite. Gibt es sie nicht (CME, ältere telrise), bleibt stand leer.
 */
object Umleitung {
    /** Ziele: leer = aus, voicemail, ki, assistenz oder eine Rufnummer; …Name: Name eines internen Ziels */
    data class Stand(val immer: String, val immerName: String, val keine: String, val keineName: String, val sekunden: Int,
                     val ki: Boolean, val voicemail: Boolean, val assistenz: Boolean,
                     /** wer in der Assistenz annehmen kann, je mit Schalter; null: ältere telrise */
                     val assistenten: List<Assistent>?)

    /** nummer „ki“ = KI-Assistent */
    data class Assistent(val nummer: String, val name: String, val an: Boolean)

    val FEST = listOf("", "voicemail", "ki", "assistenz")

    var stand by mutableStateOf<Stand?>(null); private set
    var fehler by mutableStateOf(""); private set
    var laeuft by mutableStateOf(false); private set

    private val main = Handler(Looper.getMainLooper())
    private val bg = Executors.newSingleThreadExecutor()
    private var fuer = ""
    private var lauf = 0            // Antworten auf Abfragen von vor einer Änderung gelten nicht mehr

    fun laden(c: Context) {
        val s = Settings(c.applicationContext)
        if (s.extension != fuer) { fuer = s.extension; stand = null; fehler = "" }
        if (!s.hasTelrise || s.extension.isEmpty() || laeuft) return
        val meiner = lauf
        bg.execute {
            val r = TelriseApi.umleitung(s)
            val j = r.json
            if (r.ok && j != null) main.post { if (fuer == s.extension && meiner == lauf) stand = lesen(j) }
        }
    }

    /** feld: immer, keine, sekunden, assistent_an oder assistent_aus */
    fun setzen(c: Context, feld: String, wert: Any, fertig: () -> Unit = {}) {
        if (laeuft) return
        val s = Settings(c.applicationContext)
        laeuft = true
        lauf++
        fehler = ""
        bg.execute {
            val r = TelriseApi.umleiten(s, feld, wert)
            val j = r.json
            main.post {
                laeuft = false
                if (r.ok && j != null) { if (fuer == s.extension) stand = lesen(j); fertig() } else fehler = r.error
            }
        }
    }

    private fun lesen(j: JSONObject) = Stand(j.optString("immer"), j.optString("immer_name"), j.optString("keine"),
        j.optString("keine_name"), j.optInt("sekunden", 20), j.optBoolean("ki"), j.optBoolean("voicemail"), j.optBoolean("assistenz"),
        j.optJSONArray("assistenten")?.let { a -> (0 until a.length()).map { i -> a.getJSONObject(i) }.map {
            Assistent(it.optString("nummer"), it.optString("name"), it.optBoolean("an")) } })
}
