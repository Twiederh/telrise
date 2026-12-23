package org.telrise.softphone.ui

import org.telrise.softphone.L
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.telrise.softphone.SipCore

/** Runder Knopf mit Beschriftung darunter (wie in der iOS-App) */
@Composable
fun RoundButton(
    icon: ImageVector,
    label: String,
    color: Color,
    size: Dp = 64.dp,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.alpha(if (enabled) 1f else 0.4f)) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier.size(size).clip(CircleShape).background(color)
                .combinedClickable(enabled = enabled, onClick = onClick)
        ) {
            Icon(icon, contentDescription = label, tint = Color.White, modifier = Modifier.size(size * 0.42f))
        }
        Spacer(Modifier.height(6.dp))
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

private val KEYS = listOf(
    "1" to "", "2" to "ABC", "3" to "DEF",
    "4" to "GHI", "5" to "JKL", "6" to "MNO",
    "7" to "PQRS", "8" to "TUV", "9" to "WXYZ",
    "*" to "", "0" to "+", "#" to "",
)

/** Ziffernfeld 3×4; langes Drücken der 0 gibt „+“ (wie am Handy). */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun Keypad(keySize: Dp = 76.dp, spacing: Dp = 16.dp, onKey: (String) -> Unit) {
    val haptic = LocalHapticFeedback.current
    Column(verticalArrangement = Arrangement.spacedBy(spacing), horizontalAlignment = Alignment.CenterHorizontally) {
        for (row in KEYS.chunked(3)) {
            Row(horizontalArrangement = Arrangement.spacedBy(spacing * 1.5f)) {
                for ((digit, letters) in row) {
                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier.size(keySize).clip(CircleShape)
                            .background(MaterialTheme.colorScheme.surfaceVariant)
                            .combinedClickable(
                                onClick = {
                                    haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                    onKey(digit)
                                },
                                onLongClick = if (digit == "0") ({
                                    haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                                    onKey("+")
                                }) else null,
                            )
                    ) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            Text(digit, fontSize = 30.sp, fontWeight = FontWeight.Normal,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (letters.isNotEmpty()) {
                                Text(letters, fontSize = 10.sp, letterSpacing = 1.5.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f))
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Punkt in Ampelfarbe und Text zum Anmeldestatus */
@Composable
fun RegistrationBadge() {
    SipCore.version.intValue
    val color = when {
        SipCore.regOk -> CallColors.answer
        org.telrise.softphone.Wege.zweitAktiv -> CallColors.held
        SipCore.regStand.first.startsWith("Anmeldung läuft") -> CallColors.held
        SipCore.regStand.first.startsWith("Anmeldung fehlgeschlagen") -> CallColors.hangup
        else -> CallColors.neutral
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(color))
        Spacer(Modifier.width(6.dp))
        Text(if (org.telrise.softphone.Wege.zweitAktiv) L("Angemeldet am Zweitserver") else SipCore.regText, style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
    }
}

/** "sip:+4961…@192.168.20.4" → "+4961…" */
fun peerNumber(peer: String): String = org.telrise.softphone.CallNotification.displayName(peer)
