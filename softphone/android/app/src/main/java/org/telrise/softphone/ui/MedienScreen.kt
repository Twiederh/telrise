package org.telrise.softphone.ui

import org.telrise.softphone.L
import org.telrise.softphone.Sprache
import android.graphics.SurfaceTexture
import android.view.Surface
import android.view.TextureView
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.MarkEmailUnread
import androidx.compose.material.icons.filled.PauseCircle
import androidx.compose.material.icons.filled.Phone
import androidx.compose.material.icons.filled.PlayCircle
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import org.telrise.softphone.Medien
import org.telrise.softphone.SipCore
import java.text.DateFormat
import java.util.Date

private fun dauer(s: Int) = "%d:%02d".format(s / 60, s % 60)

/** Bild der laufenden Videonachricht */
@Composable
private fun VideoNachricht(format: Float) {
    Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp), contentAlignment = Alignment.Center) {
        AndroidView(modifier = Modifier.heightIn(max = bildHoehe()).aspectRatio(format, matchHeightConstraintsFirst = format < 1f), factory = { c ->
            TextureView(c).apply {
                surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                    private var s: Surface? = null
                    override fun onSurfaceTextureAvailable(t: SurfaceTexture, b: Int, h: Int) { s = Surface(t).also { Medien.zeigen(it) } }
                    override fun onSurfaceTextureSizeChanged(t: SurfaceTexture, b: Int, h: Int) {}
                    override fun onSurfaceTextureUpdated(t: SurfaceTexture) {}
                    override fun onSurfaceTextureDestroyed(t: SurfaceTexture): Boolean { Medien.zeigen(null); s?.release(); s = null; return true }
                }
            }
        })
    }
}

/** Voicemail bzw. Aufnahmen: anhören, gehört/neu, löschen, zurückrufen */
@Composable
fun MedienListe(modifier: Modifier, voicemail: Boolean) {
    DisposableEffect(voicemail) { Medien.laden(); onDispose { Medien.stopp() } }
    var weg by remember { mutableStateOf<Medien.Eintrag?>(null) }
    val liste = if (voicemail) Medien.voicemail else Medien.aufnahmen
    val fmt = remember(Sprache.aktiv) { DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT, Sprache.locale) }
    LazyColumn(modifier.fillMaxSize()) {
        if (Medien.fehler.isNotEmpty()) item {
            Text(Medien.fehler, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
        items(liste, key = { it.pfad }) { e ->
            val offen = Medien.spielt == e.pfad
            Column {
                ListItem(
                    modifier = Modifier.clickable { Medien.abspielen(e) },
                    leadingContent = {
                        Icon(if (offen && !Medien.pause) Icons.Filled.PauseCircle else Icons.Filled.PlayCircle,
                            if (offen && !Medien.pause) L("Pause") else L("Abspielen"), tint = CallColors.active)
                    },
                    headlineContent = { Text(e.titel, maxLines = 1, fontWeight = if (e.neu) FontWeight.Bold else FontWeight.Normal) },
                    supportingContent = {
                        Column {
                            Text(fmt.format(Date(e.zeit)) + " · " + dauer(e.sekunden) + (if (e.video) L(" · Video") else "") + (if (e.lokal) L(" · auf diesem Gerät") else ""))
                            if (offen && e.text.isNotEmpty()) Text(e.text, style = MaterialTheme.typography.bodySmall)
                        }
                    },
                    trailingContent = {
                        Row {
                            if (voicemail && !e.neu) IconButton(onClick = { Medien.gehoert(e, false) }) {
                                Icon(Icons.Filled.MarkEmailUnread, L("Als neu markieren"))
                            }
                            if (e.nummer.isNotEmpty()) IconButton(onClick = { SipCore.dial(e.nummer) }) {
                                Icon(Icons.Filled.Phone, L("Zurückrufen"), tint = CallColors.answer)
                            }
                            IconButton(onClick = { weg = e }) { Icon(Icons.Filled.Delete, L("Löschen")) }
                        }
                    },
                )
                if (offen && Medien.bildformat > 0f) VideoNachricht(Medien.bildformat)
                if (offen && Medien.dauer > 0) Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Slider(Medien.position.toFloat(), { Medien.springen(it.toInt()) }, Modifier.weight(1f),
                        valueRange = 0f..Medien.dauer.toFloat())
                    Text(dauer(Medien.position / 1000), Modifier.padding(start = 10.dp), style = MaterialTheme.typography.labelMedium)
                }
                HorizontalDivider()
            }
        }
        if (liste.isEmpty() && !Medien.laedt) item {
            Text(if (voicemail) L("Keine Nachrichten") else L("Keine Aufnahmen"), Modifier.fillMaxWidth().padding(32.dp),
                textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
    weg?.let { e ->
        AlertDialog(onDismissRequest = { weg = null },
            title = { Text(if (voicemail) L("Nachricht löschen?") else L("Aufnahme löschen?")) },
            text = { Text("${e.titel}, ${fmt.format(Date(e.zeit))}") },
            confirmButton = { TextButton(onClick = { Medien.loeschen(e); weg = null }) { Text(L("Löschen")) } },
            dismissButton = { TextButton(onClick = { weg = null }) { Text(L("Abbrechen")) } })
    }
}
