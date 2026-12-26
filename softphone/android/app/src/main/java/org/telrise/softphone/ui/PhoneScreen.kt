package org.telrise.softphone.ui

import org.telrise.softphone.L
import android.content.Context
import android.content.Intent
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Backspace
import androidx.compose.material.icons.filled.CallReceived
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Dialpad
import androidx.compose.material.icons.filled.Keyboard
import androidx.compose.material.icons.filled.Groups
import androidx.compose.material.icons.filled.Phone
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material.icons.filled.Voicemail
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.telrise.softphone.CallNotification
import org.telrise.softphone.Settings
import org.telrise.softphone.SipCore

/**
 * Startseite wie in der iOS-App: Nebenstelle und Anmeldestatus, gehaltene Gespräche anderer Geräte zum Übernehmen,
 * Wähltastatur – oder während eines Gesprächs die Gesprächskarte.
 */
@Composable
fun PhoneScreen(modifier: Modifier = Modifier, dialRequest: String?, onDialConsumed: () -> Unit) {
    SipCore.version.intValue
    val ctx = LocalContext.current
    val s = remember { Settings(ctx) }
    // Mit Bild so breit wie möglich, sonst bleiben Wählfeld und Karten in der Mitte beieinander
    val bild = SipCore.calls.values.any { it.established && !it.held && it.videoLaeuft }
    Column(
        modifier = modifier.fillMaxWidth().verticalScroll(rememberScrollState()).wrapContentWidth()
            .widthIn(max = if (bild) 1100.dp else 520.dp).fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(if (s.extension.isEmpty()) "Telrise Softphone" else L("Nebenstelle {0}", s.extension),
                style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(4.dp))
            RegistrationBadge()
            if (s.provisioningStatus.isNotEmpty()) {
                Text(L(s.provisioningStatus), style = MaterialTheme.typography.labelSmall, textAlign = TextAlign.Center,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }

        // Android 14+: Vollbild bei gesperrtem Gerät muss der Nutzer erlauben
        if (!CallNotification.canFullScreen(ctx)) {
            Hint(L("Anrufe bei gesperrtem Gerät erscheinen nur klein. Vollbild-Benachrichtigungen erlauben?"), L("Erlauben")) {
                ctx.startActivity(Intent(android.provider.Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT)
                    .setData(android.net.Uri.parse("package:${ctx.packageName}")))
            }
        }

        val alle = SipCore.calls.values.toList()
        val klingeln = alle.filter { it.incoming && !it.established }
        val call = alle.firstOrNull { it.established && !it.held } ?: alle.firstOrNull { !it.incoming && !it.established }
            ?: alle.firstOrNull { it.established }
        if (alle.isNotEmpty()) {
            // Zweiter Anruf während eines Gesprächs: eigene Karte mit Annehmen und Ablehnen, das laufende wird dann gehalten
            for (k in klingeln) CallCard(k)
            if (call != null) CallCard(call)
            for (other in alle) if (other !== call && other !in klingeln) OtherCallRow(other)
            if (SipCore.konferenzMoeglich) {
                androidx.compose.material3.Button(onClick = { SipCore.konferenz() }) {
                    Icon(Icons.Filled.Groups, null)
                    Spacer(Modifier.width(8.dp))
                    Text(L("Konferenz ({0} Gespräche)", alle.count { it.established }))
                }
            }
        } else {
            for (h in SipCore.held.values.toList()) HeldCard(h)
            Dialer(ctx, dialRequest, onDialConsumed)
        }
    }
}

@Composable
private fun Hint(text: String, action: String, onClick: () -> Unit) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
            Spacer(Modifier.width(8.dp))
            OutlinedButton(onClick = onClick) { Text(action) }
        }
    }
}

/** Gespräch, das ein anderes Gerät der Nummer hält – Übernehmen oder Ausblenden */
@Composable
private fun HeldCard(h: SipCore.Held) {
    Card(Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp)) {
        Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(h.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(L("Gehalten – hier übernehmen"), style = MaterialTheme.typography.labelMedium, color = CallColors.held)
            }
            FilledIconButton(onClick = { SipCore.dismissHeld(h.callId) },
                colors = IconButtonDefaults.filledIconButtonColors(containerColor = CallColors.neutral)) {
                Icon(Icons.Filled.Close, L("Ausblenden"), tint = Color.White)
            }
            Spacer(Modifier.width(8.dp))
            FilledIconButton(onClick = { SipCore.takeOver(h) },
                colors = IconButtonDefaults.filledIconButtonColors(containerColor = CallColors.answer)) {
                Icon(Icons.Filled.CallReceived, L("Übernehmen"), tint = Color.White)
            }
        }
    }
}

