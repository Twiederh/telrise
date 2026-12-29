package org.telrise.softphone

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** Anfragen an telrise unter /client/v1/ (wie ClientAPI in der Windows-App). Nur im Hintergrund aufrufen. */
object TelriseApi {

    class Result(val ok: Boolean, val json: JSONObject?, val error: String)

    /** Einstellungen für die App: Gateway, Konto, Passwort des Mobilgeräts. */
    fun info(s: Settings): Result = get(s, infoPfad(s))

    /** Antwortet telrise unter dieser https-Adresse diesem Gerät? Nur dort gefragt, ohne Ausweichweg über das Gateway. */
    fun antwortet(s: Settings, adresse: String): Boolean = adresse.startsWith("https://", ignoreCase = true) &&
        request(s, "GET", infoPfad(s), null, 10_000, nur = adresse.trimEnd('/')).ok

    private fun infoPfad(s: Settings): String {
        val query = "ext=" + enc(s.extension) +
            (if (s.deviceLabel.isNotEmpty()) "&device=" + enc(s.deviceLabel) else "") +
            "&tls=1" + // TLS zum Gateway; auch von unterwegs ohne VPN
            "&follow=1" // Nummer in telrise geändert: die des Geräts übernehmen
        return "/client/v1/info?$query"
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
    fun chat(s: Settings, seit: Int): Result = get(s, "/client/v1/chat?ext=" + enc(s.extension) + "&seit=$seit&adressen=1&gruppen=1")

    fun chatSenden(s: Settings, an: String, text: String): Result =
        post(s, "/client/v1/chat", JSONObject().put("ext", s.extension).put("an", an).put("text", text)
            .put("device", s.deviceLabel))

    fun chatGelesen(s: Settings, mit: String, bis: Int): Result =
        post(s, "/client/v1/chat/gelesen", JSONObject().put("ext", s.extension).put("mit", mit).put("bis", bis))

    /** aktion: papierkorb, zurueck, endgueltig; nur für die eigene Nummer */
    fun chatLoeschen(s: Settings, mit: String, aktion: String, bis: Int): Result =
        post(s, "/client/v1/chat/loeschen",
            JSONObject().put("ext", s.extension).put("mit", mit).put("aktion", aktion).put("bis", bis))

    /** Gruppe anlegen (id null), ändern oder verlassen */
    fun chatGruppe(s: Settings, id: String?, name: String, mitglieder: List<String>): Result =
        post(s, "/client/v1/chat/gruppe", JSONObject().put("ext", s.extension).put("name", name)
            .put("mitglieder", org.json.JSONArray(mitglieder)).apply { if (id != null) put("id", id) })

    fun chatGruppeVerlassen(s: Settings, id: String): Result =
        post(s, "/client/v1/chat/gruppe", JSONObject().put("ext", s.extension).put("id", id).put("verlassen", true))

    fun chatZiele(s: Settings): Result = get(s, "/client/v1/chat/ziele?ext=" + enc(s.extension))

    // ---- Besetztanzeige „Kollegen“ ----
    fun praesenz(s: Settings): Result = get(s, "/client/v1/praesenz?ext=" + enc(s.extension))
    /** Long-Poll nur für den Stand der Besetztanzeige (liest, verbraucht keine Ereignisse) */
    fun praesenzWarten(s: Settings, since: Long, wait: Int, stand: Int): Result =
        get(s, "/client/v1/events?ext=" + enc(s.extension) + "&since=$since&wait=$wait&praesenz=$stand", (wait + 15) * 1000)
    fun unsichtbar(s: Settings, an: Boolean): Result = request(s, "PUT", "/client/v1/praesenz/unsichtbar",
        JSONObject().put("ext", s.extension).put("an", an), 10_000)
    fun auswahl(s: Settings, aus: List<String>, reihenfolge: List<String>): Result =
        request(s, "PUT", "/client/v1/praesenz/auswahl", JSONObject().put("ext", s.extension)
            .put("aus", JSONArray(aus)).put("reihenfolge", JSONArray(reihenfolge)), 10_000)
    /** werte: nummer + gruppe (leer = keine), gruppe + name (leer = auflösen) oder gruppen (Reihenfolge) */
    fun kontaktgruppe(s: Settings, werte: JSONObject): Result =
        request(s, "PUT", "/client/v1/praesenz/gruppe", werte.put("ext", s.extension), 10_000)

    // ---- Rufumleitung (Umleitung.kt) ----
    fun umleitung(s: Settings): Result = get(s, "/client/v1/umleitung?ext=" + enc(s.extension))
    fun umleiten(s: Settings, feld: String, wert: Any): Result = request(s, "PUT", "/client/v1/umleitung", JSONObject()
        .put("ext", s.extension).put("device", s.deviceLabel).put(feld, wert).put("sprache", Sprache.aktiv), 10_000)

    // ---- Voicemail und Aufnahmen ----
    fun voicemail(s: Settings): Result = get(s, "/client/v1/voicemail?ext=" + enc(s.extension))
    fun voicemailGehoert(s: Settings, pfad: String, gehoert: Boolean): Result =
        post(s, "/client/v1/voicemail/$pfad", JSONObject().put("ext", s.extension).put("heard", gehoert))
    fun recordings(s: Settings): Result = get(s, "/client/v1/recordings?ext=" + enc(s.extension))
    /** pfad: voicemail/<box>/<ordner>/<datei> oder recordings/<id> */
    fun loeschen(s: Settings, pfad: String): Result =
        request(s, "DELETE", "/client/v1/$pfad?ext=" + enc(s.extension), null, 10_000)
    fun audio(s: Settings, pfad: String, ziel: File): Result =
        request(s, "GET", "/client/v1/$pfad/audio?ext=" + enc(s.extension), null, 60_000, ziel)

    /** MP4 einer Videonachricht */
    fun video(s: Settings, pfad: String, ziel: File): Result =
        request(s, "GET", "/client/v1/$pfad/video?ext=" + enc(s.extension), null, 60_000, ziel)

    fun klingelton(s: Settings, ziel: File): Result =
        request(s, "GET", "/client/v1/klingelton?ext=" + enc(s.extension), null, 60_000, ziel)

    // ---- Aufnahme im Gespräch ----
    fun calls(s: Settings): Result = get(s, "/client/v1/calls?ext=" + enc(s.extension))
    fun aufnehmen(s: Settings, id: String, an: Boolean): Result =
        post(s, "/client/v1/calls/" + enc(id), JSONObject().put("ext", s.extension).put("on", an))

    fun enc(v: String): String = URLEncoder.encode(v, "UTF-8").replace("+", "%20")

    // ---- Wege ----
    /** Zuletzt ging es über den Namen des Gateways (unterwegs, dort ist nur /client/v1/ frei) */
    @Volatile private var ueberGateway = false
    /** Am Zweitserver angemeldet, bzw. Hauptserver ausgefallen (dann den Zweitserver zuerst fragen) */
    @Volatile private var zweitDa = false
    @Volatile private var zweitZuerst = false

    fun zweitserver(angemeldet: Boolean, zuerst: Boolean) { zweitDa = angemeldet; zweitZuerst = zuerst }

    /** Neuer Server eingetragen: den gemerkten Weg über das alte Gateway vergessen */
    fun wegVergessen() { ueberGateway = false; zweitDa = false; zweitZuerst = false }

    fun baseUrl(s: Settings): String {
        var b = s.telriseUrl.trim().trimEnd('/')
        if (b.isNotEmpty() && !b.startsWith("http", ignoreCase = true)) b = "https://$b"
        return b
    }

    private fun wege(s: Settings): List<String> {
        val base = baseUrl(s)
        val gw = s.gatewayHost.trim()
        val name = gw.any { it.isLetter() }
        val alt = if (name && !URL(base).host.equals(gw, ignoreCase = true)) "https://$gw" else null
        val out = listOfNotNull(base, alt).toMutableList()
        if (alt != null && ueberGateway) out.reverse()
        // Nur solange die App am Zweitserver angemeldet ist: Seine Adresse ist eine private, in einem fremden Netz
        // antwortete dort jemand anders und bekäme den App-Schlüssel
        val z = s.zweitserver?.web?.trimEnd('/')?.takeIf { zweitDa && it.isNotEmpty() && it != base }
        if (z != null) out.add(if (zweitZuerst) 0 else out.size, z)
        return out
    }

    /** http nur zu einer privaten IPv4-Adresse: sonst ginge der App-Schlüssel unverschlüsselt durchs Internet */
    private fun erlaubt(base: String): Boolean {
        if (base.startsWith("https://", ignoreCase = true)) return true
        val o = URL(base).host.split('.').map { it.toIntOrNull() ?: return false }
        return o.size == 4 && (o[0] == 10 || o[0] == 127 || (o[0] == 192 && o[1] == 168) || (o[0] == 172 && o[1] in 16..31))
    }

    private fun get(s: Settings, path: String, readTimeout: Int = 10_000): Result =
        request(s, "GET", path, null, readTimeout)

    private fun post(s: Settings, path: String, body: JSONObject): Result =
        request(s, "POST", path, body, 10_000)

    private fun request(s: Settings, method: String, path: String, body: JSONObject?, readTimeout: Int,
                        ziel: File? = null, nur: String? = null): Result {
        if (baseUrl(s).isEmpty()) return Result(false, null, L("telrise-Adresse fehlt"))
        val wege = if (nur != null) listOf(nur) else try { wege(s) } catch (e: Exception) { return Result(false, null, L("telrise-Adresse ungültig")) }
        // telrise prüft bei jeder Anfrage, dass die Nummer zu diesem Gerät gehört: Gerätename immer mitschicken
        val geraet = s.deviceLabel
        val pfad = if (geraet.isEmpty() || !path.startsWith("/client/v1/") || path.contains("?device=") || path.contains("&device=")) path
            else path + (if (path.contains('?')) "&" else "?") + "device=" + enc(geraet)
        val geheim = s.geraeteGeheimnis
        var erster = ""
        for ((i, base) in wege.withIndex()) {
            if (!erlaubt(base)) {
                if (erster.isEmpty()) erster = L("Über http geht nur eine private IP-Adresse, z. B. http://192.168.10.10:8080")
                continue
            }
            var verbunden = false
            try {
                val conn = URL(base + pfad).openConnection() as HttpURLConnection
                try {
                    conn.requestMethod = method
                    conn.instanceFollowRedirects = false
                    conn.connectTimeout = if (i + 1 < wege.size) 5_000 else 10_000
                    conn.readTimeout = readTimeout
                    conn.setRequestProperty("Authorization", "Bearer " + s.appToken)
                    if (geheim.isNotEmpty()) conn.setRequestProperty("X-Telrise-Geheim", geheim)
                    conn.setRequestProperty("Accept", if (ziel == null) "application/json" else "*/*")
                    conn.setRequestProperty("User-Agent", "Telrise Softphone (Android)")
                    if (body != null) {
                        conn.doOutput = true
                        conn.setRequestProperty("Content-Type", "application/json")
                    }
                    conn.connect()
                    verbunden = true
                    if (body != null) conn.outputStream.use { it.write(body.toString().toByteArray()) }
                    val code = conn.responseCode
                    if (wege.size > 1 && base != s.zweitserver?.web?.trimEnd('/')) ueberGateway = base != baseUrl(s)
                    if (code == 200 && ziel != null) {
                        val teil = File(ziel.path + ".teil")
                        conn.inputStream.use { e -> teil.outputStream().use { e.copyTo(it) } }
                        return if (teil.renameTo(ziel)) Result(true, null, "") else Result(false, null, L("Datei nicht gespeichert"))
                    }
                    val stream = if (code < 400) conn.inputStream else conn.errorStream
                    val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
                    val json = try { JSONObject(text) } catch (e: Exception) { null }
                    if (code == 200 && json != null && json.optBoolean("ok", false)) return Result(true, json, "")
                    val msg = json?.optString("error")?.takeIf { it.isNotEmpty() }   // Meldung des Servers, deutsch
                        ?: if (code == 401) N("App-Schlüssel falsch") else "HTTP $code"
                    return Result(false, json, "telrise: " + L(msg))
                } finally {
                    conn.disconnect()
                }
            } catch (e: Exception) {
                // Nur wenn keine Verbindung zustande kam, den nächsten Weg nehmen (sonst ginge z. B. eine Nachricht doppelt)
                if (erster.isEmpty()) erster = L("telrise nicht erreichbar: {0}", e.javaClass.simpleName)
                if (verbunden) return Result(false, null, erster)
            }
        }
        return Result(false, null, erster)
    }
}
