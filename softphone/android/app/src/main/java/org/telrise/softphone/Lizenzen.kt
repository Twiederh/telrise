package org.telrise.softphone

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray

/** Open-Source-Lizenzen der App. Die Texte erzeugt tools/lizenzen.py (assets/lizenzen.json), sie bleiben im Wortlaut englisch. */
private class Lizenz(val name: String, val version: String, val lizenz: String, val url: String, val angepasst: Boolean, val text: String)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LizenzenScreen(onBack: () -> Unit) {
    val ctx = LocalContext.current
    val alle by produceState(emptyList<Lizenz>()) {
        value = withContext(Dispatchers.IO) {
            val a = JSONArray(ctx.assets.open("lizenzen.json").bufferedReader().use { it.readText() })
            List(a.length()) { i -> a.getJSONObject(i).run {
                Lizenz(getString("name"), getString("version"), getString("lizenz"), getString("url"), getBoolean("angepasst"), getString("text"))
            } }
        }
    }
    var offen by rememberSaveable { mutableIntStateOf(-1) }
    val liste = rememberLazyListState()
    val l = alle.getOrNull(offen)
    val zurueck = { if (offen >= 0) offen = -1 else onBack() }
    BackHandler(onBack = zurueck)
    Scaffold(topBar = {
        TopAppBar(
            title = { Text(l?.name ?: L("Open-Source-Lizenzen")) },
            navigationIcon = { IconButton(onClick = zurueck) { Icon(Icons.AutoMirrored.Filled.ArrowBack, L("Zurück")) } },
        )
    }) { pad ->
        if (l == null) LazyColumn(Modifier.padding(pad).fillMaxSize(), state = liste) {
            item {
                Text(L("Telrise Softphone enthält Software anderer Urheber. Hier stehen ihre Lizenzen im Wortlaut."),
                    Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium)
            }
            items(alle.size) { i ->
                ListItem(
                    headlineContent = { Text("${alle[i].name} ${alle[i].version}".trim()) },
                    supportingContent = { if (alle[i].lizenz.isNotEmpty()) Text(alle[i].lizenz) },
                    modifier = Modifier.clickable { offen = i },
                )
                HorizontalDivider()
            }
        } else {
            val browser = LocalUriHandler.current
            // zeilenweise: Einzelne Texte von Google sind über 100 KB lang
            val zeilen = remember(l) { l.text.lines() }
            SelectionContainer(Modifier.padding(pad)) {
                LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
                    item {
                        if (l.lizenz.isNotEmpty()) Text(l.lizenz, style = MaterialTheme.typography.titleMedium)
                        if (l.url.isNotEmpty()) TextButton(onClick = { runCatching { browser.openUri(l.url) } }) { Text(l.url) }
                        if (l.angepasst) Text(L("Für Telrise angepasst"), Modifier.padding(bottom = 12.dp),
                            style = MaterialTheme.typography.bodyMedium)
                    }
                    items(zeilen) { Text(it, style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}
