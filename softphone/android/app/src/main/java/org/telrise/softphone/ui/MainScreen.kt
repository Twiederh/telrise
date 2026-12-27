package org.telrise.softphone.ui

import org.telrise.softphone.L
import org.telrise.softphone.Sprache
import android.content.Intent
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.CallMade
import androidx.compose.material.icons.automirrored.filled.CallMissed
import androidx.compose.material.icons.automirrored.filled.CallReceived
import androidx.compose.material.icons.automirrored.filled.Chat
import androidx.compose.material.icons.automirrored.filled.Notes
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material.icons.filled.Dialpad
import androidx.compose.material.icons.filled.DoNotDisturbOn
import androidx.compose.material.icons.filled.History
import androidx.compose.material.icons.filled.People
import androidx.compose.material.icons.filled.Phone
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.outlined.DoNotDisturbOn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconToggleButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.telrise.softphone.BuildConfig
import org.telrise.softphone.CallHistory
import org.telrise.softphone.Chat
import org.telrise.softphone.Kollegen
import org.telrise.softphone.SettingsActivity
import org.telrise.softphone.SipCore
import java.text.DateFormat
import java.util.Date

/** Hauptgerüst: Tabs unten, bei viel Breite links; oben Neu anmelden, Protokoll, Einstellungen. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MainScreen() {
    val ctx = LocalContext.current
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var showLog by rememberSaveable { mutableStateOf(false) }
    var dialRequest by remember { mutableStateOf<String?>(null) }
    SipCore.version.intValue

    // Bei einem Gespräch immer die Telefon-Seite zeigen
    val inCall = SipCore.calls.isNotEmpty()
    LaunchedEffect(inCall) { if (inCall) { tab = 0; showLog = false } }
    // Mitteilung angetippt: Unterhaltung zeigen
    LaunchedEffect(Chat.anforderung) { if (Chat.anforderung > 0) { tab = 2; showLog = false } }

    // Nummer aus einem Link: ins Wählfeld
    val wunsch = org.telrise.softphone.MainActivity.wahlwunsch.value
    LaunchedEffect(wunsch) {
        if (wunsch != null) { dialRequest = wunsch; tab = 0; showLog = false; org.telrise.softphone.MainActivity.wahlwunsch.value = null }
    }
    LaunchedEffect(Unit) { org.telrise.softphone.Medien.laden(); Kollegen.laden(); if (Chat.an) Chat.zieleLaden() }

    if (showLog) {
        LogScreen(onBack = { showLog = false })
        return
    }
    val breit = breit()
    val reiter = listOfNotNull(
        Reiter(0, L("Telefon"), Icons.Filled.Dialpad),
        Reiter(3, Kollegen.titel, Icons.Filled.People),
        Reiter(1, L("Anrufe"), Icons.Filled.History, org.telrise.softphone.Medien.neue),
        if (Chat.an || tab == 2) Reiter(2, L("Nachrichten"), Icons.AutoMirrored.Filled.Chat, Chat.ungelesen) else null,
    )
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(when (tab) { 0 -> "Telrise Softphone"; 2 -> L("Nachrichten"); 3 -> Kollegen.titel; else -> L("Anrufe") }) },
                actions = {
                    IconToggleButton(checked = SipCore.doNotDisturb, onCheckedChange = { SipCore.switchDoNotDisturb(it) }) {
                        Icon(if (SipCore.doNotDisturb) Icons.Filled.DoNotDisturbOn else Icons.Outlined.DoNotDisturbOn,
                            if (SipCore.doNotDisturb) L("Nicht stören ausschalten") else L("Nicht stören einschalten"))
                    }
                    IconButton(onClick = { SipCore.refresh() }) { Icon(Icons.Filled.Refresh, L("Neu anmelden")) }
                    IconButton(onClick = { showLog = true }) { Icon(Icons.AutoMirrored.Filled.Notes, L("Protokoll")) }
                    IconButton(onClick = { ctx.startActivity(Intent(ctx, SettingsActivity::class.java)) }) {
                        Icon(Icons.Filled.Settings, L("Einstellungen"))
                    }
                },
            )
        },
        bottomBar = {
            if (!breit) NavigationBar {
                for (r in reiter) NavigationBarItem(selected = tab == r.nr, onClick = { tab = r.nr },
                    icon = { ReiterBild(r) }, label = { Text(r.titel) })
            }
        },
    ) { pad ->
        Row(Modifier.fillMaxSize().padding(pad).consumeWindowInsets(pad)) {
            if (breit) NavigationRail {
                for (r in reiter) NavigationRailItem(selected = tab == r.nr, onClick = { tab = r.nr },
                    icon = { ReiterBild(r) }, label = { Text(r.titel) })
            }
            Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.TopCenter) {
                when (tab) {
                    0 -> PhoneScreen(Modifier, dialRequest) { dialRequest = null }
                    2 -> ChatScreen(Modifier)
                    3 -> KollegenScreen(Modifier.widthIn(max = LISTE_BREITE)) { n -> Chat.oeffnen(n) }
                    else -> AnrufeScreen(Modifier.widthIn(max = LISTE_BREITE)) { n -> dialRequest = n; tab = 0 }
                }
            }
        }
    }
}

/** Ein Tab der Leiste unten bzw. links; zahl = Neues */
private class Reiter(val nr: Int, val titel: String, val bild: ImageVector, val zahl: Int = 0)

