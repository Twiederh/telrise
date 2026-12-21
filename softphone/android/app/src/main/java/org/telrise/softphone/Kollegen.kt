package org.telrise.softphone

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.concurrent.Executors

/** Liste „Kollegen“ mit der Besetztanzeige. Der Stand wird nur bei geöffneter Liste verfolgt. */
object Kollegen {
    data class Kollege(val nummer: String, val name: String, val zustand: String, val ausgeblendet: Boolean, val bis: String) {
        val titel: String get() = name.ifEmpty { nummer }
    }

    var liste by mutableStateOf<List<Kollege>>(emptyList()); private set
    var unsichtbar by mutableStateOf(false); private set
    var unsichtbarFest by mutableStateOf(false); private set
    var heranholen by mutableStateOf(false); private set
    var fehler by mutableStateOf(""); private set
    var geladen by mutableStateOf(false); private set

    private val main = Handler(Looper.getMainLooper())
    private val bg = Executors.newSingleThreadExecutor()
    private lateinit var ctx: Context
    @Volatile private var stand = 0
    @Volatile private var lauf = 0            // jede Anzeige der Liste bekommt einen eigenen Lauf

    fun init(c: Context) { ctx = c.applicationContext }

    fun sichtbar(an: Boolean) {
        val meiner = ++lauf
        if (!an) return
        Thread({
            holen()
            var seit = 0L
            while (meiner == lauf) {
                val s = Settings(ctx)
                val t0 = System.currentTimeMillis()
                val alt = stand
                val r = TelriseApi.praesenzWarten(s, seit, if (seit > 0) 25 else 0, alt)
                if (meiner != lauf) return@Thread
                val j = r.json
                if (!r.ok || j == null) { Thread.sleep(3000); continue }
                val erstes = seit == 0L
                seit = j.optLong("last", seit)
                if (j.optInt("praesenz", alt) != alt) holen()
                // Sofortige Antwort: nicht im Kreis abfragen
                if (!erstes && System.currentTimeMillis() - t0 < 1000) Thread.sleep(2000)
            }
        }, "telrise-kollegen").apply { isDaemon = true }.start()
    }

    private fun holen() {
        val s = Settings(ctx)
        if (!s.hasTelrise || s.extension.isEmpty()) return
        val r = TelriseApi.praesenz(s)
        val j = r.json
        if (!r.ok || j == null) { main.post { fehler = r.error; geladen = true }; return }
        stand = j.optInt("stand")
        val a = j.optJSONArray("kollegen")
        val l = (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) }.map {
            Kollege(it.optString("nummer"), if (it.isNull("name")) "" else it.optString("name"), it.optString("zustand", "unbekannt"),
                it.optBoolean("ausgeblendet"), it.optString("bis"))
        }
        main.post {
            liste = l; fehler = ""; geladen = true
            unsichtbar = j.optBoolean("unsichtbar"); unsichtbarFest = j.optBoolean("unsichtbar_fest")
            heranholen = j.optBoolean("heranholen")
        }
    }

    fun setzeUnsichtbar(an: Boolean) {
        unsichtbar = an
        bg.execute { melden(TelriseApi.unsichtbar(Settings(ctx), an)); holen() }
    }

    fun ausblenden(k: Kollege, aus: Boolean) = speichern(liste.map { if (it.nummer == k.nummer) it.copy(ausgeblendet = aus) else it })

    /** um delta Plätze verschieben, in der vollen Liste */
    fun verschieben(k: Kollege, delta: Int) {
        val n = liste.toMutableList()
        val i = n.indexOfFirst { it.nummer == k.nummer }
        if (i < 0 || i + delta !in n.indices) return
        n.add(i + delta, n.removeAt(i))
        speichern(n)
    }

    private fun speichern(neu: List<Kollege>) {
        liste = neu
        bg.execute {
            melden(TelriseApi.auswahl(Settings(ctx), neu.filter { it.ausgeblendet }.map { it.nummer }, neu.map { it.nummer }))
            holen()
        }
    }

    private fun melden(r: TelriseApi.Result) { if (!r.ok) main.post { fehler = r.error } }
}
