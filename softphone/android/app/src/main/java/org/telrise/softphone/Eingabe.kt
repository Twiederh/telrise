package org.telrise.softphone

/** Eingabe im Wählfeld und aus Links: Rufnummer oder Adresse name@domain (wie DialInput der iOS-App). */
object Eingabe {
    private fun ohneSip(s: String): String = s.lowercase().removePrefix("sips:").removePrefix("sip:")

    /** Adresse, sobald Buchstaben oder @ darin sind, sonst Rufnummer */
    fun istAdresse(s: String): Boolean = ohneSip(s).any { it == '@' || it.isLetter() }

    fun rein(s: String): String =
        if (istAdresse(s)) ohneSip(s).filter { it in 'a'..'z' || it in '0'..'9' || it in "@.-_+%*#" }
        else s.filter { it in '0'..'9' || it in "+*#" }

    /** „+4930…,,4711#“: Nummer und die Ziffern hinter dem ersten Komma (PIN der Konferenz, höchstens 12) */
    fun nachwahl(s: String): Pair<String, String> {
        val k = s.indexOf(',')
        if (k < 0) return s to ""
        val ziffern = s.substring(k).filter { it in '0'..'9' }.take(12)
        return s.substring(0, k) to (if (ziffern.isEmpty()) "" else "$ziffern#")
    }

    /**
     * Nummer oder Adresse aus einem Link (tel:, sip:, telrise://dial?number=…), sonst null. Steuercodes nicht: Eine Webseite
     * könnte sonst mit *21*… oder service-uri-cfwdall-… eine Rufumleitung setzen.
     */
    fun ausLink(raw: String): String? {
        val uri = android.net.Uri.parse(raw)
        val wert = when (uri.scheme?.lowercase()) {
            "tel", "sip" -> android.net.Uri.decode(uri.encodedSchemeSpecificPart.orEmpty()).substringBefore(';').substringBefore('?')
            "telrise" -> if (uri.host == "dial") uri.getQueryParameter("number") ?: uri.path?.trim('/') else null
            else -> null
        }?.trim().orEmpty()
        val v = wert.lowercase()
        if (v.isEmpty() || '*' in v || '#' in v || "service-uri" in v) return null
        val (nummer, pin) = nachwahl(wert)
        val n = rein(nummer)
        if (n.isEmpty() || n.startsWith("@") || n.endsWith("@")) return null
        return if (pin.isEmpty()) n else "$n,,${pin.dropLast(1)}"
    }
}
