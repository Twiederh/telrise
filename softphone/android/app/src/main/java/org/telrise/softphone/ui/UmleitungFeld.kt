package org.telrise.softphone.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import org.telrise.softphone.L
import org.telrise.softphone.Umleitung

private val SEKUNDEN = listOf(5, 10, 15, 20, 25, 30, 45, 60, 90, 120)

/** Rufumleitung oben bei „Anrufe“: immer und nach Zeit; solange sichtbar alle 5 s abgeglichen (Benutzerseite, andere Geräte) */
@Composable
fun UmleitungFeld() {
    val ctx = LocalContext.current
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(owner) {
        owner.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) { Umleitung.laden(ctx); delay(5_000) }
        }
    }
    val s = Umleitung.stand ?: return
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp)) {
        Zeile("immer", L("Rufumleitung"), s.immer, s.immerName, s)
        Zeile("keine", L("Nach Zeit"), s.keine, s.keineName, s)
        if (s.immer == "assistenz" || s.keine == "assistenz") for (a in s.assistenten.orEmpty()) {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(if (a.nummer == "ki") L("KI-Assistent") else a.name, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                Switch(checked = a.an, enabled = !Umleitung.laeuft,
                    onCheckedChange = { Umleitung.setzen(ctx, if (it) "assistent_an" else "assistent_aus", a.nummer) })
            }
        }
        if (Umleitung.fehler.isNotEmpty()) {
            Text(Umleitung.fehler, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
    }
}

/** Aus, Sprachbox, Assistenz (nur wenn vorhanden), Rufnummer; bei „Nach Zeit“ davor die Sekunden */
@Composable
private fun Zeile(feld: String, titel: String, ziel: String, name: String, s: Umleitung.Stand) {
    val ctx = LocalContext.current
    val gespeichert = if (ziel in Umleitung.FEST) "" else ziel
    var eingabe by remember { mutableStateOf(false) }
    var nummer by remember { mutableStateOf(gespeichert) }
    LaunchedEffect(gespeichert) { if (!eingabe) nummer = gespeichert }

    val auswahl = buildList {
        add("" to L("Aus"))
        if (s.voicemail || ziel == "voicemail") add("voicemail" to L("Sprachbox"))
        if (s.ki && s.assistenten == null || ziel == "ki") add("ki" to L("KI-Assistent"))
        if (s.assistenz || ziel == "assistenz") add("assistenz" to L("Assistenz"))
        add("nummer" to L("Rufnummer"))
    }
    val wahl = if (eingabe || gespeichert.isNotEmpty()) "nummer" else ziel
    fun umleiten() { if (nummer.isNotBlank()) Umleitung.setzen(ctx, feld, nummer.trim()) { eingabe = false; nummer = nummer.trim() } }

    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(titel, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, maxLines = 1,
            color = if (ziel.isEmpty()) MaterialTheme.colorScheme.onSurface else CallColors.held)
        if (feld == "keine") {
            Auswahl(L("{0} s", s.sekunden), (SEKUNDEN + s.sekunden).distinct().sorted().map { it to L("{0} s", it) }) {
                Umleitung.setzen(ctx, "sekunden", it)
            }
        }
        Auswahl(auswahl.first { it.first == wahl }.second, auswahl) { z ->
            if (z == "nummer") eingabe = true else Umleitung.setzen(ctx, feld, z) { eingabe = false; nummer = "" }
        }
    }
    if (wahl == "nummer") {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(value = nummer, onValueChange = { nummer = it }, singleLine = true, modifier = Modifier.weight(1f),
                label = { Text(L("Rufnummer")) },
                supportingText = if (name.isNotEmpty() && nummer == ziel) ({ Text(name) }) else null,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone, imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = { umleiten() }))
            TextButton(onClick = { umleiten() }, enabled = !Umleitung.laeuft && nummer.isNotBlank() && nummer != ziel) {
                Text(L("Umleiten"))
            }
        }
    }
}

@Composable
private fun <T> Auswahl(jetzt: String, werte: List<Pair<T, String>>, onWahl: (T) -> Unit) {
    var offen by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { offen = true }, enabled = !Umleitung.laeuft, contentPadding = PaddingValues(start = 12.dp, end = 6.dp)) {
            Text(jetzt, maxLines = 1)
            Icon(Icons.Filled.ArrowDropDown, null)
        }
        DropdownMenu(expanded = offen, onDismissRequest = { offen = false }) {
            for ((w, text) in werte) DropdownMenuItem(text = { Text(text) }, onClick = { offen = false; onWahl(w) })
        }
    }
}
