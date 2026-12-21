package org.telrise.softphone

import android.content.Intent
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import org.telrise.softphone.ui.TelriseTheme

/**
 * Einstellungen: telrise-Adresse, App-Schlüssel, Nebenstelle, Gerätename (wie in der Windows-App).
 * Einrichtung per QR-Code aus telrise (Tab Softphone → Mobilgeräte → QR-Code) oder Link telrise://setup?…:
 * füllt nur die Felder, übernommen wird erst mit „Speichern“ (ein fremder Link soll die App nicht umstellen).
 */
class SettingsActivity : AppCompatActivity() {

    private var url by mutableStateOf("")
    private var key by mutableStateOf("")
    private var ext by mutableStateOf("")
    private var device by mutableStateOf("")
    private var geheim = ""          // aus dem QR-Code, gilt erst mit „Speichern“
    private var chatTon by mutableStateOf(true)
    private var name by mutableStateOf("")
    private var video by mutableStateOf(true)
    private var lokal by mutableStateOf(true)
    private var kontakte by mutableStateOf(false)
    private var codecs by mutableStateOf(setOf<String>())
    private val kontakteFrage = registerForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { kontakteSetzen(it) }
    private var status by mutableStateOf("")
    /** Einrichtung aus QR-Code/Link geladen, noch nicht gespeichert */
    private var fromLink by mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val s = Settings(this)
        url = s.telriseUrl; key = s.appToken; ext = s.extension; device = s.deviceLabel
        status = s.provisioningStatus
        chatTon = s.chatTon
        name = s.anzeigename; video = s.video; lokal = s.lokaleAufnahme; kontakte = s.kontakte && Kontakte.erlaubt(this)
        codecs = Settings.CODECS.map { it.first }.filter { s.codecAn(it) }.toSet()
        setContent { TelriseTheme { SettingsScreen() } }
        intent?.data?.let { fillFromLink(it.toString()) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        intent.data?.let { fillFromLink(it.toString()) }
    }

    private fun kontakteSetzen(an: Boolean) {
        kontakte = an
        Settings(this).kontakte = an
        Kontakte.vergessen()
    }

    private fun save() {
        val s = Settings(this)
        if (s.telriseUrl != url.trim()) { TelriseApi.wegVergessen(); s.zweitserver = null; s.ausweich = emptyList() }
        s.anzeigename = name
        s.video = video
        for ((c, _) in Settings.CODECS) s.setCodec(c, c in codecs)
        s.telriseUrl = url
        s.appToken = key
        s.extension = ext
        s.deviceLabel = device
        if (geheim.length >= 32) s.geraeteGeheimnis = geheim
        geheim = ""
        s.provisioningStatus = "Wird von telrise geholt …"
        SipCore.init(applicationContext)
        ContextCompat.startForegroundService(this, Intent(this, TelriseSipService::class.java))
        SipCore.startAsync()
        finish()
    }

