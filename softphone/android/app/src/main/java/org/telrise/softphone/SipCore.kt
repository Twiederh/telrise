package org.telrise.softphone

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import org.telrise.softphone.sip.TelriseSipNative
import java.io.File
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * SIP-Kern der App: startet baresip über telrisesip (JNI), hält Konto und Gespräche und verteilt die Ereignisse
 * auf dem Hauptthread. Aufrufe, die im baresip-Thread blockieren könnten, laufen auf [bg].
 */
object SipCore {

    class Call(val id: String, val peer: String, val incoming: Boolean) {
        var state: String = if (incoming) N("Eingehend") else N("Wählt")
        var established = false
        var held = false
        var muted = false
        /** Hier angenommen (die Verbindung steht vielleicht noch nicht) */
        var angenommen = false
        /** Hier aufgelegt oder abgelehnt, nicht von der Gegenseite beendet */
        var aufgelegt = false
        /** Anzeigename aus dem Anruf (bzw. vom haltenden Gerät), leer = keiner */
        var name = ""
        /** Bits von nativeCallVideo: 1 Video-Kanal da, 2 Video läuft, 4 eigenes Bild geht hinaus */
        var video = 0
        val videoLaeuft: Boolean get() = video and 2 != 0
        val sendetVideo: Boolean get() = video and 4 != 0
        /** "codec=G722/16000 menc=srtp vcodec=H264" */
        var info = ""
        /** PIN der Konferenz aus „Nummer,,PIN“: nach dem Verbinden als Töne senden */
        var nachwahl = ""
        /** Lokale Aufnahme läuft in diese Datei */
        var datei: File? = null
        /** Beginn des Gesprächs (Annahme), für die Dauer in der Anzeige */
        var startedAt = 0L
        val created = System.currentTimeMillis()
    }

    /** Gehaltenes Gespräch eines anderen Geräts der Nummer, das sich übernehmen lässt. */
    data class Held(val callId: String, val localTag: String, val remoteTag: String, val remoteUri: String,
                    val remoteName: String, val holder: String) {
        val title: String get() = remoteName.ifEmpty { CallNotification.displayName(remoteUri) }
    }

    /** Firebase-Projekt (keine Geheimnis-Angabe, steht in google-services.json). */
    const val FCM_PROJECT = "softphone-3f8d8"
    private val DND = N("Nicht stören – abgemeldet") to ""

    private val main = Handler(Looper.getMainLooper())
    private val bg: ExecutorService = Executors.newSingleThreadExecutor()
    private lateinit var appContext: Context

    @Volatile
    private var started = false
    @Volatile
    private var accountActive = false
    /** Parameter des aktiven Kontos; gleich = nicht neu anlegen (das beendet laufende Gespräche). */
    private var accountKey: String? = null
    /** Kontoänderung während eines Gesprächs: nach dem letzten Gespräch nachholen. */
    @Volatile
    private var applyPending = false
    /**
     * „Nicht stören“ eingeschaltet, ohne angemeldet zu sein: erst anmelden, dann abmelden. Sonst bliebe eine frühere
     * Anmeldung bei Kamailio stehen, und das Gerät klingelte per Push weiter.
     */
    @Volatile
    private var signOffPending = false

    /** Gesprächsliste, Anzeige und Protokoll: nur auf dem Hauptthread verändern. */
    val calls = LinkedHashMap<String, Call>()
    /** Gehaltene Gespräche anderer Geräte (Hauptthread). */
    val held = LinkedHashMap<String, Held>()
    val log = ArrayDeque<String>()
    /** Zustand der Anmeldung: deutscher Text und Wert, übersetzt beim Anzeigen */
    var regStand = N("Nicht angemeldet") to ""
        private set
    val regText: String get() = L(regStand.first, regStand.second)
    var regOk = false
        private set

    /** letzte Anmeldung am Hauptserver gescheitert (Hauptthread) */
    var regFehler = false
        private set

    /** Bildgröße (Breite zu Höhe) der Gegenstelle und der eigenen Kamera, für die Anzeige */
    var bildVerhaeltnis by androidx.compose.runtime.mutableFloatStateOf(16f / 9)
        private set
    var vorschauVerhaeltnis by androidx.compose.runtime.mutableFloatStateOf(9f / 16)
        private set
    var kameraVorn = true
        private set

    /** Aufnahme-Knopf: null = nicht möglich, sonst läuft/läuft nicht */
    var aufnahme: Boolean? = null
        private set
    private var aufnahmeServer: String? = null         // Kennung beim telrise-recorder, sonst Aufnahme in der App
    private var aufnahmeBeschaeftigt = false

    /** Wird auf dem Hauptthread aufgerufen, wenn sich etwas geändert hat. */
    var onChange: (() -> Unit)? = null

    /** „Nicht stören“ (Hauptthread) */
    var doNotDisturb = false
        private set

    /** Zähler für die Oberfläche (Compose liest ihn und zeichnet bei jeder Änderung neu). */
    val version = androidx.compose.runtime.mutableIntStateOf(0)

    /** Lautsprecher an (Hauptthread) */
    var speakerOn = false
        private set

    private val listener = object : TelriseSipNative.Listener {
        override fun onEvent(ev: Int, callId: String?, peer: String?, text: String?) {
            main.post { this@SipCore.onEvent(ev, callId, peer, text) }
        }
        override fun onCamera(on: Boolean, dev: String?) = Kamera.zustand(on, dev.orEmpty())
        override fun onVideoSize(remote: Boolean, w: Int, h: Int) {
            main.post {
                val v = if (w > 0 && h > 0) w.toFloat() / h else return@post
                if (remote) bildVerhaeltnis = v else vorschauVerhaeltnis = v
            }
        }
    }

