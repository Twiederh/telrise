package org.telrise.softphone

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat

/**
 * Vordergrunddienst: hält die Anmeldung, solange die App im Speicher ist. Ohne ihn beendet Android den
 * Prozess im Hintergrund und die App ist nicht mehr erreichbar. Anrufe bei gesperrtem Gerät folgen mit FCM.
 *
 * Diensttyp (Vorgaben von Google Play): ohne Gespräch `specialUse` (SIP-Anmeldung, in der Play Console
 * begründet), während eines Gesprächs `phoneCall` und, mit Mikrofonfreigabe, `microphone` (sonst schaltet
 * Android das Mikrofon im Hintergrund stumm). `dataSync` endete unter Android 15 nach 6 Stunden.
 */
class TelriseSipService : Service() {

    private var stufe: Int? = null

    override fun onCreate() {
        super.onCreate()
        kanal()
        instanz = this
        vordergrund(SipCore.gespraechsStufe())
    }

    private fun kanal() = getSystemService(NotificationManager::class.java)
        .createNotificationChannel(NotificationChannel(CHANNEL, "Softphone", NotificationManager.IMPORTANCE_LOW))

    /** Sprache gewechselt: Mitteilung neu schreiben, der Diensttyp bleibt */
    fun neuBeschriften() {
        kanal()
        val s = stufe ?: return
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, mitteilung(s > 0))
    }

    private fun mitteilung(gespraech: Boolean): Notification = NotificationCompat.Builder(this, CHANNEL)
        .setContentTitle("Telrise Softphone")
        .setContentText(if (gespraech) L("Gespräch läuft") else L("Bereit für Anrufe"))
        .setSmallIcon(android.R.drawable.stat_sys_phone_call)
        .setOngoing(true)
        .apply { if (gespraech) CallNotification.laufend(this@TelriseSipService)?.let { setStyle(it) } }
        .build()

    override fun onDestroy() {
        if (instanz === this) instanz = null
        super.onDestroy()
    }

    /**
     * Setzt Text und Diensttyp passend zum Gesprächszustand (Hauptthread): 0 kein Gespräch, 1 klingelt oder
     * wählt (phoneCall), 2 verbunden (phoneCall + Mikrofon). Das Mikrofon erst beim Verbinden, weil Android es
     * beim Klingeln aus dem Hintergrund (Push) oft noch nicht erlaubt.
     */
    fun vordergrund(neu: Int) {
        if (stufe == neu) return
        val gespraech = neu > 0
        val n = mitteilung(gespraech)
        if (Build.VERSION.SDK_INT < 29) {
            startForeground(NOTIFICATION_ID, n)
            stufe = neu
            return
        }
        val typ = if (neu == 2) {
            val mikro = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL or
                (if (mikro && Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)
        } else if (gespraech) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL
        } else if (Build.VERSION.SDK_INT >= 34) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            // vor Android 14 gibt es specialUse nicht (und keine Prüfung des Typs)
            ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL
        }
        try {
            startForeground(NOTIFICATION_ID, n, typ)
        } catch (e: Exception) {
            // z. B. Mikrofon aus dem Hintergrund nicht erlaubt: dann wenigstens als Telefonat weiter
            Log.w("Telrise", "Vordergrunddienst Typ $typ abgelehnt: ${e.message}")
            if (gespraech) {
                try {
                    startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL)
                } catch (e2: Exception) {
                    Log.w("Telrise", "Vordergrunddienst phoneCall abgelehnt: ${e2.message}")
                }
            }
        }
        stufe = neu
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        SipCore.init(applicationContext)
        // FCM-Token holen (ändert sich selten); danach ist das Konto mit Push-Parametern angemeldet
        com.google.firebase.messaging.FirebaseMessaging.getInstance().token.addOnSuccessListener { token ->
            val s = Settings(applicationContext)
            if (s.fcmToken != token) {
                s.fcmToken = token
                SipCore.startAsync()
            }
        }
        SipCore.startAsync()
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val CHANNEL = "sip"
        private const val NOTIFICATION_ID = 1

        /** Laufender Dienst (Hauptthread), damit SipCore den Typ beim Gesprächsbeginn/-ende umstellt. */
        var instanz: TelriseSipService? = null
            private set
    }
}