@Composable
private fun OtherCallRow(c: SipCore.Call) {
    Card(Modifier.fillMaxWidth()) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(SipCore.titel(c), modifier = Modifier.weight(1f), maxLines = 1)
            Text(if (c.held) L("Gehalten") else L(c.state), style = MaterialTheme.typography.labelMedium,
                color = if (c.held) CallColors.held else MaterialTheme.colorScheme.onSurfaceVariant)
            if (c.held) {
                Spacer(Modifier.width(8.dp))
                OutlinedButton(onClick = { SipCore.hold(c.id, false) }) { Text(L("Fortsetzen")) }
            }
        }
    }
}

private fun lastDialed(ctx: Context) = ctx.getSharedPreferences("telrise", Context.MODE_PRIVATE).getString("lastDialed", "") ?: ""
private fun setLastDialed(ctx: Context, v: String) =
    ctx.getSharedPreferences("telrise", Context.MODE_PRIVATE).edit().putString("lastDialed", v).apply()

/** Nummer oder Adresse (name@domain) für die Wahl bereinigen; „,,PIN“ aus einem Link bleibt */
private fun cleanDial(raw: String, address: Boolean): String {
    val (n, pin) = org.telrise.softphone.Eingabe.nachwahl(raw)
    val rein = if (address) org.telrise.softphone.Eingabe.rein(n) else n.filter { it in '0'..'9' || it in "+*#" }
    return if (rein.isEmpty() || pin.isEmpty()) rein else "$rein,,${pin.dropLast(1)}"
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun Dialer(ctx: Context, dialRequest: String?, onDialConsumed: () -> Unit) {
    var number by remember { mutableStateOf("") }
    var addressMode by remember { mutableStateOf(false) }
    // Nummer aus der Anrufliste übernehmen
    androidx.compose.runtime.LaunchedEffect(dialRequest) {
        if (dialRequest != null) {
            number = dialRequest
            addressMode = dialRequest.contains('@')
            onDialConsumed()
        }
    }

    fun dial(video: Boolean = false) {
        if (number.isEmpty()) {                    // leer + Anrufen = Wahlwiederholung (erst anzeigen)
            number = lastDialed(ctx)
            addressMode = number.contains('@')
            return
        }
        val n = cleanDial(number, addressMode)
        if (n.isEmpty()) return
        setLastDialed(ctx, n)
        SipCore.dial(n, video)
        number = ""
        addressMode = false
    }

    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Row(Modifier.fillMaxWidth().height(56.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { addressMode = !addressMode; if (!addressMode) number = cleanDial(number, false) }) {
                Icon(if (addressMode) Icons.Filled.Dialpad else Icons.Filled.Keyboard,
                    if (addressMode) L("Ziffernfeld") else L("Adresse eingeben"),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                if (addressMode) {
                    TextField(
                        value = number, onValueChange = { number = it }, singleLine = true,
                        placeholder = { Text("name@domain") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Go),
                        keyboardActions = KeyboardActions(onGo = { dial() }),
                        colors = TextFieldDefaults.colors(focusedContainerColor = Color.Transparent,
                            unfocusedContainerColor = Color.Transparent),
                        textStyle = MaterialTheme.typography.titleLarge.copy(textAlign = TextAlign.Center),
                    )
                } else {
                    Text(number, fontSize = if (number.length > 14) 26.sp else 34.sp, maxLines = 1)
                }
            }
            Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                if (number.isNotEmpty() && !addressMode) {
                    Icon(Icons.AutoMirrored.Filled.Backspace, L("Löschen"),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.size(28.dp).combinedClickable(
                            onClick = { number = number.dropLast(1) },
                            onLongClick = { number = "" }))
                }
            }
        }
        if (!addressMode) Keypad { number += it }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(24.dp)) {
            val vm = Settings(ctx).voicemail
            Box(Modifier.size(56.dp), contentAlignment = Alignment.Center) {
                if (vm.isNotEmpty() && number.isEmpty()) {
                    IconButton(onClick = { SipCore.dial(vm) }) {
                        Icon(Icons.Filled.Voicemail, L("Voicemail anrufen"), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            RoundButton(Icons.Filled.Phone, if (number.isEmpty()) L("Wahlwiederholung") else L("Anrufen"),
                CallColors.answer, size = 76.dp, enabled = number.isNotEmpty() || lastDialed(ctx).isNotEmpty()) { dial() }
            Box(Modifier.size(56.dp), contentAlignment = Alignment.Center) {
                if (number.isNotEmpty() && Settings(ctx).video) {
                    IconButton(onClick = { dial(true) }) {
                        Icon(Icons.Filled.Videocam, L("Mit Video anrufen"), tint = CallColors.answer)
                    }
                }
            }
        }
    }
}