    /** Aufruf der C-Schicht außerhalb des Hauptthreads */
    fun imHintergrund(f: () -> Unit) = bg.execute { if (started) f() }

    fun zustandGeaendert() = notifyChange()

    fun init(ctx: Context) {
        appContext = ctx.applicationContext
        doNotDisturb = Settings(appContext).doNotDisturb
        Chat.init(appContext)
        Kamera.init(appContext)
        Kollegen.init(appContext)
        Medien.init(appContext)
        Wege.init(appContext)
        Telekom.init(appContext)
    }

    /** Startet baresip (falls nötig), holt die Einstellungen von telrise und meldet das Konto an. */
    fun startAsync() {
        bg.execute {
            startIfNeeded()
            provisionOrApply()
        }
    }

    /**
     * „Nicht stören“ umschalten: meldet das Gerät bei Kamailio ab, es klingelt nicht mehr. Selbst anrufen und
     * Gehaltenes übernehmen geht weiter. Während eines Gesprächs wird das Konto erst danach umgestellt.
     */
    fun switchDoNotDisturb(on: Boolean) {
        if (on == doNotDisturb) return
        doNotDisturb = on
        Settings(appContext).doNotDisturb = on
        signOffPending = on && !regOk
        if (on) held.keys.toList().forEach { dismissHeld(it) }
        post(if (on) L("Nicht stören an – Gerät wird abgemeldet") else L("Nicht stören aus – Gerät wird angemeldet"))
        notifyChange()
        bg.execute {
            if (on && started && accountActive && TelriseSipNative.nativeCallCount() > 0) TelriseSipNative.nativeUnregister()
            startIfNeeded()
            applyAccount()
        }
    }

    /**
     * Anruf-Push: nur die Anmeldung auffrischen, damit Kamailio das INVITE zustellt.
     * Kein Abruf bei telrise und kein neues Konto, sonst bricht ein schon klingelnder Anruf ab.
     */
    fun wake() {
        if (Settings(appContext).doNotDisturb) return
        bg.execute {
            startIfNeeded()
            if (accountActive) {
                // Nach dem Schlafen ist die Verbindung der Anmeldung oft tot, ohne dass es jemand merkt: frische nehmen
                if (TelriseSipNative.nativeCallCount() > 0) TelriseSipNative.nativeRegister()
                else TelriseSipNative.nativeNetworkChanged()
                main.post { Wege.wegPruefen() }
            } else {
                provisionOrApply()
            }
        }
    }

    /** Verbindungen neu aufbauen und neu anmelden (Hauptthread) */
    fun neuVerbinden() {
        Wege.zweitVergessen()
        bg.execute {
            if (started && accountActive) TelriseSipNative.nativeNetworkChanged()
        }
        Wege.wegPruefen()
        notifyChange()
    }

    private var neuerVersuch = 0
    private val erneut = Runnable {
        if (calls.isEmpty() && regFehler) {
            post(L("Erneuter Anmeldeversuch (Verbindungsfehler)"))
            if (Wege.zweitAktiv) bg.execute { TelriseSipNative.nativeRegister() } else neuVerbinden()
        }
    }

    private fun startIfNeeded() {
        if (started) return
        val cacert = copyCaCert()
        val err = TelriseSipNative.nativeStart(
            "Telrise Softphone (Android)", config(cacert),
            "g711,libg722,opus,srtp,opensles", listener
        )
        if (err != 0) {
            post(L("baresip startet nicht (Fehler {0})", err))
            return
        }
        started = true
        TelriseSipNative.nativeSetTrace(true)
        TelriseSipNative.nativeSetInstance(Settings(appContext).sipInstance)
        post(L("baresip gestartet"))
    }

    private fun copyCaCert(): String? = try {
        val file = File(appContext.filesDir, "cacert.pem")
        appContext.assets.open("cacert.pem").use { input ->
            file.outputStream().use { input.copyTo(it) }
        }
        file.absolutePath
    } catch (e: Exception) {
        post(L("Wurzelzertifikate fehlen: {0}", e.message))
        null
    }

    private fun config(cacert: String?): String {
        val sb = StringBuilder()
        sb.append("sip_listen 0.0.0.0:0\nfilter_registrar udp,tcp,tls\n")
        sb.append("sip_transports tcp,tls\n")   // kein UDP, wie bei den anderen Apps
        sb.append("net_af ipv4\n")              // Gateway und CME sind IPv4
        sb.append("dns_getaddrinfo yes\n")
        sb.append("audio_player opensles,default\n")
        sb.append("audio_source opensles,default\n")
        sb.append("audio_alert opensles,default\n")
        sb.append("rtp_ports 30000-30999\n")
        sb.append("rtp_timeout 60\n")
        sb.append("opus_bitrate 32000\n")
        sb.append("opus_stereo no\n")
        sb.append("opus_sprop_stereo no\n")
        // Video (telrisevideo_android.c): Kamera öffnet die App, H.264 und H.265 über die Codecs des Geräts
        sb.append("video_source telrisecam,\nvideo_display telrisedisp,app\n")
        sb.append("video_size 1280x720\nvideo_fps 30\nvideo_bitrate 1500000\nvidenc_format nv12\n")
        if (cacert != null) {
            sb.append("sip_cafile $cacert\n")
            sb.append("sip_verify_server yes\n")
        } else {
            sb.append("sip_verify_server yes\n")
        }
        return sb.toString()
    }

