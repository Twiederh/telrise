package org.telrise.softphone.ui

import org.telrise.softphone.L
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.runtime.remember
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Chat
import androidx.compose.material.icons.filled.ArrowDownward
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.Phone
import androidx.compose.material.icons.filled.PhoneForwarded
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import org.telrise.softphone.Chat
import org.telrise.softphone.Kollegen
import org.telrise.softphone.Settings
import org.telrise.softphone.SipCore
import org.telrise.softphone.TelriseApi

internal fun farbe(zustand: String): Color = when (zustand) {
    "frei" -> CallColors.answer
    "klingelt" -> Color(0xFFFFCC00)
    "spricht" -> CallColors.hangup
    "gehalten" -> CallColors.held
    "termin" -> Color(0xFFAF52DE)
    else -> CallColors.neutral
}

internal fun wort(k: Kollegen.Kollege): String = when (k.zustand) {
    "frei" -> L("Frei")
    "klingelt" -> L("Klingelt")
    "spricht" -> L("Spricht")
    "gehalten" -> L("Hält ein Gespräch")
    "termin" -> if (k.bis.isEmpty()) L("Im Termin") else L("Im Termin bis {0}", k.bis)
    else -> L("Unbekannt")
}

/** Tab „Kollegen“: Zustand jedes Anschlusses, Anrufen, Nachricht, Heranholen; „Anpassen“ für Reihenfolge und Ausblenden */
@Composable
fun KollegenScreen(modifier: Modifier, onNachricht: (String) -> Unit) {
    val ctx = LocalContext.current
    var anpassen by rememberSaveable { mutableStateOf(false) }
    // Der Stand wird nur verfolgt, solange die Liste zu sehen ist
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val o = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) Kollegen.sichtbar(true)
            if (e == Lifecycle.Event.ON_PAUSE) Kollegen.sichtbar(false)
        }
        owner.lifecycle.addObserver(o)
        onDispose { owner.lifecycle.removeObserver(o); Kollegen.sichtbar(false) }
    }
    var neueGruppe by remember { mutableStateOf<Kollegen.Kollege?>(null) }
    var umbenennen by remember { mutableStateOf<String?>(null) }
    neueGruppe?.let { k -> NameDialog(L("Neue Gruppe"), "", { neueGruppe = null }) { Kollegen.einordnen(k, it) } }
    umbenennen?.let { g -> NameDialog(L("Gruppe umbenennen"), g, { umbenennen = null }) { if (it != g) Kollegen.gruppeUmbenennen(g, it) } }
    val liste = if (anpassen) Kollegen.liste else Kollegen.liste.filter { !it.ausgeblendet }
    LazyColumn(modifier.fillMaxSize()) {
        item {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(if (anpassen) L("Reihenfolge und Auswahl") else "", Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
                TextButton(onClick = { anpassen = !anpassen }) {
                    if (!anpassen) Icon(Icons.Filled.Tune, null, Modifier.padding(end = 6.dp).size(18.dp))
                    Text(if (anpassen) L("Fertig") else L("Anpassen"))
                }
            }
            if (Kollegen.fehler.isNotEmpty()) Text(Kollegen.fehler, Modifier.padding(horizontal = 16.dp),
                color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
        if (anpassen) item {
            ListItem(headlineContent = { Text(L("Unsichtbar")) },
                supportingContent = {
                    Text(if (Kollegen.unsichtbarFest) L("Vom Administrator festgelegt") else L("Andere sehen den Zustand Ihrer Nummer nicht"))
                },
                trailingContent = {
                    Switch(Kollegen.unsichtbar, { Kollegen.setzeUnsichtbar(it) }, enabled = !Kollegen.unsichtbarFest)
                })
            TextButton(modifier = Modifier.padding(horizontal = 8.dp), onClick = {
                val base = TelriseApi.baseUrl(Settings(ctx))
                try { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("$base/me"))) } catch (e: Exception) {
                    SipCore.post(L("Benutzerseite lässt sich nicht öffnen"))
                }
            }) { Text(L("Kalender und mehr auf der Benutzerseite")) }
            HorizontalDivider()
        }
        for ((gruppe, leute) in Kollegen.abschnitte(liste)) {
            val offen = gruppe == null || gruppe !in Kollegen.zu
            if (gruppe != null) item(key = "g:$gruppe") {
                GruppenKopf(gruppe, leute.size, offen, anpassen) { umbenennen = gruppe }
                HorizontalDivider()
            }
            if (offen) items(leute, key = { it.nummer }) { k ->
                ListItem(
                    leadingContent = {
                        if (anpassen && Kollegen.kannGruppen) GruppenWahl(k) { neueGruppe = k }
                        else Box(Modifier.size(14.dp).clip(CircleShape).background(farbe(k.zustand)))
                    },
                    headlineContent = { Text(k.titel, maxLines = 1) },
                    supportingContent = { Text(if (k.name.isEmpty()) wort(k) else "${k.nummer} · ${wort(k)}", maxLines = 1) },
                    trailingContent = {
                        Row {
                            if (anpassen) {
                                IconButton(onClick = { Kollegen.verschieben(k, -1) }) { Icon(Icons.Filled.ArrowUpward, L("Nach oben")) }
                                IconButton(onClick = { Kollegen.verschieben(k, 1) }) { Icon(Icons.Filled.ArrowDownward, L("Nach unten")) }
                                IconButton(onClick = { Kollegen.ausblenden(k, !k.ausgeblendet) }) {
                                    Icon(if (k.ausgeblendet) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                                        if (k.ausgeblendet) L("Einblenden") else L("Ausblenden"))
                                }
                            } else {
                                if (Kollegen.heranholen && k.zustand == "klingelt") {
                                    IconButton(onClick = { SipCore.dial("**${k.nummer}") }) {
                                        Icon(Icons.Filled.PhoneForwarded, L("Anruf heranholen"), tint = CallColors.held)
                                    }
                                }
                                if (Chat.an && Chat.ziele.any { it.nummer == Chat.normal(k.nummer) }) {
                                    IconButton(onClick = { onNachricht(k.nummer) }) { Icon(Icons.AutoMirrored.Filled.Chat, L("Nachricht")) }
                                }
                                IconButton(onClick = { SipCore.dial(k.nummer) }) { Icon(Icons.Filled.Phone, L("Anrufen"), tint = CallColors.answer) }
                            }
                        }
                    },
                )
                HorizontalDivider()
            }
        }
        if (liste.isEmpty() && Kollegen.geladen && Kollegen.fehler.isEmpty()) item {
            Text(L("Keine Einträge"), Modifier.fillMaxWidth().padding(32.dp), textAlign = TextAlign.Center,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** Überschrift einer Gruppe: antippen klappt auf und zu, beim Anpassen mit Menü */
@Composable
private fun GruppenKopf(gruppe: String, anzahl: Int, offen: Boolean, anpassen: Boolean, umbenennen: () -> Unit) {
    var menue by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
        .clickable(onClickLabel = if (offen) L("Zuklappen") else L("Aufklappen")) { Kollegen.umklappen(gruppe) }
        .padding(start = 12.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(if (offen) Icons.Filled.ExpandMore else Icons.Filled.ChevronRight, null)
        Text(gruppe.ifEmpty { L("Ohne Gruppe") }, Modifier.padding(start = 8.dp).weight(1f, fill = false),
            style = MaterialTheme.typography.titleSmall, maxLines = 1)
        Text("$anzahl", Modifier.padding(start = 8.dp), style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (anpassen && gruppe.isNotEmpty()) {
            Spacer(Modifier.weight(1f))
            Box {
                IconButton(onClick = { menue = true }) { Icon(Icons.Filled.MoreVert, L("Gruppe bearbeiten")) }
                DropdownMenu(menue, { menue = false }) {
                    DropdownMenuItem({ Text(L("Umbenennen …")) }, { menue = false; umbenennen() })
                    if (Kollegen.gruppen.firstOrNull() != gruppe) DropdownMenuItem({ Text(L("Nach oben")) }, { menue = false; Kollegen.gruppeVerschieben(gruppe, -1) })
                    if (Kollegen.gruppen.lastOrNull() != gruppe) DropdownMenuItem({ Text(L("Nach unten")) }, { menue = false; Kollegen.gruppeVerschieben(gruppe, 1) })
                    DropdownMenuItem({ Text(L("Gruppe auflösen")) }, { menue = false; Kollegen.gruppeUmbenennen(gruppe, "") })
                }
            }
        }
    }
}

@Composable
private fun GruppenWahl(k: Kollegen.Kollege, neu: () -> Unit) {
    var menue by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { menue = true }) { Icon(if (k.gruppe.isEmpty()) Icons.Outlined.Folder else Icons.Filled.Folder, L("Gruppe")) }
        DropdownMenu(menue, { menue = false }) {
            for (g in Kollegen.gruppen) DropdownMenuItem({ Text(g) }, { menue = false; Kollegen.einordnen(k, g) },
                trailingIcon = { if (g == k.gruppe) Icon(Icons.Filled.Check, null) })
            if (k.gruppe.isNotEmpty()) DropdownMenuItem({ Text(L("Aus der Gruppe nehmen")) }, { menue = false; Kollegen.einordnen(k, "") })
            DropdownMenuItem({ Text(L("Neue Gruppe …")) }, { menue = false; neu() })
        }
    }
}

@Composable
private fun NameDialog(titel: String, anfang: String, zu: () -> Unit, fertig: (String) -> Unit) {
    var name by remember { mutableStateOf(anfang) }
    AlertDialog(onDismissRequest = zu, title = { Text(titel) },
        text = { OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(L("Name der Gruppe")) }, singleLine = true) },
        confirmButton = { TextButton(enabled = name.isNotBlank(), onClick = { fertig(name.trim()); zu() }) { Text(L("Speichern")) } },
        dismissButton = { TextButton(onClick = zu) { Text(L("Abbrechen")) } })
}
