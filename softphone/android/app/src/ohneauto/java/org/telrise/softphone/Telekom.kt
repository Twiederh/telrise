package org.telrise.softphone

import android.content.Context

/** Bau ohne `-Pauto=1`: Die App meldet ihre Gespräche nicht bei Android an (src/auto/…/Telekom.kt tut es). */
object Telekom {
    val an = false
    fun init(ctx: Context) = Unit
    fun abgleichen() = Unit
    fun lautsprecher(an: Boolean) = false
    fun mikrofonAn() = Unit
}
