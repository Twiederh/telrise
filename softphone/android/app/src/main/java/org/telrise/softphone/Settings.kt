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

    /** Codecs in der Reihenfolge, wie die anderen Apps sie anbieten. */
    val codecList: String = "G722/16000/1,PCMA/8000/1,PCMU/8000/1,opus/48000/1"
}
