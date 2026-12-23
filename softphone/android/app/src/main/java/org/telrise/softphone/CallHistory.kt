package org.telrise.softphone

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** Anrufliste der App (eigene, nicht die des Systems): die letzten 200 Gespräche, in den SharedPreferences. */
object CallHistory {
    data class Entry(
        val peer: String,       // SIP-Adresse oder gewählte Nummer
        val incoming: Boolean,
        val answered: Boolean,
        val time: Long,         // Beginn (ms)
        val seconds: Int,       // Gesprächsdauer, 0 = nicht verbunden
        val name: String = "", // Anzeigename aus dem Anruf
    ) {
        val missed: Boolean get() = incoming && !answered
        val number: String get() = CallNotification.displayName(peer)
    }

    private const val PREFS = "telrise-history"
    private const val KEY = "entries"
    private const val MAX = 200

    private var cache: MutableList<Entry>? = null

    fun all(ctx: Context): List<Entry> = load(ctx).toList()

    fun add(ctx: Context, c: SipCore.Call) {
        val secs = if (c.startedAt > 0) ((System.currentTimeMillis() - c.startedAt) / 1000).toInt() else 0
        val list = load(ctx)
        list.add(0, Entry(c.peer, c.incoming, c.established, c.created, secs, c.name))
        while (list.size > MAX) list.removeAt(list.size - 1)
        save(ctx, list)
    }

    fun clear(ctx: Context) {
        save(ctx, mutableListOf())
    }

    private fun load(ctx: Context): MutableList<Entry> {
        cache?.let { return it }
        val raw = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, "[]") ?: "[]"
        val out = mutableListOf<Entry>()
        try {
            val a = JSONArray(raw)
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                out.add(Entry(o.optString("peer"), o.optBoolean("in"), o.optBoolean("ok"), o.optLong("t"), o.optInt("s"), o.optString("n")))
            }
        } catch (_: Exception) {
        }
        cache = out
        return out
    }

    private fun save(ctx: Context, list: MutableList<Entry>) {
        cache = list
        val a = JSONArray()
        for (e in list) {
            a.put(JSONObject().put("peer", e.peer).put("in", e.incoming).put("ok", e.answered).put("t", e.time).put("s", e.seconds).put("n", e.name))
        }
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, a.toString()).apply()
    }
}
