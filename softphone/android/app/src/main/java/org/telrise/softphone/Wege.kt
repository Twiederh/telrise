package org.telrise.softphone

import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import org.telrise.softphone.sip.TelriseSipNative
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Executors

/**
 * Wege zur Anlage wie in der iOS-App: Zweitserver (Redundanz, eigenes Konto per TCP im eigenen Netz) und Ausweichen auf einen
 * Rand-Proxy, wenn das Gateway nicht antwortet. Zustand nur auf dem Hauptthread; Aufrufe der C-Schicht über [SipCore.imHintergrund].
 */
object Wege {
    private val main = Handler(Looper.getMainLooper())
    private val netz = Executors.newCachedThreadPool()
    private lateinit var ctx: android.content.Context

    var zweitAngemeldet = false
        private set
    /** neue Gespräche über den Zweitserver */
    var zweitAktiv = false
        private set
    private var hauptFehler = 0
    private var hauptErneuert = 0L
    private var ausweichIP: String? = null
    private var runde = 0
    private var aktiv = false
    private var letztesNetz: Network? = null

    fun init(c: android.content.Context) {
        if (this::ctx.isInitialized) return
        ctx = c.applicationContext
        try {
            ctx.getSystemService(ConnectivityManager::class.java)
                .registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                    override fun onAvailable(n: Network) {
                        main.post {
                            val wechsel = letztesNetz != null && letztesNetz != n
                            letztesNetz = n
                            if (wechsel && aktiv) {
                                SipCore.post(L("Netz gewechselt – Verbindungen werden neu aufgebaut"))
                                SipCore.neuVerbinden()
                            }
                        }
                    }
                })
        } catch (e: Exception) {
            SipCore.post(L("Netzwechsel wird nicht erkannt: {0}", e.message))
        }
    }

    /** Host in Ziel-Adressen: die SIP-Domain des Servers, über den gewählt wird */
    fun wahlHost(s: Settings): String = if (zweitAktiv) s.zweitserver?.domain ?: s.cmeHost else s.cmeHost

    /** Konto gesetzt: neu prüfen */
    fun kontoAktiv() {
        zweitVergessen()
        hauptFehler = 0
        aktiv = true
        main.removeCallbacks(takt)
        main.postDelayed(takt, 10_000)
        wegPruefen()
    }

    fun zweitVergessen() { zweitAngemeldet = false; zweitWaehlen(false) }

    private fun zweitWaehlen(an: Boolean) {
        if (an != zweitAktiv) {
            zweitAktiv = an
            SipCore.post(if (an) L("Hauptserver nicht erreichbar – Anrufe über den Zweitserver") else L("Hauptserver wieder erreichbar"))
            SipCore.imHintergrund { TelriseSipNative.nativeUseSecond(an) }
        }
        TelriseApi.zweitserver(zweitAngemeldet, an)
    }

    /** Antwort auf die Anmeldung am Hauptserver */
    fun hauptAngemeldet() { hauptFehler = 0; zweitWaehlen(false) }

    fun zweit(ok: Boolean) {
        zweitAngemeldet = ok
        if (!ok && zweitAktiv) zweitWaehlen(false)
        TelriseApi.zweitserver(zweitAngemeldet, zweitAktiv)
        if (ok && (hauptFehler >= 2 || SipCore.regFehler)) hauptWeg()
    }

    /** Hauptserver antwortet nicht: über den Zweitserver telefonieren, wenn die App dort angemeldet ist */
    fun hauptWeg() {
        if (!zweitAngemeldet || SipCore.doNotDisturb) return
        zweitWaehlen(true)
        SipCore.zustandGeaendert()
    }

    private val takt = object : Runnable {
        override fun run() {
            val s = Settings(ctx)
            if (aktiv && (s.zweitserver != null || s.ausweich.isNotEmpty())) {
                hauptVersuchen(s)
                val z = s.zweitserver
                if (zweitAktiv && z != null) pruefen(z.sipHost, z.sipPort) { ip ->
                    if (ip == null && zweitAktiv && SipCore.calls.isEmpty()) {
                        SipCore.post(L("Zweitserver {0} nicht erreichbar", z.host))
                        SipCore.neuVerbinden()
                    }
                }
            }
            main.postDelayed(this, 10_000)
        }
    }

    private fun hauptVersuchen(s: Settings) {
        val host = s.gatewayHost
        pruefen(host, s.gatewayPort) { ip ->
            if (SipCore.doNotDisturb || Settings(ctx).gatewayHost != host) return@pruefen
            if (ip == null) {
                hauptFehler++
                if (hauptFehler == 1) hauptVersuchen(s)        // gleich noch einmal, dann gilt er als ausgefallen
                if (hauptFehler >= 2) { if (zweitAngemeldet) hauptWeg() else wegPruefen() }
                return@pruefen
            }
            hauptFehler = 0
            wegSetzen(null, "")
            if (!zweitAktiv) return@pruefen
            // Erst die Antwort auf die Anmeldung schaltet zurück (hauptAngemeldet), ohne Gespräch über frische Verbindungen
            val jetzt = System.currentTimeMillis()
            if (SipCore.calls.isEmpty() && jetzt - hauptErneuert > 30_000) {
                hauptErneuert = jetzt
                SipCore.neuVerbinden()
            } else {
                SipCore.imHintergrund { TelriseSipNative.nativeRegister() }
            }
        }
    }

    /** Alle Wege zugleich fragen (nach einem Push zählt jede Sekunde), das Gateway hat 1 s Vorsprung */
    fun wegPruefen() {
        val s = Settings(ctx)
        if (s.transport != "tls" || s.ausweich.isEmpty()) { wegSetzen(null, ""); return }
        val meine = ++runde
        val host = s.gatewayHost
        var haupt: Boolean? = null
        var anderer: Pair<String, String>? = null
        var vorsprung = true
        var fertig = false
        fun entscheiden() {
            if (fertig || meine != runde || Settings(ctx).gatewayHost != host) return
            val a = anderer
            if (haupt == true) { fertig = true; wegSetzen(null, "") }
            else if (a != null && (haupt == false || !vorsprung)) {
                fertig = true
                if (!zweitAngemeldet) wegSetzen(a.second, a.first)
            }
        }
        pruefen(host, s.gatewayPort) { haupt = it != null; entscheiden() }
        for (n in s.ausweich) if (n != host) pruefen(n, s.gatewayPort) { ip ->
            if (ip != null && anderer == null) anderer = n to ip
            entscheiden()
        }
        main.postDelayed({ vorsprung = false; entscheiden() }, 1000)
    }

    /** Gateway unter der Adresse eines Rand-Proxys erreichen; TLS prüft weiter den Namen des Gateways */
    private fun wegSetzen(ip: String?, name: String) {
        if (ip == ausweichIP || SipCore.calls.isNotEmpty()) return
        ausweichIP = ip
        val host = Settings(ctx).gatewayHost
        SipCore.post(if (ip != null) L("{0} antwortet nicht – Anmeldung über {1} ({2})", host, name, ip) else L("{0} wieder direkt", host))
        SipCore.imHintergrund {
            TelriseSipNative.nativeSetHostAddr(host, ip)
            TelriseSipNative.nativeNetworkChanged()
        }
    }

    /** TCP-Verbindung versuchen (3 s): Adresse der Gegenstelle oder null, auf dem Hauptthread */
    private fun pruefen(host: String, port: Int, ergebnis: (String?) -> Unit) {
        if (host.isEmpty()) return
        netz.execute {
            val ip = try {
                Socket().use { it.connect(InetSocketAddress(host, port), 3000); it.inetAddress.hostAddress }
            } catch (e: Exception) { null }
            main.post { ergebnis(ip) }
        }
    }
}
