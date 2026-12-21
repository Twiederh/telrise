package org.telrise.softphone

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** Anfragen an telrise unter /client/v1/ (wie ClientAPI in der Windows-App). Nur im Hintergrund aufrufen. */
object TelriseApi {

    class Result(val ok: Boolean, val json: JSONObject?, val error: String)

    /** Einstellungen für die App: Gateway, Konto, Passwort des Mobilgeräts. */
    fun info(s: Settings): Result {
        val query = "ext=" + enc(s.extension) +
            (if (s.deviceLabel.isNotEmpty()) "&device=" + enc(s.deviceLabel) else "") +
            "&tls=1" + // TLS zum Gateway; auch von unterwegs ohne VPN
            "&follow=1" // Nummer in telrise geändert: die des Geräts übernehmen
        return get(s, "/client/v1/info?$query")
    }

    /** FCM-Token an telrise: dorthin gehen die Mitteilungen „gehalten → übernehmen“. */
    fun pushToken(s: Settings, token: String): Result =
        post(s, "/client/v1/push", JSONObject().put("device", s.deviceLabel).put("fcm", token))

    /** Eigenes Halten melden; telrise schickt den anderen Apps der Nummer „Übernehmen“. */
    fun reportHeld(s: Settings, held: Boolean, callId: String, localTag: String, remoteTag: String,
                   remoteUri: String, remoteName: String): Result =
        post(s, "/client/v1/held", JSONObject().put("device", s.deviceLabel).put("held", if (held) "1" else "0")
            .put("callId", callId).put("localTag", localTag).put("remoteTag", remoteTag)
            .put("remoteURI", remoteUri).put("remoteName", remoteName))

    /** Long-Poll auf Ereignisse der Nebenstelle (held, heldEnd, lobby, chat). */
    fun events(s: Settings, since: Long, wait: Int): Result =
        get(s, "/client/v1/events?ext=" + enc(s.extension) + "&since=$since&wait=$wait", (wait + 15) * 1000)

    /** Chat: Nachrichten seit einem Stand (seitenweise), senden, gelesen melden, mögliche Empfänger */
    fun chat(s: Settings, seit: Int): Result = get(s, "/client/v1/chat?ext=" + enc(s.extension) + "&seit=$seit&adressen=1")

    fun chatSenden(s: Settings, an: String, text: String): Result =
        post(s, "/client/v1/chat", JSONObject().put("ext", s.extension).put("an", an).put("text", text)
            .put("device", s.deviceLabel))

    fun chatGelesen(s: Settings, mit: String, bis: Int): Result =
        post(s, "/client/v1/chat/gelesen", JSONObject().put("ext", s.extension).put("mit", mit).put("bis", bis))

    /** aktion: papierkorb, zurueck, endgueltig; nur für die eigene Nummer */
    fun chatLoeschen(s: Settings, mit: String, aktion: String, bis: Int): Result =
        post(s, "/client/v1/chat/loeschen",
            JSONObject().put("ext", s.extension).put("mit", mit).put("aktion", aktion).put("bis", bis))

    fun chatZiele(s: Settings): Result = get(s, "/client/v1/chat/ziele?ext=" + enc(s.extension))

    private fun enc(v: String): String = URLEncoder.encode(v, "UTF-8")

    private fun baseUrl(s: Settings): String {
        var b = s.telriseUrl.trim().trimEnd('/')
        if (b.isNotEmpty() && !b.startsWith("http", ignoreCase = true)) b = "https://$b"
        return b
    }

    private fun get(s: Settings, path: String, readTimeout: Int = 10_000): Result =
        request(s, "GET", path, null, readTimeout)

    private fun post(s: Settings, path: String, body: JSONObject): Result =
        request(s, "POST", path, body, 10_000)

    private fun request(s: Settings, method: String, path: String, body: JSONObject?, readTimeout: Int): Result {
        val base = baseUrl(s)
        if (base.isEmpty()) return Result(false, null, "telrise-Adresse fehlt")
        return try {
            val conn = URL(base + path).openConnection() as HttpURLConnection
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = readTimeout
            conn.setRequestProperty("Authorization", "Bearer " + s.appToken)
            conn.setRequestProperty("X-Telrise-Geheim", s.geraeteGeheimnis)
            conn.setRequestProperty("Accept", "application/json")
            conn.setRequestProperty("User-Agent", "Telrise Softphone (Android)")
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = conn.responseCode
            val stream = if (code < 400) conn.inputStream else conn.errorStream
            val body = stream?.bufferedReader()?.use { it.readText() } ?: ""
            conn.disconnect()
            val json = try { JSONObject(body) } catch (e: Exception) { null }
            if (code == 200 && json != null && json.optBoolean("ok", false)) {
                Result(true, json, "")
            } else {
                val msg = json?.optString("error")?.takeIf { it.isNotEmpty() } ?: "HTTP $code"
                Result(false, json, "telrise: $msg")
            }
        } catch (e: Exception) {
            Result(false, null, "telrise nicht erreichbar: ${e.javaClass.simpleName}")
        }
    }
}
