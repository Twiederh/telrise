package org.telrise.softphone

import android.content.Intent
import android.content.pm.ApplicationInfo
import android.os.Handler
import android.os.Looper
import androidx.car.app.CarAppService
import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.car.app.constraints.ConstraintManager
import androidx.car.app.messaging.model.CarMessage
import androidx.car.app.messaging.model.ConversationCallback
import androidx.car.app.messaging.model.ConversationItem
import androidx.car.app.model.Action
import androidx.car.app.model.CarColor
import androidx.car.app.model.CarIcon
import androidx.car.app.model.CarText
import androidx.car.app.model.Header
import androidx.car.app.model.ItemList
import androidx.car.app.model.ListTemplate
import androidx.car.app.model.MessageTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.SectionedItemList
import androidx.car.app.model.Tab
import androidx.car.app.model.TabContents
import androidx.car.app.model.TabTemplate
import androidx.car.app.model.Template
import androidx.car.app.validation.HostValidator
import androidx.compose.runtime.snapshots.ObserverHandle
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.graphics.toArgb
import androidx.core.app.Person
import androidx.core.content.ContextCompat
import androidx.core.graphics.drawable.IconCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.atomic.AtomicBoolean
import org.telrise.softphone.ui.farbe
import org.telrise.softphone.ui.wort

/**
 * Android Auto: Kollegen, Anrufe, Voicemail und Nachrichten auf dem Bildschirm im Auto, Gegenstück zu CarPlay.swift. Das
 * Gespräch selbst zeigt Android Auto (Telekom.kt). Nachrichten liest Android Auto vor und nimmt Diktate an.
 * Nur mit `-Pauto=1` gebaut: Google lässt solche Apps bisher nur in internen und geschlossenen Tests zu.
 */
class AutoDienst : CarAppService() {
    /** Nur Android Auto selbst darf sich verbinden, im Debug-Bau auch Testprogramme */
    override fun createHostValidator(): HostValidator =
        if (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0) HostValidator.ALLOW_ALL_HOSTS_VALIDATOR
        else HostValidator.Builder(applicationContext).addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample).build()

    override fun onCreateSession(): Session = object : Session() {
        override fun onCreateScreen(intent: Intent): Screen {
            SipCore.init(applicationContext)
            try {
                ContextCompat.startForegroundService(applicationContext, Intent(applicationContext, TelriseSipService::class.java))
            } catch (e: IllegalStateException) {
                SipCore.startAsync()         // aus dem Hintergrund nicht erlaubt: dann ohne den Dienst anmelden
            }
            return AutoHaupt(carContext)
        }
    }
}

class AutoHaupt(ctx: CarContext) : Screen(ctx), DefaultLifecycleObserver {
    private companion object {
        const val KOLLEGEN = "kollegen"
        const val ANRUFE = "anrufe"
        const val VOICEMAIL = "voicemail"
        const val NACHRICHTEN = "nachrichten"
        /** Google empfiehlt 5 bis 10 Unterhaltungen mit je höchstens 5 Nachrichten */
        const val UNTERHALTUNGEN = 10
        const val JE_UNTERHALTUNG = 5
    }

    private var reiter = KOLLEGEN
    /** zuletzt gezeigter Inhalt: nur bei Änderungen neu zeichnen */
    private var gezeigt: List<Any?> = emptyList()
    private var imGespraech = false
    private val main = Handler(Looper.getMainLooper())
    private val geplant = AtomicBoolean(false)
    private var beobachter: ObserverHandle? = null

    init { lifecycle.addObserver(this) }

    override fun onStart(owner: LifecycleOwner) {
        // Die Modelle sind Compose-Zustand. Ohne offene Oberfläche meldet niemand Änderungen daran, deshalb hier selbst.
        beobachter = Snapshot.registerGlobalWriteObserver {
            if (geplant.compareAndSet(false, true)) main.postDelayed(::aktualisieren, 300)
        }
        Kollegen.sichtbar(true, "auto")
        Medien.laden()
        Chat.laden()
        invalidate()
    }

    override fun onStop(owner: LifecycleOwner) {
        beobachter?.dispose()
        beobachter = null
        Kollegen.sichtbar(false, "auto")
    }

    private fun aktualisieren() {
        geplant.set(false)
        Snapshot.sendApplyNotifications()        // sonst meldet der Beobachter dieselbe Variable nicht noch einmal
        val jetzt = SipCore.calls.isNotEmpty()
        if (imGespraech && !jetzt) Medien.laden()          // nach einem Gespräch: neue Voicemail
        imGespraech = jetzt
        if (inhalt() != gezeigt) invalidate()
    }

