package org.telrise.softphone

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.ContactsContract.PhoneLookup
import androidx.compose.runtime.mutableStateMapOf
import androidx.core.content.ContextCompat
import java.util.concurrent.Executors

/** Namen zu Rufnummern aus den Kontakten des Geräts (nur mit der Einstellung und der Berechtigung). */
object Kontakte {
    private val namen = mutableStateMapOf<String, String>()      // "" = kein Kontakt
    private val fragt = HashSet<String>()
    private val bg = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    fun erlaubt(ctx: Context): Boolean =
        ContextCompat.checkSelfPermission(ctx, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    fun vergessen() { namen.clear(); fragt.clear() }

    /** Name aus dem Speicher; sonst null und im Hintergrund nachschlagen (Hauptthread). */
    fun name(ctx: Context, nummer: String): String? {
        namen[nummer]?.let { return it.ifEmpty { null } }
        if (nummer.length < 4 || nummer.any { it !in '0'..'9' && it != '+' }) return null
        if (!Settings(ctx).kontakte || !erlaubt(ctx) || !fragt.add(nummer)) return null
        val app = ctx.applicationContext
        bg.execute {
            val n = nachschlagen(app, nummer)
            main.post { namen[nummer] = n.orEmpty() }
        }
        return null
    }

    fun nachschlagen(ctx: Context, nummer: String): String? {
        if (!Settings(ctx).kontakte || !erlaubt(ctx)) return null
        return try {
            ctx.contentResolver.query(Uri.withAppendedPath(PhoneLookup.CONTENT_FILTER_URI, Uri.encode(nummer)),
                arrayOf(PhoneLookup.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
        } catch (e: Exception) {
            null
        }
    }
}