    private fun provisionOrApply() {
        val s = Settings(appContext)
        if (s.hasTelrise && s.extension.isNotBlank()) {
            val r = TelriseApi.info(s)
            if (r.ok && r.json != null) {
                applyInfo(s, r.json)
                // Noch mit http://<IP> eingerichtet: auf die https-Adresse der Anlage umstellen, sobald sie antwortet
                val alt = s.telriseUrl
                val neu = r.json.optString("web")
                if (neu.isNotEmpty() && alt.startsWith("http://", ignoreCase = true) && TelriseApi.antwortet(s, neu) &&
                    s.telriseUrl == alt) {
                    s.telriseUrl = neu
                    post(L("telrise-Adresse umgestellt auf {0}", neu))
                }
                s.provisioningStatus = if (s.password.isEmpty())
                    N("Gerät in telrise nicht als Mobilgerät angelegt (Tab Softphone → Mobilgeräte)")
                else N("Von telrise übernommen")
                post(L("telrise: Einstellungen übernommen, Gateway {0}:{1} {2}", s.gatewayHost, s.gatewayPort, s.transport))
            } else {
                s.provisioningStatus = r.error
                post(r.error)
            }
        }
        applyAccount()
        sendPushToken()
        startEventPoll()
    }

    /** FCM-Token an telrise melden (einmal je Token). Läuft im Hintergrund. */
    fun sendPushToken() {
        val s = Settings(appContext)
        val tok = s.fcmToken
        if (tok.isEmpty() || tok == s.fcmTokenSent || !s.hasTelrise || s.deviceLabel.isEmpty()) return
        val r = TelriseApi.pushToken(s, tok)
        if (r.ok) {
            s.fcmTokenSent = tok
            post(L("telrise: Push-Token gemeldet"))
        } else {
            post(L("Push-Token melden: {0}", r.error))
        }
    }

    @Volatile
    private var pollRunning = false

    /** Long-Poll /client/v1/events (wie Windows): „gehalten“ auf einem anderen Gerät der Nummer. */
    private fun startEventPoll() {
        if (pollRunning) return
        pollRunning = true
        Thread({
            var since = 0L
            var failures = 0
            while (true) {
                val s = Settings(appContext)
                if (!s.hasTelrise || s.extension.isEmpty()) {
                    Thread.sleep(5000)
                    continue
                }
                val r = TelriseApi.events(s, since, if (since > 0) 25 else 0)
                if (!r.ok || r.json == null) {
                    failures++
                    Thread.sleep(minOf(60_000L, 2000L * failures))
                    continue
                }
                failures = 0
                val last = r.json.optLong("last", since)
                if (since > 0) {
                    val arr = r.json.optJSONArray("events")
                    for (i in 0 until (arr?.length() ?: 0)) {
                        val e = arr!!.getJSONObject(i)
                        val m = HashMap<String, String>()
                        for (k in e.keys()) m[k] = e.optString(k)
                        main.post { onAppEvent(m) }
                    }
                }
                since = last
            }
        }, "telrise-events").apply { isDaemon = true }.start()
    }

    /** Ereignis von telrise (Long-Poll oder FCM), Hauptthread. Beide Wege dürfen dasselbe melden. */
    fun onAppEvent(e: Map<String, String>) {
        when (e["type"]) {
            "held" -> {
                if (doNotDisturb) return
                val h = Held(e["callId"].orEmpty(), e["localTag"].orEmpty(), e["remoteTag"].orEmpty(),
                    e["remoteURI"].orEmpty(), e["remoteName"].orEmpty(), e["holder"].orEmpty())
                if (h.callId.isEmpty() || !h.remoteUri.startsWith("sip")) return
                if (calls.containsKey(h.callId)) return           // eigenes Gespräch
                val me = Settings(appContext).deviceLabel
                if (me.isNotEmpty() && h.holder.equals(me, ignoreCase = true)) return
                val isNew = !held.containsKey(h.callId)
                held[h.callId] = h
                if (isNew) {
                    post(L("Gehalten auf {0}: {1}", h.holder.ifEmpty { L("anderem Gerät") }, h.remoteUri))
                    CallNotification.showHeld(appContext, h)
                }
            }
            "heldEnd" -> dismissHeld(e["callId"].orEmpty())
            "chat" -> Chat.laden()
            "lobby" -> CallNotification.showLobby(appContext, e["room"].orEmpty(), e["name"].orEmpty(), e["url"].orEmpty())
            "server" -> neuAbrufen()      // Einstellungen in telrise geändert
        }
        notifyChange()
    }

    /** Einstellungen neu holen; während eines Gesprächs erst danach (ein neues Konto bräche es ab) */
    private fun neuAbrufen() {
        if (calls.isEmpty()) startAsync() else main.postDelayed({ neuAbrufen() }, 5_000)
    }

    fun dismissHeld(callId: String) {
        held.remove(callId)
        CallNotification.cancelHeld(appContext, callId)
        notifyChange()
    }

