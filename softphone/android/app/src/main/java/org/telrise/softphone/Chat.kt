package org.telrise.softphone

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.app.RemoteInput
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Chat intern (telrise /client/v1/chat…), Gegenstück zu ChatModell bei iOS/Mac. Neues melden der Long-Poll
 * (`type: chat`, ohne Text) und FCM; beides führt zu einer Mitteilung je Absender. Der Text steht nie im Protokoll.
 * Zustand nur auf dem Hauptthread ändern, Anfragen laufen auf `bg`.
 */
object Chat {
    data class Nachricht(val id: Int, val von: String, val an: String, val text: String, val zeit: Double,
                         val zugestellt: Boolean, val gelesen: Boolean,
                         /** Grund, warum die Nachricht nicht ankam (nur bei Adressen draußen) */
                         val fehler: String = "",
                         /** Wer in einer Gruppe geschrieben hat (`von` ist dann die Gruppe) */
                         val autor: String = "")
    /** Gruppe aus internen Anschlüssen; `id` steht in den Nachrichten an der Stelle der Nummer */
    data class Gruppe(val id: String, val name: String, val mitglieder: List<String>)
    data class Ziel(val nummer: String, val anzeige: String, val name: String) {
        val titel get() = name.ifEmpty { anzeige }
    }

    const val ACTION_CHAT = "org.telrise.softphone.CHAT"
    const val EXTRA_VON = "chatVon"
    /** Aus der Mitteilung, auch von Android Auto (ChatAktion) */
    const val ACTION_ANTWORT = "org.telrise.softphone.CHAT_ANTWORT"
    const val ACTION_GELESEN = "org.telrise.softphone.CHAT_GELESEN"
    const val EXTRA_BIS = "chatBis"
    const val EINGABE = "antwort"
    const val MAX_ZEICHEN = 2000
    private const val KANAL = "chat"

    private val main = Handler(Looper.getMainLooper())
    private val bg = Executors.newSingleThreadExecutor()
    private val wartet = AtomicBoolean(false)
    /** Push ohne Absender (Adresse über die zentrale Push-Zentrale): Nummer der Nachricht, falls das Laden scheitert */
    @Volatile private var ohneAbsender = 0
    private lateinit var ctx: Context

    /** Modul bei telrise eingeschaltet (info.chat) */
    var an by mutableStateOf(false); private set
    var nachrichten by mutableStateOf(listOf<Nachricht>()); private set
    /** Nachrichten im Papierkorb (nicht in `nachrichten`) */
    var papierkorb by mutableStateOf(listOf<Nachricht>()); private set
    /** telrise kann Unterhaltungen löschen (ab 20.12.2026) */
    var kannLoeschen by mutableStateOf(false); private set
    private var alle = listOf<Nachricht>()
    private var korbBis = mapOf<String, Int>()
    private var wegBis = mapOf<String, Int>()
    var ziele by mutableStateOf(listOf<Ziel>()); private set
    /** Eigene Adresse für Nachrichten nach draußen: null = gibt es nicht, leer = für diese Nummer keine eingetragen */
    var eigeneAdresse by mutableStateOf<String?>(null); private set
    /** Gruppen dieser Nummer; null = telrise kennt keine Gruppen */
    var gruppen by mutableStateOf<List<Gruppe>?>(null); private set
    var gruppenFehler by mutableStateOf("")
    var fehler by mutableStateOf(""); private set
    var sendeFehler by mutableStateOf("")
    var sendet by mutableStateOf(false); private set
    /** offene Unterhaltung (normalisierte Nummer) */
    var offen by mutableStateOf<String?>(null)
    /** zählt jedes Tippen auf eine Mitteilung: MainScreen wechselt auf den Tab */
    var anforderung by mutableStateOf(0); private set
    /** Tab „Nachrichten“ sichtbar und App im Vordergrund */
    var sichtbar = false
        set(v) { field = v; if (v) offen?.let { gelesen(it) } }

