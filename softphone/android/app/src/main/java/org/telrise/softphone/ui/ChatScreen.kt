package org.telrise.softphone.ui

import org.telrise.softphone.L
import org.telrise.softphone.Sprache
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.AlternateEmail
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Group
import androidx.compose.material.icons.filled.GroupAdd
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Badge
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import org.telrise.softphone.Chat
import org.telrise.softphone.Kollegen
import java.text.DateFormat
import java.util.Date

private fun zeit(t: Double): String =
    DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT, Sprache.locale).format(Date((t * 1000).toLong()))

/** Symbol vor einer Unterhaltung: Zustand des Kollegen, Gruppe oder Adresse draußen */
@Composable
private fun Symbol(nr: String) = Box(Modifier.width(24.dp), contentAlignment = Alignment.Center) {
    val grau = MaterialTheme.colorScheme.onSurfaceVariant
    if (Chat.istGruppe(nr)) Icon(Icons.Filled.Group, L("Gruppe"), tint = grau)
    else if (Chat.istAdresse(nr)) Icon(Icons.Filled.AlternateEmail, null, Modifier.size(18.dp), tint = grau)
    else {
        val k = Kollegen.kollege(nr)
        val text = k?.let { wort(it) } ?: L("Unbekannt")
        Box(Modifier.size(12.dp).background(farbe(k?.zustand ?: ""), CircleShape).semantics { contentDescription = text })
    }
}