    /**
     * Übernehmen wie ein Cisco-Telefon: INVITE an die Gegenstelle mit
     * "Replaces: <call-id>;to-tag=<Tag des haltenden Geräts>;from-tag=<Tag der CME>", From mit der CME-IP.
     */
    fun takeOver(h: Held) {
        dismissHeld(h.callId)
        if (!hasMicPermission(appContext)) {
            post(L("Mikrofon-Berechtigung fehlt – Übernehmen nicht möglich"))
            return
        }
        val s = Settings(appContext)
        val from = if (s.cmeIp.isNotEmpty()) "sip:${s.extension}@${s.cmeIp}" else null
        andereHalten()
        // Gegenüber mit Adresse (Webex): Video wieder anbieten, sonst geht das Bild beim Übernehmen verloren
        val video = s.video && Eingabe.istAdresse(CallNotification.displayName(h.remoteUri))
        val rep = "${h.callId};to-tag=${h.localTag};from-tag=${h.remoteTag}"
        post(L("Übernehme gehaltenes Gespräch {0}", h.remoteUri))
        bg.execute {
            startIfNeeded()
            if (!accountActive) provisionOrApply()
            val id = TelriseSipNative.nativeDial(h.remoteUri, from, rep, video)
            main.post {
                if (id == null) {
                    post(L("Übernehmen fehlgeschlagen"))
                } else {
                    calls[id] = Call(id, h.remoteUri, false).apply { state = N("Übernehme"); name = h.remoteName }
                    verfolgen()
                    setAudioMode(true)
                    notifyChange()
                }
            }
        }
    }

    private fun applyInfo(s: Settings, info: org.json.JSONObject) {
        // Nummer des Mobilgeräts in telrise geändert: übernehmen (Konto wird danach neu angelegt)
        info.optString("number").takeIf { it.isNotEmpty() && it != s.extension }?.let {
            post(L("telrise: Nummer geändert {0} → {1}", s.extension, it))
            s.extension = it
            main.post { held.clear(); notifyChange() }
        }
        info.optString("cme_host").takeIf { it.isNotEmpty() }?.let { s.cmeHost = it }
        info.optString("cme_ip").takeIf { it.isNotEmpty() }?.let { s.cmeIp = it }
        // Redundanz: Das Gateway ist einer der beiden (im Alltag der Hauptserver), der andere ist das Ausweichziel
        val server = info.optJSONArray("server")
        val beide = (0 until (server?.length() ?: 0)).map { server!!.getJSONObject(it) }
            .map { Settings.Zweitserver(it.optString("host"), it.optInt("port", 5062), it.optString("domain"), it.optString("web"),
                it.optBoolean("tls", false), it.optString("name"), it.optInt("tls_port", 5061)) }
        val gwHost = info.optJSONObject("gateway")?.optString("host").orEmpty()
        s.zweitserver = if (beide.size < 2) null else if (beide[1].host == gwHost) beide[0] else beide[1]
        // Die Domain (Realm) gehört zum Gateway, nicht zu dem Server, der hier geantwortet hat
        if (beide.size == 2) (beide.firstOrNull { it.host == gwHost } ?: beide[0]).domain.takeIf { it.isNotEmpty() }?.let { s.cmeHost = it }
        s.aufnahmeErlaubt = info.optJSONObject("recording")?.optBoolean("erlaubt", true) ?: true
        s.konferenzCode = info.optString("konferenz")
        Klingelton.abgleichen(appContext, s, info)
        info.optJSONObject("gateway")?.let { gw ->
            gw.optString("host").takeIf { it.isNotEmpty() }?.let {
                s.gatewayHost = it
                s.gatewayPort = gw.optInt("port", 5062)
                s.transport = gw.optString("transport", "tcp")
                val aus = gw.optJSONArray("ausweich")
                s.ausweich = if (s.transport == "tls") (0 until (aus?.length() ?: 0)).map { i -> aus!!.optString(i) } else emptyList()
            }
        }
        s.voicemail = info.optString("voicemail")
        val chat = info.optBoolean("chat", false)
        main.post { Chat.anAus(chat) }
        // Mobilgerät hat Vorrang, sonst das allgemeine Konto
        val mob = info.optJSONObject("mobile_auth")
        val a = if (mob != null && mob.optString("password").isNotEmpty()) mob else info.optJSONObject("auth")
        if (a != null && a.optString("password").isNotEmpty()) {
            s.password = a.optString("password")
            s.authUser = a.optString("username")
        }
    }