    private fun inhalt(): List<Any?> = listOf(Sprache.aktiv, Kollegen.titel, Kollegen.liste, Kollegen.gruppen, Kollegen.fehler,
        Kollegen.geladen, CallHistory.all(carContext), Medien.voicemail, Medien.spielt, Medien.fehler, Medien.laedt,
        Chat.an, Chat.nachrichten, Chat.ziele, Chat.gruppen, Chat.fehler)

    override fun onGetTemplate(): Template {
        gezeigt = inhalt()
        if (reiter == NACHRICHTEN && !Chat.an) reiter = KOLLEGEN
        val b = TabTemplate.Builder(object : TabTemplate.TabCallback {
            override fun onTabSelected(tabContentId: String) { reiter = tabContentId; invalidate() }
        }).setHeaderAction(Action.APP_ICON)
        fun tab(id: String, titel: String, bild: Int) =
            b.addTab(Tab.Builder().setContentId(id).setTitle(titel).setIcon(symbol(bild)).build())
        tab(KOLLEGEN, Kollegen.titel, R.drawable.auto_kollegen)
        tab(ANRUFE, L("Anrufe"), R.drawable.auto_anrufe)
        tab(VOICEMAIL, "Voicemail", R.drawable.auto_voicemail)
        if (Chat.an) tab(NACHRICHTEN, L("Nachrichten"), R.drawable.auto_nachrichten)   // Chat ist bei telrise ein eigenes Modul
        val liste = when (reiter) {
            ANRUFE -> anrufe()
            VOICEMAIL -> voicemail()
            NACHRICHTEN -> nachrichten()
            else -> kollegen()
        }
        return b.setTabContents(TabContents.Builder(liste).build()).setActiveTabContentId(reiter).build()
    }

    // ---- Listen ----

    private val platz: Int
        get() = carContext.getCarService(ConstraintManager::class.java).getContentLimit(ConstraintManager.CONTENT_LIMIT_TYPE_LIST)

    private fun einfach(leer: String, zeilen: List<androidx.car.app.model.Item>): ListTemplate =
        ListTemplate.Builder().setSingleList(ItemList.Builder().setNoItemsMessage(leer).apply { zeilen.forEach { addItem(it) } }.build()).build()

    private fun zeile(titel: String, text: String, bild: CarIcon, antippen: () -> Unit): Row =
        Row.Builder().setTitle(titel.ifBlank { L("Unbekannt") }).addText(text).setImage(bild, Row.IMAGE_TYPE_ICON)
            .setOnClickListener(antippen).build()

    private fun kollegen(): ListTemplate {
        val gruppen = Kollegen.abschnitte(Kollegen.liste.filter { !it.ausgeblendet })
        if (gruppen.all { it.second.isEmpty() }) return einfach(when {
            !Settings(carContext).hasTelrise -> L("Keine Verbindung zu telrise eingerichtet.")
            Kollegen.fehler.isNotEmpty() -> Kollegen.fehler
            !Kollegen.geladen -> L("Lädt …")
            else -> L("Keine Einträge")
        }, emptyList())
        var frei = platz
        fun zeilen(l: List<Kollegen.Kollege>) = l.take(frei).map { k ->
            zeile(k.titel, wort(k), symbol(R.drawable.auto_punkt, farbe(k.zustand).toArgb())) { gewaehlt(k) }
        }.also { frei -= it.size }
        if (gruppen.size == 1 && gruppen[0].first.isNullOrEmpty()) return einfach("", zeilen(gruppen[0].second))
        val b = ListTemplate.Builder()
        for ((name, leute) in gruppen) {
            val z = zeilen(leute)
            if (z.isEmpty()) break
            b.addSectionedList(SectionedItemList.create(ItemList.Builder().apply { z.forEach { addItem(it) } }.build(),
                name.orEmpty().ifEmpty { L("Ohne Gruppe") }))
        }
        return b.build()
    }

    private fun anrufe() = einfach(L("Noch keine Anrufe"), CallHistory.all(carContext).take(platz).map { e ->
        val bild = if (e.missed) R.drawable.auto_verpasst else if (e.incoming) R.drawable.auto_herein else R.drawable.auto_hinaus
        zeile(e.name.ifEmpty { SipCore.titel(e.peer) }, wann(e.time) + if (e.name.isEmpty()) "" else " · " + e.number,
            symbol(bild, if (e.missed) farbe("spricht").toArgb() else null)) { anrufen(e.number) }
    })

    private fun voicemail(): ListTemplate {
        val liste = (Medien.voicemail.filter { it.neu } + Medien.voicemail.filter { !it.neu }).take(platz)
        val leer = if (Medien.laedt) L("Lädt …") else Medien.fehler.ifEmpty { L("Keine Nachrichten") }
        return einfach(leer, liste.map { v ->
            val text = if (Medien.spielt == v.pfad) L("Wird abgespielt, antippen zum Beenden") else angaben(v)
            zeile(v.titel, text, symbol(R.drawable.auto_voicemail, if (v.neu) farbe("frei").toArgb() else null)) { gewaehlt(v) }
        })
    }

