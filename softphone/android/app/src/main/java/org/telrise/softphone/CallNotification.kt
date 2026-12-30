package org.telrise.softphone

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person

/**
 * Anzeige eines eingehenden Anrufs: Benachrichtigung im Anrufstil mit Annehmen/Ablehnen,
 * Klingelton in Schleife und Vollbild auf dem Sperrbildschirm. Ausgelöst vom SIP-INVITE
 * (SipCore, CALL_INCOMING), entfernt bei Annahme oder Ende des Gesprächs.
 */
object CallNotification {
    /** Neuer Kanal mit Klingelton (der Ton eines Kanals lässt sich nach dem Anlegen nicht mehr ändern). */
    private const val CHANNEL = "calls"
    /** Anruf mit eigenem Klingelton aus Telrise: Den spielt die App (Klingelton.kt), der Kanal selbst ist stumm. */
    private const val CHANNEL_EIGEN = "calls-eigen"

    const val ACTION_ANSWER = "org.telrise.softphone.ANSWER"
    const val ACTION_DECLINE = "org.telrise.softphone.DECLINE"
    const val ACTION_HANGUP = "org.telrise.softphone.HANGUP"
    const val EXTRA_CALL = "call"
    const val EXTRA_INCOMING = "incoming"
    const val ACTION_TAKEOVER = "org.telrise.softphone.TAKEOVER"
    private const val HELD_CHANNEL = "held"
    private val HELD_KEYS = listOf("callId", "localTag", "remoteTag", "remoteURI", "remoteName", "holder")

    private fun ensureChannel(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        val ch = NotificationChannel(CHANNEL, L("Eingehende Anrufe"), NotificationManager.IMPORTANCE_HIGH).apply {
            description = L("Klingeln bei eingehenden Anrufen")
            setSound(
                RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
            )
            enableVibration(true)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
        }
        nm.createNotificationChannel(ch)
        // alter Kanal ohne Klingelton (nur Push) wird nicht mehr gebraucht
        nm.deleteNotificationChannel("incoming")
    }