    /** Konto setzen (ersetzt ein vorhandenes). Läuft auf bg. */
    private fun applyAccount() {
        val s = Settings(appContext)
        if (!started) return
        if (!s.isConfigured) {
            post(L("Kein Konto konfiguriert (Nebenstelle, telrise, Gerätename prüfen)"))
            return
        }
        val tp = if (s.transport == "tls") "tls" else "tcp"
        val authId = s.authUser.ifEmpty { s.extension.removePrefix("+") }
        // SRTP über TLS verpflichtend (baresip "srtp-mand": nur RTP/SAVP), sonst wie bisher nicht verpflichtend
        fun konto(domain: String, weg: String, tls: Boolean) = (if (s.anzeigename.isEmpty()) "" else "\"${s.anzeigename}\" ") +
            "<sip:${s.extension}@$domain>;auth_user=$authId;auth_pass=${s.password}" +
            ";outbound=\"sip:$weg\"" +
            // 7 Tage wie iOS: Schläft die App (Doze) oder ist sie beendet, muss die Anmeldung in Kamailio bleiben,
            // sonst gibt es keinen Kontakt mit pn-prid und damit keinen FCM-Push für eingehende Anrufe
            ";regint=${if (s.doNotDisturb && !signOffPending) 0 else 7 * 24 * 3600};sipnat=outbound;answermode=manual;ptime=20" +
            ";audio_codecs=${s.codecList};video_codecs=H264,H265;mediaenc=${if (tls) "srtp-mand" else "srtp"}"
        val aor = konto(s.cmeHost, "${s.gatewayHost}:${s.gatewayPort};transport=$tp", tp == "tls")
        // Redundanz: dasselbe Konto am anderen Server, Realm = dessen SIP-Domain. Mit Zertifikat über TLS (geprüft gegen
        // seinen Namen), sonst wie bisher TCP im eigenen Netz
        val z = s.zweitserver
        val aor2 = z?.let { konto(it.domain, "${it.sipHost}:${it.sipPort};transport=${if (it.mitTls) "tls" else "tcp"}", it.mitTls) }
        // CME ordnet Anrufe dem Pool über den Gerätenamen im Contact zu (MOB<Nummer>)
        val hdr = "+u.sip!devicename.ccm.cisco.com=\"${s.mobilePoolName}\";+u.sip!model.ccm.cisco.com=\"503\""
        // Push für eingehende Anrufe bei gesperrtem Gerät: Kamailio ruft den Relay mit diesen Parametern auf
        var uriParams = "telrise-srtp=1"
        if (s.fcmToken.isNotEmpty()) {
            uriParams += ";pn-provider=fcm;pn-prid=${s.fcmToken};pn-param=$FCM_PROJECT"
        }
        val key = "$aor|$aor2|$uriParams|$hdr"
        if (accountActive && key == accountKey) {
            // Nichts geändert: Konto behalten, nur die Anmeldung auffrischen
            TelriseSipNative.nativeRegister()
            return
        }
        if (accountActive) {
            if (TelriseSipNative.nativeCallCount() > 0) {
                // Konto entfernen würde das Gespräch beenden (486): nach dem Gespräch nachholen
                applyPending = true
                post(L("Kontoänderung folgt nach dem Gespräch"))
                return
            }
            TelriseSipNative.nativeRemoveAccount()
            accountActive = false
            accountKey = null
        }
        val err = TelriseSipNative.nativeSetAccount(aor, uriParams, hdr, null)
        if (err != 0) {
            post(L("Konto-Fehler {0}", err))
            return
        }
        accountActive = true
        accountKey = key
        if (aor2 != null) {
            val e2 = TelriseSipNative.nativeSetAccount2(aor2)
            post(L("Zweitserver {0}:{1}", z.sipHost, z.sipPort) + if (e2 != 0) L(" (Fehler {0})", e2) else "")
        }
        post(L("Konto {0}@{1} über {2}:{3} ({4})", s.extension, s.cmeHost, s.gatewayHost, s.gatewayPort, tp))
        main.post {
            regOk = false
            regFehler = false
            regStand = if (s.doNotDisturb) DND else N("Anmeldung läuft ({0})") to s.extension
            Wege.kontoAktiv()
            notifyChange()
        }
    }

    // ---------- Anrufe (aus der Oberfläche, auf bg) ----------

    fun hasMicPermission(ctx: Context): Boolean =
        ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** Rufnummer oder Adresse wählen, auch „Nummer,,PIN“ (Einwahl in eine Konferenz); `nurTon` aus dem Auto: nie mit Kamera */
    fun dial(eingabe: String, video: Boolean = false, nurTon: Boolean = false) {
        val (roh, pin) = Eingabe.nachwahl(eingabe)
        val n = Eingabe.rein(roh)
        if (n.isEmpty()) return
        if (!hasMicPermission(appContext)) {
            post(L("Mikrofon-Berechtigung fehlt – in den Android-Einstellungen erlauben"))
            return
        }
        if (!regOk && !doNotDisturb && !Wege.zweitAktiv) {
            post(L("Nicht angemeldet – Anruf nicht möglich"))
            return
        }
        val s = Settings(appContext)
        val uri = "sip:" + if (n.contains('@')) n else "$n@${Wege.wahlHost(s)}"
        // Wie iOS: Adressen (z. B. Webex) immer mit Video anbieten, Rufnummern mit ruhendem Video. Es lässt sich dann
        // zuschalten; Richtung Anbieter nimmt Kamailio den Video-Teil heraus.
        val mitVideo = !nurTon && s.video && (video || n.contains('@'))
        andereHalten()
        Medien.stopp()
        bg.execute {
            // Nach dem Schlafen ist die Verbindung der Anmeldung oft tot, der Anruf hinge ohne Klingeln
            if (TelriseSipNative.nativeCallCount() == 0 && accountActive) {
                if (s.doNotDisturb) TelriseSipNative.nativeResetTransports() else TelriseSipNative.nativeNetworkChanged()
            }
            val id = if (s.video && !mitVideo && !nurTon) TelriseSipNative.nativeDialIdleVideo(uri, null)
                else TelriseSipNative.nativeDial(uri, null, null, mitVideo)
            main.post {
                if (id == null) {
                    post(L("Anruf fehlgeschlagen"))
                } else {
                    calls[id] = Call(id, uri, false).apply { nachwahl = pin }   // SIP-Adresse: wird beim Halten an telrise gemeldet
                    setAudioMode(true)
                    verfolgen()
                    notifyChange()
                }
            }
        }
    }

    /** Vor dem Wählen, Annehmen und Übernehmen: laufende Gespräche halten, sonst sprächen beide zugleich */
    private fun andereHalten(ausser: String = "") {
        for (c in calls.values.toList()) if (c.id != ausser && c.established && !c.held) hold(c.id, true)
    }