    var ich = ""; private set
    private var ext = ""
    private var stand = 0
    private var namen = mapOf<String, String>()

    /** Wie praesenz.normal in telrise: nur Ziffern, davon die letzten 8. Adressen draußen (name@domain) bleiben
     *  ganz, klein geschrieben und ohne Schema und Ressource. */
    fun normal(nr: String): String {
        if (!istAdresse(nr)) return nr.filter { it in '0'..'9' }.takeLast(8)
        val a = nr.trim().lowercase(Locale.ROOT)
        val ohne = listOf("xmpp:", "sips:", "sip:").firstOrNull { a.startsWith(it) }?.let { a.removePrefix(it) } ?: a
        return ohne.takeWhile { it != '/' && it != ';' && it != '?' }
    }

    /** Adresse draußen oder Gruppe (beides keine Nummer) */
    fun istAdresse(nr: String) = '@' in nr
    fun istGruppe(nr: String) = nr.endsWith("@gruppe.telrise")
    fun gruppe(nr: String) = gruppen?.firstOrNull { it.id == nr }

    /** Neue Gruppen ohne Nachrichten; was im Papierkorb liegt oder gelöscht ist, zählt nicht als neu */
    val leereGruppen: List<Gruppe> get() {
        val benutzt = (nachrichten + papierkorb).map { gegenueber(it) }.toSet() + korbBis.keys + wegBis.keys
        return gruppen.orEmpty().filter { it.id !in benutzt }
    }

    /** Chat mit einem Kollegen, aus dem sich eine Gruppe machen lässt (keine Adresse draußen, telrise kennt Gruppen) */
    fun kannErweitern(nr: String) = gruppen != null && !istAdresse(nr) && ziele.any { it.nummer == nr }

    /** Text in Listen und Mitteilungen: in Gruppen mit dem Namen davor */
    fun vorschau(m: Nachricht) = if (m.autor.isEmpty()) m.text else name(m.autor) + ": " + m.text

    /** Mitglieder zur Auswahl (Nummer, Name): Kollegen mit App, dazu wer schon in der Gruppe ist */
    fun auswahl(g: Gruppe?): List<Pair<String, String>> {
        val da = ziele.map { it.nummer to it.titel }
        val mehr = g?.mitglieder.orEmpty().filter { n -> n != ich && da.none { it.first == n } }
        return da + mehr.map { it to name(it) }
    }

    /** name@domain mit Punkt in der Domain, ohne Leerzeichen; genauer prüft der Server */
    fun gueltigeAdresse(nr: String) = Regex("[^@\\s]+@[^@\\s.]+(\\.[^@\\s.]+)+").matches(normal(nr))

    fun name(nr: String): String = namen[nr]?.takeIf { it.isNotEmpty() }
        ?: ziele.firstOrNull { it.nummer == nr }?.titel ?: if (istGruppe(nr)) L("Gruppe") else nr

    fun gegenueber(m: Nachricht) = if (m.von == ich) m.an else m.von
    val ungelesen get() = nachrichten.count { it.an == ich && !it.gelesen }

    fun init(c: Context) { ctx = c.applicationContext }

    /** aus /client/v1/info (Hauptthread) */
    fun anAus(neu: Boolean) {
        an = neu
        if (neu) { laden(); zieleLaden() }
    }

