package org.telrise.softphone

import android.app.Application
import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.content.res.Resources
import android.os.Build
import android.os.LocaleList
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONObject
import java.util.Locale

/**
 * Text in der Sprache der App. Die Texte im Quelltext sind deutsch, Übersetzungen stehen in assets/sprachen/<kürzel>.json
 * (Schlüssel = deutscher Text, {0} {1} = Werte). Fehlt einer, erscheint der deutsche. Unter Compose zeichnet sich die
 * Oberfläche beim Umschalten von selbst neu. Nie um Schlüssel, Werte der Schnittstelle oder Dateinamen. Protokollzeilen (SipCore.post) ebenso.
 * Fehlendes findet tools/sprachen/android.py.
 */
fun L(text: String, vararg werte: Any?): String {
    val t = Sprache.texte[text] ?: text
    if (werte.isEmpty()) return t
    return PLATZ.replace(t) { m -> werte.getOrNull(m.groupValues[1].toInt())?.toString().orEmpty() }
}

/** Merkt einen Text nur vor (für tools/sprachen/android.py); übersetzt wird er beim Anzeigen mit L(…). */
fun N(text: String): String = text

private val PLATZ = Regex("""\{(\d)\}""")

object Sprache {
    /** Texte der gewählten Sprache, leer = Deutsch */
    var texte by mutableStateOf(emptyMap<String, String>())
        private set
    /** Sprache, die gerade gilt ("de", "en") */
    var aktiv by mutableStateOf("de")
        private set
    /** Wahl des Benutzers, leer = wie das System */
    var wahl by mutableStateOf("")
        private set

    /** Deutsch und jede Datei in assets/sprachen (eine neue auch in res/xml/sprachen.xml eintragen) */
    fun alle(ctx: Context): List<String> =
        listOf("de") + ctx.assets.list("sprachen").orEmpty().map { it.removeSuffix(".json") }.sorted()

    /** Für Datum und Uhrzeit: Region des Geräts, Sprache der App */
    var locale: Locale = Locale.getDefault()
        private set

    /** Sprachen des Geräts, ohne die für diese App gewählte (sonst stünde das Datum mit „English“ amerikanisch da) */
    private fun geraet(ctx: Context): LocaleList =
        if (Build.VERSION.SDK_INT >= 33) ctx.getSystemService(LocaleManager::class.java).systemLocales
        else Resources.getSystem().configuration.locales

    fun name(kuerzel: String): String =
        Locale(kuerzel).let { l -> l.getDisplayLanguage(l).replaceFirstChar { it.titlecase(l) } }

    /** Ab Android 13 führt das System die Wahl (auch in den Android-Einstellungen der App), sonst die App selbst. */
    fun laden(ctx: Context) {
        val da = alle(ctx)
        val w = if (Build.VERSION.SDK_INT >= 33)
            ctx.getSystemService(LocaleManager::class.java).applicationLocales.let { if (it.isEmpty) "" else it[0].language }
        else Settings(ctx).sprache
        wahl = if (w in da) w else ""
        val system = geraet(ctx)
        val neu = wahl.ifEmpty {
            // weder Deutsch noch eine der Übersetzungen eingestellt: Englisch
            (0 until system.size()).map { system[it].language }.firstOrNull { it in da } ?: "en"
        }
        locale = system[0].let { if (it.language == neu) it else Locale(neu, it.country) }
        if (neu == aktiv && (neu == "de" || texte.isNotEmpty())) return
        texte = if (neu == "de") emptyMap() else {
            val j = JSONObject(ctx.assets.open("sprachen/$neu.json").bufferedReader().use { it.readText() })
            j.keys().asSequence().associateWith { j.getString(it) }
        }
        aktiv = neu
        TelriseSipService.instanz?.neuBeschriften()
    }

    fun waehlen(ctx: Context, kuerzel: String) {
        if (Build.VERSION.SDK_INT >= 33)
            ctx.getSystemService(LocaleManager::class.java).applicationLocales =
                if (kuerzel.isEmpty()) LocaleList.getEmptyLocaleList() else LocaleList.forLanguageTags(kuerzel)
        else Settings(ctx).sprache = kuerzel
        laden(ctx)
    }
}

class TelriseApp : Application() {
    override fun onCreate() {
        super.onCreate()
        Sprache.laden(this)
    }

    /** Sprache des Geräts oder der App in den Android-Einstellungen geändert */
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        Sprache.laden(this)
    }
}
