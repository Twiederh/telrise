package org.telrise.softphone

import android.content.Context
import java.util.UUID

/**
 * Einstellungen der App (SharedPreferences). Wie die Windows-App: nur telrise-Adresse, App-Schlüssel,
 * Nebenstelle und Gerätename sind Handeingabe; Gateway, Konto und Passwort holt die App von telrise.
 *
 * Hinweis: Passwort und App-Schlüssel liegen im Klartext in den Preferences (nur für diese App lesbar).
 * Unter Windows sind sie mit DPAPI verschlüsselt; für Android ist das noch offen.
 */
class Settings(ctx: Context) {
    private val prefs = ctx.getSharedPreferences("telrise", Context.MODE_PRIVATE)

    private fun str(key: String): String = prefs.getString(key, "") ?: ""
    private fun put(key: String, value: String) = prefs.edit().putString(key, value).apply()

    // Handeingabe
    var telriseUrl: String
        get() = str("telriseUrl")
        set(v) = put("telriseUrl", v.trim())
    var appToken: String
        get() = str("appToken")
        set(v) = put("appToken", v.trim())
    var extension: String
        get() = str("extension")
        set(v) = put("extension", v.trim())
    var deviceLabel: String
        get() = str("deviceLabel")
        set(v) = put("deviceLabel", v.trim())

    // von telrise (client/v1/info)
    var cmeHost: String
        get() = str("cmeHost")
        set(v) = put("cmeHost", v)
    /** IP der CME: From beim Übernehmen (sonst ordnet die CME das Gespräch keiner Shared Line zu). */
    var cmeIp: String
        get() = str("cmeIp")
        set(v) = put("cmeIp", v)
    /** FCM-Token, der zuletzt an telrise gemeldet wurde (für Mitteilungen „Übernehmen“). */
    var fcmTokenSent: String
        get() = str("fcmTokenSent")
        set(v) = put("fcmTokenSent", v)
    var gatewayHost: String
        get() = str("gatewayHost")
        set(v) = put("gatewayHost", v)
    var gatewayPort: Int
        get() = prefs.getInt("gatewayPort", 5062)
        set(v) = prefs.edit().putInt("gatewayPort", v).apply()
    var transport: String
        get() = str("transport").ifEmpty { "tcp" }
        set(v) = put("transport", v)
    var authUser: String
        get() = str("authUser")
        set(v) = put("authUser", v)
    var password: String
        get() = str("password")
        set(v) = put("password", v)
    var voicemail: String
        get() = str("voicemail")
        set(v) = put("voicemail", v)
    /** FCM-Token dieses Geräts; wird als Contact-Parameter an Kamailio gemeldet (pn-prid). */
    var fcmToken: String
        get() = str("fcmToken")
        set(v) = put("fcmToken", v)

    /** Gewählte Sprache vor Android 13 (danach führt sie das System), leer = wie das System */
    var sprache: String
        get() = str("sprache")
        set(v) = put("sprache", v)
    var provisioningStatus: String
        get() = str("provisioningStatus")
        set(v) = put("provisioningStatus", v)

    /** Geheimnis dieses Geräts gegenüber telrise (bindet das Gerät an diese App); ein QR-Code bringt ein neues mit */
    var geraeteGeheimnis: String
        get() {
            val da = str("geraeteGeheimnis")
            if (da.isNotEmpty()) return da
            val b = ByteArray(32).also { java.security.SecureRandom().nextBytes(it) }
            return b.joinToString("") { "%02x".format(it) }.also { put("geraeteGeheimnis", it) }
        }
        set(v) = put("geraeteGeheimnis", v)

    /** Feste Geräte-ID (+sip.instance), damit Kamailio die vorige Anmeldung dieses Geräts ersetzt. */
    val sipInstance: String
        get() {
            val existing = str("sipInstance")
            if (existing.isNotEmpty()) return existing
            val fresh = UUID.randomUUID().toString()
            put("sipInstance", fresh)
            return fresh
        }