    @OptIn(ExperimentalMaterial3Api::class)
    @Composable
    private fun SettingsScreen() {
        var showKey by remember { mutableStateOf(false) }
        Scaffold(topBar = {
            TopAppBar(
                title = { Text("Einstellungen") },
                navigationIcon = { IconButton(onClick = { finish() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Zurück") } },
            )
        }) { pad ->
            Column(
                Modifier.padding(pad).fillMaxWidth().verticalScroll(rememberScrollState()).padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                FilledTonalButton(onClick = { scanQr() }, modifier = Modifier.fillMaxWidth()) {
                    Icon(Icons.Filled.QrCodeScanner, null)
                    Spacer(Modifier.width(8.dp))
                    Text("QR-Code aus telrise scannen")
                }
                Text("Den Code gibt es in telrise unter Softphone → Mobilgeräte → QR-Code (auch per E-Mail). " +
                    "Alles Weitere holt die App von telrise.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (fromLink) {
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
                        Text(status, Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium)
                    }
                }
                OutlinedTextField(url, { url = it }, label = { Text("telrise-Adresse") },
                    placeholder = { Text("https://telrise.example.de") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
                OutlinedTextField(key, { key = it }, label = { Text("App-Schlüssel") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                    visualTransformation = if (showKey) VisualTransformation.None else PasswordVisualTransformation(),
                    trailingIcon = {
                        IconButton(onClick = { showKey = !showKey }) {
                            Icon(if (showKey) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                                if (showKey) "Verbergen" else "Anzeigen")
                        }
                    })
                OutlinedTextField(ext, { ext = it }, label = { Text("Rufnummer") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone))
                OutlinedTextField(device, { device = it }, label = { Text("Gerätename in telrise") },
                    placeholder = { Text("z. B. MOBpixel") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Button(onClick = { save() }, modifier = Modifier.fillMaxWidth(),
                    enabled = url.isNotBlank() && ext.isNotBlank() && device.isNotBlank()) {
                    Text("Speichern und anmelden")
                }
                if (!fromLink && status.isNotEmpty()) {
                    Text(status, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                val s = Settings(this@SettingsActivity)
                Text("Gespräche", style = MaterialTheme.typography.titleMedium)
                Schalter("Lokal aufnehmen", if (s.aufnahmeErlaubt) "Interne Gespräche auf diesem Gerät aufnehmen (externe nimmt die Anlage auf)"
                    else "Aufnahmen hat der Administrator ausgeschaltet", lokal && s.aufnahmeErlaubt, s.aufnahmeErlaubt) {
                    lokal = it; s.lokaleAufnahme = it
                }
                Schalter("Namen aus den Kontakten", "Anrufer mit dem Namen aus den Kontakten dieses Geräts anzeigen", kontakte) {
                    if (it && !Kontakte.erlaubt(this@SettingsActivity)) kontakteFrage.launch(android.Manifest.permission.READ_CONTACTS)
                    else kontakteSetzen(it)
                }
                Schalter("Ton bei offener Unterhaltung", "Kurzer Ton, wenn im gerade geöffneten Chat eine Nachricht ankommt", chatTon) {
                    chatTon = it; s.chatTon = it
                }
                Text("Konto (gilt nach „Speichern und anmelden“)", style = MaterialTheme.typography.titleMedium)
                OutlinedTextField(name, { name = it }, label = { Text("Anzeigename") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Schalter("Video", "Videoanrufe annehmen und im Gespräch einschalten können", video) { video = it }
                for ((c, _) in Settings.CODECS) Schalter(Settings.CODEC_NAMEN[c] ?: c, "", c in codecs) {
                    codecs = if (it) codecs + c else codecs - c
                }
                Spacer(Modifier.height(8.dp))
                Text("Build ${BuildConfig.VERSION_NAME}", style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }

    @Composable
    private fun Schalter(titel: String, text: String, an: Boolean, moeglich: Boolean = true, setzen: (Boolean) -> Unit) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(titel)
                if (text.isNotEmpty()) Text(text, style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Spacer(Modifier.width(12.dp))
            Switch(an, setzen, enabled = moeglich)
        }
    }

    private fun scanQr() {
        val opts = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
        GmsBarcodeScanning.getClient(this, opts).startScan()
            .addOnSuccessListener { code -> fillFromLink(code.rawValue.orEmpty()) }
            .addOnFailureListener { e -> status = "Scannen nicht möglich: ${e.message}" }
    }

    /** telrise://setup?url=…&key=…&ext=…&device=… in die Felder übernehmen. */
    private fun fillFromLink(raw: String) {
        val uri = android.net.Uri.parse(raw)
        if (uri.scheme != "telrise" || uri.host != "setup") {
            status = "Kein Einrichtungs-Code von telrise"
            fromLink = true
            return
        }
        uri.getQueryParameter("url")?.let { url = it }
        uri.getQueryParameter("key")?.let { key = it }
        uri.getQueryParameter("ext")?.let { ext = it }
        uri.getQueryParameter("device")?.let { device = it }
        geheim = uri.getQueryParameter("geheim").orEmpty()
        status = "Einrichtung für $device ($ext) von $url – mit „Speichern und anmelden“ übernehmen."
        fromLink = true
    }
}