@Composable
private fun ReiterBild(r: Reiter) {
    BadgedBox(badge = { if (r.zahl > 0) Badge { Text("${r.zahl}") } }) { Icon(r.bild, null) }
}

/** Anrufliste, Voicemail und Aufnahmen wie in der iOS-App */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AnrufeScreen(modifier: Modifier, onPick: (String) -> Unit) {
    var teil by rememberSaveable { mutableIntStateOf(0) }
    val neue = org.telrise.softphone.Medien.neue
    Column(modifier.fillMaxSize()) {
        androidx.compose.material3.SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
            listOf(L("Anrufe"), if (neue > 0) L("Voicemail ({0})", neue) else L("Voicemail"), L("Aufnahmen")).forEachIndexed { i, t ->
                SegmentedButton(selected = teil == i, onClick = { teil = i }, icon = {},
                    shape = androidx.compose.material3.SegmentedButtonDefaults.itemShape(i, 3)) { Text(t, maxLines = 1) }
            }
        }
        if (teil == 0) UmleitungFeld()
        if (teil == 0) HistoryScreen(Modifier, onPick) else MedienListe(Modifier, teil == 1)
    }
}

@Composable
private fun HistoryScreen(modifier: Modifier, onPick: (String) -> Unit) {
    val ctx = LocalContext.current
    SipCore.version.intValue
    var confirmClear by remember { mutableStateOf(false) }
    val entries = CallHistory.all(ctx)
    if (entries.isEmpty()) {
        Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text(L("Noch keine Anrufe"), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        return
    }
    val fmt = remember(Sprache.aktiv) { DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT, Sprache.locale) }
    LazyColumn(modifier.fillMaxSize()) {
        items(entries) { e ->
            ListItem(
                modifier = Modifier.clickable { onPick(e.number) },
                leadingContent = {
                    Icon(
                        when {
                            e.missed -> Icons.AutoMirrored.Filled.CallMissed
                            e.incoming -> Icons.AutoMirrored.Filled.CallReceived
                            else -> Icons.AutoMirrored.Filled.CallMade
                        }, null,
                        tint = if (e.missed) CallColors.hangup else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                },
                headlineContent = { Text(e.name.ifEmpty { SipCore.titel(e.peer) }, color = if (e.missed) CallColors.hangup else MaterialTheme.colorScheme.onSurface) },
                supportingContent = {
                    val d = if (e.seconds > 0) " · %d:%02d".format(e.seconds / 60, e.seconds % 60) else ""
                    Text((if (e.name.isEmpty()) "" else e.number + " · ") + fmt.format(Date(e.time)) + d)
                },
                trailingContent = {
                    IconButton(onClick = { SipCore.dial(e.number) }) { Icon(Icons.Filled.Phone, L("Anrufen"), tint = CallColors.answer) }
                },
            )
            HorizontalDivider()
        }
        item {
            Row(Modifier.fillMaxWidth().padding(12.dp), horizontalArrangement = Arrangement.Center) {
                TextButton(onClick = { confirmClear = true }) {
                    Icon(Icons.Filled.DeleteSweep, null)
                    Spacer(Modifier.width(6.dp))
                    Text(L("Liste leeren"))
                }
            }
        }
    }
    if (confirmClear) {
        AlertDialog(
            onDismissRequest = { confirmClear = false },
            title = { Text(L("Anrufliste leeren?")) },
            confirmButton = { TextButton(onClick = { CallHistory.clear(ctx); confirmClear = false; SipCore.post(L("Anrufliste geleert")) }) { Text(L("Leeren")) } },
            dismissButton = { TextButton(onClick = { confirmClear = false }) { Text(L("Abbrechen")) } },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LogScreen(onBack: () -> Unit) {
    val ctx = LocalContext.current
    SipCore.version.intValue
    val lines = SipCore.log.toList()
    val state = rememberLazyListState()
    LaunchedEffect(lines.size) { if (lines.isNotEmpty()) state.scrollToItem(lines.size - 1) }
    androidx.activity.compose.BackHandler(onBack = onBack)
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(L("Protokoll")) },
                navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, L("Zurück")) } },
                actions = {
                    IconButton(onClick = {
                        val text = "Telrise Softphone ${BuildConfig.VERSION_NAME}\n" + lines.joinToString("\n")
                        ctx.startActivity(Intent.createChooser(
                            Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), L("Protokoll teilen")))
                    }) { Icon(Icons.Filled.Share, L("Teilen")) }
                },
            )
        },
    ) { pad ->
        SelectionContainer(Modifier.padding(pad)) {
            LazyColumn(state = state, modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp)) {
                items(lines) { Text(it, fontFamily = FontFamily.Monospace, fontSize = 11.sp, lineHeight = 14.sp) }
                item {
                    Column(Modifier.padding(vertical = 12.dp)) {
                        Text("Build ${BuildConfig.VERSION_NAME}", style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
        }
    }
}