    /** Zweiter Server der Anlage (Redundanz): "host|port|domain|web", leer = keiner */
    var zweitserver: Zweitserver?
        get() = str("zweitserver").split('|').takeIf { it.size == 4 && it[0].isNotEmpty() }
            ?.let { Zweitserver(it[0], it[1].toIntOrNull() ?: 5062, it[2], it[3]) }
        set(v) = put("zweitserver", v?.let { "${it.host}|${it.port}|${it.domain}|${it.web}" } ?: "")
    /** Rand-Proxys: dieselbe Anlage, wenn das Gateway nicht antwortet (gleicher Port, Zertifikat des Gateways) */
    var ausweich: List<String>
        get() = str("ausweich").split(',').filter { it.isNotEmpty() }
        set(v) = put("ausweich", v.joinToString(","))
    /** Vom Administrator: Aufnehmen in den Softphones erlaubt */
    var aufnahmeErlaubt: Boolean
        get() = prefs.getBoolean("aufnahmeErlaubt", true)
        set(v) = prefs.edit().putBoolean("aufnahmeErlaubt", v).apply()
    /** Code „gehaltene Gespräche zusammenschalten“ der Anlage; leer = gibt es nicht */
    var konferenzCode: String
        get() = str("konferenzCode")
        set(v) = put("konferenzCode", v)

    /** Kennung des in Telrise gewählten Klingeltons; leer = Ton des Telefons */
    var klingelton: String
        get() = str("klingelton")
        set(v) = put("klingelton", v)

    // eigene Einstellungen
    var anzeigename: String
        get() = str("anzeigename")
        set(v) = put("anzeigename", v.filter { it != '"' && it != ';' && it != '<' && it != '>' }.trim())
    var video: Boolean
        get() = prefs.getBoolean("video", true)
        set(v) = prefs.edit().putBoolean("video", v).apply()
    /** Interne Gespräche auf diesem Gerät aufnehmen (externe nimmt die Anlage auf) */
    var lokaleAufnahme: Boolean
        get() = prefs.getBoolean("lokaleAufnahme", true)
        set(v) = prefs.edit().putBoolean("lokaleAufnahme", v).apply()
    /** Namen der Anrufer aus den Kontakten des Geräts */
    var kontakte: Boolean
        get() = prefs.getBoolean("kontakte", false)
        set(v) = prefs.edit().putBoolean("kontakte", v).apply()
    fun codecAn(name: String) = prefs.getBoolean("codec_$name", true)
    fun setCodec(name: String, an: Boolean) = prefs.edit().putBoolean("codec_$name", an).apply()

    /** „Nicht stören“: Konto ohne Anmeldung, Kamailio stellt diesem Gerät nichts zu (weder Push noch INVITE). */
    /** Kurzer Ton bei einer neuen Nachricht, wenn die Unterhaltung gerade offen ist */
    var chatTon: Boolean
        get() = prefs.getBoolean("chatTon", true)
        set(v) = prefs.edit().putBoolean("chatTon", v).apply()

    var doNotDisturb: Boolean
        get() = prefs.getBoolean("doNotDisturb", false)
        set(v) = prefs.edit().putBoolean("doNotDisturb", v).apply()

    val hasTelrise: Boolean get() = telriseUrl.isNotBlank() && appToken.isNotBlank()

    val isConfigured: Boolean
        get() = extension.isNotBlank() && password.isNotBlank() && cmeHost.isNotBlank() && gatewayHost.isNotBlank()

    /** Name des Pools bei der CME: MOB + Ziffern der Nebenstelle (wie bei iPhone und Windows). */
    val mobilePoolName: String
        get() = "MOB" + extension.filter { it.isDigit() }

    /** Codecs in der Reihenfolge, wie die anderen Apps sie anbieten; alle abgeschaltet gilt wie alle an. */
    val codecList: String
        get() = CODECS.filter { codecAn(it.first) }.ifEmpty { CODECS }.joinToString(",") { it.second }

    data class Zweitserver(val host: String, val port: Int, val domain: String, val web: String)

    companion object {
        val CODECS = listOf("G722" to "G722/16000/1", "PCMA" to "PCMA/8000/1", "PCMU" to "PCMU/8000/1",
            "opus" to "opus/48000/1")
        val CODEC_NAMEN = mapOf("G722" to "G.722 (HD)", "PCMA" to "G.711 A-law", "PCMU" to "G.711 µ-law", "opus" to "Opus")
    }
}
