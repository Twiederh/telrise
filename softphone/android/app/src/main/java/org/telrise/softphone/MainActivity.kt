package org.telrise.softphone

import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import org.telrise.softphone.ui.TelriseTheme
import org.telrise.softphone.ui.MainScreen

/** Startseite (Compose): Telefon mit Wähltastatur bzw. Gesprächskarte, Anrufliste, Protokoll. */
class MainActivity : AppCompatActivity() {

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        SipCore.init(applicationContext)
        setContent { TelriseTheme { MainScreen() } }
        requestNeededPermissions()
        ContextCompat.startForegroundService(this, Intent(this, TelriseSipService::class.java))
        handleCallIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleCallIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        // Nach dem Gespräch nicht mehr über dem Sperrbildschirm bleiben
        SipCore.onChange = { if (SipCore.calls.isEmpty()) showOverLockScreen(false) }
    }

    override fun onPause() {
        super.onPause()
        SipCore.onChange = null
    }

    private fun showOverLockScreen(on: Boolean) {
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(on)
            setTurnScreenOn(on)
        }
    }

    /** Aus der Anrufbenachrichtigung: über dem Sperrbildschirm zeigen, bei "Annehmen" gleich annehmen. */
    private fun handleCallIntent(i: Intent?) {
        if (i == null) return
        val answer = i.action == CallNotification.ACTION_ANSWER
        if (answer || i.getBooleanExtra(CallNotification.EXTRA_INCOMING, false)) showOverLockScreen(true)
        if (i.action == CallNotification.ACTION_TAKEOVER) {
            CallNotification.heldFromIntent(this, i)?.let { SipCore.takeOver(it) }
            i.action = null
            return
        }
        if (i.action == Chat.ACTION_CHAT) {
            i.getStringExtra(Chat.EXTRA_VON)?.let { Chat.oeffnen(it) }
            i.action = null
            return
        }
        if (answer) {
            val id = i.getStringExtra(CallNotification.EXTRA_CALL) ?: return
            CallNotification.cancel(this, id)
            SipCore.answer(id)
            i.action = null   // bei Drehen/Neuaufbau nicht erneut annehmen
        }
    }

    private fun requestNeededPermissions() {
        val wanted = mutableListOf(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33) wanted.add(Manifest.permission.POST_NOTIFICATIONS)
        val missing = wanted.filter {
            ContextCompat.checkSelfPermission(this, it) != android.content.pm.PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) permissions.launch(missing.toTypedArray())
    }
}
