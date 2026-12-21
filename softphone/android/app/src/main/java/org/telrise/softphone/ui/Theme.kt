package org.telrise.softphone.ui

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext

/** Farben für Anrufknöpfe – überall gleich, unabhängig vom Farbschema des Systems */
object CallColors {
    val answer = Color(0xFF34C759)
    val hangup = Color(0xFFFF3B30)
    val held = Color(0xFFFF9500)
    val neutral = Color(0xFF8E8E93)
    val active = Color(0xFF0A84FF)
}

/** Material 3, ab Android 12 mit den Farben des Hintergrundbilds (Material You). */
@Composable
fun TelriseTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val ctx = LocalContext.current
    val colors = when {
        Build.VERSION.SDK_INT >= 31 -> if (dark) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
        dark -> darkColorScheme()
        else -> lightColorScheme()
    }
    MaterialTheme(colorScheme = colors, content = content)
}