    private fun angaben(v: Medien.Eintrag) =
        (if (v.neu) L("Neu") + " · " else "") + wann(v.zeit) + " · %d:%02d".format(v.sekunden / 60, v.sekunden % 60)

    /** Antippen übernimmt Android Auto: vorlesen, antworten, als gelesen melden */
    private fun nachrichten(): ListTemplate {
        val ich = Person.Builder().setName(L("Ich")).setKey("ich").build()
        val liste = Chat.nachrichten.groupBy { Chat.gegenueber(it) }.entries.sortedByDescending { it.value.last().id }
        return einfach(Chat.fehler.ifEmpty { L("Keine Nachrichten") }, liste.take(minOf(platz, UNTERHALTUNGEN)).map { (nr, alle) ->
            val letzte = alle.takeLast(JE_UNTERHALTUNG)
            val texte = letzte.map { m ->
                val b = CarMessage.Builder().setBody(CarText.create(m.text)).setReceivedTimeEpochMillis((m.zeit * 1000).toLong())
                    .setRead(m.von == Chat.ich || m.gelesen)
                if (m.von != Chat.ich) b.setSender(Chat.person(m))        // ohne Absender = selbst geschrieben
                b.build()
            }
            ConversationItem.Builder(nr, CarText.create(Chat.name(nr)), ich, texte, object : ConversationCallback {
                // nur, was im Auto zu hören war
                override fun onMarkAsRead() = Chat.gelesen(nr, letzte.last().id)
                override fun onTextReply(replyText: String) = Chat.antworten(nr, replyText) { fehler ->
                    if (fehler.isNotEmpty()) hinweis(L("Nicht gesendet: {0}", fehler))
                }
            }).setGroupConversation(Chat.istGruppe(nr)).build()
        })
    }

    private fun wann(ms: Long): String {
        val tag = DateFormat.getDateInstance(DateFormat.SHORT, Sprache.locale)
        val uhr = DateFormat.getTimeInstance(DateFormat.SHORT, Sprache.locale).format(Date(ms))
        return if (tag.format(Date(ms)) == tag.format(Date())) uhr else tag.format(Date(ms)) + " " + uhr
    }

    private fun symbol(bild: Int, farbe: Int? = null): CarIcon =
        CarIcon.Builder(IconCompat.createWithResource(carContext, bild))
            .setTint(farbe?.let { CarColor.createCustom(it, it) } ?: CarColor.DEFAULT).build()

    // ---- Antippen ----

    private fun gewaehlt(k: Kollegen.Kollege) {
        // Zustand von jetzt, nicht vom Aufbau der Zeile
        val klingelt = Kollegen.liste.firstOrNull { it.nummer == k.nummer }?.zustand == "klingelt"
        if (!Kollegen.heranholen || !klingelt) return anrufen(k.nummer)
        screenManager.push(AutoAuswahl(carContext, k.titel, L("Klingelt"),
            listOf(L("Heranholen") to { anrufen("**" + k.nummer) }, L("Anrufen") to { anrufen(k.nummer) })))
    }

    private fun gewaehlt(v: Medien.Eintrag) {
        if (Medien.spielt == v.pfad) return Medien.stopp()
        val punkte = listOfNotNull(L("Anhören") to { Medien.abspielen(v) },
            if (v.nummer.isEmpty()) null else L("Zurückrufen") to { anrufen(v.nummer) })
        screenManager.push(AutoAuswahl(carContext, v.titel, angaben(v), punkte))
    }

    private fun anrufen(nummer: String) {
        when {
            !SipCore.hasMicPermission(carContext) -> hinweis(L("Mikrofon-Berechtigung fehlt – in den Android-Einstellungen erlauben"))
            !SipCore.regOk && !SipCore.doNotDisturb && !Wege.zweitAktiv -> hinweis(L("Nicht angemeldet – Anruf nicht möglich"))
            else -> SipCore.dial(nummer, nurTon = true)
        }
    }

    private fun hinweis(text: String) = CarToast.makeText(carContext, text, CarToast.LENGTH_LONG).show()
}

/** Rückfrage mit ein oder zwei Knöpfen */
class AutoAuswahl(ctx: CarContext, private val titel: String, private val text: String,
                  private val punkte: List<Pair<String, () -> Unit>>) : Screen(ctx) {
    override fun onGetTemplate(): Template = MessageTemplate.Builder(text)
        .setHeader(Header.Builder().setTitle(titel).setStartHeaderAction(Action.BACK).build())
        .apply {
            for ((name, tun) in punkte) addAction(Action.Builder().setTitle(name).setOnClickListener { finish(); tun() }.build())
        }.build()
}
