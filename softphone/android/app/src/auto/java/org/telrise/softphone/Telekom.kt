package org.telrise.softphone

import android.content.Context
import android.media.AudioManager
import android.net.Uri
import android.telecom.DisconnectCause
import androidx.core.telecom.CallAttributesCompat
import androidx.core.telecom.CallControlResult
import androidx.core.telecom.CallControlScope
import androidx.core.telecom.CallEndpointCompat
import androidx.core.telecom.CallsManager
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Meldet jedes Gespräch bei Android an (Core-Telecom). Damit zeigt Android Auto das Gespräch, und Annehmen, Auflegen,
 * Halten und Stumm gehen vom Auto, von der Uhr und vom Headset. SipCore bleibt maßgeblich: [abgleichen] zieht Android bei
 * jeder Änderung nach, umgekehrt ruft Android die Rückrufe in [anmelden]. Google verlangt, dass das immer läuft, nicht nur
 * im Auto. Alles auf dem Hauptthread.
 */
object Telekom {
    private enum class Stand { KLINGELT, AKTIV, GEHALTEN, ENDE }

    private class Eintrag(val call: SipCore.Call) {
        val soll = MutableStateFlow(Stand.KLINGELT)
        /** was Android zuletzt weiß */
        var ist = Stand.KLINGELT
        var steuerung: CallControlScope? = null
        var geraete = emptyList<CallEndpointCompat>()
        /** Gerät vor dem Lautsprecher, dorthin geht es zurück */
        var vorher: CallEndpointCompat? = null
    }

    private val bereich = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val eintraege = LinkedHashMap<String, Eintrag>()
    private var manager: CallsManager? = null
    private var versucht = false
    val an: Boolean get() = manager != null
    private lateinit var ctx: Context

    fun init(c: Context) {
        if (versucht) return
        versucht = true
        ctx = c.applicationContext
        try {
            manager = CallsManager(ctx).apply { registerAppWithTelecom(CallsManager.CAPABILITY_BASELINE) }
        } catch (e: Exception) {
            // Gerät ohne Telefonie-Dienst: Gespräche gehen wie bisher, nur nicht im Auto
            manager = null
            SipCore.post(L("Anmeldung bei Android nicht möglich: {0}", e.message))
        }
    }

    /** Nach jeder Änderung in SipCore */
    fun abgleichen() {
        val m = manager ?: return
        for (c in SipCore.calls.values) {
            val e = eintraege.getOrPut(c.id) { Eintrag(c).also { neu -> bereich.launch { anmelden(m, neu) } } }
            e.soll.value = when {
                !c.established && !c.angenommen -> Stand.KLINGELT
                c.held -> Stand.GEHALTEN
                else -> Stand.AKTIV
            }
        }
        val weg = eintraege.filterKeys { it !in SipCore.calls }
        for ((id, e) in weg) { e.soll.value = Stand.ENDE; eintraege.remove(id) }
    }

    private suspend fun anmelden(m: CallsManager, e: Eintrag) {
        val c = e.call
        val nummer = CallNotification.displayName(c.peer)
        val angaben = CallAttributesCompat(
            SipCore.titel(c), Uri.fromParts(if (Eingabe.istAdresse(nummer)) "sip" else "tel", nummer, null),
            if (c.incoming) CallAttributesCompat.DIRECTION_INCOMING else CallAttributesCompat.DIRECTION_OUTGOING,
            CallAttributesCompat.CALL_TYPE_AUDIO_CALL, CallAttributesCompat.SUPPORTS_SET_INACTIVE)
        try {
            m.addCall(angaben,
                onAnswer = { haupt {
                    // Eine Ausnahme sagt Android, dass es nicht ging
                    check(SipCore.hasMicPermission(ctx)) { "Mikrofon-Berechtigung fehlt" }
                    e.ist = Stand.AKTIV
                    SipCore.answer(c.id, nurTon = true)      // vom Auto, von der Uhr oder dem Headset: nie mit Kamera
                } },
                onDisconnect = { haupt {
                    e.ist = Stand.ENDE
                    if (c.id in SipCore.calls) SipCore.hangup(c.id, if (c.incoming && !c.established) 603 else 0)
                } },
                onSetActive = { haupt {
                    e.ist = Stand.AKTIV
                    if (c.established && c.held) SipCore.hold(c.id, false)
                } },
                onSetInactive = { haupt {
                    e.ist = Stand.GEHALTEN
                    if (c.established && !c.held) SipCore.hold(c.id, true)
                } },
            ) { mitlaufen(e) }
        } catch (x: CancellationException) {
            throw x
        } catch (x: Exception) {
            SipCore.post(L("Gespräch nicht bei Android angemeldet: {0}", x.message ?: x.javaClass.simpleName))
        } finally {
            e.steuerung = null
        }
    }