    private fun ensureChannelEigen(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL_EIGEN, L("Eingehende Anrufe (Ton aus Telrise)"),
            NotificationManager.IMPORTANCE_HIGH).apply {
            description = L("Anrufe mit dem in Telrise gewählten Klingelton")
            setSound(null, null)
            enableVibration(true)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
        })
    }

    /** "sip:+49…@host" → "+49…"; bei Namen die ganze Adresse (name@example.de), damit der Rückruf dorthin geht */
    fun displayName(peer: String): String {
        val adr = peer.removePrefix("sips:").removePrefix("sip:").substringBefore(';').substringBefore('?')
        val user = adr.substringBefore('@')
        if (user.isEmpty()) return peer
        return if ('@' in adr && user.any { it.isLetter() }) user + "@" + adr.substringAfter('@').substringBefore(':') else user
    }

    fun showIncoming(ctx: Context, callId: String, name: String) {
        ensureChannel(ctx)
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val req = callId.hashCode()

        // Vollbild und Tippen: App über dem Sperrbildschirm öffnen
        val open = PendingIntent.getActivity(
            ctx, req,
            Intent(ctx, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra(EXTRA_INCOMING, true)
                .putExtra(EXTRA_CALL, callId),
            flags
        )
        // Annehmen öffnet die App (Android erlaubt aus einer Benachrichtigung keinen Umweg über einen Receiver)
        val answer = PendingIntent.getActivity(
            ctx, req + 1,
            Intent(ctx, MainActivity::class.java)
                .setAction(ACTION_ANSWER)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra(EXTRA_CALL, callId),
            flags
        )
        val decline = PendingIntent.getBroadcast(
            ctx, req + 2,
            Intent(ctx, CallActionReceiver::class.java).setAction(ACTION_DECLINE).putExtra(EXTRA_CALL, callId),
            flags
        )
        val caller = Person.Builder().setName(name).setImportant(true).build()
        val eigen = Klingelton.start(ctx, callId)
        if (eigen) ensureChannelEigen(ctx)
        val n = NotificationCompat.Builder(ctx, if (eigen) CHANNEL_EIGEN else CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_phone_call)
            .setContentTitle(L("Eingehender Anruf"))
            .setContentText(name)
            .setStyle(NotificationCompat.CallStyle.forIncomingCall(caller, decline, answer))
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setContentIntent(open)
            .setFullScreenIntent(open, true)
            .build()
        n.flags = n.flags or Notification.FLAG_INSISTENT   // Klingelton wiederholen, bis angenommen/beendet
        try {
            NotificationManagerCompat.from(ctx).notify(req, n)
        } catch (e: SecurityException) {
            SipCore.post(L("Benachrichtigung nicht erlaubt: {0}", e.message))
        }
    }

    /**
     * Mitteilung des laufenden Gesprächs im Anrufstil mit „Auflegen“. Android verlangt sie, wenn es das Gespräch kennt
     * (Telekom), sonst null. Beim Klingeln gibt es dafür showIncoming.
     */
    fun laufend(ctx: Context): NotificationCompat.CallStyle? {
        if (!Telekom.an) return null
        val c = SipCore.calls.values.lastOrNull { !it.incoming || it.angenommen || it.established } ?: return null
        val auflegen = PendingIntent.getBroadcast(ctx, c.id.hashCode() + 3,
            Intent(ctx, CallActionReceiver::class.java).setAction(ACTION_HANGUP).putExtra(EXTRA_CALL, c.id),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return NotificationCompat.CallStyle.forOngoingCall(Person.Builder().setName(SipCore.titel(c)).build(), auflegen)
    }

    fun cancel(ctx: Context, callId: String) {
        Klingelton.stopp(callId)
        NotificationManagerCompat.from(ctx).cancel(callId.hashCode())
    }

    /** Jemand wartet in der Lobby eines Jitsi-Raums: Tippen öffnet den Raum (nur https) */
    fun showLobby(ctx: Context, raum: String, gast: String, url: String) {
        if (!url.startsWith("https://")) return
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("lobby", L("Lobby einer Konferenz"), NotificationManager.IMPORTANCE_HIGH))
        val id = ("lobby:$raum:$gast").hashCode()
        // Long-Poll und Push melden dasselbe: nur einmal zeigen
        val jetzt = System.currentTimeMillis()
        if (lobbyGezeigt[id]?.let { jetzt - it < 30_000 } == true) return
        lobbyGezeigt[id] = jetzt
        val open = PendingIntent.getActivity(ctx, id, Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url)),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = NotificationCompat.Builder(ctx, "lobby")
            .setSmallIcon(android.R.drawable.stat_notify_chat)
            .setContentTitle(L("Lobby {0}", raum))
            .setContentText(L("{0} wartet – tippen zum Öffnen", gast.ifEmpty { L("Jemand") }))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(open)
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(id, n)
        } catch (e: SecurityException) {
            SipCore.post(L("Benachrichtigung nicht erlaubt: {0}", e.message))
        }
    }
    private val lobbyGezeigt = HashMap<Int, Long>()

    private fun heldId(callId: String) = ("held:" + callId).hashCode()

    /** Mitteilung „Gehalten – Übernehmen“: Gespräch, das ein anderes Gerät der Nummer hält. */
    fun showHeld(ctx: Context, h: SipCore.Held) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        // ein vorhandener Kanal bekommt dabei nur Namen und Beschreibung in der jetzigen Sprache
        nm.createNotificationChannel(
            NotificationChannel(HELD_CHANNEL, L("Gehaltene Gespräche"), NotificationManager.IMPORTANCE_HIGH).apply {
                description = L("Gespräch auf einem anderen Gerät gehalten – zum Übernehmen")
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            })
        // Alle Dialogdaten in den Intent: Übernehmen klappt auch, wenn die App inzwischen neu gestartet wurde
        val i = Intent(ctx, MainActivity::class.java)
            .setAction(ACTION_TAKEOVER)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val values = listOf(h.callId, h.localTag, h.remoteTag, h.remoteUri, h.remoteName, h.holder)
        HELD_KEYS.zip(values).forEach { (k, v) -> i.putExtra(k, v) }
        i.putExtra(EXTRA_BELEG, beleg(ctx))
        val take = PendingIntent.getActivity(ctx, heldId(h.callId), i,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val open = PendingIntent.getActivity(ctx, heldId(h.callId) + 1,
            Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = NotificationCompat.Builder(ctx, HELD_CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_phone_call_on_hold)
            .setContentTitle(h.title)
            .setContentText(L("Gehalten – tippen zum Übernehmen"))
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setContentIntent(take)
            .addAction(android.R.drawable.sym_action_call, L("Übernehmen"), take)
            .addAction(0, L("Öffnen"), open)
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(heldId(h.callId), n)
        } catch (e: SecurityException) {
            SipCore.post(L("Benachrichtigung nicht erlaubt: {0}", e.message))
        }
    }

    fun cancelHeld(ctx: Context, callId: String) {
        NotificationManagerCompat.from(ctx).cancel(heldId(callId))
    }

    /** Die MainActivity ist für andere Apps aufrufbar. Nur Intents aus der eigenen Mitteilung kennen diesen Wert. */
    private const val EXTRA_BELEG = "beleg"
    private fun beleg(ctx: Context): String = java.security.MessageDigest.getInstance("SHA-256")
        .digest(("held:" + Settings(ctx).geraeteGeheimnis).toByteArray()).joinToString("") { "%02x".format(it) }

    /** Gehaltenes Gespräch aus dem Intent der eigenen Mitteilung (auch nach einem Neustart der App). */
    fun heldFromIntent(ctx: Context, i: Intent): SipCore.Held? {
        if (i.getStringExtra(EXTRA_BELEG) != beleg(ctx)) return null
        val v = HELD_KEYS.map { i.getStringExtra(it).orEmpty() }
        if (v[0].isEmpty() || !v[3].startsWith("sip")) return null
        return SipCore.Held(v[0], v[1], v[2], v[3], v[4], v[5])
    }

    /** Darf die App Anrufe im Vollbild auf dem Sperrbildschirm zeigen? (Android 14+: Einstellung des Nutzers) */
    fun canFullScreen(ctx: Context): Boolean =
        Build.VERSION.SDK_INT < 34 || ctx.getSystemService(NotificationManager::class.java).canUseFullScreenIntent()
}

/** Ablehnen aus der Benachrichtigung (ohne die App zu öffnen). */
class CallActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(CallNotification.EXTRA_CALL) ?: return
        if (intent.action == CallNotification.ACTION_DECLINE) {
            SipCore.init(context)
            CallNotification.cancel(context, id)
            SipCore.hangup(id, 603)
        } else if (intent.action == CallNotification.ACTION_HANGUP) SipCore.hangup(id)
    }
}
