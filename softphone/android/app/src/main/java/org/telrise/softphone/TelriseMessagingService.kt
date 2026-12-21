package org.telrise.softphone

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * FCM-Nachrichten: neuer Token (wird an Kamailio gemeldet) und eingehende Anrufe (Push vom Relay).
 * Der Push weckt die App; die eigentliche Anrufmeldung kommt danach per SIP-INVITE.
 */
class TelriseMessagingService : FirebaseMessagingService() {

    override fun onNewToken(token: String) {
        SipCore.init(applicationContext)
        Settings(applicationContext).fcmToken = token
        SipCore.startAsync()   // meldet den Token an Kamailio (Anmeldung) und telrise (Mitteilungen)
    }

    override fun onMessageReceived(message: RemoteMessage) {
        SipCore.init(applicationContext)
        val data = message.data
        // Mitteilungen von telrise: Gespräch auf einem anderen Gerät gehalten / nicht mehr gehalten
        if (data["type"] == "held" || data["type"] == "heldEnd" || data["type"] == "server" ||
            data["type"] == "lobby") {
            android.os.Handler(android.os.Looper.getMainLooper()).post { SipCore.onAppEvent(HashMap(data)) }
            return
        }
        // Neue Nachricht (Chat): Mitteilung zeigen, keine SIP-Anmeldung nötig
        if (data["type"] == "chat") {
            android.os.Handler(android.os.Looper.getMainLooper()).post { Chat.push(HashMap(data)) }
            return
        }
        // Abbruch-Push: nichts zu tun, das CANCEL kommt per SIP und beendet die Anzeige (CallNotification)
        if (data["cancel"] == "1" || data["cancel"] == "true") return
        // Anmeldung auffrischen, damit das INVITE ankommt (Kamailio wartet bis 30 s auf die Anmeldung).
        // Nicht startAsync(): das holt telrise ab und legte das Konto neu an, der klingelnde Anruf brach ab.
        // Die Anrufanzeige kommt mit dem INVITE (SipCore → CallNotification), nicht schon mit dem Push.
        SipCore.wake()
    }
}