    /** Alles seit dem letzten Stand holen; gleichzeitige Aufrufe werden gebündelt. */
    fun laden() {
        if (!wartet.compareAndSet(false, true)) return
        bg.execute {
            wartet.set(false)
            val s = Settings(ctx)
            val e = s.extension
            if (!s.hasTelrise || e.isEmpty()) return@execute
            if (e != ext) {
                ext = e; stand = 0
                main.post { alle = emptyList(); korbBis = emptyMap(); wegBis = emptyMap(); ich = normal(e); ableiten() }
            }
            val erstes = stand == 0      // Verlauf beim Start: kein Ton
            while (true) {
                val r = TelriseApi.chat(s, stand)
                val j = r.json
                if (!r.ok || j == null) {
                    main.post {
                        fehler = r.error
                        if (ohneAbsender > 0) melden("", ohneAbsender, L("Neue Nachricht"), "", leise = false, ausPush = true)
                        ohneAbsender = 0
                    }
                    return@execute
                }
                val liste = mutableListOf<Nachricht>()
                j.optJSONArray("nachrichten")?.let { a -> for (i in 0 until a.length()) liste += lesen(a.getJSONObject(i)) }
                val n = mutableMapOf<String, String>()
                j.optJSONObject("namen")?.let { o -> for (k in o.keys()) n[k] = o.optString(k) }
                val korb = j.optJSONObject("papierkorb")
                val kb = mutableMapOf<String, Int>()
                korb?.let { o -> for (k in o.keys()) kb[k] = o.getJSONObject(k).optInt("bis") }
                val wb = mutableMapOf<String, Int>()
                j.optJSONObject("weg")?.let { o -> for (k in o.keys()) wb[k] = o.optInt(k) }
                val gr = j.optJSONArray("gruppen")?.let { a -> (0 until a.length()).map { gruppeLesen(a.getJSONObject(it)) } }
                val selbst = j.optString("ich").ifEmpty { normal(e) }
                stand = j.optInt("stand", stand)
                main.post {
                    if (normal(Settings(ctx).extension) == normal(e)) {
                        kannLoeschen = korb != null; korbBis = kb; wegBis = wb; gruppen = gr
                        uebernehmen(liste, n, selbst, erstes)
                    }
                }
                if (!j.optBoolean("mehr")) return@execute
            }
        }
    }

    private fun lesen(o: JSONObject) = Nachricht(o.getInt("id"), normal(o.optString("von")), normal(o.optString("an")),
        o.optString("text"), o.optDouble("zeit", 0.0), !o.isNull("zugestellt"), !o.isNull("gelesen"),
        if (o.isNull("fehler")) "" else o.optString("fehler"), if (o.isNull("autor")) "" else normal(o.optString("autor")))

    private fun gruppeLesen(o: JSONObject): Gruppe {
        val m = o.optJSONArray("mitglieder")
        return Gruppe(o.optString("id"), o.optString("name"), (0 until (m?.length() ?: 0)).map { m!!.optString(it) })
    }

    /** Anlegen (id null) oder ändern; `fertig` bekommt die Kennung */
    fun gruppeSpeichern(id: String?, name: String, mitglieder: Set<String>, fertig: (String) -> Unit) {
        gruppenFehler = ""
        bg.execute {
            val r = TelriseApi.chatGruppe(Settings(ctx), id, name, mitglieder.sorted())
            val g = r.json?.optJSONObject("gruppe")?.let { gruppeLesen(it) }
            main.post {
                if (!r.ok || g == null) { gruppenFehler = r.error; return@post }
                namen = namen + (g.id to g.name)
                gruppen = gruppen.orEmpty().filter { it.id != g.id } + g
                fertig(g.id)
                laden()
            }
        }
    }

    fun gruppeVerlassen(id: String, fertig: () -> Unit) {
        gruppenFehler = ""
        bg.execute {
            val r = TelriseApi.chatGruppeVerlassen(Settings(ctx), id)
            main.post { if (r.ok) { fertig(); laden() } else gruppenFehler = r.error }
        }
    }

    private fun uebernehmen(liste: List<Nachricht>, n: Map<String, String>, selbst: String, erstes: Boolean) {
        fehler = ""
        if (ohneAbsender > 0) { ohneAbsender = 0; entfernen("") }
        ich = selbst
        namen = namen + n
        val bekannt = alle.map { it.id }.toSet()
        eintragen(liste)
        val fremd = liste.filter { it.an == ich && it.von != ich }
        for (von in fremd.map { it.von }.distinct()) {
            val offene = nachrichten.filter { it.von == von && it.an == ich && !it.gelesen }
            when {
                offene.isEmpty() -> entfernen(von)                       // auf einem anderen Gerät gelesen
                sichtbar && offen == von -> {
                    gelesen(von)
                    if (!erstes && fremd.any { it.von == von && it.id !in bekannt }) ton()
                }
                else -> offene.last().let { melden(von, it.id, name(von), vorschau(it), leise = false, ausPush = false, offene) }
            }
        }
    }