    fun answer(id: String, nurTon: Boolean = false) {
        if (!hasMicPermission(appContext)) {
            post(L("Mikrofon-Berechtigung fehlt – Annehmen nicht möglich"))
            return
        }
        Klingelton.stopp(id)
        andereHalten(id)
        val video = !nurTon && Settings(appContext).video
        bg.execute { TelriseSipNative.nativeAnswerVideo(id, video) }
        calls[id]?.apply { state = N("Verbinde"); angenommen = true }
        setAudioMode(true)
        verfolgen()
        notifyChange()
    }

    // ---------- Konferenz ----------

    /** Mindestens zwei verbundene Gespräche, und die Anlage kann sie zusammenschalten (*3) */
    val konferenzMoeglich: Boolean
        get() = calls.values.count { it.established } >= 2 && Settings(appContext).konferenzCode.isNotEmpty()

    /** Alle Gespräche halten, dann den Code der Anlage wählen (wie an jedem Telefon) */
    fun konferenz() {
        if (!konferenzMoeglich) return
        andereHalten()
        val code = Settings(appContext).konferenzCode
        main.postDelayed({ dial(code) }, 800)       // die Anlage muss das Halten erst kennen
    }

    // ---------- Video ----------

    /** Eigenes Bild senden bzw. nicht mehr senden */
    fun videoSchalten(id: String, an: Boolean) {
        bg.execute {
            val err = TelriseSipNative.nativeSetVideo(id, an)
            if (err != 0) post(L("Video lässt sich in diesem Gespräch nicht einschalten"))
            main.post { abfragen() }
        }
    }

    fun kameraWechseln() {
        kameraVorn = !kameraVorn
        val dev = if (kameraVorn) "front" else "back"
        bg.execute { TelriseSipNative.nativeSetVideoDevice(dev) }
        notifyChange()
    }

    // ---------- laufendes Gespräch beobachten: Video, Codec, Aufnahme ----------

    private var verfolgt = false

    private fun verfolgen() {
        if (verfolgt) return
        verfolgt = true
        val takt = object : Runnable {
            override fun run() {
                if (calls.isEmpty()) {
                    verfolgt = false
                    aufnahme = null; aufnahmeServer = null
                    return
                }
                abfragen()
                aufnahmeAbfragen()
                main.postDelayed(this, 2000)
            }
        }
        main.post(takt)
    }

    private fun abfragen() {
        val ids = calls.values.filter { it.established }.map { it.id }
        if (ids.isEmpty()) return
        bg.execute {
            val stand = ids.map { Triple(it, TelriseSipNative.nativeCallVideo(it), TelriseSipNative.nativeCallInfo(it).orEmpty()) }
            main.post {
                var neu = false
                for ((id, v, i) in stand) calls[id]?.let { if (it.video != v || it.info != i) { it.video = v; it.info = i; neu = true } }
                if (neu) {
                    TelriseSipService.instanz?.vordergrund(gespraechsStufe())
                    notifyChange()
                }
            }
        }
    }

    // ---------- Aufnahme ----------

    /** Externe Gespräche nimmt telrise auf (auch die am Tischtelefon), interne die App selbst (abschaltbar) */
    private fun aufnahmeAbfragen() {
        val s = Settings(appContext)
        if (!s.aufnahmeErlaubt) {
            calls.values.forEach { if (it.datei != null) lokalAufnehmen(it, false) }
            if (aufnahme != null) { aufnahme = null; aufnahmeServer = null; notifyChange() }
            return
        }
        if (!s.hasTelrise) { aufnahmeLokal(s); return }
        Thread {
            val j = TelriseApi.calls(s).takeIf { it.ok }?.json?.optJSONArray("calls")?.optJSONObject(0)
            main.post {
                if (calls.isEmpty() || aufnahmeBeschaeftigt) return@post
                if (j == null) { aufnahmeLokal(s); return@post }
                aufnahmeServer = j.optString("id")
                val an = j.optBoolean("recording")
                if (aufnahme != an) { aufnahme = an; notifyChange() }
            }
        }.start()
    }

    private fun aktivesGespraech(): Call? = calls.values.firstOrNull { it.established && !it.held }

    private fun aufnahmeLokal(s: Settings) {
        aufnahmeServer = null
        val c = aktivesGespraech()
        val neu = if (c != null && s.lokaleAufnahme) c.datei != null else null
        if (aufnahme != neu) { aufnahme = neu; notifyChange() }
    }

    fun aufnahmeSchalten() {
        val an = !(aufnahme ?: return)
        val server = aufnahmeServer
        if (server == null) {
            aktivesGespraech()?.let { lokalAufnehmen(it, an) }
            return
        }
        aufnahme = an
        aufnahmeBeschaeftigt = true
        notifyChange()
        Thread {
            val r = TelriseApi.aufnehmen(Settings(appContext), server, an)
            main.post {
                aufnahmeBeschaeftigt = false
                if (!r.ok) { aufnahme = !an; post(L("Aufnahme: {0}", r.error)); notifyChange() }
            }
        }.start()
    }

    private fun lokalAufnehmen(c: Call, an: Boolean) {
        val nummer = CallNotification.displayName(c.peer).filter { it.isLetterOrDigit() || it in "+@.-" }
        val f = if (an) File(Medien.ordner(), "${System.currentTimeMillis()}_$nummer.wav") else null
        c.datei = f
        aufnahme = an
        notifyChange()
        bg.execute {
            val err = TelriseSipNative.nativeRecord(c.id, f?.path)
            if (err != 0 && an) main.post { c.datei = null; aufnahme = false; post(L("Aufnahme: Fehler {0}", err)); notifyChange() }
        }
    }

    // ---------- Auflegen, Halten ----------

