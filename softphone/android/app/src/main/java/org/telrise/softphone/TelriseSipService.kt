package org.telrise.softphone

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat

/**
 * Vordergrunddienst: hält die Anmeldung, solange die App im Speicher ist. Ohne ihn beendet Android den
 * Prozess im Hintergrund und die App ist nicht mehr erreichbar. Anrufe bei gesperrtem Gerät folgen mit FCM.
 */
class TelriseSipService : Service() {

    override fun onCreate() {
        super.onCreate()
        val channel = NotificationChannel(CHANNEL, "Softphone", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        val n: Notification = NotificationCompat.Builder(this, CHANNEL)
            .setContentTitle("Telrise Softphone")
            .setContentText("Bereit für Anrufe")
            .setSmallIcon(android.R.drawable.stat_sys_phone_call)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIFICATION_ID, n)
        }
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
    }
}