    private suspend fun haupt(f: () -> Unit) = withContext(Dispatchers.Main) { f() }

    private fun CallControlScope.mitlaufen(e: Eintrag) {
        val s = this
        launch(Dispatchers.Main) {
            e.steuerung = s
            val nebenbei = listOf(
                launch { s.availableEndpoints.collect { e.geraete = it } },
                launch {
                    s.currentCallEndpoint.collect {
                        val laut = it.type == CallEndpointCompat.TYPE_SPEAKER
                        if (!laut) e.vorher = it
                        SipCore.lautsprecherIst(laut)
                    }
                },
                launch {
                    var stumm = false
                    s.isMuted.collect { if (it != stumm) { stumm = it; SipCore.mute(e.call.id, it) } }
                },
            )
            e.soll.first { nachziehen(s, e, it); it == Stand.ENDE }
            nebenbei.forEach { it.cancel() }
            e.steuerung = null
        }
    }

    private suspend fun nachziehen(s: CallControlScope, e: Eintrag, soll: Stand) {
        if (e.ist == Stand.ENDE || soll == Stand.KLINGELT) return
        if (soll == Stand.ENDE) {
            val c = e.call
            e.ist = Stand.ENDE
            pruefen(s.disconnect(DisconnectCause(when {
                c.incoming && !c.angenommen && !c.established -> if (c.aufgelegt) DisconnectCause.REJECTED else DisconnectCause.MISSED
                c.aufgelegt -> DisconnectCause.LOCAL
                else -> DisconnectCause.REMOTE
            })))
            return
        }
        if (e.ist == Stand.KLINGELT) {
            e.ist = Stand.AKTIV
            pruefen(if (e.call.incoming) s.answer(CallAttributesCompat.CALL_TYPE_AUDIO_CALL) else s.setActive())
        }
        if (soll == e.ist || e.ist == Stand.ENDE) return
        e.ist = soll
        pruefen(if (soll == Stand.GEHALTEN) s.setInactive() else s.setActive())
    }

    private fun pruefen(r: CallControlResult) {
        if (r is CallControlResult.Error) SipCore.post(L("Android lehnt die Änderung am Gespräch ab (Fehler {0})", r.errorCode))
    }

    /** false: Android führt gerade kein Gespräch, der Aufrufer schaltet selbst */
    fun lautsprecher(an: Boolean): Boolean {
        val e = eintraege.values.lastOrNull { it.steuerung != null } ?: return false
        val s = e.steuerung ?: return false
        val ziel = if (an) e.geraete.firstOrNull { it.type == CallEndpointCompat.TYPE_SPEAKER }
            else e.vorher?.takeIf { it in e.geraete } ?: e.geraete.firstOrNull { it.type != CallEndpointCompat.TYPE_SPEAKER }
        if (ziel == null) return false
        bereich.launch { pruefen(s.requestEndpointChange(ziel)) }
        return true
    }

    /** Stumm vom Auto schaltet das Mikrofon des Telefons ab: beim Aufheben in der App auch das wieder an */
    fun mikrofonAn() {
        val am = ctx.getSystemService(AudioManager::class.java)
        if (manager != null && am.isMicrophoneMute) am.isMicrophoneMute = false
    }
}
