package org.telrise.softphone.ui

import org.telrise.softphone.L
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CallEnd
import androidx.compose.material.icons.filled.Dialpad
import androidx.compose.material.icons.filled.FiberManualRecord
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.Phone
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.Voicemail
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.telrise.softphone.SipCore
import kotlinx.coroutines.delay

/** Gesprächskarte wie in der iOS-App: Name, Status/Dauer und die Knöpfe je nach Phase. */
@Composable
fun CallCard(call: SipCore.Call) {
    SipCore.version.intValue
    var showKeypad by remember(call.id) { mutableStateOf(false) }
    var dtmf by remember(call.id) { mutableStateOf("") }
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(call.id, call.established) {
        while (call.established) {
            now = System.currentTimeMillis()
            delay(1000)
        }
    }
    val incoming = call.incoming && !call.established
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(24.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh),
    ) {
        Column(
            Modifier.fillMaxWidth().padding(20.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(SipCore.titel(call), style = MaterialTheme.typography.headlineSmall, maxLines = 1,
                    overflow = TextOverflow.Ellipsis)
                val status = when {
                    incoming -> L("Eingehender Anruf")
                    !call.established -> L(call.state) + " …"
                    else -> {
                        val secs = ((now - call.startedAt) / 1000).coerceAtLeast(0)
                        val d = "%d:%02d".format(secs / 60, secs % 60)
                        if (call.held) L("Gehalten · {0} – an einem anderen Gerät übernehmbar", d) else d
                    }
                }
                val nr = peerNumber(call.peer)
                if (nr != SipCore.titel(call)) Text(nr, style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(status, style = MaterialTheme.typography.bodyMedium,
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                    color = if (call.held) CallColors.held else MaterialTheme.colorScheme.onSurfaceVariant)
                if (call.established) Text(verbindung(call.info), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (call.established && !call.held && call.videoLaeuft) VideoBild(call)

            when {
                incoming -> Row(horizontalArrangement = Arrangement.spacedBy(28.dp)) {
                    RoundButton(Icons.Filled.Voicemail, L("Voicemail"), CallColors.neutral) { SipCore.declineToVoicemail(call.id) }
                    RoundButton(Icons.Filled.CallEnd, L("Ablehnen"), CallColors.hangup) { SipCore.hangup(call.id, 603) }
                    RoundButton(Icons.Filled.Phone, L("Annehmen"), CallColors.answer) { SipCore.answer(call.id) }
                }
                !call.established -> Row(horizontalArrangement = Arrangement.spacedBy(28.dp)) {
                    RoundButton(Icons.AutoMirrored.Filled.VolumeUp, L("Lautsprecher"),
                        if (SipCore.speakerOn) CallColors.active else CallColors.neutral) { SipCore.toggleSpeaker() }
                    RoundButton(Icons.Filled.CallEnd, L("Auflegen"), CallColors.hangup) { SipCore.hangup(call.id, 0) }
                }
                else -> {
                    if (showKeypad) {
                        Text(dtmf.ifEmpty { " " }, style = MaterialTheme.typography.titleLarge, maxLines = 1)
                        Keypad(keySize = 64.dp, spacing = 12.dp) { key ->
                            if (key == "+") return@Keypad          // „+“ gibt es als Tonwahl nicht
                            dtmf += key
                            SipCore.dtmf(call.id, key[0])
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                        RoundButton(Icons.Filled.MicOff, L("Stumm"),
                            if (call.muted) CallColors.held else CallColors.neutral) { SipCore.mute(call.id, !call.muted) }
                        RoundButton(Icons.Filled.Dialpad, if (showKeypad) L("Ausblenden") else L("Tastatur"),
                            if (showKeypad) CallColors.active else CallColors.neutral) { showKeypad = !showKeypad }
                        RoundButton(Icons.AutoMirrored.Filled.VolumeUp, L("Lautsprecher"),
                            if (SipCore.speakerOn) CallColors.active else CallColors.neutral) { SipCore.toggleSpeaker() }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                        RoundButton(if (call.held) Icons.Filled.PlayArrow else Icons.Filled.Pause,
                            if (call.held) L("Fortsetzen") else L("Halten"),
                            if (call.held) CallColors.held else CallColors.neutral) { SipCore.hold(call.id, !call.held) }
                        if (call.video and 1 != 0 && !call.held) VideoKnopf(call)
                        SipCore.aufnahme?.let { an ->
                            if (!call.held) RoundButton(Icons.Filled.FiberManualRecord, if (an) L("Aufnahme aus") else L("Aufnehmen"),
                                if (an) CallColors.hangup else CallColors.neutral) { SipCore.aufnahmeSchalten() }
                        }
                        RoundButton(Icons.Filled.CallEnd, L("Auflegen"), CallColors.hangup) { SipCore.hangup(call.id, 0) }
                    }
                }
            }
        }
    }
}

/** "codec=G722/16000 menc=srtp vcodec=H265" → "G.722 16 kHz · H.265 · SRTP" */
fun verbindung(info: String): String {
    val w = info.split(' ').mapNotNull { t -> t.split('=', limit = 2).takeIf { it.size == 2 }?.let { it[0] to it[1] } }.toMap()
    val a = w["codec"].orEmpty().split('/')
    val hz = a.getOrNull(1)?.toIntOrNull() ?: 0
    return listOfNotNull(
        a[0].takeIf { it.isNotEmpty() && it != "-" }?.let { if (it == "G722") "G.722" else it }?.let { if (hz > 0) "$it ${hz / 1000} kHz" else it },
        w["vcodec"]?.takeIf { it != "-" }?.let { when (it) { "H264" -> "H.264"; "H265" -> "H.265"; else -> it } },
        if (w["menc"] == "srtp") "SRTP" else null,
    ).joinToString(" · ")
}