    /** Unterhaltung ist offen: keine Mitteilung, nur ein kurzer Ton (abschaltbar) */
    private fun ton() {
        if (!Settings(ctx).chatTon || SipCore.calls.isNotEmpty() || SipCore.doNotDisturb) return
        try {
            RingtoneManager.getRingtone(ctx, RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION))?.apply {
                audioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION).build()
                play()
            }
        } catch (e: Exception) {
            SipCore.post(L("Chat: Ton nicht möglich ({0})", e.javaClass.simpleName))
        }
    }

    private fun eintragen(liste: List<Nachricht>) {
        alle = (alle.associateBy { it.id } + liste.associateBy { it.id }).values.sortedBy { it.id }
        ableiten()
    }

    /** Gelöschtes aus Ansichten und Zählern heraushalten */
    private fun ableiten() {
        val da = alle.filter { it.id > (wegBis[gegenueber(it)] ?: 0) }
        nachrichten = da.filter { it.id > (korbBis[gegenueber(it)] ?: 0) }
        papierkorb = da.filter { it.id <= (korbBis[gegenueber(it)] ?: 0) }
    }

    /** Unterhaltung in den Papierkorb, zurück oder endgültig löschen; die Gegenseite behält ihren Verlauf */
    fun loeschen(nr: String, aktion: String) {
        val bis = nachrichten.filter { gegenueber(it) == nr }.maxOfOrNull { it.id } ?: 0
        bg.execute {
            val r = TelriseApi.chatLoeschen(Settings(ctx), nr, aktion, bis)
            main.post {
                if (!r.ok) { fehler = r.error; return@post }
                if (aktion == "papierkorb") entfernen(nr)
                laden()
            }
        }
    }

    fun zieleLaden() {
        bg.execute {
            val s = Settings(ctx)
            if (!s.hasTelrise || s.extension.isEmpty()) return@execute
            val j = TelriseApi.chatZiele(s).json ?: return@execute
            val a = j.optJSONArray("ziele") ?: return@execute
            val eigene = if (j.isNull("adressen")) null else j.optString("adressen")
            val z = (0 until a.length()).map { a.getJSONObject(it) }
                .map { Ziel(normal(it.optString("nummer")), it.optString("anzeige"), it.optString("name")) }
            main.post { ziele = z; eigeneAdresse = eigene }
        }
    }

    fun senden(an: String, text: String, fertig: () -> Unit) {
        val t = text.trim()
        if (t.isEmpty() || sendet) return
        sendet = true; sendeFehler = ""
        bg.execute {
            val r = TelriseApi.chatSenden(Settings(ctx), an, t)
            val m = r.json?.optJSONObject("nachricht")?.let { lesen(it) }
            main.post {
                sendet = false
                if (r.ok && m != null) { eintragen(listOf(m)); fertig() } else sendeFehler = r.error
            }
        }
    }

    /**
     * Antwort aus der Mitteilung oder dem Auto: unabhängig vom Eingabefeld der App. `fertig` bekommt den Fehler, leer =
     * gesendet, erst danach gilt die Mitteilung als erledigt.
     */
    fun antworten(an: String, text: String, fertig: (String) -> Unit) {
        val t = text.trim()
        if (t.isEmpty()) return fertig("")
        bg.execute {
            val r = TelriseApi.chatSenden(Settings(ctx), an, t)
            val m = r.json?.optJSONObject("nachricht")?.let { lesen(it) }
            main.post {
                if (r.ok && m != null) { eintragen(listOf(m)); fertig("") } else fertig(r.error.ifEmpty { L("Keine Antwort") })
            }
        }
    }

    /** Alles von `nr` als gelesen melden; lokal erst nach Bestätigung des Servers */
    fun gelesen(nr: String) {
        entfernen(nr)
        gelesen(nr, nachrichten.filter { it.von == nr && it.an == ich && !it.gelesen }.maxOfOrNull { it.id } ?: return)
    }

    /** Nur bis zur Nachricht `bis`; geht auch, wenn der Verlauf noch nicht geladen ist */
    fun gelesen(nr: String, bis: Int, fertig: () -> Unit = {}) {
        entfernen(nr)
        bg.execute {
            val ok = TelriseApi.chatGelesen(Settings(ctx), nr, bis).ok
            main.post(fertig)
            if (!ok) return@execute
            main.post {
                alle = alle.map {
                    if (it.von == nr && it.an == ich && it.id <= bis) it.copy(zugestellt = true, gelesen = true) else it
                }
                ableiten()
            }
        }
    }

    fun oeffnen(nr: String) {
        offen = normal(nr).ifEmpty { null }
        anforderung++
    }

    /** FCM-Datennachricht (Hauptthread): sofort melden, dann den Text holen */
    fun push(d: Map<String, String>) {
        val von = normal(d["von"].orEmpty())
        val id = d["id"]?.toIntOrNull() ?: return
        if (von.isNotEmpty() && !(sichtbar && offen == von)) {
            melden(von, id, L(d["title"].orEmpty().ifEmpty { N("Neue Nachricht") }), L(d["body"].orEmpty()),
                leise = d["leise"] == "1", ausPush = true)
        }
        if (von.isEmpty()) ohneAbsender = id      // Absender und Text kommen mit dem Laden
        laden()
    }

    // ---- Mitteilung ----
    private fun nid(von: String) = ("chat-$von").hashCode()

    private fun entfernen(von: String) = NotificationManagerCompat.from(ctx).cancel(nid(von))

    /** Eine Mitteilung je Absender. Long-Poll und FCM melden dieselbe Nachricht: Ton nur beim ersten Mal. */
    private fun melden(von: String, id: Int, titel: String, text: String, leise: Boolean, ausPush: Boolean,
                       offene: List<Nachricht> = emptyList()) {
        val p = ctx.getSharedPreferences("chat", Context.MODE_PRIVATE)
        val bisher = p.getInt(von, 0)
        // FCM kann nach dem Laden eintreffen, dann steht der volle Text schon da
        if (id < bisher || (id == bisher && (ausPush || !angezeigt(von)))) return
        p.edit().putInt(von, id).apply()
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(KANAL, L("Nachrichten"), NotificationManager.IMPORTANCE_HIGH).apply {
                description = L("Neue Nachrichten von Kollegen")
            })
        val i = Intent(ctx, MainActivity::class.java).setAction(ACTION_CHAT).putExtra(EXTRA_VON, von)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val still = leise || id == bisher || SipCore.calls.isNotEmpty() || SipCore.doNotDisturb
        val n = NotificationCompat.Builder(ctx, KANAL)
            .setSmallIcon(android.R.drawable.stat_notify_chat)
            .setContentTitle(titel)
            .setContentText(text)
            .setStyle(stil(von, titel, text, offene))
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setSilent(still)
            .setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(ctx, nid(von), i,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .apply { if (von.isNotEmpty()) aktionen(this, von, id) }
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(nid(von), n)
            if (id != bisher) SipCore.post(L("Chat: neue Nachricht von {0}", if (istGruppe(von)) L("einer Gruppe") else if (istAdresse(von)) L("einer Adresse") else von.ifEmpty { L("draußen") }))
        } catch (e: SecurityException) {
            SipCore.post(L("Benachrichtigung nicht erlaubt: {0}", e.message))
        }
    }

    /** Wer die Nachricht geschrieben hat, in Gruppen das Mitglied */
    fun person(m: Nachricht): Person = m.autor.ifEmpty { m.von }.let { Person.Builder().setName(name(it)).setKey(it).build() }

    /** Unterhaltung statt Text: Nur so liest Android Auto die Nachrichten vor */
    private fun stil(von: String, titel: String, text: String, offene: List<Nachricht>): NotificationCompat.Style {
        if (von.isEmpty()) return NotificationCompat.BigTextStyle().bigText(text)
        val s = NotificationCompat.MessagingStyle(Person.Builder().setName(L("Ich")).setKey("ich").build())
        if (istGruppe(von)) s.setConversationTitle(titel).setGroupConversation(true)
        if (offene.isEmpty()) s.addMessage(text, System.currentTimeMillis(), Person.Builder().setName(titel).setKey(von).build())
        for (m in offene.takeLast(10)) s.addMessage(m.text, (m.zeit * 1000).toLong(), person(m))
        return s
    }

    /** „Antworten“ und das von Android Auto verlangte „Gelesen“ (am Telefon unsichtbar) */
    private fun aktionen(b: NotificationCompat.Builder, von: String, bis: Int) {
        fun wunsch(aktion: String, flag: Int) = PendingIntent.getBroadcast(ctx, nid(von),
            Intent(ctx, ChatAktion::class.java).setAction(aktion).putExtra(EXTRA_VON, von).putExtra(EXTRA_BIS, bis),
            PendingIntent.FLAG_UPDATE_CURRENT or flag)
        // veränderbar, weil Android den Text der Antwort dort einträgt
        val offen = if (android.os.Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
        b.addAction(NotificationCompat.Action.Builder(android.R.drawable.ic_menu_send, L("Antworten"), wunsch(ACTION_ANTWORT, offen))
            .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_REPLY).setShowsUserInterface(false)
            .addRemoteInput(RemoteInput.Builder(EINGABE).setLabel(L("Antworten")).build()).build())
        b.addInvisibleAction(NotificationCompat.Action.Builder(android.R.drawable.ic_menu_view, L("Gelesen"),
            wunsch(ACTION_GELESEN, PendingIntent.FLAG_IMMUTABLE))
            .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_MARK_AS_READ).setShowsUserInterface(false).build())
    }

    /** Antwort ging nicht hinaus: Text in der Mitteilung behalten, sonst wäre er verloren */
    fun nichtGesendet(an: String, text: String, fehler: String) {
        val i = Intent(ctx, MainActivity::class.java).setAction(ACTION_CHAT).putExtra(EXTRA_VON, an)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val n = NotificationCompat.Builder(ctx, KANAL)
            .setSmallIcon(android.R.drawable.stat_notify_error)
            .setContentTitle(L("Nicht gesendet: {0}", fehler))
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(ctx, nid(an), i,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(nid(an), n)
        } catch (e: SecurityException) {
            SipCore.post(L("Benachrichtigung nicht erlaubt: {0}", e.message))
        }
    }

    private fun angezeigt(von: String) = ctx.getSystemService(NotificationManager::class.java)
        .activeNotifications.any { it.id == nid(von) }
}

/** „Antworten“ und „Gelesen“ aus der Mitteilung, am Telefon wie im Auto; öffnet die App nicht */
class ChatAktion : android.content.BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        SipCore.init(context)
        val von = intent.getStringExtra(Chat.EXTRA_VON) ?: return
        val bis = intent.getIntExtra(Chat.EXTRA_BIS, 0)
        val warten = goAsync()
        when (intent.action) {
            Chat.ACTION_GELESEN -> Chat.gelesen(von, bis) { warten.finish() }
            Chat.ACTION_ANTWORT -> {
                val text = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(Chat.EINGABE)?.toString().orEmpty()
                Chat.antworten(von, text) { fehler ->
                    if (fehler.isEmpty()) Chat.gelesen(von, bis) { warten.finish() }
                    else { Chat.nichtGesendet(von, text, fehler); warten.finish() }
                }
            }
            else -> warten.finish()
        }
    }
}
