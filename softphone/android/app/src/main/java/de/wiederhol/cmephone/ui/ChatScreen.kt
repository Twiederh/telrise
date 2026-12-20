package de.wiederhol.cmephone.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Badge
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import de.wiederhol.cmephone.Chat
import java.text.DateFormat
import java.util.Date

private fun zeit(t: Double): String =
    DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date((t * 1000).toLong()))

/** Tab „Nachrichten“: Unterhaltungen bzw. der Verlauf mit einem Kollegen. */
@Composable
fun ChatScreen(modifier: Modifier) {
    // Nur solange der Tab im Vordergrund ist, gilt eine offene Unterhaltung als gelesen
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val o = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) { Chat.sichtbar = true; Chat.laden(); Chat.zieleLaden() }
            if (e == Lifecycle.Event.ON_PAUSE) Chat.sichtbar = false
        }
        owner.lifecycle.addObserver(o)
        onDispose { owner.lifecycle.removeObserver(o); Chat.sichtbar = false }
    }
    val nr = Chat.offen
    if (nr != null) Verlauf(modifier, nr) else Liste(modifier)
}

@Composable
private fun Liste(modifier: Modifier) {
    var auswahl by remember { mutableStateOf(false) }
    val gruppen = Chat.nachrichten.groupBy { Chat.gegenueber(it) }.entries.sortedByDescending { it.value.last().id }
    Box(modifier.fillMaxSize()) {
        if (gruppen.isEmpty()) {
            Text(Chat.fehler.ifEmpty { "Keine Nachrichten" }, Modifier.align(Alignment.Center).padding(24.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        LazyColumn(Modifier.fillMaxSize()) {
            items(gruppen, key = { it.key }) { (nr, liste) ->
                val offen = liste.count { it.an == Chat.ich && !it.gelesen }
                ListItem(
                    modifier = Modifier.clickable { Chat.offen = nr },
                    headlineContent = { Text(Chat.name(nr)) },
                    supportingContent = { Text(liste.last().text, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    trailingContent = {
                        Column(horizontalAlignment = Alignment.End) {
                            Text(zeit(liste.last().zeit), style = MaterialTheme.typography.labelSmall)
                            if (offen > 0) Badge { Text("$offen") }
                        }
                    },
                )
                HorizontalDivider()
            }
        }
        FloatingActionButton(onClick = { Chat.zieleLaden(); auswahl = true },
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp)) { Icon(Icons.Filled.Edit, "Neue Nachricht") }
    }
    if (auswahl) {
        AlertDialog(
            onDismissRequest = { auswahl = false },
            title = { Text("Neue Nachricht an") },
            text = {
                val eigene = Chat.eigeneAdresse
                if (Chat.ziele.isEmpty() && eigene == null) Text("Keine Kollegen mit App") else LazyColumn {
                    if (eigene != null) item { AdressEingabe(eigene) { auswahl = false; Chat.offen = it } }
                    items(Chat.ziele) { z ->
                        ListItem(modifier = Modifier.clickable { auswahl = false; Chat.offen = z.nummer },
                            headlineContent = { Text(z.titel) }, supportingContent = { Text(z.anzeige) })
                    }
                }
            },
            confirmButton = { TextButton(onClick = { auswahl = false }) { Text("Abbrechen") } },
        )
    }
}

/** Nachricht an eine Adresse draußen (name@domain); nur sichtbar, wenn cme-web das anbietet */
@Composable
private fun AdressEingabe(eigene: String, gewaehlt: (String) -> Unit) {
    var adresse by remember { mutableStateOf("") }
    Column(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
        OutlinedTextField(adresse, { adresse = it }, Modifier.fillMaxWidth(), enabled = eigene.isNotEmpty(),
            placeholder = { Text("name@domain") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
            supportingText = {
                Text(if (eigene.isEmpty()) "Für diese Nummer ist keine Adresse eingetragen." else "Absender: $eigene")
            },
            trailingIcon = {
                IconButton(enabled = Chat.gueltigeAdresse(adresse), onClick = { gewaehlt(Chat.normal(adresse)) }) {
                    Icon(Icons.AutoMirrored.Filled.Send, "Weiter")
                }
            })
    }
}

@Composable
private fun Verlauf(modifier: Modifier, nr: String) {
    var text by rememberSaveable(nr) { mutableStateOf("") }
    val liste = Chat.nachrichten.filter { Chat.gegenueber(it) == nr }
    val state = rememberLazyListState()
    BackHandler { Chat.offen = null }
    LaunchedEffect(nr, liste.size) {
        if (liste.isNotEmpty()) state.scrollToItem(liste.size - 1)
        if (Chat.sichtbar) Chat.gelesen(nr)
    }
    Column(modifier.fillMaxSize().imePadding()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { Chat.offen = null }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Zurück") }
            Text(Chat.name(nr), style = MaterialTheme.typography.titleMedium)
        }
        HorizontalDivider()
        LazyColumn(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 12.dp), state = state) {
            items(liste, key = { it.id }) { m ->
                val eigene = m.von == Chat.ich
                Column(Modifier.fillMaxWidth().padding(vertical = 4.dp),
                    horizontalAlignment = if (eigene) Alignment.End else Alignment.Start) {
                    Text(m.text, Modifier.widthIn(max = 300.dp)
                        .background(if (eigene) MaterialTheme.colorScheme.primaryContainer
                                    else MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(14.dp))
                        .padding(horizontal = 12.dp, vertical = 8.dp))
                    val status = if (!eigene) "" else if (m.fehler.isNotEmpty()) " · nicht zugestellt: ${m.fehler}" else if (m.gelesen) " · gelesen" else if (m.zugestellt) " · zugestellt" else " · gesendet"
                    Text(zeit(m.zeit) + status, style = MaterialTheme.typography.labelSmall,
                        color = if (eigene && m.fehler.isNotEmpty()) MaterialTheme.colorScheme.error
                                else MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
        if (Chat.sendeFehler.isNotEmpty()) {
            Text(Chat.sendeFehler, Modifier.padding(horizontal = 12.dp), color = MaterialTheme.colorScheme.error)
        }
        Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(text, { text = it; Chat.sendeFehler = "" }, Modifier.weight(1f),
                placeholder = { Text("Nachricht") }, maxLines = 5)
            IconButton(
                enabled = text.isNotBlank() && text.codePointCount(0, text.length) <= Chat.MAX_ZEICHEN && !Chat.sendet,
                onClick = { Chat.senden(nr, text) { text = "" } },
            ) { Icon(Icons.AutoMirrored.Filled.Send, "Senden") }
        }
    }
}
