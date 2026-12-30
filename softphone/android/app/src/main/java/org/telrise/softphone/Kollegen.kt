package org.telrise.softphone

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.concurrent.Executors
import org.json.JSONArray
import org.json.JSONObject

/** Liste „Kollegen“ mit der Besetztanzeige. Der Stand wird nur bei geöffneter Liste und im Tab „Nachrichten“ verfolgt. */
object Kollegen {
    data class Kollege(val nummer: String, val name: String, val zustand: String, val ausgeblendet: Boolean, val bis: String,
                       val gruppe: String = "") {
        val titel: String get() = name.ifEmpty { nummer }
    }

    var liste by mutableStateOf<List<Kollege>>(emptyList()); private set
    var unsichtbar by mutableStateOf(false); private set
    var unsichtbarFest by mutableStateOf(false); private set
    var heranholen by mutableStateOf(false); private set
    var fehler by mutableStateOf(""); private set
    var geladen by mutableStateOf(false); private set

    var gruppen by mutableStateOf<List<String>>(emptyList()); private set
    var kannGruppen by mutableStateOf(false); private set
    /** eigener Name der Liste, leer = „Kollegen“ */
    private var eigenerTitel by mutableStateOf("")
    val titel: String get() = eigenerTitel.ifEmpty { L("Kollegen") }
    /** zugeklappte Gruppen, nur auf diesem Gerät */
    var zu by mutableStateOf<Set<String>>(emptySet()); private set

    /** Eintrag zu einer Nummer, wie der Chat sie schreibt (letzte 8 Ziffern); null auch bei verborgenen Anschlüssen */
    fun kollege(nr: String) = liste.firstOrNull { Chat.normal(it.nummer) == nr }

    private val main = Handler(Looper.getMainLooper())
    private val bg = Executors.newSingleThreadExecutor()
    private lateinit var ctx: Context
    @Volatile private var stand = 0
    @Volatile private var lauf = 0            // jede Anzeige der Liste bekommt einen eigenen Lauf

    fun init(c: Context) {
        ctx = c.applicationContext
        eigenerTitel = prefs().getString("titel", "") ?: ""
        zu = prefs().getStringSet("zu", emptySet()).orEmpty().toSet()
    }

    private fun prefs() = ctx.getSharedPreferences("kollegen", Context.MODE_PRIVATE)

    /** beim Öffnen der App: der Name des Tabs */
    fun laden() = bg.execute { holen() }

    /** wer die Liste gerade zeigt: die App, das Auto (Hauptthread) */
    private val zeigen = mutableSetOf<String>()

    fun sichtbar(an: Boolean, wer: String = "app") {
        if (an) zeigen.add(wer) else zeigen.remove(wer)
        if (!an && zeigen.isNotEmpty()) return          // ein anderer Bildschirm zeigt sie noch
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
                it.optBoolean("ausgeblendet"), it.optString("bis"), it.optString("gruppe"))
        }
        val g = j.optJSONArray("gruppen")
        val namen = (0 until (g?.length() ?: 0)).map { g!!.getString(it) }
        main.post {
            gruppen = namen; kannGruppen = g != null
            if (j.has("titel") && j.optString("titel") != eigenerTitel) {
                eigenerTitel = j.optString("titel")
                prefs().edit().putString("titel", eigenerTitel).apply()
            }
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

    /** Gruppe (null = es gibt keine Gruppen, leer = ohne Gruppe) und ihre Leute */
    fun abschnitte(l: List<Kollege>): List<Pair<String?, List<Kollege>>> =
        if (gruppen.isEmpty()) listOf(null to l)
        else (gruppen + "").map { g -> g to l.filter { it.gruppe == g } }.filter { it.second.isNotEmpty() }

    private fun setzeZu(neu: Set<String>) { zu = neu; prefs().edit().putStringSet("zu", neu).apply() }
    fun umklappen(g: String) = setzeZu(if (g in zu) zu - g else zu + g)

    fun einordnen(k: Kollege, gruppe: String) = gruppeSenden(JSONObject().put("nummer", k.nummer).put("gruppe", gruppe))
    /** leerer Name löst die Gruppe auf */
    fun gruppeUmbenennen(alt: String, neu: String) {
        if (alt in zu) setzeZu(if (neu.isEmpty()) zu - alt else zu - alt + neu)
        gruppeSenden(JSONObject().put("gruppe", alt).put("name", neu))
    }
    fun gruppeVerschieben(g: String, delta: Int) {
        val n = gruppen.toMutableList()
        val i = n.indexOf(g)
        if (i < 0 || i + delta !in n.indices) return
        n.add(i + delta, n.removeAt(i))
        gruppen = n
        gruppeSenden(JSONObject().put("gruppen", JSONArray(n)))
    }
    private fun gruppeSenden(werte: JSONObject) = bg.execute {
        val r = TelriseApi.kontaktgruppe(Settings(ctx), werte)
        holen(); melden(r)
    }

    /** um delta Plätze verschieben, in der vollen Liste, nur in der eigenen Gruppe */
    fun verschieben(k: Kollege, delta: Int) {
        val n = liste.toMutableList()
        val i = n.indexOfFirst { it.nummer == k.nummer }
        if (i < 0) return
        val andere = n.indices.filter { n[it].gruppe == n[i].gruppe && if (delta < 0) it < i else it > i }
        val j = (if (delta < 0) andere.lastOrNull() else andere.firstOrNull()) ?: return
        n[i] = n[j].also { n[j] = n[i] }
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