    /** Auflegen (scode 0) oder Ablehnen eines eingehenden Anrufs (603). */
    fun hangup(id: String, scode: Int = 0) {
        calls[id]?.aufgelegt = true
        bg.execute { TelriseSipNative.nativeHangup(id, scode) }
    }

    fun hold(id: String, held: Boolean) {
        val hdr = "Call-Info: <urn:x-cisco-remotecc:" + (if (held) "hold" else "resume") + ">\r\n"
        val peer = calls[id]?.peer.orEmpty()
        bg.execute {
            val err = TelriseSipNative.nativeHold(id, held, hdr)
            if (err != 0) {
                main.post { post(L("Halten: Fehler {0}", err)) }
                return@execute
            }
            reportHeld(id, held, peer)
        }
        calls[id]?.held = held
        notifyChange()
    }

    /**
     * Halten an telrise melden (läuft auf bg): Für die CME sind alle Apps einer Nummer EIN Pool, sie meldet das
     * Halten den anderen Apps nicht. telrise schickt ihnen dann „Übernehmen“ (Call-ID und Tags).
     */
    private fun reportHeld(id: String, held: Boolean, peer: String) {
        val s = Settings(appContext)
        if (!s.hasTelrise || s.deviceLabel.isEmpty()) return
        var localTag = ""
        var remoteTag = ""
        if (held) {
            val tags = TelriseSipNative.nativeCallTags(id)?.split(' ')
            if (tags == null || tags.size < 2) {
                post(L("Halten melden: keine Dialog-Tags"))
                return
            }
            localTag = tags[0]
            remoteTag = tags[1]
        }
        Thread {
            val r = TelriseApi.reportHeld(s, held, id, localTag, remoteTag, peer, "")
            if (!r.ok) post(L("Halten melden: {0}", r.error))
        }.start()
    }

    /** Eingehenden Anruf an die Voicemail umleiten (302), sonst mit „besetzt“ ablehnen – wie iOS. */
    fun declineToVoicemail(id: String) {
        calls[id]?.aufgelegt = true
        val s = Settings(appContext)
        bg.execute {
            if (s.voicemail.isNotEmpty()) {
                val err = TelriseSipNative.nativeRedirect(id, "sip:${s.voicemail}@${s.cmeHost}")
                if (err == 0) {
                    post(L("An Voicemail umgeleitet ({0})", s.voicemail))
                    return@execute
                }
                post(L("Umleiten an Voicemail fehlgeschlagen ({0}) – lehne mit besetzt ab", err))
            }
            TelriseSipNative.nativeHangup(id, 486)
        }
    }

    /** Lautsprecher ein/aus (Gesprächsmodus ist während eines Gesprächs gesetzt). */
    fun toggleSpeaker() {
        val am = appContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val want = !speakerOn
        // Führt Android das Gespräch (Telekom), schaltet auch Android um; der Stand kommt über lautsprecherIst
        if (Telekom.lautsprecher(want)) return
        if (android.os.Build.VERSION.SDK_INT >= 31) {
            if (want) {
                am.availableCommunicationDevices.firstOrNull {
                    it.type == android.media.AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
                }?.let { am.setCommunicationDevice(it) }
            } else {
                am.clearCommunicationDevice()
            }
        } else {
            @Suppress("DEPRECATION")
            am.isSpeakerphoneOn = want
        }
        speakerOn = want
        notifyChange()
    }

    /** Meldung von Android, wo der Ton gerade läuft (Telekom) */
    fun lautsprecherIst(an: Boolean) {
        if (speakerOn == an) return
        speakerOn = an
        notifyChange()
    }

    /** Einstellungen neu von telrise holen und neu anmelden (Knopf „Neu anmelden“). */
    fun refresh() {
        bg.execute {
            startIfNeeded()
            provisionOrApply()
            if (accountActive) TelriseSipNative.nativeRegister()
        }
    }

    fun mute(id: String, muted: Boolean) {
        if (!muted) Telekom.mikrofonAn()
        bg.execute { TelriseSipNative.nativeMute(id, muted) }
        calls[id]?.muted = muted
        notifyChange()
    }

    fun dtmf(id: String, key: Char) {
        bg.execute { TelriseSipNative.nativeSendDtmf(id, key) }
    }

    // ---------- Ereignisse (Hauptthread) ----------