/** Tab „Nachrichten“: Unterhaltungen bzw. der Verlauf mit einem Kollegen. */
@Composable
fun ChatScreen(modifier: Modifier) {
    // Nur solange der Tab im Vordergrund ist, gilt eine offene Unterhaltung als gelesen
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val o = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) { Chat.sichtbar = true; Chat.laden(); Chat.zieleLaden(); Kollegen.sichtbar(true) }
            if (e == Lifecycle.Event.ON_PAUSE) { Chat.sichtbar = false; Kollegen.sichtbar(false) }
        }
        owner.lifecycle.addObserver(o)
        onDispose { owner.lifecycle.removeObserver(o); Chat.sichtbar = false; Kollegen.sichtbar(false) }
    }
    val nr = Chat.offen
    val zwei = zweispaltig()
    LaunchedEffect(nr) { Chat.sendeFehler = "" }
    Row(modifier.fillMaxSize()) {
        if (zwei || nr == null) Liste(if (zwei) Modifier.width(320.dp) else Modifier, if (zwei) nr else null)
        if (zwei) VerticalDivider()
        if (nr != null) key(nr) { Verlauf(Modifier.weight(1f), nr, zwei) }
        else if (zwei) Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) {
            Text(L("Unterhaltung auswählen"), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun Liste(modifier: Modifier, gewaehlt: String?) {
    var auswahl by remember { mutableStateOf(false) }
    var korbOffen by remember { mutableStateOf(false) }
    var gruppeNeu by remember { mutableStateOf(false) }
    var menue by remember { mutableStateOf<String?>(null) }
    val gruppen = Chat.nachrichten.groupBy { Chat.gegenueber(it) }.entries.sortedByDescending { it.value.last().id }
    val leere = Chat.leereGruppen
    Box(modifier.fillMaxSize()) {
        if (gruppen.isEmpty() && leere.isEmpty()) {
            Text(Chat.fehler.ifEmpty { L("Keine Nachrichten") }, Modifier.align(Alignment.Center).padding(24.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        LazyColumn(Modifier.fillMaxSize()) {
            if ((gruppen.isNotEmpty() || leere.isNotEmpty()) && Chat.fehler.isNotEmpty()) item {
                Text(Chat.fehler, Modifier.padding(12.dp), color = MaterialTheme.colorScheme.error)
            }
            items(leere, key = { it.id }) { g ->
                ListItem(
                    colors = if (g.id == gewaehlt) ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.secondaryContainer)
                             else ListItemDefaults.colors(),
                    modifier = Modifier.clickable { Chat.offen = g.id },
                    leadingContent = { Symbol(g.id) },
                    headlineContent = { Text(g.name) },
                    supportingContent = { Text(L("{0} Mitglieder", g.mitglieder.size)) },
                )
                HorizontalDivider()
            }
            items(gruppen, key = { it.key }) { (nr, liste) ->
                val offen = liste.count { it.an == Chat.ich && !it.gelesen }
                Box {
                ListItem(
                    colors = if (nr == gewaehlt) ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.secondaryContainer)
                             else ListItemDefaults.colors(),
                    modifier = Modifier.combinedClickable(
                        onLongClick = { if (Chat.kannLoeschen) menue = nr }, onClick = { Chat.offen = nr }),
                    leadingContent = { Symbol(nr) },
                    headlineContent = { Text(Chat.name(nr)) },
                    supportingContent = { Text(Chat.vorschau(liste.last()), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    trailingContent = {
                        Column(horizontalAlignment = Alignment.End) {
                            Text(zeit(liste.last().zeit), style = MaterialTheme.typography.labelSmall)
                            if (offen > 0) Badge { Text("$offen") }
                        }
                    },
                )
                DropdownMenu(menue == nr, { menue = null }) {
                    DropdownMenuItem(text = { Text(L("In den Papierkorb")) }, leadingIcon = { Icon(Icons.Filled.Delete, null) },
                        onClick = { menue = null; Chat.loeschen(nr, "papierkorb") })
                }
                }
                HorizontalDivider()
            }
        }
        if (Chat.papierkorb.isNotEmpty()) {
            TextButton(onClick = { korbOffen = true }, modifier = Modifier.align(Alignment.BottomStart).padding(16.dp)) {
                Icon(Icons.Filled.Delete, null)
                Text(L("Papierkorb"))
            }
        }
        FloatingActionButton(onClick = { Chat.zieleLaden(); auswahl = true },
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp)) { Icon(Icons.Filled.Edit, L("Neue Nachricht")) }
    }
    if (gruppeNeu) GruppeDialog(null, zu = { gruppeNeu = false }) { gruppeNeu = false; Chat.offen = it }
    if (korbOffen) Papierkorb { korbOffen = false }
    if (auswahl) {
        AlertDialog(
            onDismissRequest = { auswahl = false },
            title = { Text(L("Neue Nachricht an")) },
            text = {
                val eigene = Chat.eigeneAdresse
                if (Chat.ziele.isEmpty() && eigene == null) Text(L("Keine Kollegen mit App")) else LazyColumn {
                    if (Chat.gruppen != null && Chat.ziele.isNotEmpty()) item {
                        TextButton(onClick = { auswahl = false; gruppeNeu = true }) {
                            Icon(Icons.Filled.Group, null)
                            Text(L("Neue Gruppe"), Modifier.padding(start = 8.dp))
                        }
                    }
                    items(Chat.gruppen.orEmpty()) { g ->
                        ListItem(modifier = Modifier.clickable { auswahl = false; Chat.offen = g.id },
                            headlineContent = { Text(g.name) }, leadingContent = { Symbol(g.id) },
                            supportingContent = { Text(L("{0} Mitglieder", g.mitglieder.size)) })
                    }
                    if (eigene != null) item { AdressEingabe(eigene) { auswahl = false; Chat.offen = it } }
                    items(Chat.ziele) { z ->
                        ListItem(modifier = Modifier.clickable { auswahl = false; Chat.offen = z.nummer },
                            leadingContent = { Symbol(z.nummer) }, headlineContent = { Text(z.titel) }, supportingContent = { Text(z.anzeige) })
                    }
                }
            },
            confirmButton = { TextButton(onClick = { auswahl = false }) { Text(L("Abbrechen")) } },
        )
    }
}

/** Nachricht an eine Adresse draußen (name@domain); nur sichtbar, wenn telrise das anbietet */
@Composable
private fun AdressEingabe(eigene: String, gewaehlt: (String) -> Unit) {
    var adresse by remember { mutableStateOf("") }
    Column(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
        OutlinedTextField(adresse, { adresse = it }, Modifier.fillMaxWidth(), enabled = eigene.isNotEmpty(),
            placeholder = { Text("name@domain") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
            supportingText = {
                Text(if (eigene.isEmpty()) L("Für diese Nummer ist keine Adresse eingetragen.") else L("Absender: {0}", eigene))
            },
            trailingIcon = {
                IconButton(enabled = Chat.gueltigeAdresse(adresse), onClick = { gewaehlt(Chat.normal(adresse)) }) {
                    Icon(Icons.AutoMirrored.Filled.Send, L("Weiter"))
                }
            })
    }
}

/** Gruppe anlegen (g null, `mit` ist dann schon angehakt) oder ändern: Name, Mitglieder, verlassen */
@Composable
private fun GruppeDialog(g: Chat.Gruppe?, mit: String? = null, zu: () -> Unit, gespeichert: (String) -> Unit) {
    var name by remember { mutableStateOf(g?.name.orEmpty()) }
    var dabei by remember { mutableStateOf((g?.mitglieder ?: listOfNotNull(mit)).toSet()) }
    var sicher by remember { mutableStateOf(false) }   // zweites Tippen bestätigt
    val wahl = Chat.auswahl(g)
    val mitglieder = dabei intersect wahl.map { it.first }.toSet()
    LaunchedEffect(Unit) { Chat.gruppenFehler = "" }
    AlertDialog(
        onDismissRequest = zu,
        title = { Text(if (g == null) L("Neue Gruppe") else L("Gruppe")) },
        text = {
            LazyColumn {
                item {
                    OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(L("Name der Gruppe")) }, singleLine = true)
                    if (Chat.gruppenFehler.isNotEmpty()) Text(Chat.gruppenFehler, color = MaterialTheme.colorScheme.error)
                }
                items(wahl, key = { it.first }) { (nr, titel) ->
                    val an = nr in dabei
                    Row(Modifier.fillMaxWidth().clickable { dabei = if (an) dabei - nr else dabei + nr },
                        verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(an, { dabei = if (an) dabei - nr else dabei + nr })
                        Text(titel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                if (g != null) item {
                    TextButton(onClick = { if (sicher) Chat.gruppeVerlassen(g.id) { zu(); Chat.offen = null } else sicher = true }) {
                        Text(if (sicher) L("Wirklich verlassen?") else L("Gruppe verlassen"), color = MaterialTheme.colorScheme.error)
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = name.isNotBlank() && mitglieder.isNotEmpty(),
                onClick = { Chat.gruppeSpeichern(g?.id, name, mitglieder, gespeichert) }) { Text(L("Speichern")) }
        },
        dismissButton = { TextButton(onClick = zu) { Text(L("Abbrechen")) } },
    )
}

@Composable
private fun Papierkorb(zu: () -> Unit) {
    var sicher by remember { mutableStateOf<String?>(null) }   // zweites Tippen bestätigt
    val gruppen = Chat.papierkorb.groupBy { Chat.gegenueber(it) }.entries.sortedByDescending { it.value.last().id }
    AlertDialog(
        onDismissRequest = zu,
        title = { Text(L("Papierkorb")) },
        text = {
            LazyColumn {
                item {
                    Text(Chat.fehler.ifEmpty { if (gruppen.isEmpty()) L("Papierkorb ist leer") else L("Wird nach 30 Tagen endgültig gelöscht.") },
                        style = MaterialTheme.typography.bodySmall)
                }
                items(gruppen, key = { it.key }) { (nr, liste) ->
                    Column(Modifier.padding(top = 12.dp)) {
                        Text(Chat.name(nr), style = MaterialTheme.typography.titleSmall)
                        Text(Chat.vorschau(liste.last()), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Row {
                            TextButton(onClick = { Chat.loeschen(nr, "zurueck") }) { Text(L("Wiederherstellen")) }
                            TextButton(onClick = {
                                if (sicher == nr) { sicher = null; Chat.loeschen(nr, "endgueltig") } else sicher = nr
                            }) { Text(if (sicher == nr) L("Wirklich löschen?") else L("Löschen"), color = MaterialTheme.colorScheme.error) }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = zu) { Text(L("Fertig")) } },
    )
}

@Composable
private fun Verlauf(modifier: Modifier, nr: String, neben: Boolean) {
    var text by rememberSaveable(nr) { mutableStateOf("") }
    val liste = Chat.nachrichten.filter { Chat.gegenueber(it) == nr }
    val state = rememberLazyListState()
    var bearbeiten by remember(nr) { mutableStateOf(false) }
    val gruppe = Chat.gruppe(nr)
    if (bearbeiten && gruppe != null) GruppeDialog(gruppe, zu = { bearbeiten = false }) { bearbeiten = false }
    else if (bearbeiten && Chat.kannErweitern(nr)) GruppeDialog(null, nr, { bearbeiten = false }) { bearbeiten = false; Chat.offen = it }
    BackHandler(enabled = !neben) { Chat.offen = null }
    LaunchedEffect(nr, liste.size) {
        if (liste.isNotEmpty()) state.scrollToItem(liste.size - 1)
        if (Chat.sichtbar) Chat.gelesen(nr)
    }
    Column(modifier.fillMaxSize().imePadding()) {
        Row(Modifier.heightIn(min = 56.dp).padding(start = if (neben) 16.dp else 0.dp), verticalAlignment = Alignment.CenterVertically) {
            if (!neben) IconButton(onClick = { Chat.offen = null }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, L("Zurück")) }
            Text(Chat.name(nr), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
            if (gruppe != null) IconButton(onClick = { bearbeiten = true }) { Icon(Icons.Filled.Group, L("Gruppe bearbeiten")) }
            else if (Chat.kannErweitern(nr)) IconButton(onClick = { bearbeiten = true }) { Icon(Icons.Filled.GroupAdd, L("Neue Gruppe")) }
        }
        HorizontalDivider()
        LazyColumn(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 12.dp), state = state) {
            items(liste, key = { it.id }) { m ->
                val eigene = m.von == Chat.ich
                Column(Modifier.fillMaxWidth().padding(vertical = 4.dp),
                    horizontalAlignment = if (eigene) Alignment.End else Alignment.Start) {
                    if (m.autor.isNotEmpty()) Text(Chat.name(m.autor), style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(m.text, Modifier.widthIn(max = if (neben) 480.dp else 300.dp)
                        .background(if (eigene) MaterialTheme.colorScheme.primaryContainer
                                    else MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(14.dp))
                        .padding(horizontal = 12.dp, vertical = 8.dp))
                    val status = if (!eigene) "" else if (m.fehler.isNotEmpty()) L(" · nicht zugestellt: {0}", m.fehler) else if (m.gelesen) L(" · gelesen") else if (m.zugestellt) L(" · zugestellt") else L(" · gesendet")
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
                placeholder = { Text(L("Nachricht")) }, maxLines = 5)
            IconButton(
                enabled = text.isNotBlank() && text.codePointCount(0, text.length) <= Chat.MAX_ZEICHEN && !Chat.sendet,
                onClick = { Chat.senden(nr, text) { text = "" } },
            ) { Icon(Icons.AutoMirrored.Filled.Send, L("Senden")) }
        }
    }
}