    private fun onEvent(ev: Int, callId: String?, peer: String?, text: String?) {
        when (ev) {
            TelriseSipNative.REGISTER_OK -> {
                regFehler = false
                neuerVersuch = 0
                main.removeCallbacks(erneut)
                if (!doNotDisturb) Wege.hauptAngemeldet()
                // bei „Nicht stören“ ist das die Antwort auf das Abmelden
                regOk = !doNotDisturb
                if (doNotDisturb && signOffPending) {
                    signOffPending = false
                    bg.execute { applyAccount() }
                }
                regStand = if (doNotDisturb) DND else N("Angemeldet ({0})") to Settings(appContext).extension
                post(L("Angemeldet: {0}", text.orEmpty()))
            }
            TelriseSipNative.REGISTER_FAIL -> {
                regOk = false
                regFehler = true
                regStand = N("Anmeldung fehlgeschlagen: {0}") to text.orEmpty()
                // Keine SIP-Antwort, sondern ein Verbindungsfehler: bald wieder versuchen (5, 10, 20 … 60 s). Ablehnungen
                // des Servers (401/403) nicht – die zählt fail2ban als Fehlversuche.
                if (text.orEmpty().take(3).count { it.isDigit() } < 3) {
                    if (!doNotDisturb) Wege.hauptWeg()
                    main.removeCallbacks(erneut)
                    main.postDelayed(erneut, minOf(60_000L, 5_000L shl minOf(neuerVersuch++, 4)))
                }
                post(L("Anmeldung fehlgeschlagen: {0}", text.orEmpty()))
            }
            TelriseSipNative.REGISTER2_OK -> if (!doNotDisturb) Wege.zweit(true)
            TelriseSipNative.REGISTER2_FAIL -> Wege.zweit(false)
            TelriseSipNative.UNREGISTERED -> {
                regOk = false
                regStand = if (doNotDisturb) DND else N("Nicht angemeldet") to ""
            }
            TelriseSipNative.CALL_INCOMING -> {
                val id = callId ?: return
                val c = calls.getOrPut(id) { Call(id, peer.orEmpty(), true) }
                val nummer = CallNotification.displayName(c.peer)
                c.name = text.orEmpty().trim().takeIf { it != nummer }.orEmpty()
                Medien.stopp()
                // Audiomodus "Gespräch" erst beim Annehmen (answer), sonst klingelt der Ton nicht
                CallNotification.showIncoming(appContext, id, titel(c))
                post(L("Eingehender Anruf von {0}", peer.orEmpty()))
            }
            TelriseSipNative.CALL_OUTGOING -> calls[callId ?: return]?.state = N("Wählt")
            TelriseSipNative.CALL_RINGING -> calls[callId ?: return]?.state = N("Klingelt")
            TelriseSipNative.CALL_PROGRESS -> calls[callId ?: return]?.state = N("Frühe Medien")
            TelriseSipNative.CALL_ESTABLISHED -> {
                val id = callId ?: return
                calls[id]?.apply {
                    state = N("Verbunden")
                    if (!established) startedAt = System.currentTimeMillis()
                    established = true
                    if (nachwahl.isNotEmpty()) { val z = nachwahl; nachwahl = ""; toeneSenden(id, z) }
                }
                // Erst der Dienst mit Mikrofon, dann die Anrufmitteilung weg: Ohne Mitteilung eines Anrufs erlaubt Android
                // das Mikrofon aus dem Hintergrund (Annehmen im Auto) nicht mehr
                TelriseSipService.instanz?.vordergrund(gespraechsStufe())
                CallNotification.cancel(appContext, id)
                verfolgen()
                abfragen()
            }
            TelriseSipNative.CALL_CLOSED -> {
                CallNotification.cancel(appContext, callId ?: return)
                val c = calls.remove(callId)
                post(L("Gespräch beendet{0}: {1}", c?.let { " (${it.peer})" }.orEmpty(), text.orEmpty()))
                c?.let { CallHistory.add(appContext, it) }
                // Gehalten aufgelegt: den anderen Geräten das Ende melden, sonst bleibt ihre Mitteilung
                // „Übernehmen“ stehen (wie iOS, SIPManager beim Gesprächsende)
                if (c?.held == true) reportHeld(callId, false, c.peer)
                if (calls.isEmpty()) {
                    aufnahme = null; aufnahmeServer = null
                    if (speakerOn) { toggleSpeaker(); speakerOn = false }
                    setAudioMode(false)
                    if (applyPending) {
                        applyPending = false
                        bg.execute { applyAccount() }
                    }
                }
            }
            TelriseSipNative.CALL_HOLD -> calls[callId ?: return]?.state = N("Gehalten (Gegenstelle)")
            TelriseSipNative.CALL_RESUME -> calls[callId ?: return]?.state = N("Verbunden")
            TelriseSipNative.LOG -> post(text.orEmpty().trimEnd())
            // SIP-Nachrichten (Trace) nur ins Logcat, nicht in den Bildschirm-Log
            TelriseSipNative.TRACE -> android.util.Log.i("TELRISESIP-TRACE", "${peer.orEmpty()}\n${text.orEmpty().take(3000)}")
            else -> Unit
        }
        notifyChange()
    }

    /** Name aus dem Anruf, sonst aus den Kontakten, sonst Nummer bzw. Adresse (Hauptthread) */
    fun titel(c: Call): String = c.name.ifEmpty { titel(c.peer) }

    fun titel(peer: String): String {
        val n = CallNotification.displayName(peer)
        return Kontakte.name(appContext, n) ?: n
    }

    /** PIN der Konferenz, sobald die Ansage läuft */
    private fun toeneSenden(id: String, ziffern: String) {
        ziffern.forEachIndexed { i, z ->
            main.postDelayed({ if (calls[id]?.established == true) dtmf(id, z) }, 2500L + 250L * i)
        }
    }

    private fun setAudioMode(inCall: Boolean) {
        val am = appContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        am.mode = if (inCall) AudioManager.MODE_IN_COMMUNICATION else AudioManager.MODE_NORMAL
    }

    /** 0 kein Gespräch, 1 klingelt/wählt, 2 verbunden (für den Typ des Vordergrunddienstes). */
    fun gespraechsStufe(): Int = when {
        calls.values.any { it.established } -> 2
        calls.isNotEmpty() -> 1
        else -> 0
    }

    private fun notifyChange() {
        TelriseSipService.instanz?.vordergrund(gespraechsStufe())
        Telekom.abgleichen()
        version.intValue++
        onChange?.invoke()
    }

    /** Protokoll (auch aus dem Hintergrund aufrufbar). */
    fun post(line: String) {
        Log.i("Telrise", line)
        main.post {
            log.addLast(line)
            while (log.size > 200) log.removeFirst()
            notifyChange()
        }
    }
}
